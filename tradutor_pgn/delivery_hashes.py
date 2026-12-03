"""Hashes das entregas, publicados somente depois de ler todos os arquivos."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def write_checksums(paths, output):
    output = Path(output)
    paths = [Path(path) for path in paths]
    names = [path.name for path in paths]
    if (not paths or len({name.casefold() for name in names}) != len(names)
            or any("\n" in name or "\r" in name for name in names)
            or any(path.resolve() == output.resolve() for path in paths)):
        raise ValueError("Arquivos de entrega inválidos")
    lines = []
    for path in paths:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        lines.append(f"{digest.hexdigest()}  {path.name}\n")
    fd, temp = tempfile.mkstemp(prefix=".hashes-", suffix=".tmp", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.writelines(lines)
        os.replace(temp, output)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def build_provenance(root, version):
    root = Path(root)
    digest = hashlib.sha256((root / "uv.lock").read_bytes()).hexdigest()
    try:
        commit = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=normal"],
            check=True, capture_output=True, timeout=30,
        ).stdout
        dirty = bool(status)
    except (OSError, subprocess.SubprocessError):
        commit, dirty = None, None
    return {"schema_version": 1, "version": version, "commit": commit,
            "dirty": dirty, "lock_sha256": digest}


def write_provenance(info, output):
    output = Path(output)
    fd, temp = tempfile.mkstemp(prefix=".proveniencia-", suffix=".tmp", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(info, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp, output)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _checksum_entries(manifest):
    manifest = Path(manifest)
    lines = manifest.read_text(encoding="utf-8").splitlines()
    if not lines or len(lines) > 100:
        raise ValueError("Manifesto de hashes inválido")
    entries = []
    names = set()
    for line in lines:
        match = re.fullmatch(r"([0-9a-f]{64})  ([^/\\:\x00-\x1f]+)", line)
        if not match:
            raise ValueError("Manifesto de hashes inválido")
        digest, name = match.groups()
        if name in (".", "..") or name.casefold() in names:
            raise ValueError("Nome de entrega inválido ou duplicado")
        names.add(name.casefold())
        entries.append((name, digest))
    return entries


def verify_checksums(manifest):
    manifest = Path(manifest)
    entries = _checksum_entries(manifest)
    failures = []
    for name, expected in entries:
        path = manifest.parent / name
        try:
            if path.is_symlink() or not path.is_file():
                raise OSError("Arquivo indisponível")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != expected:
                failures.append(name)
        except OSError:
            failures.append(name)
    return failures


def verify_provenance(provenance, manifest, sbom):
    with open(provenance, "rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Registro de proveniência excede o limite")
    try:
        info = json.loads(raw.decode("utf-8"))
    except RecursionError as exc:
        raise ValueError("Registro de proveniência inválido") from exc
    if (not isinstance(info, dict) or type(info.get("schema_version")) is not int
            or info["schema_version"] != 1 or not isinstance(info.get("version"), str)
            or info.get("dirty") not in (True, False, None)
            or (info.get("dirty") is not None and type(info["dirty"]) is not bool)
            or (info.get("commit") is not None and
                (not isinstance(info["commit"], str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", info["commit"])))
            or any(not isinstance(info.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", info[key])
                   for key in ("lock_sha256", "checksums_sha256", "sbom_sha256"))):
        raise ValueError("Registro de proveniência inválido")
    manifest_path = Path(manifest)
    sbom_path = Path(sbom)
    try:
        entries = _checksum_entries(manifest_path)
        listed = (sbom_path.resolve().parent == manifest_path.resolve().parent
                  and any(os.path.normcase(name) == os.path.normcase(sbom_path.name) and digest == info["sbom_sha256"]
                          for name, digest in entries))
    except (OSError, ValueError, UnicodeError):
        listed = False
    failures = [] if listed else ["inventário no manifesto"]
    for label, path, key in (("manifesto", manifest, "checksums_sha256"),
                             ("inventário", sbom, "sbom_sha256")):
        try:
            digest = hashlib.sha256()
            with open(path, "rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != info[key]:
                failures.append(label)
        except OSError:
            failures.append(label)
    return failures


def export_runtime_sbom(root, output, *, runner=subprocess.run):
    root, output = Path(root), Path(output)
    if output.resolve() in {(root / "uv.lock").resolve(), (root / "pyproject.toml").resolve()}:
        raise ValueError("O inventário não pode substituir o projeto ou o lock")
    fd, temp = tempfile.mkstemp(prefix=".sbom-", suffix=".json", dir=output.parent)
    os.close(fd)
    try:
        try:
            result = runner(
                ["uv", "export", "--locked", "--no-dev", "--extra", "llm", "--no-emit-project",
                 "--format", "cyclonedx1.5", "--output-file", temp],
                cwd=root, capture_output=True, timeout=120,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Tempo esgotado ao exportar o inventário do lock") from exc
        if result.returncode:
            raise RuntimeError("Falha ao exportar o inventário do lock")
        with open(temp, encoding="utf-8") as stream:
            data = json.load(stream)
        if (not isinstance(data, dict) or data.get("bomFormat") != "CycloneDX"
                or data.get("specVersion") != "1.5" or not isinstance(data.get("components"), list)):
            raise ValueError("Inventário CycloneDX inválido")
        os.replace(temp, output)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
