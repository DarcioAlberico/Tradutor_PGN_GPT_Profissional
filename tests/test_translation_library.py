import json
from pathlib import Path

import pytest

from tradutor_pgn.translation_library import LibraryBundle, LibraryScanCanceled, list_bundles, search_bundles
from tradutor_pgn.translation_output import publish_translation_bundle


def make_bundle(tmp_path):
    source = tmp_path / "livro.pgn"
    source.write_text("original", encoding="utf8")
    def generate(path):
        Path(path).write_text("translated", encoding="utf8")
        return True
    root = tmp_path / "biblioteca"
    result = publish_translation_bundle(str(source), "pt", str(root), generate,
                                        source_language="en", provider="google-gtx")
    return root, Path(result.bundle_dir)


def test_list_reads_new_and_legacy_without_altering_files(tmp_path):
    root, bundle = make_bundle(tmp_path)
    legacy = root / "outro-BR"
    legacy.mkdir()
    (legacy / "outro.pgn").write_text("original", encoding="utf8")
    (legacy / "outro-BR.pgn").write_text("translated", encoding="utf8")
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    items = list_bundles(root)
    after = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after
    new = next(item for item in items if item.directory == bundle)
    old = next(item for item in items if item.directory == legacy)
    assert (new.status, new.source_language, new.target_language, new.provider) == ("ready", "en", "pt", "google-gtx")
    assert new.original.name == "livro.pgn" and new.translated.name == "livro-BR.pgn"
    assert old.status == "legacy" and old.target_language is None
    assert old.original.name == "outro.pgn" and old.translated.name == "outro-BR.pgn"
    assert [item.directory.name for item in search_bundles(items, "LIVRO")] == [bundle.name]
    assert [item.directory.name for item in search_bundles(items, status="legacy")] == [legacy.name]


@pytest.mark.parametrize("bad_path", ["../out.pgn", "C:\\out.pgn", "/out.pgn", "sub/file.pgn", "sub\\file.pgn", "file.pgn:stream.pgn", ".", ""])
def test_unsafe_manifest_paths_are_rejected(tmp_path, bad_path):
    root, bundle = make_bundle(tmp_path)
    file = bundle / "manifesto.json"
    manifest = json.loads(file.read_text(encoding="utf8"))
    manifest["files"]["original"]["path"] = bad_path
    file.write_text(json.dumps(manifest), encoding="utf8")
    item = list_bundles(root)[0]
    assert item.status == "invalid" and item.original is None and item.translated is None


def test_invalid_and_incomplete_packages_are_reported_and_staging_ignored(tmp_path):
    root, bundle = make_bundle(tmp_path)
    (bundle / "manifesto.json").write_text("{broken", encoding="utf8")
    missing = root / "missing-BR"
    missing.mkdir()
    (missing / "missing-BR.pgn").write_text("translated", encoding="utf8")
    (root / ".missing.tmp-abcd").mkdir()
    statuses = {item.directory.name: item.status for item in list_bundles(root)}
    assert statuses == {bundle.name: "invalid", "missing-BR": "incomplete"}


def test_missing_library_is_empty_without_creating_directory(tmp_path):
    path = tmp_path / "missing"
    assert list_bundles(path) == []
    assert not path.exists()


def test_library_scan_cancellation_never_returns_a_partial_list(tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    calls = 0
    def cancel():
        nonlocal calls
        calls += 1
        return calls >= 3
    with pytest.raises(LibraryScanCanceled):
        list_bundles(tmp_path, should_cancel=cancel)
    assert calls == 3


@pytest.mark.parametrize("mutation", ["version", "hash", "missing_file", "metadata"])
def test_invalid_metadata_and_missing_files_do_not_hide_other_bundles(tmp_path, mutation):
    root, bundle = make_bundle(tmp_path)
    file = bundle / "manifesto.json"
    manifest = json.loads(file.read_text(encoding="utf8"))
    if mutation == "version":
        manifest["schema_version"] = 99
    elif mutation == "hash":
        manifest["files"]["original"]["sha256"] = "bad"
    elif mutation == "metadata":
        manifest["execution_provider"] = {"unexpected": "object"}
    else:
        (bundle / manifest["files"]["original"]["path"]).unlink()
    file.write_text(json.dumps(manifest), encoding="utf8")
    other = root / "other-BR"
    other.mkdir()
    (other / "other.pgn").write_text("source", encoding="utf8")
    (other / "other-BR.pgn").write_text("translation", encoding="utf8")
    statuses = {item.directory.name: item.status for item in list_bundles(root)}
    assert statuses[bundle.name] == ("incomplete" if mutation == "missing_file" else "invalid")
    assert statuses[other.name] == "legacy"


def test_manifest_rejects_link_to_outside_bundle(tmp_path):
    root, bundle = make_bundle(tmp_path)
    file = bundle / "manifesto.json"
    manifest = json.loads(file.read_text(encoding="utf8"))
    link = bundle / "link.pgn"
    try:
        link.symlink_to(tmp_path / "livro.pgn")
    except (OSError, NotImplementedError):
        pytest.skip("criação de links simbólicos indisponível")
    manifest["files"]["original"]["path"] = link.name
    file.write_text(json.dumps(manifest), encoding="utf8")
    assert list_bundles(root)[0].status == "incomplete"


def _rewrite_manifest(bundle, change):
    file = bundle / "manifesto.json"
    manifest = json.loads(file.read_text(encoding="utf8"))
    change(manifest)
    file.write_text(json.dumps(manifest), encoding="utf8")


def _set(*keys_and_value):
    *keys, value = keys_and_value
    def change(manifest):
        target = manifest
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = value
    return change


@pytest.mark.parametrize("change", [
    ("schema_version", True), ("schema_version", "1"), ("schema_version", 2),
    ("files", []), ("files", "translation", "sha256", "A" * 64), ("files", "original", "sha256", 7),
    ("files", "original", "path", "livro.txt"),
    ("files", "original", "path", "LIVRO-br.pgn"),
    ("target_language", None), ("target_language", ""), ("created_at_utc", None),
    ("source_language", 3), ("created_at_utc", "2024-05-06T10:00:00"),
    ("created_at_utc", "ontem"), ("failed_comments", -1), ("failed_comments", True),
    ("failed_comments", "2"),
], ids=repr)
def test_manifest_rules_mark_the_bundle_invalid(tmp_path, change):
    root, bundle = make_bundle(tmp_path)
    _rewrite_manifest(bundle, _set(*change))
    assert list_bundles(root) == [LibraryBundle(bundle, "invalid")]


@pytest.mark.parametrize("payload", [b"[1, 2]", b"\xff\xfe", b"{" + b" " * (1024 * 1024) + b"}"],
                         ids=["lista", "nao-utf8", "grande"])
def test_unreadable_or_oversized_manifest_is_invalid(tmp_path, payload):
    root, bundle = make_bundle(tmp_path)
    (bundle / "manifesto.json").write_bytes(payload)
    assert list_bundles(root) == [LibraryBundle(bundle, "invalid")]


def test_valid_manifest_padded_past_the_limit_is_invalid(tmp_path):
    root, bundle = make_bundle(tmp_path)
    file = bundle / "manifesto.json"
    file.write_bytes(file.read_bytes() + b" " * (1024 * 1024))
    assert list_bundles(root) == [LibraryBundle(bundle, "invalid")]


def test_missing_file_wins_over_bad_metadata(tmp_path):
    root, bundle = make_bundle(tmp_path)
    _rewrite_manifest(bundle, _set("target_language", None))
    (bundle / "livro.pgn").unlink()
    assert list_bundles(root) == [LibraryBundle(bundle, "incomplete")]


def test_valid_manifest_exposes_every_field(tmp_path):
    root, bundle = make_bundle(tmp_path)
    _rewrite_manifest(bundle, _set("failed_comments", 3))
    _rewrite_manifest(bundle, _set("created_at_utc", "2024-05-06T10:00:00-03:00"))
    assert list_bundles(root) == [LibraryBundle(bundle, "ready", bundle / "livro.pgn", bundle / "livro-BR.pgn",
                                                "en", "pt", "google-gtx", "2024-05-06T10:00:00-03:00", 3)]


def test_legacy_folder_needs_exactly_two_pgns_one_named_after_it(tmp_path):
    root = tmp_path / "biblioteca"
    plans = {"certo-BR": ["certo.pgn", "CERTO-br.PGN", "notas.txt"], "tres-BR": ["a.pgn", "b.pgn", "tres-BR.pgn"],
             "sem-nome-BR": ["a.pgn", "b.pgn"], "so-um-BR": ["so-um-BR.pgn"]}
    for folder, files in plans.items():
        (root / folder).mkdir(parents=True)
        for name in files:
            (root / folder / name).write_text("x", encoding="utf8")
    (root / "pasta-pgn-BR").mkdir()
    (root / "pasta-pgn-BR" / "a.pgn").write_text("x", encoding="utf8")
    (root / "pasta-pgn-BR" / "pasta-pgn-BR.pgn").mkdir()
    found = {item.directory.name: (item.status, item.original and item.original.name,
                                   item.translated and item.translated.name) for item in list_bundles(root)}
    assert found == {"certo-BR": ("legacy", "certo.pgn", "CERTO-br.PGN"), "tres-BR": ("incomplete", None, None),
                     "sem-nome-BR": ("incomplete", None, None), "so-um-BR": ("incomplete", None, None),
                     "pasta-pgn-BR": ("incomplete", None, None)}


def test_legacy_folder_that_vanished_is_incomplete(tmp_path):
    from tradutor_pgn.translation_library import _legacy_bundle
    folder = tmp_path / "sumiu-BR"
    assert _legacy_bundle(folder) == LibraryBundle(folder, "incomplete")


def test_listing_skips_files_staging_and_quarantine_but_keeps_other_hidden_folders(tmp_path):
    from tradutor_pgn.translation_library import QUARANTINE_DIRNAME
    root = tmp_path / "biblioteca"
    for name in (".livro.tmp-1", QUARANTINE_DIRNAME, ".oculta", "b", "A"):
        (root / name).mkdir(parents=True)
    (root / "arquivo.pgn").write_text("x", encoding="utf8")
    assert [item.directory.name for item in list_bundles(root)] == [".oculta", "A", "b"]


def test_listing_reads_a_broken_manifest_instead_of_guessing_legacy(tmp_path):
    root = tmp_path / "biblioteca"
    folder = root / "livro-BR"
    folder.mkdir(parents=True)
    (folder / "livro.pgn").write_text("x", encoding="utf8")
    (folder / "livro-BR.pgn").write_text("x", encoding="utf8")
    (folder / "manifesto.json").write_text("{}", encoding="utf8")
    assert list_bundles(root) == [LibraryBundle(folder, "invalid")]
