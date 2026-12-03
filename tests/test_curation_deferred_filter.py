from tradutor_pgn.repeated_edits_window import candidate_summary, describe_pair, filter_candidates


def make_item(old, *, deferred=False, ignored=False, rule=None):
    return {"old": old, "new": "b", "count": 5, "lines": 3, "rule_label": "sem regra",
            "rule_produces": rule, "deferred": deferred, "ignored": ignored}


def test_deferred_candidates_hidden_by_default_and_filterable():
    items = [make_item("normal"), make_item("adiada", deferred=True), make_item("ignorada", ignored=True)]
    assert [item["old"] for item in filter_candidates(items)] == ["normal"]
    assert [item["old"] for item in filter_candidates(items, show_deferred=True)] == ["normal", "adiada"]
    assert [item["old"] for item in filter_candidates(items, only_deferred=True)] == ["adiada"]
    assert [item["old"] for item in filter_candidates(items, only_ignored=True)] == ["ignorada"]


def test_deferred_filter_combines_with_search_frequency_and_coverage():
    items = [make_item("torre", deferred=True), make_item("dama", deferred=True),
             make_item("torre coberta", deferred=True, rule="b")]
    result = filter_candidates(items, "torre", only_deferred=True, uncovered_only=True, minimum_count=5)
    assert [item["old"] for item in result] == ["torre"]
    assert not filter_candidates(items, "torre", only_deferred=True, minimum_count=6)


def test_deferred_label_and_summary_are_explicit():
    item = make_item("torre", deferred=True)
    assert "adiada" in describe_pair(item)
    assert "adiada" in candidate_summary(item)
