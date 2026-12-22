"""A medicao das sugestoes progressivas, com dicionario, assistente e processo falsos.

Os tempos sao do relogio de verdade e nao se conferem; o que se prende e o que o
relatorio conta: quais palavras entram, quantas amostras, o estado final de
cada uma, quem estava quente, o resumo e o encerramento do processo.
"""

import hashlib
import json
from types import SimpleNamespace

import pytest

from ferramentas import medir_sugestoes_progressivas as medir

SUGESTOES = {"pesao": ("peão", "pesão"), "peao": ("peão", "pião", "pelo", "pegão", "peões"), "lento": ()}
TEXTOS = {"o pesao": [("SPELLING", "pesao")], "a peao bonita": [("SPELLING", "peao"), ("GRAMMAR", "a")],
          "limpo": [], "muito lento": [("SPELLING", "lento")]}


class Dicionario:
    def suggest(self, word):
        return iter(SUGESTOES[word])


class Assistente:
    def __init__(self, eventos):
        self.eventos = eventos

    def analyze_initial(self, request):
        issues = [SimpleNamespace(category=c, original=o) for c, o in TEXTOS[request.text]]
        return SimpleNamespace(issues=issues)

    def shutdown(self):
        self.eventos.append("assistant.shutdown")


class Servico:
    def __init__(self, eventos, suggestion_timeout):
        self.eventos = eventos
        self.timeout = suggestion_timeout
        self._process = None
        self._pending = []
        self.enviados = []
        self._thread = SimpleNamespace(join=lambda segundos: eventos.append(("join", segundos)))

    def submit(self, owner, word, callback):
        self.enviados.append((owner, word))
        self._pending.append(word)
        callback(SimpleNamespace(suggestions=(), state="loading"))
        if SUGESTOES[word]:
            callback(SimpleNamespace(suggestions=SUGESTOES[word][:1], state="partial"))
        callback(SimpleNamespace(suggestions=SUGESTOES[word], state="complete" if SUGESTOES[word] else "timed_out"))
        self._process = SimpleNamespace(is_alive=lambda: True)

    def shutdown(self):
        self.eventos.append("process.shutdown")


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    corpus = {"cases": [{"id": "TA-004", "text": "o pesao"}, {"id": "spelling-accent", "text": "a peao bonita"},
                        {"id": "limpo", "text": "limpo"}, {"id": "lento", "text": "muito lento"}]}
    arquivo = tmp_path / "corpus.json"
    arquivo.write_text(json.dumps(corpus), encoding="utf-8")
    eventos, servicos, bancadas = [], [], []

    def criar_servico(suggestion_timeout):
        servicos.append(Servico(eventos, suggestion_timeout))
        return servicos[-1]

    def bancada(corpus, assistant, *, mode, repeats):
        bancadas.append((type(assistant).__name__, getattr(assistant, "assistant", assistant), mode, repeats))
        return {"sizes": {"small": {"target_met": True, "samples": 1}, "large": {"target_met": False, "samples": 2}}}

    monkeypatch.setattr(medir, "DEFAULT_CORPUS", arquivo)
    monkeypatch.setattr(medir, "load_dictionary", lambda language: Dicionario())
    assistente = Assistente(eventos)
    monkeypatch.setattr(medir, "create_assistant", lambda: assistente)
    monkeypatch.setattr(medir, "SpellingSuggestionService", criar_servico)
    monkeypatch.setattr(medir, "benchmark_assistant", bancada)
    monkeypatch.setattr(medir.multiprocessing, "active_children", lambda: [1, 2])
    return SimpleNamespace(arquivo=arquivo, eventos=eventos, servicos=servicos, bancadas=bancadas, assistente=assistente)


def test_the_report_counts_samples_states_and_warmth(ambiente):
    report = medir.measure(repeats=2, include_baseline=True, budget_ms=1500)

    assert ambiente.servicos[0].timeout == 1.5
    assert report["corpus_sha256"] == hashlib.sha256(ambiente.arquivo.read_bytes()).hexdigest()
    assert {k: report[k] for k in ("repeats", "suggestion_cpu_budget_ms", "startup_budget_ms", "maximum_children",
                                   "maximum_pending", "maximum_token_codepoints")} == {
        "repeats": 2, "suggestion_cpu_budget_ms": 1500, "startup_budget_ms": 10000, "maximum_children": 1,
        "maximum_pending": 8, "maximum_token_codepoints": 128}
    assert ambiente.bancadas == [("Assistente", ambiente.assistente, "spelling", 2),
                                 ("_Initial", ambiente.assistente, "spelling", 2)]
    assert report["legacy_complete"]["sizes"]["small"] == {"target_met": True, "samples": 1}
    assert report["initial_detection_stage_only"] == {"sizes": {"small": {"samples": 1}, "large": {"samples": 2}}}

    primeiro = report["in_process_first_yield"]
    assert (primeiro["samples"], primeiro["thread_cancellation_is_hard_bound"]) == (6, False)
    assert primeiro["direct_p95_ms"] >= 0 and primeiro["thread_p95_ms"] >= 0

    aquecimento = report["process_cold_warmup"]
    assert (aquecimento["case_id"], aquecimento["warm_child_at_submit"], aquecimento["terminal_state"],
            aquecimento["option_count"]) == ("spelling-accent-warmup", False, "complete", 5)
    linhas = report["bounded_process_samples"]
    assert [(r["case_id"], r["warm_child_at_submit"], r["terminal_state"], r["option_count"], r["first_option_ms"] is None)
            for r in linhas] == [("TA-004", True, "complete", 2, False), ("spelling-accent", True, "complete", 5, False),
                                 ("lento", True, "timed_out", 0, True)] * 2

    resumo = report["bounded_process_summary"]
    assert (resumo["samples"], resumo["with_first"], resumo["timeouts"]) == (6, 4, 2)
    assert resumo["cold"] == {"samples": 0, "min_ms": None, "median_ms": None, "max_ms": None, "p95_ms": None}
    assert resumo["warm"]["samples"] == 4
    assert resumo["warm"]["min_ms"] <= resumo["warm"]["median_ms"] <= resumo["warm"]["max_ms"]
    assert resumo["first_option_p95_ms"] == resumo["warm"]["p95_ms"]
    assert resumo["first_option_with_initial_startup_p95_ms"] >= 0

    rajada = report["two_window_fifo_burst"]
    assert (rajada["second_owner_submissions"], rajada["peak_children"], rajada["peak_pending"]) == (30, 2, 1 + 6 + 1 + 30)
    assert {dono: (v["terminal_state"], v["option_count"]) for dono, v in rajada["owners"].items()} == {
        "one": ("complete", 2), "two": ("complete", 5)}
    assert "first_option_after_submit_ms" in rajada["owners"]["two"]
    enviados = ambiente.servicos[0].enviados
    assert enviados[:8] == [("measurement", "peao"), *[("measurement", w) for w in ("pesao", "peao", "lento")] * 2,
                            ("one", "pesao")]
    assert enviados[8:] == [("two", "peao")] * 30
    assert ambiente.eventos[-3:] == ["process.shutdown", ("join", 3), "assistant.shutdown"]


def test_without_baseline_there_is_no_legacy_report(ambiente):
    report = medir.measure(repeats=1, include_baseline=False)
    assert "legacy_complete" not in report
    assert [b[0] for b in ambiente.bancadas] == ["_Initial"]
    assert ambiente.servicos[0].timeout == 3.0
    assert report["in_process_first_yield"]["samples"] == 3


def test_a_failure_midway_still_shuts_everything_down(ambiente, monkeypatch):
    ambiente.arquivo.write_text(json.dumps({"cases": [{"id": "limpo", "text": "limpo"}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        medir.measure(repeats=1, include_baseline=False)
    assert ambiente.eventos == ["process.shutdown", ("join", 3), "assistant.shutdown"]


def test_a_missing_dictionary_is_refused_before_anything_starts(ambiente, monkeypatch):
    monkeypatch.setattr(medir, "load_dictionary", lambda language: None)
    with pytest.raises(RuntimeError, match="dictionary"):
        medir.measure(repeats=1, include_baseline=False)
    assert ambiente.servicos == [] and ambiente.eventos == []


def _main(monkeypatch, *argumentos):
    monkeypatch.setattr(medir.sys, "argv", ["medir", *map(str, argumentos)])
    return medir.main()


def test_the_command_writes_and_prints_the_same_report(ambiente, monkeypatch, tmp_path, capsys):
    saida = tmp_path / "relatorios/novo/medida.json"
    assert _main(monkeypatch, "--output", saida, "--repeats", 3, "--budget-ms", 1500, "--include-baseline") == 0
    report = json.loads(saida.read_text(encoding="utf-8"))
    assert json.loads(capsys.readouterr().out) == report
    assert (report["repeats"], report["suggestion_cpu_budget_ms"]) == (3, 1500)
    assert "legacy_complete" in report and len(report["bounded_process_samples"]) == 9

    assert _main(monkeypatch, "--output", saida) == 0
    report = json.loads(saida.read_text(encoding="utf-8"))
    assert (report["repeats"], report["suggestion_cpu_budget_ms"]) == (2, 3000)
    assert "legacy_complete" not in report


def test_the_command_refuses_zero_repeats_before_measuring(ambiente, monkeypatch, tmp_path, capsys):
    assert _main(monkeypatch, "--output", tmp_path / "medida.json", "--repeats", 0) == 1
    assert json.loads(capsys.readouterr().out)["failed"] is True
    assert ambiente.servicos == [] and not (tmp_path / "medida.json").exists()


def test_a_failed_command_never_prints_the_analysed_text(ambiente, monkeypatch, tmp_path, capsys):
    def falhar(request):
        raise RuntimeError(f"texto privado: {request.text}")

    monkeypatch.setattr(ambiente.assistente, "analyze_initial", falhar)
    assert _main(monkeypatch, "--output", tmp_path / "medida.json") == 1
    impresso = capsys.readouterr()
    assert json.loads(impresso.out) == {
        "failed": True, "diagnostic": "progressive_measurement_failed_no_payload"}
    assert impresso.err == "" and not (tmp_path / "medida.json").exists()
    assert ambiente.eventos == ["process.shutdown", ("join", 3), "assistant.shutdown"]
