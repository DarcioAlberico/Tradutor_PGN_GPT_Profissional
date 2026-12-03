from unittest.mock import patch

from test_editor_windows import EditorWindowTestCase
from tradutor_pgn import glossary_editor


class GlossaryCommandPaletteWindowTests(EditorWindowTestCase):
    module = glossary_editor

    def test_diagnostic_search_filters_visible_editor_entries(self):
        editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        editor.state.entries = [("rook", "torre", "suggestion"), ("rook", "castelo", "suggestion")]
        editor.state.diagnostics = [["Mesmo original com substituição diferente."], []]
        editor.search_text.set("diagnóstico:conflito")
        editor.apply_filter()
        self.pump()
        self.assertEqual(editor.state.filtered_indices, [0])
        self.assertIn("No filtro: 1", editor.counts_label.cget("text"))
        self.assertIn("Conflitos: 1", editor.counts_label.cget("text"))
        editor.copy_filtered_summary()
        summary = editor.win.clipboard_get()
        self.assertIn("Resultado do filtro: 1 regras", summary)
        self.assertNotIn("rook", summary)

    def test_ctrl_k_opens_contextual_palette_and_runs_existing_action(self):
        editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.assertTrue(editor.win.bind("<Control-k>"))
        self.assertIn("Comandos (Ctrl+K)", editor.buttons)
        with patch.object(editor, "new_entry") as action:
            editor.open_command_palette()
            self.pump()
            palette = editor.command_palette
            self.assertIn("copy_import_report", [item.id for item in palette.items])
            palette.query.set("nova regra")
            self.pump()
            self.assertIn("Ctrl+N", palette.listbox.get(0))
            editor.open_command_palette()
            self.assertIs(editor.command_palette, palette)
            palette.execute()
            action.assert_called_once_with()
            self.assertFalse(palette.win.winfo_exists())

    def test_button_opens_palette_with_escape_binding_and_closes_independently(self):
        editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        editor.buttons["Comandos (Ctrl+K)"].invoke()
        self.pump()
        palette = editor.command_palette
        self.assertTrue(palette.win.bind("<Escape>"))
        palette.win.destroy()
        self.pump()
        self.assertFalse(palette.win.winfo_exists())
        self.assertTrue(editor.win.winfo_exists())
