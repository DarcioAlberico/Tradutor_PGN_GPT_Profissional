from pathlib import Path

from tradutor_pgn.translation_library import LibraryBundle, search_bundles


def samples():
    return [
        LibraryBundle(Path('Primeiro'), 'ready', source_language='en', target_language='pt', provider='libretranslate', created_at='2026-11-16T12:00:00+00:00'),
        LibraryBundle(Path('Segundo'), 'legacy', source_language='es', target_language='pt', provider='google', created_at='2026-10-01T12:00:00+00:00'),
        LibraryBundle(Path('Terceiro'), 'invalid'),
    ]


def test_search_source_operator_is_exact_and_combines_with_text():
    items = samples()
    assert search_bundles(items, 'origem:en primeiro') == [items[0]]
    assert search_bundles(items, 'origem:en segundo') == []
    assert search_bundles(items, 'origem:?') == [items[2]]


def test_search_target_operator_combines_with_existing_facet():
    items = samples()
    assert search_bundles(items, 'destino:pt', source='es') == [items[1]]
    assert search_bundles(items, 'destino:?') == [items[2]]


def test_search_provider_operator_is_case_insensitive_and_exact():
    items = samples()
    assert search_bundles(items, 'motor:LibreTranslate') == [items[0]]
    assert search_bundles(items, 'motor:google') == [items[1]]
    assert search_bundles(items, 'motor:?') == [items[2]]


def test_search_status_operator_accepts_portuguese_and_unknown_is_safe():
    items = samples()
    assert search_bundles(items, 'situação:com-manifesto') == [items[0]]
    assert search_bundles(items, 'situacao:sem-manifesto') == [items[1]]
    assert search_bundles(items, 'situacao:invalido') == [items[2]]
    assert search_bundles(items, 'situacao:inexistente') == []


def test_search_date_operator_supports_comparisons_and_unknown():
    items = samples()
    assert search_bundles(items, 'data:2026-11-16') == [items[0]]
    assert search_bundles(items, 'data:>=2026-11-01') == [items[0]]
    assert search_bundles(items, 'data:<2026-11-01') == [items[1]]
    assert search_bundles(items, 'data:?') == [items[2]]
    assert search_bundles(items, 'data:2026-99-01') == []

def test_operators_combine_and_contradictions_return_no_results():
    items = samples()
    assert search_bundles(items, 'origem:en destino:pt motor:libretranslate situacao:com-manifesto data:>=2026-11-01 data:<=2026-11-30') == [items[0]]
    assert search_bundles(items, 'origem:en origem:es') == []
    assert search_bundles(items, 'origem:en', source='es') == []


def test_invalid_dates_do_not_match_and_unknown_date_is_explicit():
    items = samples()
    assert search_bundles(items, 'data:>=2026-02-30') == []
    assert search_bundles(items, 'data:palavra') == []
    assert search_bundles(items, 'data:? destino:pt') == []


def test_search_remains_case_and_accent_insensitive():
    items = samples()
    assert search_bundles(items, 'SITUA\u00c7\u00c3O:INV\u00c1LIDO') == [items[2]]

def test_search_name_operator_restricts_to_folder_name():
    items = samples()
    assert search_bundles(items, 'nome:prime') == [items[0]]
    assert search_bundles(items, 'nome:google') == []


def test_search_original_filename_operator_and_missing():
    items = [LibraryBundle(Path('a'), 'ready', original=Path('Abertura Inglesa.pgn')),
             LibraryBundle(Path('b'), 'legacy')]
    assert search_bundles(items, 'original:inglesa') == [items[0]]
    assert search_bundles(items, 'original:?') == [items[1]]


def test_search_translated_filename_operator_and_missing():
    items = [LibraryBundle(Path('a'), 'ready', translated=Path('Abertura-BR.pgn')),
             LibraryBundle(Path('b'), 'legacy')]
    assert search_bundles(items, 'traduzido:-br') == [items[0]]
    assert search_bundles(items, 'traduzido:?') == [items[1]]


def test_search_language_operator_matches_either_side():
    items = samples()
    assert search_bundles(items, 'idioma:pt') == items[:2]
    assert search_bundles(items, 'idioma:en') == [items[0]]
    assert search_bundles(items, 'idioma:?') == [items[2]]


def test_search_date_can_match_year_or_month():
    items = samples()
    assert search_bundles(items, 'data:2026') == items[:2]
    assert search_bundles(items, 'data:2026-10') == [items[1]]
    assert search_bundles(items, 'data:2026-99') == []
    assert search_bundles(items, 'data:>=2026-10') == []


def test_date_comparisons_are_strict_or_inclusive_as_written():
    items = samples()
    assert search_bundles(items, 'data:>2026-11-16') == []
    assert search_bundles(items, 'data:>2026-11-15') == [items[0]]
    assert search_bundles(items, 'data:<=2026-10-01') == [items[1]]
    assert search_bundles(items, 'data:<2026-10-01') == []
    assert search_bundles(items, 'data:2026-02-30') == []


def test_date_prefix_never_matches_a_bundle_without_date():
    items = samples()
    assert search_bundles(items, 'data:2026-11') == [items[0]]
    assert search_bundles(items, 'data:2025') == []
    assert search_bundles([LibraryBundle(Path('Sem'), 'ready', created_at='ontem')], 'data:?') != []
    assert search_bundles([LibraryBundle(Path('Sem'), 'ready', created_at='ontem')], 'data:2026') == []
    impossible = LibraryBundle(Path('Mes13'), 'ready', created_at='2026-13-01T00:00:00+00:00')
    assert search_bundles([impossible], 'data:2026') == []
    assert search_bundles([impossible], 'data:?') == [impossible]


def test_operator_without_value_is_searched_as_plain_text():
    odd = LibraryBundle(Path('A'), 'ready', provider='motor:')
    plain = LibraryBundle(Path('B'), 'ready', provider='motor')
    assert search_bundles([odd, plain], 'motor:') == [odd]
    assert search_bundles([odd, plain], 'motor:?') == []
    assert search_bundles([odd, plain], 'MOTOR:Motor:') == [odd]


def test_metadata_operators_compare_the_whole_value():
    items = [LibraryBundle(Path('A'), 'ready', source_language='en', provider='google-gtx'),
             LibraryBundle(Path('B'), 'ready', source_language='en-us', provider='google')]
    assert search_bundles(items, 'motor:google') == [items[1]]
    assert search_bundles(items, 'origem:en') == [items[0]]
    assert search_bundles(items, 'idioma:en') == [items[0]]


def test_file_operators_are_accent_insensitive_substrings():
    item = LibraryBundle(Path('A'), 'ready', original=Path('Estratégia.pgn'), translated=Path('Estratégia-BR.pgn'))
    assert search_bundles([item], 'original:estrategia') == [item]
    assert search_bundles([item], 'traduzido:gia-br') == [item]
    assert search_bundles([item], 'original:-br') == []


def test_unknown_failures_operator_combines_with_text_and_facets():
    known = LibraryBundle(Path('Livro A'), 'ready', failed_comments=2)
    unknown = LibraryBundle(Path('Livro B'), 'legacy')
    assert search_bundles([known, unknown], 'livro falhas:?') == [unknown]
    assert search_bundles([known, unknown], 'falhas:?', 'ready') == []
    assert search_bundles([known, unknown], 'falhas:2 livro') == [known]
    assert search_bundles([known, unknown], 'falhas:<3', failures='with') == [known]
    assert search_bundles([known, unknown], '', failures='unknown') == [unknown]


def test_status_operator_accepts_every_documented_value():
    items = [LibraryBundle(Path(status), status) for status in ('ready', 'legacy', 'incomplete', 'invalid')]
    values = ('com-manifesto', 'sem-manifesto', 'incompleto', 'invalido')
    for item, value in zip(items, values):
        assert search_bundles(items, f'situacao:{value}') == [item]
    assert search_bundles(items, 'situacao:?') == []
