"""Configuracoes, caminhos de dados, primeira execucao e versao.

Parte da divisao de `test_core.py` (ROADMAP 28.11); ver `tests/helpers.py`."""

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
import unittest.mock
from pathlib import Path

import tradutor_pgn
from tradutor_pgn import settings as settings_module
from tradutor_pgn import (
    api_keys,
    app_paths,
    db_tools,
    first_run,
    glossario,
    settings,
)
from tradutor_pgn.database import (
    initialize_database,
    save_translation,
)
from tradutor_pgn import chess_terms
from tradutor_pgn.edit_window import safe_geometry
from tradutor_pgn.failed_runs import load_failed_run
from tradutor_pgn.settings import (
    MAIN_WINDOW_DEFAULTS,
    MAIN_WINDOW_KEY,
    read_main_window_settings,
    write_main_window_settings,
    clear_editor_draft,
    get_editor_draft,
    load_settings,
    save_settings,
    set_editor_draft,
    update_settings,
)
from tradutor_pgn import (
    pgn_spellcheck,
)
from helpers import setup_module_sandbox, teardown_module_sandbox
from helpers import (
    FakeWindow,
)


def setUpModule():
    setup_module_sandbox()


def tearDownModule():
    teardown_module_sandbox()


class DefaultPathSafetyTests(unittest.TestCase):
    def test_default_glossary_path_is_never_the_real_project_file(self):
        # Se esta protecao cair, um teste distraido apaga o glossario do usuario.
        caminho = Path(glossario._default_substitutions_path()).resolve()
        projeto = Path(__file__).resolve().parent.parent / "Substituicoes.txt"
        self.assertNotEqual(caminho, projeto.resolve())
        self.assertIn("glossario-sandbox-", str(caminho))


class WritingSettingsTests(unittest.TestCase):
    def test_old_settings_upgrade_and_legacy_write_preserve_user_data(self):
        # A destructive migration or whole-file overwrite would lose these
        # unrelated keys. Simulate an older version updating just its section.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            legacy = {
                "editor_drafts": {"book": {"text": "rascunho preservado"}},
                "output": {"utf8_bom": True},
                "future_section": {"nested": [1, "valor", None]},
            }
            save_settings(legacy, path)
            original = path.read_bytes()
            defaults = settings.read_writing_settings(load_settings(path))
            self.assertTrue(defaults["spelling_enabled"])
            self.assertFalse(defaults["grammar_enabled"])
            self.assertEqual(path.read_bytes(), original)
            settings.write_writing_settings({}, path)
            for key, value in legacy.items():
                self.assertEqual(load_settings(path)[key], value)
            update_settings(lambda data: data.update({"legacy_window": {"width": 900}}), path)
            reopened = load_settings(path)
            self.assertEqual(settings.read_writing_settings(reopened), defaults)
            self.assertEqual(reopened["legacy_window"], {"width": 900})
            for key, value in legacy.items():
                self.assertEqual(reopened[key], value)

    def test_category_patches_merge_under_lock_without_erasing_drafts_or_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings.save_settings({"editor_drafts": {"d": "vivo"}, "writing_assistant": {"disabled_rule_ids": ["RULE"]}}, path)
            start = threading.Barrier(3)
            failures = []
            def change(category):
                try:
                    start.wait(timeout=5)
                    settings.write_settings_sections({}, path, writing_category_changes={category: False})
                except Exception as exc:
                    failures.append(exc)
            workers = [threading.Thread(target=change, args=(category,)) for category in ("SPELLING", "PUNCTUATION")]
            for worker in workers:
                worker.start()
            start.wait(timeout=5)
            for worker in workers:
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
            self.assertEqual(failures, [])
            disk = settings.load_settings(path)
            self.assertEqual(disk["writing_assistant"]["visible_categories"], ["NOMINAL_AGREEMENT", "VERBAL_AGREEMENT", "GRAMMAR", "REPEATED_WORD"])
            self.assertEqual(disk["writing_assistant"]["disabled_rule_ids"], ["RULE"])
            self.assertEqual(disk["editor_drafts"], {"d": "vivo"})
            before = path.read_bytes()
            revision = settings.writing_settings_revision()
            with unittest.mock.patch.object(settings.os, "replace", side_effect=PermissionError("busy")):
                with self.assertRaises(PermissionError):
                    settings.write_settings_sections({}, path, writing_category_changes={"SPELLING": True})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(settings.writing_settings_revision(), revision)

    def test_category_changes_create_the_section_and_ignore_unknown_or_non_boolean_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings.save_settings({"writing_assistant": "estragado", "output": {"utf8_bom": True}}, path)
            gravadas = settings.write_settings_sections(
                {"output": {"wrap_columns": 0}}, path,
                writing_category_changes={"SPELLING": False, "GRAMMAR": 0, "INVENTADA": False,
                                          "REPEATED_WORD": False})
            esperado = [category for category in self.CATEGORIES if category not in ("SPELLING", "REPEATED_WORD")]
            self.assertEqual(gravadas, {"output": {"utf8_bom": True, "wrap_columns": 0},
                                        "writing_assistant": {"visible_categories": esperado}})
            gravadas = settings.write_settings_sections({}, path, writing_category_changes={"REPEATED_WORD": True})
            self.assertEqual(gravadas["writing_assistant"]["visible_categories"],
                             [category for category in self.CATEGORIES if category != "SPELLING"])
            self.assertEqual(settings.load_settings(path)["writing_assistant"],
                             {"visible_categories": [category for category in self.CATEGORIES if category != "SPELLING"]})
            self.assertEqual(settings.write_settings_sections({}, path, writing_category_changes={}), {})

    def test_rule_mutations_merge_concurrent_updates_and_publish_only_after_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings.save_settings({"editor_drafts": {"d": "vivo"}}, path)
            revision = settings.writing_settings_revision()
            barrier = threading.Barrier(3)
            errors = []
            def disable(rule):
                try:
                    barrier.wait(timeout=5)
                    settings.change_disabled_writing_rules(disable={rule: "Nome estático"}, path=path)
                except Exception as exc:
                    errors.append(exc)
            workers = [threading.Thread(target=disable, args=(rule,)) for rule in ("A", "B")]
            for worker in workers:
                worker.start()
            barrier.wait(timeout=5)
            for worker in workers:
                worker.join(timeout=5)
            self.assertEqual(errors, [])
            disk = settings.load_settings(path)
            self.assertEqual(disk["writing_assistant"]["disabled_rule_ids"], ["A", "B"])
            self.assertEqual(disk["editor_drafts"], {"d": "vivo"})
            self.assertGreater(settings.writing_settings_revision(), revision)
            settings.change_disabled_writing_rules(enable=["A"], path=path)
            self.assertEqual(settings.read_writing_settings(settings.load_settings(path))["disabled_rule_ids"], ["B"])
            before = path.read_bytes()
            revision = settings.writing_settings_revision()
            with unittest.mock.patch.object(settings.os, "replace", side_effect=PermissionError("busy")):
                with self.assertRaises(PermissionError):
                    settings.change_disabled_writing_rules(enable_all=True, path=path)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(settings.writing_settings_revision(), revision)

    CATEGORIES = [
        "SPELLING", "NOMINAL_AGREEMENT", "VERBAL_AGREEMENT", "GRAMMAR",
        "PUNCTUATION", "REPEATED_WORD",
    ]

    def test_old_or_malformed_settings_use_safe_defaults(self):
        expected = {
            "spelling_enabled": True,
            "grammar_enabled": False,
            "visible_categories": self.CATEGORIES,
            "disabled_rule_ids": [],
        }
        for stored in ({}, None, [], {"writing_assistant": None},
                       {"writing_assistant": ["SPELLING"]},
                       {"writing_assistant": {
                           "spelling_enabled": 0, "grammar_enabled": "true",
                           "visible_categories": "SPELLING", "disabled_rule_ids": {},
                       }}):
            with self.subTest(stored=stored):
                self.assertEqual(settings.read_writing_settings(stored), expected)

    def test_preferences_are_validated_and_canonical_without_mutating_source(self):
        stored = {"writing_assistant": {
            "spelling_enabled": False,
            "grammar_enabled": True,
            "visible_categories": ["REPEATED_WORD", "SPELLING", "UNKNOWN", "SPELLING", {}, 3],
            "disabled_rule_ids": [" Z_RULE ", "A_RULE", "Z_RULE", "a_rule", "", " ", None, 3],
            "unknown_future_option": True,
        }}
        before = json.loads(json.dumps(stored))
        self.assertEqual(settings.read_writing_settings(stored), {
            "spelling_enabled": False,
            "grammar_enabled": True,
            "visible_categories": ["SPELLING", "REPEATED_WORD"],
            "disabled_rule_ids": ["A_RULE", "Z_RULE", "a_rule"],
        })
        self.assertEqual(stored, before)

    def test_empty_lists_are_preserved_and_read_results_are_independent(self):
        source = {"writing_assistant": {"visible_categories": [], "disabled_rule_ids": ["RULE"]}}
        result = settings.read_writing_settings(source)
        self.assertEqual(result["visible_categories"], [])
        result["visible_categories"].append("SPELLING")
        result["disabled_rule_ids"].clear()
        self.assertEqual(settings.read_writing_settings(source)["disabled_rule_ids"], ["RULE"])
        self.assertEqual(source["writing_assistant"]["visible_categories"], [])
        defaults = settings.read_writing_settings({})
        defaults["visible_categories"].clear()
        defaults["disabled_rule_ids"].append("RULE")
        self.assertEqual(settings.read_writing_settings({})["visible_categories"], self.CATEGORIES)
        self.assertEqual(settings.read_writing_settings({})["disabled_rule_ids"], [])

    def test_writes_validate_values_and_preserve_other_sections_and_omitted_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            save_settings({
                "editor_drafts": {"draft": {"text": "rascunho"}},
                "output": {"utf8_bom": True},
                "writing_assistant": {"spelling_enabled": False, "future_option": 42},
            }, path)
            result = settings.write_writing_settings({
                "grammar_enabled": True,
                "visible_categories": ["GRAMMAR", "SPELLING", "GRAMMAR"],
                "disabled_rule_ids": [" B ", "A", "A"],
                "words": ["NEVER_STORE_PERSONAL_WORDS_HERE"],
            }, path)
            self.assertEqual(result, {
                "spelling_enabled": False, "grammar_enabled": True,
                "visible_categories": ["SPELLING", "GRAMMAR"],
                "disabled_rule_ids": ["A", "B"],
            })
            disk = load_settings(path)
            self.assertEqual(disk["editor_drafts"], {"draft": {"text": "rascunho"}})
            self.assertEqual(disk["output"], {"utf8_bom": True})
            self.assertEqual(disk["writing_assistant"], {**result, "future_option": 42})
            self.assertNotIn("words", disk["writing_assistant"])
            settings.write_writing_settings({"grammar_enabled": "false"}, path)
            self.assertFalse(settings.read_writing_settings(load_settings(path))["grammar_enabled"])

    def test_concurrent_writing_and_other_section_updates_do_not_erase_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            start = threading.Barrier(3)
            failures = []

            def change(values):
                try:
                    start.wait(timeout=5)
                    settings.write_writing_settings(values, path)
                except Exception as exc:
                    failures.append(exc)

            workers = [
                threading.Thread(target=change, args=({"grammar_enabled": True},)),
                threading.Thread(target=change, args=({"disabled_rule_ids": ["RULE"]},)),
            ]
            for worker in workers:
                worker.start()
            start.wait(timeout=5)
            settings.write_settings_sections({"output": {"utf8_bom": True}}, path)
            for worker in workers:
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
            self.assertEqual(failures, [])
            disk = load_settings(path)
            self.assertTrue(disk["output"]["utf8_bom"])
            self.assertEqual(settings.read_writing_settings(disk), {
                "spelling_enabled": True, "grammar_enabled": True,
                "visible_categories": self.CATEGORIES, "disabled_rule_ids": ["RULE"],
            })


class SettingsTests(unittest.TestCase):
    def test_safe_geometry_clamps_negative_saved_position(self):
        self.assertEqual(
            safe_geometry(FakeWindow(), "1360x705+-71+28"),
            "1360x705+0+28",
        )
        self.assertEqual(
            safe_geometry(FakeWindow(width=1000, height=700), "1360x900+50+-20"),
            "1000x700+0+0",
        )

    def test_settings_round_trip_and_invalid_file_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            data = {
                "editor": {
                    "font_size": 15,
                    "status_filter": "Pendentes",
                    "geometry": "1180x720+10+20",
                    "main_sash_y": 260,
                    "bottom_sash_x": 760,
                }
            }

            save_settings(data, str(settings_path))
            self.assertEqual(load_settings(str(settings_path)), data)

            settings_path.write_text("{invalid", encoding="utf-8")
            self.assertEqual(load_settings(str(settings_path)), {})
            self.assertEqual(load_settings(str(Path(tmp) / "missing.json")), {})

    def test_concurrent_windows_do_not_erase_each_others_settings(self):
        # Garantia R4: cada janela carrega seu proprio snapshot na abertura.
        # Se cada uma gravasse o snapshot inteiro, a ultima apagaria o que a
        # outra escreveu depois — inclusive rascunhos nao salvos.
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "settings.json")
            save_settings({"editor": {"font_size": 12}}, path)

            # As duas janelas abrem e leem o disco.
            janela_traducoes = load_settings(path)
            janela_glossario = load_settings(path)

            # O editor de traducoes salva um rascunho.
            set_editor_draft(
                janela_traducoes, "/db.sqlite", "pt", 7, "meu rascunho", "original"
            )
            update_settings(
                lambda disk: set_editor_draft(
                    disk, "/db.sqlite", "pt", 7, "meu rascunho", "original"
                ),
                path,
            )

            # Depois o editor de glossario salva as SUAS preferencias, a partir
            # de um snapshot que nao conhece o rascunho.
            janela_glossario["glossary_editor"] = {"filter": "todos"}

            def apply(disk):
                disk.setdefault("glossary_editor", {}).update({"filter": "todos"})

            update_settings(apply, path)

            gravado = load_settings(path)
            self.assertEqual(gravado["glossary_editor"]["filter"], "todos")
            # O rascunho tem de sobreviver.
            draft = get_editor_draft(gravado, "/db.sqlite", "pt", 7, "original")
            self.assertIsNotNone(draft)
            self.assertEqual(draft["text"], "meu rascunho")
            # E a preferencia original tambem.
            self.assertEqual(gravado["editor"]["font_size"], 12)

    def test_settings_write_is_atomic_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            path = tmp_path / "settings.json"
            save_settings({"editor": {"font_size": 14}}, str(path))

            self.assertTrue(path.exists())
            self.assertEqual(list(tmp_path.glob("*.tmp")), [])
            self.assertEqual(load_settings(str(path))["editor"]["font_size"], 14)

    def test_editor_drafts_are_scoped_and_base_checked(self):
        settings = {}

        self.assertTrue(
            set_editor_draft(
                settings,
                "cache.db",
                "pt",
                10,
                "draft text",
                "saved text",
                updated_at="2026-01-01 12:00:00",
            )
        )

        draft = get_editor_draft(settings, "cache.db", "pt", 10, "saved text")
        self.assertIsNotNone(draft)
        self.assertEqual(draft["text"], "draft text")
        self.assertEqual(draft["base_translation"], "saved text")
        self.assertEqual(draft["updated_at"], "2026-01-01 12:00:00")

        self.assertIsNone(get_editor_draft(settings, "cache.db", "pt", 10, "new saved"))
        self.assertIsNone(get_editor_draft(settings, "cache.db", "en", 10, "saved text"))
        self.assertIsNone(get_editor_draft(settings, "cache.db", "pt", 11, "saved text"))

        self.assertTrue(clear_editor_draft(settings, "cache.db", "pt", 10))
        self.assertIsNone(get_editor_draft(settings, "cache.db", "pt", 10, "saved text"))
        self.assertFalse(clear_editor_draft(settings, "cache.db", "pt", 10))

    def test_editor_draft_matching_saved_text_clears_existing_draft(self):
        settings = {}
        self.assertTrue(
            set_editor_draft(settings, "cache.db", "pt", 10, "draft", "saved")
        )
        self.assertTrue(
            set_editor_draft(settings, "cache.db", "pt", 10, "saved", "saved")
        )
        self.assertIsNone(get_editor_draft(settings, "cache.db", "pt", 10, "saved"))

# ===========================================================================
# A janela principal lembra o que foi escolhido
# ===========================================================================


class MainWindowSettingsTests(unittest.TestCase):
    """A leitura e a gravacao das escolhas, sem abrir janela.

    A parte que da para errar aqui e a validacao: o arquivo e JSON editavel a
    mao e sobrevive a versoes do programa, entao ele pode trazer qualquer coisa.
    """

    IDIOMAS = {"pt", "en", "es"}

    def test_an_empty_file_gives_the_defaults(self):
        self.assertEqual(
            read_main_window_settings({}, self.IDIOMAS), MAIN_WINDOW_DEFAULTS
        )

    def test_it_reads_back_what_was_stored(self):
        guardado = {
            MAIN_WINDOW_KEY: {
                "source_language": "en",
                "target_language": "es",
                "process_subdirs": False,
                "source_path": "C:/partidas",
            }
        }
        self.assertEqual(
            read_main_window_settings(guardado, self.IDIOMAS),
            {
                "source_language": "en",
                "target_language": "es",
                "process_subdirs": False,
                "source_path": "C:/partidas",
                # Ausente no que foi gravado: a janela principal so passou a
                # lembrar tamanho e posicao em 22.12, e um arquivo de antes disso
                # tem de abrir maximizada como sempre abriu.
                "geometry": "",
                # Idem para o motor (28.7): um arquivo de antes e o Google.
                "translation_provider": "google",
            },
        )

    def test_the_saved_geometry_comes_back(self):
        """A janela principal era a unica que nunca lembrava onde estava."""
        guardado = {MAIN_WINDOW_KEY: {"geometry": "1200x800+40+20"}}
        self.assertEqual(
            read_main_window_settings(guardado, self.IDIOMAS)["geometry"],
            "1200x800+40+20",
        )

    def test_a_geometry_that_is_not_text_falls_back_to_maximizing(self):
        guardado = {MAIN_WINDOW_KEY: {"geometry": 1200}}
        self.assertEqual(read_main_window_settings(guardado, self.IDIOMAS)["geometry"], "")

    def test_detect_survives_next_to_a_non_default_target(self):
        """A string vazia e "Detectar", uma escolha legitima.

        O que este teste protege e a SECAO: guardar "Detectar" nao pode fazer o
        resto dela ser descartado. Ele **nao** distingue tratar a string vazia
        como valor de trata-la como ausente — o padrao tambem e vazio, entao as
        duas leituras dao no mesmo. Isso esta dito no codigo, junto da guarda.
        """
        guardado = {MAIN_WINDOW_KEY: {"source_language": "", "target_language": "es"}}
        valores = read_main_window_settings(guardado, self.IDIOMAS)

        self.assertEqual(valores["source_language"], "")
        self.assertEqual(valores["target_language"], "es")

    def test_a_language_the_program_no_longer_offers_falls_back(self):
        """Um seletor nao pode ficar num estado que ele nao sabe exibir."""
        guardado = {
            MAIN_WINDOW_KEY: {"source_language": "ja", "target_language": "ja"}
        }
        valores = read_main_window_settings(guardado, self.IDIOMAS)

        self.assertEqual(valores["source_language"], "")
        self.assertEqual(valores["target_language"], "pt")

    def test_junk_of_the_wrong_type_falls_back(self):
        guardado = {
            MAIN_WINDOW_KEY: {
                "source_language": 7,
                "target_language": None,
                "process_subdirs": "sim",
                "source_path": ["/a"],
            }
        }
        self.assertEqual(
            read_main_window_settings(guardado, self.IDIOMAS), MAIN_WINDOW_DEFAULTS
        )

    def test_a_section_that_is_not_a_dict_falls_back(self):
        self.assertEqual(
            read_main_window_settings({MAIN_WINDOW_KEY: "nada"}, self.IDIOMAS),
            MAIN_WINDOW_DEFAULTS,
        )

    def test_only_a_known_translation_provider_is_remembered(self):
        for motor, esperado in (("anthropic", "anthropic"), ("local_cli", "local_cli"),
                                ("motor-sumido", "google"), (3, "google")):
            with self.subTest(motor=motor):
                guardado = {MAIN_WINDOW_KEY: {"translation_provider": motor, "target_language": "es"}}
                valores = read_main_window_settings(guardado, self.IDIOMAS)
                self.assertEqual(valores, {**MAIN_WINDOW_DEFAULTS, "target_language": "es",
                                           "translation_provider": esperado})

    def test_a_path_that_no_longer_exists_is_still_offered(self):
        """Pode ser um pendrive que ainda nao foi plugado.

        Apagar o caminho por isso seria pior do que oferece-lo: quem valida a
        existencia e o "Iniciar Traducao", que ja o fazia e diz o que houve.
        """
        guardado = {MAIN_WINDOW_KEY: {"source_path": "E:/nao-existe/partidas"}}
        self.assertEqual(
            read_main_window_settings(guardado, self.IDIOMAS)["source_path"],
            "E:/nao-existe/partidas",
        )

    def test_writing_does_not_touch_the_editor_drafts(self):
        """Garantia R4, e e o motivo de a gravacao passar por `update_settings`.

        Os rascunhos das janelas de edicao vivem no MESMO arquivo. Gravar o
        snapshot inteiro daqui apagaria o que elas escreveram desde que este
        processo abriu — e o usuario so descobriria ao perder uma edicao.
        """
        with tempfile.TemporaryDirectory() as tmp:
            caminho = str(Path(tmp) / "settings.json")
            save_settings(
                {
                    "editor_drafts": {"chave": {"text": "rascunho vivo"}},
                    "editor": {"font_size": 15},
                },
                caminho,
            )

            write_main_window_settings({"source_language": "en"}, caminho)

            disco = load_settings(caminho)
            self.assertEqual(
                disco["editor_drafts"], {"chave": {"text": "rascunho vivo"}}
            )
            self.assertEqual(disco["editor"], {"font_size": 15})
            self.assertEqual(disco[MAIN_WINDOW_KEY]["source_language"], "en")

    def test_writing_twice_keeps_the_fields_it_was_not_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = str(Path(tmp) / "settings.json")
            write_main_window_settings(
                {"source_language": "en", "target_language": "pt"}, caminho
            )
            write_main_window_settings({"source_path": "C:/x"}, caminho)

            guardado = load_settings(caminho)[MAIN_WINDOW_KEY]
            self.assertEqual(guardado["source_language"], "en")
            self.assertEqual(guardado["source_path"], "C:/x")

class SettingsWithBomTests(unittest.TestCase):
    """Um BOM no arquivo de configuracoes apagava a memoria inteira do programa.

    O arquivo e JSON editavel a mao, e o Bloco de Notas do Windows grava UTF-8
    **com BOM**. Lido como `utf-8`, o `json.load` levanta, o `except` devolve
    `{}` e o programa segue como se nao houvesse configuracao nenhuma — e a
    proxima gravacao escreve um arquivo novo sem nada. Nada avisa.

    Encontrado conferindo o executavel antes de publicar a v0.2.1: as escolhas
    da janela principal nao voltavam, e a causa nao era a janela.
    """

    def arquivo(self, conteudo, com_bom):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        caminho = Path(tmp.name) / "settings.json"
        bruto = json.dumps(conteudo).encode("utf-8")
        caminho.write_bytes((b"\xef\xbb\xbf" if com_bom else b"") + bruto)
        return str(caminho)

    def test_a_file_with_a_bom_is_read_and_not_discarded(self):
        caminho = self.arquivo({"editor": {"font_size": 15}}, com_bom=True)

        self.assertEqual(load_settings(caminho), {"editor": {"font_size": 15}})

    def test_a_file_without_a_bom_still_works(self):
        caminho = self.arquivo({"editor": {"font_size": 15}}, com_bom=False)

        self.assertEqual(load_settings(caminho), {"editor": {"font_size": 15}})

    def test_the_drafts_survive_a_bom(self):
        """Garantia R4 pela porta dos fundos.

        O que R4 protege e o rascunho nao salvo de uma janela contra a gravacao
        de outra. De nada adianta se um caractere invisivel no inicio do arquivo
        faz o programa inteiro esquecer que ele existe.
        """
        caminho = self.arquivo(
            {"editor_drafts": {"chave": {"text": "nao salvo", "base_translation": ""}}},
            com_bom=True,
        )

        self.assertIn("chave", load_settings(caminho).get("editor_drafts", {}))

    def test_the_failed_run_list_survives_a_bom(self):
        """Garantia T4: a lista do "Reprocessar Falhas" mora no mesmo arquivo."""
        caminho = self.arquivo(
            {
                "failed_translation": {
                    "target_language": "pt",
                    "files": ["/a/b.pgn"],
                    "failed_count": 3,
                }
            },
            com_bom=True,
        )

        registro = load_failed_run(caminho)
        self.assertIsNotNone(registro)
        self.assertEqual(registro["files"], ["/a/b.pgn"])

    def test_writing_never_adds_a_bom(self):
        """Aceita-se o BOM na leitura; nao se escreve um.

        Gravar com BOM funcionaria com esta leitura e quebraria qualquer outro
        leitor de JSON — e o arquivo existe para ser editavel a mao.
        """
        with tempfile.TemporaryDirectory() as tmp:
            caminho = str(Path(tmp) / "settings.json")
            save_settings({"editor": {"font_size": 12}}, caminho)

            self.assertFalse(Path(caminho).read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_a_round_trip_through_a_bom_keeps_everything(self):
        """O caminho completo: le com BOM, grava uma secao, o resto continua la.

        E o cenario que perde dado de verdade — ler devolvendo `{}` e depois
        gravar por cima e o que torna a perda definitiva.
        """
        caminho = self.arquivo(
            {
                "editor_drafts": {"chave": {"text": "nao salvo"}},
                "editor": {"font_size": 15},
            },
            com_bom=True,
        )

        write_main_window_settings({"source_language": "en"}, caminho)

        disco = load_settings(caminho)
        self.assertEqual(disco["editor_drafts"], {"chave": {"text": "nao salvo"}})
        self.assertEqual(disco["editor"], {"font_size": 15})
        self.assertEqual(disco[MAIN_WINDOW_KEY]["source_language"], "en")

    def test_a_file_that_is_not_json_at_all_still_degrades_to_empty(self):
        """A tolerancia ao BOM nao pode virar tolerancia a lixo.

        Um arquivo corrompido continua devolvendo `{}` — o programa abre com os
        padroes em vez de nao abrir.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        caminho = Path(tmp.name) / "settings.json"
        caminho.write_bytes(b"\xef\xbb\xbf isto nao e json {{{")

        self.assertEqual(load_settings(str(caminho)), {})

    def test_bytes_that_are_not_utf8_degrade_to_empty(self):
        """Nem toda falha de leitura e de JSON: um arquivo binario levanta
        `UnicodeDecodeError`, que precisa ser tratado junto."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        caminho = Path(tmp.name) / "settings.json"
        caminho.write_bytes(b"\xff\xfe\x00\x00 lixo binario")

        self.assertEqual(load_settings(str(caminho)), {})


class UserOptionSettingsTests(unittest.TestCase):
    """As opcoes que a tela de Configuracoes le e grava (ROADMAP 28.10, M4)."""

    def test_parse_wrap_columns_applies_the_same_rule_as_the_json_reader(self):
        # Vazio e zero desligam; o piso e o mesmo de `read_output_settings`.
        self.assertEqual(settings.parse_wrap_columns(""), (0, None))
        self.assertEqual(settings.parse_wrap_columns("  0 "), (0, None))
        self.assertEqual(settings.parse_wrap_columns("80"), (80, None))
        self.assertEqual(settings.parse_wrap_columns(str(settings.MIN_WRAP_COLUMNS)),
                         (settings.MIN_WRAP_COLUMNS, None))
        for ruim in ("abc", "1.5", "-5", str(settings.MIN_WRAP_COLUMNS - 1)):
            with self.subTest(ruim=ruim):
                valor, erro = settings.parse_wrap_columns(ruim)
                self.assertIsNone(valor)
                self.assertTrue(erro)
                # O que a tela recusa, o leitor do JSON tambem nao aceitaria.
                if ruim.lstrip("-").isdigit():
                    self.assertEqual(
                        settings.read_output_settings({"output": {"wrap_columns": int(ruim)}})[
                            "wrap_columns"
                        ],
                        0,
                    )

    def test_read_appearance_settings_falls_back_to_system(self):
        self.assertEqual(settings.read_appearance_settings({}), {"theme": "system"})
        self.assertEqual(
            settings.read_appearance_settings({"appearance": {"theme": "dark"}}),
            {"theme": "dark"},
        )
        for lixo in ({"appearance": "dark"}, {"appearance": {"theme": "Dark"}},
                     {"appearance": {"theme": 1}}, {"appearance": {"theme": "neon"}}):
            with self.subTest(lixo=lixo):
                self.assertEqual(settings.read_appearance_settings(lixo), {"theme": "system"})

    def test_appearance_mode_from_settings_speaks_customtkinter(self):
        self.assertEqual(settings.appearance_mode_from_settings({}), "System")
        self.assertEqual(
            settings.appearance_mode_from_settings({"appearance": {"theme": "light"}}), "Light"
        )
        self.assertEqual(
            settings.appearance_mode_from_settings({"appearance": {"theme": "dark"}}), "Dark"
        )
        # Toda opcao da tela tem um nome no CustomTkinter, e so elas.
        self.assertEqual(set(settings.CTK_APPEARANCE_MODES), set(settings.APPEARANCE_THEMES))

    def test_write_settings_sections_rereads_the_disk_and_touches_only_its_keys(self):
        """R4 para duas secoes numa escrita so."""
        with tempfile.TemporaryDirectory() as tmp:
            caminho = os.path.join(tmp, "s.json")
            settings.save_settings(
                {"main_window": {"target_language": "it"}, "output": {"utf8_bom": True}},
                caminho,
            )
            gravadas = settings.write_settings_sections(
                {"output": {"wrap_columns": 80}, "appearance": {"theme": "dark"}}, caminho
            )
            self.assertEqual(
                gravadas,
                {"output": {"utf8_bom": True, "wrap_columns": 80}, "appearance": {"theme": "dark"}},
            )
            lido = settings.load_settings(caminho)
            self.assertEqual(lido["main_window"], {"target_language": "it"}, "apagou outra secao")
            self.assertEqual(lido["output"], {"utf8_bom": True, "wrap_columns": 80})
            self.assertEqual(lido["appearance"], {"theme": "dark"})

            # Uma secao que no arquivo nao e um objeto e recomecada, nao mesclada.
            settings.save_settings({"output": "lixo"}, caminho)
            settings.write_settings_sections({"output": {"utf8_bom": False}}, caminho)
            self.assertEqual(settings.load_settings(caminho)["output"], {"utf8_bom": False})

    def test_user_option_sections_cover_preferences_including_writing(self):
        # A lista que M4 enumera. `main_window` e `editor_drafts` sao estado
        # das janelas, nao escolha do usuario, e ficam de fora de proposito.
        # As CHAVES de API tambem ficam de fora: nao vivem no settings (K1).
        self.assertEqual(
            settings.USER_OPTION_SECTIONS,
            {
                "output": settings.OUTPUT_DEFAULTS,
                "appearance": settings.APPEARANCE_DEFAULTS,
                "board": settings.BOARD_DEFAULTS,
                "llm": settings.LLM_DEFAULTS,
                "writing_assistant": settings.WRITING_DEFAULTS,
            },
        )

    def test_read_board_settings_falls_back_to_on(self):
        self.assertEqual(settings.read_board_settings({}), {"fen": True})
        self.assertEqual(settings.read_board_settings({"board": {"fen": False}}), {"fen": False})
        for lixo in ({"board": "nao"}, {"board": {"fen": 0}}, {"board": {"fen": "false"}}):
            with self.subTest(lixo=lixo):
                self.assertEqual(settings.read_board_settings(lixo), {"fen": True})


class SettingsWriteSafetyTests(unittest.TestCase):
    """Garantia M3: a gravacao nunca sobrescreve um arquivo que nao leu.

    `update_settings` lia com `load_settings`, que devolve `{}` para QUALQUER
    erro. Um `PermissionError` transitorio — antivirus, indexador, OneDrive
    tocando o `.json` por uma fracao de segundo — fazia a gravacao seguinte
    escrever um arquivo novo so com a chave que estava mudando: rascunhos (R4),
    lista de falhas (T4) e preferencias (M1) sumiam de vez, sem aviso.
    Reproduzido com a funcao real (ROADMAP 28.1).
    """

    CONTEUDO = {
        "editor_drafts": {"chave": {"text": "nao salvo", "base_translation": ""}},
        "failed_translation": {"files": ["a.pgn"]},
        "main_window": {"target_language": "pt"},
    }

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name)
        self.caminho = self.pasta / "settings.json"
        self.avisos = []
        anterior = settings.set_settings_warning_handler(self.avisos.append)
        self.addCleanup(settings.set_settings_warning_handler, anterior)

    def gravar_es(self):
        return update_settings(
            lambda disk: disk.setdefault("main_window", {}).update(
                {"target_language": "es"}
            ),
            str(self.caminho),
        )

    def test_a_transient_read_error_does_not_wipe_the_file(self):
        save_settings(self.CONTEUDO, str(self.caminho))
        alvo = os.path.abspath(self.caminho)
        real_open = open

        def open_falho(arquivo, *args, **kwargs):
            modo = str(args[0] if args else kwargs.get("mode", "r"))
            if os.path.abspath(str(arquivo)) == alvo and modo.startswith("r"):
                raise PermissionError(13, "arquivo em uso por outro processo")
            return real_open(arquivo, *args, **kwargs)

        with unittest.mock.patch("tradutor_pgn.settings.open", open_falho, create=True):
            with self.assertRaises(OSError):
                self.gravar_es()

        # O arquivo no disco e o de antes, byte a byte no que importa.
        self.assertEqual(load_settings(str(self.caminho)), self.CONTEUDO)
        self.assertEqual(len(self.avisos), 1)
        self.assertIn("descartada", self.avisos[0])

    def test_a_corrupt_file_is_set_aside_and_the_program_carries_on(self):
        self.caminho.write_text("{invalid", encoding="utf-8")

        self.gravar_es()

        renomeados = list(self.pasta.glob("settings.json.corrompido-*"))
        self.assertEqual(len(renomeados), 1, "o corrompido tem de ficar ao lado")
        self.assertEqual(renomeados[0].read_text(encoding="utf-8"), "{invalid")
        self.assertEqual(
            load_settings(str(self.caminho)), {"main_window": {"target_language": "es"}}
        )
        self.assertEqual(len(self.avisos), 1)
        self.assertIn(renomeados[0].name, self.avisos[0])

    def test_invalid_bytes_and_a_non_object_count_as_corrupt(self):
        """Um byte invalido nao e `OSError`; uma lista nao e configuracao."""
        for bruto in (b"\xff\xfe{}", b"[1, 2]"):
            with self.subTest(bruto=bruto):
                for velho in self.pasta.glob("settings.json.corrompido-*"):
                    velho.unlink()
                self.caminho.write_bytes(bruto)

                self.gravar_es()

                self.assertEqual(len(list(self.pasta.glob("settings.json.corrompido-*"))), 1)
                self.assertEqual(
                    load_settings(str(self.caminho)),
                    {"main_window": {"target_language": "es"}},
                )

    def test_a_missing_file_is_created_without_a_warning(self):
        self.gravar_es()

        self.assertEqual(
            load_settings(str(self.caminho)), {"main_window": {"target_language": "es"}}
        )
        self.assertEqual(self.avisos, [])

    def test_readers_stay_tolerant(self):
        """Quem LE continua degradando para `{}`: uma janela sem preferencias e
        melhor do que uma janela que nao abre."""
        self.caminho.write_text("{invalid", encoding="utf-8")

        self.assertEqual(load_settings(str(self.caminho)), {})
        self.assertTrue(self.caminho.exists(), "ler nao renomeia nada")


class SettingsConcurrencyTests(unittest.TestCase):
    """O rascunho passou a gravar em segundo plano (item 10).

    Duas threads chamando `update_settings` sem lock fazem a segunda ler o disco
    ANTES de a primeira gravar, e o que a primeira escreveu desaparece — a perda que
    a garantia R4 existe para impedir, agora por corrida.
    """

    def test_concurrent_updates_do_not_lose_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = str(Path(tmp) / "settings.json")

            def gravar(indice):
                def mutator(disk):
                    disk[f"chave_{indice}"] = indice
                settings.update_settings(mutator, caminho)

            threads = [
                threading.Thread(target=gravar, args=(i,)) for i in range(24)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            gravado = settings.load_settings(caminho)
            self.assertEqual(
                sorted(gravado), sorted(f"chave_{i}" for i in range(24))
            )


class DataDirRuleTests(unittest.TestCase):
    """Onde os dados moram, e por que depende de como o programa iniciou.

    A regra existe para que atualizar o programa nao passe por cima do trabalho
    do usuario (ROADMAP 21), e para que o app instalado e o checkout convivam na
    mesma maquina sem ver os dados um do outro.
    """

    def setUp(self):
        # `APPDATA` entra na lista, e o motivo custou uma falha: um teste que o
        # define e depois faz `pop` **apaga do processo** o valor de verdade, e o
        # resto da suite roda sem `%APPDATA%` — as janelas do Tk quebram lá na
        # frente, longe daqui, e o teste que falha nao tem relacao nenhuma com
        # este arquivo. Snapshot e restauracao, nunca `pop`.
        self.ambiente = {
            nome: os.environ.get(nome)
            for nome in (app_paths.DATA_DIR_ENV, "APPDATA")
        }
        self.frozen_original = getattr(sys, "frozen", None)
        self.addCleanup(self.restaurar)

    def restaurar(self):
        for nome, valor in self.ambiente.items():
            if valor is None:
                os.environ.pop(nome, None)
            else:
                os.environ[nome] = valor
        if self.frozen_original is None:
            if hasattr(sys, "frozen"):
                del sys.frozen
        else:
            sys.frozen = self.frozen_original

    def test_running_from_source_keeps_the_data_beside_the_script(self):
        """O comportamento de sempre, e o que a suite inteira depende."""
        os.environ.pop(app_paths.DATA_DIR_ENV, None)
        if hasattr(sys, "frozen"):
            del sys.frozen

        self.assertEqual(app_paths.data_dir(), app_paths.program_dir())
        self.assertFalse(app_paths.running_frozen())

    @unittest.skipUnless(sys.platform == "win32", "%APPDATA% so existe no Windows; Mac e Linux no teste seguinte")
    def test_frozen_puts_the_data_in_appdata_and_not_beside_the_exe(self):
        os.environ.pop(app_paths.DATA_DIR_ENV, None)
        sys.frozen = True
        with tempfile.TemporaryDirectory() as tmp:
            # O `APPDATA` volta ao valor real no `restaurar` do `addCleanup`.
            os.environ["APPDATA"] = tmp
            pasta = app_paths.data_dir()

            self.assertEqual(pasta, os.path.join(tmp, app_paths.APP_DATA_FOLDER))
        self.assertNotEqual(pasta, app_paths.program_dir())

    def test_frozen_on_mac_and_linux_uses_their_own_application_data_folder(self):
        """Sem `%APPDATA%` fora do Windows, o pacote do Mac gravava os dados
        numa `~/AppData/Roaming` criada no meio da pasta pessoal."""
        os.environ.pop(app_paths.DATA_DIR_ENV, None)
        sys.frozen = True
        casa = os.path.expanduser("~")
        with tempfile.TemporaryDirectory() as tmp:
            for plataforma, xdg, esperado in (
                ("darwin", None, os.path.join(casa, "Library", "Application Support")),
                ("linux", None, os.path.join(casa, ".local", "share")),
                ("linux", tmp, tmp),
                ("linux", "relativo/nao/vale", os.path.join(casa, ".local", "share")),
            ):
                with self.subTest(plataforma=plataforma, xdg=xdg), \
                        unittest.mock.patch.object(app_paths.sys, "platform", plataforma), \
                        unittest.mock.patch.dict(os.environ, {"XDG_DATA_HOME": xdg or ""}):
                    self.assertEqual(app_paths.data_dir(), os.path.join(esperado, app_paths.APP_DATA_FOLDER))

    def test_the_environment_variable_wins_over_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[app_paths.DATA_DIR_ENV] = tmp
            sys.frozen = True
            self.assertEqual(app_paths.data_dir(), os.path.abspath(tmp))
            del sys.frozen
            self.assertEqual(app_paths.data_dir(), os.path.abspath(tmp))

    def test_an_empty_variable_is_absence_and_not_the_current_directory(self):
        """`set PGN_TRADUTOR_DATA=` e o jeito natural de desligar a variavel.

        Lido como caminho, o vazio viraria o diretorio de trabalho de quem
        chamou — o acervo gravado onde o atalho por acaso apontava.
        """
        os.environ[app_paths.DATA_DIR_ENV] = "   "
        if hasattr(sys, "frozen"):
            del sys.frozen

        self.assertEqual(app_paths.data_dir(), app_paths.program_dir())

    def _fingir_exe(self, pasta):
        """Faz `program_dir()` apontar para `pasta`, como um `.exe` faria.

        `program_dir` sai de `sys.argv[0]`, entao e ele que muda — inventar um
        dublê para a funcao mediria o dublê, e nao a regra.
        """
        original = sys.argv[0]
        sys.argv[0] = os.path.join(pasta, "PGN_Tradutor_Pro.exe")
        self.addCleanup(lambda: sys.argv.__setitem__(0, original))

    def test_the_portable_marker_puts_the_data_inside_the_program_folder(self):
        """O modo portatil (ROADMAP 27): o mesmo `.exe`, com um arquivo ao lado.

        E o que separa a versao instalavel da portatil. Sem isto, as duas
        precisariam de builds diferentes — duas coisas para testar e manter em
        dia por causa de uma linha de diferenca.
        """
        os.environ.pop(app_paths.DATA_DIR_ENV, None)
        sys.frozen = True
        with tempfile.TemporaryDirectory() as tmp:
            self._fingir_exe(tmp)
            os.environ["APPDATA"] = tmp  # para o contraste abaixo ser justo

            self.assertFalse(app_paths.running_portable())
            instalado = app_paths.data_dir()

            Path(app_paths.portable_marker_path()).write_text("", encoding="utf-8")

            self.assertTrue(app_paths.running_portable())
            self.assertEqual(
                app_paths.data_dir(),
                os.path.join(tmp, app_paths.PORTABLE_DATA_FOLDER),
            )
            self.assertNotEqual(app_paths.data_dir(), instalado)

    def test_the_portable_marker_does_nothing_when_running_from_source(self):
        """Um `portatil.txt` esquecido no checkout nao pode mudar a suite.

        Do fonte os dados JA ficam ao lado do script, entao o marcador nao teria
        o que alterar — e um arquivo solto no repositorio nao pode ter efeito
        sobre onde os testes gravam.
        """
        os.environ.pop(app_paths.DATA_DIR_ENV, None)
        if hasattr(sys, "frozen"):
            del sys.frozen
        with tempfile.TemporaryDirectory() as tmp:
            self._fingir_exe(tmp)
            Path(app_paths.portable_marker_path()).write_text("", encoding="utf-8")

            self.assertFalse(app_paths.running_portable())
            self.assertEqual(app_paths.data_dir(), app_paths.program_dir())

    def test_the_variable_still_wins_over_the_portable_marker(self):
        """Apontar um `.exe` de pendrive para um acervo do disco e o caso que a
        variavel existe para atender."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as alvo:
            sys.frozen = True
            self._fingir_exe(tmp)
            Path(app_paths.portable_marker_path()).write_text("", encoding="utf-8")
            os.environ[app_paths.DATA_DIR_ENV] = alvo

            self.assertTrue(app_paths.running_portable())
            self.assertEqual(app_paths.data_dir(), os.path.abspath(alvo))

    def test_the_announced_line_names_the_mode_and_not_only_the_folder(self):
        """Duas situacoes diferentes podem dar a MESMA pasta, e saber qual esta
        valendo e o que explica o que a proxima atualizacao fara com o acervo."""
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.pop(app_paths.DATA_DIR_ENV, None)
            if hasattr(sys, "frozen"):
                del sys.frozen
            self.assertIn("do fonte", first_run.describe_data_dir())

            sys.frozen = True
            self._fingir_exe(tmp)
            os.environ["APPDATA"] = tmp
            self.assertIn("instalado", first_run.describe_data_dir())

            Path(app_paths.portable_marker_path()).write_text("", encoding="utf-8")
            self.assertIn("portatil", first_run.describe_data_dir())

            os.environ[app_paths.DATA_DIR_ENV] = tmp
            self.assertIn(app_paths.DATA_DIR_ENV, first_run.describe_data_dir())

    def test_appdata_missing_still_does_not_fall_back_to_the_program_folder(self):
        """Sem `%APPDATA%` — servico, conta de sistema, ambiente de build."""
        os.environ.pop(app_paths.DATA_DIR_ENV, None)
        os.environ.pop("APPDATA", None)   # restaurado no `addCleanup`
        sys.frozen = True

        pasta = app_paths.data_dir()

        self.assertNotEqual(pasta, app_paths.program_dir())
        self.assertIn(app_paths.APP_DATA_FOLDER, pasta)

    def test_every_user_file_follows_the_data_dir(self):
        """As seis funcoes de caminho, todas pela mesma porta.

        Uma que ficasse para tras gravaria na pasta do programa, e seria
        exatamente o arquivo perdido na atualizacao seguinte.
        """
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[app_paths.DATA_DIR_ENV] = tmp
            esperado = os.path.abspath(tmp)

            caminhos = {
                "glossario": glossario._default_substitutions_path(),
                "indice do glossario": glossario._default_glossary_db_path(),
                "configuracoes": settings.default_settings_path(),
                "indice de grafias": pgn_spellcheck.default_spelling_db_path(),
            }
            for rotulo, caminho in caminhos.items():
                self.assertEqual(
                    os.path.dirname(os.path.abspath(caminho)), esperado, rotulo
                )

    def test_what_ships_with_the_program_does_not_follow_the_data_dir(self):
        """Semente, termos suspeitos e `spelling.ssp` sao dados de PROGRAMA.

        Eles saem de `__file__`, viajam dentro do pacote e sao substituidos por
        uma atualizacao — que e justamente o que nao pode acontecer com o que
        esta na pasta de dados.
        """
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[app_paths.DATA_DIR_ENV] = tmp
            modulo = Path(glossario.__file__).resolve().parent

            # A semente fica de fora desta lista de proposito: o sandbox da
            # suite a aponta para um arquivo inexistente (senao a terminologia
            # embutida entraria em todo teste que compara listas de regras), e
            # e a propria `setUpModule` que documenta isso.
            self.assertEqual(
                Path(chess_terms._default_terms_path()).resolve().parent, modulo
            )
            self.assertEqual(
                Path(first_run.packaged_glossary_path()).resolve().parent, modulo
            )
            self.assertNotIn(
                os.path.abspath(tmp),
                os.path.abspath(pgn_spellcheck.DEFAULT_SPELLING_PATH),
            )


class VersionTests(unittest.TestCase):
    """Uma fonte so para a versao (ROADMAP 21.6).

    Havia tres numeros que nao se falavam — `pyproject.toml` em 0.2.1, o
    cabecalho TMX em 1.0 e o instalador em 1.0.0 —, e nenhum derivava de outro.
    O que impede que voltem a divergir e este arquivo.
    """

    RAIZ = Path(__file__).resolve().parent.parent

    def test_the_version_is_three_numbers(self):
        """O recurso de versao do Windows e a comparacao do instalador exigem
        numeros; um sufixo teria de ser traduzido em dois lugares."""
        self.assertRegex(tradutor_pgn.__version__, r"^\d+\.\d+\.\d+$")

    def test_pyproject_says_the_same_thing(self):
        texto = (self.RAIZ / "pyproject.toml").read_text(encoding="utf-8")
        declarada = re.search(r'^version = "([^"]+)"', texto, re.MULTILINE)

        self.assertIsNotNone(declarada, "o pyproject.toml perdeu a versao")
        self.assertEqual(
            declarada.group(1),
            tradutor_pgn.__version__,
            "pyproject.toml e tradutor_pgn.__version__ divergiram",
        )

    def test_the_installer_does_not_declare_a_version_of_its_own(self):
        """Ele le a do executavel; declarar a sua seria o quarto numero.

        O `#ifndef` continua valendo — e por onde o roteiro de verificacao
        simula uma atualizacao sem reconstruir o `.exe`.
        """
        iss = (self.RAIZ / "instalador" / "PGN_Tradutor_Pro.iss").read_text(
            encoding="utf-8"
        )

        self.assertIn("GetStringFileInfo", iss)
        self.assertNotRegex(
            iss, r'#define AppVersion "\d', "o instalador voltou a fixar a versao"
        )

    def test_the_exported_tmx_carries_the_real_version(self):
        """O cabecalho viaja para dentro do OmegaT de quem importar a memoria."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cache.db"
            conn = initialize_database(str(db_path))
            save_translation(conn.cursor(), "A comment.", "Um comentario.", "pt", "en")
            conn.commit()
            conn.close()

            saida = Path(tmp) / "memoria.tmx"
            db_tools.export_translations_to_tmx(str(db_path), str(saida))
            cabecalho = saida.read_text(encoding="utf-8")

        self.assertIn(
            f'creationtoolversion="{tradutor_pgn.__version__}"', cabecalho
        )

    def test_the_window_title_shows_it(self):
        """"Qual versao voce esta rodando?" e a primeira pergunta do suporte."""
        fonte = (self.RAIZ / "tradutor_pgn" / "app.py").read_text(encoding="utf-8")

        self.assertIn('title(f"PGN Tradutor Pro {__version__}")', fonte)


class NoConsoleStartupTests(unittest.TestCase):
    """Garantia I9: sem console, biblioteca que escreve em `sys.stderr` nao
    derruba a abertura.

    No `.exe` (e no `pythonw`) `sys.stderr` e `None`, e o customtkinter escreve
    avisos direto nele — inclusive DURANTE o import, quando o Windows recusa as
    fontes que ele registra. Medido em 2026-09-24: o zip portatil extraido numa
    pasta de 191 caracteres nao abria ("Unhandled exception in script": `'NoneType'
    object has no attribute 'write'`). O Windows so registra fonte cujo caminho
    tem ate 255 caracteres, e a do customtkinter fica 67 caracteres dentro da
    pasta do programa (ROADMAP 29).

    O teste reproduz a falha sem janela e sem pasta funda: um processo filho sem
    `stderr` roda o ponto de entrada com o registro de fontes do customtkinter
    forcado a falhar — e o `sys.stderr.write` que executa e o de producao.
    """

    RAIZ = Path(__file__).resolve().parent.parent

    FILHO = textwrap.dedent(
        """
        import importlib.abc, importlib.machinery, runpy, sys, traceback

        raiz, relatorio = sys.argv[1], sys.argv[2]
        sys.path.insert(0, raiz)

        class FontesRecusadas(importlib.abc.MetaPathFinder):
            # Carrega o font_manager de verdade e so troca o registro de fontes
            # por um que falha, como o Windows faz com caminho longo demais.
            ALVO = "customtkinter.windows.widgets.font.font_manager"

            def find_spec(self, nome, caminho, alvo=None):
                if nome != self.ALVO:
                    return None
                spec = importlib.machinery.PathFinder.find_spec(nome, caminho)
                executar = spec.loader.exec_module

                def exec_module(modulo):
                    executar(modulo)
                    modulo.FontManager.load_font = staticmethod(lambda *a, **k: False)

                spec.loader.exec_module = exec_module
                return spec

        sys.meta_path.insert(0, FontesRecusadas())
        sys.stderr = None  # o que o `.exe` sem console e o `pythonw` tem
        try:
            runpy.run_path(raiz + "/PGN_Tradutor_Pro.py", run_name="sem_main")
            from customtkinter.windows.widgets.core_rendering import DrawEngine
            resultado = "ok " + DrawEngine.preferred_drawing_method
        except BaseException:
            resultado = traceback.format_exc()
        with open(relatorio, "w", encoding="utf-8") as saida:
            saida.write(resultado)
        """
    )

    def test_the_entry_point_survives_customtkinter_warning_without_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            relatorio = os.path.join(tmp, "relatorio.txt")
            processo = subprocess.run(
                [sys.executable, "-c", self.FILHO, str(self.RAIZ), relatorio],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertTrue(
                os.path.exists(relatorio),
                f"o filho nao chegou ao fim (codigo {processo.returncode}): "
                f"{processo.stdout} {processo.stderr}",
            )
            resultado = Path(relatorio).read_text(encoding="utf-8")

        # `circle_shapes` prova que o aviso de producao foi escrito: e a linha
        # seguinte ao `sys.stderr.write` no customtkinter.
        self.assertEqual(resultado, "ok circle_shapes", resultado)


class BuildRecipeTests(unittest.TestCase):
    """Garantia I10: o executavel sai de um ambiente SO de execucao, com o SDK do
    Claude, e sem o que e do build ou do desenvolvimento.

    Medido em 2026-09-24: construido do `.venv` de desenvolvimento, o pacote
    levava o mypy compilado, o pygments e partes do pytest (86 MB contra 80 MB);
    o setuptools do proprio PyInstaller entrava com um gancho que o importava a
    cada abertura (~0,3 s); e o build do CI saia sem o `anthropic` — o Claude
    aparecia no dialogo do motor e era recusado na primeira traducao
    (ROADMAP 29).
    """

    RAIZ = Path(__file__).resolve().parent.parent

    def _ler(self, *partes):
        return self.RAIZ.joinpath(*partes).read_text(encoding="utf-8")

    def test_the_spec_excludes_setuptools_and_the_dev_tools(self):
        spec = self._ler("PGN_Tradutor_Pro.spec")

        self.assertIn('excludes += ["setuptools"]', spec)
        self.assertIn('excludes += ["mypy", "pytest", "_pytest", "pygments"]', spec)

    def test_the_spec_warns_when_the_claude_sdk_is_missing(self):
        spec = self._ler("PGN_Tradutor_Pro.spec")

        self.assertIn("    import anthropic  # noqa: F401", spec)
        self.assertIn("AVISO: `anthropic` nao esta instalado", spec)

    def test_the_build_script_uses_a_runtime_only_environment(self):
        roteiro = self._ler("instalador", "gerar-entregas.py")

        for pedaco in ('"--locked"', '"--no-dev"', '"--extra", "llm"', "UV_PROJECT_ENVIRONMENT=AMBIENTE"):
            self.assertIn(pedaco, roteiro)
        # A variavel vai no ambiente do FILHO, e nunca na sessao de quem chamou:
        # no PowerShell ela faria o `uv run` dos testes cair num ambiente sem pytest.
        self.assertNotIn("os.environ[\"UV_PROJECT_ENVIRONMENT\"]", roteiro)

    def test_the_ci_builds_with_the_same_script(self):
        ci = self._ler(".github", "workflows", "testes.yml")
        build = ci[ci.index("\n  build:"):]

        self.assertIn("instalador/gerar-entregas.py --so-exe", build)

    def test_every_action_is_pinned_by_commit_sha(self):
        """RG-052: uma tag (`@v4`) pode ser movida pelo dono da action; o SHA
        do commit nao. O Dependabot atualiza o SHA e o comentario juntos."""
        import re

        for nome in ("testes.yml", "auditoria-dependencias.yml"):
            texto = self._ler(".github", "workflows", nome)
            usos = re.findall(r"uses:\s*(\S+)", texto)
            self.assertTrue(usos, nome)
            for uso in usos:
                self.assertRegex(uso, r"@[0-9a-f]{40}$", f"{nome}: {uso}")

    def test_no_job_runs_the_same_step_twice(self):
        """Um merge deixou "Instalacao pip em ambiente limpo" duas vezes no job
        da suite: o CI pagava a instalacao em dobro e ninguem via. Um nome de
        passo repetido no mesmo job e sempre sobra de merge."""
        import re
        from collections import Counter

        for nome in ("testes.yml", "auditoria-dependencias.yml", "entregas.yml"):
            texto = self._ler(".github", "workflows", nome)
            for job in re.split(r"\n  [A-Za-z_-]+:\n", texto)[1:]:
                passos = Counter(re.findall(r"\n      - name: (.+)", job))
                repetidos = [passo for passo, vezes in passos.items() if vezes > 1]
                self.assertEqual(repetidos, [], nome)


class DeliverableContentsTests(unittest.TestCase):
    """Garantia I11: nenhuma chave de API — nem dado nenhum de quem construiu —
    vai nas entregas; cada usuario grava a propria chave em Configuracoes.

    O instalador e o zip levam a pasta do programa inteira, e quem confere o
    que ha nela e o `empacotar-portatil.py`, que roda ANTES do instalador e so
    aceita ali o `.exe` e o `_internal`: uma `chaves-api.json`, um banco ou uma
    pasta `dados/` esquecidos em `dist/` barram as duas entregas (ROADMAP 29.5).
    """

    RAIZ = Path(__file__).resolve().parent.parent

    @classmethod
    def setUpClass(cls):
        caminho = cls.RAIZ / "instalador" / "empacotar-portatil.py"
        spec = importlib.util.spec_from_file_location("empacotar_portatil", caminho)
        cls.empacotador = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.empacotador)

    def _pasta_do_programa(self, tmp, *extras):
        pasta = Path(tmp) / "PGN_Tradutor_Pro"
        (pasta / "_internal").mkdir(parents=True)
        (pasta / "PGN_Tradutor_Pro.exe").write_bytes(b"MZ")
        for nome in extras:
            if nome.endswith("/"):
                (pasta / nome).mkdir()
            else:
                (pasta / nome).write_text("{}", encoding="utf-8")
        return pasta

    def test_the_program_folder_with_only_the_program_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = self._pasta_do_programa(tmp)

            self.assertEqual(self.empacotador.sobras_na_pasta_do_programa(str(pasta)), [])

    def test_keys_data_and_the_marker_are_all_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = self._pasta_do_programa(
                tmp, api_keys.KEYS_FILENAME, "traducoes.db", "dados/", app_paths.PORTABLE_MARKER
            )

            self.assertEqual(
                self.empacotador.sobras_na_pasta_do_programa(str(pasta)),
                sorted([api_keys.KEYS_FILENAME, "traducoes.db", "dados", app_paths.PORTABLE_MARKER]),
            )

    def test_no_zip_is_started_when_a_key_file_is_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = self._pasta_do_programa(tmp, api_keys.KEYS_FILENAME)
            saida = Path(tmp) / "saida"
            with unittest.mock.patch.object(self.empacotador, "DIST", str(pasta)), \
                    unittest.mock.patch.object(self.empacotador, "SAIDA", str(saida)), \
                    contextlib.redirect_stdout(io.StringIO()) as relato:
                codigo = self.empacotador.main()

            self.assertEqual(codigo, 1)
            self.assertFalse(saida.exists(), "o zip nao pode nem comecar")
            self.assertIn(api_keys.KEYS_FILENAME, relato.getvalue())

    def test_the_zip_and_its_check_run_before_the_installer(self):
        roteiro = (self.RAIZ / "instalador" / "gerar-entregas.py").read_text(encoding="utf-8")

        self.assertLess(
            roteiro.index('_rodar("portatil (zip)"'),
            roteiro.index('_rodar("instalador (Inno Setup)"'),
        )

    def test_no_zip_is_started_when_offline_resources_are_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = self._pasta_do_programa(tmp)
            saida = Path(tmp) / "saida"
            with unittest.mock.patch.object(self.empacotador, "DIST", str(pasta)), \
                    unittest.mock.patch.object(self.empacotador, "SAIDA", str(saida)), \
                    contextlib.redirect_stdout(io.StringIO()):
                codigo = self.empacotador.main()
            self.assertEqual(codigo, 1)
            self.assertFalse(saida.exists())

    def test_the_first_run_never_brings_a_key_file_from_beside_the_exe(self):
        """A migracao de uma instalacao antiga copia o que esta ao lado do
        `.exe`; uma chave ali nunca pode virar a chave de quem abriu."""
        self.assertNotIn(api_keys.KEYS_FILENAME, first_run.USER_FILES)


class FirstRunTests(unittest.TestCase):
    """A primeira execucao depois de instalar (ROADMAP 21)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.dados = self.base / "dados"
        self.programa = self.base / "programa"
        self.programa.mkdir()

        self.env_original = os.environ.get(app_paths.DATA_DIR_ENV)
        os.environ[app_paths.DATA_DIR_ENV] = str(self.dados)
        self.addCleanup(self.restaurar_env)

        self.program_dir_original = app_paths.program_dir
        app_paths.program_dir = lambda: str(self.programa)
        first_run.program_dir = app_paths.program_dir
        self.addCleanup(setattr, app_paths, "program_dir", self.program_dir_original)
        self.addCleanup(setattr, first_run, "program_dir", self.program_dir_original)

        self.pacote_original = first_run.packaged_glossary_path
        self.pacote = self.base / "Substituicoes-inicial.txt"
        self.pacote.write_text(
            "substituicoes = [\n    ('knight', 'cavalo', 'suggestion'),\n]\n",
            encoding="utf-8",
        )
        first_run.packaged_glossary_path = lambda: str(self.pacote)
        self.addCleanup(
            setattr, first_run, "packaged_glossary_path", self.pacote_original
        )

    def restaurar_env(self):
        if self.env_original is None:
            os.environ.pop(app_paths.DATA_DIR_ENV, None)
        else:
            os.environ[app_paths.DATA_DIR_ENV] = self.env_original

    def test_a_fresh_install_gets_the_glossary_that_ships_in_the_package(self):
        copiados = first_run.prepare_data_dir()

        destino = self.dados / "Substituicoes.txt"
        self.assertTrue(destino.exists())
        self.assertIn("Substituicoes.txt", copiados)
        self.assertIn("knight", destino.read_text(encoding="utf-8"))

    def test_data_from_a_previous_install_is_copied_and_not_moved(self):
        """Copiar, e nao mover: voltar a versao antiga tem de continuar valendo."""
        (self.programa / "Substituicoes.txt").write_text(
            "substituicoes = [\n    ('rook', 'torre', 'suggestion'),\n]\n",
            encoding="utf-8",
        )
        (self.programa / "traducoes.db").write_bytes(b"SQLite format 3\x00")

        copiados = first_run.prepare_data_dir()

        self.assertIn("Substituicoes.txt", copiados)
        self.assertIn("traducoes.db", copiados)
        self.assertIn(
            "rook", (self.dados / "Substituicoes.txt").read_text(encoding="utf-8")
        )
        self.assertTrue(
            (self.programa / "Substituicoes.txt").exists(),
            "o arquivo da instalacao anterior nao pode sumir",
        )

    def test_an_existing_glossary_is_never_overwritten(self):
        """A regra que governa o modulo inteiro, e a razao de ele existir."""
        self.dados.mkdir()
        meu = self.dados / "Substituicoes.txt"
        meu.write_text(
            "substituicoes = [\n    ('minha regra', 'curada a mao', 'automatic'),\n]\n",
            encoding="utf-8",
        )
        (self.programa / "Substituicoes.txt").write_text(
            "substituicoes = [\n    ('outra', 'coisa', 'suggestion'),\n]\n",
            encoding="utf-8",
        )

        copiados = first_run.prepare_data_dir()

        self.assertEqual(copiados, [])
        self.assertIn("curada a mao", meu.read_text(encoding="utf-8"))

    def test_running_from_source_migrates_nothing(self):
        """Pasta de dados e pasta do programa sao a mesma: nao ha de onde copiar.

        Sem esta guarda, a copia teria origem e destino iguais — e o unico
        motivo de nada quebrar hoje seria o `_copiar_se_faltar` desistir por
        acaso, que e correcao por acidente.
        """
        os.environ[app_paths.DATA_DIR_ENV] = str(self.programa)
        (self.programa / "Substituicoes.txt").write_text("substituicoes = []\n", encoding="utf-8")

        copiados = first_run.prepare_data_dir()

        self.assertEqual(copiados, [])

    def test_the_second_run_does_nothing(self):
        first_run.prepare_data_dir()
        antes = (self.dados / "Substituicoes.txt").read_bytes()

        copiados = first_run.prepare_data_dir()

        self.assertEqual(copiados, [])
        self.assertEqual((self.dados / "Substituicoes.txt").read_bytes(), antes)

    def test_the_big_folders_are_left_behind_and_the_log_says_so(self):
        (self.programa / "Substituicoes.txt").write_text("substituicoes = []\n", encoding="utf-8")
        (self.programa / "backups").mkdir()
        logs = []

        first_run.prepare_data_dir(logs.append)

        self.assertFalse((self.dados / "backups").exists())
        self.assertTrue(
            any("backups" in linha and "NAO foi copiada" in linha for linha in logs),
            f"o usuario precisa saber onde os backups ficaram: {logs}",
        )

    def test_the_data_dir_is_announced(self):
        self.assertIn(str(self.dados), first_run.describe_data_dir())

    def test_the_log_lists_what_was_copied_and_each_folder_left_behind(self):
        (self.programa / "traducoes.db").write_bytes(b"SQLite format 3\x00")
        (self.programa / "glossario.db").write_bytes(b"SQLite format 3\x00")
        (self.programa / "logs").mkdir()
        (self.programa / "backups").mkdir()
        logs = []

        copiados = first_run.prepare_data_dir(logs.append)

        self.assertEqual(copiados, ["glossario.db", "traducoes.db", "Substituicoes.txt"])
        destino = str(self.dados)
        self.assertEqual(logs, [
            f"Dados da instalacao anterior copiados para {destino}: glossario.db, traducoes.db.",
            f"  - A pasta 'backups' NAO foi copiada (pode ter centenas de MB) e continua em {self.programa}.",
            f"  - A pasta 'logs' NAO foi copiada (pode ter centenas de MB) e continua em {self.programa}.",
            f"Glossario inicial instalado em {os.path.join(destino, 'Substituicoes.txt')}.",
        ])

    def test_nothing_is_logged_without_a_copy_or_without_a_logger(self):
        (self.programa / "logs").mkdir()
        self.dados.mkdir()
        (self.dados / "Substituicoes.txt").write_text("substituicoes = []\n", encoding="utf-8")
        logs = []
        self.assertEqual(first_run.prepare_data_dir(logs.append), [])
        self.assertEqual(logs, [])
        (self.programa / "traducoes.db").write_bytes(b"SQLite format 3\x00")
        self.assertEqual(first_run.prepare_data_dir(), ["traducoes.db"])


class PruneEditorDraftsTests(unittest.TestCase):
    def test_the_oldest_drafts_go_first_and_undated_ones_before_them(self):
        ajustes = {"editor_drafts": {
            "novo": {"updated_at": "2026-12-03"},
            "velho": {"updated_at": "2026-12-01"},
            "estragado": "texto solto",
            "meio": {"updated_at": "2026-12-02"},
        }}
        self.assertEqual(settings_module.prune_editor_drafts(ajustes, 2), 2)
        self.assertEqual(sorted(ajustes["editor_drafts"]), ["meio", "novo"])
        self.assertEqual(settings_module.prune_editor_drafts(ajustes, 2), 0)

    def test_damaged_settings_have_nothing_to_prune(self):
        self.assertEqual(settings_module.prune_editor_drafts({"editor_drafts": ["x"]}), 0)


if __name__ == "__main__":
    unittest.main()


def test_ci_type_check_and_window_tests_are_blocking():
    from pathlib import Path
    workflow = (Path(__file__).resolve().parent.parent / '.github/workflows/testes.yml').read_text(encoding='utf-8')
    for step in ('mypy', 'Suite de janelas'):
        section = workflow.split(f'      - name: {step}', 1)[1].split('\n      - name:', 1)[0]
        assert 'continue-on-error: true' not in section


def test_writing_status_text_names_each_engine_state():
    from tradutor_pgn.settings_window import _writing_status_text
    from tradutor_pgn.writing_types import AssistantStatus
    both = {"spelling_enabled": True, "grammar_enabled": True}
    spelling = {"spelling_enabled": True, "grammar_enabled": False}
    grammar = {"spelling_enabled": False, "grammar_enabled": True}
    off = {"spelling_enabled": False, "grammar_enabled": False}
    casos = (
        (off, AssistantStatus("ready", "full", "detalhe"), False, "Não iniciado\nRevisão linguística desativada."),
        (both, AssistantStatus("starting", "spelling_only", "Carregando"), False, "Iniciando\nCarregando"),
        (both, AssistantStatus("restarting", "full"), False, "Iniciando"),
        (both, AssistantStatus("ready", "full"), True, "Iniciando"),
        (both, AssistantStatus("stopped", "unavailable", "Parado"), False, "Não iniciado\nParado"),
        (both, AssistantStatus("ready", "full"), False, "Completo"),
        (grammar, AssistantStatus("ready", "full"), False, "Completo"),
        (spelling, AssistantStatus("ready", "full"), False, "Somente ortografia"),
        (both, AssistantStatus("ready", "spelling_only", "Sem Java"), False, "Somente ortografia\nSem Java"),
        (spelling, AssistantStatus("failed", "unavailable", "Dicionário ausente"), False,
         "Indisponível\nDicionário ausente"),
    )
    for writing, status, testing, esperado in casos:
        assert _writing_status_text(writing, status, testing) == esperado, (writing, status, testing)