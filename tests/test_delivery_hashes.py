import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

def test_checksums_cover_exact_named_deliveries(tmp_path):
    from tradutor_pgn.delivery_hashes import write_checksums
    installer = tmp_path / "instalador.exe"
    portable = tmp_path / "portatil.zip"
    installer.write_bytes(b"installer bytes")
    portable.write_bytes(b"portable bytes")
    result = tmp_path / "SHA256SUMS.txt"
    write_checksums([installer, portable], result)
    lines = result.read_text(encoding="utf-8").splitlines()
    assert lines == [
        f"{hashlib.sha256(b'installer bytes').hexdigest()}  instalador.exe",
        f"{hashlib.sha256(b'portable bytes').hexdigest()}  portatil.zip",
    ]


def test_missing_delivery_preserves_existing_hashes(tmp_path):
    from tradutor_pgn.delivery_hashes import write_checksums
    first = tmp_path / "instalador.exe"
    first.write_bytes(b"installer")
    result = tmp_path / "SHA256SUMS.txt"
    result.write_text("previous", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        write_checksums([first, tmp_path / "missing.zip"], result)
    assert result.read_text(encoding="utf-8") == "previous"


def test_build_hashes_only_the_installer_and_portable_after_packaging(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[1] / "instalador" / "gerar-entregas.py"
    spec = importlib.util.spec_from_file_location("delivery_script", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "validate_bundle", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "validate_distribution", lambda *_a, **_k: None)
    executable = tmp_path / "program.exe"
    executable.write_bytes(b"built")
    monkeypatch.setattr(module, "EXE", str(executable))
    monkeypatch.setattr(module, "SAIDA", str(tmp_path))
    monkeypatch.setattr(module.shutil, "which", lambda _: "uv")
    monkeypatch.setattr(module, "_iscc", lambda: "iscc")
    calls = []

    def build_step(label, command, env=None):
        calls.append(label)
        if label == "portatil (zip)":
            (tmp_path / f"PGN-Tradutor-Pro-{module.__version__}-portatil.zip").write_bytes(b"zip")
        if label == "instalador (Inno Setup)":
            (tmp_path / f"PGN-Tradutor-Pro-{module.__version__}-instalador.exe").write_bytes(b"setup")

    monkeypatch.setattr(module, "_rodar", build_step)
    monkeypatch.setattr(module, "export_runtime_sbom", lambda _root, output: Path(output).write_text('{"bomFormat":"CycloneDX"}', encoding="utf-8"), raising=False)
    assert module.main([]) == 0
    assert calls == ["executavel (PyInstaller)", "portatil (zip)", "instalador (Inno Setup)"]
    result = tmp_path / f"PGN-Tradutor-Pro-{module.__version__}-SHA256SUMS.txt"
    lines = result.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert any(line.endswith("-instalador.exe") for line in lines)
    assert any(line.endswith("-portatil.zip") for line in lines)
    assert any(line.endswith("-sbom-lock.json") for line in lines)
    provenance = tmp_path / f"PGN-Tradutor-Pro-{module.__version__}-proveniencia.json"
    info = json.loads(provenance.read_text(encoding="utf-8"))
    assert info["checksums_sha256"] == hashlib.sha256(result.read_bytes()).hexdigest()
    sbom = tmp_path / f"PGN-Tradutor-Pro-{module.__version__}-sbom-lock.json"
    assert info["sbom_sha256"] == hashlib.sha256(sbom.read_bytes()).hexdigest()


def test_build_refuses_stale_deliveries_if_packaging_does_not_update_them(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[1] / "instalador" / "gerar-entregas.py"
    spec = importlib.util.spec_from_file_location("delivery_script_stale", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "validate_bundle", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "validate_distribution", lambda *_a, **_k: None)
    executable = tmp_path / "program.exe"
    executable.write_bytes(b"built")
    prefix = f"PGN-Tradutor-Pro-{module.__version__}"
    for suffix in ("-portatil.zip", "-instalador.exe"):
        (tmp_path / (prefix + suffix)).write_bytes(b"old")
    monkeypatch.setattr(module, "EXE", str(executable))
    monkeypatch.setattr(module, "SAIDA", str(tmp_path))
    monkeypatch.setattr(module.shutil, "which", lambda _: "uv")
    monkeypatch.setattr(module, "_iscc", lambda: "iscc")
    monkeypatch.setattr(module, "_rodar", lambda *args, **kwargs: None)
    with pytest.raises(SystemExit, match="entrega"):
        module.main([])
    assert not (tmp_path / (prefix + "-SHA256SUMS.txt")).exists()


def test_build_keeps_previous_metadata_when_sbom_export_fails(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[1] / "instalador" / "gerar-entregas.py"
    spec = importlib.util.spec_from_file_location("delivery_script_bad_sbom", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "validate_bundle", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "validate_distribution", lambda *_a, **_k: None)
    executable = tmp_path / "program.exe"
    executable.write_bytes(b"built")
    prefix = f"PGN-Tradutor-Pro-{module.__version__}"
    hashes = tmp_path / (prefix + "-SHA256SUMS.txt")
    hashes.write_text("previous", encoding="utf-8")
    monkeypatch.setattr(module, "EXE", str(executable))
    monkeypatch.setattr(module, "SAIDA", str(tmp_path))
    monkeypatch.setattr(module.shutil, "which", lambda _: "uv")
    monkeypatch.setattr(module, "_iscc", lambda: "iscc")

    def build_step(label, command, env=None):
        if label == "portatil (zip)":
            (tmp_path / (prefix + "-portatil.zip")).write_bytes(b"new")
        if label == "instalador (Inno Setup)":
            (tmp_path / (prefix + "-instalador.exe")).write_bytes(b"new")

    def fail_export(*_args):
        raise RuntimeError("exportação falhou")

    monkeypatch.setattr(module, "_rodar", build_step)
    monkeypatch.setattr(module, "export_runtime_sbom", fail_export)
    with pytest.raises(RuntimeError, match="exportação"):
        module.main([])
    assert hashes.read_text(encoding="utf-8") == "previous"


@pytest.mark.parametrize("names", [[], ["a.exe", "A.EXE"], ["a\nb.exe"], ["a\rb.exe"], ["SHA256SUMS.txt"]])
def test_checksums_refuse_invalid_delivery_names(tmp_path, names):
    from tradutor_pgn.delivery_hashes import write_checksums
    paths = []
    for index, name in enumerate(names):
        folder = tmp_path / str(index)
        folder.mkdir()
        paths.append(folder / name)
    result = tmp_path / "SHA256SUMS.txt"
    if names == ["SHA256SUMS.txt"]:
        paths = [result]
    result.write_text("previous", encoding="utf-8")
    with pytest.raises(ValueError, match="inválidos"):
        write_checksums(paths, result)
    assert result.read_text(encoding="utf-8") == "previous"
