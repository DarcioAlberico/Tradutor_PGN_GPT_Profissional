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


def test_visibility_flags_combine_per_decision():
    items = [make_item("normal"), make_item("adiada", deferred=True), make_item("ignorada", ignored=True)]

    def names(**flags):
        return [item["old"] for item in filter_candidates(items, **flags)]

    assert names(show_ignored=True, show_deferred=True) == ["normal", "adiada", "ignorada"]
    assert names(show_ignored=True) == ["normal", "ignorada"]
    assert names(only_ignored=True, show_deferred=True) == ["ignorada"]
    assert names(only_deferred=True, show_ignored=True) == ["adiada"]
    assert names(only_ignored=True, only_deferred=True) == []


def test_minimum_frequency_treats_a_missing_count_as_zero():
    items = [{"old": "sem contagem", "new": "b"}, make_item("com contagem")]
    assert [item["old"] for item in filter_candidates(items, minimum_count=1)] == ["com contagem"]
    assert [item["old"] for item in filter_candidates(items)] == ["sem contagem", "com contagem"]
