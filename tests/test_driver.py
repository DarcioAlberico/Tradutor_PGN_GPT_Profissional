"""O driver que abre o app de verdade (`.claude/skills/run-tradutor-pgn`).

Ele quebrou em silencio duas vezes — quando o PGN traduzido mudou de pasta e
quando o glossario passou para o catalogo — porque nenhum teste o executava.
"""

import importlib.util
import os
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import pytest

import gui_harness
from tradutor_pgn import app_paths, stats_window, translation_worker

DRIVER = (
    Path(__file__).resolve().parent.parent
    / ".claude" / "skills" / "run-tradutor-pgn" / "driver.py"
)


def load_driver():
    spec = importlib.util.spec_from_file_location("driver_do_app", DRIVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


driver = load_driver()

PGN = '[Event "T"]\n\n1. e4 {A quiet move.} e5 *\n'


class RunWorkerTests(unittest.TestCase):
    def run_worker(self, **kwargs):
        app, saida, dados = driver.run_worker(PGN, verboso=False, **kwargs)
        self.addCleanup(driver.shutil.rmtree, dados, ignore_errors=True)
        return app, saida, dados

    def test_it_returns_the_translated_file(self):
        _app, saida, dados = self.run_worker()

        self.assertIsNotNone(saida, "o driver nao achou o PGN gerado")
        self.assertTrue(Path(saida).is_relative_to(dados))
        self.assertIn("{[A quiet move.]}", Path(saida).read_text(encoding="utf-8"))

    def test_without_an_answer_there_is_no_file(self):
        _app, saida, _dados = self.run_worker(traduzir=lambda *_a, **_k: None)

        self.assertIsNone(saida)

    def test_the_users_data_folder_is_never_touched(self):
        with tempfile.TemporaryDirectory() as reais:
            with mock.patch.dict(os.environ, {app_paths.DATA_DIR_ENV: reais}):
                _app, saida, dados = self.run_worker()
                self.assertEqual(os.environ[app_paths.DATA_DIR_ENV], reais)

            self.assertEqual(os.listdir(reais), [])
        self.assertTrue(Path(saida).is_relative_to(dados))

    def test_the_program_is_left_as_it_was(self):
        antes = (sys.argv[0], translation_worker.translate_text, translation_worker.messagebox)

        self.run_worker()

        self.assertEqual(
            (sys.argv[0], translation_worker.translate_text, translation_worker.messagebox),
            antes,
        )


class SeedTests(unittest.TestCase):
    def test_it_refuses_to_write_on_the_real_data(self):
        with self.assertRaisesRegex(RuntimeError, "sandbox"):
            driver.Driver(sandbox=False).seed(traducoes=[("a", "b")])


@pytest.mark.gui
@unittest.skipUnless(gui_harness.DISPLAY, "sem display para o Tk")
class DriverWindowTests(unittest.TestCase):
    def test_the_app_opens_clean_and_everything_is_undone(self):
        def estado():
            return (
                sys.argv[0],
                os.environ.get(app_paths.DATA_DIR_ENV),
                translation_worker.translate_text,
                translation_worker.messagebox,
                stats_window.filedialog,
                tk.Menu.tk_popup,
            )

        antes = estado()
        with driver.Driver() as d:
            dados = d.dir_dados
            d.fake_network()
            self.assertEqual(app_paths.data_dir(), dados)
            self.assertEqual(app_paths.program_dir(), dados)
            self.assertIsNot(stats_window.filedialog, antes[4])
            self.assertNotIn("Erro", d.log())
            # Um termo inventado: os de xadrez ja vem na terminologia embutida.
            d.seed(glossario_entradas=[("zugzwump", "zugzumba", "suggestion")])
            self.assertIn(
                ("zugzwump", "zugzumba"), [r[:2] for r in d.app.glossary_substitutions]
            )

        self.assertEqual(estado(), antes)
        self.assertIsNone(d.root)
        self.assertFalse(os.path.exists(dados))

    def test_a_failed_start_is_undone_too(self):
        antes = sys.argv[0]
        with mock.patch("tradutor_pgn.app.PGNTranslatorApp", side_effect=ValueError("quebrou")):
            with self.assertRaisesRegex(ValueError, "quebrou"):
                driver.Driver().start()

        self.assertEqual(sys.argv[0], antes)

    def test_the_whole_tour_passes(self):
        medida = gui_harness.criar_root()
        tela = (medida.winfo_screenwidth(), medida.winfo_screenheight())
        medida.destroy()
        if tela[0] < gui_harness.SCREEN_NEEDED[0] or tela[1] < gui_harness.SCREEN_NEEDED[1]:
            self.skipTest(f"tela {tela}: a maior janela nao cabe")

        # A captura le a tela e pede Pillow, que o projeto nao instala.
        capturas = []
        with mock.patch.object(
            driver.Driver, "shot", lambda _d, nome, _alvo=None: capturas.append(nome)
        ):
            driver.smoke()

        self.assertEqual(len(capturas), 6)


if __name__ == "__main__":
    unittest.main()
