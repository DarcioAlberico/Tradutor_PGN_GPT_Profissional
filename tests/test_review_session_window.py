import sqlite3
from contextlib import closing
from unittest.mock import patch

from test_editor_windows import EditorWindowTestCase
from tradutor_pgn import edit_window
from tradutor_pgn.command_palette import run_review_command
from tradutor_pgn.database import initialize_database, save_translation


class ReviewSessionWindowTests(EditorWindowTestCase):
    module = edit_window

    def setUp(self):
        super().setUp()
        with closing(initialize_database(self.db_path)) as conn:
            for item in ("primeiro", "segundo"):
                save_translation(conn.cursor(), item, "tradução " + item, "pt", "en")
            conn.commit()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()

    def test_goal_tracks_distinct_successful_individual_verifications(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=2):
            self.assertIsNone(run_review_command(self.editor, "session_goal"))
        self.editor.save_changes(False, mark_verified=True)
        self.editor.save_changes(False, mark_verified=True)
        self.assertEqual(self.editor.review_session.count, 1)
        self.editor.select_index(1)
        self.editor.save_changes(False, mark_verified=True)
        self.assertEqual(self.editor.review_session.count, 2)
        self.assertEqual(self.editor.review_session.remaining, 0)
        self.assertIsNone(run_review_command(self.editor, "session_copy"))
        self.assertIn("2 de 2", self.root.clipboard_get())

    def test_cancel_setting_or_reset_preserves_progress(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=3):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        with patch.object(edit_window.simpledialog, "askinteger", return_value=None):
            self.editor.set_review_session_goal()
        with patch.object(edit_window.messagebox, "askyesno", return_value=False):
            self.editor.reset_review_session()
        self.assertEqual(self.editor.review_session.count, 1)
        self.assertEqual(self.editor.review_session.goal, 3)
        with patch.object(edit_window.messagebox, "askyesno", return_value=True):
            self.editor.reset_review_session()
        self.assertIsNone(self.editor.review_session.goal)
        self.assertEqual(self.editor.review_session.count, 0)

    def test_failed_verification_does_not_count(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=2):
            self.editor.set_review_session_goal()
        with patch.object(edit_window, "update_translation_by_id", side_effect=RuntimeError("erro de gravação")):
            with self.assertRaisesRegex(RuntimeError, "erro de gravação"):
                self.editor.save_changes(False, mark_verified=True)
        self.assertEqual(self.editor.review_session.count, 0)

    def test_closing_and_reopening_editor_starts_without_goal(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=2):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        self.editor.close_editor()
        new_editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertIsNone(new_editor.review_session.goal)
        self.assertEqual(new_editor.review_session.count, 0)

    def test_saved_bookmark_restores_goal_and_distinct_progress(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        self.assertTrue(self.editor.save_review_bookmark())
        self.editor.close_editor()
        new_editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertTrue(new_editor.restore_review_bookmark())
        self.assertEqual((new_editor.review_session.goal, new_editor.review_session.count), (4, 1))
        new_editor.save_changes(False, mark_verified=True)
        self.assertEqual(new_editor.review_session.count, 1)

    def test_refusing_session_replacement_preserves_current_session(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.assertTrue(self.editor.save_review_bookmark())
        with patch.object(edit_window.simpledialog, "askinteger", return_value=7):
            self.editor.set_review_session_goal()
        with patch.object(edit_window.messagebox, "askyesno", return_value=False):
            self.assertFalse(self.editor.restore_review_bookmark())
        self.assertEqual(self.editor.review_session.goal, 7)

    def test_invalid_or_legacy_session_never_destroys_current_progress(self):
        from tradutor_pgn.settings import update_settings
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        self.assertTrue(self.editor.save_review_bookmark())
        update_settings(lambda data: data["review_bookmark"].__setitem__("session", {"version": 99}))
        self.assertFalse(self.editor.restore_review_bookmark())
        self.assertEqual((self.editor.review_session.goal, self.editor.review_session.count), (4, 1))
        update_settings(lambda data: data["review_bookmark"].pop("session"))
        self.assertTrue(self.editor.restore_review_bookmark())
        self.assertEqual((self.editor.review_session.goal, self.editor.review_session.count), (4, 1))

    def test_unavailable_saved_row_does_not_replace_active_session(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.assertTrue(self.editor.save_review_bookmark())
        saved_id = self.editor.current["id"]
        with patch.object(edit_window.simpledialog, "askinteger", return_value=7):
            self.editor.set_review_session_goal()
        with closing(initialize_database(self.db_path)) as conn:
            conn.execute("DELETE FROM comments WHERE id = ?", (saved_id,))
            conn.commit()
        self.assertFalse(self.editor.restore_review_bookmark())
        self.assertEqual(self.editor.review_session.goal, 7)

    def test_changed_previously_counted_item_blocks_resume(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        counted_id = self.editor.current["id"]
        self.editor.save_changes(False, mark_verified=True)
        self.editor.select_index(1)
        self.assertTrue(self.editor.save_review_bookmark())
        with closing(initialize_database(self.db_path)) as conn:
            conn.execute("UPDATE comments SET original_comment = ? WHERE id = ?", ("novo conteúdo", counted_id))
            conn.commit()
        with patch.object(edit_window.simpledialog, "askinteger", return_value=7):
            self.editor.set_review_session_goal()
        self.assertFalse(self.editor.restore_review_bookmark())
        self.assertEqual(self.editor.review_session.goal, 7)

    def test_missing_counted_item_cannot_overwrite_saved_bookmark(self):
        from tradutor_pgn.settings import load_settings
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        counted_id = self.editor.current["id"]
        self.editor.save_changes(False, mark_verified=True)
        self.editor.select_index(1)
        self.assertTrue(self.editor.save_review_bookmark())
        before = load_settings()["review_bookmark"]
        with closing(initialize_database(self.db_path)) as conn:
            conn.execute("DELETE FROM comments WHERE id = ?", (counted_id,))
            conn.commit()
        self.assertFalse(self.editor.save_review_bookmark())
        self.assertEqual(load_settings()["review_bookmark"], before)

    def test_legacy_session_requires_explicit_confirmation(self):
        from tradutor_pgn.settings import update_settings
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        self.assertTrue(self.editor.save_review_bookmark())
        update_settings(lambda data: data["review_bookmark"].pop("session_identities"))
        self.editor.review_session.reset()
        with patch.object(edit_window.messagebox, "askyesno", return_value=False):
            self.assertFalse(self.editor.restore_review_bookmark())
        self.assertIsNone(self.editor.review_session.goal)
        with patch.object(edit_window.messagebox, "askyesno", return_value=True):
            self.assertTrue(self.editor.restore_review_bookmark())
        self.assertEqual((self.editor.review_session.goal, self.editor.review_session.count), (4, 1))

    def test_malformed_identity_list_does_not_change_session(self):
        from tradutor_pgn.settings import update_settings
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        self.assertTrue(self.editor.save_review_bookmark())
        update_settings(lambda data: data["review_bookmark"]["session_identities"].__setitem__("hashes", []))
        self.assertFalse(self.editor.restore_review_bookmark())
        self.assertEqual((self.editor.review_session.goal, self.editor.review_session.count), (4, 1))

    def restore_with_messages(self):
        with patch.object(self.editor, "show_message") as shown:
            restored = self.editor.restore_review_bookmark()
        return restored, [call.args[0] for call in shown.call_args_list]

    def test_bookmark_with_any_field_out_of_place_is_refused(self):
        from tradutor_pgn.settings import load_settings, update_settings
        self.editor.select_index(1)
        self.assertTrue(self.editor.save_review_bookmark())
        saved = load_settings()["review_bookmark"]
        self.editor.select_index(0)
        before = self.editor.current["id"]
        cases = {
            "db": ("db", "outro.db"), "file": ("file", None), "identity": ("identity", 1),
            "id zero": ("view.id", 0), "id bool": ("view.id", True), "id texto": ("view.id", "1"),
            "page negativa": ("view.page", -1), "page texto": ("view.page", "0"),
            "search": ("view.search", None), "view file": ("view.file", None),
            "mode": ("view.mode", "outro"), "status": ("view.status", "outro"),
            "source": ("view.source", "outro"), "target": ("view.target", "zz"),
        }
        for label, (field, value) in cases.items():
            with self.subTest(label):
                bookmark = dict(saved, view=dict(saved["view"]))
                target = bookmark["view"] if field.startswith("view.") else bookmark
                target[field.removeprefix("view.")] = value
                update_settings(lambda data: data.__setitem__("review_bookmark", bookmark))
                self.assertEqual(self.restore_with_messages(),
                                 (False, ["Ponto de revisão incompatível com este banco"]))
                self.assertEqual(self.editor.current["id"], before)
        update_settings(lambda data: data.__setitem__("review_bookmark", saved))
        self.assertEqual(self.restore_with_messages(), (True, ["Ponto de revisão retomado"]))
        self.assertEqual(self.editor.current["id"], saved["view"]["id"])

    def test_counted_items_identities_must_be_well_formed(self):
        from tradutor_pgn.settings import load_settings, update_settings
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        self.editor.save_changes(False, mark_verified=True)
        self.assertTrue(self.editor.save_review_bookmark())
        saved = load_settings()["review_bookmark"]
        good = saved["session_identities"]["hashes"][0]
        cases = {
            "nao e dict": "x", "versao bool": {"version": True, "hashes": [good]},
            "versao 2": {"version": 2, "hashes": [good]}, "hashes texto": {"version": 1, "hashes": good},
            "hash curto": {"version": 1, "hashes": [good[:-1]]},
            "hash maiusculo": {"version": 1, "hashes": [good.upper()]},
            "hash nao texto": {"version": 1, "hashes": [7]},
        }
        with patch.object(edit_window.simpledialog, "askinteger", return_value=7):
            self.editor.set_review_session_goal()
        for label, anchors in cases.items():
            with self.subTest(label):
                bookmark = dict(saved, session_identities=anchors)
                update_settings(lambda data: data.__setitem__("review_bookmark", bookmark))
                self.assertEqual(self.restore_with_messages(),
                                 (False, ["Identidades da sessão inválidas; ponto não retomado"]))
                self.assertEqual(self.editor.review_session.goal, 7)
        update_settings(lambda data: data.__setitem__("review_bookmark", saved))
        with patch.object(edit_window.messagebox, "askyesno", return_value=True):
            self.assertEqual(self.restore_with_messages(), (True, ["Ponto de revisão retomado"]))
        self.assertEqual((self.editor.review_session.goal, self.editor.review_session.count), (4, 1))

    def test_changed_counted_item_is_reported_as_changed(self):
        with patch.object(edit_window.simpledialog, "askinteger", return_value=4):
            self.editor.set_review_session_goal()
        counted_id = self.editor.current["id"]
        self.editor.save_changes(False, mark_verified=True)
        self.editor.select_index(1)
        self.assertTrue(self.editor.save_review_bookmark())
        with closing(initialize_database(self.db_path)) as conn:
            conn.execute("UPDATE comments SET original_comment = ? WHERE id = ?", ("novo conteúdo", counted_id))
            conn.commit()
        self.assertEqual(self.restore_with_messages(),
                         (False, ["Itens contados mudaram no banco; ponto não retomado"]))

    def test_unreadable_database_keeps_the_open_row(self):
        self.assertTrue(self.editor.save_review_bookmark())
        before = self.editor.current["id"]
        with patch.object(edit_window, "open_database_readonly", side_effect=sqlite3.OperationalError("travado")):
            self.assertEqual(self.restore_with_messages(),
                             (False, ["Não foi possível conferir os itens contados; ponto não retomado"]))
        self.assertEqual(self.editor.current["id"], before)

    def test_bookmark_whose_book_left_the_list_puts_the_previous_view_back(self):
        from tradutor_pgn.settings import update_settings
        self.editor.select_index(1)
        self.assertTrue(self.editor.save_review_bookmark())
        self.editor.select_index(0)
        self.editor.search_text.set("primeiro")
        self.editor.apply_search()
        before = (self.editor.current["id"], self.editor.state.active_search)
        update_settings(lambda data: data["review_bookmark"].__setitem__("file", "C:/sem-livro.pgn"))
        restored, messages = self.restore_with_messages()
        self.assertFalse(restored)
        self.assertEqual(messages[-1], "O ponto guardado não está mais no filtro")
        self.assertEqual((self.editor.current["id"], self.editor.state.active_search), before)

    def test_a_bookmark_needs_an_open_row_and_a_writable_file(self):
        with patch.object(edit_window, "update_settings", side_effect=OSError("disco cheio")):
            self.assertFalse(self.editor.save_review_bookmark())
        self.assertIn("guardar o ponto", self.editor.msg_label.cget("text"))

        with patch.object(self.editor, "save_changes", side_effect=lambda: self.editor.clear_current()):
            self.assertFalse(self.editor.save_review_bookmark())
        self.assertIn("saiu do filtro", self.editor.msg_label.cget("text"))

        self.assertFalse(self.editor.save_review_bookmark())
        self.assertIn("Selecione uma", self.editor.msg_label.cget("text"))

    def test_automatic_rules_reload_the_list_and_keep_the_open_row(self):
        self.editor.select_index(1)
        aberta = self.editor.current["id"]
        with patch.object(edit_window, "apply_automatic_rules_to_database") as aplicar:
            self.editor.apply_automatic_rules_for_current_language()
        concluido = aplicar.call_args.kwargs["on_finish"]
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("UPDATE comments SET translated_comment = 'reescrita'")

        concluido({"changed": 0})
        self.assertNotEqual(self.editor.draft_text(), "reescrita")
        concluido({"changed": 2})
        self.assertEqual((self.editor.current["id"], self.editor.draft_text()), (aberta, "reescrita"))
        self.assertIn("2 traducao", self.editor.msg_label.cget("text"))

        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("DELETE FROM comments")
        concluido({"changed": 1})
        self.assertIsNone(self.editor.current["id"])
