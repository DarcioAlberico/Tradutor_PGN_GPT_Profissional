from unittest.mock import patch
from contextlib import closing

from test_editor_windows import EditorWindowTestCase
from tradutor_pgn import edit_window
from tradutor_pgn.database import initialize_database, save_translation


class TranslationEditorPaletteWindowTests(EditorWindowTestCase):
    module = edit_window

    def test_palette_marks_doubt_and_preserves_edited_translation_and_note(self):
        from tradutor_pgn.command_palette import run_review_command
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "Original", "Inicial", "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        row_id = editor.current["id"]
        editor.trans_text.delete("1.0", "end")
        editor.trans_text.insert("1.0", "Tradução editada")
        editor.reviewer_note_text.set("Consultar autor")
        self.assertIsNone(run_review_command(editor, "review_doubt"))
        with closing(initialize_database(self.db_path)) as conn:
            row = conn.execute("SELECT translated_comment, review_status, reviewer_note FROM comments WHERE id = ?",
                               (row_id,)).fetchone()
        self.assertEqual(tuple(row), ("Tradução editada", "doubt", "Consultar autor"))

    def test_palette_marks_page_and_clears_selection_without_changing_draft(self):
        from tradutor_pgn.command_palette import run_review_command
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "Primeiro", "Um", "pt", "en")
            save_translation(conn.cursor(), "Segundo", "Dois", "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.trans_text.delete("1.0", "end")
        editor.trans_text.insert("1.0", "rascunho")
        self.assertIsNone(run_review_command(editor, "select_page"))
        self.assertEqual(len(editor.state.selected_ids), 2)
        self.assertIsNone(run_review_command(editor, "clear_selection"))
        self.assertFalse(editor.state.selected_ids)
        self.assertEqual(editor.trans_text.get("1.0", "end-1c"), "rascunho")

    def test_saved_review_position_can_be_restored_after_reopening(self):
        with closing(initialize_database(self.db_path)) as conn:
            for text in ("Primeiro", "Segundo", "Terceiro"):
                save_translation(conn.cursor(), text, "Tradução " + text, "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.select_index(1)
        expected_id = editor.current["id"]
        self.assertTrue(editor.save_review_bookmark())
        editor.close_editor()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertNotEqual(editor.current["id"], expected_id)
        self.assertTrue(editor.restore_review_bookmark())
        self.assertEqual(editor.current["id"], expected_id)

    def test_saved_review_position_rejects_reused_id(self):
        with closing(initialize_database(self.db_path)) as conn:
            for text in ("Primeiro", "Segundo"):
                save_translation(conn.cursor(), text, "Tradução " + text, "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.select_index(1)
        saved_id = editor.current["id"]
        self.assertTrue(editor.save_review_bookmark())
        editor.select_index(0)
        before = editor.current["id"]
        with closing(initialize_database(self.db_path)) as conn:
            conn.execute("UPDATE comments SET original_comment = ? WHERE id = ?", ("Outro texto", saved_id))
            conn.commit()
        self.assertFalse(editor.restore_review_bookmark())
        self.assertEqual(editor.current["id"], before)

    def test_review_bookmark_can_be_removed_without_changing_the_open_row(self):
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "Primeiro", "Tradução", "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        row_id = editor.current["id"]
        self.assertTrue(editor.save_review_bookmark())
        self.assertTrue(editor.clear_review_bookmark())
        self.assertEqual(editor.current["id"], row_id)
        self.assertFalse(editor.restore_review_bookmark())

    def test_review_bookmark_restores_search_and_filter(self):
        with closing(initialize_database(self.db_path)) as conn:
            for text in ("AAA primeiro", "BBB segundo", "CCC terceiro"):
                save_translation(conn.cursor(), text, "Tradução " + text, "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.search_text.set("BBB")
        editor.apply_search()
        self.assertTrue(editor.current["orig"].startswith("BBB"))
        self.assertTrue(editor.save_review_bookmark())
        editor.clear_search()
        self.assertTrue(editor.restore_review_bookmark())
        self.assertEqual(editor.state.active_search, "BBB")
        self.assertTrue(editor.current["orig"].startswith("BBB"))

    def test_review_bookmark_invalid_saved_data_keeps_current_selection(self):
        from tradutor_pgn.settings import update_settings
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "Primeiro", "Tradução", "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertTrue(editor.save_review_bookmark())
        before = editor.current["id"]
        update_settings(lambda data: data["review_bookmark"]["view"].__setitem__("target", []))
        self.assertFalse(editor.restore_review_bookmark())
        self.assertEqual(editor.current["id"], before)

    def test_suggestion_panel_can_be_collapsed_and_restored_across_sessions(self):
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertIn(str(editor.sugg_frame), tuple(map(str, editor.bottom_pane.panes())))
        editor.btn_toggle_suggestions.invoke()
        self.pump()
        self.assertNotIn(str(editor.sugg_frame), tuple(map(str, editor.bottom_pane.panes())))
        editor.close_editor()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertNotIn(str(editor.sugg_frame), tuple(map(str, editor.bottom_pane.panes())))
        editor.btn_toggle_suggestions.invoke()
        self.pump()
        self.assertIn(str(editor.sugg_frame), tuple(map(str, editor.bottom_pane.panes())))

    def test_collapsing_suggestions_keeps_unsaved_text_and_sash_position(self):
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "original", "tradução", "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.trans_text.delete("1.0", "end")
        editor.trans_text.insert("1.0", "rascunho ainda não salvo")
        editor.bottom_pane.sash_place(0, 400, 0)
        self.pump()
        before = editor.bottom_pane.sash_coord(0)[0]
        editor.btn_toggle_suggestions.invoke()
        editor.btn_toggle_suggestions.invoke()
        self.pump()
        self.assertEqual(editor.trans_text.get("1.0", "end-1c"), "rascunho ainda não salvo")
        self.assertAlmostEqual(editor.bottom_pane.sash_coord(0)[0], before, delta=5)

    def test_save_and_advance_is_optional_and_remembered(self):
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "Primeiro", "Um", "pt", "en")
            save_translation(conn.cursor(), "Segundo", "Dois", "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        first = editor.current["id"]
        self.assertFalse(editor.save_and_advance_var.get())
        editor.btn_save_plain.invoke()
        self.assertEqual(editor.current["id"], first)
        editor.save_and_advance_checkbox.toggle()
        editor.trans_text.delete("1.0", "end")
        editor.trans_text.insert("1.0", "Alterado")
        editor.btn_save_plain.invoke()
        self.pump()
        self.assertNotEqual(editor.current["id"], first)
        with closing(initialize_database(self.db_path)) as conn:
            saved = conn.execute("SELECT translated_comment FROM comments WHERE id = ?", (first,)).fetchone()
            self.assertEqual(saved[0], "Alterado")
        editor.close_editor()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertTrue(editor.save_and_advance_var.get())

    def test_save_and_advance_does_not_skip_when_qa_filter_removes_row(self):
        with closing(initialize_database(self.db_path)) as conn:
            for text in ("AAA igual", "BBB igual", "CCC igual"):
                save_translation(conn.cursor(), text, text, "pt", "en")
            conn.commit()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.status_segment.set("Avisos QA")
        editor.toggle_filter()
        self.pump()
        self.assertTrue(editor.current["orig"].startswith("AAA"))
        editor.save_and_advance_checkbox.toggle()
        editor.trans_text.delete("1.0", "end")
        editor.trans_text.insert("1.0", "tradução corrigida e revisada")
        editor.btn_save_plain.invoke()
        self.pump()
        self.assertTrue(editor.current["orig"].startswith("BBB"))

    def test_save_and_advance_crosses_page_boundary(self):
        with closing(initialize_database(self.db_path)) as conn:
            for text in ("Primeiro", "Segundo"):
                save_translation(conn.cursor(), text, "Tradução " + text, "pt", "en")
            conn.commit()
        with patch.object(edit_window, "PAGE_SIZE", 1):
            editor = edit_window.open_translation_editor(self.app)
            self.pump()
            first = editor.current["id"]
            editor.save_and_advance_checkbox.toggle()
            editor.btn_save_plain.invoke()
            self.pump()
            self.assertEqual(editor.state.page_index, 1)
            self.assertNotEqual(editor.current["id"], first)

    def test_palette_exposes_board_command_and_reports_missing_position(self):
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.board_fen = None
        editor.open_command_palette()
        self.pump()
        palette = editor.command_palette
        palette.query.set("descrição posição")
        self.pump()
        self.assertEqual(len(palette.items), 1)
        self.assertIn("F8", palette.listbox.get(0))
        self.assertIn("indisponível", palette.listbox.get(0))
        palette.execute()
        self.assertTrue(palette.win.winfo_exists())
        self.assertIn("posição", palette.status.cget("text"))

    def test_button_opens_contextual_palette_and_dispatches_existing_action(self):
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertTrue(editor.win.bind("<Control-k>"))
        self.assertIn("Ctrl+K", editor.command_palette_button.cget("text"))
        with patch.object(editor, "focus_search") as action:
            editor.command_palette_button.invoke()
            self.pump()
            palette = editor.command_palette
            palette.query.set("buscar lista")
            self.pump()
            self.assertIn("Ctrl+L", palette.listbox.get(0))
            editor.open_command_palette()
            self.assertIs(editor.command_palette, palette)
            palette.execute()
            action.assert_called_once_with()
            self.assertFalse(palette.win.winfo_exists())
        self.assertTrue(editor.win.winfo_exists())
