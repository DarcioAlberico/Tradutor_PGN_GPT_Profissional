from test_editor_windows import EditorWindowTestCase
from tradutor_pgn import glossario, glossary_editor
from tradutor_pgn.command_palette import run_glossary_command
from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
from unittest.mock import patch


class GlossaryMultiSelectionWindowTests(EditorWindowTestCase):
    module = glossary_editor

    def setUp(self):
        super().setUp()
        entries = [(f"termo{i:03}", f"resultado{i:03}", "suggestion", 0, "pt") for i in range(155)]
        glossario.save_glossary_entries(entries, glossario._default_substitutions_path(), create_backup=False)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()

    def test_mark_and_filter_preserve_selection_and_draft(self):
        editor = self.editor
        self.assertTrue(editor.win.bind("<Control-m>"))
        first_id = editor.state.selected_id
        editor.set_text(editor.new_text, "rascunho")
        editor.mark_dirty()
        self.assertIsNone(run_glossary_command(editor, "mark_selected"))
        self.assertEqual(editor.state.marked_ids, {first_id})
        editor.search_text.set("termo154")
        editor.apply_filter()
        self.assertIn("fora do filtro", editor.list_count_label.cget("text"))
        self.assertIsNone(run_glossary_command(editor, "mark_filtered"))
        self.assertEqual(len(editor.state.marked_ids), 2)
        self.assertEqual(editor.current_pair()[1], "rascunho")
        self.assertIsNone(run_glossary_command(editor, "copy_marked_summary"))
        summary = self.root.clipboard_get()
        self.assertIn("2 regras", summary)
        self.assertNotIn("termo", summary)
        self.assertIsNone(run_glossary_command(editor, "clear_marked"))
        self.assertEqual(editor.state.marked_ids, set())

    def test_select_filtered_covers_other_pages_and_revision_change_clears(self):
        editor = self.editor
        editor.mark_filtered()
        self.assertEqual(len(editor.state.marked_ids), 155)
        editor.change_page(1)
        self.assertTrue(editor.row_buttons[0][1].cget("text").startswith("[x]"))
        revision = editor.state.catalog_revision
        editor.catalog.add(GlossaryEntryDraft("novo", "novo resultado"), revision)
        editor.load_rows_from_file()
        editor.apply_filter()
        self.assertEqual(editor.state.marked_ids, set())

    def test_toggle_is_reversible_without_changing_rule_or_draft(self):
        editor = self.editor
        before = editor.catalog.list_entries()
        editor.set_text(editor.new_text, "alteração não salva")
        editor.mark_dirty()
        editor.toggle_marked_entry()
        self.assertEqual(len(editor.state.marked_ids), 1)
        self.assertTrue(editor.row_buttons[0][1].cget("text").startswith("[x]"))
        editor.toggle_marked_entry()
        self.assertEqual(editor.state.marked_ids, set())
        self.assertEqual(editor.current_pair()[1], "alteração não salva")
        self.assertTrue(editor.state.dirty)
        self.assertEqual(editor.catalog.list_entries(), before)

    def test_shortcut_in_text_field_does_not_insert_a_newline(self):
        editor = self.editor
        original = editor.current_pair()
        editor.win.deiconify()
        self.pump()
        editor.orig_text._textbox.focus_force()
        self.pump()
        editor.orig_text._textbox.event_generate("<Control-m>")
        self.pump()
        self.assertEqual(editor.current_pair(), original)
        self.assertEqual(editor.state.marked_ids, {editor.state.selected_id})

    def test_batch_priority_changes_only_marked_rules_after_confirmation(self):
        editor = self.editor
        editor.toggle_marked_entry()
        selected = editor.state.selected_id
        with patch.object(glossary_editor.simpledialog, "askstring", return_value="7"), \
             patch.object(glossary_editor.messagebox, "askyesno", return_value=True):
            self.assertIsNone(run_glossary_command(editor, "bulk_priority"))
        snapshot = editor.catalog.list_entries()
        self.assertEqual(next(e.priority for e in snapshot.entries if e.stable_id == selected), 7)
        self.assertTrue(all(e.priority == 0 for e in snapshot.entries if e.stable_id != selected))

    def test_cancel_batch_preserves_draft_and_catalog(self):
        editor = self.editor
        editor.toggle_marked_entry()
        editor.set_text(editor.new_text, "rascunho")
        editor.mark_dirty()
        before = editor.catalog.list_entries()
        with patch.object(glossary_editor.messagebox, "askyesno", return_value=False):
            self.assertIsNone(run_glossary_command(editor, "bulk_priority"))
        self.assertEqual(editor.catalog.list_entries(), before)
        self.assertEqual(editor.current_pair()[1], "rascunho")

    def test_batch_scope_and_type_are_available_from_palette(self):
        editor = self.editor
        editor.toggle_marked_entry()
        selected = editor.state.selected_id
        for command, value in (("bulk_scope", "en>pt"), ("bulk_type", "limpeza")):
            with patch.object(glossary_editor.simpledialog, "askstring", return_value=value), \
                 patch.object(glossary_editor.messagebox, "askyesno", return_value=True):
                self.assertIsNone(run_glossary_command(editor, command))
            editor.state.selected_id = selected
            editor.toggle_marked_entry()
        entry = next(e for e in editor.catalog.list_entries().entries if e.stable_id == selected)
        self.assertEqual((entry.scope, entry.rule_type), ("en>pt", "cleanup"))

    def test_batch_rejects_stale_catalog_without_discarding_draft(self):
        editor = self.editor
        editor.toggle_marked_entry()
        editor.set_text(editor.new_text, "rascunho preservado")
        editor.mark_dirty()
        editor.catalog.add(GlossaryEntryDraft("adicional", "tradução"), editor.state.catalog_revision)
        before = editor.catalog.list_entries()
        with patch.object(glossary_editor.simpledialog, "askstring", return_value="7"), \
             patch.object(glossary_editor.messagebox, "askyesno", return_value=True), \
             patch.object(glossary_editor.messagebox, "showerror") as error:
            self.assertIsNone(run_glossary_command(editor, "bulk_priority"))
        error.assert_called_once()
        self.assertEqual(editor.catalog.list_entries(), before)
        self.assertEqual(editor.current_pair()[1], "rascunho preservado")
        self.assertTrue(editor.state.dirty)

    def test_blank_batch_scope_does_not_turn_rules_global(self):
        editor = self.editor
        editor.toggle_marked_entry()
        before = editor.catalog.list_entries()
        with patch.object(glossary_editor.simpledialog, "askstring", return_value="   "), \
             patch.object(glossary_editor.messagebox, "askyesno", return_value=True) as confirm:
            self.assertIsNone(run_glossary_command(editor, "bulk_scope"))
        confirm.assert_not_called()
        self.assertEqual(editor.catalog.list_entries(), before)

    def test_batch_delete_removes_only_marked_rules_after_backup_and_confirmation(self):
        editor = self.editor
        editor.toggle_marked_entry()
        editor.search_text.set("termo154")
        editor.apply_filter()
        editor.mark_filtered()
        marked = set(editor.state.marked_ids)
        self.assertEqual(len(marked), 2)
        with patch.object(glossary_editor.messagebox, "askyesno", return_value=True) as confirm:
            self.assertIsNone(run_glossary_command(editor, "bulk_delete"))
        message = confirm.call_args.args[1]
        self.assertIn("2 regra(s)", message)
        self.assertIn("1 fora do filtro", message)
        self.assertIn("Backup", message)
        snapshot = editor.catalog.list_entries()
        self.assertEqual(len(snapshot.entries), 153)
        self.assertFalse(marked & {e.stable_id for e in snapshot.entries})
        self.assertEqual(editor.state.marked_ids, set())

    def test_cancel_batch_delete_preserves_catalog_draft_and_marks(self):
        editor = self.editor
        editor.toggle_marked_entry()
        editor.set_text(editor.new_text, "rascunho")
        editor.mark_dirty()
        before = editor.catalog.list_entries()
        with patch.object(glossary_editor.messagebox, "askyesno", return_value=False):
            self.assertIsNone(run_glossary_command(editor, "bulk_delete"))
        self.assertEqual(editor.catalog.list_entries(), before)
        self.assertEqual(editor.current_pair()[1], "rascunho")
        self.assertEqual(len(editor.state.marked_ids), 1)

    def test_batch_delete_rejects_stale_catalog(self):
        editor = self.editor
        editor.toggle_marked_entry()
        editor.catalog.add(GlossaryEntryDraft("adicional", "tradução"), editor.state.catalog_revision)
        before = editor.catalog.list_entries()
        with patch.object(glossary_editor.messagebox, "askyesno", return_value=True), \
             patch.object(glossary_editor.messagebox, "showerror") as error:
            self.assertIsNone(run_glossary_command(editor, "bulk_delete"))
        error.assert_called_once()
        self.assertEqual(editor.catalog.list_entries(), before)
