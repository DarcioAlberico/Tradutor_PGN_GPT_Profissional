import pytest

from tradutor_pgn.glossary_editor import glossary_filter_indices


ENTRIES = [
    ("exchange variation", "variante das trocas", "automatic", 5, "en>pt"),
    ("rook exchange", "troca de torre", "suggestion", -2, "fr>pt"),
    ("bispo", "exchange variation", "cleanup", 0, ""),
]


@pytest.mark.parametrize(("query", "expected"), [
    ("original:exchange", [0, 1]),
    ("substituição:exchange", [2]),
    ("tipo:automatica", [0]),
    ("escopo:fr>pt", [1]),
    ("prioridade:>=0", [0, 2]),
    ("original:\"exchange variation\"", [0]),
    ("exchange -tipo:sugestao", [0, 2]),
    ("prioridade:<0", [1]),
    ("prioridade:=0", [2]),
    ("prioridade:5", [0]),
    ("prioridade:<=-2", [1]),
    ("escopo:*", [2]),
    ("prioridade:invalida", []),
    ("-prioridade:invalida", []),
    ("original:\"exchange", []),
    ("-original:exchange", [2]),
    ("-escopo:*", [0, 1]),
    ("substituição:\"das trocas\"", [0]),
    ("tipo:\"limpeza\"", [2]),
])
def test_structured_glossary_search(query, expected):
    assert glossary_filter_indices(ENTRIES, query) == expected


def test_stray_quote_turns_a_field_operator_into_literal_text():
    entries = [('a"b', "x", "automatic"), ("c", 'original:a"b', "automatic")]
    assert glossary_filter_indices(entries, 'original:a"b') == [1]
    assert glossary_filter_indices(entries, 'original:""') == []


def test_structured_search_combines_with_existing_facets_and_diagnostics():
    diagnostics = [[], ["Entrada duplicada."], []]
    assert glossary_filter_indices(ENTRIES, "original:exchange", "Duplicadas", diagnostics,
                                   rule_type="suggestion", scope_filter="specific") == [1]


def test_unknown_prefix_and_plain_words_keep_existing_literal_search():
    entries = [("elo:2000", "caminho com aspas", "automatic")]
    assert glossary_filter_indices(entries, "elo:2000") == [0]
    assert glossary_filter_indices(ENTRIES, "exchange trocas") == [0]


@pytest.mark.parametrize(("query", "expected"), [
    ("diagnóstico:duplicada", [1]),
    ("diagnostico:conflito", [1, 2]),
    ("diagnostico:aviso", [1, 2]),
    ("diagnostico:sem-aviso", [0]),
    ("diagnostico:conflito -diagnostico:duplicada", [2]),
    ("original:exchange diagnostico:duplicada", [1]),
    ("diagnostico:desconhecido", []),
    ("-diagnostico:desconhecido", []),
])
def test_structured_search_can_combine_diagnostic_facets(query, expected):
    diagnostics = [[], ["Entrada duplicada.", "Mesmo original com substituição diferente."],
                   ["Mesmo original com substituição diferente."]]
    assert glossary_filter_indices(ENTRIES, query, diagnostics=diagnostics) == expected


def test_diagnostic_search_computes_conflicts_when_no_snapshot_is_supplied():
    entries = [("rook", "torre", "suggestion"), ("rook", "castelo", "suggestion")]
    assert glossary_filter_indices(entries, "diagnostico:conflito") == [0, 1]


def test_diagnostic_counts_can_summarize_only_filtered_rules():
    from tradutor_pgn.glossary_editor import glossary_counts
    warnings = [[], ["Entrada duplicada.", "Mesmo original com substituição diferente."],
                ["Mesmo original com substituição diferente."]]
    assert glossary_counts(ENTRIES, warnings, indices=[0, 2]) == {
        "total": 2, "duplicates": 0, "conflicts": 1, "invalid": 1,
    }


def test_filtered_summary_counts_types_scope_and_priority_without_rule_text():
    from tradutor_pgn.glossary_editor import format_filtered_glossary_summary
    diagnostics = [[], ["Entrada duplicada."], ["Aviso qualquer"]]
    result = format_filtered_glossary_summary(ENTRIES, [0, 1], diagnostics)
    assert "2 regras" in result
    assert "Automáticas: 1" in result and "Sugestões: 1" in result
    assert "Globais: 0" in result and "Específicos: 2" in result
    assert "Positivas: 1" in result and "Negativas: 1" in result
    assert "Duplicadas: 1" in result
    assert "exchange variation" not in result


def test_diagnostic_validation_distinguishes_conflicts_from_field_warnings():
    diagnostics = [[], ["Entrada duplicada.", "Mesmo original com substituição diferente."],
                   ["Texto original vazio.", "Mesmo original com substituição diferente."]]
    assert glossary_filter_indices(ENTRIES, "diagnóstico:validação", diagnostics=diagnostics) == [2]
    assert glossary_filter_indices(ENTRIES, "-diagnóstico:validação", diagnostics=diagnostics) == [0, 1]
