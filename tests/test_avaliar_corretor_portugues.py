"""O avaliador do corretor de portugues, com assistentes falsos e sem dicionario.

`evaluate_corpus` decide o portao linguistico: cada contagem do relatorio e
conferida aqui contra um corpus pequeno em que cada caso exercita um ramo
(acerto, correcao errada, faixa protegida, falha, modo errado, diagnostico).
"""

import json
from types import SimpleNamespace

import pytest

from ferramentas import avaliar_corretor_portugues as avaliador


def _gold(text, original, category, suggestions):
    start = text.index(original)
    return {"start": start, "end": start + len(original), "original": original,
            "category": category, "suggestions": suggestions}


def _issue(text, original, category, suggestions, rule="RULE_X", state="active", at=None):
    start = text.index(original) if at is None else at
    return SimpleNamespace(rule_id=rule, category=category, start=start, end=start + len(original),
                           original=original, suggestions=tuple(suggestions), state=state)


class _Result:
    def __init__(self, issues, mode="full", diagnostic=""):
        self.issues, self.mode, self.diagnostic = tuple(issues), mode, diagnostic

    def validate_for(self, request):
        pass


TA = "Eles tem casa."
POS = "Uma posiçao boa."
DUAS = "Eles tem uma posiçao."


def _corpus():
    return {"schema_version": 1, "cases": [
        {"id": "TA-004", "text": TA, "expected_issues": [_gold(TA, "tem", "VERBAL_AGREEMENT", ["têm"])]},
        {"id": "errada", "text": POS, "forbidden_ranges": [{"start": 0, "end": 3}],
         "expected_issues": [_gold(POS, "posiçao", "SPELLING", ["posição"])]},
        {"id": "quebra", "text": DUAS, "expected_issues": [_gold(DUAS, "tem", "VERBAL_AGREEMENT", ["têm"]),
                                                           _gold(DUAS, "posiçao", "SPELLING", ["posição"])]},
        {"id": "regra", "text": TA, "expected_issues": []},
        {"id": "modo", "text": DUAS, "expected_issues": [_gold(DUAS, "posiçao", "SPELLING", ["posição"])]},
        {"id": "diagnostico", "text": TA, "expected_issues": []},
    ]}


class _Scripted:
    """Uma resposta por caso, achada pelo texto e pela ordem das chamadas."""

    def __init__(self, full=True):
        self.calls = 0
        self.full = full
        self.counts = iter([{"VERBAL_AGREEMENT": 1, "GRAMMAR": 5},
                            {"VERBAL_AGREEMENT": 3, "SPELLING": 0, "GRAMMAR": 5, "PUNCTUATION": 2}])

    def normalization_counts(self):
        return next(self.counts)

    def analyze(self, request):
        self.calls += 1
        mode = "full" if self.full else "spelling_only"
        if self.calls == 1:
            return _Result([_issue(TA, "tem", "VERBAL_AGREEMENT", ["têm"], rule="VERB_OK"),
                            _issue(TA, "tem", "VERBAL_AGREEMENT", ["têm"], rule="VERB_DUP")], mode)
        if self.calls == 2:
            return _Result([_issue(POS, "posiçao", "SPELLING", ["posições"], rule="SPELL_BAD"),
                            _issue(POS, "Uma", "GRAMMAR", ["Um"], rule="UNSAFE"),
                            _issue(POS, "boa", "GRAMMAR", ["bom"], rule="HIDDEN", state="suppressed_by_glossary")], mode)
        if self.calls == 3:
            raise RuntimeError(request.text)
        if self.calls == 4:
            return _Result([_issue(TA, "tem", "GRAMMAR", ["x"], rule="bad id with spaces")], mode)
        if self.calls == 5:
            return _Result([_issue(DUAS, "posiçao", "SPELLING", ["posição"], rule="SPELL_OK")], "unavailable")
        return _Result([], mode, diagnostic="provider_timeout")


def _counts(expected, presented, tp):
    return {"expected": expected, "presented": presented, "true_positives": tp, "false_positives": presented - tp,
            "misses": expected - tp, "precision": tp / presented if presented else None,
            "recall": tp / expected if expected else None}


def test_full_report_counts_every_branch():
    report = avaliador.evaluate_corpus(_corpus(), _Scripted(), mode="full")
    by_category = {category: _counts(0, 0, 0) for category in
                   ("SPELLING", "NOMINAL_AGREEMENT", "VERBAL_AGREEMENT", "GRAMMAR", "PUNCTUATION", "REPEATED_WORD")}
    by_category["SPELLING"] = _counts(3, 2, 1)
    by_category["VERBAL_AGREEMENT"] = _counts(2, 2, 1)
    by_category["GRAMMAR"] = _counts(0, 1, 0)
    assert report == {
        "schema_version": 1, "mode": "full", "case_count": 6, "overall": _counts(5, 5, 2),
        "by_category": by_category, "protected_violations": 1, "failed_cases": 4,
        "spelling_suggestions": {"expected": 3, "with_suggestions": 2, "coverage": 2 / 3},
        "discarded_punctuation_only_agreement_alternatives": {"VERBAL_AGREEMENT": 2, "PUNCTUATION": 2},
        "gate": {"precision_minimum": .95, "recall_minimum": .80, "spelling_suggestions_minimum": .95,
                 "ta004_literal": False, "stable": False, "grammar_enabled_default": False},
        "cases": [
            {"id": "TA-004", "expected": 1, "presented": 2, "true_positive_rule_ids": ["VERB_OK"],
             "false_positive_rule_ids": ["VERB_DUP"], "missed_categories": [], "protected_violations": 0, "failed": False},
            {"id": "errada", "expected": 1, "presented": 2, "true_positive_rule_ids": [],
             "false_positive_rule_ids": ["SPELL_BAD", "UNSAFE"], "missed_categories": ["SPELLING"],
             "protected_violations": 1, "failed": False},
            {"id": "quebra", "expected": 2, "presented": 0, "true_positive_rule_ids": [], "false_positive_rule_ids": [],
             "missed_categories": ["SPELLING", "VERBAL_AGREEMENT"], "protected_violations": 0, "failed": True},
            {"id": "regra", "expected": 0, "presented": 0, "true_positive_rule_ids": [], "false_positive_rule_ids": [],
             "missed_categories": [], "protected_violations": 0, "failed": True},
            {"id": "modo", "expected": 1, "presented": 1, "true_positive_rule_ids": ["SPELL_OK"],
             "false_positive_rule_ids": [], "missed_categories": [], "protected_violations": 0, "failed": True},
            {"id": "diagnostico", "expected": 0, "presented": 0, "true_positive_rule_ids": [],
             "false_positive_rule_ids": [], "missed_categories": [], "protected_violations": 0, "failed": True},
        ],
    }
    serialized = json.dumps(report)
    for private in (TA, POS, "posições", "bad id with spaces", "provider_timeout"):
        assert private not in serialized


def test_spelling_mode_keeps_only_spelling_gold_and_expects_spelling_only_results():
    report = avaliador.evaluate_corpus(_corpus(), _Scripted(full=False), mode="spelling")
    assert [case["expected"] for case in report["cases"]] == [0, 1, 1, 0, 1, 0]
    assert [case["failed"] for case in report["cases"]] == [False, False, True, True, True, True]
    assert report["cases"][0]["false_positive_rule_ids"] == ["VERB_DUP", "VERB_OK"]
    assert report["gate"]["ta004_literal"] is False
    assert report["gate"]["stable"] is False


def _perfect_corpus(extra_case=None):
    cases = [{"id": "TA-004", "text": TA, "expected_issues": [_gold(TA, "tem", "VERBAL_AGREEMENT", ["têm"])]},
             {"id": "grafia", "text": POS, "expected_issues": [_gold(POS, "posiçao", "SPELLING", ["posição"])]}]
    return {"schema_version": 1, "cases": cases + ([extra_case] if extra_case else [])}


class _Perfect:
    def analyze(self, request):
        if request.text == TA:
            return _Result([_issue(TA, "tem", "VERBAL_AGREEMENT", ["têm"], rule="VERB")])
        if request.text == POS:
            return _Result([_issue(POS, "posiçao", "SPELLING", ["posição"], rule="SPELL")])
        return _Result([])


def test_a_perfect_full_replay_is_stable_and_has_no_normalization_report():
    report = avaliador.evaluate_corpus(_perfect_corpus(), _Perfect(), mode="full")
    assert report["gate"]["stable"] is True
    assert report["gate"]["ta004_literal"] is True
    assert report["overall"]["precision"] == report["overall"]["recall"] == 1.0
    assert report["spelling_suggestions"] == {"expected": 1, "with_suggestions": 1, "coverage": 1.0}
    assert report["discarded_punctuation_only_agreement_alternatives"] == {}


@pytest.mark.parametrize("extra,ta004", [
    ({"id": "sem-sugestao", "text": "Uma casa.", "expected_issues": [_gold("Uma casa.", "casa", "SPELLING", ["casas"])]}, True),
    ({"id": "falso", "text": "Uma casa.", "expected_issues": []}, True),
    (None, False),
])
def test_one_weak_spot_keeps_the_gate_closed(extra, ta004):
    class WithExtra(_Perfect):
        def analyze(self, request):
            if request.text == "Uma casa.":
                return _Result([_issue("Uma casa.", "casa", "GRAMMAR", [], rule="NOISE")])
            if request.text == TA and not ta004:
                return _Result([])
            return super().analyze(request)

    report = avaliador.evaluate_corpus(_perfect_corpus(extra), WithExtra(), mode="full")
    assert report["gate"]["stable"] is False
    assert report["gate"]["ta004_literal"] is ta004


def test_without_spelling_gold_coverage_is_none_and_the_gate_closed():
    corpus = {"schema_version": 1, "cases": [_perfect_corpus()["cases"][0]]}
    report = avaliador.evaluate_corpus(corpus, _Perfect(), mode="full")
    assert report["spelling_suggestions"] == {"expected": 0, "with_suggestions": 0, "coverage": None}
    assert report["gate"]["stable"] is False


@pytest.mark.parametrize("corpus,mode,message", [
    ({"schema_version": 1, "cases": []}, "grammar", "unsupported"),
    ({"schema_version": 2, "cases": []}, "full", "unsupported"),
    ({"schema_version": 1, "cases": [{"id": 7, "text": "x", "expected_issues": []}]}, "full", "unique strings"),
    ({"schema_version": 1, "cases": [{"id": "a", "text": "x", "expected_issues": []}] * 2}, "full", "unique strings"),
    ({"schema_version": 1, "cases": [{"id": "a", "text": "Uma casa.", "expected_issues": [
        {"start": 0, "end": 3, "original": "Duas", "category": "SPELLING", "suggestions": []}]}]}, "full", "gold span"),
])
def test_malformed_corpus_or_mode_is_refused(corpus, mode, message):
    with pytest.raises(ValueError, match=message):
        avaliador.evaluate_corpus(corpus, _Perfect(), mode=mode)


def test_benchmark_rejects_zero_repeats_and_reports_each_size(monkeypatch):
    with pytest.raises(ValueError, match="positive"):
        avaliador.benchmark_assistant({"cases": []}, _Perfect(), mode="spelling", repeats=0)
    clock = iter(range(100))
    monkeypatch.setattr(avaliador.time, "perf_counter", lambda: next(clock))
    seen = []

    class Service:
        def analyze(self, request):
            seen.append(request.text.count("\n") + 1)
            if len(seen) == 3:
                raise RuntimeError("falhou")
            return _Result([], "spelling_only", diagnostic="lento" if len(seen) == 6 else "")

    corpus = {"cases": [{"id": "a", "text": "Uma casa.", "expected_issues": []}]}
    report = avaliador.benchmark_assistant(corpus, Service(), mode="spelling", repeats=2)
    assert seen == [1, 1, 10, 10, 50, 50]
    assert report["sizes"] == {
        "small": {"samples": 2, "lines_per_comment": 1, "failed": 0, "p95_ms_per_comment": 1000,
                  "p95_ms_per_line": 1000, "target_met": False},
        "medium": {"samples": 2, "lines_per_comment": 10, "failed": 1, "p95_ms_per_comment": 1000,
                   "p95_ms_per_line": 100, "target_met": False},
        "large": {"samples": 2, "lines_per_comment": 50, "failed": 1, "p95_ms_per_comment": 1000,
                  "p95_ms_per_line": 20, "target_met": False},
    }
    assert (report["method"], report["cache_capacity"], report["repeats"]) == ("nearest_rank", 0, 2)


@pytest.mark.parametrize("mode,elapsed,met,result_mode", [
    ("spelling", 20, True, "spelling_only"), ("spelling", 21, False, "spelling_only"),
    ("full", 500, True, "full"), ("full", 501, False, "full"), ("full", 1, False, "spelling_only"),
])
def test_benchmark_targets_per_line_for_spelling_and_per_comment_for_full(monkeypatch, mode, elapsed, met, result_mode):
    clock = iter([0, elapsed / 1000] * 3)
    monkeypatch.setattr(avaliador.time, "perf_counter", lambda: next(clock))

    class Service:
        def analyze(self, request):
            return _Result([], result_mode)

    report = avaliador.benchmark_assistant({"cases": [{"id": "a", "text": "x"}]}, Service(), mode=mode, repeats=1)
    assert report["sizes"]["small"]["target_met"] is met

@pytest.mark.parametrize("issue,covered", [
    (_issue(POS, "posiçao", "SPELLING", ["posição"]), 1),
    (_issue(POS, "posiçao", "SPELLING", []), 0),
    (_issue(POS, "posiçao", "GRAMMAR", ["posição"]), 0),
    (_issue(POS, "boa", "SPELLING", ["bom"]), 0),
    (_issue(POS, "posiça", "SPELLING", ["posição"]), 0),
])
def test_spelling_coverage_needs_a_spelling_suggestion_on_the_exact_span(issue, covered):
    class One:
        def analyze(self, request):
            return _Result([issue], "spelling_only")

    corpus = {"schema_version": 1, "cases": [
        {"id": "a", "text": POS, "expected_issues": [_gold(POS, "posiçao", "SPELLING", ["posição"])]}]}
    report = avaliador.evaluate_corpus(corpus, One(), mode="spelling")
    assert report["spelling_suggestions"]["with_suggestions"] == covered
