import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tradutor_pgn import delivery_hashes


def test_runtime_sbom_exports_locked_dependencies_and_publishes_valid_json(tmp_path):
    output = tmp_path / "sbom.json"
    observed = []

    def run(command, **kwargs):
        observed.append(command)
        destination = command[command.index("--output-file") + 1]
        with open(destination, "w", encoding="utf-8") as stream:
            json.dump({"bomFormat": "CycloneDX", "specVersion": "1.5", "components": []}, stream)
        return SimpleNamespace(returncode=0)

    delivery_hashes.export_runtime_sbom(tmp_path, output, runner=run)
    assert json.loads(output.read_text(encoding="utf-8"))["bomFormat"] == "CycloneDX"
    assert all(flag in observed[0] for flag in ("--locked", "--no-dev", "--extra", "llm"))


def test_invalid_sbom_does_not_replace_existing_output(tmp_path):
    output = tmp_path / "sbom.json"
    output.write_text("anterior", encoding="utf-8")

    def run(command, **kwargs):
        with open(command[command.index("--output-file") + 1], "w", encoding="utf-8") as stream:
            stream.write("invalid")
        return SimpleNamespace(returncode=0)

    with pytest.raises(ValueError):
        delivery_hashes.export_runtime_sbom(tmp_path, output, runner=run)
    assert output.read_text(encoding="utf-8") == "anterior"


def test_sbom_timeout_reports_failure_and_preserves_previous_output(tmp_path):
    output = tmp_path / "sbom.json"
    output.write_text("anterior", encoding="utf-8")

    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 120)

    with pytest.raises(RuntimeError, match="Tempo"):
        delivery_hashes.export_runtime_sbom(tmp_path, output, runner=run)
    assert output.read_text(encoding="utf-8") == "anterior"


def test_sbom_command_exports_real_project_lock(tmp_path):
    root = Path(__file__).resolve().parents[1]
    output = tmp_path / "runtime-sbom.json"
    result = subprocess.run([sys.executable, str(root / "instalador" / "gerar-sbom.py"), str(output)],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["bomFormat"] == "CycloneDX"
    assert any(component["name"] == "requests" for component in data["components"])
