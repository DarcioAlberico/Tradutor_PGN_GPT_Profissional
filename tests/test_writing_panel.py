from gui_harness import GuiTestCase
from dataclasses import replace
from tradutor_pgn import writing_panel
from tradutor_pgn.writing_types import AssistantStatus, WritingIssue


def issue(start=0, version=1, category="SPELLING"):
    return WritingIssue("", "SPELLING_UNKNOWN_WORD", category, start, start + 5,
                        "errao", "Grafia", "Confira a grafia.", ("erro", "errado"),
                        "error", "test", version)


class WritingPanelTests(GuiTestCase):
    def test_verbal_agreement_is_named_in_issue_list(self):
        self.panel.set_snapshot((issue(category="VERBAL_AGREEMENT"),))
        self.assertIn("Concordância verbal", self.panel.issue_buttons[0].cget("text"))

    def setUp(self):
        super().setUp()
        self.selected = []
        self.applied = []
        self.panel = writing_panel.WritingPanel(
            self.root, on_select=self.selected.append,
            on_apply=lambda item, text: self.applied.append((item, text)),
        )
        self.panel.pack()

    def test_progressive_prefix_preserves_choice_and_apply_captures_it(self):
        first = replace(issue(), suggestions_state="partial")
        self.panel.set_snapshot((first,), AssistantStatus("ready", "spelling_only"))
        self.panel.suggestions.set("errado")
        updated = replace(first, suggestions=("erro", "errado", "errada"), suggestions_state="timed_out")
        self.panel.set_snapshot((updated,))
        self.assertEqual(self.panel.suggestions.get(), "errado")
        self.assertIn("limite", self.panel.suggestion_status.cget("text"))
        self.panel.apply_button.invoke()
        self.assertEqual(self.applied, [(updated, "errado")])

    def test_loading_empty_and_timeout_are_distinct_and_retry_is_explicit(self):
        retried = []
        self.panel.callbacks["retry_suggestions"] = retried.append
        pending = replace(issue(), suggestions=(), suggestions_state="loading")
        self.panel.set_snapshot((pending,))
        self.assertIn("Buscando", self.panel.suggestion_status.cget("text"))
        self.assertEqual(self.panel.apply_button.cget("state"), "disabled")
        timed_out = replace(pending, suggestions_state="timed_out")
        self.panel.set_snapshot((timed_out,))
        self.panel.retry_button.invoke()
        self.assertEqual(retried, [timed_out])
        self.panel.set_snapshot((replace(pending, suggestions_state="complete"),))
        self.assertEqual(self.panel.suggestion_status.cget("text"), "Sem sugestões.")
        self.assertEqual(self.applied, [])

    def test_sorted_navigation_suggestions_and_noncolor_category(self):
        first, second = issue(), issue(10, category="GRAMMAR")
        self.panel.set_snapshot((second, first), AssistantStatus("ready", "full"))
        self.assertEqual(self.panel.issues, (first, second))
        self.assertIn("Ortografia", self.panel.issue_buttons[0].cget("text"))
        self.assertIn("Gramática", self.panel.issue_buttons[1].cget("text"))
        self.panel.select(1)
        self.assertEqual(self.selected[-1], second)
        self.panel.navigate(-1)
        self.panel.apply_button.invoke()
        self.assertEqual(self.applied, [(first, "erro")])
        self.assertIn("1/2", self.panel.status_label.cget("text"))

    def test_manual_collapse_survives_resize_and_loading_is_explicit(self):
        self.panel.set_snapshot((), AssistantStatus("starting", "spelling_only", "Carregando dicionário"))
        self.assertIn("Iniciando", self.panel.status_label.cget("text"))
        self.assertIn("Carregando", self.panel.diagnostic_label.cget("text"))
        self.panel.set_available_width(900)
        self.assertTrue(self.panel.collapsed)
        self.panel.set_available_width(1800)
        self.assertFalse(self.panel.collapsed)
        self.panel.toggle_collapsed()
        self.panel.set_available_width(1800)
        self.assertTrue(self.panel.collapsed)
        self.panel.destroy()
        self.assertEqual(self.panel.issues, ())
        self.assertEqual(self.selected, [])

    def test_selection_is_safe_without_suggestions_or_after_destruction(self):
        from dataclasses import replace
        self.panel.set_snapshot((replace(issue(), suggestions=()),), AssistantStatus("failed", "unavailable", "Dicionário ausente"))
        self.assertEqual(self.panel.apply_button.cget("state"), "disabled")
        self.panel.destroy()
        self.panel.navigate(1)
        self.assertEqual(self.applied, [])

    def test_narrow_screen_can_expand_manually_and_stays_expanded_on_resize(self):
        self.root.deiconify()
        self.root.geometry("1360x768")
        self.panel.pack_configure(side="right", fill="y")
        self.panel.set_available_width(1360)
        self.assertTrue(self.panel.collapsed)
        self.panel.toggle_button.invoke()
        self.pump()
        self.assertFalse(self.panel.collapsed)
        self.assertTrue(self.panel.apply_button.winfo_ismapped())
        self.panel.set_available_width(1300)
        self.assertFalse(self.panel.collapsed)
        self.panel.toggle_button.invoke()
        self.assertTrue(self.panel.collapsed)

    def test_short_panel_scrolls_to_keyboard_actions_without_clipping(self):
        undone = []
        self.panel.callbacks["undo_bulk"] = lambda: undone.append(True)
        self.panel.set_snapshot((issue(),), AssistantStatus("ready", "full"))
        self.root.deiconify()
        self.root.geometry("300x362")
        self.panel.pack_configure(fill="both", expand=True)
        self.pump()
        button = self.panel.action_buttons["undo_bulk"]
        button.focus_set()
        self.pump()
        self.assertGreaterEqual(button.winfo_rooty(), self.panel.winfo_rooty())
        self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                             self.panel.winfo_rooty() + self.panel.winfo_height())
        focused = self.root.focus_get()
        self.assertIsNotNone(focused)
        focused.event_generate("<Return>")
        self.pump()
        self.assertEqual(undone, [True])

    def test_details_follow_status_suggestion_state_and_callbacks(self):
        self.panel.callbacks["settings"] = lambda: None
        self.panel.set_snapshot((), AssistantStatus("restarting", "full"))
        self.assertEqual(self.panel.status_label.cget("text"), "0/0 · Iniciando")
        self.assertEqual(self.panel.explanation.cget("text"), "Nenhuma ocorrência ativa.")
        self.assertEqual(self.panel.suggestion_status.cget("text"), "")
        self.assertEqual(self.panel.suggestions.get(), "Sem sugestões")
        self.assertEqual(self.panel.retry_button.winfo_manager(), "")
        states = {name: button.cget("state") for name, button in self.panel.action_buttons.items()}
        self.assertEqual(states, {"apply": "disabled", "apply_all": "disabled", "ignore_once": "disabled",
                                  "ignore_session": "disabled", "add_personal": "disabled",
                                  "disable_rule": "disabled", "undo_bulk": "disabled", "settings": "normal"})
        second = WritingIssue("b", "R", "GRAMMAR", 10, 15, "errao", "Grafia", "Confira a grafia.",
                              ("erro",), "error", "test", 1)
        self.panel.set_snapshot((issue(), second), AssistantStatus("ready", "unavailable"))
        self.assertEqual(self.panel.status_label.cget("text"), "1/2 · Indisponível")
        self.assertEqual(self.panel.explanation.cget("text"), "Grafia\nConfira a grafia.")
        self.assertEqual(self.panel.suggestion_status.cget("text"), "")
        self.assertEqual([button.cget("border_width") for button in self.panel.issue_buttons], [2, 0])
        self.assertEqual(self.panel.action_buttons["apply"].cget("state"), "normal")
        self.assertEqual(self.panel.action_buttons["ignore_once"].cget("state"), "disabled")
        self.panel.callbacks["ignore_once"] = lambda item: None
        self.panel.select(1)
        self.assertEqual(self.panel.status_label.cget("text"), "2/2 · Indisponível")
        self.assertEqual([button.cget("border_width") for button in self.panel.issue_buttons], [0, 2])
        self.assertEqual(self.panel.action_buttons["ignore_once"].cget("state"), "normal")
        self.panel.set_snapshot((issue(), second), AssistantStatus("ready", "spelling_only"))
        self.assertEqual(self.panel.status_label.cget("text"), "2/2 · Somente ortografia")
        expected = {"busy": "Busca ocupada. Tente novamente.", "cancelled": "Busca cancelada.",
                    "unavailable": "Sugestões indisponíveis."}
        for state, text in expected.items():
            self.panel.set_snapshot((replace(issue(), suggestions_state=state),))
            self.assertEqual(self.panel.suggestion_status.cget("text"), text)
            self.assertEqual(self.panel.retry_button.winfo_manager(), "grid")
            self.assertEqual(self.panel.retry_button.cget("state"), "disabled")
        self.panel.set_snapshot((replace(issue(), suggestions=(), suggestions_state="pending"),))
        self.assertEqual(self.panel.suggestion_status.cget("text"), "Sugestões aguardando seleção.")
        self.assertEqual(self.panel.retry_button.winfo_manager(), "")
        self.assertEqual(self.panel.suggestions.cget("state"), "disabled")

    def test_keyboard_can_open_automatically_collapsed_panel(self):
        self.root.deiconify()
        self.panel.set_available_width(1360)
        self.pump()
        self.panel.toggle_button.focus_set()
        self.pump()
        self.root.focus_get().event_generate("<Return>")
        self.pump()
        self.assertFalse(self.panel.collapsed)
