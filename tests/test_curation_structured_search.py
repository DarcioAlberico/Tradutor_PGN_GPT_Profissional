import pytest

from tradutor_pgn.repeated_edits_window import filter_candidates


ITEMS = [
    {"old": "bispo rei", "new": "bispo do rei", "count": 12, "lines": 4,
     "rule_label": "automática", "rule_produces": "bispo do rei"},
    {"old": "torre", "new": "rei e torre", "count": 3, "lines": 2,
     "rule_label": "sugestão", "rule_produces": None, "ignored": True},
    {"old": "cavalo", "new": "peão", "count": 6, "lines": 1,
     "rule_label": "sem regra", "rule_produces": None, "deferred": True},
]


@pytest.mark.parametrize(("query", "expected"), [
    ('antes:"bispo rei"', [0]),
    ('depois:rei', [0, 1]),
    ('regra:sugestao', [1]),
    ('situacao:ignorada', [1]),
    ('situacao:adiada', [2]),
    ('situacao:ativa', [0]),
    ('frequencia:>=6', [0, 2]),
    ('comentarios:<3', [1, 2]),
    ('cobertura:sim', [0]),
    ('cobertura:nao', [1, 2]),
    ('-regra:sugestao frequencia:>=6', [0, 2]),
    ('frequencia:invalida', []),
    ('-frequencia:invalida', []),
    ('situacao:outra', []),
    ('cobertura:talvez', []),
])
def test_structured_curation_search(query, expected):
    actual = filter_candidates(ITEMS, query, show_ignored=True, show_deferred=True)
    assert actual == [ITEMS[i] for i in expected]


def test_curation_search_does_not_override_decision_visibility():
    assert filter_candidates(ITEMS, "situacao:ignorada") == []
    assert filter_candidates(ITEMS, "situacao:adiada", only_deferred=True) == [ITEMS[2]]
    assert filter_candidates(ITEMS, "antes:rei", show_ignored=True, minimum_count=10) == [ITEMS[0]]


def test_unknown_prefix_remains_literal():
    items = [{"old": "elo:2000", "new": "x"}]
    assert filter_candidates(items, "elo:2000") == items


def test_unknown_quoted_prefix_keeps_previous_word_matching():
    items = [{"old": 'foo:"bar', "new": 'baz"'}]
    assert filter_candidates(items, 'foo:"bar baz"') == items


def test_known_prefix_with_loose_quote_is_a_literal_not_a_negation():
    items = [{"old": '-antes:"bispo', "new": "x"}]
    assert filter_candidates(items, '-antes:"bispo') == items
    assert filter_candidates(items, '-antes:""') == []


def test_missing_comment_count_excludes_the_item_even_when_negated():
    items = [{"old": "a", "new": "b", "count": 2}, {"old": "c", "new": "d", "count": 2, "lines": 1}]
    assert filter_candidates(items, "comentarios:>=0") == [items[1]]
    assert filter_candidates(items, "-comentarios:>=5") == [items[1]]
    assert filter_candidates(items, "-frequencia:=2") == []


def test_quoted_choice_value_is_validated_after_unquoting():
    assert filter_candidates(ITEMS, 'situacao:"adiada"', show_deferred=True) == [ITEMS[2]]
    assert filter_candidates(ITEMS, 'cobertura:"talvez"', show_ignored=True, show_deferred=True) == []


def test_sort_by_replacement_is_accent_insensitive_and_deterministic():
    from tradutor_pgn.repeated_edits_window import sort_candidates
    entries = [{"old": "z", "new": "Árvore"}, {"old": "a", "new": "arvore"},
               {"old": "x", "new": "bispo"}]
    assert [item["old"] for item in sort_candidates(entries, "Depois A–Z")] == ["a", "z", "x"]
