from tradutor_pgn import repeated_edits_window


def test_summary_includes_pair_frequency_rule_and_ignored_status():
    item = {"old": "o jogo", "new": "a partida", "count": 12, "lines": 5,
            "rule_label": "sugestão", "ignored": True}
    result = repeated_edits_window.candidate_summary(item)
    assert "o jogo" in result and "a partida" in result
    assert "12" in result and "5" in result
    assert "sugestão" in result and "ignorada" in result


def test_summary_does_not_treat_unmarked_candidate_as_ignored():
    result = repeated_edits_window.candidate_summary(
        {"old": "a", "new": "b", "count": 2, "lines": 1, "rule_label": "sem regra"}
    )
    assert "ignorada" not in result


def test_filtered_summary_counts_candidates_without_disclosing_text():
    from tradutor_pgn.repeated_edits_window import format_filtered_candidate_summary
    items = [
        {"old": "secreto A", "new": "secreto B", "count": 10, "lines": 3, "rule_produces": None},
        {"old": "outro", "new": "novo", "count": 5, "lines": 2, "rule_produces": "novo", "deferred": True},
        {"old": "x", "new": "y", "count": 3, "lines": 1, "rule_produces": None, "ignored": True},
    ]
    summary = format_filtered_candidate_summary(items)
    assert "3 troca(s)" in summary
    assert "18 ocorrência(s)" in summary
    assert "1 adiada(s)" in summary and "1 ignorada(s)" in summary
    assert "1 com regra correspondente" in summary
    assert "secreto" not in summary
    assert "podem se sobrepor" in summary


def test_summary_does_not_claim_decisions_when_state_is_unavailable():
    from tradutor_pgn.repeated_edits_window import format_filtered_candidate_summary
    item = {"old": "a", "new": "b", "count": 1, "lines": 1}
    assert "Decisões de curadoria indisponíveis" in format_filtered_candidate_summary([item], decisions_available=False)


def test_filtered_pairs_export_is_bounded_and_marks_truncation():
    from tradutor_pgn.repeated_edits_window import format_filtered_candidate_pairs
    items = [{"old": "a" * 260, "new": "b\nlinha", "count": 5, "lines": 2} for _ in range(205)]
    text = format_filtered_candidate_pairs(items)
    assert "205 troca(s)" in text
    assert "200" in text and "5 não exibida(s)" in text
    assert "[texto truncado]" in text
    assert "b\\nlinha" in text
    assert "a" * 260 not in text
