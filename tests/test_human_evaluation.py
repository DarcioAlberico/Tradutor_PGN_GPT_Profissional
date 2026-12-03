import json
import subprocess
import sys

import pytest

from tradutor_pgn.human_evaluation import prepare_evaluation, evaluate, wilson_interval


def samples():
    return [
        {"original": "posição um", "a": "versão A1", "b": "versão B1", "estratos": {"idioma": "en-pt", "forma": "fragmento"}},
        {"original": "posição dois", "a": "versão A2", "b": "versão B2", "estratos": {"idioma": "en-pt", "forma": "frase"}},
    ]


def test_preparation_blinds_labels_and_randomizes_order():
    blind, key = prepare_evaluation(samples(), seed=3)
    assert len(blind["fichas"]) == 4
    assert len({x["id"] for x in blind["fichas"]}) == 4
    assert all(x["aceita"] is None for x in blind["fichas"])
    assert all(set(x) == {"id", "original", "traducao", "aceita"} for x in blind["fichas"])
    assert set(key["fichas"]) == {x["id"] for x in blind["fichas"]}
    assert all("estratos" not in x for x in blind["fichas"])
    assert [x["traducao"] for x in blind["fichas"]] != ["versão A1", "versão B1", "versão A2", "versão B2"]


def test_paired_report_keeps_pending_separate_and_groups_strata():
    blind, key = prepare_evaluation(samples(), seed=3)
    for card in blind["fichas"]:
        meta = key["fichas"][card["id"]]
        if meta["par"] == 0:
            card["aceita"] = meta["motor"] == "a"
        elif meta["motor"] == "a":
            card["aceita"] = True
    report = evaluate(blind, key)
    assert report["global"]["pares_completos"] == 1
    assert report["global"]["pares_pendentes"] == 1
    assert report["global"]["a"]["aceitas"] == 1
    assert report["global"]["b"]["aceitas"] == 0
    assert report["global"]["so_a"] == 1
    assert report["global"]["so_b"] == 0
    assert report["estratos"]["forma"]["fragmento"]["pares_completos"] == 1
    assert report["estratos"]["forma"]["frase"]["pares_pendentes"] == 1


def test_wilson_interval_covers_boundaries_and_empty_sample():
    assert wilson_interval(0, 0) is None
    low, high = wilson_interval(0, 10)
    assert low == pytest.approx(0) and high == pytest.approx(0.2775, abs=0.0001)
    low, high = wilson_interval(10, 10)
    assert low == pytest.approx(0.7225, abs=0.0001) and high == pytest.approx(1)


@pytest.mark.parametrize("mutation", ["duplicate", "missing", "wrong_experiment", "invalid_rating", "missing_rating", "unknown", "changed_text", "duplicate_engine"])
def test_report_refuses_inconsistent_cards(mutation):
    blind, key = prepare_evaluation(samples(), seed=2)
    if mutation == "duplicate":
        blind["fichas"].append(dict(blind["fichas"][0]))
    elif mutation == "missing":
        blind["fichas"].pop()
    elif mutation == "wrong_experiment":
        blind["experimento"] = "outro"
    elif mutation == "invalid_rating":
        blind["fichas"][0]["aceita"] = 1
    elif mutation == "missing_rating":
        del blind["fichas"][0]["aceita"]
    elif mutation == "unknown":
        blind["fichas"][0]["id"] = "desconhecido"
    elif mutation == "changed_text":
        blind["fichas"][0]["traducao"] += " alterada"
    else:
        first = blind["fichas"][0]["id"]
        another = next(card["id"] for card in blind["fichas"]
                       if key["fichas"][card["id"]]["par"] == key["fichas"][first]["par"] and card["id"] != first)
        key["fichas"][another]["motor"] = key["fichas"][first]["motor"]
    with pytest.raises(ValueError):
        evaluate(blind, key)


def test_cli_creates_reports_and_does_not_overwrite(tmp_path):
    source, blind, key = (tmp_path / name for name in ("dados.json", "cego.json", "chave.json"))
    source.write_text(json.dumps(samples(), ensure_ascii=False), encoding="utf-8")
    command = [sys.executable, "-m", "tradutor_pgn.human_evaluation"]
    result = subprocess.run(command + ["preparar", str(source), str(blind), str(key)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    original = blind.read_bytes()
    assert subprocess.run(command + ["preparar", str(source), str(blind), str(key)], capture_output=True).returncode != 0
    assert blind.read_bytes() == original
    report = subprocess.run(command + ["relatorio", str(blind), str(key)], capture_output=True, text=True, encoding="utf-8")
    assert report.returncode == 0, report.stderr
    assert json.loads(report.stdout)["global"]["pares_pendentes"] == 2


def test_existing_key_does_not_leave_or_overwrite_blind_file(tmp_path):
    source, blind, key = (tmp_path / name for name in ("dados.json", "cego.json", "chave.json"))
    source.write_text(json.dumps(samples(), ensure_ascii=False), encoding="utf-8")
    key.write_text("preservar", encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "tradutor_pgn.human_evaluation", "preparar",
                             str(source), str(blind), str(key)], capture_output=True)
    assert result.returncode != 0
    assert key.read_text(encoding="utf-8") == "preservar"
    assert not blind.exists()


def test_paired_difference_interval_uses_complete_pairs_and_handles_empty_strata():
    blind, key = prepare_evaluation(samples(), seed=3)
    for card in blind['fichas']:
        meta = key['fichas'][card['id']]
        if meta['par'] == 0:
            card['aceita'] = meta['motor'] == 'a'
    report = evaluate(blind, key)
    assert report['global']['intervalo_diferenca_pareada_95'] == pytest.approx([-1, 1])
    assert report['estratos']['forma']['frase']['intervalo_diferenca_pareada_95'] is None


def test_paired_difference_interval_shrinks_with_more_consistent_pairs():
    many = [dict(samples()[0]) for _ in range(1000)]
    blind, key = prepare_evaluation(many, seed=1)
    for card in blind['fichas']:
        card['aceita'] = key['fichas'][card['id']]['motor'] == 'a'
    low, high = evaluate(blind, key)['global']['intervalo_diferenca_pareada_95']
    assert 0.9 < low < 1
    assert high == 1


def test_stratified_sampling_is_reproducible_and_preserves_input():
    from tradutor_pgn.human_evaluation import select_stratified_samples
    source = [{"original": f"o{i}", "a": "a", "b": "b", "estratos": {"forma": "frase" if i < 5 else "fragmento"}} for i in range(10)]
    before = json.dumps(source)
    chosen = select_stratified_samples(source, "forma", 2, seed=42)
    assert chosen == select_stratified_samples(source, "forma", 2, seed=42)
    assert len(chosen) == 4
    assert sum(item["estratos"]["forma"] == "frase" for item in chosen) == 2
    assert sum(item["estratos"]["forma"] == "fragmento" for item in chosen) == 2
    assert json.dumps(source) == before


@pytest.mark.parametrize("count", [0, -1, True, 1.5, 3])
def test_stratified_sampling_rejects_invalid_or_impossible_quota(count):
    from tradutor_pgn.human_evaluation import select_stratified_samples
    with pytest.raises(ValueError):
        select_stratified_samples(samples(), "forma", count, seed=1)


def test_stratified_sampling_rejects_missing_strata():
    from tradutor_pgn.human_evaluation import select_stratified_samples
    data = samples()
    del data[0]["estratos"]["forma"]
    with pytest.raises(ValueError):
        select_stratified_samples(data, "forma", 1, seed=1)


def test_cli_prepares_selected_strata_without_overwriting(tmp_path):
    source, blind, key = (tmp_path / name for name in ("dados.json", "cego.json", "chave.json"))
    data = samples() + [dict(samples()[0], original="outro")]
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    command = [sys.executable, "-m", "tradutor_pgn.human_evaluation", "preparar",
               str(source), str(blind), str(key), "--estrato", "forma", "--por-estrato", "1", "--semente", "17"]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert len(json.loads(blind.read_text(encoding="utf-8"))["fichas"]) == 4
    before = blind.read_bytes()
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert blind.read_bytes() == before


def test_cli_inspects_strata_without_exposing_text(tmp_path):
    source = tmp_path / "dados.json"
    source.write_text(json.dumps(samples(), ensure_ascii=False), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "tradutor_pgn.human_evaluation", "inspecionar", str(source)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["total"] == 2
    assert report["estratos"]["forma"] == {"fragmento": 1, "frase": 1}
    assert "posição um" not in result.stdout


def test_stratified_sampling_can_balance_intersections():
    from tradutor_pgn.human_evaluation import select_stratified_samples
    data = [{"original": f"{language}-{form}-{i}", "a": "a", "b": "b",
             "estratos": {"idioma": language, "forma": form}}
            for language in ("en", "es") for form in ("frase", "fragmento") for i in range(3)]
    chosen = select_stratified_samples(data, ["idioma", "forma"], 2, seed=42)
    assert len(chosen) == 8
    assert all(sum(x["estratos"] == {"idioma": language, "forma": form} for x in chosen) == 2
               for language in ("en", "es") for form in ("frase", "fragmento"))
    with pytest.raises(ValueError):
        select_stratified_samples(data, ["idioma", "idioma"], 1, seed=1)


def test_inspection_counts_repeated_originals_without_disclosing_them():
    from tradutor_pgn.human_evaluation import inspect_sample_strata
    data = samples() + [dict(samples()[0], a="outra")]
    report = inspect_sample_strata(data)
    assert report["originais_distintos"] == 2
    assert report["amostras_com_original_repetido"] == 2
    assert report["ocorrencias_adicionais"] == 1
    assert "posição um" not in json.dumps(report, ensure_ascii=False)


def test_inspection_reports_missing_stratum_values():
    from tradutor_pgn.human_evaluation import inspect_sample_strata
    data = samples()
    del data[0]["estratos"]["forma"]
    assert inspect_sample_strata(data)["ausentes"] == {"idioma": 0, "forma": 1}


def test_preparation_records_sampling_design_only_in_key(tmp_path):
    source, blind, key = (tmp_path / name for name in ("dados.json", "cego.json", "chave.json"))
    source.write_text(json.dumps(samples(), ensure_ascii=False), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "tradutor_pgn.human_evaluation", "preparar",
                             str(source), str(blind), str(key), "--estrato", "idioma", "--estrato", "forma",
                             "--por-estrato", "1", "--semente", "7"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    secret = json.loads(key.read_text(encoding="utf-8"))
    assert secret["selecao"] == {"estratos": ["idioma", "forma"], "por_estrato": 1,
                                  "semente": 7, "populacao": 2, "selecionadas": 2}
    assert "selecao" not in json.loads(blind.read_text(encoding="utf-8"))


def test_report_includes_paired_agreement_and_decision_progress():
    blind, key = prepare_evaluation([dict(samples()[0], original=str(i)) for i in range(5)], seed=2)
    choices = [(True, True), (False, False), (True, False), (False, True), (True, None)]
    for card in blind["fichas"]:
        meta = key["fichas"][card["id"]]
        card["aceita"] = choices[meta["par"]][0 if meta["motor"] == "a" else 1]
    report = evaluate(blind, key)["global"]
    assert report["ambos_aceitos"] == 1
    assert report["ambos_rejeitados"] == 1
    assert report["fichas_avaliadas"] == 9
    assert report["fichas_pendentes"] == 1


def test_blind_progress_cli_needs_no_key_or_translation_disclosure(tmp_path):
    blind, _ = prepare_evaluation(samples(), seed=2)
    blind["fichas"][0]["aceita"] = False
    path = tmp_path / "fichas.json"
    path.write_text(json.dumps(blind, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "tradutor_pgn.human_evaluation", "progresso", str(path)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"total": 4, "avaliadas": 1, "pendentes": 3}
    assert "posição" not in result.stdout


@pytest.mark.parametrize("mutation", ["duplicate", "bad_rating", "missing_rating"])
def test_blind_progress_rejects_inconsistent_cards(mutation):
    from tradutor_pgn.human_evaluation import blind_progress
    blind, _ = prepare_evaluation(samples())
    if mutation == "duplicate":
        blind["fichas"].append(dict(blind["fichas"][0]))
    elif mutation == "bad_rating":
        blind["fichas"][0]["aceita"] = 1
    else:
        del blind["fichas"][0]["aceita"]
    with pytest.raises(ValueError):
        blind_progress(blind)


def test_inspection_reports_observed_and_absent_stratum_combinations():
    from tradutor_pgn.human_evaluation import inspect_sample_strata
    data = [dict(samples()[0], estratos={"idioma": "en", "forma": "frase"}),
            dict(samples()[1], estratos={"idioma": "es", "forma": "fragmento"})]
    report = inspect_sample_strata(data, intersection=["idioma", "forma"])
    assert report["cruzamento"]["combinacoes_ausentes"] == 2
    assert report["cruzamento"]["observadas"] == [
        {"valores": ["en", "frase"], "total": 1},
        {"valores": ["es", "fragmento"], "total": 1},
    ]
    del data[0]["estratos"]["forma"]
    with pytest.raises(ValueError):
        inspect_sample_strata(data, intersection=["idioma", "forma"])


def test_report_warns_about_unweighted_stratified_selection(tmp_path):
    source, blind, key = (tmp_path / name for name in ("dados.json", "cego.json", "chave.json"))
    source.write_text(json.dumps(samples(), ensure_ascii=False), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "tradutor_pgn.human_evaluation", "preparar",
                             str(source), str(blind), str(key), "--estrato", "forma", "--por-estrato", "1"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = evaluate(json.loads(blind.read_text(encoding="utf-8")), json.loads(key.read_text(encoding="utf-8")))
    assert "não ponderado" in report["avisos"][0]
