"""Release boundaries use tiny real archives; unit tests never fetch Java."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import zipfile
from types import SimpleNamespace

import pytest

from ferramentas import preparar_languagetool as packaging


def archive(*names):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zipped:
        for name in names:
            zipped.writestr(name, b"payload")
    return data.getvalue()


def package(data):
    return {
        "url": "https://languagetool.org/download/fixed.zip",
        "sha256": hashlib.sha256(data).hexdigest(),
        "root": "tool", "expected": ["server.jar"],
    }


def test_lock_rejects_untrusted_or_unpinned_sources(tmp_path):
    lock = json.loads(packaging.LOCK.read_text(encoding="utf-8"))
    lock["packages"]["languagetool"]["url"] = "http://languagetool.org/download/tool.zip"
    path = tmp_path / "lock.json"
    path.write_text(json.dumps(lock))
    with pytest.raises(ValueError, match="HTTPS"):
        packaging.load_lock(path)


def test_lock_rejects_nonliteral_checksum(tmp_path):
    lock = json.loads(packaging.LOCK.read_text(encoding="utf-8"))
    lock["packages"]["jdk"]["sha256"] = "latest"
    path = tmp_path / "lock.json"
    path.write_text(json.dumps(lock))
    with pytest.raises(ValueError, match="SHA-256"):
        packaging.load_lock(path)


def test_valid_cache_works_without_network(tmp_path):
    data = archive("tool/server.jar")
    spec = package(data)
    cached = tmp_path / (spec["sha256"] + ".zip")
    cached.write_bytes(data)
    assert packaging.download(spec, tmp_path) == cached


def test_wrong_hash_leaves_no_published_download(tmp_path, monkeypatch):
    data = archive("tool/server.jar")
    monkeypatch.setattr(packaging, "_open_url", lambda url: io.BytesIO(b"wrong"))
    with pytest.raises(ValueError, match="SHA-256"):
        packaging.download(package(data), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_partial_download_removes_temp_and_preserves_cache(tmp_path, monkeypatch):
    class Interrupted(io.BytesIO):
        def read(self, size=-1):
            raise OSError("connection lost")
    (tmp_path / "other.zip").write_bytes(b"keep")
    monkeypatch.setattr(packaging, "_open_url", lambda url: Interrupted())
    with pytest.raises(OSError):
        packaging.download(package(b"expected"), tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["other.zip"]


@pytest.mark.parametrize("name", ["../escape", "tool/../../escape", "/absolute", "C:/escape", "tool/..\\escape", "tool/file:stream", "tool/CON", "tool/trailing."])
def test_zip_rejects_windows_path_escape_before_writing(tmp_path, name):
    zipped = tmp_path / "source.zip"
    zipped.write_bytes(archive("tool/server.jar", name))
    target = tmp_path / "target"
    with pytest.raises(ValueError):
        packaging.extract_zip(zipped, target, package(zipped.read_bytes()))
    assert not target.exists()
    assert not (tmp_path / "escape").exists()


def test_zip_rejects_symlinks_and_case_collisions(tmp_path):
    for symlink in (True, False):
        path = tmp_path / "source.zip"
        with zipfile.ZipFile(path, "w") as zipped:
            zipped.writestr("tool/server.jar", b"payload")
            info = zipfile.ZipInfo("tool/link" if symlink else "tool/SERVER.jar")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16 if symlink else 0
            zipped.writestr(info, b"../outside")
        with pytest.raises(ValueError):
            packaging.extract_zip(path, tmp_path / "target", package(path.read_bytes()))
    assert not (tmp_path / "target").exists()


def test_failed_extraction_preserves_previous_vendor(tmp_path):
    previous = tmp_path / "vendor"
    previous.mkdir()
    (previous / "known-good").write_bytes(b"keep")
    broken = tmp_path / "broken.zip"
    broken.write_bytes(archive("tool/not-the-server"))
    with pytest.raises(ValueError, match="expected"):
        packaging.extract_zip(broken, previous, package(broken.read_bytes()))
    assert (previous / "known-good").read_bytes() == b"keep"


def test_publication_rolls_back_when_rename_fails(tmp_path, monkeypatch):
    current, staged = tmp_path / "vendor", tmp_path / "staged"
    current.mkdir()
    staged.mkdir()
    (current / "old").write_bytes(b"old")
    (staged / "new").write_bytes(b"new")
    replace = packaging.os.replace
    def fail_once(source, target):
        if Path(source) == staged:
            raise OSError("locked destination")
        return replace(source, target)
    monkeypatch.setattr(packaging.os, "replace", fail_once)
    with pytest.raises(OSError):
        packaging.publish(staged, current)
    assert (current / "old").read_bytes() == b"old"
    assert not (current / "new").exists()


@pytest.fixture(autouse=True)
def synthetic_approval_authority(tmp_path, monkeypatch):
    # Test-only trust anchor; the real repository decision remains blocked.
    monkeypatch.setattr(packaging, "APPROVAL", tmp_path / "synthetic-approval.json")


def approve_synthetic_bundle(root):
    proof = {"path": "LICENSES/LanguageTool-LGPL-2.1.txt", "sha256": packaging.sha256(root / "LICENSES/LanguageTool-LGPL-2.1.txt")}
    value = {"schema": 1, "status": "approved", "reviewed_by": "synthetic test fixture only", "reviewed_on": "2000-01-01",
             "candidate_sha256": packaging._json_digest({name: digest for name, digest in packaging._inventory(root).items() if name != "release-approval.json"}),
             "components": [dict(id=name, sha256=digest, decision="approved",
                                 license={"decision": "approved", "expression": "LicenseRef-Synthetic-Only", "evidence": [proof]},
                                 source={"decision": "approved", "url": "https://example.invalid/synthetic", "sha256": proof["sha256"], "evidence": [proof]},
                                 notices={"decision": "approved", "files": [proof]})
                            for name, digest in packaging.approval_components(root).items()]}
    packaging.APPROVAL.write_text(json.dumps(value), encoding="utf-8")
    (root / "release-approval.json").write_bytes(packaging.APPROVAL.read_bytes())


def bundle(tmp_path):
    root = tmp_path / "bundle"
    lock = packaging.load_lock()
    for name in packaging.required_files(lock):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(archive("synthetic.txt") if file.suffix == ".jar" else b"program data")
    (root / "languagetool-lock.json").write_bytes(packaging.LOCK.read_bytes())
    (root / "sbom.json").write_text('{}')
    (root / "license-audit.json").write_text(json.dumps({"unresolved": [], "artifacts": packaging.license_artifacts(root)}))
    (root / "LICENSES/LanguageTool-6.6-evidence.json").write_text('{"status": "approved"}')
    approve_synthetic_bundle(root)
    packaging.write_manifest(root)
    return root


def test_complete_bundle_validates_without_jdk(tmp_path):
    packaging.validate_bundle(bundle(tmp_path))


def test_clearing_inventory_does_not_approve_a_blocked_release(tmp_path, monkeypatch):
    root = bundle(tmp_path)
    decision = tmp_path / "trusted-decision.json"
    decision.write_text('{"schema": 1, "status": "blocked", "components": []}')
    monkeypatch.setattr(packaging, "APPROVAL", decision, raising=False)
    if (root / "release-approval.json").exists():
        (root / "release-approval.json").write_bytes(decision.read_bytes())
    audit = json.loads((root / "license-audit.json").read_text())
    audit["unresolved"] = []
    (root / "license-audit.json").write_text(json.dumps(audit))
    packaging.write_manifest(root)
    with pytest.raises(ValueError, match="release approval"):
        packaging.validate_bundle(root)


def test_blocked_primary_evidence_cannot_pass_even_with_rewritten_inventory(tmp_path):
    root = bundle(tmp_path)
    (root / "LICENSES/LanguageTool-6.6-evidence.json").write_text('{"status": "blocked"}')
    packaging.write_manifest(root)
    with pytest.raises(ValueError, match="evidence.*blocked"):
        packaging.validate_bundle(root)


@pytest.mark.parametrize("missing", ["runtime/bin/java.exe", "languagetool/libs/portuguese-pos-dict.jar", "LICENSES/LanguageTool-LGPL-2.1.txt", "languagetool/server.properties"])
def test_bundle_fails_closed_when_a_required_resource_is_missing(tmp_path, missing):
    root = bundle(tmp_path)
    (root / missing).unlink()
    with pytest.raises(ValueError):
        packaging.validate_bundle(root)


@pytest.mark.parametrize("extra", ["runtime/bin/javac.exe", "jdk/bin/java.exe", "languagetool/logs/check.log", "languagetool/chaves-api.json", "languagetool/cache/user.bin", "corpus/private.txt"])
def test_bundle_rejects_user_material_and_full_jdk_even_with_manifest(tmp_path, extra):
    root = bundle(tmp_path)
    file = root / extra
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"must not ship")
    packaging.write_manifest(root)
    with pytest.raises(ValueError):
        packaging.validate_bundle(root)


def test_bundle_rejects_changed_file_after_preparation(tmp_path):
    root = bundle(tmp_path)
    (root / "runtime/bin/java.exe").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        packaging.validate_bundle(root)


def test_jlink_uses_pinned_tools_and_classpath(tmp_path):
    commands = packaging.runtime_commands(tmp_path / "vendor", tmp_path / "runtime", "java.base,java.xml")
    jdeps, jlink = commands
    assert Path(jdeps[0]) == tmp_path / "vendor/jdk/bin/jdeps.exe"
    assert "--ignore-missing-deps" in jdeps
    assert jdeps[jdeps.index("--multi-release") + 1] == "17"
    assert jlink[jlink.index("--add-modules") + 1] == "java.base,java.xml"
    assert {"--strip-debug", "--no-header-files", "--no-man-pages", "--compress=2"} <= set(jlink)


@pytest.mark.parametrize("mutation", ["addition", "removal", "change"])
def test_runtime_rejects_any_source_inventory_mutation_before_tools(tmp_path, monkeypatch, mutation):
    root = tmp_path / "sources"
    original = root / "languagetool/libs/original.jar"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"original")
    (root / "source-manifest.json").write_text(json.dumps(packaging._inventory(root, shipped_only=False)))
    if mutation == "addition":
        (original.parent / "extra.jar").write_bytes(b"unlisted input")
    elif mutation == "removal":
        original.unlink()
    else:
        original.write_bytes(b"changed input")
    def forbidden_tool(*args, **kwargs):
        pytest.fail("analysis started on altered sources")
    monkeypatch.setattr(packaging.subprocess, "run", forbidden_tool)
    with pytest.raises(ValueError, match="source"):
        packaging.runtime(root)


def test_smoke_environment_contains_no_system_java_or_network_proxy():
    env = packaging.isolated_environment({"PATH": "C:/java/bin", "JAVA_HOME": "C:/java", "JAVA_TOOL_OPTIONS": "-agentlib:evil", "HTTP_PROXY": "http://external", "SystemRoot": "C:/Windows"})
    assert env["PATH"] == ""
    assert "JAVA_HOME" not in env
    assert "JAVA_TOOL_OPTIONS" not in env
    assert "HTTP_PROXY" not in env
    assert env["SystemRoot"] == "C:/Windows"


@pytest.mark.parametrize("startup,rss", [(10.01, 1), (1, 1_000_000_001)])
def test_measurement_gate_rejects_slow_or_large_sidecar(startup, rss):
    with pytest.raises(ValueError, match="prototype"):
        packaging.check_measurements({"startup_seconds": startup, "peak_rss_bytes": rss})


def test_smoke_requires_real_agreement_with_expected_span_and_correction():
    issue = SimpleNamespace(rule_id="GENERAL_NUMBER_AGREEMENT_ERRORS", category="NOMINAL_AGREEMENT",
                            original="cavalos branco", suggestions=("cavalos brancos",))
    packaging.check_smoke_issues((issue,))


@pytest.mark.parametrize("changes", [
    {"rule_id": "MORFOLOGIK_RULE_PT_BR", "category": "SPELLING"},
    {"original": "Os"}, {"suggestions": ("unrelated",)},
])
def test_smoke_rejects_spelling_or_unrelated_diagnostics(changes):
    values = dict(rule_id="GENERAL_NUMBER_AGREEMENT_ERRORS", category="NOMINAL_AGREEMENT",
                  original="cavalos branco", suggestions=("cavalos brancos",))
    values.update(changes)
    with pytest.raises(ValueError, match="agreement"):
        packaging.check_smoke_issues((SimpleNamespace(**values),))


@pytest.mark.parametrize("namespace", ['xmlns="http://maven.apache.org/POM/4.0.0"', ''])
def test_sbom_preserves_shaded_dependency_licenses_without_assigning_them_to_whole_jar(tmp_path, namespace):
    root = tmp_path / "vendor"
    (root / "languagetool/libs").mkdir(parents=True)
    jar = root / "languagetool/libs/shaded.jar"
    with zipfile.ZipFile(jar, "w") as zipped:
        zipped.writestr("META-INF/maven/dep/lib/pom.xml", f'''
          <project {namespace}><groupId>dep</groupId>
          <artifactId>lib</artifactId><version>1</version><licenses><license>
          <name>MIT</name></license></licenses></project>''')
        zipped.writestr("META-INF/LICENSE", "Copyright Holder. MIT license text.")
        zipped.writestr("org/languagetool/resource/ast/hunspell/LICENSES-en.txt", "Dictionary license evidence")
        zipped.writestr("org/languagetool/resource/pt/spelling/pt-BR.dict", b"dictionary")
        zipped.writestr("native/libhunspell.dll", b"native transitive dependency")
    packaging.sbom(root)
    bom = json.loads((root / "sbom.json").read_text(encoding="utf-8"))
    shipped = next(c for c in bom["components"] if c["name"].endswith("shaded.jar"))
    assert "licenses" not in shipped
    assert shipped["components"][0]["licenses"] == [{"license": {"name": "MIT"}}]
    assert (root / "LICENSES/embedded/languagetool/libs/shaded.jar/META-INF/LICENSE").read_text() == "Copyright Holder. MIT license text."
    assert (root / "LICENSES/embedded/languagetool/libs/shaded.jar/org/languagetool/resource/ast/hunspell/LICENSES-en.txt").read_text() == "Dictionary license evidence"
    audit = json.loads((root / "license-audit.json").read_text(encoding="utf-8"))
    assert audit["unresolved"]  # a declared MIT dependency does not license its container/data
    assert any("pt-BR.dict" in item["path"] for item in audit["dictionaries"])
    assert audit["native_files"] == [{"path": "languagetool/libs/shaded.jar!/native/libhunspell.dll", "sha256": hashlib.sha256(b"native transitive dependency").hexdigest()}]


def test_bundle_rejects_incomplete_license_review(tmp_path):
    root = bundle(tmp_path)
    (root / "license-audit.json").write_text('{"unresolved": ["dictionary source license"]}')
    packaging.write_manifest(root)
    with pytest.raises(ValueError, match="license audit"):
        packaging.validate_bundle(root)


def test_pyinstaller_data_contains_only_validated_shipping_resources(tmp_path):
    root = bundle(tmp_path)
    (root / "jdk/bin").mkdir(parents=True)
    (root / "jdk/bin/javac.exe").write_bytes(b"build tool")
    data = packaging.bundle_datas(root)
    assert (str(root / "runtime/bin/java.exe"), "runtime/bin") in data
    assert (str(root / "vendor-manifest.json"), ".") in data
    assert not any("jdk" in Path(source).relative_to(root).parts for source, _ in data)
    (root / "LICENSES/LanguageTool-LGPL-2.1.txt").unlink()
    with pytest.raises(ValueError, match="resource"):
        packaging.bundle_datas(root)


def test_distribution_validation_keeps_application_files_but_verifies_sidecar(tmp_path):
    root = bundle(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "PGN_Tradutor_Pro.exe").write_bytes(b"application")
    root.rename(dist / "_internal")
    (dist / "_internal/application.pyc").write_bytes(b"python bytecode")
    packaging.validate_distribution(dist)
    (dist / "_internal/languagetool/languagetool-server.jar").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        packaging.validate_distribution(dist)


@pytest.mark.parametrize("private", ["application/chaves-api.json", "application/chaves-api.json.tmp", "application/traducoes.db", "library/TRADUCOES.DB-WAL", "application/logs/check.log", "application/cache/user.bin"])
def test_portable_refuses_private_data_anywhere_under_internal(tmp_path, monkeypatch, private):
    root = bundle(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "PGN_Tradutor_Pro.exe").write_bytes(b"MZ")
    root.rename(dist / "_internal")
    secret = dist / "_internal" / private
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_bytes(b"synthetic private material")
    spec = importlib.util.spec_from_file_location("portable_under_test", packaging.ROOT / "instalador/empacotar-portatil.py")
    portable = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(portable)
    monkeypatch.setattr(portable, "DIST", str(dist))
    monkeypatch.setattr(portable, "SAIDA", str(tmp_path / "output"))
    assert portable.main() == 1
    assert not (tmp_path / "output").exists()


def test_dependency_code_in_cache_or_logs_packages_is_not_private_payload(tmp_path):
    root = bundle(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "PGN_Tradutor_Pro.exe").write_bytes(b"MZ")
    root.rename(dist / "_internal")
    for name in ("library/cache/__init__.pyc", "library/logs/client.pyd"):
        path = dist / "_internal" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"program dependency")
    packaging.validate_distribution(dist)


def test_failed_prototype_keeps_measurements_sbom_audit_and_modules(tmp_path):
    staged = tmp_path / "staged"
    staged.mkdir()
    for name in ("measurements.json", "sbom.json", "license-audit.json", "modules.txt"):
        (staged / name).write_text(name)
    packaging.preserve_evidence(staged, tmp_path / "build")
    assert (tmp_path / "build/languagetool-prototype-evidence/measurements.json").read_text() == "measurements.json"
    assert (tmp_path / "build/languagetool-prototype-evidence/sbom.json").read_text() == "sbom.json"
    assert (tmp_path / "build/languagetool-prototype-evidence/license-audit.json").read_text() == "license-audit.json"
    assert (tmp_path / "build/languagetool-prototype-evidence/modules.txt").read_text() == "modules.txt"


def test_sbom_identifies_the_generated_runtime_by_its_actual_modules_hash(tmp_path):
    (tmp_path / "runtime/lib").mkdir(parents=True)
    (tmp_path / "runtime/lib/modules").write_bytes(b"jlinked modules")
    packaging.sbom(tmp_path)
    bom = json.loads((tmp_path / "sbom.json").read_text(encoding="utf-8"))
    runtime = next(c for c in bom["components"] if c["name"] == "Eclipse Temurin jlink runtime")
    assert runtime["hashes"] == [{"alg": "SHA-256", "content": hashlib.sha256(b"jlinked modules").hexdigest()}]


def test_cli_releases_build_lock_after_failed_fetch(tmp_path, monkeypatch):
    import sys
    monkeypatch.setattr(sys, "argv", ["prepare", "fetch", "--vendor", str(tmp_path / "vendor")])
    def fail(vendor):
        raise ValueError("incomplete source")
    monkeypatch.setattr(packaging, "fetch", fail)
    with pytest.raises(ValueError, match="incomplete source"):
        packaging.main()
    assert not (tmp_path / ".languagetool-build.lock").exists()


def inno_candidate(tmp_path, *, approved):
    compiler = shutil.which("ISCC.exe")
    if compiler is None:
        compiler = str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Inno Setup 6/ISCC.exe")
    if not Path(compiler).is_file():
        pytest.skip("Inno Setup compiler unavailable")
    root = bundle(tmp_path)
    project = tmp_path / "isolated-project"
    (project / "instalador").mkdir(parents=True)
    (project / "recursos").mkdir()
    (project / "ferramentas").mkdir()
    dist = project / "dist/PGN_Tradutor_Pro"
    dist.mkdir(parents=True)
    root.rename(dist / "_internal")
    (dist / "PGN_Tradutor_Pro.exe").write_bytes(b"MZ synthetic test application")
    shutil.copyfile(packaging.LOCK, project / "recursos/languagetool-lock.json")
    for icon in (packaging.ROOT / "recursos").glob("*.ico"):
        shutil.copyfile(icon, project / "recursos" / icon.name)
    decision = packaging.APPROVAL if approved else packaging.ROOT / "recursos/languagetool-release-approval.json"
    shutil.copyfile(decision, project / "recursos/languagetool-release-approval.json")
    shutil.copyfile(packaging.__file__, project / "ferramentas/preparar_languagetool.py")
    script = project / "instalador/PGN_Tradutor_Pro.iss"
    shutil.copyfile(packaging.ROOT / "instalador/PGN_Tradutor_Pro.iss", script)
    env = project / "build/venv-exe"
    (env / "Scripts").mkdir(parents=True)
    shutil.copyfile(sys.executable, env / "Scripts/python.exe")
    base = Path(getattr(sys, "_base_executable", sys.executable)).parent
    (env / "pyvenv.cfg").write_text(f"home = {base}\ninclude-system-site-packages = false\n")
    return compiler, script, dist


@pytest.mark.parametrize("condition", ["blocked", "tampered"])
def test_direct_inno_compile_rejects_unapproved_or_tampered_candidate(tmp_path, condition):
    compiler, script, dist = inno_candidate(tmp_path, approved=condition != "blocked")
    if condition == "tampered":
        (dist / "_internal/runtime/bin/java.exe").write_bytes(b"altered")
    result = subprocess.run([compiler, "/Q", "/DAppVersion=0.4.0", f"/DDistDir={dist}", str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "Candidato recusado" in result.stdout + result.stderr
    assert not list((script.parent / "saida").glob("*.exe"))


def test_direct_inno_compile_can_validate_a_fully_synthetic_approved_fixture(tmp_path):
    compiler, script, dist = inno_candidate(tmp_path, approved=True)
    result = subprocess.run([compiler, "/Q", "/DAppVersion=0.4.0", f"/DDistDir={dist}", str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert list((script.parent / "saida").glob("*.exe"))


@pytest.mark.parametrize("part", ["license", "source", "notices"])
def test_approval_requires_a_separate_decision_for_each_legal_part(tmp_path, part):
    root = bundle(tmp_path)
    approval = json.loads(packaging.APPROVAL.read_text())
    approval["components"][0][part]["decision"] = "pending"
    packaging.APPROVAL.write_text(json.dumps(approval))
    (root / "release-approval.json").write_bytes(packaging.APPROVAL.read_bytes())
    packaging.write_manifest(root)
    with pytest.raises(ValueError, match="component approval"):
        packaging.validate_bundle(root)


def _jar(path, names):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zipped:
        zipped.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        for name in names:
            zipped.writestr(name, b"x")


def test_prune_keeps_portuguese_and_what_the_server_requires(tmp_path):
    """Only pt is used; es, ca and en stay registered (the server asks for them)
    and the English dictionary stays (pt disambiguation reads it). Measured on
    LanguageTool 6.6 in 2026-12-03: 386 MB down to 138 MB."""
    lt = tmp_path / "languagetool"
    for kind in ("resource", "rules", "tagging"):
        for code in ("pt", "es", "ca", "en", "de", "de-DE-x-simple-language", "uk"):
            (lt / "org/languagetool" / kind / code).mkdir(parents=True)
    (lt / "org/languagetool/tagging/disambiguation").mkdir()
    res = "org/languagetool/resource/{}/x.dict"
    for code in ("pt", "en", "es", "ca", "de"):
        _jar(lt / "libs" / f"{code}-pos-dict.jar", [res.format(code)])
    for name in ("languagetool-core.jar", "junit.jar", "languagetool-core-tests.jar", "morfologik-ukrainian-lt.jar"):
        _jar(lt / "libs" / name, ["org/languagetool/Core.class"])
    registry = lt / packaging.LANGUAGE_REGISTRY
    registry.parent.mkdir(parents=True)
    registry.write_text(
        "# aggregated\n"
        "languageClasses=org.languagetool.language.Portuguese,org.languagetool.language.BrazilianPortuguese\n"
        "languageClasses=org.languagetool.language.Spanish,org.languagetool.language.SpanishVoseo\n"
        "languageClasses=org.languagetool.language.Catalan,org.languagetool.language.ValencianCatalan\n"
        "languageClasses=org.languagetool.language.English,org.languagetool.language.AmericanEnglish\n"
        "languageClasses=org.languagetool.language.German,org.languagetool.language.GermanyGerman\n"
        "languageClasses=org.languagetool.language.PortugalPortuguese\n",
        encoding="utf-8")

    removed = packaging.prune_languages(lt)

    assert removed == [f"org/languagetool/{kind}/{code}" for kind in ("resource", "rules", "tagging")
                       for code in ("de", "de-DE-x-simple-language", "uk")] + [
        f"libs/{name}" for name in ("ca-pos-dict.jar", "de-pos-dict.jar", "es-pos-dict.jar", "junit.jar",
                                    "languagetool-core-tests.jar", "morfologik-ukrainian-lt.jar")]
    for kind in ("resource", "rules", "tagging"):
        assert sorted(p.name for p in (lt / "org/languagetool" / kind).iterdir()) == (
            ["ca", "disambiguation", "en", "es", "pt"] if kind == "tagging" else ["ca", "en", "es", "pt"])
    assert sorted(p.name for p in (lt / "libs").iterdir()) == ["en-pos-dict.jar", "languagetool-core.jar", "pt-pos-dict.jar"]
    classes = [line for line in registry.read_text(encoding="utf-8").splitlines() if line.startswith("languageClasses=")]
    assert [line.split(".")[3].split(",")[0] for line in classes] == ["Portuguese", "Spanish", "Catalan", "English"]


def test_prune_refuses_to_leave_the_registry_without_a_language(tmp_path):
    lt = tmp_path / "languagetool"
    registry = lt / packaging.LANGUAGE_REGISTRY
    registry.parent.mkdir(parents=True)
    registry.write_text("languageClasses=org.languagetool.language.German,org.languagetool.language.X\n", encoding="utf-8")
    with pytest.raises(ValueError):
        packaging.prune_languages(lt)


def _review_vendor(tmp_path, approval):
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    if approval is not None:
        (vendor / "release-approval.json").write_text(json.dumps(approval), encoding="utf-8")
    return vendor


def _audit():
    return {"unresolved": [packaging.GENERAL_REVIEW_ITEM,
                           "languagetool/libs/a.jar: no embedded Maven license declaration; inspect notices/upstream",
                           "languagetool/libs/b.jar!/META-INF/maven/x/b/pom.xml: absent or inherited license declaration"]}


def _approval(ids, **extra):
    return {"status": "approved", "reviewed_by": "Revisor", "reviewed_on": "2026-12-05",
            "components": [{"id": i, "decision": "approved"} for i in ids], **extra}


ALL_IDS = ["languagetool/libs/a.jar", "languagetool/libs/b.jar!/META-INF/maven/x/b/pom.xml", "runtime/"]


@pytest.mark.parametrize("approval", [
    None,
    {"status": "blocked", "components": [{"id": i, "decision": "approved"} for i in ALL_IDS]},
    _approval(ALL_IDS, reviewed_by=""),
    _approval(ALL_IDS, reviewed_on="ontem"),
])
def test_review_resolves_nothing_without_an_attributed_approval(tmp_path, monkeypatch, approval):
    monkeypatch.setattr(packaging, "approval_components", lambda _root: dict.fromkeys(ALL_IDS, "h"))
    audit = _audit()
    packaging._resolve_by_review(_review_vendor(tmp_path, approval), audit)
    assert audit == _audit()


def test_review_resolves_only_the_components_it_approves(tmp_path, monkeypatch):
    """A partial review clears its own components and keeps the general item."""
    monkeypatch.setattr(packaging, "approval_components", lambda _root: dict.fromkeys(ALL_IDS, "h"))
    approval = _approval(["languagetool/libs/a.jar"])
    approval["components"].append({"id": ALL_IDS[1], "decision": "pending"})
    audit = _audit()
    packaging._resolve_by_review(_review_vendor(tmp_path, approval), audit)
    assert audit["unresolved"] == [packaging.GENERAL_REVIEW_ITEM, _audit()["unresolved"][2]]
    assert audit["resolved_by_review"] == [
        {"item": _audit()["unresolved"][1], "reviewed_by": "Revisor", "reviewed_on": "2026-12-05"}]


def test_full_review_clears_the_audit_with_attribution(tmp_path, monkeypatch):
    monkeypatch.setattr(packaging, "approval_components", lambda _root: dict.fromkeys(ALL_IDS, "h"))
    audit = _audit()
    packaging._resolve_by_review(_review_vendor(tmp_path, _approval(ALL_IDS)), audit)
    assert audit["unresolved"] == []
    assert [r["item"] for r in audit["resolved_by_review"]] == _audit()["unresolved"]
    assert {r["reviewed_by"] for r in audit["resolved_by_review"]} == {"Revisor"}


@pytest.mark.parametrize("name", ["tool/ctrl\x01char", "tool/space ", "tool//double", "tool/./here", "tool/nul.txt", "tool/LPT1.log", 'tool/a"b', "", "/"])
def test_safe_path_rejects_each_windows_hazard(name):
    with pytest.raises(ValueError, match="unsafe archive path"):
        packaging._safe_path(name)


def test_safe_path_keeps_ordinary_names():
    assert packaging._safe_path("tool/libs/server.jar") == packaging.PurePosixPath("tool/libs/server.jar")
    assert packaging._safe_path("tool/dir/") == packaging.PurePosixPath("tool/dir")
    assert packaging._safe_path("tool/console.txt") == packaging.PurePosixPath("tool/console.txt")


def test_extraction_writes_files_and_directories_under_the_root(tmp_path):
    path = tmp_path / "source.zip"
    with zipfile.ZipFile(path, "w") as zipped:
        zipped.writestr("tool/", b"")
        zipped.writestr("tool/server.jar", b"server")
        zipped.writestr("tool/empty/", b"")
        zipped.writestr("tool/libs/deep/a.jar", b"deep")
    target = tmp_path / "target"
    packaging.extract_zip(path, target, package(path.read_bytes()))
    assert sorted(p.relative_to(target).as_posix() for p in target.rglob("*")) == [
        "empty", "libs", "libs/deep", "libs/deep/a.jar", "server.jar"]
    assert (target / "libs/deep/a.jar").read_bytes() == b"deep"


def test_extraction_rejects_another_root_a_bad_hash_and_an_existing_destination(tmp_path):
    path = tmp_path / "source.zip"
    path.write_bytes(archive("tool/server.jar", "other/x"))
    with pytest.raises(ValueError, match="root"):
        packaging.extract_zip(path, tmp_path / "a", package(path.read_bytes()))
    path.write_bytes(archive("tool/server.jar"))
    with pytest.raises(ValueError, match="archive SHA-256"):
        packaging.extract_zip(path, tmp_path / "a", package(b"other bytes"))
    (tmp_path / "a").mkdir()
    with pytest.raises(ValueError, match="fresh destination"):
        packaging.extract_zip(path, tmp_path / "a", package(path.read_bytes()))
    assert not (tmp_path / "target").exists()


def test_extraction_cleans_up_when_writing_fails(tmp_path, monkeypatch):
    path = tmp_path / "source.zip"
    path.write_bytes(archive("tool/server.jar", "tool/b.jar"))
    calls = []
    def fail_second(source, output, *args):
        calls.append(output)
        if len(calls) == 2:
            raise OSError("disk full")
        output.write(source.read())
    monkeypatch.setattr(packaging.shutil, "copyfileobj", fail_second)
    with pytest.raises(OSError, match="disk full"):
        packaging.extract_zip(path, tmp_path / "target", package(path.read_bytes()))
    assert not (tmp_path / "target").exists()


def test_approval_components_cover_poms_dictionaries_natives_and_trees(tmp_path):
    root = tmp_path / "vendor"
    jar = root / "languagetool/libs/a.jar"
    jar.parent.mkdir(parents=True)
    members = {"META-INF/maven/x/a/pom.xml": b"pom", "data/pt.DICT": b"dict", "data/pt.aff": b"aff",
               "native/lib.so.1": b"so", "native/x.DLL": b"dll", "Main.class": b"class",
               "META-INF/maven/x/a/pom.properties": b"props", "notes.a.txt": b"text"}
    with zipfile.ZipFile(jar, "w") as zipped:
        zipped.writestr("dir/", b"")
        for name, data in members.items():
            zipped.writestr(name, data)
    (root / "runtime/bin").mkdir(parents=True)
    (root / "runtime/bin/java.exe").write_bytes(b"java")
    components = packaging.approval_components(root)
    inner = {key.split("!/")[1]: value for key, value in components.items() if "!/" in key}
    assert inner == {name: hashlib.sha256(members[name]).hexdigest()
                     for name in ("META-INF/maven/x/a/pom.xml", "data/pt.DICT", "data/pt.aff", "native/lib.so.1", "native/x.DLL")}
    assert components["languagetool/libs/a.jar"] == packaging.sha256(jar)
    assert components["runtime/"] == packaging._json_digest({"runtime/bin/java.exe": packaging.sha256(root / "runtime/bin/java.exe")})
    assert components["languagetool/"] == packaging._json_digest({"languagetool/libs/a.jar": packaging.sha256(jar)})


def _rewrite_approval(root, change):
    approval = json.loads(packaging.APPROVAL.read_text())
    change(approval)
    packaging.APPROVAL.write_text(json.dumps(approval))
    (root / "release-approval.json").write_bytes(packaging.APPROVAL.read_bytes())


def _first(approval):
    return approval["components"][0]


APPROVAL_DEFECTS = {
    "schema": (lambda a: a.update(schema=2), "approval is blocked"),
    "candidate": (lambda a: a.update(candidate_sha256="0" * 64), "does not cover"),
    "reviewer": (lambda a: a.update(reviewed_by=""), "attribution"),
    "date": (lambda a: a.update(reviewed_on="ontem"), "attribution"),
    "omitted": (lambda a: a["components"].pop(), "omits or duplicates"),
    "duplicated": (lambda a: a["components"].append(dict(_first(a))), "omits or duplicates"),
    "not a list": (lambda a: a.update(components={}), "omits or duplicates"),
    "hash": (lambda a: _first(a).update(sha256="0" * 64), "hash or decision"),
    "decision": (lambda a: _first(a).update(decision="pending"), "hash or decision"),
    "no notices": (lambda a: _first(a)["notices"].update(files=[]), "license/source/notices evidence"),
    "evidence hash": (lambda a: _first(a)["license"]["evidence"][0].update(sha256="0" * 64), "evidence checksum"),
    "evidence missing": (lambda a: _first(a)["source"]["evidence"][0].update(path="LICENSES/none.txt"), "evidence checksum"),
    "expression": (lambda a: _first(a)["license"].update(expression=""), "explicit license/source"),
    "url": (lambda a: _first(a)["source"].update(url="http://example.invalid/x"), "explicit license/source"),
    "source hash": (lambda a: _first(a)["source"].update(sha256="latest"), "explicit license/source"),
}


@pytest.mark.parametrize("defect", sorted(APPROVAL_DEFECTS))
def test_release_approval_rejects_each_defect(tmp_path, defect):
    root = bundle(tmp_path)
    packaging.validate_release_approval(root)
    change, message = APPROVAL_DEFECTS[defect]
    _rewrite_approval(root, change)
    with pytest.raises(ValueError, match=message):
        packaging.validate_release_approval(root)


def test_release_approval_must_exist_and_match_the_shipped_copy(tmp_path):
    root = bundle(tmp_path)
    (root / "release-approval.json").write_bytes(packaging.APPROVAL.read_bytes() + b" ")
    with pytest.raises(ValueError, match="shipped release approval differs"):
        packaging.validate_release_approval(root)
    packaging.APPROVAL.unlink()
    with pytest.raises(ValueError, match="approval is absent"):
        packaging.validate_release_approval(root)


@pytest.mark.parametrize("name,allowed", [
    ("runtime/include/jni.h", False), ("application/game.pgn", False), ("application/run.log", False),
    ("application/data.sqlite", False), ("application/x.sqlite3-journal", False), ("application/jmods/a", False),
    ("library/cache/README.txt", True), ("library/logs/LICENSE", True), ("library/dados/tables.tcl", True),
    ("library/backups/notes.txt", False), ("application/include/x.h", True),
])
def test_distribution_scan_separates_program_files_from_private_payload(tmp_path, name, allowed):
    root = bundle(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "PGN_Tradutor_Pro.exe").write_bytes(b"MZ")
    root.rename(dist / "_internal")
    path = dist / "_internal" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"file")
    if name.startswith("runtime/"):
        packaging.write_manifest(dist / "_internal")
    if allowed:
        packaging.validate_distribution(dist, release=False)
    else:
        with pytest.raises(ValueError, match="forbidden bundle resource"):
            packaging.validate_distribution(dist, release=False)


@pytest.mark.parametrize("extra,application,message", [
    ("stray.txt", False, "unexpected bundle entries"), ("jdk", True, "unexpected bundle entries"),
    ("dados", True, "unexpected bundle entries"), ("stray.txt", True, None),
])
def test_bundle_top_level_entries(tmp_path, extra, application, message):
    root = bundle(tmp_path)
    (root / extra).mkdir()
    if message:
        with pytest.raises(ValueError, match=message):
            packaging.validate_bundle(root, application=application)
    else:
        packaging.validate_bundle(root, application=application)


def test_bundle_rejects_a_lock_that_differs_from_the_repository(tmp_path):
    root = bundle(tmp_path)
    (root / "languagetool-lock.json").write_bytes(packaging.LOCK.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="bundle lock mismatch"):
        packaging.validate_bundle(root)


def test_bundle_rejects_an_audit_of_other_artifacts_only_for_release(tmp_path):
    root = bundle(tmp_path)
    (root / "license-audit.json").write_text(json.dumps({"unresolved": [], "artifacts": {}}))
    packaging.write_manifest(root)
    with pytest.raises(ValueError, match="license audit"):
        packaging.validate_bundle(root)
    (root / "LICENSES/LanguageTool-6.6-evidence.json").write_text('{"status": "blocked"}')
    packaging.write_manifest(root)
    packaging.validate_bundle(root, release=False)


def test_sbom_records_manifest_inherited_licenses_loose_dictionaries_and_runtime_notices(tmp_path):
    root = tmp_path / "vendor"
    libs = root / "languagetool/libs"
    libs.mkdir(parents=True)
    with zipfile.ZipFile(libs / "a.jar", "w") as zipped:
        zipped.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nBundle-License: Apache\r\n -2.0\r\nImplementation-Title:  Core \r\nOther: x\r\n")
        zipped.writestr("META-INF/maven/g/core/pom.xml",
                        "<project><parent><groupId>pg</groupId><artifactId>pa</artifactId><version>9</version></parent>"
                        "<groupId>g</groupId><artifactId></artifactId><version>${v}</version></project>")
        zipped.writestr("META-INF/maven/g/core/pom.properties", "version=1")
        zipped.writestr("NOTICE", "notice text")
    with zipfile.ZipFile(libs / "plain.jar", "w") as zipped:
        zipped.writestr("Main.class", b"class")
    (root / "languagetool/org/pt").mkdir(parents=True)
    (root / "languagetool/org/pt/loose.dic").write_bytes(b"loose")
    (root / "runtime/legal/java.base").mkdir(parents=True)
    (root / "runtime/legal/java.base/LICENSE").write_bytes(b"gpl")
    (root / "LICENSES").mkdir()
    (root / "LICENSES/LanguageTool-6.6-evidence.json").write_text("{}")
    packaging.sbom(root)
    audit = json.loads((root / "license-audit.json").read_text(encoding="utf-8"))
    bom = json.loads((root / "sbom.json").read_text(encoding="utf-8"))
    core = audit["jars"][0]
    assert core["manifest_fields"] == {"Bundle-License": "Apache-2.0", "Implementation-Title": "Core"}
    assert core["poms"] == [{"path": "META-INF/maven/g/core/pom.xml", "group": "g", "name": "", "version": "${v}",
                             "parent": {"groupId": "pg", "artifactId": "pa", "version": "9"}, "license_declarations": []}]
    assert core["notices"] == [{"path": "NOTICE", "sha256": hashlib.sha256(b"notice text").hexdigest()}]
    assert (root / "LICENSES/embedded/languagetool/libs/a.jar/META-INF/maven/g/core/pom.properties").read_text() == "version=1"
    assert "manifest_fields" not in audit["jars"][1] and audit["jars"][1]["poms"] == []
    assert audit["unresolved"] == [packaging.GENERAL_REVIEW_ITEM,
                                   "languagetool/libs/a.jar!/META-INF/maven/g/core/pom.xml: absent or inherited license declaration",
                                   "languagetool/libs/plain.jar: no embedded Maven license declaration; inspect notices/upstream"]
    assert audit["dictionaries"] == [{"path": "languagetool/org/pt/loose.dic", "sha256": hashlib.sha256(b"loose").hexdigest()}]
    assert audit["runtime_notices"] == [{"path": "runtime/legal/java.base/LICENSE", "sha256": hashlib.sha256(b"gpl").hexdigest()}]
    assert audit["additional_primary_evidence"] == "LICENSES/LanguageTool-6.6-evidence.json"
    names = [c["name"] for c in bom["components"]]
    assert names == ["languagetool/libs/a.jar", "languagetool/libs/plain.jar", "languagetool/org/pt/loose.dic",
                     *(name + " (upstream build input)" for name in packaging.load_lock()["packages"])]
    assert bom["components"][0]["components"] == [{"type": "library", "name": "META-INF/maven/g/core/pom.xml", "group": "g",
                                                   "properties": [{"name": "evidence-pom", "value": "languagetool/libs/a.jar!/META-INF/maven/g/core/pom.xml"}]}]
    assert "components" not in bom["components"][1]
    upstream = bom["components"][3]
    locked = next(iter(packaging.load_lock()["packages"].values()))
    assert upstream["version"] == locked["version"]
    assert upstream["externalReferences"] == [{"type": "distribution", "url": locked["url"]}, {"type": "vcs", "url": locked["source"]}]
    assert {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1}.items() <= bom.items()
