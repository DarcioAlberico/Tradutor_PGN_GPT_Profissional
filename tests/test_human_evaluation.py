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


# ---------------------------------------------------- cada recusa, com a mensagem


def _amostra(**campos):
    base = {"original": "o", "a": "A", "b": "B", "estratos": {"forma": "frase"}}
    base.update(campos)
    return base


SELECAO = "Informe amostras, um estrato e uma quantidade positiva."


@pytest.mark.parametrize(("amostras", "estrato", "quantidade", "mensagem"), [
    ([], "forma", 1, SELECAO),
    ({"x": 1}, "forma", 1, SELECAO),
    ([_amostra()], [], 1, SELECAO),
    ([_amostra()], ("forma",), 1, SELECAO),
    ([_amostra()], ["forma", " "], 1, SELECAO),
    ([_amostra()], ["forma", 3], 1, SELECAO),
    ([_amostra()], "forma", "1", SELECAO),
    ([_amostra(), "texto"], "forma", 1, "Todas as amostras precisam do estrato informado."),
    ([_amostra(estratos=["forma"])], "forma", 1, "Todas as amostras precisam do estrato informado."),
    ([_amostra(estratos={"forma": " "})], "forma", 1, "Todas as amostras precisam do estrato informado."),
    ([_amostra(estratos={"forma": 2})], "forma", 1, "Todas as amostras precisam do estrato informado."),
    ([_amostra(), _amostra(estratos={"forma": "x"})], "forma", 2,
     "Há estrato com menos exemplos do que a quantidade solicitada."),
])
def test_stratified_sampling_names_each_refusal(amostras, estrato, quantidade, mensagem):
    from tradutor_pgn.human_evaluation import select_stratified_samples
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        select_stratified_samples(amostras, estrato, quantidade, seed=1)


def test_stratified_sampling_keeps_the_input_order_and_draws_per_group():
    from tradutor_pgn.human_evaluation import select_stratified_samples
    data = [_amostra(original=str(i), estratos={"forma": "frase" if i % 2 else "lance"}) for i in range(8)]
    escolhidas = select_stratified_samples(data, ["forma"], 3, seed=5)
    indices = [int(x["original"]) for x in escolhidas]
    assert indices == sorted(indices) and len(indices) == 6
    assert sum(i % 2 for i in indices) == 3
    assert select_stratified_samples(data, "forma", 4, seed=9) == data


ESTRATOS = "Estratos devem associar nomes a valores textuais não vazios."


@pytest.mark.parametrize(("amostras", "mensagem"), [
    ([], "Forneça uma lista não vazia de amostras."),
    ("x", "Forneça uma lista não vazia de amostras."),
    ([_amostra(), 3], "Cada amostra deve ser um objeto."),
    ([_amostra(original=" ")], "Cada amostra exige original não vazio."),
    ([_amostra(original=None)], "Cada amostra exige original não vazio."),
    ([_amostra(estratos=[])], ESTRATOS),
    ([_amostra(estratos={"": "x"})], ESTRATOS),
    ([_amostra(estratos={"forma": " "})], ESTRATOS),
    ([_amostra(estratos={1: "x"})], ESTRATOS),
])
def test_inspection_names_each_refusal(amostras, mensagem):
    from tradutor_pgn.human_evaluation import inspect_sample_strata
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        inspect_sample_strata(amostras)


@pytest.mark.parametrize("cruzamento", [[], "forma", ["forma", "forma"], ["forma", " "], ["forma", "idioma"],
                                        ["forma", "ausente"], [1]])
def test_inspection_refuses_a_bad_intersection(cruzamento):
    from tradutor_pgn.human_evaluation import inspect_sample_strata
    data = [_amostra(estratos={"forma": "frase", "idioma": "en"}), _amostra(estratos={"forma": "lance"})]
    with pytest.raises(ValueError, match="^Cada estrato do cruzamento deve existir em todas as amostras e não se repetir.$"):
        inspect_sample_strata(data, intersection=cruzamento)


def test_inspection_report_in_full():
    from tradutor_pgn.human_evaluation import inspect_sample_strata
    data = [_amostra(estratos={"forma": "frase", "idioma": "en"}), _amostra(estratos={"forma": "lance"}),
            _amostra(original="p", estratos={"forma": "frase", "idioma": "es"}), _amostra(original="q", estratos={})]
    relatorio = inspect_sample_strata(data)
    assert relatorio == {
        "total": 4, "originais_distintos": 3, "amostras_com_original_repetido": 2, "ocorrencias_adicionais": 1,
        "estratos": {"forma": {"frase": 2, "lance": 1}, "idioma": {"en": 1, "es": 1}},
        "ausentes": {"forma": 1, "idioma": 2},
    }
    assert list(relatorio) == ["total", "originais_distintos", "amostras_com_original_repetido",
                               "ocorrencias_adicionais", "estratos", "ausentes"]
    assert inspect_sample_strata(data[::2], intersection=["idioma", "forma"])["cruzamento"] == {
        "estratos": ["idioma", "forma"],
        "observadas": [{"valores": ["en", "frase"], "total": 1}, {"valores": ["es", "frase"], "total": 1}],
        "combinacoes_ausentes": 0,
    }


@pytest.mark.parametrize("fichas", [
    None, [], {"versao": 2, "experimento": "e", "fichas": [{"id": "x", "aceita": None}]},
    {"versao": 1, "experimento": "", "fichas": [{"id": "x", "aceita": None}]},
    {"versao": 1, "experimento": 3, "fichas": [{"id": "x", "aceita": None}]},
    {"versao": 1, "experimento": "e", "fichas": []},
    {"versao": 1, "experimento": "e", "fichas": {"id": "x"}},
])
def test_blind_progress_refuses_a_bad_header(fichas):
    from tradutor_pgn.human_evaluation import blind_progress
    with pytest.raises(ValueError, match="^Fichas inválidas.$"):
        blind_progress(fichas)


@pytest.mark.parametrize("ficha", ["x", {"aceita": None}, {"id": "", "aceita": None}, {"id": 3, "aceita": None},
                                   {"id": "y", "aceita": "sim"}, {"id": "y"}])
def test_blind_progress_refuses_a_bad_card(ficha):
    from tradutor_pgn.human_evaluation import blind_progress
    with pytest.raises(ValueError, match="^Ficha repetida ou decisão inválida.$"):
        blind_progress({"versao": 1, "experimento": "e", "fichas": [{"id": "x", "aceita": True}, ficha]})


def test_blind_progress_counts_true_false_and_pending():
    from tradutor_pgn.human_evaluation import blind_progress
    fichas = [{"id": "a", "aceita": True}, {"id": "b", "aceita": False}, {"id": "c", "aceita": None}]
    assert blind_progress({"versao": 1, "experimento": "e", "fichas": fichas}) == {
        "total": 3, "avaliadas": 2, "pendentes": 1}


@pytest.mark.parametrize(("amostras", "mensagem"), [
    ([], "Forneça uma lista não vazia de amostras."),
    ([_amostra(), None], "Cada amostra deve ser um objeto."),
    ([_amostra(b=" ")], "Cada amostra exige original, a e b não vazios."),
    ([{"original": "o", "a": "A"}], "Cada amostra exige original, a e b não vazios."),
    ([_amostra(estratos={"forma": ""})], ESTRATOS),
    ([_amostra(estratos="forma")], ESTRATOS),
])
def test_preparation_names_each_refusal(amostras, mensagem):
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        prepare_evaluation(amostras, seed=1)


def test_preparation_draws_a_new_id_on_collision(monkeypatch):
    from tradutor_pgn import human_evaluation
    ids = iter(["exp", "c1", "c1", "c1", "c2"])
    monkeypatch.setattr(human_evaluation.secrets, "token_hex", lambda _n: next(ids))
    blind, key = prepare_evaluation([_amostra(estratos={})], seed=1)
    assert blind["experimento"] == key["experimento"] == "exp"
    assert sorted(key["fichas"]) == ["c1", "c2"]
    assert key["fichas"]["c1"] == {"par": 0, "motor": "a", "estratos": {},
                                   "hash": human_evaluation._fingerprint("o", "A")}
    assert key["fichas"]["c2"]["motor"] == "b"
    assert sorted(c["traducao"] for c in blind["fichas"]) == ["A", "B"]


def _par_avaliado():
    blind, key = prepare_evaluation(samples(), seed=3)
    for card in blind["fichas"]:
        card["aceita"] = True
    return blind, key


@pytest.mark.parametrize(("estrago", "mensagem"), [
    (lambda b, k: k.update(versao=2), "Fichas ou chave incompatíveis."),
    (lambda b, k: b.update(experimento=""), "Fichas ou chave incompatíveis."),
    (lambda b, k: b.update(fichas={}), "Fichas ou chave incompatíveis."),
    (lambda b, k: k.update(fichas=[]), "Fichas ou chave incompatíveis."),
    (lambda b, k: b["fichas"].__setitem__(0, "x"), "Ficha inválida."),
    (lambda b, k: b["fichas"][0].__setitem__("id", 7), "Ficha inválida."),
    (lambda b, k: k["fichas"].__setitem__(b["fichas"][0]["id"], "x"), "Chave inválida."),
    (lambda b, k: b["fichas"][0].__setitem__("original", None), "Texto alterado ou decisão inválida na ficha."),
    (lambda b, k: k["fichas"][b["fichas"][0]["id"]].__setitem__("par", -1), "Metadados inválidos na chave."),
    (lambda b, k: k["fichas"][b["fichas"][0]["id"]].__setitem__("par", True), "Metadados inválidos na chave."),
    (lambda b, k: k["fichas"][b["fichas"][0]["id"]].__setitem__("motor", "c"), "Metadados inválidos na chave."),
    (lambda b, k: k["fichas"][b["fichas"][0]["id"]].__setitem__("estratos", {"forma": ""}),
     "Metadados inválidos na chave."),
    (lambda b, k: k["fichas"][b["fichas"][0]["id"]].__setitem__("estratos", []), "Metadados inválidos na chave."),
    (lambda b, k: k["fichas"][b["fichas"][0]["id"]]["estratos"].__setitem__("forma", "outra"),
     "Par ou estratos inconsistentes na chave."),
    (lambda b, k: b["fichas"].pop(), "Fichas incompletas ou chave inconsistente."),
])
def test_report_names_each_refusal(estrago, mensagem):
    blind, key = _par_avaliado()
    estrago(blind, key)
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        evaluate(blind, key)


def test_report_accepts_strata_with_spaces_in_the_key():
    """A chave confere so que o texto nao e vazio: espaco basta (o preparo e mais estrito)."""
    blind, key = _par_avaliado()
    for meta in key["fichas"].values():
        meta["estratos"] = {"forma": " "}
    assert evaluate(blind, key)["estratos"] == {"forma": {" ": evaluate(blind, key)["global"]}}


def test_report_in_full_for_one_stratum():
    blind, key = prepare_evaluation([_amostra(original=str(i)) for i in range(4)], seed=2)
    escolhas = [(True, True), (False, False), (True, False), (None, True)]
    for card in blind["fichas"]:
        meta = key["fichas"][card["id"]]
        card["aceita"] = escolhas[meta["par"]][0 if meta["motor"] == "a" else 1]
    key["selecao"] = {}
    relatorio = evaluate(blind, key)
    margem = (2 * __import__("math").log(40) / 3) ** 0.5
    esperado = {
        "pares_completos": 3, "pares_pendentes": 1,
        "a": {"aceitas": 2, "total": 3, "taxa": 2 / 3, "intervalo_wilson_95": wilson_interval(2, 3)},
        "b": {"aceitas": 1, "total": 3, "taxa": 1 / 3, "intervalo_wilson_95": wilson_interval(1, 3)},
        "ambos_aceitos": 1, "ambos_rejeitados": 1, "fichas_avaliadas": 7, "fichas_pendentes": 1,
        "so_a": 1, "so_b": 0, "diferenca_a_menos_b": 1 / 3,
        "intervalo_diferenca_pareada_95": [max(-1.0, 1 / 3 - margem), min(1.0, 1 / 3 + margem)],
    }
    assert relatorio["global"] == esperado
    assert list(relatorio["global"]) == list(esperado)
    assert relatorio["estratos"] == {"forma": {"frase": esperado}}
    assert relatorio["avisos"] == ["O resultado global é não ponderado; o sorteio por estratos não garante representatividade."]


def test_report_without_complete_pairs_has_no_rates():
    blind, key = prepare_evaluation(samples(), seed=3)
    resumo = evaluate(blind, key)["global"]
    assert resumo["a"] == {"aceitas": 0, "total": 0, "taxa": None, "intervalo_wilson_95": None}
    assert resumo["diferenca_a_menos_b"] is None and resumo["intervalo_diferenca_pareada_95"] is None
    assert evaluate(blind, key)["avisos"] == []


# --------------------------------------------------------------- linha de comando


def _arquivos(tmp_path, dados=None):
    fonte, cego, chave = (tmp_path / nome for nome in ("dados.json", "cego.json", "chave.json"))
    fonte.write_text(json.dumps(samples() if dados is None else dados, ensure_ascii=False), encoding="utf-8")
    return fonte, cego, chave


@pytest.mark.parametrize(("extra", "mensagem"), [
    (["--estrato", "forma"], "Erro: Use --estrato e --por-estrato juntos.\n"),
    (["--por-estrato", "1"], "Erro: Use --estrato e --por-estrato juntos.\n"),
    (["--semente", "3"], "Erro: --semente exige seleção por estrato.\n"),
])
def test_main_refuses_half_a_selection(tmp_path, capsys, extra, mensagem):
    from tradutor_pgn.human_evaluation import main
    fonte, cego, chave = _arquivos(tmp_path)
    assert main(["preparar", str(fonte), str(cego), str(chave), *extra]) == 1
    assert capsys.readouterr() == ("", mensagem)
    assert not cego.exists() and not chave.exists()


def test_main_prepares_and_reports_in_process(tmp_path, capsys):
    from tradutor_pgn.human_evaluation import main
    fonte, cego, chave = _arquivos(tmp_path)
    assert main(["preparar", str(fonte), str(cego), str(chave)]) == 0
    assert capsys.readouterr().out == "Criadas 4 fichas. Guarde a chave separada do revisor.\n"
    assert "selecao" not in json.loads(chave.read_text(encoding="utf-8"))
    assert cego.read_text(encoding="utf-8").endswith("}\n")
    assert main(["progresso", str(cego)]) == 0
    assert json.loads(capsys.readouterr().out) == {"total": 4, "avaliadas": 0, "pendentes": 4}
    assert main(["relatorio", str(cego), str(chave)]) == 0
    assert json.loads(capsys.readouterr().out)["global"]["pares_pendentes"] == 2
    assert main(["inspecionar", str(fonte), "--estrato", "forma"]) == 0
    assert json.loads(capsys.readouterr().out)["cruzamento"]["combinacoes_ausentes"] == 0


def test_main_reports_errors_and_never_writes_both_files_to_one_path(tmp_path, capsys):
    from tradutor_pgn.human_evaluation import main
    fonte, cego, _chave = _arquivos(tmp_path)
    assert main(["preparar", str(fonte), str(cego), str(cego)]) == 1
    assert capsys.readouterr().err == "Erro: Os arquivos de fichas e chave devem ser diferentes.\n"
    assert not cego.exists()
    assert main(["relatorio", str(tmp_path / "nao.json"), str(fonte)]) == 1
    assert capsys.readouterr().err.startswith("Erro: ")
    fonte.write_text("[]", encoding="utf-8")
    assert main(["inspecionar", str(fonte)]) == 1
    assert capsys.readouterr().err == "Erro: Forneça uma lista não vazia de amostras.\n"


def test_main_records_the_population_before_the_selection(tmp_path, capsys):
    from tradutor_pgn.human_evaluation import main
    dados = [_amostra(original=str(i), estratos={"forma": "frase" if i < 3 else "lance"}) for i in range(5)]
    fonte, cego, chave = _arquivos(tmp_path, dados)
    assert main(["preparar", str(fonte), str(cego), str(chave), "--estrato", "forma", "--por-estrato", "2"]) == 0
    assert json.loads(chave.read_text(encoding="utf-8"))["selecao"] == {
        "estratos": ["forma"], "por_estrato": 2, "semente": None, "populacao": 5, "selecionadas": 4}


def test_a_failed_pair_removes_only_the_file_it_created(tmp_path):
    from tradutor_pgn.human_evaluation import _write_new_pair
    blind, key = tmp_path / "cego.json", tmp_path / "chave.json"
    key.write_text("preservar", encoding="utf-8")
    with pytest.raises(FileExistsError):
        _write_new_pair(str(blind), str(key), {"fichas": []}, {})
    assert not blind.exists()
    assert key.read_text(encoding="utf-8") == "preservar"
