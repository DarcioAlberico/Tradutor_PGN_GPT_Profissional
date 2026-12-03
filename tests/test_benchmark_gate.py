"""RG-040: o gate de benchmarks do CI."""

import json

import pytest

from benchmarks import gate


def test_every_budget_scenario_is_measured_and_within_its_ceiling(monkeypatch):
    budget = gate.load_budget()
    medidas = {nome: teto / 2 for nome, teto in budget.items()}
    assert all(dentro for *_r, dentro in gate.compare(medidas, budget))


def test_a_regression_or_a_missing_measurement_fails():
    budget = {"a": 0.1, "b": 0.1}
    linhas = {nome: dentro for nome, _m, _t, dentro in gate.compare({"a": 0.5}, budget)}
    assert linhas == {"a": False, "b": False}


def test_main_fails_and_reports(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(gate, "load_budget", lambda: {"x": 0.01})
    monkeypatch.setattr(gate, "run_scenarios", lambda samples: {"x": 1.0})
    saida = tmp_path / "gate.json"
    assert gate.main(["--samples", "1", "--json", str(saida)]) == 1
    assert json.loads(saida.read_text(encoding="utf-8"))["failed"] == ["x"]
    assert "ACIMA" in capsys.readouterr().out


def test_the_budget_file_covers_what_the_gate_measures():
    budget = gate.load_budget()
    assert set(budget) == {
        "pgn_extraction_1mib", "pgn_generation_1mib", "database_10k_full_cache",
        "database_10k_subset_cache", "database_10k_search", "glossary_6000_rules",
    }


def test_an_invalid_budget_is_refused(tmp_path):
    caminho = tmp_path / "o.json"
    caminho.write_text(json.dumps({"ceilings_seconds": {"x": 0}}), encoding="utf-8")
    with pytest.raises(ValueError):
        gate.load_budget(caminho)


def test_the_ci_runs_the_gate():
    from pathlib import Path
    ci = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "testes.yml").read_text(encoding="utf-8")
    assert "python -m benchmarks.gate" in ci
