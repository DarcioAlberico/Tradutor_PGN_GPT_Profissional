from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from test_editor_windows import EditorWindowTestCase
from tradutor_pgn import edit_window
from tradutor_pgn.command_palette import run_review_command
from tradutor_pgn.database import initialize_database, record_occurrences, resolve_comment_ids, save_translation
from test_occurrence_context import FEN_ONE, FEN_TWO


class OccurrenceContextWindowTests(EditorWindowTestCase):
    module = edit_window

    def setUp(self):
        super().setUp()
        with closing(initialize_database(self.db_path)) as conn:
            cur = conn.cursor()
            save_translation(cur, "Better is...", "Melhor é...", "pt", "en")
            save_translation(cur, "Other", "Outro", "pt", "en")
            ids = resolve_comment_ids(cur, "pt", ["Better is...", "Other"], "en")
            record_occurrences(cur, "sensitive.pgn", [(1, 1, 1, "Better is..."),
                               (2, 1, 2, "Better is...")], ids, fens=[FEN_ONE, FEN_TWO])
            conn.commit()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()

    def run_inline(self, before_done=lambda: None):
        def run(_parent, _title, work, on_success=None, **_kwargs):
            task = SimpleNamespace(raise_if_canceled=lambda: None, cancelado=lambda: False)
            result = work(task)
            before_done()
            on_success(result)
        return patch.object(edit_window, "run_with_progress", side_effect=run)

    def test_palette_opens_aggregate_diagnostic_without_changing_text(self):
        before = self.editor.trans_text.get("1.0", "end")
        with self.run_inline(), patch.object(edit_window.messagebox, "showinfo") as info:
            self.assertIsNone(run_review_command(self.editor, "context_comparison"))
        self.assertIn("2 posições distintas", info.call_args.args[1])
        self.assertNotIn("sensitive", info.call_args.args[1])
        self.assertEqual(self.editor.trans_text.get("1.0", "end"), before)

    def test_does_not_show_stale_diagnostic_after_selection_changes(self):
        with self.run_inline(lambda: self.editor.select_index(1)), patch.object(edit_window.messagebox, "showinfo") as info:
            self.editor.show_occurrence_contexts()
        info.assert_not_called()
        self.assertFalse(self.editor.context_diagnostic_pending)
