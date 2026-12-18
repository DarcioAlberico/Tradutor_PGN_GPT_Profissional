import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from test_editor_windows import EditorWindowTestCase
from tradutor_pgn import edit_window
from tradutor_pgn.command_palette import run_review_command
from tradutor_pgn.database import initialize_database, record_occurrences, resolve_comment_ids, save_translation


class ReviewPriorityWindowTests(EditorWindowTestCase):
    module = edit_window

    def setUp(self):
        super().setUp()
        with closing(initialize_database(self.db_path)) as conn:
            cur = conn.cursor()
            for text in ("alpha", "beta", "gamma"):
                save_translation(cur, text, text, "pt", "en")
            self.ids = resolve_comment_ids(cur, "pt", ["alpha", "beta", "gamma"], "en")
            record_occurrences(cur, "a.pgn", [(1, 1, 1, "beta"), (2, 1, 2, "beta"),
                                              (3, 1, 3, "gamma")], self.ids)
            conn.commit()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()

    def inline(self, before_success=lambda: None):
        def run(_parent, _title, work, on_success=None, **_kwargs):
            task = SimpleNamespace(raise_if_canceled=lambda: None, cancelado=lambda: False)
            result = work(task)
            before_success()
            on_success(result)
        return patch.object(edit_window, "run_with_progress", side_effect=run)

    def test_palette_navigates_to_most_frequent_other_pending_warning(self):
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])
        self.assertTrue(self.editor.win.bind("<Control-F7>"))
        with self.inline():
            self.assertIsNone(run_review_command(self.editor, "frequent_warning"))
        self.assertEqual(self.editor.current["id"], self.ids["beta"])

    def test_does_not_jump_when_target_becomes_verified(self):
        def verify():
            with closing(initialize_database(self.db_path)) as conn:
                conn.execute("UPDATE comments SET verified = 1 WHERE id = ?", (self.ids["beta"],))
                conn.commit()
        with self.inline(verify):
            self.editor.go_to_frequent_warning()
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])

    def test_does_not_discard_text_entered_while_search_runs(self):
        def edit():
            self.editor.trans_text.insert("end", " rascunho")
            self.editor.set_dirty(True)
        with self.inline(edit):
            self.editor.go_to_frequent_warning()
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])
        self.assertIn("rascunho", self.editor.trans_text.get("1.0", "end"))

    def test_changed_search_during_query_does_not_jump(self):
        def change_filter():
            self.editor.state.active_search = "outra busca"
        with self.inline(change_filter):
            self.editor.go_to_frequent_warning()
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])

    def test_canceling_query_keeps_selection_and_clears_pending_state(self):
        def run(_parent, _title, work, on_cancel=None, **_kwargs):
            from tradutor_pgn.background_task import TaskCanceled
            def canceled():
                raise TaskCanceled()
            try:
                work(SimpleNamespace(raise_if_canceled=canceled))
            except TaskCanceled:
                on_cancel(None)
        with patch.object(edit_window, "run_with_progress", side_effect=run):
            self.editor.go_to_frequent_warning()
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])
        self.assertFalse(self.editor.frequent_warning_pending)

    def search_with_messages(self, before_success=lambda: None, found=None):
        messages = []
        self.editor.show_message = messages.append
        with self.inline(before_success):
            if found is None:
                self.editor.go_to_frequent_warning()
            else:
                with patch.object(edit_window, "find_frequent_pending_warning", return_value=found):
                    self.editor.go_to_frequent_warning()
        return messages

    def test_reports_when_no_other_warning_is_pending(self):
        with patch.object(edit_window, "find_frequent_pending_warning", return_value=None):
            messages = self.search_with_messages()
        self.assertEqual(messages, ["Nenhum outro aviso QA pendente nos filtros atuais"])
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])

    def test_reports_the_frequency_or_that_it_is_unknown(self):
        messages = self.search_with_messages()
        self.assertEqual(messages[-1], "Aviso QA pendente: 2 ocorrência(s) registrada(s) na consulta")
        messages = self.search_with_messages(found=(self.ids["gamma"], None))
        self.assertEqual(messages[-1], "Aviso QA pendente: frequência desconhecida na consulta")
        self.assertEqual(self.editor.current["id"], self.ids["gamma"])

    def test_reports_a_database_error_while_checking_the_target(self):
        broken = patch.object(edit_window, "open_database_readonly",
                              side_effect=sqlite3.OperationalError("travado"))
        self.addCleanup(broken.stop)
        messages = self.search_with_messages(broken.start)
        self.assertEqual(messages, ["Não foi possível conferir o aviso: travado"])
        self.assertEqual(self.editor.current["id"], self.ids["alpha"])

    def test_reports_a_target_that_left_the_filters(self):
        self.editor.jump_to_id = lambda _row_id: False
        messages = self.search_with_messages()
        self.assertEqual(messages, ["O aviso não está mais nos filtros atuais"])
