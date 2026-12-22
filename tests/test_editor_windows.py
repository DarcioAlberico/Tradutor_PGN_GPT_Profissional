"""Testes que abrem as janelas de edicao de verdade e clicam nos widgets.

O ROADMAP registrava que `open_translation_editor` e `open_glossary_editor` so
seriam testaveis depois de virarem classes (item 3.1). Nao e o caso: o Tk expoe
a arvore de widgets, e `invoke()` dispara o mesmo `command` que um clique. Da
para exercitar as duas janelas hoje, sem tocar na estrutura delas.

Isso inverte a ordem prevista — a rede de testes vem ANTES da refatoracao, que e
exatamente o que ela precisa para nao ser feita as cegas.

O que estes testes protegem sao bugs que ja aconteceram e que nenhum teste de
funcao pura pegaria, porque nascem da interacao entre gravar, recarregar a lista
e selecionar (garantias R7 e S6).

Precisam de um display. Onde nao houver, a classe inteira e pulada.
"""

import gc
import inspect
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk

import customtkinter as ctk
import pytest
import types
import unittest
import unittest.mock
from contextlib import closing, contextmanager, redirect_stderr
from pathlib import Path

from gui_harness import DISPLAY, GuiTestCase, cancel_pending_after, destroy_test_root, needs_room
from tradutor_pgn import (
    board_widget,
    database,
    edit_window,
    editor_common,
    editor_widgets,
    glossario,
    glossary_catalog,
    glossary_editor,
    history_window,
    repeated_edits_window,
    settings,
    stats_window,
    window_utils,
)
from tradutor_pgn.app_config import language_label
from tradutor_pgn.database import (
    REVIEW_STATUS_PENDING,
    REVIEW_STATUS_DOUBT,
    REVIEW_STATUS_REJECTED,
    discard_unreviewed_file_translations,
    initialize_database,
    record_occurrences,
    resolve_comment_ids,
    save_translation,
    set_translation_verified_by_id,
    update_translation_by_id,
)
from tradutor_pgn.glossario import (
    load_glossary_entry_details,
    save_glossary_entries,
)
from tradutor_pgn.review_quality import row_quality_flag, row_quality_warnings
from tradutor_pgn.writing_types import AssistantStatus, WritingIssue, WritingResult


def com_prioridade(entries, priority=0, scope=""):
    """Entradas de tres campos como o arquivo as devolve: com prioridade e escopo.

    A entrada detalhada ganhou um quarto campo no item 1.5 parte 2 e um quinto na
    secao 15. Nos testes cujo assunto nao e nenhum dos dois, escrever `, 0, ""`
    em cada tupla so acrescenta ruido — mas apaga-los da comparacao esconderia um
    deles mexido por engano.
    """
    return [
        (orig, new, rule_type, priority, scope) for orig, new, rule_type in entries
    ]


class EmptyWritingAssistant:
    """Keep unrelated window fixtures independent of the real engine's I/O.

    Real editor/provider integration runs in a fresh interpreter below; action
    tests supply their own issues. The controller and Tk delivery remain real.
    """

    def analyze(self, request):
        return WritingResult(request.text_version, (), "spelling_only")

    def status(self):
        return AssistantStatus("ready", "spelling_only")

    def invalidate_cache(self):
        pass


class FakeApp:
    """O minimo que as duas janelas usam do app real."""

    def __init__(self, root, output_db):
        self.root = root
        self.output_db = output_db
        self.target_language = tk.StringVar(value="pt")
        self.glossary_substitutions = []
        self.glossary_change_callbacks = []
        self.logs = []
        self.writing_assistant = EmptyWritingAssistant()

    def log_message(self, message):
        self.logs.append(message)


class EditorWindowTestCase(GuiTestCase):
    """Base dos editores: o `GuiTestCase` mais os helpers de widget."""

    module = None  # definido pelas subclasses

    def setUp(self):
        super().setUp()
        self.app = FakeApp(self.root, self.db_path)
        # A normal installation supplies this source before catalog migration.
        save_glossary_entries([], glossario._default_substitutions_path(), create_backup=False)


    # ---------------- helpers de widget ----------------

    def open_window(self, opener, *args, **kwargs):
        opener(self.app, *args, **kwargs)
        self.pump()
        tops = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]
        self.assertTrue(tops, "a janela nao abriu")
        self.win = tops[-1]
        return self.win

    def walk(self):
        def descend(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descend(child)

        return descend(self.win)

    def widgets(self, kind):
        return [w for w in self.walk() if isinstance(w, kind)]

    def buttons(self):
        result = []
        for widget in self.widgets(self.module.ctk.CTkButton):
            try:
                result.append((widget, widget.cget("text") or ""))
            except tk.TclError:
                continue
        return result

    def button(self, label):
        """Botao cujo texto e exatamente `label`."""
        for widget, text in self.buttons():
            if text.strip() == label:
                return widget
        self.fail(f"botao {label!r} nao encontrado; ha {sorted(t.strip() for _w, t in self.buttons())}")

    def button_containing(self, needle):
        for widget, text in self.buttons():
            if needle in text:
                return widget
        return None

    def click(self, widget):
        widget.invoke()
        self.pump()

    def texts(self):
        return self.widgets(tk.Text)

    def set_text(self, widget, value):
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        self.pump()

    def text_value(self, widget):
        return widget.get("1.0", tk.END).strip()

    def click_every_button(self, skip=()):
        """Aciona todos os botoes da janela e exige que nenhum exploda.

        Cobertura de crash barata sobre as dezenas de funcoes aninhadas das
        duas janelas: nao afirma o que cada botao FAZ, mas garante que nenhum
        levanta excecao nem deixa a janela num estado invalido. E a rede que
        uma refatoracao estrutural (item 3.1) precisa — quase nenhum desses
        caminhos tem teste proprio, e uma variavel esquecida no meio da
        conversao apareceria aqui.

        A lista de botoes e relida a cada passo: clicar recria as linhas.
        """
        clicados = []
        vistos = set()

        while True:
            pendente = None
            for widget, text in self.buttons():
                rotulo = text.strip()
                if rotulo in vistos or rotulo in skip or not rotulo:
                    continue
                pendente = (widget, rotulo)
                break

            if pendente is None:
                break

            widget, rotulo = pendente
            vistos.add(rotulo)
            try:
                widget.invoke()
                self.pump()
            except Exception as exc:  # noqa: BLE001 - o teste E sobre isso
                self.fail(f"o botao {rotulo!r} levantou {type(exc).__name__}: {exc}")
            clicados.append(rotulo)

            self.assertTrue(
                self.win.winfo_exists(), f"a janela morreu ao clicar em {rotulo!r}"
            )

        return clicados


# ===========================================================================
# Editor de traducoes
# ===========================================================================


class PendingOnlyQaFilterWindowTests(EditorWindowTestCase):
    """Garantia F28 na janela: "Avisos QA" e F7 pulam as verificadas por padrao.

    O aviso e sobre o texto e nao sabe quem o revisou (SPEC 10). Sem este
    recorte, a versao 2 das heuristicas (ROADMAP 28.2) devolveria a fila as
    linhas que o revisor ja aprovou — 15 de 107 no banco de dev.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in ("AAA igual", "BBB igual", "CCC igual"):
            save_translation(cur, texto, texto, "pt", "en")
        cur.execute("UPDATE comments SET verified = 1 WHERE original_comment = 'BBB igual'")
        conn.commit()
        conn.close()
        self.open_window(edit_window.open_translation_editor)

    def choose(self, valor):
        for widget in self.widgets(edit_window.ctk.CTkSegmentedButton):
            if valor in widget.cget("values"):
                widget.set(valor)
                widget._command(valor)
                self.pump()
                return
        self.fail(f"nenhum seletor oferece {valor!r}")

    def labels(self):
        return [text.split("O: ")[-1][:3] for _w, text in self.buttons() if "igual" in text]

    def loaded(self):
        return self.text_value(self.texts()[0])[:3]

    def test_the_qa_filter_hides_the_verified_line(self):
        self.choose("Avisos QA")
        self.assertEqual(self.labels(), ["AAA", "CCC"])

    def test_next_warning_skips_the_verified_line_unless_looking_at_verified(self):
        self.choose("Todas")
        self.click([w for w, t in self.buttons() if t.startswith("AAA") or "AAA" in t][0])
        self.assertEqual(self.loaded(), "AAA")

        self.click(self.button("Próximo aviso QA"))
        self.assertEqual(self.loaded(), "CCC", "F7 pulou a verificada")

        self.choose("Verificadas")
        self.click(self.button("Próximo aviso QA"))
        self.assertEqual(self.loaded(), "BBB", "no filtro Verificadas ela e o trabalho")


class TranslationEditorTests(EditorWindowTestCase):
    """Garantia R7: a lista carrega o item clicado."""

    module = edit_window

    ROWS = ["AAA primeira linha", "BBB segunda linha", "CCC terceira linha"]

    def setUp(self):
        super().setUp()
        # Traducao identica ao original => aviso de qualidade nas tres linhas.
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in self.ROWS:
            save_translation(cur, texto, texto, "pt")
        conn.commit()
        conn.close()

        self.open_window(edit_window.open_translation_editor)

    def segment_with(self, valor):
        """O seletor que oferece `valor`, e nao "o primeiro da arvore".

        A janela tem mais de um `CTkSegmentedButton` (o filtro de status e o
        modo de busca). Escolher por posicao fazia o teste mexer no seletor
        errado assim que a interface ganhava outro — e ele passava a nao
        exercitar o filtro nenhum, sem acusar nada.
        """
        for widget in self.widgets(edit_window.ctk.CTkSegmentedButton):
            if valor in widget.cget("values"):
                return widget
        self.fail(f"nenhum seletor oferece {valor!r}")

    def use_qa_filter(self):
        segment = self.segment_with("Avisos QA")
        segment.set("Avisos QA")
        segment._command("Avisos QA")
        self.pump()
        self.assertEqual(segment.get(), "Avisos QA")

    def row_buttons(self):
        return [
            widget
            for widget, text in self.buttons()
            if any(prefixo in text for prefixo in ("AAA", "BBB", "CCC"))
        ]

    def row_labels(self):
        return [
            text.split("O: ")[-1][:3]
            for _widget, text in self.buttons()
            if any(prefixo in text for prefixo in ("AAA", "BBB", "CCC"))
        ]

    def loaded_original(self):
        return self.text_value(self.texts()[0])

    def fix_current_warning(self):
        """Corrige a traducao da linha atual, matando o aviso de qualidade."""
        self.set_text(self.texts()[1], "traducao corrigida, com tamanho parecido")

    def test_the_three_rows_start_with_a_warning(self):
        self.use_qa_filter()
        self.assertEqual(self.row_labels(), ["AAA", "BBB", "CCC"])

    def test_clicking_a_row_loads_that_row(self):
        self.use_qa_filter()
        self.click(self.row_buttons()[1])
        self.assertTrue(self.loaded_original().startswith("BBB"))

    def test_clicking_b_loads_b_after_the_save_drops_a_row(self):
        """O bug do item 3.3.

        Corrigir A tira A do filtro "Avisos QA" no momento em que a gravacao
        acontece — que e durante o clique em B. A lista encolhe, B sobe para a
        posicao 0, e a posicao 1 do clique passa a ser C. Pela posicao, clicar
        em B carregava C.
        """
        self.use_qa_filter()
        self.click(self.row_buttons()[0])
        self.fix_current_warning()

        self.click(self.row_buttons()[1])

        self.assertEqual(self.row_labels(), ["BBB", "CCC"], "A devia ter saido do filtro")
        self.assertTrue(
            self.loaded_original().startswith("BBB"),
            f"clicou em B e carregou {self.loaded_original()[:12]!r}",
        )

    def test_mark_verified_advances_without_skipping(self):
        """Mesma raiz, em "Marcar como verificada".

        A linha atual sai da lista ao ser gravada, entao quem ocupou o lugar
        dela ja E a proxima. Avancar uma casa alem disso pulava uma traducao.
        """
        self.use_qa_filter()
        self.click(self.row_buttons()[0])
        self.fix_current_warning()

        self.click(self.button("Marcar como verificada"))

        self.assertEqual(self.row_labels(), ["BBB", "CCC"])
        self.assertTrue(
            self.loaded_original().startswith("BBB"),
            f"pulou uma traducao: carregou {self.loaded_original()[:12]!r}",
        )

    def test_every_button_survives_a_click(self):
        """Nenhum dos botoes da janela pode levantar excecao."""
        clicados = self.click_every_button(
            skip={"Editar glossário"}   # abre outra janela; testada na classe dela
        )
        self.assertGreater(len(clicados), 20, f"clicou pouca coisa: {clicados}")

    def test_navigation_without_a_reload_still_walks_in_order(self):
        """Contraprova: sem lista encolhendo, "Proxima" anda normalmente."""
        self.click(self.row_buttons()[0])
        self.assertTrue(self.loaded_original().startswith("AAA"))
        self.click(self.button("Próxima >"))
        self.assertTrue(self.loaded_original().startswith("BBB"))
        self.click(self.button("Próxima >"))
        self.assertTrue(self.loaded_original().startswith("CCC"))


# ===========================================================================
# Editor de glossario
# ===========================================================================


class GlossaryEditorTests(EditorWindowTestCase):
    """Garantia S6: a operacao atinge a entrada apontada."""

    module = glossary_editor

    ENTRIES = [
        ("rook", "torre", "suggestion"),
        ("queen", "dama", "suggestion"),
        ("pawn", "peao", "automatic"),
    ]

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries(self.ENTRIES, self.glossary_path, create_backup=False)
        self.open_window(glossary_editor.open_glossary_editor)

    def entries_on_disk(self):
        return load_glossary_entry_details(self.glossary_path, deduplicate=False)

    def row_for(self, needle):
        widget = self.button_containing(needle)
        self.assertIsNotNone(widget, f"linha {needle!r} nao encontrada")
        return widget

    def external_change(self, entries):
        """Outra janela grava no glossario enquanto esta esta aberta."""
        from tradutor_pgn.app_paths import glossary_catalog_path
        from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft, canonical_identity
        catalog = GlossaryCatalog(glossary_catalog_path(), self.glossary_path)
        wanted = {canonical_identity(entry) for entry in entries}
        snapshot = catalog.list_entries()
        for entry in snapshot.entries:
            if canonical_identity(entry) not in wanted:
                catalog.delete(entry.stable_id, entry.revision)
        existing = {canonical_identity(entry) for entry in catalog.list_entries().entries}
        for entry in entries:
            if canonical_identity(entry) not in existing:
                catalog.add(GlossaryEntryDraft(*entry), catalog.list_entries().catalog_revision)

    def test_every_button_survives_a_click(self):
        clicados = self.click_every_button()
        self.assertGreater(len(clicados), 15, f"clicou pouca coisa: {clicados}")

    def test_structured_search_filters_real_glossary_without_discarding_draft(self):
        self.win.destroy()
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.win = self.editor.win
        self.pump()
        self.editor.select_entry(1)
        self.editor.set_text(self.editor.new_text, "rascunho")
        self.editor.search_text.set('tipo:automatica original:pawn prioridade:>=0')
        self.editor.apply_search()
        self.pump()
        self.assertEqual(self.editor.state.filtered_indices, [2])
        self.assertEqual(self.editor.new_text.get("1.0", "end-1c"), "rascunho")
        self.editor.search_text.set('original:"pawn')
        self.editor.apply_search()
        self.assertEqual(self.editor.state.filtered_indices, [])
        self.assertEqual(self.editor.new_text.get("1.0", "end-1c"), "rascunho")

    def test_saving_edits_the_selected_entry(self):
        self.click(self.row_for("queen"))
        self.set_text(self.texts()[1], "rainha")
        self.click(self.button("Salvar"))

        self.assertIn(("queen", "rainha", "suggestion", 0, ""), self.entries_on_disk())
        self.assertIn(("rook", "torre", "suggestion", 0, ""), self.entries_on_disk())

    def test_saving_survives_an_external_insertion(self):
        """O bug do item 3.4.

        A posicao de "queen" foi capturada no carregamento (1). Uma insercao no
        inicio do arquivo empurra tudo, e gravar na posicao 1 escreve por cima
        de "rook".
        """
        self.click(self.row_for("queen"))
        self.external_change([("bishop", "bispo", "suggestion")] + list(self.ENTRIES))

        self.set_text(self.texts()[1], "rainha")
        self.click(self.button("Salvar"))

        entradas = self.entries_on_disk()
        self.assertIn(("rook", "torre", "suggestion", 0, ""), entradas, "gravou por cima da vizinha")
        self.assertIn(("queen", "rainha", "suggestion", 0, ""), entradas)
        self.assertNotIn(("queen", "dama", "suggestion", 0, ""), entradas)

    def test_deleting_survives_an_external_insertion(self):
        self.click(self.row_for("queen"))
        self.external_change([("bishop", "bispo", "suggestion")] + list(self.ENTRIES))

        self.click(self.button("Excluir"))

        entradas = self.entries_on_disk()
        self.assertIn(("rook", "torre", "suggestion", 0, ""), entradas, "excluiu a vizinha")
        self.assertNotIn(("queen", "dama", "suggestion", 0, ""), entradas)

    def test_saving_an_entry_removed_elsewhere_writes_nothing(self):
        self.click(self.row_for("rook"))
        sobraram = [("bishop", "bispo", "suggestion"), ("pawn", "peao", "automatic")]
        self.external_change(sobraram)

        self.set_text(self.texts()[1], "torre nova")
        self.click(self.button("Salvar"))

        self.assertCountEqual(self.entries_on_disk(), com_prioridade(sobraram), "gravou uma entrada que sumiu")
        self.assertIn("Entrada não encontrada", self.dialogs.titles("askyesno"))

    def test_deleting_an_entry_removed_elsewhere_writes_nothing(self):
        self.click(self.row_for("rook"))
        sobraram = [("bishop", "bispo", "suggestion"), ("pawn", "peao", "automatic")]
        self.external_change(sobraram)

        self.click(self.button("Excluir"))

        self.assertCountEqual(self.entries_on_disk(), com_prioridade(sobraram))
        self.assertIn("Entrada não encontrada", self.dialogs.titles("askyesno"))


class GlossaryRevisionEditorTests(EditorWindowTestCase):
    """Catalog identity survives presentation changes and concurrent editors."""

    module = glossary_editor

    def setUp(self):
        super().setUp()
        from tradutor_pgn.app_paths import glossary_catalog_path
        from tradutor_pgn.glossary_catalog import GlossaryCatalog

        path = glossario._default_substitutions_path()
        save_glossary_entries([
            ("rook", "torre", "suggestion", 2, "en>pt"),
            ("rook", "torre", "suggestion", 8, "fr>pt"),
            ("queen", "dama", "suggestion", 0, ""),
        ], path, create_backup=False)
        glossario.initialize_catalog_glossary()
        self.catalog = GlossaryCatalog(glossary_catalog_path(), path)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()

    def second_editor(self):
        other = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        return other

    def test_selection_and_baseline_keep_full_revision_identity(self):
        self.editor.select_entry(1)
        record = self.catalog.list_entries().entries[1]
        self.assertEqual(self.editor.state.selected_id, record.stable_id)
        self.assertEqual(self.editor.state.selected_revision, record.revision)
        self.assertEqual(self.editor.form_baseline["stable_id"], record.stable_id)
        self.assertEqual(self.editor.form_baseline["revision"], record.revision)
        self.assertEqual(self.editor.form_baseline["catalog_revision"], 1)

    def test_filter_and_sort_save_the_selected_scope_by_id(self):
        self.editor.select_entry(1)
        selected = self.catalog.list_entries().entries[1]
        self.editor.sort_text.set("Original A-Z")
        self.editor.search_text.set("queen")
        self.editor.apply_search()
        self.editor.set_text(self.editor.new_text, "tour")
        self.editor.save_current()
        records = self.catalog.list_entries().entries
        self.assertEqual(records[0].replacement_text, "torre")
        self.assertEqual(records[1].stable_id, selected.stable_id)
        self.assertEqual(records[1].replacement_text, "tour")
        self.assertEqual(records[1].scope, "fr>pt")
        self.assertEqual(records[1].priority, 8)

    def test_delete_targets_the_selected_scope_by_id(self):
        selected = self.catalog.list_entries().entries[1]
        self.editor.select_entry(1)
        self.editor.delete_current()
        records = self.catalog.list_entries().entries
        self.assertNotIn(selected.stable_id, [entry.stable_id for entry in records])
        self.assertEqual([entry.scope for entry in records], ["en>pt", ""])

    def test_different_entries_can_be_saved_from_simultaneous_snapshots(self):
        other = self.second_editor()
        self.editor.select_entry(0)
        other.select_entry(1)
        self.editor.set_text(self.editor.new_text, "torre A")
        other.set_text(other.new_text, "torre B")
        self.editor.save_current()
        other.save_current()
        self.assertEqual(
            [entry.replacement_text for entry in self.catalog.list_entries().entries],
            ["torre A", "torre B", "dama"],
        )
        self.assertEqual(self.dialogs.messages("error"), [])

    def test_same_entry_conflict_compares_and_reloads_after_confirmation(self):
        other = self.second_editor()
        self.editor.set_text(self.editor.new_text, "primeira janela")
        other.set_text(other.new_text, "segunda janela")
        self.editor.save_current()
        other.save_current()
        self.assertEqual(self.catalog.list_entries().entries[0].replacement_text, "primeira janela")
        prompt = self.dialogs.messages("askyesno")[-1]
        self.assertIn("segunda janela", prompt)
        self.assertIn("primeira janela", prompt)
        self.assertIn("torre", prompt)
        self.assertEqual(other.current_pair(), ("rook", "primeira janela"))
        self.assertFalse(other.state.dirty)

    def test_canceling_same_entry_conflict_preserves_draft_and_baseline(self):
        other = self.second_editor()
        baseline = dict(other.form_baseline)
        self.editor.set_text(self.editor.new_text, "primeira janela")
        other.set_text(other.new_text, "rascunho preservado")
        other.mark_dirty()
        self.editor.save_current()
        self.dialogs.askyesno_result = False

        other.save_current()

        self.assertEqual(other.current_pair(), ("rook", "rascunho preservado"))
        self.assertEqual(other.form_baseline, baseline)
        self.assertTrue(other.state.dirty)

    def test_stale_delete_reloads_instead_of_deleting_new_revision(self):
        other = self.second_editor()
        self.editor.set_text(self.editor.new_text, "atual")
        self.editor.save_current()
        other.delete_current()
        self.assertEqual(len(self.catalog.list_entries().entries), 3)
        self.assertEqual(other.current_pair(), ("rook", "atual"))
        self.assertIn("Conflito de revisão", self.dialogs.titles("askyesno"))

    def test_stale_catalog_dedup_reloads_without_losing_concurrent_add(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        self.catalog.add(GlossaryEntryDraft("bishop", "bispo"), 1)
        self.editor.deduplicate_entries()
        self.assertEqual(len(self.catalog.list_entries().entries), 4)
        self.assertEqual(len(self.editor.state.entries), 4)
        self.assertIn("Conflito de revisão", self.dialogs.titles("askyesno"))

    def test_dedup_without_duplicates_preserves_every_dirty_form_field(self):
        self.editor.select_entry(1)
        self.editor.set_text(self.editor.orig_text, "rascunho original")
        self.editor.set_text(self.editor.new_text, "rascunho substituição")
        self.editor.set_rule_type("cleanup")
        self.editor.priority_text.set("17")
        self.editor.scope_text.set("en>it")
        self.editor.mark_dirty()
        self.assertTrue(self.editor.state.dirty)
        selection = (self.editor.state.selected_id, self.editor.state.selected_revision)
        baseline = {key: value for key, value in self.editor.form_baseline.items() if key != "catalog_revision"}
        prompts = len(self.dialogs.messages("askyesno"))

        for _ in range(2):
            self.editor.deduplicate_entries()
            self.assertEqual(self.editor.current_pair(), ("rascunho original", "rascunho substituição"))
            self.assertEqual(self.editor.current_rule_type(), "cleanup")
            self.assertEqual(self.editor.priority_text.get(), "17")
            self.assertEqual(self.editor.scope_text.get(), "en>it")
            self.assertTrue(self.editor.state.dirty)
            self.assertEqual((self.editor.state.selected_id, self.editor.state.selected_revision), selection)
            self.assertEqual({key: value for key, value in self.editor.form_baseline.items() if key != "catalog_revision"}, baseline)
        self.assertEqual(len(self.dialogs.messages("askyesno")), prompts)
        self.assertEqual([entry.replacement_text for entry in self.catalog.list_entries().entries], ["torre", "torre", "dama"])

    def test_new_draft_can_be_saved_after_dedup_without_duplicates(self):
        self.editor.start_prefilled_entry("bishop", "bispo")
        self.editor.deduplicate_entries()
        self.assertTrue(self.editor.state.dirty)
        self.editor.save_current()
        self.assertEqual([entry.original_text for entry in self.catalog.list_entries().entries], ["rook", "rook", "queen", "bishop"])
        self.assertEqual(self.dialogs.messages("warning"), [])

    def test_invalid_scope_and_sqlite_overflow_are_blocked_before_catalog_write(self):
        before = self.catalog.list_entries()
        self.editor.scope_text.set("ptt")
        self.editor.mark_dirty()
        self.editor.save_current()
        self.assertEqual(self.catalog.list_entries(), before)
        self.assertIn("desconhecido", self.editor.msg_label.cget("text").lower())

        self.editor.scope_text.set("pt")
        self.editor.priority_text.set(str(2**63))
        self.editor.mark_dirty()
        self.editor.save_current()
        self.assertEqual(self.catalog.list_entries(), before)
        self.assertIn("64 bits", self.editor.msg_label.cget("text"))

    def test_suggestion_pair_without_unique_record_cannot_delete(self):
        conn = initialize_database(self.db_path)
        save_translation(conn.cursor(), "a rook", "rook", "pt", "en")
        conn.commit()
        conn.close()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        editor.delete_suggestion_from_glossary("rook", "torre")
        self.assertEqual(len(self.catalog.list_entries().entries), 3)
        self.assertIn("complet", editor.msg_label.cget("text").lower())

    def test_typing_does_not_refresh_suggestion_revision_before_delete(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryChanges
        conn = initialize_database(self.db_path)
        save_translation(conn.cursor(), "queen", "queen", "pt", "en")
        conn.commit()
        conn.close()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        record = self.catalog.list_entries().entries[2]
        self.catalog.update(record.stable_id, record.revision, GlossaryEntryChanges(priority=7))
        editor.refresh_suggestions()
        editor.delete_suggestion_from_glossary("queen", "dama")
        self.assertEqual(len(self.catalog.list_entries().entries), 3)
        self.assertTrue(self.dialogs.messages("warning"))

    def test_open_context_menu_keeps_its_record_revision_during_reload(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryChanges
        conn = initialize_database(self.db_path)
        save_translation(conn.cursor(), "queen", "queen", "pt", "en")
        conn.commit()
        conn.close()
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        menus = []
        with unittest.mock.patch.object(tk.Menu, "tk_popup", lambda menu, *args: menus.append(menu)):
            editor.show_suggestion_context_menu(types.SimpleNamespace(x_root=0, y_root=0), "queen", "dama")
        record = self.catalog.list_entries().entries[2]
        self.catalog.update(record.stable_id, record.revision, GlossaryEntryChanges(priority=7))
        editor.reload_glossary(show_feedback=False)
        menus[0].invoke(0)
        self.assertEqual(len(self.catalog.list_entries().entries), 3)
        self.assertTrue(self.dialogs.messages("warning"))

    def test_preview_callback_keeps_original_id_when_selection_changes(self):
        pending = []
        original = glossary_editor.preview_automatic_rule_impact
        glossary_editor.preview_automatic_rule_impact = lambda *args, **kwargs: pending.append(kwargs["on_decision"])
        self.addCleanup(setattr, glossary_editor, "preview_automatic_rule_impact", original)
        self.editor.set_rule_type("automatic")
        self.editor.save_current()
        self.editor.select_entry(2)
        pending[0](True)
        entries = self.catalog.list_entries().entries
        self.assertEqual(entries[0].rule_type, "automatic")
        self.assertEqual(entries[2].original_text, "queen")
        self.assertEqual(entries[2].replacement_text, "dama")

    def test_actions_without_complete_selection_reload_without_writing(self):
        self.editor.select_entry(1)
        before = self.catalog.list_entries()
        self.editor.form_baseline["revision"] = None
        self.editor.refresh_conflict()
        self.assertEqual(self.editor.buttons["Excluir"].cget("state"), "disabled")
        self.assertEqual(self.editor.buttons["Salvar"].cget("state"), "disabled")
        self.editor.set_text(self.editor.new_text, "incompleto")
        self.editor.save_current()
        self.assertEqual(self.catalog.list_entries(), before)
        self.assertIsNotNone(self.editor.form_baseline["revision"])

    def test_catalog_read_failure_disables_actions_requiring_a_snapshot(self):
        with unittest.mock.patch.object(self.editor.catalog, "list_entries", side_effect=OSError("catálogo indisponível")):
            self.editor.reload_all()
        for label in ("Salvar", "Salvar como nova", "Excluir", "Deduplicar"):
            self.assertEqual(self.editor.buttons[label].cget("state"), "disabled", label)

    def test_preview_conflict_compares_original_draft_after_selection_moves(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryChanges
        pending = []
        original = glossary_editor.preview_automatic_rule_impact
        glossary_editor.preview_automatic_rule_impact = lambda *args, **kwargs: pending.append(kwargs["on_decision"])
        self.addCleanup(setattr, glossary_editor, "preview_automatic_rule_impact", original)
        record = self.catalog.list_entries().entries[0]
        self.editor.set_text(self.editor.new_text, "rascunho original")
        self.editor.set_rule_type("automatic")
        self.editor.save_current()
        self.catalog.update(record.stable_id, record.revision, GlossaryEntryChanges(replacement_text="atual externo"))
        self.editor.select_entry(2)
        pending[0](True)
        prompt = self.dialogs.messages("askyesno")[-1]
        self.assertIn("rascunho original", prompt)
        self.assertIn("atual externo", prompt)

    def _duplicate_rook(self):
        """O banco recusa a copia identica; a que so difere por espacos, gravada
        por fora, passa — e e a mesma regra."""
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        self.catalog.add(GlossaryEntryDraft("bishop", "bispo"), 1)
        with closing(sqlite3.connect(self.catalog.db_path)) as conn, conn:
            conn.execute("UPDATE glossary_entries SET original_text='queen ', replacement_text='dama' "
                         "WHERE original_text='bishop'")
        self.editor.close_editor()
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()

    def test_dedup_removes_exact_copies_only_after_confirmation(self):
        self._duplicate_rook()
        self.dialogs.askyesno_result = False
        self.editor.deduplicate_entries()
        self.assertEqual(len(self.catalog.list_entries().entries), 4)

        self.dialogs.askyesno_result = True
        self.editor.deduplicate_entries()
        self.assertEqual([entry.original_text for entry in self.catalog.list_entries().entries],
                         ["rook", "rook", "queen"])
        self.assertIn("1 duplicata(s) removida(s)", self.editor.msg_label.cget("text"))

    def test_a_failed_dedup_says_why_and_keeps_the_catalog(self):
        with unittest.mock.patch.object(self.editor.catalog, "deduplicate", side_effect=OSError("disco cheio")):
            self.editor.deduplicate_entries()
        self.assertIn("disco cheio", self.dialogs.messages("error")[-1])
        self.assertEqual(len(self.catalog.list_entries().entries), 3)


class GlossaryConflictEditorTests(EditorWindowTestCase):
    """Garantia S9: a janela diz qual regra do conflito esta valendo.

    A logica de quem vence esta coberta por funcao pura em
    `GlossaryConflictTests`. O que so aparece aqui e o outro lado: que a
    mensagem chega mesmo a tela na regra selecionada, e que "Manter esta" grava
    o arquivo certo — a queixa do item 1.5 era exatamente que as duas regras
    apareciam lado a lado com o mesmo aspecto.
    """

    module = glossary_editor

    ENTRIES = [
        ("torre", "rook", "suggestion"),
        ("dama", "queen", "suggestion"),
        ("torre", "castle", "suggestion"),
    ]

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries(self.ENTRIES, self.glossary_path, create_backup=False)
        self.editor = None

        def opener(app):
            self.editor = glossary_editor.open_glossary_editor(app)

        self.open_window(opener)

    def entries_on_disk(self):
        return load_glossary_entry_details(self.glossary_path, deduplicate=False)

    def row_for(self, needle):
        widget = self.button_containing(needle)
        self.assertIsNotNone(widget, f"linha {needle!r} nao encontrada")
        return widget

    def conflict_text(self):
        """O texto do aviso de conflito, ou vazio se ele nao esta na tela."""
        for widget in self.widgets(glossary_editor.ctk.CTkLabel):
            try:
                text = widget.cget("text") or ""
            except tk.TclError:
                continue
            if text.startswith("Conflito em") and widget.winfo_ismapped():
                return text
        return ""

    @needs_room
    def test_the_losing_rule_names_the_one_that_wins(self):
        self.click(self.row_for("castle"))

        aviso = self.conflict_text()
        self.assertIn("#1", aviso)
        self.assertIn("rook", aviso)
        self.assertIn("nunca é aplicada", aviso)

    @needs_room
    def test_the_winning_rule_says_it_is_the_winner(self):
        self.click(self.row_for("rook"))

        aviso = self.conflict_text()
        self.assertIn("vence esta regra", aviso)
        self.assertNotIn("nunca é aplicada", aviso)

    def test_a_rule_without_conflict_shows_no_warning(self):
        self.click(self.row_for("queen"))
        self.assertEqual(self.conflict_text(), "")

    def test_keep_this_removes_the_competitors_after_backup_and_confirmation(self):
        self.click(self.row_for("castle"))
        self.assertEqual(self.button("Manter esta").cget("state"), "normal")
        before = self.entries_on_disk()
        with unittest.mock.patch.object(glossary_editor.messagebox, "askyesno", return_value=False) as ask:
            self.click(self.button("Manter esta"))
        self.assertIn("rook", ask.call_args.args[1])
        self.assertIn("Backup", ask.call_args.args[1])
        self.assertEqual(self.entries_on_disk(), before)

        with unittest.mock.patch.object(glossary_editor.messagebox, "askyesno", return_value=True):
            self.click(self.button("Manter esta"))
        pairs = [tuple(e[:2]) for e in self.entries_on_disk()]
        self.assertEqual(pairs, [("dama", "queen"), ("torre", "castle")])
        kept = self.editor.state.snapshot.entries[self.editor.state.selected_index]
        self.assertEqual(kept.replacement_text, "castle")

    def test_keep_this_refuses_a_catalog_changed_elsewhere(self):
        self.click(self.row_for("castle"))
        catalog = self.editor.catalog
        catalog.add(glossary_catalog.GlossaryEntryDraft("rei", "king"),
                    catalog.list_entries().catalog_revision)
        before = catalog.list_entries()
        with unittest.mock.patch.object(glossary_editor.messagebox, "askyesno", return_value=True),              unittest.mock.patch.object(glossary_editor.messagebox, "showerror") as error:
            self.click(self.button("Manter esta"))
        error.assert_called_once()
        self.assertEqual(catalog.list_entries(), before)


class GlossaryPriorityEditorTests(EditorWindowTestCase):
    """Item 1.5 parte 2: a prioridade na janela.

    A logica pura esta coberta em `GlossaryPriorityTests` e
    `GlossaryPromotionTests`. O que so aparece aqui e o outro lado: que o campo
    carrega e grava o valor, que um valor invalido nao chega ao arquivo, e que
    "Priorizar esta" resolve o conflito **sem apagar** a regra concorrente — que
    era a unica saida que a janela oferecia ate agora.
    """

    module = glossary_editor

    ENTRIES = [
        ("torre", "rook", "suggestion"),
        ("dama", "queen", "suggestion"),
        ("torre", "castle", "suggestion"),
    ]

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries(self.ENTRIES, self.glossary_path, create_backup=False)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def entries_on_disk(self):
        return load_glossary_entry_details(self.glossary_path, deduplicate=False)

    def conflict_text(self):
        for widget in self.widgets(glossary_editor.ctk.CTkLabel):
            try:
                text = widget.cget("text") or ""
            except tk.TclError:
                continue
            if text.startswith("Conflito em") and widget.winfo_ismapped():
                return text
        return ""

    # ------------------------------------------------ o campo

    def test_the_field_loads_and_saves_the_priority(self):
        self.editor.select_entry(2)
        self.assertEqual(self.editor.priority_text.get(), "0")

        self.editor.priority_text.set("3")
        self.editor.mark_dirty()
        self.assertTrue(self.editor.state.dirty, "mexer na prioridade nao sujou o form")

        self.click(self.button("Salvar"))

        self.assertIn(("torre", "castle", "suggestion", 3, ""), self.entries_on_disk())
        self.assertIn(("torre", "rook", "suggestion", 0, ""), self.entries_on_disk())

    def test_an_invalid_priority_never_reaches_the_file(self):
        """Cair para zero em silencio gravaria uma decisao que ninguem tomou.

        A regra parte com prioridade 5, e nao com zero: se o teste comecasse em
        zero, gravar "zero por engano" produziria exatamente o arquivo que ja
        estava la e a falha seria invisivel. Foi o que a conferencia por mutacao
        acusou na primeira versao deste teste.
        """
        self.editor.select_entry(2)
        self.editor.priority_text.set("5")
        self.editor.mark_dirty()
        self.click(self.button("Salvar"))
        self.assertIn(
            ("torre", "castle", "suggestion", 5, ""), self.entries_on_disk()
        )
        antes = self.entries_on_disk()

        self.editor.priority_text.set("alta")
        self.editor.mark_dirty()
        self.assertIn(
            glossary_editor.INVALID_PRIORITY_WARNING,
            self.editor.validation_label.cget("text"),
        )

        self.click(self.button("Salvar"))
        self.assertEqual(self.entries_on_disk(), antes, "gravou uma prioridade invalida")

        self.click(self.button("Salvar como nova"))
        self.assertEqual(self.entries_on_disk(), antes)

    def test_promoting_keeps_the_rule_selected(self):
        """Depois de priorizar, a regra continua no formulario.

        Ela e reencontrada pelo par e pelo tipo — a prioridade acabou de mudar,
        entao nao serve para identificar. Sem isso o formulario e limpo e o
        usuario perde de vista a regra sobre a qual acabou de decidir.
        """
        self.click(self.row_for("castle"))
        self.click(self.button("Priorizar esta"))

        self.assertIsNotNone(self.editor.state.selected_index, "perdeu a selecao")
        self.assertEqual(self.editor.text_value(self.editor.new_text), "castle")
        self.assertEqual(self.editor.priority_text.get(), "1")

    def test_the_row_shows_the_priority_only_when_there_is_one(self):
        self.assertIsNone(self.button_containing("P+"), "P0 apareceu na lista")

        self.editor.select_entry(2)
        self.editor.priority_text.set("2")
        self.editor.mark_dirty()
        self.click(self.button("Salvar"))

        self.assertIsNotNone(
            self.button_containing("P+2"), "a linha nao mostra a prioridade"
        )

    # ------------------------------------------------ priorizar

    @needs_room
    def test_promoting_resolves_the_conflict_without_deleting(self):
        """A diferenca em relacao a "Manter esta", que e o ponto do item."""
        self.click(self.row_for("castle"))
        self.assertIn("nunca é aplicada", self.conflict_text())

        self.click(self.button("Priorizar esta"))

        entradas = self.entries_on_disk()
        self.assertEqual(len(entradas), 3, "a promocao apagou uma regra")
        self.assertIn(("torre", "rook", "suggestion", 0, ""), entradas)
        self.assertIn(("torre", "castle", "suggestion", 1, ""), entradas)
        self.assertNotIn("nunca é aplicada", self.conflict_text())

    def test_promoting_the_winner_says_there_is_nothing_to_do(self):
        self.click(self.row_for("rook"))
        antes = self.entries_on_disk()

        self.click(self.button("Priorizar esta"))

        self.assertEqual(self.entries_on_disk(), antes, "reescreveu o arquivo a toa")

    def test_the_app_glossary_follows_the_new_order(self):
        """A promocao tem de chegar as sugestoes do editor de traducoes."""
        self.click(self.row_for("castle"))
        self.click(self.button("Priorizar esta"))

        regras = self.app.glossary_substitutions
        self.assertEqual(
            glossario.apply_all_substitutions("a torre", regras),
            "a castle",
            f"o glossario do app nao acompanhou: {regras}",
        )

    def row_for(self, needle):
        widget = self.button_containing(needle)
        self.assertIsNotNone(widget, f"linha {needle!r} nao encontrada")
        return widget


class GlossaryEditorMethodCoverageTests(EditorWindowTestCase):
    """Roadmap 3.5: os caminhos que varrer os botoes nao alcanca.

    Mesmo contrato do `TranslationEditorMethodCoverageTests`. Instrumentando a
    classe, `click_every_button` mais os testes de S6 e S9 alcancavam 51 dos 56
    metodos; estes existem para os cinco que sobravam — paginacao, fechamento,
    confirmacao de descarte, a entrada pre-preenchida e a localizacao do que
    acabou de ser gravado. Eram exatamente onde um `NameError` da conversao
    sobreviveria: sob `pythonw` ele some sem deixar rastro.
    """

    module = glossary_editor

    # Duas paginas cheias: `PAGE_SIZE` e 150, e sem passar dele `change_page`
    # nao tem para onde ir — os botoes de pagina ficam desabilitados e varrer a
    # janela nunca chega la.
    TOTAL = 200

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries(
            [(f"peca{i:03d}", f"pieza{i:03d}", "suggestion") for i in range(self.TOTAL)],
            self.glossary_path,
            create_backup=False,
        )
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def entries_on_disk(self):
        return load_glossary_entry_details(self.glossary_path, deduplicate=False)

    def answer_no_to_dialogs(self):
        """Faz o `askyesno` responder "nao". Devolve como restaurar."""
        original = glossary_editor.messagebox

        class Nao:
            showinfo = staticmethod(lambda *_a, **_k: None)
            showwarning = staticmethod(lambda *_a, **_k: None)
            showerror = staticmethod(lambda *_a, **_k: None)
            askyesno = staticmethod(lambda *_a, **_k: False)

        glossary_editor.messagebox = Nao

        def restaura():
            glossary_editor.messagebox = original

        return restaura

    def test_opening_returns_the_instance(self):
        """A assimetria que a skill tinha registrado como armadilha.

        Abrir o editor de traducoes devolvia a instancia e abrir este devolvia
        `None`, entao dirigi-lo de fora — nos testes ou na skill — exigia andar
        na arvore de widgets para alcancar qualquer coisa.
        """
        self.assertIsInstance(self.editor, glossary_editor.GlossaryEditor)
        self.assertIs(self.editor.win, self.win)

    # ------------------------------------------------ paginacao

    def test_paging_moves_the_list_and_stops_at_the_ends(self):
        self.assertEqual(self.editor.page_count(), 2)
        self.assertIsNotNone(self.button_containing("peca000"))

        self.editor.change_page(1)
        self.pump()
        self.assertEqual(self.editor.state.page_index, 1)
        self.assertIsNone(self.button_containing("peca000"), "a pagina nao trocou")
        self.assertIsNotNone(self.button_containing("peca150"))

        self.editor.change_page(1)
        self.assertEqual(self.editor.state.page_index, 1, "passou da ultima pagina")

        self.editor.change_page(-1)
        self.pump()
        self.assertEqual(self.editor.state.page_index, 0)
        self.editor.change_page(-1)
        self.assertEqual(self.editor.state.page_index, 0, "passou da primeira pagina")

    def test_changing_the_filter_goes_back_to_the_first_page(self):
        """Era um `lambda` com `page_index.update({"value": 0})` embutido.

        Sem o retorno a primeira pagina, trocar o filtro na pagina 2 mostraria
        uma pagina que a lista nova pode nem ter.
        """
        self.editor.change_page(1)
        self.assertEqual(self.editor.state.page_index, 1)

        self.editor.restart_at_first_page("Todas")
        self.pump()
        self.assertEqual(self.editor.state.page_index, 0)

    # ------------------------------------------------ entrada pre-preenchida

    def test_a_prefilled_entry_opens_ready_to_review(self):
        """O caminho que o editor de traducoes usa ao mandar um trecho para ca."""
        editor = glossary_editor.open_glossary_editor(
            self.app, initial_original="  bishop  ", initial_replacement="  bispo  "
        )
        self.pump()
        self.addCleanup(editor.win.destroy)

        self.assertEqual(editor.text_value(editor.orig_text), "bishop")
        self.assertEqual(editor.text_value(editor.new_text), "bispo")
        self.assertIsNone(editor.state.selected_index, "pre-preenchida e entrada nova")
        self.assertTrue(editor.state.dirty, "abriu pedindo revisao, e nao salva")

    # ------------------------------------------------ gravar uma entrada nova

    def test_saving_as_new_selects_the_entry_it_just_wrote(self):
        """`locate_saved_entry` procura pelo conteudo NORMALIZADO (garantia S7).

        A gravacao tira os espacos das pontas, entao reencontrar pelo texto que
        foi digitado nao acha nada — e a selecao cairia na entrada errada ou em
        nenhuma.
        """
        self.editor.set_text(self.editor.orig_text, "  bishop  ")
        self.editor.set_text(self.editor.new_text, "  bispo  ")
        self.click(self.button("Salvar como nova"))

        entradas = self.entries_on_disk()
        self.assertIn(("bishop", "bispo", "suggestion", 0, ""), entradas)
        self.assertIsNotNone(self.editor.state.selected_index, "nao reencontrou o que gravou")
        self.assertEqual(
            entradas[self.editor.state.selected_index],
            ("bishop", "bispo", "suggestion", 0, ""),
        )

    # ------------------------------------------------ fechar

    def test_closing_with_unsaved_changes_asks_before_discarding(self):
        self.editor.select_entry(0)
        self.editor.set_text(self.editor.new_text, "torre alta")
        self.editor.mark_dirty()
        self.assertTrue(self.editor.state.dirty, "a edicao nao marcou a janela como suja")

        restaura = self.answer_no_to_dialogs()
        try:
            self.editor.close_editor()
        finally:
            restaura()
        self.assertTrue(
            self.editor.win.winfo_exists(), "fechou apesar de o usuario ter dito nao"
        )

        self.editor.close_editor()      # o dialogo da suite responde "sim"
        self.pump()
        self.assertFalse(self.editor.win.winfo_exists())

    def test_closing_without_changes_does_not_ask(self):
        self.editor.close_editor()
        self.pump()
        self.assertFalse(self.editor.win.winfo_exists())
        self.assertNotIn("Alterações não salvas", self.dialogs.titles("askyesno"))


class TranslationEditorMethodCoverageTests(EditorWindowTestCase):
    """Roadmap 3.1 etapa 2: os caminhos que varrer os botoes nao alcanca.

    A conversao das 86 funcoes aninhadas em metodos foi mecanica, e o defeito
    tipico de uma conversao dessas e um nome que ficou para tras: um
    `NameError` num caminho pouco usado, que sob `pythonw` some sem deixar
    rastro. `click_every_button` cobre 71 dos 94 metodos; estes testes existem
    para os 23 que sobravam — atalhos de teclado, busca dentro do texto,
    sugestoes e os auxiliares puros.

    O contrato e o mesmo do `click_every_button`: nao afirmam o que cada
    caminho FAZ (isso seria inventar especificacao agora), e sim que nenhum
    deles levanta excecao. Onde o resultado e obvio, ha afirmacao de verdade.
    """

    module = edit_window

    ROWS = [
        ("O bispo domina a diagonal", "O bispo domina a diagonal"),
        ("A torre entra na coluna", "A torre entra na coluna"),
    ]

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for original, traducao in self.ROWS:
            save_translation(cur, original, traducao, "pt")
        conn.commit()
        conn.close()

        # No ARQUIVO, e nao so em `app.glossary_substitutions`: a janela carrega
        # o recorte do par dela (garantia S11), entao a regra tem de existir onde
        # ela procura. Injetar so na lista do app deixava de valer quando o
        # editor passou a filtrar por idioma.
        save_glossary_entries(
            [("bispo", "alfil")],
            path=glossario._default_substitutions_path(),
            create_backup=False,
        )
        self.app.glossary_substitutions = [("bispo", "alfil")]
        # A conversao em classe deu isto de graca: o `open_translation_editor`
        # devolve a instancia, entao o teste alcanca os metodos direto, sem
        # precisar achar o widget que dispara cada um.
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    # ------------------------------------------------ auxiliares puros

    def test_the_pure_helpers_answer(self):
        self.assertEqual(self.editor.text_index_for_offset(5), "1.0+5c")
        self.assertEqual(self.editor.text_index_for_offset(-3), "1.0+0c")
        self.assertEqual(history_window.history_action_label("restore"), "Restauracao")
        self.assertEqual(history_window.history_action_label(""), "Alteracao")
        self.assertEqual(
            history_window.history_action_label("acao_nova_de_outra_versao"),
            "acao_nova_de_outra_versao",
            "acao desconhecida aparece pelo nome, em vez de sumir num rotulo generico",
        )
        self.assertEqual(history_window.history_status_label(1), "verificada")
        self.assertEqual(history_window.history_status_label(0), "pendente")

    def test_applying_a_glossary_pair_reports_where_the_cursor_lands(self):
        texto, offset = self.editor.apply_glossary_pair_with_cursor(
            "o bispo e o bispo", "bispo", "alfil"
        )
        self.assertEqual(texto, "o alfil e o alfil")
        self.assertEqual(offset, len("o alfil e o alfil"))

        intacto, nenhum = self.editor.apply_glossary_pair_with_cursor(
            "sem nada aqui", "bispo", "alfil"
        )
        self.assertEqual(intacto, "sem nada aqui")
        self.assertIsNone(nenhum)

    # ------------------------------------------------ busca dentro do texto

    def test_the_find_flow_runs_end_to_end(self):
        self.editor.select_index(0)
        self.editor.editor_find_text.set("bispo")
        self.pump()

        self.assertTrue(self.editor.editor_find_ranges(), "nao achou o termo")
        self.editor.find_next_in_translation()
        self.pump()
        self.assertIsNotNone(
            self.editor.state.current_find_match, "nenhuma ocorrencia ficou marcada"
        )

        self.editor.editor_replace_text.set("alfil")
        self.editor.replace_current_in_translation()
        self.pump()
        self.assertIn("alfil", self.editor.draft_text())

    def test_selecting_a_find_match_with_no_ranges_just_clears(self):
        self.editor.select_index(0)
        self.editor.select_find_match([], 0)
        self.assertIsNone(self.editor.state.current_find_match)

    # ------------------------------------------------ sugestoes

    def test_selecting_and_applying_a_suggestion(self):
        self.editor.select_index(0)
        self.pump()
        self.assertTrue(self.editor.current_suggestions, "o glossario nao sugeriu nada")

        self.editor.select_suggestion(0)
        self.assertEqual(self.editor.state.selected_suggestion, 0)

        self.editor.apply_one()
        self.pump()
        self.assertIn("alfil", self.editor.draft_text())

    def test_the_suggestion_context_menu_is_built_and_posted(self):
        """`tk_popup` e substituido de proposito: ele e MODAL.

        Chamado de verdade, ele entra num laco de eventos esperando alguem
        clicar ou apertar Esc — e como nao ha ninguem, a suite ficava 40 s
        parada nesta linha. Trocando so o `tk_popup`, o metodo continua sendo
        exercitado inteiro (monta o menu, registra o comando, solta o grab); o
        que sai e a espera por um humano, que nunca foi o objeto do teste.
        """
        self.editor.select_index(0)
        self.pump()

        chamadas = []
        original = tk.Menu.tk_popup
        tk.Menu.tk_popup = lambda self, x, y, *a: chamadas.append((x, y))
        self.addCleanup(setattr, tk.Menu, "tk_popup", original)

        evento = types.SimpleNamespace(x_root=10, y_root=20)
        self.editor.show_suggestion_context_menu(evento, "bispo", "alfil")

        self.assertEqual(chamadas, [(10, 20)], "o menu nao foi exibido no ponto do clique")

    def test_deleting_a_suggestion_that_is_not_in_the_glossary(self):
        """Sai pela mensagem, sem tocar no arquivo — garantia S6."""
        self.editor.delete_suggestion_from_glossary("nao existe", "nada")

    def test_the_glossary_change_callback_refreshes_the_suggestions(self):
        """O callback avisa que o arquivo mudou; a lista sai do DISCO.

        O editor de glossario grava antes de chamar, e o que esta janela precisa
        e o recorte do par dela (garantia S11) — que a lista passada no callback
        nao tem, porque aquela e o arquivo inteiro. Por isso o teste grava a regra
        nova e confere que ela chegou pela recarga, e nao pelo argumento.
        """
        self.editor.select_index(0)
        save_glossary_entries(
            [("torre", "roque")],
            path=glossario._default_substitutions_path(),
            create_backup=False,
        )
        self.editor.on_glossary_editor_change([("torre", "roque")])
        self.pump()

        self.assertEqual(self.editor.glossary, [("torre", "roque")])
        self.assertEqual(self.app.glossary_substitutions, [("torre", "roque")])

    # ------------------------------------------------ navegacao e atalhos

    def test_going_to_an_id_that_exists_and_one_that_does_not(self):
        self.editor.go_id_text.set("1")
        self.editor.go_to_id()
        self.pump()

        self.editor.go_id_text.set("99999")
        self.editor.go_to_id()
        self.pump()

        self.editor.go_id_text.set("nao e numero")
        self.editor.go_to_id()
        self.pump()

    def test_changing_page_beyond_the_only_page_is_a_no_op(self):
        antes = self.editor.state.page_index
        self.editor.change_page(1)
        self.editor.change_page(-1)
        self.assertEqual(self.editor.state.page_index, antes)

    def test_the_quality_warning_scan_walks_the_offsets(self):
        achado = self.editor.find_quality_warning_offset(0, self.editor.state.total_rows)
        self.assertIsNotNone(achado, "as duas linhas tem aviso de QA")
        self.assertIsNone(self.editor.find_quality_warning_offset(5, 5))

    def test_every_keyboard_shortcut_survives(self):
        """Os atalhos passam por metodos que nenhum botao alcanca.

        O `focus_set` nao e enfeite: sem um widget com foco, o Tk simplesmente
        **nao entrega** alguns eventos sinteticos — `<Control-f>` e um deles,
        enquanto `<Control-s>` chega. Sem essa linha o teste passaria sem
        exercitar nada, que e o pior resultado possivel para um teste de
        atalho.
        """
        self.editor.select_index(0)
        self.editor.trans_text.focus_set()
        self.pump()
        for atalho in (
            "<Control-f>",
            "<Control-s>",
            "<Control-Return>",
            "<Alt-Left>",
            "<Alt-Right>",
            "<F3>",
            "<F7>",
            "<Control-h>",
        ):
            with self.subTest(atalho=atalho):
                self.win.event_generate(atalho)
                self.pump()
                self.assertTrue(self.win.winfo_exists(), "a janela morreu")

    def test_draft_completion_is_delivered_on_the_tk_thread(self):
        self.editor.select_index(0)
        self.editor.set_translation_text("rascunho de teste", mark_dirty=True)
        owner = threading.get_ident()
        delivered = []
        with unittest.mock.patch.object(
            self.editor, "report_draft_saved",
            side_effect=lambda ok: delivered.append((threading.get_ident(), ok)),
        ):
            # So a gravacao pedida aqui: a automatica, ja agendada pela edicao,
            # dispararia junto numa maquina ocupada.
            self.editor.cancel_draft_save()
            self.editor.persist_current_draft()
            deadline = time.monotonic() + 5
            while not delivered and time.monotonic() < deadline:
                self.pump()
                time.sleep(.01)
        self.assertEqual(delivered, [(owner, True)])

    def test_draft_write_failure_is_delivered_on_the_tk_thread(self):
        self.editor.select_index(0)
        self.editor.set_translation_text("rascunho de teste", mark_dirty=True)
        owner = threading.get_ident()
        delivered = []
        with unittest.mock.patch.object(edit_window, "update_settings", side_effect=OSError), \
             unittest.mock.patch.object(self.editor, "report_draft_saved",
                 side_effect=lambda ok: delivered.append((threading.get_ident(), ok))):
            self.editor.persist_current_draft()
            deadline = time.monotonic() + 5
            while not delivered and time.monotonic() < deadline:
                self.pump()
                time.sleep(.01)
        self.assertEqual(delivered, [(owner, False)])

    def test_the_draft_is_persisted_and_cleared(self):
        self.editor.select_index(0)
        self.editor.set_translation_text("um rascunho qualquer", mark_dirty=True)
        self.editor.persist_current_draft()
        self.pump()

        rascunhos = settings.load_settings().get("editor_drafts", {})
        self.assertTrue(rascunhos, "o rascunho nao foi gravado")

        self.editor.clear_current_draft()
        self.assertFalse(settings.load_settings().get("editor_drafts", {}))

    def test_the_integrated_glossary_editor_opens_from_a_selection(self):
        self.editor.select_index(0)
        self.editor.open_integrated_glossary_editor()
        self.pump()

    def marcas_de_negrito(self):
        return self.editor.trans_text.tag_ranges("bold")

    def test_bold_marks_the_selection_and_unmarks_it(self):
        """O recurso que existia no projeto original e se perdeu no caminho.

        E marcacao de quem revisa, nao formatacao do comentario: a tag e do Tk e
        nao vai para o banco.
        """
        self.editor.select_index(0)
        self.editor.set_translation_text("O bispo domina a diagonal", mark_dirty=False)
        self.pump()

        self.editor.trans_text.tag_add(tk.SEL, "1.0+2c", "1.0+7c")
        self.editor.toggle_bold_selection()
        self.assertTrue(self.marcas_de_negrito(), "a selecao nao ficou em negrito")

        self.editor.toggle_bold_selection()
        self.assertFalse(self.marcas_de_negrito(), "clicar de novo nao desmarcou")

    def test_bold_without_a_selection_says_so_instead_of_failing(self):
        self.editor.select_index(0)
        self.editor.trans_text.tag_remove(tk.SEL, "1.0", tk.END)
        self.editor.toggle_bold_selection()
        self.assertFalse(self.marcas_de_negrito())

    def test_bold_is_reachable_by_the_keyboard(self):
        """Sem o atalho o metodo existiria sem nenhuma forma de aciona-lo."""
        self.editor.select_index(0)
        self.editor.set_translation_text("O bispo domina a diagonal", mark_dirty=False)
        self.pump()
        self.editor.trans_text.tag_add(tk.SEL, "1.0+2c", "1.0+7c")
        self.editor.trans_text.focus_set()
        self.pump()

        self.editor.trans_text.event_generate("<Control-b>")
        self.pump()
        self.assertTrue(self.marcas_de_negrito(), "o Ctrl+B nao chegou ao metodo")

    def test_the_two_bold_features_do_not_replace_each_other(self):
        """Alternar a fonte do editor e marcar um trecho sao coisas distintas.

        O botao "B" continua com o alternador de fonte, ao lado do A-/A+; a
        marcacao vive no Ctrl+B. Trocar um pelo outro foi como o recurso se
        perdeu.
        """
        self.editor.select_index(0)
        self.editor.set_translation_text("O bispo domina a diagonal", mark_dirty=False)
        self.pump()

        self.editor.trans_text.tag_add(tk.SEL, "1.0+2c", "1.0+7c")
        self.editor.toggle_bold_selection()
        marcado = self.marcas_de_negrito()

        self.editor.toggle_bold_view()
        self.assertEqual(
            self.marcas_de_negrito(), marcado, "a fonte do editor apagou a marcacao"
        )
        self.assertTrue(self.editor.state.bold_view)

    def test_the_search_mode_selector_changes_what_the_list_shows(self):
        """Roadmap 2.8 / R8: os dois modos convivem, e o seletor decide qual vale.

        "bisp" e o discriminador: por termo nao casa nada (palavra inteira), por
        trecho acha "bispo". Se o seletor nao chegasse ate a consulta, as duas
        posicoes dariam a mesma lista e o teste nao veria diferenca.
        """
        # Alcancado pelo nome, e nao caçado na arvore de widgets: e o que a
        # conversao em classe (item 3.1) tornou possivel.
        seletor = self.editor.search_mode_segment

        self.editor.search_text.set("bisp")
        seletor.set(edit_window.SEARCH_MODE_LABEL_TERMS)
        seletor._command(edit_window.SEARCH_MODE_LABEL_TERMS)
        self.pump()
        self.assertEqual(
            self.editor.state.total_rows, 0, "por termo, 'bisp' nao casa palavra alguma"
        )

        seletor.set(edit_window.SEARCH_MODE_LABEL_SUBSTRING)
        seletor._command(edit_window.SEARCH_MODE_LABEL_SUBSTRING)
        self.pump()
        self.assertEqual(
            self.editor.state.total_rows, 1, "por trecho, 'bisp' tinha de achar 'bispo'"
        )

        # Trocar o modo refaz a busca sozinho: a lista nunca fica mostrando o
        # resultado de um modo com o seletor apontando para o outro.
        self.assertEqual(self.editor.state.active_search, "bisp")

    def test_the_search_mode_survives_reopening_the_window(self):
        seletor = self.editor.search_mode_segment
        seletor.set(edit_window.SEARCH_MODE_LABEL_SUBSTRING)
        self.editor.save_editor_settings()

        outro = edit_window.open_translation_editor(self.app)
        self.pump()
        self.addCleanup(outro.win.destroy)
        self.assertEqual(
            outro.search_mode_segment.get(), edit_window.SEARCH_MODE_LABEL_SUBSTRING
        )

    def test_closing_the_editor_saves_and_unregisters(self):
        self.editor.select_index(0)
        self.editor.close_editor()
        self.pump()

        self.assertNotIn(
            self.editor.on_glossary_editor_change,
            getattr(self.app, "glossary_change_callbacks", []),
            "o callback do glossario ficou registrado numa janela fechada",
        )


class HistoryWindowTests(EditorWindowTestCase):
    """Garantia R3: a subjanela opera sobre o item que ela declara.

    Ela e modeless — a lista principal continua clicavel enquanto ela esta
    aberta. Se o item fosse relido do editor a cada acao, "Restaurar" gravaria
    naquele que estivesse selecionado no instante do clique, e nao no que o
    titulo anuncia. R3 estava na tabela de invariantes da SPEC sem teste
    proprio; extrair a janela para uma classe (ROADMAP 3.1) tornou o teste
    facil de escrever.
    """

    module = edit_window

    ROWS = [("Primeira linha", "Traducao um"), ("Segunda linha", "Traducao dois")]

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for original, traducao in self.ROWS:
            save_translation(cur, original, traducao, "pt")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def traducao_no_banco(self, comment_id):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT translated_comment FROM comments WHERE id = ?", (comment_id,)
            ).fetchone()[0]
        finally:
            conn.close()

    def edita(self, indice, texto):
        self.editor.select_index(indice)
        self.editor.set_translation_text(texto, mark_dirty=True)
        self.editor.save_changes(silent=False)
        self.pump()

    def test_the_history_lists_the_changes(self):
        self.edita(0, "Primeira versao editada")
        janela = self.editor.open_history_window()
        self.pump()
        self.addCleanup(janela.win.destroy)

        self.assertTrue(janela.rows, "a edicao nao apareceu no historico")
        self.assertEqual(janela.comment_id, self.editor.current["id"])

    def test_restoring_brings_the_previous_text_back(self):
        self.edita(0, "Texto trocado")
        alvo = self.editor.current["id"]
        janela = self.editor.open_history_window()
        self.pump()
        self.addCleanup(janela.win.destroy)

        janela.select(0)
        janela.restore_selected(2)          # coluna "anterior"
        self.pump()

        self.assertEqual(self.traducao_no_banco(alvo), "Traducao um")
        self.assertEqual(self.editor.draft_text(), "Traducao um")

    def test_it_writes_to_the_item_it_declares_even_after_the_list_moves(self):
        """O coracao de R3, e o unico caminho em que o defeito aparece."""
        self.edita(0, "Texto trocado")
        alvo = self.editor.current["id"]

        janela = self.editor.open_history_window()
        self.pump()
        self.addCleanup(janela.win.destroy)

        # A janela e modeless: o usuario clica em outra linha com ela aberta.
        self.editor.select_index(1)
        self.pump()
        outro = self.editor.current["id"]
        self.assertNotEqual(alvo, outro)

        janela.select(0)
        janela.restore_selected(2)
        self.pump()

        self.assertEqual(
            self.traducao_no_banco(alvo),
            "Traducao um",
            "a restauracao nao atingiu o item que o titulo declara",
        )
        self.assertEqual(
            self.traducao_no_banco(outro),
            "Traducao dois",
            "a restauracao gravou por cima do item selecionado agora",
        )
        self.assertEqual(
            self.editor.draft_text(),
            "Traducao dois",
            "o texto na tela, que e de outro item, nao podia ter mudado",
        )

    def test_an_item_without_history_still_shows_where_it_started(self):
        """Sem edicao nenhuma, a lista tem UMA versao: a da maquina.

        O estado vazio ("Nenhuma alteracao registrada") era o que 90% das linhas
        do banco real mostravam, e ele nao respondia a pergunta que se faz ao
        abrir o historico — "para qual texto eu volto?". A versao da traducao
        automatica e derivada, e nesta linha ela e o proprio texto atual: ninguem
        mexeu nele ainda (ROADMAP 23.1).
        """
        self.editor.select_index(1)
        janela = self.editor.open_history_window()
        self.pump()
        self.addCleanup(janela.win.destroy)

        self.assertEqual(len(janela.rows), 1)
        self.assertEqual(janela.rows[0][1], history_window.MACHINE_ACTION)
        self.assertEqual(janela.rows[0][3], "Traducao dois")
        self.assertEqual(janela.btn_restore_previous.cget("state"), "normal")


class SharedEditorWidgetTkTests(EditorWindowTestCase):
    """Roadmap 3.2: as pecas compartilhadas que precisam mesmo de um widget."""

    module = edit_window

    def setUp(self):
        super().setUp()
        self.pane = tk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self.pane.add(tk.Frame(self.pane, width=100))
        self.pane.add(tk.Frame(self.pane, width=100))
        self.pane.pack(fill=tk.BOTH, expand=True)
        self.root.update()

    def test_it_places_the_sash_when_the_value_is_usable(self):
        """Aqui so o que precisa do Tk.

        A posicao EXATA nao e afirmada de proposito: o Tk limita o divisor ao
        tamanho real do painel, entao o numero depende da janela e o teste
        falharia por motivo nenhum. Onde colocar e decisao de
        `clamped_sash_position`, que e pura e tem teste proprio.
        """
        self.assertTrue(editor_widgets.restore_sash(self.pane, 400, 360, 520))

    def test_a_missing_or_invalid_position_is_ignored(self):
        for valor in (None, 0, -5, "480", 12.5):
            with self.subTest(valor=valor):
                self.assertFalse(editor_widgets.restore_sash(self.pane, valor, 360, 520))

    def test_collecting_sash_positions_skips_what_cannot_answer(self):
        """Um painel destruido nao pode impedir as configuracoes de serem salvas."""
        self.pane.destroy()
        self.assertEqual(
            editor_widgets.collect_sash_positions((("x", self.pane, 0),)), {}
        )

    def test_rendering_rows_replaces_the_previous_ones(self):
        frame = edit_window.ctk.CTkScrollableFrame(self.root)
        frame.pack()

        def build(parent, index, item):
            return edit_window.ctk.CTkButton(parent, text=f"{index}:{item}")

        primeiros = editor_widgets.render_row_buttons(frame, ["a", "b"], build, "vazio")
        self.assertEqual([b.cget("text") for b in primeiros], ["0:a", "1:b"])

        segundos = editor_widgets.render_row_buttons(frame, ["c"], build, "vazio")
        self.assertEqual([b.cget("text") for b in segundos], ["0:c"])
        for antigo in primeiros:
            self.assertFalse(antigo.winfo_exists(), "os botoes antigos sobreviveram")

    def test_an_empty_list_shows_the_message_and_no_buttons(self):
        frame = edit_window.ctk.CTkScrollableFrame(self.root)
        frame.pack()
        botoes = editor_widgets.render_row_buttons(
            frame, [], lambda *_a: None, "Nada aqui."
        )
        self.assertEqual(botoes, [])
        self.root.update()

        def desce(widget):
            yield widget
            for filho in widget.winfo_children():
                yield from desce(filho)

        # Varre a subarvore: o `CTkScrollableFrame` interpoe widgets proprios
        # entre ele e o conteudo, e a profundidade nao e contrato de ninguem.
        rotulos = [
            w.cget("text")
            for w in desce(frame)
            if isinstance(w, edit_window.ctk.CTkLabel)
        ]
        self.assertIn("Nada aqui.", rotulos)


@unittest.skipUnless(DISPLAY, "sem display para o Tk")
@pytest.mark.gui
class CallbackErrorHookTests(unittest.TestCase):
    """Roadmap 6.2: o gancho do Tk dispara mesmo, e chega ate os `Toplevel`.

    As funcoes puras em `test_core` conferem a mensagem; nao conferem que ela
    alguma vez aparece. Toda a correcao depende de o Tk realmente procurar
    `report_callback_exception` na RAIZ quando um callback explode — se essa
    suposicao estiver errada, os testes puros continuam verdes e o erro continua
    invisivel, que e exatamente o defeito que este item existe para corrigir.
    """

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._destroy)

        self.dialogs = []
        self.logs = []
        window_utils.install_callback_error_reporter(
            self.root,
            log_message=self.logs.append,
            show_error=lambda titulo, msg: self.dialogs.append((titulo, msg)),
        )

    def _destroy(self):
        # Mesma razao do `_destroy_root` da classe base: o app real agenda
        # `update_log` e o CTk agenda `check_dpi_scaling`. Destruir sem cancelar
        # faz o Tk imprimir "invalid command name" no meio da saida da suite —
        # barulho que esconderia uma falha de verdade.
        destroy_test_root(self.root)

    def dispara_em(self, widget, exc):
        """Agenda um callback que explode e deixa o Tk despacha-lo."""
        def explode():
            raise exc

        widget.after(0, explode)
        widget.update()

    def test_an_exploding_callback_becomes_a_dialog(self):
        self.dispara_em(self.root, sqlite3.OperationalError("database is locked"))

        self.assertEqual(len(self.dialogs), 1, "o erro nao chegou a lugar nenhum")
        self.assertEqual(self.dialogs[0][0], window_utils.DATABASE_BUSY_TITLE)
        self.assertTrue(any("Traceback" in linha for linha in self.logs))

    def test_it_also_covers_a_toplevel(self):
        """As janelas de edicao sao `Toplevel` da raiz, e e la que o lock ocorre."""
        janela = tk.Toplevel(self.root)
        janela.withdraw()
        self.dispara_em(janela, sqlite3.OperationalError("database is locked"))

        self.assertEqual(len(self.dialogs), 1)
        self.assertEqual(self.dialogs[0][0], window_utils.DATABASE_BUSY_TITLE)

    def test_installing_on_a_toplevel_still_reaches_the_root(self):
        """Instalar na janela errada nao pode virar um relator que nunca dispara.

        O Tk procura o handler em `_root()`. Sem resolver isso, passar um
        `Toplevel` daria o pior resultado: tudo configurado, nada nunca aparece.
        """
        janela = tk.Toplevel(self.root)
        janela.withdraw()
        recebidos = []
        window_utils.install_callback_error_reporter(
            janela,
            show_error=lambda titulo, msg: recebidos.append(titulo),
        )

        self.dispara_em(self.root, ValueError("veio da raiz"))

        self.assertEqual(recebidos, [window_utils.UNEXPECTED_ERROR_TITLE])

    def test_the_real_app_installs_it(self):
        """Ponta a ponta: abrir o programa de verdade e ver o dialogo aparecer.

        Sem este teste, apagar a chamada de `app.py` nao quebraria nada — todo o
        resto continuaria verde testando um relator que ninguem liga. Foi o que a
        verificacao por mutacao acusou.
        """
        import tkinter.messagebox as tk_messagebox

        from tradutor_pgn import app as app_module

        sandbox = tempfile.TemporaryDirectory(prefix="app-test-")
        self.addCleanup(sandbox.cleanup)
        base = Path(sandbox.name)

        recebidos = []
        originais = {
            "showerror": tk_messagebox.showerror,
            "cleanup": app_module.app_actions.run_startup_cleanup,
            "argv0": sys.argv[0],
            "subs": glossario._default_substitutions_path,
            "gdb": glossario._default_glossary_db_path,
            "settings": settings.default_settings_path,
        }
        self.addCleanup(self._restaura_app, tk_messagebox, app_module, originais)

        tk_messagebox.showerror = lambda titulo, msg, **_kw: recebidos.append(titulo)
        # A limpeza deriva a pasta de `sys.argv[0]` e apagaria backups de verdade.
        app_module.app_actions.run_startup_cleanup = lambda _app: None
        sys.argv[0] = str(base / "PGN_Tradutor_Pro.py")
        glossario._default_substitutions_path = lambda: str(base / "Substituicoes.txt")
        glossario._default_glossary_db_path = lambda: str(base / "glossario.db")
        (base / "Substituicoes.txt").write_text("substituicoes = []\n", encoding="utf-8")
        settings.default_settings_path = lambda: str(base / "settings.json")

        # Na raiz de verdade, como em producao: o app substitui o relator que o
        # `setUp` instalou, e o dialogo passa a ser o `messagebox` interceptado.
        aplicativo = app_module.PGNTranslatorApp(self.root)

        self.dispara_em(self.root, sqlite3.OperationalError("database is locked"))

        self.assertEqual(
            recebidos,
            [window_utils.DATABASE_BUSY_TITLE],
            "o programa nao instalou o relator de erros",
        )
        self.assertIsNotNone(aplicativo.output_db)

    def _restaura_app(self, tk_messagebox, app_module, originais):
        tk_messagebox.showerror = originais["showerror"]
        app_module.app_actions.run_startup_cleanup = originais["cleanup"]
        sys.argv[0] = originais["argv0"]
        glossario._default_substitutions_path = originais["subs"]
        glossario._default_glossary_db_path = originais["gdb"]
        settings.default_settings_path = originais["settings"]

    def test_without_the_reporter_the_error_is_invisible(self):
        """Contraprova: e assim que o programa se comportava ate agora.

        O Tk padrao imprime em `stderr` — que sob `pythonw` nao existe. Aqui o
        que importa e que nada e oferecido ao usuario.
        """
        del self.root.report_callback_exception
        with redirect_stderr(io.StringIO()):
            self.dispara_em(self.root, sqlite3.OperationalError("database is locked"))

        self.assertEqual(self.dialogs, [], "sem o relator nao deveria haver dialogo")


class EditorLanguagePairTests(EditorWindowTestCase):
    """Os dois seletores de idioma do editor.

    O que eles resolvem e uma queixa de uso: o banco guarda pares de idiomas
    misturados na mesma lista, e revisar uma traducao do espanhol achando que e
    do italiano nao produz erro nenhum — produz uma revisao errada.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "EN um", "PT um", "pt", "en")
        save_translation(cur, "EN dois", "PT dois", "pt", "en")
        save_translation(cur, "ES um", "PT tres", "pt", "es")
        save_translation(cur, "LEGADO um", "PT quatro", "pt")
        save_translation(cur, "EN outro destino", "FR um", "fr", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def rotulos(self):
        """Os originais que a lista esta mostrando."""
        return sorted(linha[1] for linha in self.editor.state.rows)

    def escolher(self, menu, valor):
        """Escolhe no `CTkOptionMenu` como um clique escolheria.

        `set()` sozinho muda o texto e NAO dispara o `command` — usa-lo sem a
        chamada abaixo daria um teste que troca o rotulo e nunca recarrega a
        lista, e que passaria com o `command` desligado.
        """
        menu.set(valor)
        menu._command(valor)
        self.pump()

    def test_it_opens_showing_every_source(self):
        self.assertEqual(self.editor.source_menu.get(), edit_window.SOURCE_FILTER_ALL)
        self.assertEqual(self.rotulos(), ["EN dois", "EN um", "ES um", "LEGADO um"])

    def test_choosing_a_source_loads_only_that_pair(self):
        self.escolher(self.editor.source_menu, "Inglês")
        self.assertEqual(self.rotulos(), ["EN dois", "EN um"])

    def test_the_unknown_source_is_its_own_bucket(self):
        """"Não informado" nao pode ser um sinonimo de "Todos".

        No banco real quase tudo esta nesse balde, entao confundir os dois
        pareceria funcionar por muito tempo.
        """
        self.escolher(self.editor.source_menu, edit_window.UNKNOWN_SOURCE_LABEL)
        self.assertEqual(self.rotulos(), ["LEGADO um"])

    def test_the_count_follows_the_filter(self):
        self.escolher(self.editor.source_menu, "Espanhol")
        self.assertEqual(self.editor.state.total_rows, 1)
        self.assertIn("1 traduções", self.editor.page_label.cget("text"))

    def test_changing_the_target_switches_the_list_and_the_title(self):
        self.escolher(self.editor.target_menu, "Francês")
        self.assertEqual(self.editor.lang, "fr")
        self.assertEqual(self.rotulos(), ["EN outro destino"])
        self.assertIn("fr", self.editor.win.title())

    def test_the_two_filters_combine(self):
        self.escolher(self.editor.target_menu, "Francês")
        self.escolher(self.editor.source_menu, "Espanhol")
        self.assertEqual(self.rotulos(), [])

    def test_switching_goes_back_to_the_first_page(self):
        """A pagina 40 do par anterior nao quer dizer nada no novo.

        **Os dois pares precisam ter mais de uma pagina**, e a primeira versao
        deste teste nao tinha: com quatro linhas ao todo, `clamp_page` ja
        devolvia zero sozinho, e remover a linha que zera a pagina nao mudava
        nada. E o mesmo defeito que o ROADMAP registra tres vezes — o cenario
        usava o valor padrao, e com ele a producao quebrada e indistinguivel da
        correta.
        """
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for i in range(edit_window.PAGE_SIZE + 20):
            save_translation(cur, f"EN massa {i}", f"PT massa {i}", "pt", "en")
            save_translation(cur, f"ES massa {i}", f"PT massa es {i}", "pt", "es")
        conn.commit()
        conn.close()

        self.escolher(self.editor.source_menu, "Inglês")
        self.editor.change_page(1)
        self.assertEqual(self.editor.state.page_index, 1, "nao havia segunda pagina")

        self.escolher(self.editor.source_menu, "Espanhol")

        self.assertEqual(self.editor.state.page_index, 0)
        self.assertTrue(
            all(linha[1].startswith("ES") for linha in self.editor.state.rows),
            "a lista trouxe linhas do par anterior",
        )

    def test_the_edit_in_progress_is_saved_before_switching(self):
        """A linha aberta pertence ao par antigo; depois da troca ela sai da
        lista, e gravar depois seria gravar contra um item que sumiu."""
        self.escolher(self.editor.source_menu, "Inglês")
        self.editor.select_index(0)
        alvo = self.editor.current["id"]
        self.set_text(self.editor.trans_text, "PT um revisado")
        self.editor.set_dirty(True)

        self.escolher(self.editor.source_menu, "Espanhol")

        conn = initialize_database(self.db_path)
        try:
            gravado = conn.execute(
                "SELECT translated_comment FROM comments WHERE id = ?", (alvo,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(gravado, "PT um revisado")

    def test_the_source_filter_is_remembered_between_sessions(self):
        self.escolher(self.editor.source_menu, "Espanhol")
        self.editor.close_editor()
        self.pump()

        outro = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = outro.win
        self.addCleanup(outro.win.destroy)

        self.assertEqual(outro.source_menu.get(), "Espanhol")
        self.assertEqual(
            sorted(linha[1] for linha in outro.state.rows), ["ES um"]
        )

    def test_the_target_follows_the_main_window_on_every_opening(self):
        """Lembrar o destino faria quem marcasse "Francês" na janela principal
        abrir o editor em portugues, sem nada na tela explicando de onde veio."""
        self.escolher(self.editor.target_menu, "Francês")
        self.editor.close_editor()
        self.pump()

        self.app.target_language.set("pt")
        outro = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = outro.win
        self.addCleanup(outro.win.destroy)

        self.assertEqual(outro.lang, "pt")

    def test_the_status_bar_names_the_pair_of_the_selected_row(self):
        """Com "Origem: Todos" a lista mistura pares de proposito.

        E o unico momento em que o filtro nao responde de onde a linha veio —
        e e justamente quando saber importa. Sem isto, o dado esta no banco, foi
        buscado pela consulta e nao chega a tela.
        """
        self.editor.select_index(0)
        self.pump()
        self.assertIn("Inglês -> pt", self.editor.selection_label.cget("text"))

        alvo = next(
            i for i, linha in enumerate(self.editor.state.rows)
            if linha[1] == "LEGADO um"
        )
        self.editor.select_index(alvo)
        self.pump()
        self.assertIn(
            edit_window.UNKNOWN_SOURCE_LABEL, self.editor.selection_label.cget("text")
        )

    def test_clearing_the_selection_drops_the_pair(self):
        """Anunciar o par da linha que saiu da tela e pior do que nao anunciar."""
        self.editor.select_index(0)
        self.pump()
        self.editor.clear_current()
        self.pump()

        self.assertNotIn("Inglês", self.editor.selection_label.cget("text"))

    def test_no_two_options_mean_the_same_thing(self):
        """Duas opcoes com o mesmo efeito sao uma que nao funciona.

        O rotulo desconhecido cai em `None` — "todos" —, que e o unico destino
        seguro para um valor que a janela nao reconhece; por isso o teste
        percorre so os rotulos que ela mesma oferece.
        """
        rotulos = edit_window.source_filter_labels()
        codigos = [edit_window.source_filter_code(r) for r in rotulos]

        self.assertEqual(len(set(codigos)), len(rotulos), dict(zip(rotulos, codigos)))

    def test_all_and_unknown_are_not_the_same_code(self):
        self.assertIsNone(edit_window.source_filter_code(edit_window.SOURCE_FILTER_ALL))
        self.assertEqual(
            edit_window.source_filter_code(edit_window.UNKNOWN_SOURCE_LABEL), ""
        )


# ===========================================================================
# Secao 17 — navegacao dentro do filtro, e a propagacao que se anuncia
# ===========================================================================


class SourceFilterNavigationTests(EditorWindowTestCase):
    """Garantia R10: "Ir para ID" e "Proximo aviso" respeitam o filtro de origem.

    Os dois caminhos consultavam o banco SEM `source_language`, embora as funcoes
    aceitem o parametro e o `reload_rows` o passe. Com "Origem: Espanhol" ativo,
    digitar um ID ingles calculava o offset na lista NAO filtrada e selecionava
    uma linha espanhola arbitraria — sem mensagem. E a mesma classe do bug que a
    garantia R7 fechou: navegar pela posicao errada.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Muitas linhas inglesas primeiro (ids baixos) e algumas espanholas
        # depois: assim o offset calculado na tabela inteira cai fora da lista
        # espanhola, que e o que o bug produzia.
        for i in range(6):
            save_translation(cur, f"EN {i} rook rook rook", f"EN {i} torre", "pt", "en")
        for i in range(3):
            # Traducao igual ao original => aviso de qualidade garantido.
            texto = f"ES {i} la torre la torre"
            save_translation(cur, texto, texto, "pt", "es")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        tops = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]
        self.win = tops[-1]

    def usar_origem(self, rotulo):
        self.editor.source_menu.set(rotulo)
        self.editor.change_language_filter()
        self.pump()

    def id_de(self, original):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT id FROM comments WHERE original_comment = ?", (original,)
            ).fetchone()[0]
        finally:
            conn.close()

    def original_carregado(self):
        return self.editor.current["orig"]

    # ------------------------------------------------------------ Ir para ID

    def test_an_id_outside_the_filter_is_refused_instead_of_landing_anywhere(self):
        """O bug: com o filtro espanhol, um ID ingles selecionava uma linha
        espanhola arbitraria e nada dizia."""
        self.usar_origem("Espanhol")
        alvo = self.id_de("EN 0 rook rook rook")

        self.editor.go_id_text.set(str(alvo))
        self.editor.go_to_id()
        self.pump()

        self.assertTrue(
            self.original_carregado().startswith("ES 0"),
            f"a selecao saiu do filtro: {self.original_carregado()!r}",
        )
        self.assertIn("não encontrado", self.editor.msg_label.cget("text"))

    def test_an_id_inside_the_filter_is_found(self):
        """Contraprova: dentro do filtro, a navegacao continua funcionando."""
        self.usar_origem("Espanhol")
        alvo = self.id_de("ES 2 la torre la torre")

        self.editor.go_id_text.set(str(alvo))
        self.editor.go_to_id()
        self.pump()

        self.assertTrue(self.original_carregado().startswith("ES 2"))

    def test_the_offset_is_computed_inside_the_filter(self):
        """A prova de que nao e sorte de pagina unica: sem o filtro na consulta,
        o offset de `ES 0` seria 6 (a posicao dele na tabela inteira), e nao 0."""
        self.usar_origem("Espanhol")
        alvo = self.id_de("ES 0 la torre la torre")

        self.editor.go_id_text.set(str(alvo))
        self.editor.go_to_id()
        self.pump()

        self.assertEqual(self.editor.state.selected_index, 0)

    # -------------------------------------------------------- Proximo aviso

    def test_the_next_warning_stays_inside_the_filter(self):
        """F7 varria as primeiras N linhas da tabela inteira usando o total
        FILTRADO como limite, e anunciava o aviso de uma linha que nao esta na
        tela."""
        self.usar_origem("Espanhol")
        self.editor.select_index(0)
        self.pump()

        self.editor.go_to_next_quality_warning()
        self.pump()

        self.assertTrue(
            self.original_carregado().startswith("ES"),
            f"F7 saiu do filtro: {self.original_carregado()!r}",
        )

    def test_with_no_warning_in_the_filter_it_says_so(self):
        """As linhas inglesas nao tem aviso; as espanholas, sim. Filtrando pelo
        ingles, a resposta certa e "nenhum" — e nao a linha espanhola."""
        self.usar_origem("Inglês")

        self.editor.go_to_next_quality_warning()
        self.pump()

        self.assertIn("Nenhum aviso QA", self.editor.msg_label.cget("text"))
        self.assertFalse(self.original_carregado().startswith("ES"))

    def test_the_scan_finds_the_warning_when_the_filter_has_one(self):
        self.usar_origem("Espanhol")

        self.editor.go_to_next_quality_warning()
        self.pump()

        self.assertIn("Aviso QA", self.editor.msg_label.cget("text"))


class BulkVerificationConfirmationTests(EditorWindowTestCase):
    """Garantia V1, na janela: a propagacao pergunta antes de marcar.

    Ela acontecia sem nenhuma pergunta e era anunciada depois — "N iguais
    também verificadas". O que ela marca sao N originais DIFERENTES que ninguem
    leu; nas traducoes curtas isso da por revisado o texto errado.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "Draw.", "Empate.", "pt", "en")
        save_translation(cur, "Checkmate.", "Empate.", "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        tops = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]
        self.win = tops[-1]

    def estados(self):
        conn = initialize_database(self.db_path)
        try:
            return dict(
                conn.execute(
                    "SELECT original_comment, verified FROM comments"
                ).fetchall()
            )
        finally:
            conn.close()

    def abrir_o_draw(self):
        for indice, linha in enumerate(self.editor.state.rows):
            if linha[1] == "Draw.":
                self.editor.select_index(indice)
                self.pump()
                return
        self.fail("a linha 'Draw.' nao esta na lista")

    def test_the_question_names_the_other_original(self):
        self.abrir_o_draw()

        self.click(self.button("Marcar como verificada"))

        perguntas = [m for k, _t, m in self.dialogs.calls if k == "askyesno"]
        self.assertEqual(len(perguntas), 1, "a propagacao devia ter perguntado")
        self.assertIn("Checkmate.", perguntas[0])
        self.assertIn("1 original(is) diferente(s)", perguntas[0])

    def test_saying_yes_propagates(self):
        self.dialogs.askyesno_result = True
        self.abrir_o_draw()

        self.click(self.button("Marcar como verificada"))

        self.assertEqual(self.estados(), {"Draw.": 1, "Checkmate.": 1})

    def test_saying_no_verifies_only_the_open_row(self):
        """O que o item existe para permitir: recusar a propagacao sem perder a
        verificacao que o usuario pediu."""
        self.dialogs.askyesno_result = False
        self.abrir_o_draw()

        self.click(self.button("Marcar como verificada"))

        self.assertEqual(self.estados(), {"Draw.": 1, "Checkmate.": 0})

    def test_an_explicit_save_reports_the_propagation_and_keeps_the_row_open(self):
        self.dialogs.askyesno_result = True
        self.abrir_o_draw()
        messages = []
        self.editor.show_message = messages.append
        self.assertEqual(self.editor.save_changes(silent=False, mark_verified=True), 1)
        self.assertEqual(messages, ["Tradução salva e verificada; 1 outro(s) original(is) também verificado(s)"])
        self.assertEqual(self.editor.current["orig"], "Draw.")

    def test_propagation_that_empties_the_pending_list_closes_the_row(self):
        self.dialogs.askyesno_result = True
        self.editor.status_segment.set("Pendentes")
        self.editor.toggle_filter()
        self.pump()
        self.abrir_o_draw()
        messages = []
        self.editor.show_message = messages.append
        self.assertEqual(self.editor.save_changes(mark_verified=True), 1)
        self.assertEqual(self.editor.state.rows, [])
        self.assertFalse(self.editor.current["id"])
        self.assertEqual(messages, [])

    def test_a_translation_without_twins_asks_nothing(self):
        """A pergunta so aparece quando ha consequencia: um dialogo por
        verificacao viraria ruido e seria clicado no automatico."""
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "Good move.", "Bom lance.", "pt", "en")
        conn.commit()
        conn.close()
        self.editor.reload_rows()
        self.pump()

        for indice, linha in enumerate(self.editor.state.rows):
            if linha[1] == "Good move.":
                self.editor.select_index(indice)
                self.pump()
                break
        self.dialogs.calls.clear()

        self.click(self.button("Marcar como verificada"))

        self.assertEqual([k for k, _t, _m in self.dialogs.calls if k == "askyesno"], [])
        self.assertEqual(self.estados()["Good move."], 1)


class AddToGlossaryPopupTests(EditorWindowTestCase):
    """O popup "Adicionar ao glossario" (ROADMAP 17.10).

    Abria em tela cheia para tres campos e fechava sem validar nem avisar: os
    tres desfechos — gravou, campo vazio, gravacao falhou — terminavam na MESMA
    coisa, a janela fechada. Sem regra nenhuma no glossario e sem uma palavra na
    tela, o usuario tinha todo motivo para achar que gravou.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "The rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]
        self.editor.select_index(0)
        self.pump()

    def abrir_popup(self):
        antes = set(self.editor.win.winfo_children())
        self.editor.add_gloss_popup()
        self.pump()
        novos = [
            w
            for w in self.editor.win.winfo_children()
            if isinstance(w, tk.Toplevel) and w not in antes
        ]
        self.assertTrue(novos, "o popup nao abriu")
        self.pop = novos[-1]
        self.addCleanup(self._fechar_popup)
        return self.pop

    def _fechar_popup(self):
        try:
            if self.pop.winfo_exists():
                self.pop.destroy()
        except tk.TclError:
            pass

    def widgets_do_popup(self, kind):
        def desce(widget):
            yield widget
            for filho in widget.winfo_children():
                yield from desce(filho)

        return [w for w in desce(self.pop) if isinstance(w, kind)]

    def botao_adicionar(self):
        for widget in self.widgets_do_popup(edit_window.ctk.CTkButton):
            if (widget.cget("text") or "").strip() == "Adicionar":
                return widget
        self.fail("o botao Adicionar nao esta no popup")

    def entradas(self):
        return self.widgets_do_popup(edit_window.ctk.CTkEntry)

    def regras(self):
        return load_glossary_entry_details(
            glossario._default_substitutions_path(), prefer_db=False
        )

    def test_catalog_change_while_popup_is_open_requires_review_and_retry(self):
        from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft
        self.abrir_popup()
        self.entradas()[0].insert(0, "rook")
        self.entradas()[1].insert(0, "torre")
        catalog = GlossaryCatalog(edit_window.glossary_catalog_path(), glossario._default_substitutions_path())
        catalog.add(GlossaryEntryDraft("queen", "dama"), catalog.list_entries().catalog_revision)
        self.botao_adicionar().invoke()
        self.assertTrue(self.pop.winfo_exists())
        self.assertEqual([entry.original_text for entry in catalog.list_entries().entries], ["queen"])
        self.assertTrue(self.dialogs.messages("warning"))
        self.botao_adicionar().invoke()
        self.assertEqual([entry.original_text for entry in catalog.list_entries().entries], ["queen", "rook"])
        self.assertFalse(self.pop.winfo_exists())

    def test_popup_inherits_default_scope_captured_before_migration(self):
        Path(glossario._default_substitutions_path()).write_text(
            "escopo = 'pt'\nsubstituicoes = []\n", encoding="utf-8"
        )
        self.abrir_popup()
        self.entradas()[0].insert(0, "rook")
        self.entradas()[1].insert(0, "torre")
        self.botao_adicionar().invoke()
        self.assertEqual(self.regras(), [("rook", "torre", "suggestion", 0, "pt")])

    def test_an_empty_original_warns_and_keeps_the_window_open(self):
        self.abrir_popup()
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(len(self.dialogs.messages("warning")), 1)
        # A mensagem tem de ser a do campo QUE FALTA. Sem exigir isso, o teste
        # passava tambem com a validacao do original removida: com os dois campos
        # vazios, a validacao da substituicao dispara e produz um aviso, uma
        # janela aberta e nenhuma regra gravada — indistinguivel do certo.
        self.assertIn("original", self.dialogs.messages("warning")[0])
        self.assertTrue(self.pop.winfo_exists(), "a janela nao pode fechar sem gravar")
        self.assertEqual(self.regras(), [])

    def test_an_empty_original_is_refused_even_with_a_replacement(self):
        """Um original vazio com substituicao preenchida so pode cair na
        validacao do original — nao ha outra que o pegue."""
        self.abrir_popup()
        self.entradas()[1].insert(0, "torre")
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(len(self.dialogs.messages("warning")), 1)
        self.assertIn("original", self.dialogs.messages("warning")[0])
        self.assertEqual(self.regras(), [])

    def test_an_empty_original_is_refused_in_a_cleanup_rule_too(self):
        """A regra de limpeza dispensa a substituicao, e nao o original: sem
        padrao nao ha o que casar, e a entrada seria lixo no arquivo."""
        self.abrir_popup()
        for widget in self.widgets_do_popup(edit_window.ctk.CTkSegmentedButton):
            widget.set("Limpeza")
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(len(self.dialogs.messages("warning")), 1)
        self.assertIn("original", self.dialogs.messages("warning")[0])
        self.assertEqual(self.regras(), [])

    def test_a_suggestion_without_a_replacement_warns(self):
        self.abrir_popup()
        self.entradas()[0].insert(0, "rook")
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(len(self.dialogs.messages("warning")), 1)
        self.assertIn("substituição", self.dialogs.messages("warning")[0])
        self.assertEqual(self.regras(), [])

    def test_a_complete_rule_is_written_and_the_window_closes(self):
        self.abrir_popup()
        self.entradas()[0].insert(0, "rook")
        self.entradas()[1].insert(0, "torre")
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(self.dialogs.messages("warning"), [])
        self.assertFalse(self.pop.winfo_exists(), "gravou: a janela devia fechar")
        self.assertEqual([orig for orig, *_r in self.regras()], ["rook"])

    def test_a_cleanup_rule_may_have_an_empty_replacement(self):
        """Elas existem justamente para remover o trecho (garantia S14)."""
        self.abrir_popup()
        self.entradas()[0].insert(0, "lixo de conversao")
        for widget in self.widgets_do_popup(edit_window.ctk.CTkSegmentedButton):
            widget.set("Limpeza")
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(self.dialogs.messages("warning"), [])
        self.assertEqual(
            [(orig, new) for orig, new, *_r in self.regras()],
            [("lixo de conversao", "")],
        )

    def test_a_write_failure_says_so_instead_of_closing(self):
        """Falha = janela fechada = usuario acha que gravou."""
        self.abrir_popup()
        self.entradas()[0].insert(0, "rook")
        self.entradas()[1].insert(0, "torre")
        catalog_path = Path(edit_window.glossary_catalog_path())
        catalog_path.unlink()
        self.dialogs.calls.clear()

        self.botao_adicionar().invoke()
        self.pump()

        self.assertEqual(len(self.dialogs.messages("error")), 1)
        self.assertTrue(self.pop.winfo_exists())

    def test_it_does_not_open_maximized(self):
        """Tres campos e um botao. Maximizado, o formulario ficava num canto de
        uma janela do tamanho da tela, cobrindo o editor — e o texto que o
        usuario acabou de selecionar para copiar dali."""
        chamadas = []
        original = edit_window.bring_window_to_front
        edit_window.bring_window_to_front = (
            lambda win, parent=None, maximize=False: chamadas.append(maximize)
        )
        self.addCleanup(setattr, edit_window, "bring_window_to_front", original)

        self.editor.add_gloss_popup()
        self.pump()
        self.pop = [
            w for w in self.editor.win.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]
        self.addCleanup(self._fechar_popup)

        self.assertEqual(chamadas, [False])


class HistoryWindowStaysOutOfTheWayTests(EditorWindowTestCase):
    """A janela de historico e modeless PARA QUE a lista continue clicavel.

    Ela abria maximizada, cobrindo exatamente a lista que a garantia R3 existe
    para manter acessivel: maximizar anulava na tela o que o `transient` sem
    `grab_set` garante no codigo (ROADMAP 17.10).
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "The rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]
        self.editor.select_index(0)
        self.pump()

    def test_it_does_not_open_maximized(self):
        chamadas = []
        original = history_window.bring_window_to_front
        history_window.bring_window_to_front = (
            lambda win, parent=None, maximize=False: chamadas.append(maximize)
        )
        self.addCleanup(
            setattr, history_window, "bring_window_to_front", original
        )

        janela = history_window.HistoryWindow(
            self.editor, self.editor.current["id"], "The rook"
        )
        self.pump()
        self.addCleanup(janela.win.destroy)

        self.assertEqual(chamadas, [False])


# ===========================================================================
# Secao 18 — o filtro por arquivo e a ordem de leitura, na janela
# ===========================================================================


class FileFilterLabelTests(unittest.TestCase):
    """Os rotulos do menu de arquivos. Funcao pura, sem display."""

    def test_the_label_is_the_file_name(self):
        rotulos = edit_window.occurrence_file_labels(
            [os.path.join("C:", "livro", "cap01.pgn")]
        )
        self.assertEqual(list(rotulos), ["cap01.pgn"])

    def test_two_files_with_the_same_name_gain_the_folder(self):
        """Sem isto, duas obras apareceriam no menu com o mesmo texto e escolher
        uma seria sorteio."""
        a = os.path.join("C:", "Livro A", "cap01.pgn")
        b = os.path.join("C:", "Livro B", "cap01.pgn")

        rotulos = edit_window.occurrence_file_labels([a, b])

        self.assertEqual(len(rotulos), 2)
        self.assertEqual(sorted(rotulos.values()), sorted([a, b]))
        self.assertIn("Livro A/cap01.pgn", rotulos)

    def test_the_same_folder_name_in_two_trees_falls_back_to_the_path(self):
        """A pasta imediata tambem pode repetir. O caminho inteiro e feio e e a
        unica coisa que sempre distingue."""
        a = os.path.join("C:", "x", "livro", "cap01.pgn")
        b = os.path.join("C:", "y", "livro", "cap01.pgn")

        rotulos = edit_window.occurrence_file_labels([a, b])

        self.assertEqual(len(rotulos), 2)
        self.assertEqual(sorted(rotulos.values()), sorted([a, b]))

    def test_the_order_of_the_menu_follows_the_bank(self):
        """O banco devolve por nome de arquivo, que e como capitulo se ordena."""
        caminhos = [f"/livro/cap0{i}.pgn" for i in (1, 2, 3)]
        self.assertEqual(
            list(edit_window.occurrence_file_labels(caminhos)),
            ["cap01.pgn", "cap02.pgn", "cap03.pgn"],
        )


class OccurrenceContextLabelTests(unittest.TestCase):
    """O rodape que diz de onde o original aberto veio."""

    def test_no_occurrence_says_nothing(self):
        """As linhas gravadas antes desta versao nao tem procedencia, e um rotulo
        fixo apareceria em 201.607 delas sem informar nada."""
        self.assertEqual(edit_window.format_occurrence_context([], 0), "")

    def test_the_file_the_game_and_the_move_are_named(self):
        texto = edit_window.format_occurrence_context(
            [(os.path.join("C:", "livro", "cap07.pgn"), 3, 41, 24)], 1
        )

        self.assertIn("cap07.pgn", texto)
        self.assertIn("partida 3", texto)
        self.assertIn("lance 24", texto)

    def test_the_comment_index_gives_way_to_the_move(self):
        """Um localizador por posicao. O lance e o que um leitor de xadrez usa; o
        indice do comentario e a ordem da extracao, que ninguem ve. Levar os dois
        somava ~90 px a uma linha que ja estourava a faixa."""
        texto = edit_window.format_occurrence_context(
            [(os.path.join("C:", "livro", "cap07.pgn"), 3, 41, 24)], 1
        )

        self.assertNotIn("comentário", texto)

    def test_without_a_move_the_comment_index_is_the_locator(self):
        """Um comentario antes do primeiro lance nao tem lance — e "lance 0" seria
        uma medicao que ninguem fez. Sem o lance, o indice e o que resta para achar
        a linha na obra."""
        texto = edit_window.format_occurrence_context(
            [(os.path.join("C:", "livro", "cap07.pgn"), 1, 2, None)], 1
        )

        self.assertNotIn("lance", texto)
        self.assertIn("comentário 2", texto)

    def test_the_reused_translation_says_in_how_many_positions(self):
        """A informacao que muda o que o revisor faz: editar aqui muda as doze."""
        texto = edit_window.format_occurrence_context([("/livro/cap01.pgn", 1, 1, 1)], 12)

        self.assertIn("e mais 11 posições (a mesma tradução)", texto)

    def test_a_single_extra_position_is_singular(self):
        texto = edit_window.format_occurrence_context([("/livro/cap01.pgn", 1, 1, 1)], 2)
        self.assertIn("e mais 1 posição (a mesma tradução)", texto)

    def test_a_single_position_does_not_claim_reuse(self):
        texto = edit_window.format_occurrence_context([("/l/cap01.pgn", 1, 1, 1)], 1)
        self.assertNotIn("a mesma tradução", texto)
        self.assertNotIn("e mais", texto)

    def test_only_one_position_is_spelled_out(self):
        """O rodape divide a linha com o rotulo "Original:". Com duas posicoes por
        extenso, o texto passava da linha e o Tk cortava o COMECO dele — o nome do
        arquivo, que e a parte que responde a pergunta. Encontrado numa captura de
        tela do app, e nao por teste nenhum."""
        self.assertEqual(edit_window.OCCURRENCE_PREVIEW_LIMIT, 1)


class EditorFileFilterTests(EditorWindowTestCase):
    """O filtro por arquivo e a ordem de leitura da obra, na janela de verdade."""

    module = edit_window

    def setUp(self):
        super().setUp()
        self.arquivo = str(Path(self.base) / "cap01.pgn")
        self.outro = str(Path(self.base) / "cap02.pgn")

        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Inseridos fora da ordem de leitura, que e o que acontece de verdade: a
        # ordem de insercao e a ordem em que a API respondeu.
        for texto in ("C terceiro", "A primeiro", "B segundo", "sem arquivo"):
            save_translation(cur, texto, f"T {texto}", "pt", "en")
        conn.commit()
        ids = resolve_comment_ids(
            cur, "pt", ["A primeiro", "B segundo", "C terceiro"], "en"
        )
        record_occurrences(
            cur,
            self.arquivo,
            [
                (1, 1, 1, "A primeiro"),
                (2, 1, 3, "B segundo"),
                (3, 2, 12, "C terceiro"),
            ],
            ids,
        )
        record_occurrences(
            cur, self.outro, [(1, 1, 1, "C terceiro")], ids
        )
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]

    def rotulo_de(self, caminho):
        for rotulo, valor in self.editor.file_options.items():
            if valor == caminho:
                return rotulo
        self.fail(f"{caminho} nao esta no menu: {list(self.editor.file_options)}")

    def usar_arquivo(self, caminho):
        self.editor.file_menu.set(self.rotulo_de(caminho))
        self.editor.change_file_filter()
        self.pump()

    def originais(self):
        return [linha[1] for linha in self.editor.state.rows]

    # ------------------------------------------------------------- o menu

    def test_the_menu_lists_the_files_of_the_pair(self):
        self.assertEqual(
            self.editor.file_menu.cget("values"),
            [edit_window.FILE_FILTER_ALL, "cap01.pgn", "cap02.pgn"],
        )

    def test_it_opens_showing_every_file(self):
        """O filtro nao pode comecar escondendo o acervo: as linhas sem
        procedencia — as 201.607 do banco real — so aparecem em "Todos"."""
        self.assertEqual(self.editor.file_menu.get(), edit_window.FILE_FILTER_ALL)
        self.assertIsNone(self.editor.selected_source_file())
        self.assertIn("sem arquivo", self.originais())

    # ------------------------------------------- filtro e ordem de leitura

    def test_choosing_a_file_shows_the_work_in_reading_order(self):
        """O item inteiro da secao 18: `ORDER BY id` nao e ordem de leitura."""
        self.assertEqual(
            self.originais(),
            ["C terceiro", "A primeiro", "B segundo", "sem arquivo"],
        )

        self.usar_arquivo(self.arquivo)

        self.assertEqual(
            self.originais(), ["A primeiro", "B segundo", "C terceiro"]
        )

    def test_the_other_book_is_left_out(self):
        self.usar_arquivo(self.outro)
        self.assertEqual(self.originais(), ["C terceiro"])

    def test_the_counts_follow_the_file(self):
        self.usar_arquivo(self.outro)
        self.assertEqual(self.editor.state.total_rows, 1)
        self.assertIn("Todas: 1", self.editor.counts_label.cget("text"))

    def test_the_label_announces_the_reading_order(self):
        """Uma lista que reordena sem dizer nada parece embaralhada."""
        self.assertNotIn("ordem de leitura", self.editor.page_label.cget("text"))

        self.usar_arquivo(self.arquivo)

        self.assertIn("ordem de leitura", self.editor.page_label.cget("text"))

    def test_going_back_to_every_file_restores_the_id_order(self):
        self.usar_arquivo(self.arquivo)
        self.editor.file_menu.set(edit_window.FILE_FILTER_ALL)
        self.editor.change_file_filter()
        self.pump()

        self.assertEqual(self.editor.selected_order(), edit_window.ORDER_BY_ID)
        self.assertEqual(
            self.originais(),
            ["C terceiro", "A primeiro", "B segundo", "sem arquivo"],
        )

    # ------------------------------------------------- navegar dentro dela

    def test_go_to_id_lands_on_the_right_row_in_reading_order(self):
        """A classe de defeito da garantia R10, pelo lado da ordem.

        "C terceiro" e o primeiro id do banco e o ULTIMO da obra: com o offset
        contado por id, a janela iria para a posicao 0 e selecionaria "A
        primeiro" — sem erro nenhum na tela.
        """
        self.usar_arquivo(self.arquivo)
        conn = initialize_database(self.db_path)
        alvo = conn.execute(
            "SELECT id FROM comments WHERE original_comment = 'C terceiro'"
        ).fetchone()[0]
        conn.close()

        self.editor.go_id_text.set(str(alvo))
        self.editor.go_to_id()
        self.pump()

        self.assertEqual(self.editor.current["orig"], "C terceiro")
        self.assertEqual(self.editor.state.selected_index, 2)

    def test_an_id_outside_the_file_is_refused(self):
        """O mesmo criterio do filtro de origem (R10): fora do filtro, a resposta
        e "nao encontrado", e nao uma linha qualquer."""
        self.usar_arquivo(self.outro)

        conn = initialize_database(self.db_path)
        alvo = conn.execute(
            "SELECT id FROM comments WHERE original_comment = 'sem arquivo'"
        ).fetchone()[0]
        conn.close()

        self.editor.go_id_text.set(str(alvo))
        self.editor.go_to_id()
        self.pump()

        self.assertIn("não encontrado", self.editor.msg_label.cget("text"))
        self.assertEqual(self.editor.current["orig"], "C terceiro")

    def test_the_next_warning_stays_inside_the_file(self):
        """F7 varre a lista FILTRADA. Sem o arquivo na consulta, ele varreria as
        primeiras N linhas da tabela inteira usando o total da obra como limite."""
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Traducao igual ao original => aviso garantido, e so no arquivo de fora.
        save_translation(cur, "la torre la torre", "la torre la torre", "pt", "en")
        conn.commit()
        conn.close()

        self.usar_arquivo(self.arquivo)
        self.editor.go_to_next_quality_warning()
        self.pump()

        self.assertIn("Nenhum aviso QA", self.editor.msg_label.cget("text"))
        self.assertIn(self.editor.current["orig"], self.originais())

    # ------------------------------------------------------ o que a tela diz

    def test_the_footer_says_where_the_open_original_was_read(self):
        self.usar_arquivo(self.arquivo)
        self.editor.select_index(2)
        self.pump()

        texto = self.editor.origin_label.cget("text")
        self.assertIn("cap01.pgn", texto)
        self.assertIn("partida 2", texto)
        self.assertIn("lance 12", texto)

    def test_the_footer_prefers_the_file_being_read(self):
        """"C terceiro" esta nos dois capitulos. Lendo o cap02, o rodape mostra a
        posicao NELE — a do cap01 e verdade e responde outra pergunta.

        Uma posicao cabe no rodape (a outra vira contagem), entao aqui a afirmacao
        e exclusiva: o cap01 nao pode aparecer. Enquanto o rodape mostrava duas,
        "cap02 aparece no texto" valia com e sem a preferencia — foi o que a
        mutacao mostrou.
        """
        self.usar_arquivo(self.outro)
        self.editor.select_index(0)
        self.pump()

        texto = self.editor.origin_label.cget("text")
        self.assertIn("cap02.pgn", texto)
        self.assertNotIn("cap01.pgn", texto)
        self.assertIn("e mais 1 posição", texto)

    def test_a_row_without_provenance_leaves_the_footer_empty(self):
        indice = self.originais().index("sem arquivo")
        self.editor.select_index(indice)
        self.pump()

        self.assertEqual(self.editor.origin_label.cget("text"), "")

    def test_without_provenance_the_line_leaves_the_grid(self):
        """Um rotulo vazio ainda ocupa uma linha, e as linhas sem procedencia sao a
        maioria de um banco antigo: seria altura roubada do comentario em 201.607
        delas para nao dizer nada."""
        self.usar_arquivo(self.arquivo)
        self.editor.select_index(0)
        self.pump()
        self.assertEqual(self.editor.origin_label.winfo_manager(), "grid")

        self.editor.file_menu.set(edit_window.FILE_FILTER_ALL)
        self.editor.change_file_filter()
        indice = self.originais().index("sem arquivo")
        self.editor.select_index(indice)
        self.pump()

        self.assertEqual(self.editor.origin_label.winfo_manager(), "")

    def test_the_footer_is_cleared_when_no_row_is_open(self):
        """A procedencia da linha anterior, sem linha aberta, e uma afirmacao
        sobre o vazio — o mesmo criterio do par de idiomas."""
        self.usar_arquivo(self.arquivo)
        self.editor.select_index(0)
        self.pump()
        self.assertNotEqual(self.editor.origin_label.cget("text"), "")

        self.editor.clear_current()
        self.pump()

        self.assertEqual(self.editor.origin_label.cget("text"), "")

    # --------------------------------------------------- a escolha lembrada

    def test_the_chosen_file_is_remembered_by_path(self):
        """Revisar um livro leva dias; reabrir no capitulo em que se estava e o
        ponto. Guardado pelo CAMINHO porque o rotulo depende de quais outros
        arquivos existem hoje."""
        self.usar_arquivo(self.arquivo)

        gravado = settings.load_settings()["editor"]["file_filter"]

        self.assertEqual(gravado, self.arquivo)

    def test_a_remembered_file_that_no_longer_exists_falls_back_to_all(self):
        """Uma lista vazia sem explicacao e o pior desfecho de um filtro
        lembrado."""
        self.editor.refresh_file_filter(restore=str(Path(self.base) / "sumiu.pgn"))
        self.pump()

        self.assertEqual(self.editor.file_menu.get(), edit_window.FILE_FILTER_ALL)
        self.assertIsNone(self.editor.selected_source_file())

    def test_changing_the_pair_rebuilds_the_file_list(self):
        """Um par sem execucao nenhuma nao tem obra, e manter os arquivos do par
        anterior daria um filtro que devolve zero linhas sempre."""
        self.usar_arquivo(self.arquivo)

        self.editor.target_menu.set("Inglês")
        self.editor.change_language_filter()
        self.pump()

        self.assertEqual(
            self.editor.file_menu.cget("values"), [edit_window.FILE_FILTER_ALL]
        )
        self.assertIsNone(self.editor.selected_source_file())

    def test_the_source_filter_narrows_the_file_list(self):
        """O menu de arquivos e do PAR: um arquivo do espanhol no menu do ingles
        seria um filtro que nao devolve linha nenhuma."""
        self.editor.source_menu.set("Espanhol")
        self.editor.change_language_filter()
        self.pump()

        self.assertEqual(
            self.editor.file_menu.cget("values"), [edit_window.FILE_FILTER_ALL]
        )

    # ------------------------------------------------- todos os filtros juntos

    def test_every_list_query_gets_the_same_filters(self):
        """A garantia R10 nasceu de duas consultas que recebiam um filtro a menos.

        Este teste olha o CONTRATO em vez de um sintoma: o que a janela manda para
        o banco sai de um lugar so, e o filtro por arquivo entra nele — senao a
        proxima consulta acrescentada volta a esquecer.
        """
        self.usar_arquivo(self.arquivo)

        filtros = self.editor.list_filters()
        consulta = self.editor.list_query_args()

        self.assertEqual(filtros["source_file"], self.arquivo)
        self.assertEqual(consulta["order"], edit_window.ORDER_BY_OCCURRENCE)
        self.assertEqual(
            set(consulta) - set(filtros), {"order"}
        )


# ===========================================================================
# Secao 19 — o fluxo do tradutor profissional, na janela
# ===========================================================================


class RowLabelTests(unittest.TestCase):
    """O rotulo da linha da lista (ROADMAP 19, item 4). Funcao pura."""

    def linha(self, verified=0, origem="en", aviso=0):
        return (7, "the rook", "a torre", verified, "", "", "", origem, "pt", aviso)

    def test_the_qa_marker_appears_only_with_a_warning(self):
        """Sem o marcador, achar as linhas com aviso exigia trocar o filtro para
        "Avisos QA" — e ai a lista deixava de mostrar o resto da obra."""
        self.assertIn("QA", edit_window.row_label(self.linha(aviso=1)))
        self.assertNotIn("QA", edit_window.row_label(self.linha(aviso=0)))

    def test_the_marker_comes_from_the_column_and_not_from_the_text(self):
        """A mesma resposta que o filtro usa (garantia R6). Aqui a traducao e
        identica ao original — que geraria aviso se o rotulo reavaliasse o texto — e
        a coluna diz zero: quem manda e a coluna."""
        linha = (7, "igual", "igual", 0, "", "", "", "en", "pt", 0)

        self.assertNotIn("QA", edit_window.row_label(linha))

    def test_the_source_language_is_named(self):
        """Em "Origem: Todos" nao havia como saber de que lingua a linha veio sem
        carrega-la."""
        self.assertIn("Inglês", edit_window.row_label(self.linha(origem="en")))
        self.assertIn("Espanhol", edit_window.row_label(self.linha(origem="es")))

    def test_a_row_without_the_new_fields_still_renders(self):
        """As tuplas de sete campos existem nos testes e no historico da janela: elas
        nao ganham marcador nem idioma, em vez de ganharem "sem aviso"."""
        curta = (7, "the rook", "a torre", 1, "", "", "")

        rotulo = edit_window.row_label(curta)

        self.assertIn("#7", rotulo)
        self.assertNotIn("QA", rotulo)

    def test_the_status_and_the_id_survive_the_new_fields(self):
        rotulo = edit_window.row_label(self.linha(verified=1, aviso=1))

        self.assertTrue(rotulo.startswith("OK  #7"))


class EditorShortcutTests(EditorWindowTestCase):
    """`Ctrl+F` no texto e `Ctrl+L` na lista (ROADMAP 19, item 2)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "The rook is strong", "A torre e forte", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]

    def focados(self):
        """Quais campos receberam `focus_set`, interceptando a chamada.

        `focus_get()` nao serve aqui: a janela da suite nao e mapeada (o `root` fica
        `withdraw`n para nada piscar na tela), e o Tk nao entrega foco a janela nao
        visivel — ele devolve `None` para os dois casos, certo e errado. Interceptar
        a chamada e a mesma decisao que a suite ja tomou para a geometria (SPEC,
        secao 9, nota de 17.11): confere-se a decisao no codigo, nao o efeito do
        gerenciador de janelas.
        """
        chamados = []
        for nome, campo in (
            ("texto", self.editor.editor_find_entry),
            ("lista", self.editor.search_entry),
        ):
            original = campo.focus_set
            campo.focus_set = (
                lambda n=nome, o=original: (chamados.append(n), o())[0]
            )
            self.addCleanup(setattr, campo, "focus_set", original)
        return chamados

    def test_control_f_focuses_the_search_inside_the_text(self):
        """Caindo no campo da lista, `Ctrl+F` fazia a coisa mais destrutiva
        possivel: a busca da lista TROCA a pagina, e o revisor perdia o lugar."""
        chamados = self.focados()

        self.editor.focus_editor_find()

        self.assertEqual(chamados, ["texto"])

    def test_control_l_focuses_the_search_of_the_list(self):
        chamados = self.focados()

        self.editor.focus_search()

        self.assertEqual(chamados, ["lista"])

    def test_both_shortcuts_are_bound_to_the_right_method(self):
        """O que o teste acima nao pega: os dois metodos existem e funcionam, e a
        LIGACAO pode ter ficado trocada."""
        self.assertIn("focus_editor_find", self.editor.win.bind("<Control-f>"))
        self.assertIn("focus_search", self.editor.win.bind("<Control-l>"))


class EditorBackStackTests(EditorWindowTestCase):
    """Voltar de onde a busca tirou o revisor (ROADMAP 19, item 3)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for i in range(6):
            save_translation(cur, f"comentario {i} rook", f"traducao {i} torre", "pt", "en")
        save_translation(cur, "outpost eterno", "casa avancada", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]

    def buscar(self, texto):
        self.editor.search_text.set(texto)
        self.editor.apply_search()
        self.pump()

    def test_searching_and_going_back_restores_the_line_and_the_search(self):
        """O caso do item: usar a busca como concordancia descartava a pagina em que
        se estava. Guardar so o id nao bastaria — o id de antes nao esta no resultado
        da busca nova, entao os FILTROS voltam junto."""
        self.editor.select_index(2)
        self.pump()
        original = self.editor.current["orig"]

        self.buscar("outpost")
        self.assertEqual(self.editor.current["orig"], "outpost eterno")

        self.editor.go_back()
        self.pump()

        self.assertEqual(self.editor.current["orig"], original)
        self.assertEqual(self.editor.state.active_search, "")

    def test_walking_to_the_next_line_does_not_stack(self):
        """Um "voltar" que andasse linha por linha nao devolveria nada a quem revisa
        um livro: a pilha e dos SALTOS."""
        self.editor.select_index(0)
        self.pump()
        self.editor.navigate(1)
        self.editor.navigate(1)
        self.pump()

        self.assertEqual(self.editor.state.history_stack, [])

    def test_going_back_with_nothing_stacked_says_so(self):
        self.editor.select_index(0)
        self.pump()

        self.assertFalse(self.editor.go_back())
        self.assertIn("Nada para voltar", self.editor.msg_label.cget("text"))

    def test_the_stack_survives_two_jumps_and_unwinds_in_order(self):
        self.editor.select_index(0)
        self.pump()
        primeiro = self.editor.current["orig"]
        self.buscar("comentario 3")
        segundo = self.editor.current["orig"]
        self.buscar("outpost")

        self.editor.go_back()
        self.pump()
        self.assertEqual(self.editor.current["orig"], segundo)

        self.editor.go_back()
        self.pump()
        self.assertEqual(self.editor.current["orig"], primeiro)

    def test_a_line_that_vanished_does_not_block_the_stack(self):
        """Um retrato que nao da para repor — a linha foi apagada por outra janela —
        nao pode travar o "voltar": o PROXIMO da pilha assume.

        Sao dois retratos de proposito, e o de cima e o morto: com um so, desistir no
        primeiro e continuar dao o mesmo observavel ("Nada para voltar"), e o teste
        passava com as duas producoes — foi o que a mutacao mostrou.
        """
        self.editor.select_index(0)
        self.pump()
        vivo = self.editor.current["orig"]

        self.buscar("comentario 3")
        morto = self.editor.current["id"]
        self.buscar("outpost")

        conn = initialize_database(self.db_path)
        conn.execute("DELETE FROM comments WHERE id = ?", (morto,))
        conn.commit()
        conn.close()

        self.assertTrue(self.editor.go_back())
        self.pump()
        self.assertEqual(self.editor.current["orig"], vivo)

    def test_the_stack_is_capped(self):
        """Uma sessao de revisao dura horas, e cada salto empilha um retrato."""
        self.editor.select_index(0)
        self.pump()
        self.addCleanup(
            setattr, edit_window, "HISTORY_STACK_LIMIT",
            edit_window.HISTORY_STACK_LIMIT,
        )
        edit_window.HISTORY_STACK_LIMIT = 3

        for i in range(6):
            self.buscar(f"comentario {i % 5}")

        self.assertLessEqual(len(self.editor.state.history_stack), 3)


class SideBySideLayoutTests(EditorWindowTestCase):
    """Lado a lado opcional (ROADMAP 19, item 1)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "The rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]

    def test_it_starts_stacked(self):
        """O comportamento de sempre: original acima da traducao."""
        self.assertFalse(self.editor.side_by_side)
        self.assertEqual(str(self.editor.texts_pane.cget("orient")), "vertical")

    def test_the_toggle_changes_the_orientation(self):
        self.editor.toggle_side_by_side()
        self.pump()

        self.assertTrue(self.editor.side_by_side)
        self.assertEqual(str(self.editor.texts_pane.cget("orient")), "horizontal")

    def test_the_text_survives_the_toggle(self):
        """`configure(orient=...)` em vez de reconstruir os paineis: o texto
        digitado, o desfazer e a selecao vivem DENTRO dos widgets."""
        self.editor.select_index(0)
        self.pump()
        self.set_text(self.editor.trans_text, "traducao em andamento")

        self.editor.toggle_side_by_side()
        self.pump()

        self.assertEqual(
            self.text_value(self.editor.trans_text), "traducao em andamento"
        )

    def test_the_choice_is_remembered(self):
        self.editor.toggle_side_by_side()
        self.pump()

        self.assertTrue(settings.load_settings()["editor"]["side_by_side"])

    def test_each_orientation_has_its_own_sash_key(self):
        """O divisor horizontal mede largura e o vertical mede altura: reaproveitar o
        numero de um no outro poria o divisor num lugar sem relacao com o escolhido."""
        vertical = self.editor.texts_sash_key()
        self.editor.toggle_side_by_side()
        horizontal = self.editor.texts_sash_key()

        self.assertNotEqual(vertical, horizontal)
        self.assertEqual((vertical, horizontal), ("texts_sash_y", "texts_sash_x"))

    def test_the_saved_sash_uses_the_axis_of_the_active_orientation(self):
        """`sash_coord` devolve o par, e o outro valor e sempre 1: gravar sempre o x
        deixaria o divisor vertical com a posicao inutil."""
        chaves = [
            item for item in self._sashes_gravados() if item[0].startswith("texts_")
        ]
        self.assertEqual(len(chaves), 1)
        self.assertEqual(chaves[0][3], 1, "vertical grava no eixo y")

        self.editor.toggle_side_by_side()
        chaves = [
            item for item in self._sashes_gravados() if item[0].startswith("texts_")
        ]
        self.assertEqual(chaves[0][3], 0, "horizontal grava no eixo x")

    def _sashes_gravados(self):
        """Os `sashes` que a janela passa para `save_window_section`."""
        capturado = {}
        original = edit_window.save_window_section

        def espiao(local_settings, section, values, window=None, sashes=()):
            capturado["sashes"] = sashes
            return original(local_settings, section, values, window=window, sashes=sashes)

        edit_window.save_window_section = espiao
        try:
            self.editor.save_editor_settings()
        finally:
            edit_window.save_window_section = original
        return capturado["sashes"]


class BatchSelectionTests(EditorWindowTestCase):
    """Selecao em lote na lista (ROADMAP 19, item 9)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for i in range(4):
            save_translation(cur, f"orig {i}", f"trad {i}", "pt", "en")
        conn.commit()
        self.ids = [r[0] for r in cur.execute("SELECT id FROM comments ORDER BY id")]
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]

    def verificadas(self):
        conn = initialize_database(self.db_path)
        try:
            return [
                r[0] for r in conn.execute(
                    "SELECT id FROM comments WHERE verified = 1 ORDER BY id"
                )
            ]
        finally:
            conn.close()

    def test_nothing_is_selected_at_first_and_the_actions_are_off(self):
        """Um botao "Verificar" clicavel com nada marcado nao tem resposta boa."""
        self.assertEqual(self.editor.state.selected_ids, set())
        self.assertEqual(self.editor.btn_batch_verify.cget("state"), "disabled")
        self.assertIn("nenhuma", self.editor.batch_label.cget("text"))

    def test_toggling_a_row_selects_it_by_id(self):
        self.editor.toggle_row_selection(1)

        self.assertEqual(self.editor.state.selected_ids, {self.ids[1]})
        self.assertEqual(self.editor.btn_batch_verify.cget("state"), "normal")
        self.assertIn("1 selecionada", self.editor.batch_label.cget("text"))

    def test_selecting_the_page_takes_every_row(self):
        self.editor.select_page_rows()

        self.assertEqual(self.editor.state.selected_ids, set(self.ids))

    def test_verifying_the_selection_marks_only_those(self):
        self.editor.toggle_row_selection(0)
        self.editor.toggle_row_selection(2)
        self.dialogs.askyesno_result = True

        self.editor.verify_selected_rows()
        self.pump()

        self.assertEqual(self.verificadas(), [self.ids[0], self.ids[2]])

    def test_verifying_asks_first(self):
        """Marcar 100 linhas de uma vez e irreversivel por clique: a pergunta e a
        unica defesa, e ela diz quantas."""
        self.editor.select_page_rows()
        self.dialogs.askyesno_result = False

        self.editor.verify_selected_rows()
        self.pump()

        self.assertEqual(self.verificadas(), [])
        self.assertTrue(
            any("4 tradução" in m for m in self.dialogs.messages("askyesno")),
            self.dialogs.messages("askyesno"),
        )

    def test_the_confirmation_says_that_equal_translations_are_untouched(self):
        """A propagacao tem confirmacao propria (garantia V1). Encadea-la aqui daria
        100 dialogos, ou — pior — nenhum."""
        self.editor.toggle_row_selection(0)
        self.dialogs.askyesno_result = False
        self.editor.verify_selected_rows()

        self.assertTrue(
            any("NÃO" in m for m in self.dialogs.messages("askyesno")),
            self.dialogs.messages("askyesno"),
        )

    def test_the_selection_is_cleared_after_verifying(self):
        self.editor.toggle_row_selection(0)
        self.dialogs.askyesno_result = True

        self.editor.verify_selected_rows()
        self.pump()

        self.assertEqual(self.editor.state.selected_ids, set())

    def test_changing_the_pair_drops_the_selection(self):
        """Ela e por id, e um id do par anterior nao esta na lista nova: "Verificar"
        marcaria linhas que o revisor nao ve."""
        self.editor.select_page_rows()

        self.editor.target_menu.set("Inglês")
        self.editor.change_language_filter()
        self.pump()

        self.assertEqual(self.editor.state.selected_ids, set())

    def test_exporting_the_selection_writes_only_those_rows(self):
        self.editor.toggle_row_selection(1)
        destino = Path(self.base) / "selecao.csv"
        self.file_dialogs.answer = str(destino)

        self.editor.export_selected_rows()
        self.pump()

        linhas = destino.read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(len(linhas), 2, linhas)
        self.assertTrue(linhas[1].startswith(f"{self.ids[1]},"))


class ReviewStatusEditorTests(EditorWindowTestCase):
    """Rejeitada, em duvida e a nota do revisor, na janela (item 12)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        save_translation(cur, "the bishop", "o bispo", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]
        self.editor.select_index(0)
        self.pump()

    def status_no_banco(self, original):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT review_status, reviewer_note, verified FROM comments"
                " WHERE original_comment = ?",
                (original,),
            ).fetchone()
        finally:
            conn.close()

    def test_rejecting_saves_the_status_and_the_note_together(self):
        """Na tela e um gesto so: quem rejeita escreve por que."""
        self.editor.reviewer_note_text.set("termo inventado")

        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()

        self.assertEqual(
            self.status_no_banco("the rook"), ("rejected", "termo inventado", 0)
        )

    def test_the_note_of_the_open_line_is_loaded(self):
        self.editor.reviewer_note_text.set("ver com o autor")
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.pump()

        self.editor.select_index(1)
        self.pump()
        self.assertEqual(self.editor.reviewer_note_text.get(), "")

        self.editor.select_index(0)
        self.pump()
        self.assertEqual(self.editor.reviewer_note_text.get(), "ver com o autor")

    def test_clearing_the_current_line_clears_the_note(self):
        """Deixada na tela, o proximo "Rejeitar" gravaria a nota na linha errada."""
        self.editor.reviewer_note_text.set("nota da linha 1")
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.pump()

        self.editor.clear_current()
        self.pump()

        self.assertEqual(self.editor.reviewer_note_text.get(), "")

    def test_the_filter_shows_only_the_rejected_ones(self):
        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()

        self.editor.status_segment.set("Rejeitadas")
        self.editor.toggle_filter()
        self.pump()

        self.assertEqual([l[1] for l in self.editor.state.rows], ["the rook"])

    def test_the_counts_label_names_the_new_states_only_when_they_exist(self):
        """Um "Rejeitadas: 0" fixo no rodape de quem nunca usou o recurso e ruido."""
        self.assertNotIn("Rejeitadas", self.editor.counts_label.cget("text"))

        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()

        self.assertIn("Rejeitadas: 1", self.editor.counts_label.cget("text"))

    def test_verifying_a_doubtful_line_clears_the_status(self):
        """O lockstep visto da janela: uma traducao aceita nao esta "em duvida"."""
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.pump()

        self.editor.save_changes(silent=True, mark_verified=True)
        self.pump()

        status, _nota, verified = self.status_no_banco("the rook")
        self.assertEqual((status, verified), ("", 1))

    def test_the_status_filter_labels_and_the_codes_agree(self):
        """A lista de rotulos do botao segmentado e a traducao para o banco vivem no
        MESMO dicionario: eram dois lugares, e acrescentar um filtro exigia mexer nos
        dois — esquecer um dava um botao que nao filtra nada."""
        self.assertEqual(
            list(self.editor.status_segment.cget("values")),
            list(edit_window.STATUS_FILTER_LABELS),
        )
        for rotulo, codigo in edit_window.STATUS_FILTER_LABELS.items():
            self.editor.status_segment.set(rotulo)
            self.assertEqual(self.editor.selected_status_filter(), codigo, rotulo)

    def test_the_two_status_rows_are_one_choice(self):
        """O filtro sao duas fileiras, mas uma escolha so: clicar numa fileira
        apaga a marca da outra, e o clique — so ele — refaz a lista.

        Parte de uma escolha na PRIMEIRA fileira e clica na segunda, que e o
        caso em que duas marcas ficariam acesas se as fileiras nao se falassem.
        """
        filtro = self.editor.status_segment
        primeira, segunda = filtro.segments
        recargas = []
        original = self.editor.toggle_filter
        self.editor.toggle_filter = lambda: recargas.append(filtro.get()) or original()
        self.addCleanup(setattr, self.editor, "toggle_filter", original)

        filtro.set("Pendentes")
        self.assertEqual(recargas, [], "set nao e clique")
        self.assertEqual((primeira.get(), segunda.get()), ("Pendentes", ""))

        segunda._buttons_dict["Verificadas"].invoke()
        self.pump()
        self.assertEqual(recargas, ["Verificadas"])
        self.assertEqual(filtro.get(), "Verificadas")
        self.assertEqual((primeira.get(), segunda.get()), ("", "Verificadas"))
        self.assertEqual(self.editor.selected_status_filter(), "verified")

        primeira._buttons_dict["Todas"].invoke()
        self.pump()
        self.assertEqual(recargas, ["Verificadas", "Todas"])
        self.assertEqual((primeira.get(), segunda.get()), ("Todas", ""))


class DraftOffThreadTests(EditorWindowTestCase):
    """O rascunho grava fora da thread da interface (ROADMAP 19, item 10)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        ][-1]
        self.editor.select_index(0)
        self.pump()

    def test_the_disk_write_happens_off_the_tk_thread(self):
        """Cada gravacao rele o JSON inteiro, serializa e troca o arquivo de nome. Na
        thread do Tk, isso e um engasgo na digitacao em disco lento."""
        threads = []
        original = edit_window.update_settings

        def espiao(mutator, path=None):
            threads.append(threading.current_thread())
            return original(mutator, path)

        edit_window.update_settings = espiao
        self.addCleanup(setattr, edit_window, "update_settings", original)

        self.set_text(self.editor.trans_text, "rascunho novo")
        self.editor.persist_current_draft()
        for _ in range(50):
            if threads:
                break
            time.sleep(0.02)

        self.assertTrue(threads, "a gravacao nao aconteceu")
        self.assertNotIn(
            threading.main_thread(), threads, "gravou na thread do Tk"
        )

    def test_the_draft_reaches_the_disk(self):
        self.set_text(self.editor.trans_text, "rascunho que precisa sobreviver")
        self.editor.persist_current_draft()

        for _ in range(100):
            rascunhos = settings.load_settings().get("editor_drafts") or {}
            if rascunhos:
                break
            time.sleep(0.02)

        self.assertTrue(rascunhos, "o rascunho nao chegou ao disco")
        self.assertIn(
            "rascunho que precisa sobreviver",
            [d["text"] for d in rascunhos.values()],
        )

    def test_the_debounce_is_long_enough_to_be_worth_it(self):
        """Eram 700 ms: quem digita uma frase para varias vezes por mais que isso — e
        cada parada custava uma releitura e uma regravacao do JSON inteiro."""
        self.assertGreaterEqual(edit_window.DRAFT_SAVE_DELAY_MS, 2000)


class ListSwitchSavesTheOpenEditTests(EditorWindowTestCase):
    """Garantia F12: toda troca de lista grava a edicao aberta antes de recarregar.

    Oito caminhos ja gravavam (`navigate`, `change_page`, `go_to_page`, `go_to_id`,
    `apply_search`, `change_file_filter`, `change_language_filter`, `go_back`) e
    tres nao: o filtro de status, o "Limpar" da busca e os botoes de status de
    revisao (ROADMAP 22.1).

    O que se perdia nao era so "nao gravou". O recarregamento passa por
    `set_translation_text` -> `set_dirty(False)` -> `cancel_draft_save`, entao o
    texto digitado desde a ultima pausa de 2,5 s sumia do widget, do banco E do
    rascunho — sem uma palavra na tela.

    Por isso cada teste daqui olha o BANCO, e nao o widget: o widget seria
    repovoado pelo recarregamento de qualquer jeito, e afirmar sobre ele passaria
    com a producao consertada e com a quebrada.
    """

    module = edit_window

    ROWS = [
        ("AAA original um", "AAA traducao um"),
        ("BBB original dois", "BBB traducao dois"),
        ("CCC original tres", "CCC traducao tres"),
    ]

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for original, traducao in self.ROWS:
            save_translation(cur, original, traducao, "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.editor.select_index(0)
        self.pump()

    def digitar(self, texto):
        """Digita como o usuario digita: no widget, disparando `<<Modified>>`.

        `set_translation_text` nao serve aqui — ela e o caminho do PROGRAMA e
        decide sozinha o estado de sujeira. O que estes testes protegem e
        exatamente o texto que o usuario acabou de digitar e ainda nao salvou.
        """
        self.editor.trans_text.delete("1.0", tk.END)
        self.editor.trans_text.insert("1.0", texto)
        self.pump()
        self.assertTrue(
            self.editor.state.dirty, "a digitacao nao marcou a edicao como suja"
        )

    def traducao_no_banco(self, original):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT translated_comment FROM comments WHERE original_comment = ?",
                (original,),
            ).fetchone()[0]
        finally:
            conn.close()

    def status_no_banco(self, original):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT review_status, reviewer_note FROM comments"
                " WHERE original_comment = ?",
                (original,),
            ).fetchone()
        finally:
            conn.close()

    def test_switching_the_status_filter_saves_the_open_edit(self):
        self.digitar("TEXTO DIGITADO E NAO SALVO")

        self.editor.status_segment.set("Pendentes")
        self.editor.toggle_filter()
        self.pump()

        self.assertEqual(
            self.traducao_no_banco("AAA original um"), "TEXTO DIGITADO E NAO SALVO"
        )

    def test_clearing_the_search_saves_the_open_edit(self):
        """"Buscar" gravava e "Limpar", o botao ao lado na mesma barra, descartava."""
        self.editor.search_text.set("BBB")
        self.editor.apply_search()
        self.pump()
        self.assertEqual(self.editor.current["orig"], "BBB original dois")

        self.digitar("EDICAO ANTES DE LIMPAR A BUSCA")

        self.editor.clear_search()
        self.pump()

        self.assertEqual(
            self.traducao_no_banco("BBB original dois"), "EDICAO ANTES DE LIMPAR A BUSCA"
        )

    def test_rejecting_saves_the_open_edit(self):
        """Rejeitar e anotar por que e o gesto de quem estava mexendo no texto."""
        self.digitar("EDICAO ANTES DE REJEITAR")
        self.editor.reviewer_note_text.set("conferir com o autor")

        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()

        self.assertEqual(
            self.traducao_no_banco("AAA original um"), "EDICAO ANTES DE REJEITAR"
        )
        self.assertEqual(
            self.status_no_banco("AAA original um"),
            ("rejected", "conferir com o autor"),
        )

    def test_clearing_the_search_with_nothing_searched_does_not_touch_the_database(self):
        """Sem busca ativa o clique nao troca lista nenhuma — e nao pode gravar.

        A saida antecipada vem ANTES da gravacao de proposito: um botao que nao
        fez nada nao pode ter escrito no banco, e uma gravacao aqui carimbaria
        `updated_at` e o historico de uma linha que o usuario nao pediu para
        salvar (garantia R1).
        """
        self.digitar("TEXTO QUE NAO DEVE SER GRAVADO")

        self.editor.clear_search()
        self.pump()

        self.assertEqual(self.traducao_no_banco("AAA original um"), "AAA traducao um")

    def test_rejecting_writes_to_the_line_the_user_was_looking_at(self):
        """O id e a nota sao lidos ANTES da gravacao do texto.

        O cenario e o unico em que os dois divergem: com o filtro "Avisos QA"
        ativo, corrigir o aviso tira a propria linha da lista, e o
        recarregamento de `save_changes` deixa `current` apontando para a
        SEGUINTE (garantia R7). Lendo o id depois, "Rejeitar" carimbaria essa
        outra — e a nota lida seria a dela, ja reposta por `load_item`.

        E o caso que distingue a correcao completa da parcial: so acrescentar
        `save_changes` no comeco passa em todos os outros testes desta classe e
        falha neste.
        """
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Traducao identica ao original: as duas nascem com aviso de qualidade.
        for texto in ("DDD aviso um", "EEE aviso dois"):
            save_translation(cur, texto, texto, "pt", "en")
        conn.commit()
        conn.close()

        self.editor.status_segment.set("Avisos QA")
        self.editor.toggle_filter()
        self.pump()
        self.assertEqual(
            [linha[1] for linha in self.editor.state.rows],
            ["DDD aviso um", "EEE aviso dois"],
        )

        self.editor.select_index(0)
        self.pump()
        self.digitar("traducao boa aqui")
        self.editor.reviewer_note_text.set("conferir com o autor")

        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()

        # A precondicao do cenario: a correcao tirou a linha do filtro, entao o
        # recarregamento de `save_changes` de fato mudou a linha aberta.
        self.assertNotIn(
            "DDD aviso um", [linha[1] for linha in self.editor.state.rows]
        )
        self.assertEqual(
            self.status_no_banco("DDD aviso um"),
            ("rejected", "conferir com o autor"),
        )
        # A vizinha continua pendente e sem nota. Comparada com `or ""` porque
        # uma linha que ninguem tocou tem `reviewer_note` em NULL, e nao em
        # vazio — a mesma normalizacao que `fetch_review_status_by_id` faz. Com o
        # id lido depois da gravacao, e ESTA linha que apareceria como
        # "rejected"/"conferir com o autor".
        status_vizinha, nota_vizinha = self.status_no_banco("EEE aviso dois")
        self.assertEqual(status_vizinha or "", "")
        self.assertEqual(nota_vizinha or "", "")


class QualityLabelUsesTheRowLanguagePairTests(EditorWindowTestCase):
    """Garantia Q3: a avaliacao de QA na tela usa o par de idiomas da linha.

    A heuristica de terminologia (Q1) so roda com o par, e a coluna materializada
    sempre o passou. O rotulo "QA:" e o anuncio do F7 nao passavam: uma linha cujo
    unico problema fosse terminologia dizia "QA: sem avisos" em VERDE enquanto a
    lista a marcava com "⚠ QA" e o filtro "Avisos QA" a mostrava — a garantia R6
    violada entre dois pontos da mesma janela (ROADMAP 22.2).

    O par usado aqui e `('White', 'White', 'pt')` do `Termos-suspeitos.txt` que vem
    com o programa: "o termo nao foi traduzido". Escolhido porque o aviso dele e o
    UNICO que estes textos produzem — qualquer outra heuristica disparando faria o
    teste passar sem o par e nao provaria nada.
    """

    module = edit_window

    ORIGINAL = "White has a decisive advantage on the queenside."
    TRADUCAO = "White tem vantagem decisiva na ala da dama."

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, self.ORIGINAL, self.TRADUCAO, "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.editor.select_index(0)
        self.pump()

    def test_the_label_names_a_terminology_only_warning(self):
        self.assertIn("Terminologia", self.editor.qa_label.cget("text"))

    def test_the_label_says_exactly_what_the_materialized_column_says(self):
        """O enunciado de Q3, na forma mais direta que ele tem.

        A linha da lista traz a coluna `quality_warning` (posicao 9) e o par
        (posicoes 7 e 8). Se o rotulo e a coluna discordarem, e a janela
        contradizendo a si mesma — o marcador "⚠ QA" na lista e o verde no rodape,
        na mesma linha, ao mesmo tempo.
        """
        linha = self.editor.state.rows[0]
        self.assertEqual(row_quality_flag(linha), 1, "a coluna nao marcou a linha")
        self.assertEqual(
            self.editor.qa_label.cget("text"),
            "QA: " + " | ".join(row_quality_warnings(linha)),
        )

    def test_a_line_without_declared_origin_is_evaluated_too(self):
        """As linhas legadas sao a maioria de um banco anterior a 9.2.

        A terminologia e escopada por DESTINO e nao por par, justamente para
        alcanca-las. Uma correcao que so passasse o par quando a origem existe
        deixaria de fora quem mais precisa dela.
        """
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "White is clearly better here.", "White esta melhor.", "pt")
        conn.commit()
        conn.close()

        self.editor.reload_rows()
        self.pump()
        indice = [linha[1] for linha in self.editor.state.rows].index(
            "White is clearly better here."
        )
        self.editor.select_index(indice)
        self.pump()

        self.assertEqual(self.editor.current["source_language"], "")
        self.assertIn("Terminologia", self.editor.qa_label.cget("text"))

    def test_the_next_warning_shortcut_names_the_warning_under_the_qa_filter(self):
        """F7 parava na linha e ficava mudo sobre o motivo.

        O ramo do filtro "Avisos QA" avaliava a linha sem o par, entao para uma
        linha marcada so por terminologia a lista de avisos voltava vazia e o
        `if warnings:` engolia a mensagem. A linha era selecionada de qualquer
        jeito — ela esta na lista pela coluna materializada —, e o revisor ficava
        sem saber por que o programa parou ali.
        """
        self.editor.status_segment.set("Avisos QA")
        self.editor.toggle_filter()
        self.pump()
        self.assertEqual([linha[1] for linha in self.editor.state.rows], [self.ORIGINAL])

        self.editor.go_to_next_quality_warning()
        self.pump()

        self.assertIn("Aviso QA:", self.editor.msg_label.cget("text"))
        self.assertIn("Terminologia", self.editor.msg_label.cget("text"))

    def test_the_edited_row_keeps_agreeing_with_the_label(self):
        """A linha reconstruida em memoria e o rotulo leem o par do mesmo lugar.

        `update_current_row_cache` monta a tupla da linha editada a mao. Com o par
        vindo de outra fonte que nao a do rotulo, o marcador da lista passaria a
        depender de a linha ter sido editada NESTA sessao — que e a divergencia que
        R6 proibe, agora dentro da janela.
        """
        self.editor.trans_text.delete("1.0", tk.END)
        self.editor.trans_text.insert("1.0", "White segue melhor no flanco de dama.")
        self.pump()
        self.editor.save_changes(silent=False)
        self.pump()

        linha = self.editor.state.rows[0]
        self.assertEqual(row_quality_flag(linha), 1)
        self.assertEqual(
            self.editor.qa_label.cget("text"),
            "QA: " + " | ".join(row_quality_warnings(linha)),
        )

    def test_with_no_line_open_there_is_no_verdict_on_the_screen(self):
        """Com o editor vazio, "traducao vazia" e um aviso VERDADEIRO sobre nada.

        O texto do widget vazio sempre produzia esse aviso, entao o rotulo aparecia
        em ambar na abertura de um banco sem linhas — e o ramo que existia para o
        caso "sem linha aberta" nunca era alcancado, porque o aviso chegava antes
        dele.
        """
        self.editor.clear_current()
        self.pump()

        self.assertEqual(self.editor.qa_label.cget("text"), "")


class BackStackRestoresTheWholeViewTests(EditorWindowTestCase):
    """Garantia F13: o retrato do "voltar" repoe tambem o modo de busca e o par.

    O retrato guardava id, busca, status, origem, arquivo e pagina. Faltavam dois
    campos, e cada falta quebrava F3 de um jeito (ROADMAP 22.3):

    - o MODO da busca, porque o mesmo texto em "Trecho" e em "Termos" da duas
      listas diferentes — o retrato era reposto sob o modo novo;
    - o DESTINO, porque trocar de par e um dos saltos que F3 promete desfazer, e
      sem ele `jump_to_id` procurava o id do par antigo dentro do par novo,
      falhava, e o `while` de `go_back` consumia a pilha INTEIRA em silencio.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Dois pares de idiomas e um texto que so a busca por TRECHO acha.
        # Nenhuma outra linha pode conter "bisp" — a busca varre o original E a
        # traducao, e uma segunda linha casando faria o teste medir outra coisa.
        save_translation(cur, "the bishop pair", "o par de bispos", "pt", "en")
        save_translation(cur, "a rook endgame", "um final de torres", "pt", "en")
        save_translation(cur, "el caballo activo", "o cavalo ativo", "pt", "es")
        save_translation(cur, "the same in french", "le meme en francais", "fr", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.editor.select_index(0)
        self.pump()

    def originais(self):
        return [linha[1] for linha in self.editor.state.rows]

    def test_going_back_restores_the_search_mode(self):
        """`bisp` em "Trecho" acha "bispos"; em "Termos" nao acha nada.

        Sem o modo no retrato, "Voltar" repunha o texto `bisp` sob o modo novo:
        a consulta nao achava a linha do retrato, o retrato era DESCARTADO e o
        revisor caia num anterior — com a janela dizendo "Voltou para o ponto
        anterior".

        Comeca numa linha DIFERENTE da que a busca acha: caindo no retrato
        anterior, o teste tem de poder notar. Com as duas sendo a mesma linha ele
        passaria com a producao consertada e com a quebrada.
        """
        self.editor.select_index(1)
        self.pump()
        self.assertEqual(self.editor.current["orig"], "a rook endgame")

        self.editor.search_mode_segment.set(edit_window.SEARCH_MODE_LABEL_SUBSTRING)
        self.editor.search_text.set("bisp")
        self.editor.apply_search()
        self.pump()
        self.assertEqual(self.originais(), ["the bishop pair"])
        id_do_retrato = self.editor.current["id"]

        # A troca de modo e ela propria um salto (dispara `apply_search`).
        self.editor.search_mode_segment.set(edit_window.SEARCH_MODE_LABEL_TERMS)
        self.editor.apply_search()
        self.pump()
        self.assertEqual(self.originais(), [])

        self.assertTrue(self.editor.go_back())
        self.pump()

        self.assertEqual(
            self.editor.search_mode_segment.get(),
            edit_window.SEARCH_MODE_LABEL_SUBSTRING,
        )
        self.assertEqual(self.editor.current["id"], id_do_retrato)
        self.assertEqual(self.originais(), ["the bishop pair"])

    def test_going_back_restores_the_target_language(self):
        """Trocar de par e um salto que F3 promete desfazer.

        Sem o destino no retrato, `jump_to_id` procurava um id de pt dentro de fr,
        nao achava, e o retrato era descartado — junto com todos os outros da
        pilha, ate "Nada para voltar".
        """
        id_em_portugues = self.editor.current["id"]

        self.editor.target_menu.set("Francês")
        self.editor.change_language_filter()
        self.pump()
        self.assertEqual(self.editor.lang, "fr")
        self.assertEqual(self.originais(), ["the same in french"])

        self.assertTrue(self.editor.go_back())
        self.pump()

        self.assertEqual(self.editor.lang, "pt")
        self.assertEqual(self.editor.target_menu.get(), "Português")
        self.assertEqual(self.editor.current["id"], id_em_portugues)
        self.assertIn("(pt)", self.editor.win.title())

    def test_going_back_across_pairs_keeps_the_rest_of_the_stack(self):
        """O sintoma que doia: um retrato irrecuperavel consumia os outros 49.

        `go_back` descarta o retrato que nao da para repor e tenta o proximo — o
        que e certo quando a linha foi apagada, e desastroso quando a causa e o
        proprio "voltar" procurando no par errado: TODOS os retratos sao do par
        que se deixou, entao todos falham em sequencia.
        """
        self.editor.select_index(1)
        self.pump()
        # Dois saltos dentro de pt, para a pilha ter fundo.
        self.editor.search_text.set("rook")
        self.editor.apply_search()
        self.pump()
        self.editor.clear_search()
        self.pump()
        altura_antes = len(self.editor.state.history_stack)
        self.assertGreaterEqual(altura_antes, 2)

        self.editor.target_menu.set("Francês")
        self.editor.change_language_filter()
        self.pump()

        self.assertTrue(self.editor.go_back())
        self.pump()

        self.assertEqual(self.editor.lang, "pt")
        # Um retrato consumido — o da troca de par —, e nao a pilha inteira.
        self.assertEqual(len(self.editor.state.history_stack), altura_antes)

    def test_going_back_rescopes_the_glossary_to_the_restored_pair(self):
        """As sugestoes seguem o par reposto (garantia S11).

        A regra e escopada `en>pt`: ela existe com "Origem: Inglês" e desaparece
        com "Origem: Espanhol". O "voltar" repunha o SELETOR e nada mais — a lista
        voltava para o par certo e as sugestoes continuavam sendo as do par que se
        deixou.
        """
        save_glossary_entries([("bishop", "bispo", "suggestion", 0, "en>pt")])
        self.editor.source_menu.set("Inglês")
        self.editor.change_language_filter()
        self.pump()
        self.assertIn(("bishop", "bispo"), [(o, n) for o, n, *_ in self.editor.glossary])

        self.editor.source_menu.set("Espanhol")
        self.editor.change_language_filter()
        self.pump()
        self.assertNotIn(
            ("bishop", "bispo"), [(o, n) for o, n, *_ in self.editor.glossary]
        )

        self.assertTrue(self.editor.go_back())
        self.pump()

        self.assertEqual(self.editor.source_menu.get(), "Inglês")
        self.assertIn(("bishop", "bispo"), [(o, n) for o, n, *_ in self.editor.glossary])

    def test_the_snapshot_keeps_the_filter_that_was_in_effect(self):
        """O retrato e de ONDE se estava, e nao de para onde se vai.

        Este e o defeito que a implementacao de 22.3 encontrou e que o
        diagnostico nao tinha visto: o retrato lia os SELETORES, e o comando de um
        seletor roda com o widget ja no valor novo. Trocar de "Todas" para
        "Verificadas" empilhava "Verificadas" — e "voltar" repunha o filtro que o
        usuario acabou de escolher, ou seja, nao repunha nada.

        Vale para os tres seletores medidos, e nao so para o status: origem e modo
        de busca tinham o mesmo defeito.
        """
        self.assertEqual(self.editor.status_segment.get(), "Todas")

        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()
        self.assertEqual(self.editor.state.history_stack[-1]["status"], "Todas")

        self.editor.source_menu.set("Espanhol")
        self.editor.change_language_filter()
        self.pump()
        self.assertEqual(self.editor.state.history_stack[-1]["source"], "Todos")

        self.editor.search_mode_segment.set(edit_window.SEARCH_MODE_LABEL_SUBSTRING)
        self.editor.apply_search()
        self.pump()
        self.assertEqual(
            self.editor.state.history_stack[-1]["mode"],
            edit_window.SEARCH_MODE_LABEL_TERMS,
        )

    def test_the_snapshot_is_taken_before_the_save_that_reloads(self):
        """O retrato vem antes do `save_changes`, e nao depois.

        A gravacao pode recarregar a lista por conta propria: com o filtro
        "Avisos QA" ativo, corrigir o aviso tira a linha (R7). Como o filtro ja
        esta no valor NOVO quando o comando roda, esse recarregamento gravaria em
        `applied_view` o filtro de destino — e o retrato empilhado logo depois
        seria o do lugar aonde o usuario esta indo.

        E o unico caminho em que a ordem das duas chamadas se ve de fora, e sem
        ele a ordem passaria por preferencia de escrita.
        """
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Traducao igual ao original: as duas nascem com aviso de qualidade.
        for texto in ("DDD aviso um", "EEE aviso dois"):
            save_translation(cur, texto, texto, "pt", "en")
        conn.commit()
        conn.close()

        self.editor.reload_rows()
        self.pump()
        indice = [linha[1] for linha in self.editor.state.rows].index("DDD aviso um")
        self.editor.select_index(indice)
        self.pump()
        id_editada = self.editor.current["id"]

        # A edicao corrige o aviso, e ainda nao esta salva.
        self.editor.trans_text.delete("1.0", tk.END)
        self.editor.trans_text.insert("1.0", "uma traducao boa de verdade")
        self.pump()

        self.editor.status_segment.set("Avisos QA")
        self.editor.toggle_filter()
        self.pump()

        retrato = self.editor.state.history_stack[-1]
        self.assertEqual(retrato["status"], "Todas")
        self.assertEqual(retrato["id"], id_editada)

        self.assertTrue(self.editor.go_back())
        self.pump()
        self.assertEqual(self.editor.status_segment.get(), "Todas")
        self.assertEqual(self.editor.current["id"], id_editada)

    def test_going_back_from_a_filter_restores_the_old_filter(self):
        """O sintoma do defeito acima, visto de fora: "voltar" nao voltava nada."""
        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()

        self.assertTrue(self.editor.go_back())
        self.pump()

        self.assertEqual(self.editor.status_segment.get(), "Todas")

    def test_a_stack_that_cannot_be_restored_leaves_the_window_where_it_was(self):
        """"Nada para voltar" tem de querer dizer que nada mudou.

        Repor um retrato mexe nos seletores ANTES de saber se a linha existe.
        Enquanto ha proximo isso nao aparece; quando nenhum serve, a janela ficava
        com os filtros do ultimo que falhou — e, desde que o par entrou no retrato,
        ate em outro idioma de destino.
        """
        self.editor.search_text.set("rook")
        self.editor.apply_search()
        self.pump()
        self.assertEqual(len(self.editor.state.history_stack), 1)

        # O retrato aponta para uma linha que deixou de existir (o "Zerar
        # Traducoes" de outra janela, ou uma importacao).
        conn = initialize_database(self.db_path)
        conn.execute("DELETE FROM comments WHERE original_comment = ?", ("the bishop pair",))
        conn.commit()
        conn.close()

        busca_antes = self.editor.state.active_search
        id_antes = self.editor.current["id"]

        self.assertFalse(self.editor.go_back())
        self.pump()

        self.assertEqual(self.editor.state.active_search, busca_antes)
        self.assertEqual(self.editor.current["id"], id_antes)
        self.assertEqual(self.editor.lang, "pt")


class BlockRewritesKeepTheUndoStackTests(EditorWindowTestCase):
    """Garantia F14: reescrever a linha aberta nao apaga o desfazer (ROADMAP 22.4).

    `set_translation_text` chamava `edit_reset()` sempre, e por ela passam as
    acoes que reescrevem o texto INTEIRO de uma vez — "Copiar original", "Aplicar
    selecionada", "Aplicar todas", o "Todos" da busca-e-troca e o "Restaurar".
    Eram as que mais pedem um Ctrl+Z, e eram as unicas que o desligavam: "Trocar"
    (uma ocorrencia) edita o widget direto e sempre teve desfazer.

    O `edit_reset` nao era gratuito, e por isso o padrao continua sendo apagar: a
    pilha nao pode atravessar uma TROCA DE LINHA, senao um Ctrl+Z traz o texto da
    linha anterior para dentro desta — e a gravacao ao navegar o leva para o
    banco.
    """

    module = edit_window

    ROWS = [
        ("AAA original um", "AAA traducao um"),
        ("BBB original dois", "BBB traducao dois"),
    ]

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for original, traducao in self.ROWS:
            save_translation(cur, original, traducao, "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        self.editor.select_index(0)
        self.pump()

    def texto(self):
        return self.editor.trans_text.get("1.0", tk.END).strip()

    def digitar(self, texto):
        self.editor.trans_text.delete("1.0", tk.END)
        self.editor.trans_text.insert("1.0", texto)
        self.pump()

    def test_copying_the_original_can_be_undone(self):
        self.digitar("o que o revisor escreveu")

        self.editor.copy_original_to_translation()
        self.pump()
        self.assertEqual(self.texto(), "AAA original um")

        self.editor.undo_translation()
        self.pump()
        self.assertEqual(self.texto(), "o que o revisor escreveu")

    def test_restoring_the_saved_text_can_be_undone(self):
        """"Restaurar" era o unico caminho de volta, e descartava tudo."""
        self.digitar("uma revisao que vale a pena")

        self.editor.restore_saved_translation()
        self.pump()
        self.assertEqual(self.texto(), "AAA traducao um")

        self.editor.undo_translation()
        self.pump()
        self.assertEqual(self.texto(), "uma revisao que vale a pena")

    def test_replacing_all_can_be_undone_in_a_single_step(self):
        """Uma acao, um Ctrl+Z — e nao um por `delete`/`insert`.

        Sem desligar os separadores automaticos durante a substituicao, o
        primeiro Ctrl+Z desfaz so o `insert` e deixa o editor VAZIO: o revisor
        veria a traducao sumir onde esperava ve-la voltar.
        """
        self.digitar("torre e torre e torre")

        self.editor.editor_find_text.set("torre")
        self.editor.editor_replace_text.set("bispo")
        self.editor.replace_all_in_translation()
        self.pump()
        self.assertEqual(self.texto(), "bispo e bispo e bispo")

        self.editor.undo_translation()
        self.pump()
        self.assertEqual(self.texto(), "torre e torre e torre")

    def test_applying_a_suggestion_can_be_undone(self):
        save_glossary_entries([("torre", "bispo", "suggestion")])
        self.editor.reload_glossary(show_feedback=False)
        self.digitar("a torre domina")
        self.editor.refresh_suggestions()
        self.pump()
        self.assertTrue(self.editor.current_suggestions, "o glossario nao sugeriu nada")

        self.editor.select_suggestion(0)
        self.editor.apply_one()
        self.pump()
        self.assertEqual(self.texto(), "a bispo domina")

        self.editor.undo_translation()
        self.pump()
        self.assertEqual(self.texto(), "a torre domina")

    def test_applying_all_suggestions_can_be_undone(self):
        """A previa de "Aplicar todas" e uma janela propria; o botao dela e o alvo."""
        save_glossary_entries([("torre", "bispo", "suggestion")])
        self.editor.reload_glossary(show_feedback=False)
        self.digitar("a torre e a torre")
        self.editor.refresh_suggestions()
        self.pump()

        self.editor.apply_all()
        self.pump()

        # A previa e uma `CTkToplevel` da JANELA do editor, e nao da raiz — e ali
        # que ela aparece na arvore. Os helpers de widget da classe base miram
        # `self.win`, entao ela vira o alvo enquanto o botao e procurado.
        previas = [
            w for w in self.editor.win.winfo_children() if isinstance(w, tk.Toplevel)
        ]
        self.assertTrue(previas, "a previa de 'Aplicar todas' nao abriu")
        self.win = previas[-1]
        self.click(self.button("Aplicar"))
        self.win = self.editor.win

        self.assertEqual(self.texto(), "a bispo e a bispo")

        self.editor.undo_translation()
        self.pump()
        self.assertEqual(self.texto(), "a torre e a torre")

    def test_the_undo_stack_never_crosses_a_line_change(self):
        """O que o `edit_reset` protege, e a razao de ele continuar sendo o padrao.

        Um Ctrl+Z que atravessasse a troca de linha traria o texto da ANTERIOR
        para dentro desta — e a gravacao ao navegar o levaria para o banco,
        escrevendo numa linha a traducao de outra.
        """
        self.digitar("texto digitado na primeira linha")

        self.editor.select_index(1, save_previous=True)
        self.pump()
        self.assertEqual(self.texto(), "BBB traducao dois")

        self.editor.undo_translation()
        self.pump()

        self.assertEqual(self.texto(), "BBB traducao dois")
        self.assertNotIn("primeira linha", self.texto())


class NavigationAfterASaveThatShrinksTheListTests(EditorWindowTestCase):
    """Garantia F15: gravar e avancar nao pula a linha que ocupou o lugar.

    Uma gravacao pode tirar a linha aberta do filtro ativo — com "Avisos QA", e o
    que acontece quando a edicao corrige o aviso —, e `save_changes` ja seleciona
    quem ocupou a posicao dela (garantia R7). Quem esta ali JA e a proxima:
    avancar mais uma casa pula uma traducao, sem nada na tela dizendo que ela
    existiu.

    `mark_and_next` sabia disso e guardava o id antes de gravar; `navigate` e o
    "Proximo aviso QA" (F7) nao (ROADMAP 22.5). A fila de avisos e onde isso mais
    doi: pular na fila e nao revisar.
    """

    module = edit_window

    LINHAS = ["AAA aviso um", "BBB aviso dois", "CCC aviso tres"]

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        # Traducao identica ao original: as tres nascem com aviso de qualidade.
        for texto in self.LINHAS:
            save_translation(cur, texto, texto, "pt", "en")
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        self.editor.status_segment.set("Avisos QA")
        self.editor.toggle_filter()
        self.pump()
        self.assertEqual([linha[1] for linha in self.editor.state.rows], self.LINHAS)

    def corrigir_o_aviso(self, texto="uma traducao boa de verdade"):
        """Reescreve a linha aberta com um texto sem aviso — ela sai do filtro."""
        self.editor.trans_text.delete("1.0", tk.END)
        self.editor.trans_text.insert("1.0", texto)
        self.pump()

    def test_next_lands_on_the_line_that_took_the_place(self):
        self.editor.select_index(0)
        self.pump()
        self.corrigir_o_aviso()

        self.editor.navigate(1)
        self.pump()

        self.assertEqual(self.editor.current["orig"], "BBB aviso dois")

    def test_the_next_warning_shortcut_lands_on_it_too(self):
        """O F7 tinha a mesma conta, e nele o defeito e pior: pular na fila de
        avisos e exatamente nao revisar o que a fila existe para mostrar."""
        self.editor.select_index(0)
        self.pump()
        self.corrigir_o_aviso()

        self.editor.go_to_next_quality_warning()
        self.pump()

        self.assertEqual(self.editor.current["orig"], "BBB aviso dois")

    def test_previous_still_goes_back_one(self):
        """A regra vale so para frente: para tras, a posicao vaga ja e a certa."""
        self.editor.select_index(1)
        self.pump()
        self.corrigir_o_aviso()

        self.editor.navigate(-1)
        self.pump()

        self.assertEqual(self.editor.current["orig"], "AAA aviso um")

    def test_next_still_advances_one_when_the_line_stays(self):
        """O caso comum, que a correcao nao pode quebrar: sem edicao nenhuma,
        "Proxima >" anda uma casa."""
        self.editor.select_index(0)
        self.pump()

        self.editor.navigate(1)
        self.pump()

        self.assertEqual(self.editor.current["orig"], "BBB aviso dois")

    def test_next_still_advances_one_when_the_edit_keeps_the_warning(self):
        """Editar sem tirar o aviso mantem a linha na lista — e a conta e a normal."""
        self.editor.select_index(0)
        self.pump()
        # Continua igual ao original: o aviso permanece.
        self.corrigir_o_aviso("AAA aviso um")

        self.editor.navigate(1)
        self.pump()

        self.assertEqual(self.editor.current["orig"], "BBB aviso dois")


class PageCrossingNavigationTests(EditorWindowTestCase):
    """Andar, verificar e desmarcar atravessam a pagina e param no fim da lista."""

    module = edit_window

    LINHAS = ["Primeiro lance", "Segundo lance", "Terceiro lance"]

    def setUp(self):
        super().setUp()
        with closing(initialize_database(self.db_path)) as conn:
            for texto in self.LINHAS:
                save_translation(conn.cursor(), texto, "Tradução de " + texto.lower(), "pt", "en")
            conn.commit()
        patcher = unittest.mock.patch.object(edit_window, "PAGE_SIZE", 2)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.messages = []
        self.editor.show_message = self.messages.append

    def where(self):
        return self.editor.state.page_index, self.editor.current["orig"]

    def test_next_and_previous_cross_the_page_and_stop_at_the_ends(self):
        self.editor.navigate(-1)
        self.assertEqual((self.where(), self.messages), ((0, "Primeiro lance"), ["Fim da lista"]))
        self.editor.navigate(1)
        self.editor.navigate(1)
        self.assertEqual(self.where(), (1, "Terceiro lance"))
        self.editor.navigate(1)
        self.assertEqual((self.where(), self.messages[-1]), ((1, "Terceiro lance"), "Fim da lista"))
        self.editor.navigate(-1)
        self.assertEqual(self.where(), (0, "Segundo lance"))
        self.assertEqual(self.messages, ["Fim da lista", "Fim da lista"])

    def test_verify_and_next_crosses_the_page_and_says_when_the_list_ended(self):
        self.editor.select_index(1)
        self.editor.mark_and_next()
        self.assertEqual((self.where(), self.messages), ((1, "Terceiro lance"), ["Marcada como verificada"]))
        self.editor.mark_and_next()
        self.assertEqual((self.where(), self.messages[-1]), ((1, "Terceiro lance"), "Fim da lista"))
        self.assertEqual(self.editor.state.status_counts["verified"], 2)

    def test_marking_pending_updates_the_counts_or_leaves_the_verified_filter(self):
        self.editor.mark_and_next()
        self.editor.select_index(0)
        self.assertEqual(self.editor.state.status_counts["verified"], 1)
        self.editor.mark_pending()
        self.assertEqual((self.editor.state.status_counts["verified"], self.editor.state.status_counts["pending"]),
                         (0, 3))
        self.assertEqual(self.editor.state.rows[0][3], 0)
        self.editor.mark_pending()
        self.assertEqual(self.editor.state.status_counts["pending"], 3)

        self.editor.select_index(0)
        self.editor.mark_and_next()
        self.editor.select_index(1)
        self.editor.mark_and_next()
        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()
        self.editor.select_index(1)
        self.editor.mark_pending()
        self.assertEqual([row[1] for row in self.editor.state.rows], ["Primeiro lance"])
        self.assertEqual(self.where(), (0, "Primeiro lance"))
        self.editor.mark_pending()
        self.assertEqual(self.editor.state.rows, [])
        self.assertEqual(self.messages[-1], "Marcada como pendente")

    def test_verifying_in_the_pending_filter_takes_the_row_out(self):
        self.editor.status_segment.set("Pendentes")
        self.editor.toggle_filter()
        self.pump()
        self.editor.select_index(0)
        self.editor.mark_and_next()
        self.assertEqual((self.where(), self.messages), ((0, "Segundo lance"), ["Marcada como verificada"]))
        self.editor.mark_and_next()
        self.editor.mark_and_next()
        self.assertEqual(self.editor.state.rows, [])
        self.assertEqual(self.messages[-1], "Sem traduções pendentes")


class LoadedTranslationSourceTests(EditorWindowTestCase):
    """Abrir uma linha mostra o rascunho guardado, a sugestao automatica ou a traducao."""

    module = edit_window

    def setUp(self):
        super().setUp()
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "The rook", "a torre", "pt", "en")
            conn.commit()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.messages = []
        self.editor.show_message = self.messages.append

    def test_a_saved_draft_comes_back_marked_as_restored(self):
        settings.set_editor_draft(self.editor.settings, self.app.output_db, self.editor.lang,
                                  self.editor.current["id"], "a torre forte", "a torre",
                                  updated_at="2026-12-31 23:59:00")
        self.editor.load_item()
        self.assertEqual(self.editor.draft_text(), "a torre forte")
        self.assertEqual((self.editor.state.dirty, self.editor.current["auto_only"]), (True, False))
        self.assertEqual(self.editor.draft_label.cget("text"), "Rascunho restaurado 31/12/2026 23:59:00")
        self.assertEqual(self.messages, ["Rascunho restaurado"])

    def test_automatic_rules_only_suggest_and_a_quiet_save_writes_nothing(self):
        with unittest.mock.patch.object(edit_window, "apply_automatic_substitutions",
                                        side_effect=lambda text, _rules: text.replace("torre", "Torre")):
            self.editor.load_item()
        self.assertEqual(self.editor.draft_text(), "a Torre")
        self.assertEqual((self.editor.state.dirty, self.editor.current["auto_only"]), (True, True))
        self.assertFalse(settings.load_settings().get("editor_drafts"))
        self.editor.save_changes()
        with closing(initialize_database(self.db_path)) as conn:
            saved = conn.execute("SELECT translated_comment FROM comments").fetchone()[0]
        self.assertEqual(saved, "a torre")
        self.assertEqual(self.messages, [])

    def test_a_plain_row_is_shown_clean(self):
        self.editor.set_translation_text("outro texto", mark_dirty=True)
        self.editor.load_item()
        self.assertEqual(self.editor.draft_text(), "a torre")
        self.assertEqual((self.editor.state.dirty, self.editor.current["auto_only"]), (False, False))

    def test_saving_a_copy_of_the_original_counts_a_new_warning(self):
        self.assertEqual(self.editor.state.status_counts["qa"], 0)
        self.editor.set_translation_text("The rook", mark_dirty=True)
        self.editor.save_changes(silent=False)
        self.assertEqual(self.editor.state.status_counts["qa"], 1)
        self.assertEqual(self.messages, ["Tradução salva"])
        self.editor.set_translation_text("a torre", mark_dirty=True)
        self.editor.save_changes(silent=False)
        self.assertEqual(self.editor.state.status_counts["qa"], 0)


class FlashDurationTests(unittest.TestCase):
    """A conta do tempo de tela e pura, e por isso e conferida sem abrir janela."""

    def test_short_messages_keep_the_floor(self):
        """Abaixo do piso o texto e curto o bastante para ser lido de relance."""
        self.assertEqual(editor_common.flash_duration_ms("Salvo"), 1500)
        self.assertEqual(editor_common.flash_duration_ms("Tradução salva"), 1500)

    def test_the_longest_message_of_the_window_gets_more_than_the_floor(self):
        """O caso que motivou o item: 73 caracteres no tempo de "Salvo"."""
        texto = (
            "Tradução salva e verificada; 3 outro(s) original(is) também "
            "verificado(s)"
        )
        self.assertEqual(len(texto), 73)
        self.assertEqual(editor_common.flash_duration_ms(texto), 3285)

    def test_the_ceiling_stops_a_label_from_parking_on_the_screen(self):
        self.assertEqual(editor_common.flash_duration_ms("x" * 1000), 6000)

    def test_no_text_still_has_a_duration(self):
        self.assertEqual(editor_common.flash_duration_ms(""), 1500)
        self.assertEqual(editor_common.flash_duration_ms(None), 1500)


class FakeFlashWindow:
    """Uma janela com o que `flash_message` usa: agendar, cancelar e nada mais.

    Deixa o teste do atropelo ser DETERMINISTICO: o defeito e sobre qual `after`
    dispara quando, e com um Tk de verdade isso viraria um teste de relogio.
    """

    def __init__(self):
        self.agendados = {}
        self.cancelados = []
        self._contador = 0

    def after(self, milliseconds, callback):
        self._contador += 1
        identificador = f"after#{self._contador}"
        self.agendados[identificador] = (milliseconds, callback)
        return identificador

    def after_cancel(self, identificador):
        if identificador not in self.agendados:
            raise ValueError(f"id desconhecido: {identificador}")
        del self.agendados[identificador]
        self.cancelados.append(identificador)

    def disparar(self, identificador):
        _ms, callback = self.agendados.pop(identificador)
        callback()


class FakeFlashLabel:
    def __init__(self):
        self.text = ""

    def configure(self, **kwargs):
        if "text" in kwargs:
            self.text = kwargs["text"]

    def cget(self, chave):
        return self.text if chave == "text" else None


class FlashMessageTimerTests(unittest.TestCase):
    """Garantia F16: uma mensagem nova nao e apagada pelo timer da anterior."""

    def setUp(self):
        self.label = FakeFlashLabel()
        self.window = FakeFlashWindow()

    def test_the_old_timer_is_cancelled_before_the_new_one_is_scheduled(self):
        """O defeito, em duas linhas: A em t=0, B em t=1,0 s, A apaga B em t=1,5 s."""
        primeiro = editor_widgets.flash_message(self.label, self.window, "mensagem A")
        segundo = editor_widgets.flash_message(self.label, self.window, "mensagem B")

        self.assertEqual(self.label.text, "mensagem B")
        self.assertEqual(self.window.cancelados, [primeiro])
        self.assertEqual(list(self.window.agendados), [segundo])

    def test_the_surviving_timer_clears_the_message_it_belongs_to(self):
        editor_widgets.flash_message(self.label, self.window, "mensagem A")
        segundo = editor_widgets.flash_message(self.label, self.window, "mensagem B")

        self.window.disparar(segundo)

        self.assertEqual(self.label.text, "")
        self.assertIsNone(self.label._flash_after)

    def test_the_scheduled_time_comes_from_the_text(self):
        curta = editor_widgets.flash_message(self.label, self.window, "Salvo")
        self.assertEqual(self.window.agendados[curta][0], 1500)

        longa_texto = "Tradução salva e verificada; 3 outro(s) original(is) também verificado(s)"
        longa = editor_widgets.flash_message(self.label, self.window, longa_texto)
        self.assertEqual(
            self.window.agendados[longa][0], editor_common.flash_duration_ms(longa_texto)
        )

    def test_an_explicit_duration_still_wins(self):
        """Quem sabe o que quer continua podendo dizer."""
        identificador = editor_widgets.flash_message(
            self.label, self.window, "mensagem", 250
        )
        self.assertEqual(self.window.agendados[identificador][0], 250)

    def test_cancelling_tolerates_a_timer_that_no_longer_exists(self):
        """Fechar a janela com um `after` pendente nao pode virar erro no callback."""
        self.label._flash_after = "after#inexistente"
        editor_widgets.cancel_flash(self.label, self.window)
        self.assertIsNone(self.label._flash_after)


class FlashMessageIsWiredEverywhereTests(EditorWindowTestCase):
    """As tres janelas que dao recado passam pela MESMA funcao (ROADMAP 22.6).

    A de estatisticas tinha uma copia do padrao — `after` sem cancelar o
    anterior —, e uma copia que ninguem lembraria de corrigir junto e o que o
    item 3.2 do ROADMAP descreve.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def esperar(self, milissegundos):
        """Bombeia o laco do Tk pelo tempo pedido, para os `after` dispararem."""
        limite = time.monotonic() + milissegundos / 1000
        while time.monotonic() < limite:
            self.root.update()
            time.sleep(0.005)

    def test_the_editor_message_survives_an_older_timer(self):
        # A com um timer curtissimo, B logo em seguida: se o de A nao for
        # cancelado, ele apaga B antes de o teste olhar.
        editor_widgets.flash_message(self.editor.msg_label, self.editor.win, "A", 1)
        self.editor.show_message("mensagem que tem de ficar")

        self.esperar(80)

        self.assertEqual(
            self.editor.msg_label.cget("text"), "mensagem que tem de ficar"
        )

    def test_the_stats_window_uses_the_same_path(self):
        janela = stats_window.StatsWindow(self.app, "relatorio de teste")
        self.addCleanup(janela.win.destroy)
        self.pump()

        janela._flash("primeira")
        pendente = janela.msg_label._flash_after
        self.assertIsNotNone(pendente, "a janela de estatisticas nao passou pelo flash")

        janela._flash("segunda")
        self.assertEqual(janela.msg_label.cget("text"), "segunda")
        self.assertNotEqual(janela.msg_label._flash_after, pendente)


class NoFieldDependsOnAPlaceholderTests(EditorWindowTestCase):
    """Garantia F17: nenhum campo da janela depende do placeholder para ser lido.

    O CustomTkinter 5.2.2 decide mostrar o placeholder comparando o OBJETO
    `StringVar` com `""` — comparacao que e falsa sempre —, entao **nenhum**
    placeholder do programa aparece (ROADMAP 22.7). Os campos com rotulo ou botao
    ao lado nao perdem nada com isso; os dois do buscar-e-substituir perdiam a
    identidade: dois retangulos iguais lado a lado, um que busca e um que troca.

    Mesmo com a biblioteca corrigida um dia, o rotulo continua sendo o certo
    ali: placeholder some na primeira tecla, que e justamente quando os dois
    campos com texto dentro ficam impossiveis de distinguir.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def rotulos_da_barra_de_busca(self):
        """`{(linha, coluna): texto}` dos rotulos da barra de buscar-e-trocar.

        A LINHA entra na chave, e nao so a coluna: um rotulo empurrado para a
        fileira dos botoes continua na mesma coluna do campo e passaria por
        vizinho dele — foi uma mutacao que sobreviveu ate esta chave existir.
        """
        rotulos = {}
        for filho in self.editor.find_bar.winfo_children():
            if isinstance(filho, self.module.ctk.CTkLabel):
                info = filho.grid_info()
                if info:
                    rotulos[(int(info["row"]), int(info["column"]))] = filho.cget("text")
        return rotulos

    def test_the_variable_never_compares_equal_to_the_empty_string(self):
        """O fato que mata todo placeholder do programa, e a razao dos rotulos.

        E semantica do `tkinter.Variable`, e nao da biblioteca de widgets: se um
        dia ela mudar de ideia sobre o placeholder, esta comparacao continua
        sendo a que ela erra hoje.
        """
        variavel = tk.StringVar(master=self.root, value="")
        self.assertEqual(variavel.get(), "")
        self.assertFalse(variavel == "")

    def test_the_find_and_replace_fields_have_labels(self):
        rotulos = self.rotulos_da_barra_de_busca()
        self.assertEqual(sorted(rotulos.values()), ["Buscar:", "Trocar por:"])

    def test_each_label_sits_immediately_before_its_field(self):
        """Nao basta existir: o rotulo tem de estar ao LADO do campo.

        Tres jeitos de errar isso passam num teste que so procura o texto na
        arvore, e cada um deles e uma mutacao desta rodada: o rotulo nao gridado
        (`winfo_manager`), os dois trocados de lugar, e um deles empurrado para
        outra fileira do grid — na mesma coluna, mas embaixo dos botoes.
        """
        rotulos = self.rotulos_da_barra_de_busca()
        busca = self.editor.editor_find_entry.grid_info()
        troca = self.editor.editor_replace_entry.grid_info()

        self.assertEqual(self.editor.editor_find_entry.winfo_manager(), "grid")
        self.assertEqual(self.editor.editor_replace_entry.winfo_manager(), "grid")
        self.assertEqual(
            rotulos.get((int(busca["row"]), int(busca["column"]) - 1)), "Buscar:"
        )
        self.assertEqual(
            rotulos.get((int(troca["row"]), int(troca["column"]) - 1)), "Trocar por:"
        )

    def test_the_labelled_fields_no_longer_declare_a_placeholder(self):
        """O rotulo passa a ser a unica fonte do nome.

        Se a biblioteca for corrigida um dia, um placeholder sobrevivente viraria
        uma segunda dica dizendo a mesma coisa dentro do campo.
        """
        for campo in (self.editor.editor_find_entry, self.editor.editor_replace_entry):
            self.assertEqual(campo.cget("placeholder_text"), None)

    def test_the_fields_that_kept_a_placeholder_are_named_by_something_else(self):
        """Os que ficaram nao dependem dele: ha um botao ou um rotulo ao lado.

        A busca da lista tem o botao "Buscar" na mesma barra; a nota tem o rotulo
        "Nota:". O placeholder deles acrescenta uma dica — o escopo da busca, o
        que escrever na nota — e nao a identidade do campo.
        """
        self.assertIsNotNone(self.editor.search_entry.cget("placeholder_text"))
        self.assertEqual(self.editor.btn_search.cget("text"), "Buscar")

        self.assertIsNotNone(self.editor.note_entry.cget("placeholder_text"))
        rotulos = [
            filho.cget("text")
            for filho in self.editor.note_bar.winfo_children()
            if isinstance(filho, self.module.ctk.CTkLabel)
        ]
        self.assertIn("Nota:", rotulos)


class WhatWasInvisibleTests(EditorWindowTestCase):
    """Garantia F18: o que a janela sabe fazer aparece na janela (ROADMAP 22.8).

    Quatro coisas eram invisiveis, e cada uma de um jeito: os treze atalhos so
    existiam no fonte; o foco do teclado nao tinha indicador; o estado ligado do
    botao "B" era a MESMA cor do desligado no tema escuro; e uma troca de tema do
    Windows com a janela aberta deixava o Tk puro com as cores antigas.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    # ----------------------------------------------------------- atalhos

    def normalizar(self, sequencia):
        """A forma do Tk sem o `Key` que ele acrescenta ao registrar o bind.

        `<Control-f>` volta de `bind()` como `<Control-Key-f>` e `<F3>` como
        `<Key-F3>`: comparar as strings cruas nao casa em nenhuma das duas
        direcoes. E `Ctrl+Z`, ligado nas duas caixas, e a mesma tecla para quem
        le a lista — por isso tudo em minusculas.
        """
        return str(sequencia).lower().replace("-key-", "-").replace("<key-", "<")

    def sequencias_da_tabela(self):
        # Um rotulo pode cobrir varias teclas ("Alt+1 a Alt+9", F29): a
        # sequencia e entao uma tupla, e cada tecla dela e uma promessa.
        return {
            self.normalizar(sequencia)
            for _titulo, atalhos in edit_window.KEYBOARD_SHORTCUTS
            for _rotulo, sequencias, _descricao in atalhos
            for sequencia in (
                sequencias if isinstance(sequencias, tuple) else (sequencias,)
            )
        }

    def sequencias_ligadas(self):
        """As sequencias de TECLADO que a janela realmente tem.

        Duas fontes, porque alguns atalhos vivem no widget de texto e nao na
        janela. E so teclado: `<<Modified>>`, `<FocusIn>`, `<Configure>` e
        `<Destroy>` sao eventos de ciclo de vida, e quem os separa e o proprio
        Tk — ele poe `Key` em toda sequencia de tecla.
        """
        ligadas = set()
        for widget in (self.editor.win, self.editor.trans_text):
            for sequencia in widget.bind():
                if "key-" not in str(sequencia).lower():
                    continue
                ligadas.add(self.normalizar(sequencia))
        return ligadas

    def test_every_shortcut_of_the_dialog_is_really_bound(self):
        """A lista nao pode prometer uma tecla que a janela nao escuta."""
        ligadas = self.sequencias_ligadas()
        for sequencia in sorted(self.sequencias_da_tabela()):
            self.assertIn(sequencia, ligadas, sequencia)

    def test_every_bound_shortcut_is_in_the_dialog(self):
        """E o contrario, que e o lado que envelhece sozinho.

        Um atalho novo, ligado e nao listado, volta a ser o que este item veio
        consertar — e sem este teste ninguem notaria.
        """
        da_tabela = self.sequencias_da_tabela()
        for sequencia in sorted(self.sequencias_ligadas()):
            self.assertIn(sequencia, da_tabela, sequencia)

    def test_the_dialog_lists_the_three_shortcuts_that_have_no_button(self):
        """O motivo de existir um dialogo em vez de rotulos nos botoes."""
        rotulos = {
            rotulo
            for _titulo, atalhos in edit_window.KEYBOARD_SHORTCUTS
            for rotulo, _sequencia, _descricao in atalhos
        }
        self.assertLessEqual({"Ctrl+F", "Ctrl+L", "Ctrl+B"}, rotulos)

    def test_the_shortcut_window_opens_and_does_not_stack_copies(self):
        primeira = self.editor.open_shortcuts_window()
        self.pump()
        self.assertTrue(primeira.winfo_exists())

        segunda = self.editor.open_shortcuts_window()
        self.pump()
        self.assertIs(segunda, primeira)
        self.addCleanup(primeira.destroy)

    def test_the_footer_has_a_visible_way_in(self):
        """Um atalho para descobrir atalhos so serve a quem ja os descobriu."""
        self.assertEqual(self.editor.btn_shortcuts.cget("text"), "?")
        self.assertEqual(self.editor.btn_shortcuts.winfo_manager(), "pack")

    # -------------------------------------------------------------- foco

    def test_the_focused_text_gets_a_different_border(self):
        neutra = self.editor.text_border
        moldura = self.editor.trans_text.master

        self.editor.on_text_focus(self.editor.trans_text, True)
        self.pump()
        self.assertEqual(moldura.cget("highlightbackground"), self.editor.focus_border)
        self.assertNotEqual(self.editor.focus_border, neutra)

        self.editor.on_text_focus(self.editor.trans_text, False)
        self.pump()
        self.assertEqual(moldura.cget("highlightbackground"), neutra)

    def test_both_texts_answer_to_the_focus_event(self):
        """O bind existe nos DOIS; o original tambem recebe foco (para copiar)."""
        for texto in (self.editor.orig_text, self.editor.trans_text):
            self.assertIn("<FocusIn>", [str(s) for s in texto.bind()])
            self.assertIn("<FocusOut>", [str(s) for s in texto.bind()])

    # ---------------------------------------------------------- o "B"

    def test_the_bold_button_looks_different_when_it_is_on(self):
        desligado = self.editor.btn_bold.cget("fg_color")
        self.editor.toggle_bold_view()
        self.pump()
        ligado = self.editor.btn_bold.cget("fg_color")

        self.assertNotEqual(ligado, desligado)
        self.assertEqual(self.editor.btn_bold.cget("border_width"), 2)

        self.editor.toggle_bold_view()
        self.pump()
        self.assertEqual(self.editor.btn_bold.cget("fg_color"), desligado)
        self.assertEqual(self.editor.btn_bold.cget("border_width"), 0)

    def test_the_two_states_differ_in_both_themes(self):
        """O defeito era exatamente este: iguais no escuro, byte a byte."""
        ligado = edit_window.BOLD_ACTIVE_COLOR
        desligado, _hover = edit_window.theme_button_colors()
        for indice, tema in enumerate(("claro", "escuro")):
            self.assertNotEqual(
                ligado[indice].lower(), desligado[indice].lower(), tema
            )

    def test_the_off_state_comes_from_the_theme(self):
        """Restaurar com hexes copiados congela o botao no tema de quem copiou."""
        self.editor.toggle_bold_view()
        self.editor.toggle_bold_view()
        self.pump()
        esperado, _hover = edit_window.theme_button_colors()
        self.assertEqual(list(self.editor.btn_bold.cget("fg_color")), list(esperado))

    # ---------------------------------------------------------- o tema

    def test_changing_the_theme_repaints_the_pure_tk_widgets(self):
        """Os widgets CTk se viram sozinhos; estes precisavam de alguem.

        O rastreador do CustomTkinter chama o callback com o nome do modo, e e
        assim que ele e chamado aqui — sem depender de o Windows trocar de tema
        no meio do teste.
        """
        antes = {
            "pane": self.editor.main_pane.cget("bg"),
            "texto": self.editor.trans_text.cget("bg"),
        }
        original = edit_window.ctk.get_appearance_mode
        outro = "Light" if original() == "Dark" else "Dark"
        edit_window.ctk.get_appearance_mode = lambda: outro
        self.addCleanup(setattr, edit_window.ctk, "get_appearance_mode", original)

        self.editor.apply_theme_colors(outro)
        self.pump()

        self.assertNotEqual(self.editor.main_pane.cget("bg"), antes["pane"])
        self.assertNotEqual(self.editor.trans_text.cget("bg"), antes["texto"])
        self.assertEqual(self.editor.trans_text.cget("bg"), self.editor.text_bg)
        self.assertEqual(
            self.editor.trans_text.tag_cget("find_match", "background"),
            self.editor.find_bg,
        )

    def test_repainting_keeps_the_focus_border_of_the_focused_text(self):
        """A troca de tema nao pode apagar o sinal de foco de quem o tem."""
        self.editor.on_text_focus(self.editor.trans_text, True)
        self.editor.apply_theme_colors()
        self.pump()

        self.assertEqual(
            self.editor.trans_text.master.cget("highlightbackground"),
            self.editor.focus_border,
        )
        self.assertEqual(
            self.editor.orig_text.master.cget("highlightbackground"),
            self.editor.text_border,
        )

    def test_a_dead_window_does_not_raise_on_a_theme_change(self):
        """O rastreador guarda o callback numa lista de classe."""
        outro_editor = edit_window.open_translation_editor(self.app)
        self.pump()
        outro_editor.win.destroy()
        self.pump()

        outro_editor.apply_theme_colors("Dark")  # nao pode levantar


def contrast_ratio(frente, fundo):
    """A razao de contraste da WCAG entre duas cores `#rrggbb`.

    A formula mora no teste, e nao na producao: nada no programa precisa
    CALCULAR contraste — ele precisa ter cores que passem, e isso e uma
    afirmacao a conferir, nao um comportamento a executar.
    """
    def luminancia(cor):
        canais = [int(cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        canais = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in canais
        ]
        return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]

    a, b = luminancia(frente), luminancia(fundo)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


class SemanticColorsPassContrastTests(unittest.TestCase):
    """Garantia F19 (cores): as cores de rotulo passam nos DOIS temas.

    Cada uma era um hex unico para os dois fundos, e um hex so nao serve a dois
    fundos: as quatro reprovavam o minimo de 4,5:1 em pelo menos um tema, e o
    ambar dos avisos dava 1,55:1 no claro — o pior par da janela, e justamente o
    texto que avisa que algo esta errado (ROADMAP 22.9).

    Sem Tk: sao numeros sobre constantes.
    """

    MINIMO = 4.5

    def pares(self):
        return {
            "verde (OK)": editor_common.OK_TEXT_COLOR,
            "ambar (aviso)": editor_common.WARNING_TEXT_COLOR,
            "vermelho (erro)": editor_common.ERROR_TEXT_COLOR,
            "cinza (discreto)": editor_common.MUTED_TEXT_COLOR,
        }

    def test_the_formula_agrees_with_a_known_pair(self):
        """Uma ancora: preto sobre branco e 21:1, por definicao."""
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0, places=2)

    def test_every_semantic_color_passes_in_both_themes(self):
        claro, escuro = editor_common.LABEL_BACKGROUNDS
        for nome, (cor_clara, cor_escura) in self.pares().items():
            for cor, fundo, tema in (
                (cor_clara, claro, "claro"),
                (cor_escura, escuro, "escuro"),
            ):
                razao = contrast_ratio(cor, fundo)
                self.assertGreaterEqual(
                    razao, self.MINIMO,
                    f"{nome} no tema {tema}: {razao:.2f}:1 sobre {fundo}",
                )

    def test_the_old_single_color_would_fail(self):
        """O teste acima so prova algo se a cor ANTIGA nao passasse por ele.

        Sem esta ancora, um par escolhido por acaso pareceria uma correcao.
        """
        claro, escuro = editor_common.LABEL_BACKGROUNDS
        antigas = {"#16a34a": claro, "#f59e0b": claro, "#dc2626": escuro, "#64748b": escuro}
        for cor, fundo in antigas.items():
            self.assertLess(contrast_ratio(cor, fundo), self.MINIMO, cor)

    def test_the_selected_row_passes_too(self):
        """A linha selecionada usa fonte de 11 px: texto normal, 4,5:1."""
        claro, escuro = editor_common.SELECTED_ROW_COLOR
        branco = editor_common.SELECTED_ROW_TEXT_COLOR
        self.assertGreaterEqual(contrast_ratio(branco, claro), self.MINIMO)
        self.assertGreaterEqual(contrast_ratio(branco, escuro), self.MINIMO)


class ReviewStatusIsWrittenNotOnlyPaintedTests(EditorWindowTestCase):
    """Garantia F19 (status): o status da linha aberta aparece em PALAVRAS.

    Ele era comunicado so pela cor da borda do campo de nota. A docstring do
    metodo dizia "e diz qual e no rodape" e o metodo nao escrevia rodape nenhum:
    nenhum ponto da janela dizia o NOME do status — o rodape agrega contagens e a
    linha da lista rotula a rejeitada de "PEND", igual a pendente comum. Para um
    protanope as duas cores viram tons de oliva com 2,8:1 entre si, e a mensagem
    de confirmacao some em segundos (ROADMAP 22.9).
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        self.editor.select_index(0)
        self.pump()

    def test_the_current_match_highlight_is_readable(self):
        """Medido na TAG que a janela usa, e nao num hex escrito no teste.

        Foi a mutacao que sobreviveu a primeira rodada: o teste declarava a cor
        que esperava e media a propria declaracao, entao voltar a producao para o
        branco nao mudava nada nele. Aqui as duas cores saem do widget.
        """
        fundo = self.editor.trans_text.tag_cget("find_current", "background")
        frente = self.editor.trans_text.tag_cget("find_current", "foreground")

        self.assertEqual(fundo, self.editor.current_find_bg)
        self.assertGreaterEqual(contrast_ratio(frente, fundo), 4.5)
        # O branco era a cor anterior, e reprova nos dois temas — sem esta linha,
        # um fundo escurecido a ponto de o branco passar tambem contaria como
        # correcao, e ai a ocorrencia ATUAL deixaria de se distinguir das outras.
        self.assertLess(contrast_ratio("#ffffff", fundo), 4.5)

    def test_a_pending_line_says_nothing(self):
        """O padrao nao precisa de rotulo: escreve-lo em toda linha e ruido."""
        self.assertEqual(self.editor.review_status_label.cget("text"), "")
        self.assertEqual(self.editor.review_status_label.winfo_manager(), "")

    def test_rejecting_writes_the_word(self):
        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()

        self.assertEqual(self.editor.review_status_label.cget("text"), "Rejeitada")
        self.assertEqual(self.editor.review_status_label.winfo_manager(), "grid")

    def test_doubting_writes_the_other_word(self):
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.pump()

        self.assertEqual(self.editor.review_status_label.cget("text"), "Em dúvida")

    def test_clearing_the_status_takes_the_word_out_of_the_way(self):
        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()
        self.editor.set_review_status(edit_window.REVIEW_STATUS_PENDING)
        self.pump()

        self.assertEqual(self.editor.review_status_label.cget("text"), "")
        self.assertEqual(self.editor.review_status_label.winfo_manager(), "")

    def test_the_word_and_the_border_say_the_same_thing(self):
        """Duas formas do mesmo fato, e nao duas fontes que podem divergir."""
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.pump()

        self.assertEqual(
            list(self.editor.review_status_label.cget("text_color")),
            list(editor_common.WARNING_TEXT_COLOR),
        )
        self.assertEqual(
            list(self.editor.note_entry.cget("border_color")),
            list(editor_common.WARNING_TEXT_COLOR),
        )

    def test_the_word_follows_the_line_that_is_open(self):
        """Deixado na tela, ele afirmaria sobre a linha errada."""
        self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED)
        self.pump()
        self.assertEqual(self.editor.review_status_label.cget("text"), "Rejeitada")

        self.editor.clear_current()
        self.pump()
        self.assertEqual(self.editor.review_status_label.cget("text"), "")


class LabelsAndWidthsFitTests(EditorWindowTestCase):
    """Garantia F20: o rotulo carrega o objeto, e a faixa cabe (ROADMAP 22.10).

    Duas familias que sao a mesma coisa vista de dois lados — a janela afirmando
    o que nao entrega.

    **Rotulos que colidiam.** Tres botoes "Limpar" faziam tres coisas diferentes
    (limpar a busca, desmarcar a selecao e limpar o status de revisao, que GRAVA
    no banco), e "Página" era quatro (duas setas de navegacao, o rotulo do campo
    de salto e o botao que MARCA a pagina inteira).

    **Larguras que nao fechavam.** Os numeros aqui sao medidos com `winfo_*` na
    janela de verdade, e nao calculados das constantes — a licao do 18.4, e o que
    a secao 22.14 exige deste item. Foi a medicao que mudou tres conclusoes do
    diagnostico:

    - o painel de sugestoes ficava com **109** px na largura minima, e nao 244;
    - na barra de lote nao era so o "Exportar" que sumia: o "Verificar"
      aparecia com 25 dos seus 80 px e o "Exportar" comecava em x=355 numa faixa
      de 300 — `pack` nao encolhe filho nenhum;
    - a barra de salto, que o diagnostico nem citava, deixava o campo da pagina
      com **11 px** — `grid` reparte a falta por todas as colunas.
    """

    module = edit_window

    # O campo da pagina precisa mostrar o numero que se digita nele. Quatro
    # digitos e o que um livro de 200 mil linhas pede (2.015 paginas de 100).
    LARGURA_MINIMA_DO_CAMPO = 40

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for i in range(3):
            save_translation(cur, f"the rook {i}", f"a torre {i}", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        # Esta classe mede TODAS as fileiras do painel na largura minima, entao
        # abre o quadro "Filtros e acoes", que nasce fechado: fechado, os botoes
        # dele nao sao mapeados e todo `winfo_width` responderia 1.
        self.editor.list_tools_collapsed = False
        self.editor.update_list_tools()

    # ------------------------------------------------------------- medida

    def moldar(self, largura=None, sash=None):
        """Poe a janela na largura pedida, fora da vista, e deixa o Tk assentar.

        Os `after` pendentes sao cancelados antes: `bring_window_to_front`
        levanta e maximiza a janela 50 ms depois de ela nascer, e disparar no meio
        da medida trocaria a geometria por baixo dela. Sao os mesmos `after` que
        o `GuiTestCase` cancela ao destruir a raiz, pelo mesmo motivo.

        O `deiconify` explicito vem logo depois, e nao e cerimonia: o
        `CTkToplevel` nasce ESCONDIDO — ele se retira para pintar a barra de
        titulo com a cor do tema e se mostra de novo por um `after`, que e um dos
        que acabaram de ser cancelados. Sem ele, todo `winfo_width` desta classe
        responde 1, que e o que um widget nao mapeado responde.

        A janela vai para +3000+3000 para nao aparecer na frente de quem esta
        trabalhando noutro programa enquanto a suite roda.
        """
        cancel_pending_after(self.win)

        largura = edit_window.MIN_WIDTH if largura is None else largura
        self.win.geometry(f"{largura}x{edit_window.MIN_HEIGHT}+3000+3000")
        self.win.deiconify()
        self.assentar()
        self.editor.restore_pane_positions()
        self.assentar()
        if sash is not None:
            self.editor.main_pane.sash_place(0, sash, 0)
            self.assentar()

    def assentar(self, voltas=6):
        for _ in range(voltas):
            self.win.update_idletasks()
            self.root.update()

    # ------------------------------------------------------------ rotulos

    def rotulos_dos_botoes(self):
        """`{texto: [nomes dos atributos]}` de todo botao nomeado da janela."""
        rotulos = {}
        for nome in sorted(dir(self.editor)):
            if not nome.startswith("btn_"):
                continue
            widget = getattr(self.editor, nome)
            try:
                texto = str(widget.cget("text"))
            except (tk.TclError, ValueError, AttributeError):
                continue
            rotulos.setdefault(texto, []).append(nome)
        return rotulos

    def test_no_two_buttons_of_the_window_say_the_same_thing(self):
        """Um rotulo repetido obriga a deduzir o objeto da POSICAO do botao.

        A unica excecao e o "Ir", que aparece duas vezes na barra de salto — e la
        o objeto esta no rotulo do campo colado a ele ("Página" e "ID"), que e
        justamente o que os "Limpar" nao tinham.
        """
        repetidos = {
            texto: donos
            for texto, donos in self.rotulos_dos_botoes().items()
            if len(donos) > 1
        }
        self.assertEqual(sorted(repetidos), ["Ir"], repetidos)

    def test_the_three_clears_carry_their_object(self):
        self.assertEqual(self.editor.btn_clear_search.cget("text"), "Limpar busca")
        self.assertEqual(self.editor.btn_batch_clear.cget("text"), "Desmarcar")
        self.assertEqual(self.editor.btn_clear_status.cget("text"), "Limpar status")

    def test_the_batch_bar_does_not_borrow_the_word_of_the_navigation(self):
        """"Página" ao lado de "< Página" e "Página >" le-se como navegacao."""
        self.assertEqual(self.editor.btn_batch_page.cget("text"), "Marcar página")
        navegacao = {
            self.editor.btn_page_prev.cget("text"),
            self.editor.btn_page_next.cget("text"),
        }
        self.assertNotIn(self.editor.btn_batch_page.cget("text"), navegacao)

    # ------------------------------------------------------------ larguras

    def test_the_minimum_width_is_the_sum_of_what_the_panels_declare(self):
        """A janela nao pode pedir menos do que o que ela poe dentro de si.

        Sem esta conta os dois numeros vivem separados, que era o defeito: 1120
        declarados contra 1176 de soma, e a diferenca saia toda do mesmo painel.
        """
        self.assertEqual(
            edit_window.BOTTOM_PANE_MIN,
            edit_window.EDITOR_PANE_MIN
            + edit_window.SASH_WIDTH
            + edit_window.SUGGESTION_PANE_MIN,
        )
        self.assertEqual(
            edit_window.MIN_WIDTH,
            edit_window.LIST_PANE_MIN
            + edit_window.SASH_WIDTH
            + edit_window.BOTTOM_PANE_MIN
            + edit_window.MAIN_PANE_PADX
            + edit_window.WRITING_RAIL_MIN
            + edit_window.SASH_WIDTH,
        )

    def test_the_window_asks_the_manager_for_the_width_it_computed(self):
        """O `minsize` era escrito a mao, e era a segunda fonte da largura."""
        self.assertEqual(
            tuple(self.win.tk.call("wm", "minsize", self.win._w)),
            (edit_window.MIN_WIDTH, edit_window.MIN_HEIGHT),
        )

    def test_at_the_minimum_width_every_panel_gets_its_minimum(self):
        """O caso da PRIMEIRA abertura, e nao o de arrastar o divisor.

        `minsize` de `PanedWindow` so vale ao arrastar: no desenho inicial cada
        painel recebe o que pede e o ultimo fica com o resto — e o ultimo aqui e
        o de sugestoes.
        """
        self.moldar()
        for nome, painel, minimo in (
            ("lista", self.editor.list_frame, edit_window.LIST_PANE_MIN),
            ("baixo", self.editor.bottom_pane, edit_window.BOTTOM_PANE_MIN),
            ("editor", self.editor.text_frame, edit_window.EDITOR_PANE_MIN),
            ("sugestoes", self.editor.sugg_frame, edit_window.SUGGESTION_PANE_MIN),
            ("revisão", self.editor.writing_panel, edit_window.WRITING_RAIL_MIN),
        ):
            self.assertGreaterEqual(
                painel.winfo_width(), minimo,
                f"o painel de {nome} ficou com {painel.winfo_width()} de {minimo}",
            )

    def test_the_six_suggestion_buttons_are_whole_at_the_minimum_width(self):
        """Eram os seis rotulos cortados que o item veio consertar."""
        self.moldar()
        for nome in (
            "btn_refresh",
            "btn_apply_one",
            "btn_apply_all",
            "btn_add_gloss",
            "btn_reload_gloss",
            "btn_open_gloss",
        ):
            botao = getattr(self.editor, nome)
            self.assertGreaterEqual(
                botao.winfo_width(), botao.winfo_reqwidth(),
                f"{nome} ({botao.cget('text')!r}) ficou com "
                f"{botao.winfo_width()} de {botao.winfo_reqwidth()}",
            )

    def assert_text_whole(self, botao, nome):
        """O rotulo INTERNO do botao tem a largura que o texto pede.

        A largura do `CTkButton` nao basta: espremido, ele encolhe junto com o
        rotulo de dentro, e o Tk corta o texto dos dois lados — "oda" no lugar
        de "Todas". O que denuncia o corte e o `Label` interno com menos do que
        pediu.
        """
        rotulo = botao._text_label
        self.assertGreaterEqual(
            rotulo.winfo_width(), rotulo.winfo_reqwidth(),
            f"{nome} ({botao.cget('text')!r}): texto com {rotulo.winfo_width()} "
            f"de {rotulo.winfo_reqwidth()} px",
        )

    def test_the_six_status_filters_are_whole_at_the_minimum_width(self):
        """Numa fileira so, os seis saiam cortados: "oda", "endente", "m dúvic"."""
        self.moldar(sash=edit_window.LIST_PANE_MIN)
        filtro = self.editor.status_segment
        for segmento in filtro.segments:
            for valor, botao in segmento._buttons_dict.items():
                self.assert_text_whole(botao, valor)
        self.assertEqual(len(filtro.segments), 2)

    def test_the_file_tools_are_whole_at_the_minimum_width(self):
        """"Trocas repetidas" saia como "rocas repetida" ao lado do menu."""
        self.moldar(sash=edit_window.LIST_PANE_MIN)
        for nome in ("btn_repeated_edits", "btn_discard_unreviewed"):
            self.assert_text_whole(getattr(self.editor, nome), nome)

    def test_a_squeezed_list_row_keeps_the_start_of_its_text(self):
        """No painel minimo o texto da linha nao cabe, e o Tk corta conforme a
        ancora do `Label` interno: centrado, sumia o COMECO ("ites. Isto foi").
        O corte tem de ficar so no fim."""
        self.moldar(sash=edit_window.LIST_PANE_MIN)
        self.assertTrue(self.editor.row_buttons, "a lista precisa de uma linha")
        botao = self.editor.row_buttons[0]
        # O texto curto da amostra cabe; o de um livro de verdade, nao. Trocar
        # pelo `configure` e tambem o caminho de quem atualiza a linha depois
        # de gravar, entao a ancora precisa sobreviver a ele.
        botao.configure(text=edit_window.row_label(
            (1, "and mates. This was done in a training session where the other",
             "e mates. Isto foi feito em uma sessão de treinamento onde os outros", 0)
        ))
        self.assentar()
        rotulo = botao._text_label
        self.assertLess(
            rotulo.winfo_width(), rotulo.winfo_reqwidth(),
            "o caso so existe com o texto maior que a linha",
        )
        self.assertEqual(str(rotulo.cget("anchor")), "w")
        self.assertEqual(str(rotulo.cget("justify")), "left")

    def test_no_batch_button_lands_outside_the_bar(self):
        """Com o divisor no minimo, que e onde `pack` jogava dois deles fora.

        A afirmacao e sobre a POSICAO e nao sobre a largura, porque era assim que
        o defeito aparecia: o "Exportar" tinha os 80 px que pediu e comecava em
        x=355 numa faixa de 300 — desenhado inteiro, e inteiramente invisivel.
        """
        self.moldar(sash=edit_window.LIST_PANE_MIN)
        for nome in (
            "btn_batch_page",
            "btn_batch_all",
            "btn_batch_clear",
            "btn_batch_verify",
            "btn_batch_export",
        ):
            botao = getattr(self.editor, nome)
            faixa = botao.master.winfo_width()
            fim = botao.winfo_x() + botao.winfo_width()
            self.assertGreater(botao.winfo_width(), 1, nome)
            self.assertLessEqual(
                fim, faixa, f"{nome} termina em {fim} numa faixa de {faixa}"
            )

    def test_the_page_field_still_takes_a_page_number_at_the_minimum(self):
        """O "< Voltar" saiu desta barra por causa deste numero.

        `grid` reparte a falta por TODAS as colunas, e nao so pelas que tem peso:
        com o botao ali, os 106 px que a fileira pedia a mais saiam dos dois
        campos de digitar.
        """
        self.moldar(sash=edit_window.LIST_PANE_MIN)
        self.assertGreaterEqual(
            self.editor.page_entry.winfo_width(), self.LARGURA_MINIMA_DO_CAMPO,
            f"campo da pagina com {self.editor.page_entry.winfo_width()} px",
        )
        self.assertGreaterEqual(
            self.editor.id_entry.winfo_width(), self.LARGURA_MINIMA_DO_CAMPO,
            f"campo do id com {self.editor.id_entry.winfo_width()} px",
        )

    def test_the_back_button_is_still_on_screen(self):
        """Ele mudou de fileira, e nao de existencia (decisao do 19.3)."""
        self.assertEqual(self.editor.btn_go_back.winfo_manager(), "grid")
        self.assertIs(self.editor.btn_go_back.master, self.editor.page_nav)

    # ------------------------------------------------------ divisor gravado

    # Uma lista mais ESTREITA que o antigo minimo de 360, e nao mais larga que o
    # antigo maximo de 520: nesta tela (1360x768) a janela cabe no maximo 1340 de
    # painel, e com os 836 do painel de baixo a lista nunca passa de 496 px — o
    # maximo de 520 nunca chegava a valer aqui. Ver o ROADMAP 22.10.
    LISTA_GRAVADA = 330
    # Uma janela acima do minimo, e que cabe nesta tela: na largura MINIMA o teto
    # da lista e exatamente 320 (1164 de painel menos o divisor e os 836 do
    # painel de baixo), entao qualquer posicao gravada recuaria para la e o teste
    # nao distinguiria minimo nenhum.
    LARGURA_FOLGADA = 1300

    @needs_room
    def test_the_list_panel_comes_back_the_size_it_was_left(self):
        """Os limites do divisor eram numeros escolhidos a parte dos paineis.

        Sem posicao gravada os dois codigos fazem a mesma coisa (nao mexem no
        divisor), e por isso este teste GRAVA uma — foi uma mutacao que mostrou
        que sem ela nada distinguia um minimo de 320 de um de 360.
        """
        self.editor.editor_settings["main_sash_y"] = self.LISTA_GRAVADA
        self.moldar(largura=self.LARGURA_FOLGADA)

        self.assertAlmostEqual(
            self.editor.list_frame.winfo_width(), self.LISTA_GRAVADA, delta=4
        )

    def test_a_saved_position_that_does_not_fit_comes_back_to_the_minimum(self):
        """E a outra ponta: numa janela estreita, a mesma posicao recua sozinha.

        Quem faz esse recuo e o `minsize` do painel de baixo — medido, com ele
        declarado o Tk honra o minimo dos vizinhos tambem ao POSICIONAR o
        divisor, e nao so ao arrasta-lo.
        """
        self.editor.editor_settings["main_sash_y"] = 900
        self.moldar()

        self.assertEqual(self.editor.list_frame.winfo_width(), edit_window.LIST_PANE_MIN)
        self.assertGreaterEqual(
            self.editor.sugg_frame.winfo_width(), edit_window.SUGGESTION_PANE_MIN
        )

    # -------------------------------------------------------------- rodape

    PIOR_CASO = {
        "dirty_label": "Alterações não salvas",
        "draft_label": "Rascunho restaurado 31/12/2026 23:59",
        "selection_label": "Item 201482/201482 · Não informado -> pt",
        "counts_label": (
            "Todas: 201.482 · Pendentes: 198.765 · Verificadas: 2.717 · "
            "QA: 12.345 · Rejeitadas: 999 · Em dúvida: 999"
        ),
    }

    def encher_o_rodape(self):
        self.moldar()
        for nome, texto in self.PIOR_CASO.items():
            getattr(self.editor, nome).configure(text=texto)
        self.editor.show_message(
            "Tradução salva e verificada; 12345 outro(s) original(is) "
            "também verificado(s)"
        )
        self.assentar()

    def test_the_stable_labels_survive_the_worst_case_footer(self):
        """Quem cede e o texto que ja vai sumir, e nao a contagem que fica.

        A ordem de empacotamento e o que decide isso: `pack` atende quem chega
        primeiro. Com os cinco rotulos em `side=LEFT` na ordem da leitura, o
        ultimo era o `counts_label`.
        """
        self.encher_o_rodape()
        for nome in ("dirty_label", "selection_label", "counts_label"):
            rotulo = getattr(self.editor, nome)
            self.assertGreaterEqual(
                rotulo.winfo_width(), rotulo.winfo_reqwidth(),
                f"{nome} ficou com {rotulo.winfo_width()} de "
                f"{rotulo.winfo_reqwidth()}",
            )

    def test_somebody_does_cede_in_the_worst_case(self):
        """A ancora do teste acima: se coubesse tudo, ele nao provaria nada."""
        self.encher_o_rodape()
        self.assertLess(
            self.editor.msg_label.winfo_width(),
            self.editor.msg_label.winfo_reqwidth(),
        )

    def test_the_two_stable_labels_sit_on_the_right(self):
        """A ORDEM protege; o lado e o que se le. Sao duas afirmacoes.

        Uma mutacao mostrou a diferenca: devolvendo as contagens para
        `side=LEFT` sem mexer na ordem, elas continuam inteiras — e a faixa passa
        a ter as duas informacoes estaveis espremidas entre a mensagem e o
        rascunho, que e o desenho que este item veio desfazer.
        """
        self.encher_o_rodape()

        for nome in ("selection_label", "counts_label"):
            rotulo = getattr(self.editor, nome)
            self.assertGreater(
                rotulo.winfo_x(), self.editor.msg_label.winfo_x(), nome
            )
            self.assertGreater(
                rotulo.winfo_x(), self.editor.draft_label.winfo_x(), nome
            )

    def test_a_long_message_is_cut_with_an_ellipsis(self):
        """Cortada por `preview`, e nao pelo Tk: o corte do Tk nao deixa sinal."""
        longa = (
            "Tradução salva e verificada; 12345 outro(s) original(is) "
            "também verificado(s)"
        )
        self.assertGreater(len(longa), edit_window.MESSAGE_PREVIEW_CHARS)

        self.editor.show_message(longa)
        self.pump()

        exibida = self.editor.msg_label.cget("text")
        self.assertEqual(len(exibida), edit_window.MESSAGE_PREVIEW_CHARS)
        self.assertTrue(exibida.endswith("..."), exibida)
        self.assertTrue(longa.startswith(exibida[:-3]), exibida)

    def test_a_short_message_is_left_alone(self):
        """Quase toda mensagem do editor cabe: cortar sempre seria ruido."""
        self.editor.show_message("Marcada como verificada")
        self.pump()

        self.assertEqual(
            self.editor.msg_label.cget("text"), "Marcada como verificada"
        )


class ListToolsPanelTests(EditorWindowTestCase):
    """O quadro "Filtros e acoes": a lista ganha a altura, nada some sem aviso.

    Na tela de 1360x768 do usuario, com a janela no minimo, a lista mostrava uma
    linha e meia — doze fileiras de controles empilhadas em cima dela. As cinco
    de uso raro (idiomas, arquivo, ferramentas do arquivo e selecao em lote)
    foram para um quadro que nasce fechado.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for i in range(6):
            save_translation(cur, f"the rook {i}", f"a torre {i}", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def no_minimo(self):
        """Janela no tamanho minimo, fora da vista; ver `LabelsAndWidthsFitTests.moldar`."""
        cancel_pending_after(self.win)
        self.win.geometry(f"{edit_window.MIN_WIDTH}x{edit_window.MIN_HEIGHT}+3000+3000")
        self.win.deiconify()
        self.assentar()

    def assentar(self):
        for _ in range(6):
            self.win.update_idletasks()
            self.root.update()

    def test_it_is_born_collapsed_with_its_rows_inside(self):
        self.assertTrue(self.editor.list_tools_collapsed)
        self.assertFalse(self.editor.list_tools.winfo_manager(), "nasce fechado")
        self.assertTrue(self.editor.list_tools_toggle.cget("text").startswith("▸"))
        # As cinco fileiras moram no quadro, e nao soltas no painel: fechar o
        # quadro precisa leva-las junto.
        for nome in ("language_bar", "batch_bar"):
            self.assertIs(getattr(self.editor, nome).master, self.editor.list_tools, nome)

        self.editor.list_tools_toggle.invoke()
        self.pump()
        self.assertTrue(self.editor.list_tools.winfo_manager())
        self.assertTrue(self.editor.list_tools_toggle.cget("text").startswith("▾"))

    @needs_room
    def test_collapsed_the_list_gets_the_height_of_the_five_rows(self):
        """Medido na janela minima: 170 px a mais, de ~1,5 para ~4 linhas."""
        self.no_minimo()
        # A faixa VISIVEL e o canvas do `CTkScrollableFrame`; o proprio quadro
        # mede o conteudo, que nao muda quando a faixa encolhe.
        faixa = self.editor.rows_frame._parent_canvas
        fechada = faixa.winfo_height()
        self.editor.list_tools_toggle.invoke()
        self.assentar()
        aberta = faixa.winfo_height()
        self.assertGreaterEqual(fechada - aberta, 150, (fechada, aberta))
        linha = self.editor.row_buttons[0].winfo_height()
        self.assertGreaterEqual(
            fechada, 3 * linha, f"a lista de {fechada} px nao cabe tres linhas de {linha}"
        )

    def test_the_toggle_says_what_the_closed_panel_is_doing(self):
        """Um filtro escondido corta a lista; o botao precisa dizer que ha um."""
        self.assertEqual(self.editor.list_tools_toggle.cget("text"), "▸  Filtros e ações")

        self.editor.source_menu.set("Inglês")
        self.editor.change_language_filter()
        self.pump()
        self.assertEqual(self.editor.list_tools_toggle.cget("text"), "▸  Filtros e ações · 1 filtro")

        self.editor.row_checkboxes[0].toggle()
        self.editor.row_checkboxes[1].toggle()
        self.pump()
        texto = self.editor.list_tools_toggle.cget("text")
        self.assertEqual(texto, "▸  Filtros e ações · 1 filtro · 2 marcadas")
        self.editor.row_checkboxes[1].toggle()
        self.editor.list_tools_toggle.invoke()
        self.pump()
        self.assertEqual(self.editor.list_tools_toggle.cget("text"), "▾  Filtros e ações · 1 filtro · 1 marcada")

    def test_the_choice_is_remembered(self):
        self.editor.list_tools_toggle.invoke()
        self.pump()
        self.editor.close_editor()
        self.pump()
        gravado = settings.load_settings(settings.default_settings_path())
        self.assertFalse(gravado["editor"]["list_tools_collapsed"])

        editor2 = edit_window.open_translation_editor(self.app)
        self.pump()
        self.addCleanup(editor2.win.destroy)
        self.assertFalse(editor2.list_tools_collapsed)
        self.assertTrue(editor2.list_tools.winfo_manager())


class GestureCostTests(EditorWindowTestCase):
    """Garantia F21: o que se repete o dia inteiro tem atalho (ROADMAP 22.11).

    Cada teste aqui e um gesto que custava mais do que precisava num livro de
    20.000 linhas: um acorde a mais por linha, 30 idas a um botao para marcar um
    capitulo, dois cliques com deslocamento para aplicar uma sugestao, um clique
    so para pousar o cursor onde se vai digitar.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for i in range(5):
            save_translation(cur, f"the rook {i}", f"a torre {i}", "pt", "en")
        conn.commit()
        self.ids = [r[0] for r in cur.execute("SELECT id FROM comments ORDER BY id")]
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        self.editor.select_index(0)
        self.pump()

    def linha(self, comment_id):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT translated_comment, verified, review_status, reviewer_note "
                "FROM comments WHERE id = ?",
                (comment_id,),
            ).fetchone()
        finally:
            conn.close()

    # -------------------------------------------------------- verificar-e-ir

    def test_verify_and_advance_has_a_shortcut(self):
        """`Ctrl+Enter` verifica e FICA; so o botao sabia verificar e avancar."""
        self.assertEqual(self.editor.get_index(), 0)

        self.editor.mark_and_next_shortcut()
        self.pump()

        self.assertEqual(self.linha(self.ids[0])[1], 1)
        self.assertEqual(self.editor.get_index(), 1)

    def test_the_old_shortcut_still_does_what_it_always_did(self):
        """Promover o `Ctrl+Enter` teria trocado o significado de um habito."""
        self.editor.verify_shortcut()
        self.pump()

        self.assertEqual(self.linha(self.ids[0])[1], 1)
        self.assertEqual(self.editor.get_index(), 0)

    # ------------------------------------------------------------- paginas

    def test_the_page_turns_with_the_keyboard(self):
        """`change_page` so existia nos botoes; nenhum `<Prior>/<Next>` no pacote.

        A pagina encolhe para duas linhas em vez de o banco crescer para 250: e o
        mesmo `change_page`, e ele recarrega a lista do banco a cada virada — um
        `total_rows` escrito a mao seria apagado pela primeira recarga.
        """
        original = edit_window.PAGE_SIZE
        edit_window.PAGE_SIZE = 2
        self.addCleanup(setattr, edit_window, "PAGE_SIZE", original)
        self.editor.reload_rows()
        self.pump()
        self.assertEqual(self.editor.page_count(), 3)

        self.editor.win.event_generate("<Control-Next>")
        self.pump()
        self.assertEqual(self.editor.state.page_index, 1)

        self.editor.win.event_generate("<Control-Prior>")
        self.pump()
        self.assertEqual(self.editor.state.page_index, 0)

    def test_the_bare_page_keys_are_left_to_the_text(self):
        """`PageDown` dentro de um comentario longo tem de rolar o comentario."""
        ligadas = {str(s) for s in self.editor.win.bind()}
        self.assertNotIn("<Prior>", ligadas)
        self.assertNotIn("<Next>", ligadas)

    # ---------------------------------------------------------- marcar tudo

    def test_marking_everything_takes_the_whole_filter(self):
        """A barra so sabia marcar a PAGINA: 3.000 resultados eram 30 idas."""
        self.editor.select_all_filtered_rows()
        self.pump()

        self.assertEqual(self.editor.state.selected_ids, set(self.ids))

    def test_marking_everything_obeys_the_status_filter(self):
        """"Tudo" e o que a lista mostra. Sem o filtro, marcaria as linhas limpas."""
        conn = initialize_database(self.db_path)
        conn.execute("UPDATE comments SET verified = 1 WHERE id = ?", (self.ids[0],))
        conn.commit()
        conn.close()

        self.editor.status_segment.set("Pendentes")
        self.editor.toggle_filter()
        self.pump()
        self.editor.select_all_filtered_rows()
        self.pump()

        self.assertEqual(self.editor.state.selected_ids, set(self.ids[1:]))

    def test_marking_more_than_a_page_asks_first(self):
        """Com 3.000 marcadas o revisor so ve o contador: a pergunta diz o numero."""
        original = edit_window.PAGE_SIZE
        edit_window.PAGE_SIZE = 2
        self.addCleanup(setattr, edit_window, "PAGE_SIZE", original)
        self.dialogs.askyesno_result = False

        self.assertIsNone(self.editor.select_all_filtered_rows())
        self.assertEqual(self.editor.state.selected_ids, set())
        self.assertTrue(
            any("5 traduções" in m for m in self.dialogs.messages("askyesno")),
            self.dialogs.messages("askyesno"),
        )

    def test_marking_a_single_page_does_not_ask(self):
        """Com 100 linhas o revisor ve o que marcou; perguntar seria ruido."""
        self.editor.select_all_filtered_rows()

        self.assertEqual(self.dialogs.messages("askyesno"), [])

    # ------------------------------------------------------------ sugestoes

    def test_double_clicking_a_suggestion_applies_it(self):
        """Eram dois cliques com deslocamento ate o canto oposto do painel."""
        self.editor.set_translation_text("a torre de dama")
        self.editor.glossary = [("torre", "TORRE", "sugestão")]
        self.editor.refresh_suggestions()
        self.pump()
        self.assertTrue(self.editor.suggestion_buttons, "sem sugestao para aplicar")

        self.editor.apply_suggestion_at(0)
        self.pump()

        self.assertIn("TORRE", self.editor.trans_text.get("1.0", tk.END))

    def test_a_single_click_still_only_selects(self):
        """Quem quer ler a regra antes nao pode ser obrigado a aplicar para le-la."""
        self.editor.set_translation_text("a torre de dama")
        self.editor.glossary = [("torre", "TORRE", "sugestão")]
        self.editor.refresh_suggestions()
        self.pump()

        self.editor.select_suggestion(0)
        self.pump()

        self.assertEqual(self.editor.state.selected_suggestion, 0)
        self.assertNotIn("TORRE", self.editor.trans_text.get("1.0", tk.END))

    def test_every_suggestion_answers_the_double_click(self):
        """O bind e por botao: um laco que esqueca um deixaria linhas mortas.

        A pergunta e feita ao CANVAS do botao, e nao ao botao: o `CTkButton` e um
        quadro com um canvas e um rotulo dentro, e o `bind` dele repassa a
        sequencia aos dois filhos — perguntar ao quadro devolve `None`.
        """
        self.editor.set_translation_text("a torre e o bispo")
        self.editor.glossary = [
            ("torre", "TORRE", "sugestão"),
            ("bispo", "BISPO", "sugestão"),
        ]
        self.editor.refresh_suggestions()
        self.pump()

        self.assertEqual(len(self.editor.suggestion_buttons), 2)
        for botao in self.editor.suggestion_buttons:
            ligadas = [str(s) for s in botao._canvas.bind()]
            self.assertIn("<Double-Button-1>", ligadas, ligadas)

    # ------------------------------------------------------- foco no clique

    def com_foco(self):
        """Quem tem o foco DENTRO desta janela, pelo caminho do widget.

        `focus_get()` devolve `None` quando o programa inteiro nao esta ativo, e
        numa suite que roda em segundo plano isso e o normal — os dois lados da
        comparacao viriam `None` e o teste passaria sem afirmar nada.
        `focus_lastfor` responde "quem receberia o foco quando esta janela o
        tiver", que e a pergunta de verdade.

        O caminho, e nao o objeto: os widgets do CustomTkinter poem o foco no Tk
        puro que carregam dentro, e o caminho dele comeca pelo do CTk.
        """
        return str(self.win.focus_lastfor())

    def test_clicking_a_row_puts_the_cursor_where_typing_goes(self):
        """O segundo clique — dentro do texto — era obrigatorio para digitar."""
        self.editor.search_entry.focus_set()
        self.pump()

        self.editor.select_row_from_click(2)
        self.pump()

        self.assertTrue(
            self.com_foco().startswith(str(self.editor.trans_text)), self.com_foco()
        )

    def test_a_programmatic_reload_does_not_steal_the_focus(self):
        """Roubar o foco do campo de busca no meio de uma busca seria pior."""
        self.editor.search_entry.focus_set()
        self.pump()
        antes = self.com_foco()
        self.assertTrue(antes.startswith(str(self.editor.search_entry)), antes)

        self.editor.select_index(1)
        self.pump()

        self.assertEqual(self.com_foco(), antes)

    # ------------------------------------------------------ nota do revisor

    def test_editing_the_note_marks_the_window_dirty(self):
        """Nada marcava sujeira: `set_dirty` so olhava o texto da traducao."""
        self.assertFalse(self.editor.state.dirty)

        self.editor.reviewer_note_text.set("conferir com o autor")
        self.pump()

        self.assertTrue(self.editor.state.dirty)
        self.assertIn("não salvas", self.editor.dirty_label.cget("text"))

    def test_loading_a_line_with_a_note_does_not_look_dirty(self):
        """A propria carga povoa o campo: sem a comparacao, toda linha nasceria suja."""
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.editor.reviewer_note_text.set("termo inventado")
        self.editor.save_changes(False)
        self.pump()

        self.editor.select_index(2)
        self.pump()
        self.editor.select_index(0)
        self.pump()

        self.assertFalse(self.editor.state.dirty)

    def test_navigating_away_saves_the_note(self):
        """Editar a nota e navegar a descartava em silencio."""
        self.editor.reviewer_note_text.set("conferir com o autor")
        self.editor.navigate(1)
        self.pump()

        self.assertEqual(self.linha(self.ids[0])[3], "conferir com o autor")

    def test_enter_in_the_note_field_writes_it(self):
        """`Enter` no campo nao fazia nada — o ciclo de teclado nao fechava."""
        self.editor.reviewer_note_text.set("voltar a este")

        self.editor.save_note_shortcut()
        self.pump()

        self.assertEqual(self.linha(self.ids[0])[3], "voltar a este")

    def test_saving_the_note_does_not_undo_a_verification(self):
        """A nota e gravada ANTES da traducao, e nao depois.

        `set_review_status_by_id` mantem `verified` em lockstep com o status
        (garantia F10): chamada depois de um `mark_verified`, ela reescreveria o
        status ANTIGO por cima e derrubaria o `verified` junto.

        **A linha comeca "em dúvida", e nao pendente.** Foi uma mutacao que
        mostrou por que: com a linha pendente as duas ordens dao o mesmo
        resultado — o status vazio preserva o `verified` — e o teste passava com
        a producao certa e com a errada. E so com um status na linha que a ordem
        vira observavel.
        """
        self.editor.set_review_status(edit_window.REVIEW_STATUS_DOUBT)
        self.pump()
        self.editor.select_index(0)
        self.pump()
        self.assertEqual(self.linha(self.ids[0])[2], edit_window.REVIEW_STATUS_DOUBT)

        self.editor.reviewer_note_text.set("verificada com nota")
        self.editor.save_changes(False, mark_verified=True)
        self.pump()

        _traducao, verificada, status, nota = self.linha(self.ids[0])
        self.assertEqual(verificada, 1)
        self.assertEqual(status, edit_window.REVIEW_STATUS_PENDING)
        self.assertEqual(nota, "verificada com nota")

    def test_a_note_that_did_not_change_writes_nothing(self):
        """Navegar por 50 linhas nao pode carimbar 50 vezes (garantia R1)."""
        antes = self.linha(self.ids[0])
        self.editor.navigate(1)
        self.pump()
        self.editor.navigate(-1)
        self.pump()

        self.assertEqual(self.linha(self.ids[0]), antes)

    # ---------------------------------------------------------------- zoom

    def test_the_wheel_zooms_one_point_at_a_time(self):
        """O `delta` do Windows vale 120 por entalhe: multiplicar por ele daria 24 pt."""
        tamanho = self.editor.state.font_size

        self.editor.zoom_with_wheel(types.SimpleNamespace(delta=120))
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho + 1)

        self.editor.zoom_with_wheel(types.SimpleNamespace(delta=-120))
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho)

    def test_only_the_SIGN_of_the_wheel_matters(self):
        """So o sinal, e nao o valor: a divisao por 120 e o que este teste mata.

        Uma roda de alta resolucao manda `delta` pequeno — 40, 30 — e uma
        `delta // 120` engole todos eles: a roda simplesmente nao faz nada. E
        `delta` grande (dois entalhes num evento so) daria dois pontos de uma
        vez. Com `delta=±120`, que e o caso comum, as duas contas dao o mesmo
        numero — por isso o teste acima nao bastava.
        """
        tamanho = self.editor.state.font_size

        self.editor.zoom_with_wheel(types.SimpleNamespace(delta=40))
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho + 1)

        self.editor.zoom_with_wheel(types.SimpleNamespace(delta=360))
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho + 2)

        self.editor.zoom_with_wheel(types.SimpleNamespace(delta=-15))
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho + 1)

    def test_the_keyboard_zooms_too(self):
        """Ir de 12 a 18 pt eram seis cliques num botao de 42 px."""
        tamanho = self.editor.state.font_size

        # Foco ANTES da tecla: `event_generate` de um atalho so chega a uma
        # janela com foco, e com o usuario noutro programa a janela de teste
        # nem sempre o tem — era um vermelho intermitente (1 em 3).
        self.editor.win.focus_force()
        self.pump()
        self.editor.win.event_generate("<Control-plus>")
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho + 1)

        self.editor.win.event_generate("<Control-minus>")
        self.pump()
        self.assertEqual(self.editor.state.font_size, tamanho)

    def test_the_unshifted_key_zooms_in_too(self):
        """Onde o "+" nao pede Shift, o Tk entrega `<Control-equal>`."""
        tamanho = self.editor.state.font_size

        self.editor.win.focus_force()
        self.pump()
        self.editor.win.event_generate("<Control-equal>")
        self.pump()

        self.assertEqual(self.editor.state.font_size, tamanho + 1)

    # ------------------------------------------------ o lote e o que se ve

    def test_verifying_a_batch_comes_back_to_the_line_that_was_open(self):
        """Era o unico recarregamento pos-acao que voltava ao topo da pagina."""
        self.editor.select_index(3)
        self.pump()
        self.editor.toggle_row_selection(0)
        self.dialogs.askyesno_result = True

        self.editor.verify_selected_rows()
        self.pump()

        self.assertEqual(self.editor.current["id"], self.ids[3])

    def test_the_confirmation_counts_what_is_outside_the_filters(self):
        """A selecao sobrevive a troca de arquivo, status e busca — e a
        confirmacao passa a dizer quantas das marcadas estao fora da lista."""
        self.editor.toggle_row_selection(0)
        self.editor.toggle_row_selection(1)
        conn = initialize_database(self.db_path)
        conn.execute("UPDATE comments SET verified = 1 WHERE id = ?", (self.ids[0],))
        conn.commit()
        conn.close()

        self.editor.status_segment.set("Pendentes")
        self.editor.toggle_filter()
        self.pump()
        self.dialogs.askyesno_result = False
        self.editor.verify_selected_rows()

        self.assertTrue(
            any("fora dos filtros atuais" in m for m in self.dialogs.messages("askyesno")),
            self.dialogs.messages("askyesno"),
        )

    def test_the_confirmation_says_nothing_when_everything_is_visible(self):
        """A ancora: o aviso so pode aparecer quando ele e verdade."""
        self.editor.toggle_row_selection(0)
        self.dialogs.askyesno_result = False

        self.editor.verify_selected_rows()

        self.assertFalse(
            any("fora dos filtros" in m for m in self.dialogs.messages("askyesno")),
            self.dialogs.messages("askyesno"),
        )

    def test_the_selection_survives_a_change_of_status_filter(self):
        """A decisao registrada: ela vive, e a confirmacao e que diz a verdade."""
        self.editor.toggle_row_selection(0)

        self.editor.status_segment.set("Pendentes")
        self.editor.toggle_filter()
        self.pump()

        self.assertEqual(self.editor.state.selected_ids, {self.ids[0]})

    # -------------------------------------------------- as outras posicoes

    def semear_posicoes(self, *arquivos):
        """Poe a MESMA traducao em varios arquivos — o comentario reusado.

        E o caso que o rodape resume em "e mais N posições (a mesma tradução)":
        um "Diagram" que serve a doze capitulos.
        """
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        ids = resolve_comment_ids(cur, "pt", ["the rook 0"], "en")
        for numero, arquivo in enumerate(arquivos, start=1):
            record_occurrences(
                cur, arquivo, [(1, numero, numero * 3, "the rook 0")], ids
            )
        conn.commit()
        conn.close()

    def test_the_origin_footer_opens_the_list_of_positions(self):
        """O rodape dizia "e mais N posições" e nenhum gesto mostrava QUAIS."""
        self.semear_posicoes("livro/cap01.pgn", "livro/cap07.pgn")

        self.editor.select_index(0)
        self.pump()
        self.assertEqual(self.editor.origin_occurrences, 2)

        janela = self.editor.open_occurrences_window()
        self.pump()
        self.assertIsNotNone(janela)
        self.addCleanup(janela.destroy)

        textos = [
            w.get("1.0", tk.END)
            for w in janela.winfo_children()
            if isinstance(w, tk.Text)
        ]
        self.assertTrue(textos, "a janela nao tem o texto das posicoes")
        self.assertIn("cap01.pgn", textos[0])
        self.assertIn("cap07.pgn", textos[0])

    def test_a_single_position_does_not_open_a_window(self):
        """Com uma so, o rodape ja E a lista inteira."""
        self.semear_posicoes("livro/cap01.pgn")

        self.editor.select_index(0)
        self.pump()

        self.assertIsNone(self.editor.open_occurrences_window())

    def test_the_footer_only_looks_clickable_when_it_is(self):
        """O cursor de mao e o unico sinal de que ali ha um alvo."""
        self.semear_posicoes("livro/cap01.pgn", "livro/cap07.pgn")

        self.editor.select_index(1)
        self.pump()
        self.assertEqual(str(self.editor.origin_label.cget("cursor")), "")

        self.editor.select_index(0)
        self.pump()
        self.assertEqual(str(self.editor.origin_label.cget("cursor")), "hand2")

    def test_the_footer_is_really_wired_to_the_click(self):
        """O metodo funcionar nao prova que alguem o chama.

        Foi uma mutacao que mostrou o buraco: tirar o `bind` do rodape deixava
        todos os outros testes verdes, porque eles chamavam
        `open_occurrences_window` na mao. A pergunta vai ao `_label` interno,
        porque o `bind` do `CTkLabel` repassa a sequencia ao rotulo e ao canvas
        que ele carrega dentro — perguntar ao quadro devolve `None`.
        """
        self.semear_posicoes("livro/cap01.pgn", "livro/cap07.pgn")
        self.editor.select_index(0)
        self.pump()

        ligadas = [str(s) for s in self.editor.origin_label._label.bind()]
        self.assertIn("<Button-1>", ligadas, ligadas)

    def test_the_shortcut_window_also_lists_the_mouse_gestures(self):
        """Tres gestos invisiveis a mais nao podem morar so no fonte (F18)."""
        janela = self.editor.open_shortcuts_window()
        self.pump()
        self.addCleanup(janela.destroy)

        rotulos = []
        for widget in janela.winfo_children():
            for filho in [widget] + list(widget.winfo_children()):
                try:
                    rotulos.append(str(filho.cget("text")))
                except (tk.TclError, ValueError, AttributeError):
                    continue

        self.assertIn("Mouse", rotulos)
        for rotulo, _descricao in edit_window.MOUSE_GESTURES:
            self.assertIn(rotulo, rotulos)


class OccurrenceLinesTests(unittest.TestCase):
    """`format_occurrence_lines` — sem Tk, que e o ponto de ela ser pura."""

    def test_the_whole_path_comes_along(self):
        """Dois capitulos com o mesmo nome de arquivo em pastas diferentes."""
        linhas = edit_window.format_occurrence_lines(
            [("livros/A/cap01.pgn", 1, 4, "12")]
        )
        self.assertEqual(linhas, ["livros/A/cap01.pgn · partida 1 · lance 12 · comentário 4"])

    def test_a_comment_before_the_first_move_still_has_a_locator(self):
        linhas = edit_window.format_occurrence_lines([("cap01.pgn", 2, 0, "")])
        self.assertEqual(linhas, ["cap01.pgn · partida 2 · comentário 0"])

    def test_a_row_without_a_file_says_so_instead_of_showing_a_blank(self):
        linhas = edit_window.format_occurrence_lines([("", 0, 1, "")])
        self.assertEqual(linhas, ["(sem arquivo) · comentário 1"])


class StatsWindowIsReallyNotEditableTests(EditorWindowTestCase):
    """Garantia F24: a janela "nao editavel" nao aceita edicao (ROADMAP 22.12).

    O `_block_typing` deixava passar QUALQUER tecla com Control, e os bindings de
    classe do Tk mapeiam sete delas para editar: Ctrl+V cola, Ctrl+X recorta,
    Ctrl+K apaga ate o fim da linha, Ctrl+D apaga o caractere, Ctrl+O abre linha,
    Ctrl+T transpoe e Ctrl+H apaga para tras. O docstring da janela ja dizia por
    que isso nao pode acontecer: "um relatorio editavel viraria um numero
    diferente do que o banco disse".
    """

    module = edit_window

    RELATORIO = "Total: 201.482\nVerificadas: 2.717\n"

    def setUp(self):
        super().setUp()
        self.janela = stats_window.StatsWindow(self.app, self.RELATORIO)
        self.addCleanup(self.janela.win.destroy)
        self.pump()
        self.win = self.janela.win
        self.texto = self.janela.text

    def conteudo(self):
        return self.texto.get("1.0", tk.END).strip()

    def evento(self, keysym, control=True):
        return types.SimpleNamespace(keysym=keysym, state=0x4 if control else 0)

    def test_copying_and_selecting_still_work(self):
        """Sao eles que fazem a janela ser copiavel — o proposito dela."""
        for tecla in ("c", "C", "a", "A", "Insert"):
            self.assertIsNone(
                self.janela._block_typing(self.evento(tecla)), tecla
            )

    def test_the_seven_editing_combinations_are_blocked(self):
        """A lista era NEGRA ("qualquer coisa com Control") e deixava as sete passar."""
        for tecla in ("v", "x", "k", "d", "o", "t", "h", "V", "X"):
            self.assertEqual(
                self.janela._block_typing(self.evento(tecla)), "break", tecla
            )

    def test_typing_a_letter_is_blocked(self):
        self.assertEqual(self.janela._block_typing(self.evento("z", control=False)), "break")

    def test_the_arrows_still_move(self):
        for tecla in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"):
            self.assertIsNone(
                self.janela._block_typing(self.evento(tecla, control=False)), tecla
            )

    def test_pasting_through_the_virtual_event_does_nothing(self):
        """O Tk edita pelo evento virtual, entao e nele que a decisao pertence.

        Uma versao futura que mapeie outra tecla para `<<Paste>>` continua barrada
        sem ninguem precisar acrescenta-la a lista.

        **O evento e gerado no `_textbox` interno**, e nao no `CTkTextbox`: o
        widget do CustomTkinter e um quadro, e quem edita e o `tk.Text` que ele
        carrega dentro — e para la que o `bind` dele repassa tudo. Gerado no
        quadro, o evento nao chega a lugar nenhum e o teste passa com a producao
        certa E com a errada, que foi o que uma mutacao mostrou.
        """
        self.win.clipboard_clear()
        self.win.clipboard_append("NUMERO INVENTADO")
        self.texto._textbox.focus_set()
        self.pump()

        self.texto._textbox.event_generate("<<Paste>>")
        self.pump()

        self.assertEqual(self.conteudo(), self.RELATORIO.strip())

    def test_the_paste_would_work_without_the_guard(self):
        """A ancora: um `Text` comum, no mesmo cenario, aceita a colagem.

        Sem ela, "o texto nao mudou" valeria tambem por o evento nao ter chegado
        a lugar nenhum — que e exatamente como o teste acima estava errado antes.
        """
        self.win.clipboard_clear()
        self.win.clipboard_append("NUMERO INVENTADO")
        solto = tk.Text(self.win)
        solto.insert("1.0", self.RELATORIO)
        self.addCleanup(solto.destroy)
        solto.focus_set()
        self.pump()

        solto.event_generate("<<Paste>>")
        self.pump()

        self.assertIn("NUMERO INVENTADO", solto.get("1.0", tk.END))

    def test_cutting_through_the_virtual_event_does_nothing(self):
        self.texto._textbox.tag_add(tk.SEL, "1.0", "1.5")
        self.texto._textbox.focus_set()
        self.pump()

        self.texto._textbox.event_generate("<<Cut>>")
        self.pump()

        self.assertEqual(self.conteudo(), self.RELATORIO.strip())

    def test_the_csv_button_only_exists_when_there_are_tables(self):
        """Um "Salvar CSV" que grava um arquivo vazio e pior do que nenhum."""
        self.assertEqual(self.janela.btn_save_csv.winfo_manager(), "")

    def test_the_csv_button_appears_with_tables(self):
        janela = stats_window.StatsWindow(
            self.app,
            self.RELATORIO,
            tables=[("progresso-por-obra", ["arquivo"], [("cap01.pgn",)])],
        )
        self.addCleanup(janela.win.destroy)
        self.pump()

        self.assertEqual(janela.btn_save_csv.winfo_manager(), "pack")

    def test_the_csv_has_a_block_per_table(self):
        """Um arquivo so: as tres tabelas sao lidas juntas."""
        janela = stats_window.StatsWindow(
            self.app,
            self.RELATORIO,
            tables=[
                ("progresso-por-obra", ["arquivo", "linhas"], [("cap01.pgn", 120)]),
                ("atividade-por-dia", ["dia", "edicoes"], [("2026-07-31", 12)]),
            ],
        )
        self.addCleanup(janela.win.destroy)
        self.pump()
        destino = Path(self.base) / "estatisticas.csv"
        self.file_dialogs.answer = str(destino)

        self.assertEqual(janela.save_csv(), str(destino))

        linhas = destino.read_text(encoding="utf-8-sig").splitlines()
        self.assertIn("progresso-por-obra", linhas)
        self.assertIn("atividade-por-dia", linhas)
        self.assertIn("cap01.pgn,120", linhas)
        self.assertIn("2026-07-31,12", linhas)

    def test_giving_up_on_the_dialog_writes_nothing(self):
        janela = stats_window.StatsWindow(
            self.app, self.RELATORIO, tables=[("t", ["a"], [("b",)])]
        )
        self.addCleanup(janela.win.destroy)
        self.file_dialogs.answer = ""

        self.assertIsNone(janela.save_csv())

    def test_the_report_is_saved_where_the_user_chose(self):
        destino = Path(self.base) / "relatorio.txt"
        self.janela.save_report()
        self.assertFalse(destino.exists(), "cancelar nao grava")

        self.file_dialogs.answer = str(destino)
        self.janela.save_report()
        self.assertEqual(destino.read_text(encoding="utf-8-sig"), self.RELATORIO + "\n")
        self.assertTrue(destino.read_bytes().startswith(b"\xef\xbb\xbf"), "sem BOM o Bloco de Notas erra o acento")

    def test_a_report_that_cannot_be_saved_is_said(self):
        self.file_dialogs.answer = str(Path(self.base) / "pasta-que-nao-existe" / "relatorio.txt")
        self.janela.save_report()
        self.assertIn("Nao foi possivel salvar", self.dialogs.messages("error")[-1])


class HistoryWindowSaysWhatChangedTests(EditorWindowTestCase):
    """Garantia F25: o historico pergunta antes e mostra o que mudou (22.12).

    Era a unica restauracao do programa sem confirmacao — restaurar o banco
    pergunta, o backup do glossario pergunta, ate excluir UMA regra pergunta —,
    com os dois botoes de restaurar colados no "Fechar". E os dois textos
    "Anterior"/"Nova" nao pintavam o diff que a previa do 19.5 ja sabia pintar.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook", "a torre", "pt", "en")
        conn.commit()
        self.comment_id = cur.execute("SELECT id FROM comments").fetchone()[0]
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        self.editor.select_index(0)
        self.pump()

        # Duas versoes no historico: a original e uma edicao.
        self.editor.set_translation_text("a TORRE de dama", mark_dirty=True)
        self.editor.save_changes(False)
        self.pump()

    def abrir(self):
        janela = self.editor.open_history_window()
        self.pump()
        self.addCleanup(janela.win.destroy)
        return janela

    def traducao(self):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT translated_comment FROM comments WHERE id = ?",
                (self.comment_id,),
            ).fetchone()[0]
        finally:
            conn.close()

    def test_restoring_asks_first(self):
        janela = self.abrir()
        self.dialogs.askyesno_result = False

        janela.restore_selected(2)
        self.pump()

        self.assertEqual(self.traducao(), "a TORRE de dama")
        self.assertTrue(self.dialogs.messages("askyesno"), "nao perguntou nada")

    def test_the_question_shows_what_would_come_in(self):
        """E o que distingue "Restaurar anterior" de "Restaurar nova"."""
        janela = self.abrir()
        self.dialogs.askyesno_result = False

        janela.restore_selected(2)

        self.assertTrue(
            any("a torre" in m for m in self.dialogs.messages("askyesno")),
            self.dialogs.messages("askyesno"),
        )

    def test_saying_yes_restores(self):
        janela = self.abrir()
        self.dialogs.askyesno_result = True

        janela.restore_selected(2)
        self.pump()

        self.assertEqual(self.traducao(), "a torre")

    def test_both_sides_paint_what_changed(self):
        janela = self.abrir()
        self.pump()

        for caixa in (janela.previous_text, janela.new_text):
            faixas = caixa.tag_ranges("diff")
            self.assertTrue(faixas, "nenhum trecho pintado")

    def test_the_two_sides_use_the_colors_of_the_preview(self):
        """As mesmas do 19.5: remocao de um lado, acerto do outro."""
        janela = self.abrir()

        self.assertEqual(
            janela.previous_text.tag_cget("diff", "background"),
            self.editor.diff_removed_bg,
        )
        self.assertEqual(
            janela.new_text.tag_cget("diff", "background"),
            self.editor.diff_added_bg,
        )

    def test_the_row_says_how_much_changed(self):
        """Entre 100 linhas com o mesmo rotulo, o tamanho e o que distingue."""
        janela = self.abrir()

        self.assertIn("trecho(s)", janela.buttons[0].cget("text"))

    def test_the_detail_says_it_too(self):
        janela = self.abrir()

        self.assertIn("trecho(s)", janela.diff_label.cget("text"))

    def test_the_cut_at_a_hundred_versions_is_announced(self):
        """A lista simplesmente terminava, e a linha parecia comecar no meio."""
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        cur.executemany(
            "INSERT INTO comment_history "
            "(comment_id, action, previous_translation, new_translation, "
            " previous_verified, new_verified) VALUES (?, 'edit', ?, ?, 0, 0)",
            [
                (self.comment_id, f"versao {n}", f"versao {n + 1}")
                for n in range(history_window.HISTORY_LIMIT)
            ],
        )
        conn.commit()
        conn.close()

        janela = self.abrir()

        self.assertIn(
            str(history_window.HISTORY_LIMIT), janela.limit_label.cget("text")
        )

    def test_a_short_history_says_nothing(self):
        """Um aviso de corte numa linha com duas edicoes seria ruido."""
        janela = self.abrir()

        self.assertEqual(janela.limit_label.cget("text"), "")

    # ------------------------------------------------------- ROADMAP 23.1

    def test_the_machine_version_closes_the_list(self):
        """A ultima da lista e de onde tudo partiu, e da para voltar para ela."""
        janela = self.abrir()

        self.assertEqual(janela.rows[-1][1], history_window.MACHINE_ACTION)
        self.assertEqual(janela.rows[-1][3], "a torre")

    def test_restoring_the_machine_version_brings_the_first_text_back(self):
        """O "em caso de engano" do usuario: voltar ao que a maquina produziu."""
        janela = self.abrir()
        janela.select(len(janela.rows) - 1)
        self.pump()
        self.dialogs.askyesno_result = True

        janela.restore_selected(3)
        self.pump()

        self.assertEqual(self.traducao(), "a torre")

    def test_a_verification_does_not_show_up_as_a_version(self):
        """Ela grava previous == new: os dois painels mostravam o MESMO texto.

        E o defeito relatado — "o historico so mostra a traducao atual". Medido
        no banco real: 607 das 889 entradas sao assim.
        """
        self.editor.select_index(0)
        self.pump()
        self.editor.save_changes(False, mark_verified=True)
        self.pump()

        janela = self.abrir()

        acoes = [linha[1] for linha in janela.rows]
        self.assertNotIn("verify", acoes, acoes)
        # E ela nao some em silencio: a linha embaixo da lista diz que ficou fora.
        self.assertIn("verificação", janela.limit_label.cget("text"))

    def test_the_machine_row_does_not_invent_a_timestamp(self):
        """Ela nao aconteceu num instante que alguem registrou."""
        janela = self.abrir()
        janela.select(len(janela.rows) - 1)
        self.pump()

        texto = janela.metadata_label.cget("text")
        self.assertIn("Tradução automática", texto)
        self.assertNotIn("pendente", texto)
        self.assertNotIn("-  |", texto)

    def test_an_edited_line_offers_both_the_machine_and_the_edit(self):
        """A lista vira o que o usuario pediu: as versoes entre as quais escolher."""
        self.editor.select_index(0)
        self.pump()
        self.editor.set_translation_text("terceira versao", mark_dirty=True)
        self.editor.save_changes(False)
        self.pump()

        janela = self.abrir()

        textos = [linha[3] for linha in janela.rows]
        self.assertEqual(textos[-1], "a torre")
        self.assertIn("a TORRE de dama", textos)
        self.assertIn("terceira versao", textos)


class GlossaryPreviewUsesTheRealPipelineTests(EditorWindowTestCase):
    """Garantia S17: o "Teste rápido" usa a conversao de verdade (22.12).

    Ele trabalhava com os pares crus, e por isso divergia da aplicacao em quatro
    pontos: prioridade descartada, escopo ignorado, `@casa@` inerte e apenas a
    PRIMEIRA ocorrencia trocada. E a licao da garantia S9 escrita noutro lugar —
    o anuncio nao IMITA o criterio da aplicacao, ele USA o criterio.
    """

    module = glossary_editor

    def abrir(self, entradas):
        save_glossary_entries(entradas)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = self.editor.win
        return self.editor

    def previa(self):
        return self.editor.preview_text.get("1.0", tk.END).strip()

    def test_rule_impact_uses_draft_without_saving_and_reports_competition(self):
        self.abrir([('rook', 'castelo', 'automatic', 10, 'pt')])
        self.editor.new_entry()
        self.editor.set_text(self.editor.orig_text, 'rook')
        self.editor.set_text(self.editor.new_text, 'torre')
        self.editor.set_rule_type('automatic')
        self.editor.set_priority(0)
        self.editor.test_text_var.set('rook')
        def run(_parent, _title, work, on_success=None, **_kwargs):
            on_success(work(types.SimpleNamespace(cancelado=lambda: False)))
        with unittest.mock.patch.object(glossary_editor, 'run_with_progress', side_effect=run), \
             unittest.mock.patch.object(glossary_editor, 'show_rule_impact_report') as dialog:
            self.editor.btn_rule_impact.invoke()
        report = dialog.call_args.args[1]
        self.assertIn('torre', report)
        self.assertIn('castelo', report)
        self.assertIn('bloqueada', report)
        self.assertEqual(len(self.editor.state.entries), 1)

    def test_rule_impact_report_has_scrollable_read_only_text(self):
        self.abrir([('rook', 'torre', 'suggestion')])
        dialog = glossary_editor.show_rule_impact_report(self.win, 'Relatório de teste')
        self.addCleanup(lambda: dialog.win.destroy() if dialog.win.winfo_exists() else None)
        self.assertIn('Relatório de teste', dialog.text.get('1.0', 'end-1c'))
        self.assertEqual(dialog.text._textbox.cget('state'), 'disabled')
        dialog.copy()
        self.assertEqual(self.root.clipboard_get(), 'Relatório de teste')

    def test_preview_details_explain_a_blocked_rule(self):
        self.abrir([("rook", "torre", "suggestion"), ("white rook", "torre branca", "suggestion")])
        self.editor.test_text_var.set("white rook")
        self.editor.apply_all_to_preview()
        def run(_parent, _title, work, on_success=None, **_kwargs):
            on_success(work(types.SimpleNamespace(cancelado=lambda: False)))
        with unittest.mock.patch.object(glossary_editor, "run_with_progress", side_effect=run), \
             unittest.mock.patch.object(glossary_editor.messagebox, "showinfo") as dialog:
            self.click(self.editor.btn_preview_details)
        report = dialog.call_args.args[1]
        self.assertIn("rook", report)
        self.assertIn("especificidade", report)

    def test_the_square_placeholder_is_expanded(self):
        """Uma linha com `@casa@` e 64 regras na aplicacao e casava NADA na previa."""
        self.abrir([("@casa@-torre", "torre de @casa@", "sugestão")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("o e4-torre avanca")

        self.editor.refresh_preview()
        self.pump()

        self.assertIn("torre de e4", self.previa())

    def test_every_occurrence_is_replaced_and_not_only_the_first(self):
        """O pipeline troca todas; a previa mostrava um resultado impossivel."""
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("bishop takes bishop")

        self.editor.refresh_preview()
        self.pump()

        self.assertEqual(self.previa(), "bispo takes bispo")

    def test_priority_decides_in_the_preview_as_it_decides_in_the_pipeline(self):
        """Com uma regra promovida, a previa dava um resultado e o pipeline outro.

        E a previa ficava contradizendo o banner de conflito exibido ao lado dela
        (garantia S9), que ja anunciava a vencedora certa.
        """
        self.abrir(
            [
                ("the rook", "a torre", "sugestão"),
                ("the rook", "o roque", "sugestão"),
            ]
        )
        # A segunda promovida: prioridade decide antes do comprimento (S10).
        self.editor.state.entries[1] = ("the rook", "o roque", "suggestion", 5, "")

        self.editor.test_text_var.set("the rook is strong")
        self.editor.apply_all_to_preview()
        self.pump()

        self.assertIn("o roque", self.previa())

    def test_a_rule_scoped_to_another_pair_does_not_show_up(self):
        """O escopo era ignorado: a previa aplicava regra de par nenhum (S11)."""
        self.app.source_language = tk.StringVar(value="en")
        self.abrir([("movimento", "lance", "sugestão")])
        self.editor.state.entries[0] = ("movimento", "lance", "suggestion", 0, "en>it")

        self.editor.test_text_var.set("o movimento seguinte")
        self.editor.apply_all_to_preview()
        self.pump()

        self.assertEqual(self.previa(), "o movimento seguinte")

    def test_the_same_rule_shows_up_for_its_own_pair(self):
        """A ancora: sem ela, "nao apareceu" valeria por qualquer motivo."""
        self.app.source_language = tk.StringVar(value="en")
        self.abrir([("movimento", "lance", "sugestão")])
        self.editor.state.entries[0] = ("movimento", "lance", "suggestion", 0, "en>pt")

        self.editor.test_text_var.set("o movimento seguinte")
        self.editor.apply_all_to_preview()
        self.pump()

        self.assertEqual(self.previa(), "o lance seguinte")

    def test_an_empty_rule_leaves_the_text_alone(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.new_entry()
        self.editor.test_text_var.set("bishop takes bishop")

        self.editor.refresh_preview()
        self.pump()

        self.assertEqual(self.previa(), "bishop takes bishop")

    def test_cleanup_preview_uses_cleanup_phase_and_normalizes_whitespace(self):
        self.abrir([("remover", "", "limpeza")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("um   remover  dois")
        self.editor.refresh_preview()
        self.assertEqual(self.previa(), "um dois")

    def test_preview_updates_when_scope_and_test_text_change(self):
        self.app.source_language = tk.StringVar(value="en")
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("bishop")
        self.pump()
        self.assertEqual(self.previa(), "bispo")
        self.editor.scope_text.set("en>it")
        self.pump()
        self.assertEqual(self.previa(), "bishop")
        self.assertTrue(self.editor.state.dirty)

    def test_type_control_explains_each_phase(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        text = self.editor.type_menu.tooltip.text.lower()
        self.assertIn("limpeza", text)
        self.assertIn("sugestão", text)
        self.assertIn("automática", text)
        self.editor.set_rule_type("cleanup")
        self.pump()
        self.assertIn("antes", self.editor.type_help_label.cget("text").lower())
        self.editor.set_rule_type("automatic")
        self.pump()
        self.assertIn("depois", self.editor.type_help_label.cget("text").lower())

    def test_priority_shortcuts_keep_advanced_field_available(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.priority_text.set("27")
        self.assertEqual(self.editor.current_priority(), 27)
        self.editor.priority_preset_buttons["Alta (+1)"].invoke()
        self.assertEqual(self.editor.current_priority(), 1)
        self.editor.priority_preset_buttons["Baixa (-1)"].invoke()
        self.assertEqual(self.editor.current_priority(), -1)
        self.assertTrue(self.editor.state.dirty)

    def test_scope_shortcuts_use_declared_languages_and_do_not_guess(self):
        self.app.source_language = tk.StringVar(value="en")
        self.app.target_language.set("pt")
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.scope_preset_buttons["Par atual"].invoke()
        self.assertEqual(self.editor.current_scope(), "en>pt")
        self.editor.scope_preset_buttons["Destino atual"].invoke()
        self.assertEqual(self.editor.current_scope(), "pt")
        self.app.source_language.set("")
        self.editor.scope_preset_buttons["Par atual"].invoke()
        self.assertEqual(self.editor.current_scope(), "pt")
        self.editor.scope_preset_buttons["Todos"].invoke()
        self.assertEqual(self.editor.scope_text.get(), "*")

    def test_scope_selectors_sync_both_directions_without_erasing_custom_values(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.scope_source_var.set("Inglês")
        self.editor.scope_target_var.set("Português")
        self.editor.apply_scope_selectors()
        self.assertEqual(self.editor.current_scope(), "en>pt")
        self.assertTrue(self.editor.state.dirty)
        self.editor.scope_text.set("it>fr")
        self.assertEqual(self.editor.scope_source_var.get(), "Italiano")
        self.assertEqual(self.editor.scope_target_var.get(), "Francês")
        self.editor.scope_text.set("xx>pt")
        self.assertEqual(self.editor.scope_source_var.get(), "Personalizado")
        self.editor.scope_source_var.set("Inglês")
        self.editor.apply_scope_selectors()
        self.assertEqual(self.editor.scope_text.get(), "xx>pt")
        self.assertIn("personalizado", self.editor.scope_help_label.cget("text").lower())

    def test_preview_marks_changed_output_and_reports_scope_mismatch(self):
        self.app.source_language = tk.StringVar(value="en")
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("bishop takes bishop")
        self.pump()
        self.assertTrue(self.editor.preview_text.tag_ranges("preview_change"))
        self.assertIn("alterado", self.editor.preview_status_label.cget("text").lower())
        self.editor.scope_text.set("en>it")
        self.pump()
        self.assertEqual(self.previa(), "bishop takes bishop")
        self.assertIn("escopo", self.editor.preview_status_label.cget("text").lower())

    def test_preview_can_be_copied_cleared_and_focused_by_shortcut(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("bishop")
        self.editor.copy_preview()
        self.assertEqual(self.root.clipboard_get(), "bispo")
        self.editor.clear_preview()
        self.assertEqual(self.editor.test_text_var.get(), "")
        self.assertTrue(self.win.bind("<Control-t>"))
        self.assertTrue(self.win.bind("<Control-Shift-T>"))

    def test_preview_handles_removal_and_non_bmp_text_without_incorrect_highlights(self):
        self.abrir([("remover", "", "limpeza")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("😀 remover fim")
        self.pump()
        self.assertEqual(self.previa(), "😀 fim")
        self.assertFalse(self.editor.preview_text.tag_ranges("preview_change"))
        self.assertIn("alterado", self.editor.preview_status_label.cget("text").lower())

    def test_invalid_priority_is_not_presented_as_valid_preview(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        self.editor.select_entry(0)
        self.editor.test_text_var.set("bishop")
        self.editor.priority_text.set("inválida")
        self.pump()
        self.assertEqual(self.previa(), "bishop")
        self.assertIn("prioridade inválida", self.editor.preview_status_label.cget("text").lower())

    @needs_room
    def test_shortcuts_and_preview_fit_minimum_window_size(self):
        self.abrir([("bishop", "bispo", "sugestão")])
        cancel_pending_after(self.win)
        self.win.geometry(f"{glossary_editor.MIN_WIDTH}x{glossary_editor.MIN_HEIGHT}+3000+3000")
        self.win.deiconify()
        self.pump()
        self.assertGreater(self.editor.preview_text.winfo_height(), 20)
        for button in (*self.editor.priority_preset_buttons.values(), *self.editor.scope_preset_buttons.values(),
                       self.editor.scope_source_menu, self.editor.scope_target_menu,
                       self.editor.btn_clear_preview, self.editor.btn_copy_preview):
            self.assertTrue(button.winfo_ismapped())
            self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                 self.win.winfo_rootx() + self.win.winfo_width())


class GlossaryEditorParityTests(EditorWindowTestCase):
    """Garantia S18: o editor de glossario anda pelo teclado (ROADMAP 22.12).

    `connect_events` ligava dois atalhos — Ctrl+S e Ctrl+N — contra os treze do
    editor de traducoes. Os que faltavam sao os do fluxo de quem varre uma lista:
    achar, andar e virar pagina.
    """

    module = glossary_editor

    def setUp(self):
        super().setUp()
        save_glossary_entries(
            [(f"termo {n}", f"traducao {n}", "sugestão") for n in range(6)]
        )
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def test_control_l_goes_to_the_search_field(self):
        # O `CTkToplevel` nasce escondido (ele se retira para pintar a barra de
        # titulo) e se mostra por um `after`. Num widget de janela que nunca foi
        # mapeada o Tk nao registra foco nenhum, e a pergunta abaixo responderia
        # sempre "a propria janela".
        self.win.deiconify()
        self.pump()
        self.editor.orig_text.focus_set()
        self.pump()

        self.editor.focus_search()
        self.pump()

        # Pelo caminho do widget e por `focus_lastfor`: ver `com_foco` na classe
        # dos gestos — `focus_get()` responde `None` com o programa em segundo
        # plano, que e como esta suite roda.
        foco = str(self.win.focus_lastfor())
        self.assertTrue(foco.startswith(str(self.editor.search_entry)), foco)

    def test_alt_right_walks_to_the_next_entry(self):
        self.editor.select_entry(0)
        self.pump()

        self.editor.step_entry(1)
        self.pump()

        self.assertEqual(self.editor.state.selected_index, 1)

    def test_alt_left_walks_back(self):
        self.editor.select_entry(2)
        self.pump()

        self.editor.step_entry(-1)
        self.pump()

        self.assertEqual(self.editor.state.selected_index, 1)

    def test_it_stops_at_the_ends_instead_of_wrapping(self):
        """Dar a volta faria `Alt+→` no fim da lista parecer que nada aconteceu."""
        self.editor.select_entry(0)
        self.pump()

        self.assertIsNone(self.editor.step_entry(-1))
        self.assertEqual(self.editor.state.selected_index, 0)

    def test_walking_follows_the_filtered_list_and_not_the_file(self):
        """Com um filtro ativo, +1 no indice do arquivo pousaria fora da tela."""
        self.editor.search_text.set("termo 3")
        self.editor.apply_search()
        self.pump()
        visiveis = list(self.editor.state.filtered_indices)
        self.assertEqual(len(visiveis), 1, visiveis)

        self.editor.select_entry(visiveis[0])
        self.pump()

        self.assertIsNone(self.editor.step_entry(1))

    def test_the_four_new_shortcuts_are_bound(self):
        ligadas = {str(s) for s in self.win.bind()}
        for sequencia in (
            "<Control-Key-l>",
            "<Alt-Key-Left>",
            "<Alt-Key-Right>",
            "<Control-Key-Prior>",
            "<Control-Key-Next>",
        ):
            self.assertIn(sequencia, ligadas, sequencia)

    def test_the_load_error_opens_in_front_of_the_editor(self):
        """Era o unico `messagebox` do arquivo sem `parent`: abria ATRAS."""
        fonte = inspect.getsource(glossary_editor)
        for pedaco in fonte.split("messagebox.show")[1:]:
            chamada = pedaco[: pedaco.index(")\n") + 1]
            self.assertIn("parent=", chamada, chamada)


# ===========================================================================
# ROADMAP 28.5: escopo (S19), impacto ao promover (S20) e trocas repetidas (S21)
# ===========================================================================


class AutomaticRulesScopeInTheEditorTests(EditorWindowTestCase):
    """Garantia S19 vista da janela: o escopo e o que a lista mostra.

    A ferramenta ja seguia o filtro de origem; passa a seguir o de ARQUIVO e a
    deixar as verificadas de fora — salvo no filtro "Verificadas", e mesmo ai
    depois de perguntar.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        self.arquivo = str(Path(self.base) / "cap01.pgn")
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in ("A primeiro", "B segundo"):
            save_translation(cur, texto, f"T {texto}", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", ["A primeiro", "B segundo"], "en")
        record_occurrences(cur, self.arquivo, [(1, 1, 1, "A primeiro")], ids)
        conn.commit()
        conn.close()

        self.chamadas = []
        self.addCleanup(
            setattr, edit_window, "apply_automatic_rules_to_database",
            edit_window.apply_automatic_rules_to_database,
        )
        edit_window.apply_automatic_rules_to_database = (
            lambda app, **kwargs: self.chamadas.append(kwargs)
        )

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def usar_arquivo(self, caminho):
        for rotulo, valor in self.editor.file_options.items():
            if valor == caminho:
                self.editor.file_menu.set(rotulo)
                break
        else:
            self.fail(f"{caminho} nao esta no menu")
        self.editor.change_file_filter()
        self.pump()

    def test_by_default_the_tool_gets_no_file_and_no_verified_rows(self):
        self.click(self.editor.btn_apply_auto)
        self.assertEqual(len(self.chamadas), 1)
        self.assertIsNone(self.chamadas[0]["source_file"])
        self.assertFalse(self.chamadas[0]["include_verified"])
        self.assertEqual(self.dialogs.calls, [], "nao ha o que perguntar fora de Verificadas")

    def test_the_chosen_file_travels_with_the_call(self):
        self.usar_arquivo(self.arquivo)
        self.click(self.editor.btn_apply_auto)
        self.assertEqual(self.chamadas[0]["source_file"], self.arquivo)

    def test_in_the_verified_filter_it_asks_and_yes_includes_them(self):
        self.dialogs.askyesnocancel_result = True
        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()

        self.click(self.editor.btn_apply_auto)

        self.assertEqual(self.dialogs.titles("askyesnocancel"), ["Aplicar automáticas"])
        self.assertIn("JÁ VERIFICADAS", self.dialogs.messages("askyesnocancel")[0])
        self.assertTrue(self.chamadas[0]["include_verified"])

    def test_in_the_verified_filter_no_keeps_the_pending_scope(self):
        self.dialogs.askyesnocancel_result = False
        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()

        self.click(self.editor.btn_apply_auto)

        self.assertEqual(len(self.chamadas), 1)
        self.assertFalse(self.chamadas[0]["include_verified"])

    def test_in_the_verified_filter_cancel_does_nothing(self):
        self.dialogs.askyesnocancel_result = None
        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()

        self.click(self.editor.btn_apply_auto)

        self.assertEqual(self.chamadas, [])


class GlossaryPromotionPreviewTests(EditorWindowTestCase):
    """Garantia S20 no editor de glossario: gravar como `automatic` mede antes.

    A medicao em si (numero, amostra, thread) e testada em `test_core`; aqui o
    que importa e a LIGACAO: a janela passa pela previa nos casos certos, e so
    grava quando a resposta e sim.
    """

    module = glossary_editor

    ENTRIES = [
        ("rook", "torre", "suggestion"),
        ("pawn", "peao", "automatic"),
    ]

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries(self.ENTRIES, self.glossary_path, create_backup=False)

        self.previas = []
        self.resposta = True
        self.addCleanup(
            setattr, glossary_editor, "preview_automatic_rule_impact",
            glossary_editor.preview_automatic_rule_impact,
        )

        def previa(app, entry, parent=None, on_decision=None):
            self.previas.append(entry)
            on_decision(self.resposta)

        glossary_editor.preview_automatic_rule_impact = previa
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def entries_on_disk(self):
        return load_glossary_entry_details(self.glossary_path, deduplicate=False)

    def test_type_filter_shows_only_automatic_rules_and_is_saved(self):
        self.editor.type_filter_text.set("Automática")
        self.editor.restart_at_first_page()
        self.assertEqual(self.editor.state.filtered_indices, [1])
        self.assertEqual(self.editor.settings["glossary_editor"]["type_filter"], "Automática")

    def test_hidden_selection_is_identified_when_filter_changes(self):
        self.click(self.row_for("rook"))
        self.editor.type_filter_text.set("Automática")
        self.editor.restart_at_first_page()
        self.assertIn("fora do filtro", self.editor.list_count_label.cget("text"))
        self.assertEqual(self.editor.current_pair(), ("rook", "torre"))
        self.editor.select_entry(1)
        self.assertNotIn("fora do filtro", self.editor.list_count_label.cget("text"))

    def test_prefilled_entry_clears_type_filter(self):
        self.editor.type_filter_text.set("Automática")
        self.editor.scope_filter_text.set("Somente específicos")
        self.editor.start_prefilled_entry("bishop", "bispo")
        self.assertEqual(self.editor.type_filter_text.get(), "Todos os tipos")
        self.assertEqual(self.editor.scope_filter_text.get(), "Todos os escopos")

    def test_scope_filter_is_saved_and_can_be_cleared(self):
        self.editor.scope_filter_text.set("Somente específicos")
        self.editor.restart_at_first_page()
        self.assertEqual(self.editor.state.filtered_indices, [])
        self.assertEqual(self.editor.settings["glossary_editor"]["scope_filter"], "Somente específicos")
        self.editor.clear_all_filters()
        self.assertEqual(len(self.editor.state.filtered_indices), 2)

    def test_priority_filter_is_saved_and_cleared(self):
        self.editor.priority_filter_text.set("Prioridade positiva")
        self.editor.apply_filter()
        self.assertEqual(self.editor.settings["glossary_editor"]["priority_filter"], "Prioridade positiva")
        self.editor.clear_all_filters()
        self.assertEqual(self.editor.priority_filter_text.get(), "Todas as prioridades")

    def test_pair_filter_resets_when_the_destination_is_removed(self):
        self.editor.scope_filter_text.set("Compatíveis com o par atual")
        self.editor.restart_at_first_page()
        self.app.target_language.set("")
        self.assertEqual(self.editor.scope_filter_text.get(), "Todos os escopos")

    def test_compare_pending_button_uses_database_without_saving_draft(self):
        conn = initialize_database(self.app.output_db)
        save_translation(conn.cursor(), "p", "pawn", "pt", "en")
        conn.commit()
        conn.close()
        self.app.source_language = tk.StringVar(value="en")
        self.click(self.row_for("pawn"))
        self.set_text(self.texts()[1], "peão")
        def run(_parent, _title, work, on_success=None, **_kwargs):
            task = types.SimpleNamespace(cancelado=lambda: False, report=lambda *_args: None)
            on_success(work(task))
        with unittest.mock.patch.object(glossary_editor, "run_with_progress", side_effect=run), \
             unittest.mock.patch.object(glossary_editor.messagebox, "showinfo") as dialog:
            self.click(self.editor.btn_compare_pending)
        self.assertIn("1 de 1", dialog.call_args.args[1])
        self.assertIn("peao", dialog.call_args.args[1])
        self.assertIn("peão", dialog.call_args.args[1])
        self.assertIn(("pawn", "peao", "automatic", 0, ""), self.entries_on_disk())

    def tipos_em_disco(self):
        return {(orig, new): tipo for orig, new, tipo, _p, _s in self.entries_on_disk()}

    def row_for(self, needle):
        widget = self.button_containing(needle)
        self.assertIsNotNone(widget, f"linha {needle!r} nao encontrada")
        return widget

    def test_promoting_a_suggestion_measures_and_writes_on_yes(self):
        self.click(self.row_for("rook"))
        self.editor.rule_type_text.set("Automática")
        self.editor.mark_dirty()
        self.pump()

        self.click(self.button("Salvar"))

        self.assertEqual(self.previas, [("rook", "torre", "automatic", 0, "")])
        self.assertEqual(self.tipos_em_disco()[("rook", "torre")], "automatic")

    def test_declining_the_preview_writes_nothing_and_keeps_the_form_dirty(self):
        self.resposta = False
        self.click(self.row_for("rook"))
        inst = self.editor
        inst.rule_type_text.set("Automática")
        inst.mark_dirty()
        self.pump()

        self.click(self.button("Salvar"))

        self.assertEqual(len(self.previas), 1)
        self.assertEqual(self.tipos_em_disco()[("rook", "torre")], "suggestion")
        self.assertTrue(inst.state.dirty, "recusar a promocao nao pode 'salvar' o formulario")
        self.assertIn("nada foi gravado", inst.msg_label.cget("text"))

    def test_changing_automatic_priority_measures_before_saving(self):
        self.click(self.row_for("pawn"))
        inst = self.editor
        inst.priority_text.set("5")
        inst.mark_dirty()
        self.pump()

        self.click(self.button("Salvar"))

        self.assertEqual(self.previas, [("pawn", "peao", "automatic", 5, "")])
        self.assertIn(("pawn", "peao", "automatic", 5, ""), self.entries_on_disk())

    def test_declining_automatic_scope_change_preserves_the_existing_rule(self):
        self.resposta = False
        self.click(self.row_for("pawn"))
        self.editor.scope_text.set("en>pt")
        self.editor.mark_dirty()
        self.pump()
        self.click(self.button("Salvar"))
        self.assertEqual(self.previas, [("pawn", "peao", "automatic", 0, "en>pt")])
        self.assertIn(("pawn", "peao", "automatic", 0, ""), self.entries_on_disk())
        self.assertTrue(self.editor.state.dirty)

    def test_changing_the_text_of_an_automatic_rule_measures_again(self):
        self.click(self.row_for("pawn"))
        self.set_text(self.texts()[1], "peão")
        self.pump()

        self.click(self.button("Salvar"))

        self.assertEqual(self.previas, [("pawn", "peão", "automatic", 0, "")])

    def test_saving_a_suggestion_never_measures(self):
        self.click(self.row_for("rook"))
        self.set_text(self.texts()[1], "a torre")
        self.click(self.button("Salvar"))
        self.assertEqual(self.previas, [])
        self.assertIn(("rook", "a torre", "suggestion", 0, ""), self.entries_on_disk())

    def test_save_as_new_with_the_automatic_type_measures(self):
        self.click(self.button("Nova entrada"))
        self.set_text(self.texts()[0], "bishop")
        self.set_text(self.texts()[1], "bispo")
        inst = self.editor
        inst.rule_type_text.set("Automática")
        self.pump()

        self.click(self.button("Salvar como nova"))

        self.assertEqual(self.previas, [("bishop", "bispo", "automatic", 0, "")])
        self.assertEqual(self.tipos_em_disco()[("bishop", "bispo")], "automatic")

class EditorOpenedOnARunTests(EditorWindowTestCase):
    """"Revisar as pendentes desta execucao" chega ao editor (ROADMAP 28.10).

    A janela principal so passa tres valores; o que importa aqui e que os tres
    CHEGAM aos filtros — e nao que a chamada foi feita, que e o teste do outro
    lado, em `test_main_window`.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        self.arquivo = str(Path(self.base) / "cap01.pgn")
        self.outro = str(Path(self.base) / "cap02.pgn")
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in ("A um", "B dois"):
            save_translation(cur, texto, f"T {texto}", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", ["A um", "B dois"], "en")
        record_occurrences(cur, self.arquivo, [(1, 1, 1, "A um")], ids)
        record_occurrences(cur, self.outro, [(1, 1, 1, "B dois")], ids)
        # Uma verificada, para "Pendentes" ter o que esconder.
        set_translation_verified_by_id(cur, ids["A um"], True)
        save_translation(cur, "C tres", "T C tres", "pt", "en")
        outros = resolve_comment_ids(cur, "pt", ["C tres"], "en")
        record_occurrences(
            cur, self.arquivo,
            [(1, 1, 1, "A um"), (2, 1, 2, "C tres")],
            {**ids, **outros},
        )
        conn.commit()
        conn.close()

    def test_opening_without_arguments_still_opens_as_it_always_did(self):
        editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.assertIsNone(editor.selected_source_file())
        self.assertEqual(editor.status_segment.get(), "Todas")

    def test_the_three_values_reach_the_filters(self):
        editor = edit_window.open_translation_editor(
            self.app,
            source_file=self.arquivo,
            status_filter="Pendentes",
            target_language="pt",
        )
        self.pump()
        self.assertEqual(editor.selected_source_file(), self.arquivo)
        self.assertEqual(editor.status_segment.get(), "Pendentes")
        self.assertEqual(editor.lang, "pt")

    def test_opening_with_explicit_source_language_filters_first_page(self):
        editor = edit_window.open_translation_editor(
            self.app, source_file=self.arquivo, target_language="pt", source_language="en", status_filter="Pendentes"
        )
        self.pump()
        self.assertEqual(editor.selected_source_language(), "en")
        self.assertEqual(editor.selected_source_file(), self.arquivo)
        self.assertEqual([row[1] for row in editor.state.rows], ["C tres"])

    def test_opening_with_unknown_source_filters_only_unknown(self):
        editor = edit_window.open_translation_editor(self.app, target_language="pt", source_language="")
        self.pump()
        self.assertEqual(editor.selected_source_language(), "")

    def test_the_run_target_wins_over_the_radio_of_the_main_window(self):
        """O usuario pode ter mudado o radio depois; a revisao e do que foi gravado."""
        self.app.target_language.set("it")
        editor = edit_window.open_translation_editor(self.app, target_language="pt")
        self.pump()
        self.assertEqual(editor.lang, "pt")
        self.assertIn("pt", editor.win.title())

    def test_the_first_page_already_obeys_them(self):
        """Os filtros entram ANTES da primeira pagina, e nao depois."""
        editor = edit_window.open_translation_editor(
            self.app, source_file=self.arquivo, status_filter="Pendentes"
        )
        self.pump()
        self.assertEqual([linha[1] for linha in editor.state.rows], ["C tres"])

    def test_an_unknown_status_falls_back_instead_of_breaking(self):
        editor = edit_window.open_translation_editor(self.app, status_filter="Inventado")
        self.pump()
        self.assertEqual(editor.status_segment.get(), "Todas")

    def test_a_file_that_is_no_longer_there_falls_back_to_all_files(self):
        editor = edit_window.open_translation_editor(
            self.app, source_file=str(Path(self.base) / "sumiu.pgn")
        )
        self.pump()
        self.assertIsNone(editor.selected_source_file())


class KeyboardSuggestionAndBatchTests(EditorWindowTestCase):
    """Garantia F29 (ROADMAP 28.9, itens 1 a 3): tres gestos que custavam o mouse.

    `Alt+N` aplica a sugestao N; a sugestao selecionada e realcada no texto,
    no trecho que "Aplicar selecionada" vai trocar; `Ctrl+M` marca a linha
    aberta para o lote. A conferencia "todo bind esta na lista do ?" e a de
    F18, que ja existe e passou a aceitar uma tupla de sequencias por rotulo.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "the rook and the bishop", "a torre e o bispo e a torre", "pt", "en")
        save_translation(cur, "the queen", "a dama", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win
        self.editor.select_index(0)
        self.editor.glossary = [
            ("torre", "TORRE", "sugestão"),
            ("bispo", "BISPO", "sugestão"),
        ]
        self.editor.refresh_suggestions()
        self.pump()

    def faixas(self, tag):
        texto = self.editor.trans_text
        marcas = texto.tag_ranges(tag)
        return [texto.get(marcas[i], marcas[i + 1]) for i in range(0, len(marcas), 2)]

    # ------------------------------------------------------------ Alt+N

    def test_alt_n_applies_the_nth_suggestion(self):
        self.editor.apply_suggestion_number(2)
        self.pump()
        self.assertIn("BISPO", self.editor.draft_text())
        self.assertNotIn("TORRE", self.editor.draft_text())

    def test_the_alt_keys_are_bound_on_the_window(self):
        ligadas = {str(s) for s in self.win.bind()}
        for n in range(1, 10):
            self.assertIn(f"<Alt-Key-{n}>", ligadas)

    def test_alt_n_without_that_suggestion_says_so(self):
        antes = self.editor.draft_text()
        self.editor.apply_suggestion_number(7)
        self.pump()
        self.assertEqual(self.editor.draft_text(), antes)
        self.assertIn("sugestão 7", self.editor.msg_label.cget("text"))

    def test_the_suggestion_buttons_carry_their_number(self):
        """O atalho tem de estar onde a sugestao esta, e nao so no dialogo do ?."""
        rotulos = [b.cget("text") for b in self.editor.suggestion_buttons]
        self.assertTrue(rotulos[0].startswith("1. "), rotulos[0])
        self.assertTrue(rotulos[1].startswith("2. "), rotulos[1])

    def test_the_tenth_suggestion_has_no_number(self):
        self.editor.set_translation_text(" ".join(f"palavra{n}" for n in range(12)))
        self.editor.glossary = [(f"palavra{n}", f"P{n}", "sugestão") for n in range(12)]
        self.editor.refresh_suggestions()
        self.pump()
        rotulos = [b.cget("text") for b in self.editor.suggestion_buttons]
        self.assertEqual(len(rotulos), 12)
        self.assertTrue(rotulos[8].startswith("9. "))
        self.assertTrue(rotulos[9].startswith('"'), rotulos[9])

    # ------------------------------------------------------- o realce

    def test_selecting_a_suggestion_highlights_only_the_match_it_will_replace(self):
        """`apply_one` troca o PRIMEIRO casamento; o realce nao pode prometer dois."""
        self.editor.select_suggestion(0)
        self.pump()
        self.assertEqual(self.faixas("glossary_selected"), ["torre"])
        self.assertEqual(len(self.faixas("glossary_hit")), 3, "os acertos comuns continuam")

    def test_changing_the_selection_moves_the_highlight(self):
        self.editor.select_suggestion(0)
        self.editor.select_suggestion(1)
        self.pump()
        self.assertEqual(self.faixas("glossary_selected"), ["bispo"])

    def test_refreshing_the_suggestions_clears_the_highlight(self):
        self.editor.select_suggestion(0)
        self.editor.refresh_suggestions()
        self.pump()
        self.assertEqual(self.faixas("glossary_selected"), [])

    def test_the_highlight_sits_above_the_common_hit_and_below_the_current_find(self):
        texto = self.editor.trans_text
        nomes = list(texto.tag_names())
        self.assertLess(nomes.index("glossary_hit"), nomes.index("glossary_selected"))
        self.assertLess(nomes.index("find_match"), nomes.index("glossary_selected"))
        self.assertLess(nomes.index("glossary_selected"), nomes.index("find_current"))

    def test_the_highlight_follows_the_theme(self):
        """Tk puro nao segue o tema sozinho (F18): a repintura tem de conhecer a tag."""
        texto = self.editor.trans_text
        self.editor.selected_hit_bg = "#123456"
        self.editor.read_theme_colors = lambda: None
        self.editor.apply_theme_colors()
        self.assertEqual(texto.tag_cget("glossary_selected", "background"), "#123456")

    # ------------------------------------------------------------ Ctrl+M

    def test_ctrl_m_marks_the_open_row_and_the_checkbox_follows(self):
        row_id = self.editor.current["id"]
        self.editor.toggle_current_row_selection()
        self.pump()
        self.assertIn(row_id, self.editor.state.selected_ids)
        self.assertTrue(self.editor.row_checkboxes[0].selection_var.get())
        self.assertIn("marcada", self.editor.msg_label.cget("text"))

    def test_ctrl_m_again_unmarks(self):
        self.editor.toggle_current_row_selection()
        self.editor.toggle_current_row_selection()
        self.pump()
        self.assertEqual(self.editor.state.selected_ids, set())
        self.assertFalse(self.editor.row_checkboxes[0].selection_var.get())

    def test_ctrl_m_without_an_open_row_explains(self):
        self.editor.clear_current()
        self.editor.toggle_current_row_selection()
        self.pump()
        self.assertEqual(self.editor.state.selected_ids, set())
        self.assertIn("Selecione", self.editor.msg_label.cget("text"))

    def test_ctrl_m_reaches_the_window_from_inside_the_text(self):
        """O `Text` liga `<Control-KeyPress>` a nada, entao a janela recebe."""
        self.editor.trans_text.focus_set()
        self.pump()
        antes = self.editor.draft_text()
        self.win.event_generate("<Control-m>")
        self.pump()
        self.assertEqual(self.editor.draft_text(), antes, "Ctrl+M nao pode inserir nada")
        self.assertIn(self.editor.current["id"], self.editor.state.selected_ids)

    def test_the_row_checkbox_is_32_px(self):
        marca = self.editor.row_checkboxes[0]
        self.assertEqual(marca.cget("checkbox_width"), edit_window.ROW_CHECKBOX_SIZE)
        self.assertEqual(marca.cget("checkbox_height"), edit_window.ROW_CHECKBOX_SIZE)
        self.assertEqual(edit_window.ROW_CHECKBOX_SIZE, 32)


class DiscardUnreviewedInTheEditorTests(EditorWindowTestCase):
    """Garantia Z4 vista da janela: o botao, a guarda T5 e o que a lista faz depois.

    O criterio e a orquestracao (backup, palavra, cache) tem teste em
    `test_core`; aqui a ferramenta e substituida por uma funcao que registra o
    que recebeu e responde o que o teste mandar — o que interessa e a LIGACAO.
    """

    module = edit_window

    def setUp(self):
        super().setUp()
        self.arquivo = str(Path(self.base) / "cap01.pgn")
        self.outro = str(Path(self.base) / "cap02.pgn")
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        textos = ["A primeiro", "B segundo", "C terceiro"]
        for texto in textos:
            save_translation(cur, texto, f"T {texto}", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", textos, "en")
        record_occurrences(
            cur, self.arquivo, [(n + 1, 1, n + 1, t) for n, t in enumerate(textos)], ids
        )
        save_translation(cur, "D outro", "T D outro", "pt", "en")
        outros = resolve_comment_ids(cur, "pt", ["D outro"], "en")
        record_occurrences(cur, self.outro, [(1, 1, 1, "D outro")], outros)
        conn.commit()
        conn.close()

        self.chamadas = []
        self.apagar_de_verdade = False
        self.addCleanup(
            setattr, edit_window, "discard_unreviewed_translations",
            edit_window.discard_unreviewed_translations,
        )

        def ferramenta(app, source_file, target_language, source_language=None,
                       parent=None, on_finish=None):
            self.chamadas.append({
                "source_file": source_file,
                "target_language": target_language,
                "source_language": source_language,
                "parent": parent,
            })
            apagadas = None
            if self.apagar_de_verdade:
                conn = initialize_database(app.output_db)
                apagadas = discard_unreviewed_file_translations(
                    conn.cursor(), source_file, target_language, source_language
                )
                conn.commit()
                conn.close()
            if on_finish is not None:
                on_finish(apagadas)

        edit_window.discard_unreviewed_translations = ferramenta

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def usar_arquivo(self, caminho):
        for rotulo, valor in self.editor.file_options.items():
            if valor == caminho:
                self.editor.file_menu.set(rotulo)
                break
        else:
            self.fail(f"{caminho} nao esta no menu")
        self.editor.change_file_filter()
        self.pump()

    def test_the_button_is_disabled_until_a_file_is_chosen(self):
        self.assertEqual(self.editor.btn_discard_unreviewed.cget("state"), "disabled")
        self.usar_arquivo(self.arquivo)
        self.assertEqual(self.editor.btn_discard_unreviewed.cget("state"), "normal")
        self.editor.file_menu.set(edit_window.FILE_FILTER_ALL)
        self.editor.change_file_filter()
        self.pump()
        self.assertEqual(self.editor.btn_discard_unreviewed.cget("state"), "disabled")

    def test_the_button_is_red_like_the_zerar_buttons(self):
        self.assertEqual(
            self.editor.btn_discard_unreviewed.cget("fg_color"),
            editor_common.DESTRUCTIVE_COLOR,
        )

    def test_without_a_file_the_method_explains_and_calls_nothing(self):
        self.editor.discard_unreviewed_in_file()
        self.pump()
        self.assertEqual(self.chamadas, [])
        self.assertIn("Arquivo", self.editor.msg_label.cget("text"))

    def test_the_file_the_pair_and_the_window_travel_with_the_call(self):
        self.usar_arquivo(self.arquivo)
        self.click(self.editor.btn_discard_unreviewed)
        self.assertEqual(len(self.chamadas), 1)
        self.assertEqual(self.chamadas[0]["source_file"], self.arquivo)
        self.assertEqual(self.chamadas[0]["target_language"], "pt")
        self.assertEqual(self.chamadas[0]["parent"], self.win)

    def test_it_does_not_run_during_a_translation(self):
        """Garantia T5: e uma escrita em massa, e o worker pode estar neste arquivo."""
        self.usar_arquivo(self.arquivo)
        self.app.is_processing = True
        self.click(self.editor.btn_discard_unreviewed)
        self.assertEqual(self.chamadas, [])
        self.assertEqual(len(self.dialogs.messages("info")), 1)
        self.assertIn("tradução em andamento", self.dialogs.messages("info")[0])

    def test_after_discarding_the_list_is_rebuilt_and_the_file_leaves_the_menu(self):
        """Todas as linhas do capitulo eram da maquina: ele deixa de ser uma obra."""
        self.apagar_de_verdade = True
        self.usar_arquivo(self.arquivo)
        self.assertEqual(len(self.editor.state.rows), 3)

        self.click(self.editor.btn_discard_unreviewed)

        self.assertEqual(self.editor.file_menu.get(), edit_window.FILE_FILTER_ALL)
        self.assertEqual(
            [linha[1] for linha in self.editor.state.rows], ["D outro"]
        )
        self.assertEqual(self.editor.current["orig"], "D outro")
        self.assertIn("3 traducao(oes) descartada(s)", self.editor.msg_label.cget("text"))

    def test_a_kept_row_keeps_the_file_in_the_menu(self):
        self.apagar_de_verdade = True
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        ids = resolve_comment_ids(cur, "pt", ["B segundo"], "en")
        update_translation_by_id(cur, ids["B segundo"], "T revisada", history_action="edit")
        conn.commit()
        conn.close()
        self.usar_arquivo(self.arquivo)

        self.click(self.editor.btn_discard_unreviewed)

        self.assertEqual(self.editor.selected_source_file(), self.arquivo)
        self.assertEqual([linha[1] for linha in self.editor.state.rows], ["B segundo"])

    def test_nothing_discarded_leaves_the_list_as_it_was(self):
        self.usar_arquivo(self.arquivo)
        antes = [linha[0] for linha in self.editor.state.rows]
        self.click(self.editor.btn_discard_unreviewed)
        self.assertEqual([linha[0] for linha in self.editor.state.rows], antes)

    def test_the_button_is_whole_inside_the_bar_at_the_minimum_width(self):
        """A mesma medicao de "Trocas repetidas": a faixa da lista tem 320 px."""
        cancel_pending_after(self.win)
        self.editor.list_tools_collapsed = False
        self.editor.update_list_tools()
        self.win.geometry(f"{edit_window.MIN_WIDTH}x{edit_window.MIN_HEIGHT}+3000+3000")
        self.win.deiconify()
        self.pump()
        self.editor.restore_pane_positions()
        self.pump()
        self.editor.main_pane.sash_place(0, edit_window.LIST_PANE_MIN, 0)
        self.pump()
        self.pump()
        botao = self.editor.btn_discard_unreviewed
        faixa = botao.master.winfo_width()
        fim = botao.winfo_x() + botao.winfo_width()
        self.assertGreater(botao.winfo_width(), 1)
        self.assertLessEqual(fim, faixa, f"o botao termina em {fim} numa faixa de {faixa}")
        self.assertGreaterEqual(
            self.editor.file_menu.winfo_width(), 100, "o botao esmagou o menu de arquivo"
        )


class RepeatedEditsWindowTests(EditorWindowTestCase):
    """Garantia S21 na janela de verdade: a lista, a coluna "regra" e o botao."""

    module = edit_window

    def setUp(self):
        super().setUp()
        self.arquivo = str(Path(self.base) / "livro.pgn")
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries([("rook", "torre", "suggestion")], self.glossary_path, create_backup=False)

        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        textos = [f"line {n}" for n in range(6)]
        for texto in textos:
            save_translation(cur, texto, f"a troca {texto}", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", textos, "en")
        record_occurrences(
            cur, self.arquivo,
            [(n + 1, 1, n + 1, texto) for n, texto in enumerate(textos)],
            ids,
        )
        # Cinco edicoes humanas com a mesma troca; a sexta linha fica intacta.
        for texto in textos[:5]:
            update_translation_by_id(
                cur, ids[texto], f"a qualidade {texto}", history_action="edit"
            )
        conn.commit()
        conn.close()
        self.ids = ids

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = self.editor.win

    def usar_arquivo(self, caminho):
        for rotulo, valor in self.editor.file_options.items():
            if valor == caminho:
                self.editor.file_menu.set(rotulo)
                break
        else:
            self.fail(f"{caminho} nao esta no menu")
        self.editor.change_file_filter()
        self.pump()

    def abrir(self):
        self.usar_arquivo(self.arquivo)
        janela = self.editor.open_repeated_edits_window()
        self.pump()
        self.assertIsNotNone(janela, "a janela nao abriu")
        return janela

    def rotulos(self, janela):
        return [b.cget("text") for b in janela.buttons]

    def test_palette_copies_summary_and_reuses_window(self):
        janela = self.abrir()
        self.assertTrue(janela.win.bind("<Control-k>"))
        janela.command_palette_button.invoke()
        self.pump()
        palette = janela.command_palette
        palette.query.set("copiar resumo")
        self.pump()
        janela.open_command_palette()
        self.assertIs(janela.command_palette, palette)
        palette.execute()
        self.pump()
        text = self.root.clipboard_get()
        self.assertIn("troca", text)
        self.assertIn("qualidade", text)
        self.assertIn("5", text)

    def test_palette_navigates_and_resumes_filtered_deferred_items(self):
        janela = self.abrir()
        template = janela.items[0]
        janela.all_items = [dict(template, old=f"troca {i:03}") for i in range(85)]
        janela.reset_candidate_filter()
        janela.command_palette_button.invoke()
        self.pump()
        palette = janela.command_palette
        palette.query.set("última página")
        self.pump()
        self.assertEqual([item.id for item in palette.items], ["last_page"])
        palette.execute()
        self.pump()
        self.assertEqual(janela.page_index, 2)

        janela.refresh()
        self.click(janela.btn_defer)
        self.assertFalse(janela.items)
        janela.command_palette_button.invoke()
        self.pump()
        palette = janela.command_palette
        palette.query.set("retomar adiadas da lista")
        self.pump()
        palette.execute()
        self.pump()
        self.assertTrue(janela.items)
        self.assertFalse(janela.items[0]["deferred"])
    def test_clear_candidate_filters_preserves_sort_and_data(self):
        janela = self.abrir()
        before = list(janela.all_items)
        janela.search_var.set("ausente")
        janela.uncovered_var.set(True)
        janela.show_ignored_var.set(True)
        janela.only_ignored_var.set(True)
        janela.frequency_var.set("Ao menos 10 ocorrências")
        janela.sort_var.set("Mais comentários")
        self.click(janela.btn_clear_filters)
        self.assertEqual(janela.search_var.get(), "")
        self.assertFalse(janela.uncovered_var.get())
        self.assertFalse(janela.show_ignored_var.get())
        self.assertFalse(janela.only_ignored_var.get())
        self.assertEqual(janela.frequency_var.get(), "Todas as frequências")
        self.assertEqual(janela.sort_var.get(), "Mais comentários")
        self.assertEqual(janela.all_items, before)
        self.assertTrue(janela.items)
        self.assertTrue(janela.win.bind("<Alt-Right>"))

    def test_restore_button_only_enables_for_matching_ignored_candidates(self):
        janela = self.abrir()
        janela.all_items[0]["ignored"] = True
        janela.apply_candidate_filter()
        self.assertEqual(janela.btn_restore_ignored.cget("state"), "normal")
        janela.search_var.set("nao-corresponde")
        self.assertEqual(janela.btn_restore_ignored.cget("state"), "disabled")
        janela.search_var.set("")
        self.assertEqual(janela.btn_restore_ignored.cget("state"), "normal")

    def test_catalog_change_during_preview_does_not_add_or_apply_candidate(self):
        from tradutor_pgn import repeated_edits_window
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        janela = self.abrir()
        pending = []
        applied = []
        with unittest.mock.patch.object(repeated_edits_window, "preview_automatic_rule_impact", side_effect=lambda *args, **kwargs: pending.append(kwargs["on_decision"])), unittest.mock.patch.object(repeated_edits_window, "apply_automatic_rules_to_database", side_effect=lambda *args, **kwargs: applied.append(kwargs)):
            janela.create_automatic_rule()
            janela.catalog.add(GlossaryEntryDraft("queen", "dama"), janela.snapshot.catalog_revision)
            pending[0](True)
        self.assertEqual([entry.original_text for entry in janela.catalog.list_entries().entries], ["rook", "queen"])
        self.assertEqual(applied, [])
        self.assertEqual(len(janela.snapshot.entries), 2)
        self.assertTrue(self.dialogs.messages("warning"))

    def test_deferral_during_preview_blocks_automatic_creation_and_application(self):
        from tradutor_pgn.curation_state import candidate_key, set_deferred
        janela = self.abrir()
        item = janela.current_item()
        key = candidate_key(janela.source_file, janela.source_language, janela.target_language,
                            item["old"], item["new"])
        before = janela.catalog.list_entries().catalog_revision
        pending, applied = [], []
        with unittest.mock.patch.object(repeated_edits_window, "preview_automatic_rule_impact", side_effect=lambda *args, **kwargs: pending.append(kwargs["on_decision"])), unittest.mock.patch.object(repeated_edits_window, "apply_automatic_rules_to_database", side_effect=lambda *args, **kwargs: applied.append(kwargs)):
            janela.create_automatic_rule()
            set_deferred(key, True)
            pending[0](True)
        self.assertEqual(janela.catalog.list_entries().catalog_revision, before)
        self.assertEqual(applied, [])
        self.assertTrue(self.dialogs.messages("warning"))

    def test_unreadable_catalog_disables_candidate_creation(self):
        janela = self.abrir()
        with unittest.mock.patch.object(janela.catalog, "list_entries", side_effect=OSError("catálogo indisponível")):
            janela.refresh()
        self.assertIsNone(janela.snapshot)
        self.assertEqual(janela.btn_create.cget("state"), "disabled")
        self.assertEqual(janela.btn_suggest.cget("state"), "disabled")
        self.assertEqual(janela.btn_ignore.cget("state"), "disabled")
        self.assertTrue(self.dialogs.messages("error"))

    def test_create_suggestion_does_not_modify_existing_translations(self):
        janela = self.abrir()
        conn = initialize_database(self.db_path)
        before = conn.execute("SELECT id, translated_comment FROM comments ORDER BY id").fetchall()
        conn.close()
        self.click(janela.btn_suggest)
        entries = janela.catalog.list_entries().entries
        self.assertTrue(any(e.original_text == "troca" and e.replacement_text == "qualidade"
                            and e.rule_type == "suggestion" and e.scope == "pt" for e in entries))
        conn = initialize_database(self.db_path)
        after = conn.execute("SELECT id, translated_comment FROM comments ORDER BY id").fetchall()
        conn.close()
        self.assertEqual(before, after)

    def test_filtering_candidates_preserves_data_and_restores_the_list(self):
        janela = self.abrir()
        self.assertTrue(janela.items)
        before = list(janela.items)
        janela.search_var.set("termo inexistente")
        self.pump()
        self.assertEqual(janela.items, [])
        self.assertEqual(janela.btn_suggest.cget("state"), "disabled")
        janela.search_var.set("")
        self.pump()
        self.assertEqual(janela.items, before)

    def test_ignored_candidate_can_be_restored_without_changing_glossary(self):
        janela = self.abrir()
        before = [(e.stable_id, e.revision) for e in janela.catalog.list_entries().entries]
        self.click(janela.btn_ignore)
        self.assertEqual(janela.items, [])
        janela.show_ignored_var.set(True)
        janela.apply_candidate_filter()
        self.assertTrue(janela.items[0]["ignored"])
        self.assertEqual(janela.btn_suggest.cget("state"), "disabled")
        self.click(janela.btn_ignore)
        self.assertFalse(janela.items[0]["ignored"])
        self.assertEqual([(e.stable_id, e.revision) for e in janela.catalog.list_entries().entries], before)

    @needs_room
    def test_curation_buttons_fit_at_minimum_width(self):
        janela = self.abrir()
        janela.win.geometry("760x400+3000+3000")
        botoes = (janela.btn_create, janela.btn_suggest, janela.btn_ignore, janela.btn_example, janela.btn_defer)
        # Na suite inteira, numa area de trabalho oculta, um `pump()` so media
        # antes do mapeamento: largura 1, e o teste falhava sem defeito nenhum.
        self.pump_until(lambda: all(b.winfo_width() > 1 for b in botoes))
        for button in (janela.btn_create, janela.btn_suggest, janela.btn_ignore, janela.btn_example):
            self.assertGreater(button.winfo_width(), 1)
            self.assertLessEqual(button.winfo_x() + button.winfo_width(), button.master.winfo_width())
        self.assertGreater(janela.btn_defer.winfo_width(), 1)
        self.assertLessEqual(janela.btn_defer.winfo_x() + janela.btn_defer.winfo_width(), janela.btn_defer.master.winfo_width())
        lista = janela.rows_frame._parent_frame
        self.assertGreater(lista.winfo_height(), 40, "a lista precisa permanecer visível")
        for button in (janela.btn_create, janela.btn_ignore, janela.btn_defer):
            self.assertLessEqual(
                button.winfo_rooty() + button.winfo_height(),
                janela.win.winfo_rooty() + janela.win.winfo_height(),
                "o botão precisa permanecer dentro da janela",
            )

    def test_curation_paging_keeps_later_candidates_accessible(self):
        janela = self.abrir()
        template = janela.items[0]
        janela.all_items = [dict(template, old=f"troca {i:03}") for i in range(85)]
        janela.reset_candidate_filter()
        self.assertEqual(len(janela.items), 40)
        self.click(janela.btn_next)
        self.assertEqual(janela.items[0]["old"], "troca 040")
        self.click(janela.btn_next)
        self.assertEqual(len(janela.items), 5)
        self.assertEqual(janela.items[-1]["old"], "troca 084")

    def test_restore_ignored_list_brings_back_hidden_candidates(self):
        janela = self.abrir()
        self.click(janela.btn_ignore)
        self.assertEqual(janela.items, [])
        self.assertEqual(janela.btn_restore_ignored.cget("state"), "normal")
        self.click(janela.btn_restore_ignored)
        self.assertTrue(janela.items)
        self.assertFalse(janela.items[0]["ignored"])

    def test_deferred_candidate_is_hidden_and_can_be_resumed_without_creating_rule(self):
        janela = self.abrir()
        before = janela.catalog.list_entries().catalog_revision
        self.click(janela.btn_defer)
        self.assertEqual(janela.items, [])
        self.assertEqual(janela.btn_restore_deferred.cget("state"), "normal")
        janela.only_deferred_var.set(True)
        janela.reset_candidate_filter()
        self.pump()
        self.assertTrue(janela.items[0]["deferred"])
        self.assertEqual(janela.btn_create.cget("state"), "disabled")
        self.assertEqual(janela.btn_suggest.cget("state"), "disabled")
        self.assertIn("adiada", janela.buttons[0].cget("text"))
        self.click(janela.btn_defer)
        self.assertEqual(janela.items, [])
        self.assertEqual(janela.catalog.list_entries().catalog_revision, before)

    def test_show_deferred_combines_active_and_deferred_without_changing_decisions(self):
        janela = self.abrir()
        template = janela.items[0]
        janela.all_items = [dict(template, old="ativa", deferred=False),
                            dict(template, old="adiada", deferred=True)]
        janela.reset_candidate_filter()
        self.assertEqual([item["old"] for item in janela.items], ["ativa"])
        janela.show_deferred_check.toggle()
        self.pump()
        self.assertEqual({item["old"] for item in janela.items}, {"ativa", "adiada"})
        janela.clear_candidate_filters()
        self.assertFalse(janela.show_deferred_var.get())
        self.assertEqual([item["old"] for item in janela.items], ["ativa"])

    def test_filtered_summary_covers_all_pages_without_copying_candidate_text(self):
        janela = self.abrir()
        template = janela.items[0]
        janela.all_items = [dict(template, old=f"segredo {index}") for index in range(85)]
        janela.search_var.set("antes:segredo")
        janela.reset_candidate_filter()
        self.assertEqual(janela.page_count, 3)
        janela.copy_filtered_summary()
        summary = self.root.clipboard_get()
        self.assertIn("85 troca(s)", summary)
        self.assertNotIn("segredo", summary)

    def test_copy_filtered_pairs_includes_other_pages_and_respects_search(self):
        janela = self.abrir()
        template = janela.items[0]
        janela.all_items = [dict(template, old=f"torre {index:03}") for index in range(85)]
        janela.search_var.set("antes:torre frequência:>=5")
        janela.reset_candidate_filter()
        self.assertEqual(janela.page_count, 3)
        janela.copy_filtered_pairs()
        text = self.root.clipboard_get()
        self.assertIn("85 troca(s)", text)
        self.assertIn("torre 084", text)
        self.assertNotIn(self.arquivo, text)

    def test_copy_filtered_pairs_uses_selected_order(self):
        janela = self.abrir()
        template = janela.items[0]
        janela.all_items = [dict(template, old="original a", new="zebra"),
                            dict(template, old="original b", new="abelha")]
        janela.sort_var.set("Depois A–Z")
        janela.reset_candidate_filter()
        janela.copy_filtered_pairs()
        text = self.root.clipboard_get()
        self.assertLess(text.index("abelha"), text.index("zebra"))

    def test_curation_remembers_order_and_frequency_without_search(self):
        janela = self.abrir()
        janela.sort_var.set("Mais comentários")
        janela.sort_menu._command("Mais comentários")
        janela.frequency_var.set("Ao menos 10 ocorrências")
        janela.frequency_menu._command("Ao menos 10 ocorrências")
        janela.search_var.set("texto privado")
        janela.win.destroy()
        janela = self.editor.open_repeated_edits_window()
        self.pump()
        self.assertEqual(janela.sort_var.get(), "Mais comentários")
        self.assertEqual(janela.frequency_var.get(), "Ao menos 10 ocorrências")
        self.assertEqual(janela.search_var.get(), "")

    def test_restore_deferred_list_respects_search_across_pages(self):
        from tradutor_pgn.curation_state import candidate_key, deferred_keys, set_deferred
        janela = self.abrir()
        template = janela.items[0].copy()
        items = []
        for index in range(45):
            item = dict(template, old=f"torre {index:02}", deferred=True)
            key = candidate_key(janela.source_file, janela.source_language, janela.target_language,
                                item["old"], item["new"])
            set_deferred(key, True)
            items.append(item)
        excluded = dict(template, old="dama", deferred=True)
        other_key = candidate_key(janela.source_file, janela.source_language, janela.target_language,
                                  excluded["old"], excluded["new"])
        set_deferred(other_key, True)
        from tradutor_pgn.curation_state import decision_snapshot
        janela.decision_revision = decision_snapshot()[2]
        janela.all_items = items + [excluded]
        janela.search_var.set("torre")
        janela.only_deferred_var.set(True)
        janela.reset_candidate_filter()
        self.assertEqual(janela.page_count, 2)
        self.click(janela.btn_restore_deferred)
        self.assertEqual(deferred_keys(), {other_key})

    def test_restore_deferred_list_refuses_outdated_decisions(self):
        from tradutor_pgn.curation_state import candidate_key, deferred_keys, set_deferred
        janela = self.abrir()
        self.click(janela.btn_defer)
        item = janela.all_items[0]
        existing = candidate_key(janela.source_file, janela.source_language, janela.target_language,
                                 item["old"], item["new"])
        other = candidate_key(janela.source_file, janela.source_language, janela.target_language, "outra", "regra")
        set_deferred(other, True)
        self.click(janela.btn_restore_deferred)
        self.assertEqual(deferred_keys(), {existing, other})
        self.assertTrue(self.dialogs.messages("warning"))

    def test_restore_ignored_list_refuses_outdated_decisions(self):
        from tradutor_pgn.curation_state import candidate_key, ignored_keys, set_ignored
        janela = self.abrir()
        self.click(janela.btn_ignore)
        item = janela.all_items[0]
        existing = candidate_key(janela.source_file, janela.source_language, janela.target_language,
                                 item["old"], item["new"])
        other = candidate_key(janela.source_file, janela.source_language, janela.target_language, "outra", "regra")
        set_ignored(other, True)
        self.click(janela.btn_restore_ignored)
        self.assertEqual(ignored_keys(), {existing, other})
        self.assertTrue(self.dialogs.messages("warning"))

    def test_stale_window_cannot_overwrite_another_curation_decision(self):
        from tradutor_pgn.curation_state import candidate_key, ignored_keys, set_ignored
        janela = self.abrir()
        item = janela.current_item()
        key = candidate_key(janela.source_file, janela.source_language, janela.target_language,
                            item["old"], item["new"])
        set_ignored(key, True)
        self.click(janela.btn_defer)
        self.assertIn(key, ignored_keys())
        self.assertTrue(self.dialogs.messages("warning"))

    def test_only_ignored_and_only_deferred_filters_are_mutually_exclusive(self):
        janela = self.abrir()
        janela.only_ignored_check.toggle()
        janela.only_deferred_check.toggle()
        self.pump()
        self.assertTrue(janela.only_deferred_var.get())
        self.assertFalse(janela.only_ignored_var.get())

    # ------------------------------------------------------------- o botao

    def test_the_button_is_disabled_until_a_file_is_chosen(self):
        self.assertEqual(self.editor.btn_repeated_edits.cget("state"), "disabled")
        self.usar_arquivo(self.arquivo)
        self.assertEqual(self.editor.btn_repeated_edits.cget("state"), "normal")
        self.editor.file_menu.set(edit_window.FILE_FILTER_ALL)
        self.editor.change_file_filter()
        self.pump()
        self.assertEqual(self.editor.btn_repeated_edits.cget("state"), "disabled")

    def test_without_a_file_the_method_explains_and_opens_nothing(self):
        antes = len([w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)])
        self.assertIsNone(self.editor.open_repeated_edits_window())
        self.pump()
        depois = len([w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)])
        self.assertEqual(antes, depois)
        self.assertIn("Arquivo", self.editor.msg_label.cget("text"))

    def test_the_button_is_whole_inside_the_bar_at_the_minimum_width(self):
        """A familia "correto e nao cabe na tela": a faixa da lista tem 320 px."""
        cancel_pending_after(self.win)
        self.editor.list_tools_collapsed = False
        self.editor.update_list_tools()
        self.win.geometry(f"{edit_window.MIN_WIDTH}x{edit_window.MIN_HEIGHT}+3000+3000")
        self.win.deiconify()
        self.pump()
        self.editor.restore_pane_positions()
        self.pump()
        self.editor.main_pane.sash_place(0, edit_window.LIST_PANE_MIN, 0)
        self.pump()
        self.pump()
        botao = self.editor.btn_repeated_edits
        faixa = botao.master.winfo_width()
        fim = botao.winfo_x() + botao.winfo_width()
        self.assertGreater(botao.winfo_width(), 1)
        self.assertLessEqual(fim, faixa, f"o botao termina em {fim} numa faixa de {faixa}")
        self.assertGreaterEqual(
            self.editor.file_menu.winfo_width(), 100, "o botao esmagou o menu de arquivo"
        )

    # ------------------------------------------------------------- a lista

    def test_the_list_shows_the_pair_its_count_and_no_rule(self):
        janela = self.abrir()
        self.assertEqual(len(janela.items), 1)
        rotulo = self.rotulos(janela)[0]
        self.assertIn("5x em 5 linha(s)", rotulo)
        self.assertIn("'troca' -> 'qualidade'", rotulo)
        self.assertIn("sem regra", rotulo)
        self.assertIn("5 edição(ões) humana(s)", janela.summary_label.cget("text"))
        self.assertEqual(janela.btn_create.cget("state"), "normal")

    def test_with_the_rule_in_the_glossary_the_list_says_automatic(self):
        save_glossary_entries(
            [("troca", "qualidade", "automatic", 0, "pt")],
            self.glossary_path, create_backup=False,
        )
        janela = self.abrir()
        self.assertIn("automática", self.rotulos(janela)[0])
        self.assertEqual(
            janela.btn_create.cget("state"), "disabled", "nao ha o que criar"
        )

    def test_an_automatic_in_another_scope_does_not_block_this_candidate(self):
        save_glossary_entries(
            [("troca", "qualidade", "automatic", 0, "fr>it")],
            self.glossary_path, create_backup=False,
        )
        janela = self.abrir()
        self.assertIn("sem regra", self.rotulos(janela)[0])
        self.assertEqual(janela.btn_create.cget("state"), "normal")

    def test_a_file_without_edits_says_why_the_list_is_empty(self):
        outro = str(Path(self.base) / "novo.pgn")
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        save_translation(cur, "fresh", "fresca", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", ["fresh"], "en")
        record_occurrences(cur, outro, [(1, 1, 1, "fresh")], ids)
        conn.commit()
        conn.close()
        self.editor.change_language_filter()
        self.pump()
        self.usar_arquivo(outro)
        janela = self.editor.open_repeated_edits_window()
        self.pump()
        self.assertEqual(janela.items, [])
        self.assertIn("Nenhuma edição humana", janela.summary_label.cget("text"))
        self.assertEqual(janela.btn_create.cget("state"), "disabled")

    def test_see_example_positions_the_editor_on_the_first_line(self):
        janela = self.abrir()
        self.editor.select_index(3)
        self.pump()
        self.click(janela.btn_example)
        self.assertEqual(self.editor.current["id"], self.ids["line 0"])

    def test_choose_another_example_and_show_its_historical_edit(self):
        janela = self.abrir()
        item = janela.current_item()
        self.assertEqual(len(item['examples']), 5)
        chosen = item['examples'][1]
        janela.example_choice.set(f"2/5 · ID {chosen['comment_id']}")
        self.click(janela.btn_example)
        self.assertEqual(self.editor.current['id'], chosen['comment_id'])
        with unittest.mock.patch.object(repeated_edits_window, 'show_historical_example') as dialog:
            self.click(janela.btn_example_history)
        report = dialog.call_args.args[1]
        self.assertIn(chosen['before'], report)
        self.assertIn(chosen['after'], report)
        self.assertIn('histórica', report)

    def test_historical_example_dialog_is_read_only_and_can_copy(self):
        janela = self.abrir()
        dialog = repeated_edits_window.show_historical_example(janela.win, 'Edição histórica de teste')
        self.addCleanup(lambda: dialog.win.destroy() if dialog.win.winfo_exists() else None)
        self.assertEqual(dialog.text._textbox.cget('state'), 'disabled')
        dialog.copy()
        self.assertEqual(self.root.clipboard_get(), 'Edição histórica de teste')

    # ------------------------------------------------------------- criar

    def test_create_measures_writes_the_rule_and_offers_to_apply_to_the_file(self):
        previas = []
        aplicacoes = []
        self.addCleanup(
            setattr, repeated_edits_window, "preview_automatic_rule_impact",
            repeated_edits_window.preview_automatic_rule_impact,
        )
        self.addCleanup(
            setattr, repeated_edits_window, "apply_automatic_rules_to_database",
            repeated_edits_window.apply_automatic_rules_to_database,
        )

        def previa(app, entry, parent=None, on_decision=None):
            previas.append(entry)
            on_decision(True)

        repeated_edits_window.preview_automatic_rule_impact = previa
        repeated_edits_window.apply_automatic_rules_to_database = (
            lambda app, **kwargs: aplicacoes.append(kwargs)
        )
        avisos = []
        self.app.glossary_change_callbacks.append(lambda entries: avisos.append(len(entries)))

        janela = self.abrir()
        self.editor.source_menu.set("Inglês")
        self.editor.change_language_filter()
        self.pump()
        self.usar_arquivo(self.arquivo)
        janela = self.editor.open_repeated_edits_window()
        self.pump()

        self.click(janela.btn_create)

        # 1. mediu com a entrada que vai gravar, no escopo do par do editor
        self.assertEqual(previas, [("troca", "qualidade", "automatic", 0, "en>pt")])
        # 2. gravou a regra
        self.assertIn(
            ("troca", "qualidade", "automatic", 0, "en>pt"),
            load_glossary_entry_details(self.glossary_path, deduplicate=False),
        )
        # 3. avisou o editor, que recarrega o recorte dele
        self.assertTrue(avisos, "o editor nao ficou sabendo da regra nova")
        # 4. ofereceu aplicar SO esta regra, SO neste arquivo, sem as verificadas
        self.assertEqual(len(aplicacoes), 1)
        self.assertEqual(aplicacoes[0]["source_file"], self.arquivo)
        self.assertEqual(aplicacoes[0]["automatic_rules"], [("troca", "qualidade")])
        self.assertEqual(aplicacoes[0]["source_language"], "en")
        self.assertNotIn("include_verified", aplicacoes[0])
        # 5. a lista passou a dizer que ha regra
        self.assertIn("automática", self.rotulos(janela)[0])
        self.assertEqual(janela.btn_create.cget("state"), "disabled")

    def test_declining_the_measurement_writes_nothing(self):
        self.addCleanup(
            setattr, repeated_edits_window, "preview_automatic_rule_impact",
            repeated_edits_window.preview_automatic_rule_impact,
        )
        repeated_edits_window.preview_automatic_rule_impact = (
            lambda app, entry, parent=None, on_decision=None: on_decision(False)
        )
        janela = self.abrir()
        self.click(janela.btn_create)
        self.assertEqual(
            [e[:2] for e in load_glossary_entry_details(self.glossary_path, deduplicate=False)],
            [("rook", "torre")],
        )
        self.assertIn("sem regra", self.rotulos(janela)[0])

    def test_a_decision_that_cannot_be_saved_leaves_the_item_in_the_list(self):
        from tradutor_pgn.curation_state import DecisionChanged
        janela = self.abrir()
        antes = [(item["old"], item["new"]) for item in janela.items]
        for erro, dito in ((OSError("disco cheio"), "disco cheio"), (DecisionChanged(), "mudou em outra janela")):
            with self.subTest(erro=type(erro).__name__), \
                    unittest.mock.patch.object(repeated_edits_window, "set_ignored", side_effect=erro):
                janela.toggle_ignored()
                self.assertIn(dito, self.dialogs.messages("warning")[-1])
                self.assertEqual([(item["old"], item["new"]) for item in janela.items], antes)

        janela.toggle_ignored()
        self.assertEqual(janela.items, [], "a troca ignorada sai da lista")
        janela.toggle_ignored()
        self.assertEqual(janela.items, [], "sem item selecionado nao ha o que decidir")


class EditorBoardTests(EditorWindowTestCase):
    """O quadro do tabuleiro no painel de sugestoes (ROADMAP 28.8, O5): so
    existe quando a linha aberta tem FEN gravada, colapsa com um clique e a
    escolha e lembrada; acompanha o tema; some ao limpar."""

    module = edit_window
    INICIAL = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    DEPOIS_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"

    def setUp(self):
        super().setUp()
        self.addCleanup(ctk.set_appearance_mode, "System")
        self.arquivo = str(Path(self.base) / "cap01.pgn")
        self.outro = str(Path(self.base) / "cap02.pgn")
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in ("com posicao", "sem posicao", "em dois arquivos"):
            save_translation(cur, texto, f"T {texto}", "pt", "en")
        conn.commit()
        ids = resolve_comment_ids(cur, "pt", ["com posicao", "sem posicao", "em dois arquivos"], "en")
        record_occurrences(
            cur,
            self.arquivo,
            [(1, 1, 1, "com posicao"), (2, 1, 2, "sem posicao"), (3, 1, 3, "em dois arquivos")],
            ids,
            fens=[self.DEPOIS_E4, None, self.INICIAL],
        )
        record_occurrences(cur, self.outro, [(1, 1, 1, "em dois arquivos")], ids, fens=[self.DEPOIS_E4])
        conn.commit()
        conn.close()

        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def abrir(self, texto):
        indice = [linha[1] for linha in self.editor.state.rows].index(texto)
        self.editor.select_index(indice)
        self.pump()

    def quadro_visivel(self):
        return bool(self.editor.board_row.winfo_manager())

    def test_the_board_appears_only_for_a_row_with_a_fen(self):
        # A janela abre na primeira linha, que tem posicao; a segunda nao tem.
        self.abrir("sem posicao")
        self.assertFalse(self.quadro_visivel(), "linha sem FEN: nenhum quadro")
        self.abrir("com posicao")
        self.assertTrue(self.quadro_visivel())
        self.assertEqual(self.editor.board_canvas.fen, self.DEPOIS_E4)
        self.assertIn("Pretas jogam", self.editor.board_label.cget("text"))
        # 8 x 8 casas pintadas mais as 32 pecas: o desenho aconteceu (mesmo
        # fechado, para abrir sem esperar).
        self.assertEqual(len(self.editor.board_canvas.find_all()), 64 + 32)

        self.abrir("sem posicao")
        self.assertFalse(self.quadro_visivel(), "linha sem FEN: quadro some, sem aviso")
        self.assertIsNone(self.editor.board_canvas.fen)

    def test_textual_position_is_available_and_can_be_copied(self):
        self.abrir("com posicao")
        self.assertTrue(self.editor.win.bind("<F8>"))
        self.editor.board_description_button.invoke()
        self.pump()
        dialog = self.editor.board_description_window
        self.assertTrue(dialog.winfo_exists())
        text = self.editor.board_description_text.get("1.0", "end-1c")
        self.assertIn("Pretas jogam", text)
        self.assertIn("peão em e4", text)
        self.editor.copy_board_description()
        self.assertEqual(dialog.clipboard_get(), text)
        dialog.destroy()

    def test_the_fen_follows_the_file_filter(self):
        self.abrir("em dois arquivos")
        self.assertEqual(self.editor.board_canvas.fen, self.INICIAL, "sem filtro: a primeira em ordem de arquivo")
        rotulo = next(r for r, v in self.editor.file_options.items() if v == os.path.abspath(self.outro))
        self.editor.file_menu.set(rotulo)
        self.editor.change_file_filter()
        self.pump()
        self.abrir("em dois arquivos")
        self.assertEqual(self.editor.board_canvas.fen, self.DEPOIS_E4)

    def test_it_is_born_collapsed_and_the_choice_is_remembered(self):
        """Aberto por padrao, o quadro deixava a lista de sugestoes com 40 px
        (medido); fechado, sobra o titulo com o lado a jogar, e um clique abre."""
        self.abrir("com posicao")
        self.assertTrue(self.quadro_visivel(), "a linha do titulo aparece")
        self.assertFalse(self.editor.board_canvas.winfo_manager(), "nasce fechado")
        self.assertEqual(self.editor.board_toggle.cget("text"), "▸")
        self.assertIn("Pretas jogam", self.editor.board_label.cget("text"))

        self.editor.board_toggle.invoke()
        self.pump()
        self.assertTrue(self.editor.board_canvas.winfo_manager())
        self.assertEqual(self.editor.board_toggle.cget("text"), "▾")

        self.editor.close_editor()
        self.pump()
        gravado = settings.load_settings(settings.default_settings_path())
        self.assertFalse(gravado["editor"]["board_collapsed"])

        # Reaberto, continua aberto.
        editor2 = edit_window.open_translation_editor(self.app)
        self.pump()
        self.addCleanup(editor2.win.destroy)
        self.editor = editor2
        self.abrir("com posicao")
        self.assertTrue(self.editor.board_canvas.winfo_manager())

    @needs_room
    def test_open_at_the_minimum_size_no_button_leaves_the_pane(self):
        """F20 na vertical: com o quadro aberto no tamanho minimo, os seis
        botoes do painel continuam inteiros dentro dele (quem encolhe e a
        lista de sugestoes, a unica linha com peso)."""
        self.win.geometry(f"{edit_window.MIN_WIDTH}x{edit_window.MIN_HEIGHT}")
        self.pump()
        self.abrir("com posicao")
        self.editor.board_toggle.invoke()
        self.pump()
        self.pump()
        altura = self.editor.sugg_frame.winfo_height()
        for botao in (
            self.editor.btn_refresh, self.editor.btn_apply_one, self.editor.btn_apply_all,
            self.editor.btn_add_gloss, self.editor.btn_reload_gloss, self.editor.btn_open_gloss,
        ):
            self.assertLessEqual(botao.winfo_y() + botao.winfo_height(), altura, botao.cget("text"))
        self.assertLessEqual(
            self.editor.board_row.winfo_y() + self.editor.board_row.winfo_height(), altura
        )

    @needs_room
    def dar_altura(self, altura):
        """Poe a janela na largura minima e na `altura` pedida, fora da vista.

        Os `after` pendentes saem antes: o `bring_window_to_front` da abertura
        devolveria a geometria dele por cima da nossa, e o painel nao apertaria
        (medido: pedidos 460 px, a janela ficava em 705). O `minsize` sai para
        a janela poder descer abaixo do minimo.
        """
        cancel_pending_after(self.win)
        self.win.minsize(1, 1)
        self.win.state("normal")
        self.win.geometry(f"{edit_window.MIN_WIDTH}x{altura}+3000+3000")
        self.win.deiconify()
        self.pump()
        self.assertEqual(self.win.winfo_height(), altura)

    def test_the_squeezed_board_stays_legible(self):
        """RG-034: num painel apertado o quadro encolhe, mas nao abaixo do
        minimo legivel, e fecha-lo e reabri-lo nao o devolve ao lado cheio
        que nao cabe.

        O painel era apertado ja no tamanho minimo: o rodape media 322 px. Com
        ele em 116 o quadro cabe inteiro ali (o teste seguinte), entao este
        desce a janela ABAIXO do minimo, 150 px. Nem tanto que o lado encoste
        no piso `MIN_SQUARE * 8` (220 px abaixo ja encosta), porque ai o
        `assertLess` passaria mesmo com o ajuste quebrado.
        """
        self.dar_altura(edit_window.MIN_HEIGHT - 150)
        self.abrir("com posicao")
        self.editor.board_toggle.invoke()
        self.pump()
        self.pump()
        apertado = int(self.editor.board_canvas.cget("width"))
        self.assertGreater(apertado, board_widget.MIN_SQUARE * 8, "aperto no piso nao mede o ajuste")
        self.assertLess(apertado, board_widget.BOARD_SIDE)
        self.assertGreaterEqual(apertado, board_widget.MIN_SQUARE * 8)
        self.editor.board_toggle.invoke()
        self.pump()
        self.editor.board_toggle.invoke()
        self.pump()
        self.pump()
        self.assertEqual(int(self.editor.board_canvas.cget("width")), apertado)

    def test_at_the_minimum_size_the_board_fits_whole(self):
        """O ganho do rodape compacto, medido onde ele importa: no tamanho
        minimo o quadro abre no lado cheio, sem encolher."""
        self.dar_altura(edit_window.MIN_HEIGHT)
        self.abrir("com posicao")
        self.editor.board_toggle.invoke()
        self.pump()
        self.pump()
        self.assertEqual(int(self.editor.board_canvas.cget("width")), board_widget.BOARD_SIDE)

    def test_the_board_canvas_resizes_within_bounds(self):
        quadro = board_widget.BoardCanvas(self.win)
        self.addCleanup(quadro.destroy)
        quadro.set_fen(self.INICIAL)
        self.assertTrue(quadro.set_square(16))
        self.assertEqual(int(quadro.cget("width")), 128)
        self.assertEqual(len(quadro.find_all()), 64 + 32, "redesenha no tamanho novo")
        self.assertFalse(quadro.set_square(16), "mesmo tamanho: nada muda")
        quadro.set_square(1)
        self.assertEqual(quadro.square, board_widget.MIN_SQUARE)
        quadro.set_square(500)
        self.assertEqual(int(quadro.cget("width")), board_widget.BOARD_SIDE)

    def test_clearing_the_row_hides_the_board(self):
        self.abrir("com posicao")
        self.editor.clear_current()
        self.pump()
        self.assertFalse(self.quadro_visivel())

    def test_the_board_repaints_with_the_theme(self):
        self.abrir("com posicao")
        self.editor.board_toggle.invoke()
        ctk.set_appearance_mode("Dark")
        self.pump()
        self.assertEqual(self.editor.board_canvas.cget("bg"), board_widget.LIGHT_SQUARE[1])
        ctk.set_appearance_mode("Light")
        self.pump()
        self.assertEqual(self.editor.board_canvas.cget("bg"), board_widget.LIGHT_SQUARE[0])

    def test_the_board_fits_the_suggestion_pane(self):
        """F20: nada e desenhado fora da faixa em que vive. O quadro tem 192 px
        mais as margens, contra os 308 do painel."""
        self.abrir("com posicao")
        self.editor.board_row.update_idletasks()
        self.assertLessEqual(
            self.editor.board_row.winfo_reqwidth(), edit_window.SUGGESTION_PANE_MIN
        )
        self.assertEqual(int(self.editor.board_canvas.cget("width")), board_widget.BOARD_SIDE)


class EditorSimilarTests(EditorWindowTestCase):
    """O painel "Semelhantes" (ROADMAP 28.13, F30): na thread do Tk (21 ms),
    so o par, fechado por padrao, e o duplo clique aplica como um passo de
    desfazer."""

    module = edit_window
    ALVO = "chances are about even, Torrecillas-Leon, Barcelona 2011."
    VIZINHA = "chances are about even, Kamsky-Jobava, Brasov 2011."
    LONGE = "the knight is dominant on d5 and cannot be challenged"

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        if not database.fts5_available(conn):
            conn.close()
            self.skipTest("SQLite sem FTS5")
        for original, traducao in (
            (self.ALVO, "as chances sao iguais, Torrecillas-Leon, Barcelona 2011."),
            (self.VIZINHA, "as chances são iguais, Kamsky-Jobava, Brasov 2011."),
            (self.LONGE, "o cavalo domina d5"),
        ):
            save_translation(cur, original, traducao, "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def abrir(self, texto):
        indice = [linha[1] for linha in self.editor.state.rows].index(texto)
        self.editor.select_index(indice)
        self.pump()

    def esperar(self, condicao, segundos=5):
        fim = time.time() + segundos
        while time.time() < fim:
            self.pump()
            if condicao():
                return True
            time.sleep(0.02)
        return condicao()

    def painel_visivel(self):
        return bool(self.editor.similar_row.winfo_manager())

    def test_the_panel_lists_the_neighbour_and_hides_when_there_is_none(self):
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: self.editor.similar_items), "a thread nao respondeu")
        self.assertTrue(self.painel_visivel())
        self.assertEqual([i[1] for i in self.editor.similar_items], [self.VIZINHA])
        self.assertEqual(self.editor.similar_label.cget("text"), "Semelhantes · 1")

        self.abrir(self.LONGE)
        self.assertTrue(self.esperar(lambda: not self.painel_visivel()), "devia sumir sem vizinha")

    def test_it_is_born_collapsed_and_the_choice_is_remembered(self):
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: self.editor.similar_items))
        self.assertFalse(self.editor.similar_list.winfo_manager(), "nasce fechado")
        self.assertEqual(self.editor.similar_toggle.cget("text"), "▸")
        self.editor.similar_toggle.invoke()
        self.pump()
        self.assertTrue(self.editor.similar_list.winfo_manager())
        self.assertEqual(len(self.editor.similar_buttons), 1)
        self.assertIn("%", self.editor.similar_buttons[0].cget("text"))

        self.editor.close_editor()
        self.pump()
        gravado = settings.load_settings(settings.default_settings_path())
        self.assertFalse(gravado["editor"]["similar_collapsed"])

    def test_double_click_applies_as_one_undo_step(self):
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: self.editor.similar_items))
        antes = self.editor.draft_text()
        aplicada = self.editor.apply_similar(0)
        self.pump()
        self.assertEqual(aplicada, "as chances são iguais, Kamsky-Jobava, Brasov 2011.")
        self.assertEqual(self.editor.draft_text(), aplicada)
        self.assertTrue(self.editor.state.dirty)
        self.editor.trans_text.edit_undo()
        self.pump()
        self.assertEqual(self.editor.draft_text(), antes, "um Ctrl+Z devolve o que estava")

    def test_clearing_the_row_hides_the_panel(self):
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: self.editor.similar_items))
        self.editor.clear_current()
        self.pump()
        self.assertFalse(self.painel_visivel())
        self.assertEqual(self.editor.similar_items, [])

    def test_only_the_open_pair_is_consulted(self):
        """R9: a origem do filtro e o destino da linha viajam para a consulta."""
        recebidos = []
        original = edit_window.find_similar_translations

        def espiao(cursor, comment_id, texto, destino, origem=None, limit=5):
            recebidos.append((destino, origem))
            return original(cursor, comment_id, texto, destino, origem, limit=limit)

        edit_window.find_similar_translations = espiao
        self.addCleanup(setattr, edit_window, "find_similar_translations", original)
        self.editor.source_menu.set(language_label("en"))
        self.editor.change_language_filter()
        self.pump()
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: recebidos))
        self.assertEqual(recebidos[-1], ("pt", "en"))

    def test_without_fts5_the_header_says_so(self):
        self.editor.show_similar(None)
        self.pump()
        self.assertTrue(self.painel_visivel())
        self.assertIn("indisponível", self.editor.similar_label.cget("text"))
        self.assertEqual(self.editor.similar_toggle.cget("state"), "disabled")

    def test_the_panel_fits_the_suggestion_pane(self):
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: self.editor.similar_items))
        self.editor.similar_toggle.invoke()
        self.pump()
        self.editor.similar_row.update_idletasks()
        self.assertLessEqual(self.editor.similar_row.winfo_reqwidth(), edit_window.SUGGESTION_PANE_MIN)

    def test_one_click_says_where_the_suggestion_came_from(self):
        self.abrir(self.ALVO)
        self.assertTrue(self.esperar(lambda: self.editor.similar_items))
        antes = self.editor.draft_text()
        self.editor.similar_toggle.invoke()
        self.editor.similar_buttons[0].invoke()
        aviso = self.editor.msg_label.cget("text")
        self.assertIn("chances are about even, Kamsky", aviso)
        self.assertEqual(self.editor.draft_text(), antes, "um clique so mostra")

        self.editor.show_message("intacta")
        self.editor.preview_similar(5)
        self.assertEqual(self.editor.msg_label.cget("text"), "intacta")


class TooltipTests(EditorWindowTestCase):
    """As dicas dos controles sem palavra (ROADMAP 28.9, item 4)."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        save_translation(conn.cursor(), "a", "A", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def mapeado(self, widget):
        """A dica so nasce sobre um controle NA TELA — e a janela do editor
        leva alguns `after` para ser mapeada (`bring_window_to_front`). Sem
        esperar, o timer de 1 ms dispara antes e a dica desiste, como deve."""
        fim = time.time() + 3
        while not widget.winfo_ismapped() and time.time() < fim:
            self.pump()
            time.sleep(0.01)
        self.assertTrue(widget.winfo_ismapped(), "o controle nao chegou a tela")

    def test_every_wordless_control_carries_a_tip(self):
        controles = {
            "▤/▥": self.editor.btn_layout,
            "A-": self.editor.btn_font_down,
            "A+": self.editor.btn_font_up,
            "B": self.editor.btn_bold,
            "Aa": self.editor.case_check,
            "?": self.editor.btn_shortcuts,
        }
        for nome, widget in controles.items():
            with self.subTest(nome=nome):
                dica = getattr(widget, "tooltip", None)
                self.assertIsNotNone(dica, f"{nome} sem dica")
                self.assertTrue(dica.text.strip())

    def test_the_tip_appears_after_the_delay_and_goes_on_leave(self):
        # `A-`, e nao "B" ou "A+": na largura da janela de teste os ultimos
        # empacotados da fileira nao estao mapeados — e uma dica so aparece
        # sobre um controle que esta na tela (medido: "A+" e "B" ficam fora).
        self.mapeado(self.editor.btn_font_down)
        dica = self.editor.btn_font_down.tooltip
        dica.delay_ms = 1
        dica.schedule()
        self.assertIsNotNone(dica.after_id, "a dica agenda, nao mostra na hora")
        self.assertIsNone(dica.window)
        fim = time.time() + 2
        while dica.window is None and time.time() < fim:
            self.pump()
            time.sleep(0.01)
        self.assertIsNotNone(dica.window, "a dica nao apareceu")
        self.assertTrue(dica.window.overrideredirect(), "sem decoracao")
        rotulos = [w for w in dica.window.winfo_children() if isinstance(w, edit_window.ctk.CTkLabel)]
        self.assertEqual(rotulos[0].cget("text"), "Diminuir a letra dos textos (Ctrl+-)")

        dica.hide()
        self.pump()
        self.assertIsNone(dica.window)

    def test_leaving_before_the_delay_cancels_it(self):
        dica = self.editor.btn_layout.tooltip
        dica.schedule()
        dica.hide()
        self.pump()
        self.assertIsNone(dica.after_id)
        self.assertIsNone(dica.window)

    def test_destroying_a_control_with_a_pending_tip_cancels_it(self):
        """O `<Destroy>` e o que cancela o timer: sem ele, o `after` de um
        controle que ja morreu ainda dispararia (e uma janela filha morre
        com o pai de qualquer jeito — o que este teste NAO mede)."""
        self.mapeado(self.editor.btn_layout)
        dica = self.editor.btn_layout.tooltip
        dica.delay_ms = 60_000
        dica.schedule()
        self.assertIsNotNone(dica.after_id)
        self.editor.btn_layout.destroy()
        self.pump()
        self.assertIsNone(dica.after_id, "o timer da dica sobreviveu ao controle")

    def test_destroying_the_control_takes_the_tip_along(self):
        self.mapeado(self.editor.btn_font_down)
        dica = self.editor.btn_font_down.tooltip
        dica.delay_ms = 1
        dica.schedule()
        fim = time.time() + 2
        while dica.window is None and time.time() < fim:
            self.pump()
            time.sleep(0.01)
        self.assertIsNotNone(dica.window)
        janela = dica.window
        self.editor.btn_font_down.destroy()
        self.pump()
        self.assertFalse(janela.winfo_exists(), "a dica ficou orfa")

    def test_the_tip_is_painted_with_theme_pairs(self):
        self.assertEqual(len(editor_widgets.TOOLTIP_COLORS), 2)
        self.assertEqual(len(editor_widgets.TOOLTIP_TEXT_COLORS), 2)

    def test_the_glossary_conflict_buttons_have_tips_too(self):
        g = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.addCleanup(lambda: g.win.winfo_exists() and g.win.destroy())
        self.assertIn("APAGADAS", g.btn_keep_conflict.tooltip.text)
        self.assertIn("nenhuma é apagada", g.btn_promote_conflict.tooltip.text)


class DeleteShownDuplicatesTests(EditorWindowTestCase):
    """Garantia S22 (ROADMAP 28.9, item 5): "Excluir as N copias repetidas
    exibidas" so existe com o filtro "Duplicadas", apaga so o EXCESSO dos
    pares exibidos, e faz backup antes de perguntar."""

    module = glossary_editor

    ENTRIES = [
        ("rook", "torre", "suggestion"),
        ("rook", "torre", "suggestion"),
        ("rook", "torre", "suggestion"),
        ("queen", "dama", "suggestion"),
        ("pawn", "peao", "automatic"),
        ("pawn", "peao", "automatic"),
    ]

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries(self.ENTRIES, self.glossary_path, create_backup=False)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def entries_on_disk(self):
        return [
            (e["original"], e["replacement"]) if isinstance(e, dict) else tuple(e[:2])
            for e in load_glossary_entry_details(self.glossary_path, deduplicate=False)
        ]

    def backups(self):
        pasta = Path(self.glossary_path).parent / "backups"
        return sorted(p.name for p in pasta.glob("*")) if pasta.exists() else []

    def filtrar(self, nome):
        self.editor.filter_segment.set(nome)
        self.editor.restart_at_first_page()
        self.pump()

    def botao(self):
        return self.editor.btn_delete_shown_duplicates

    def test_the_pure_helper_keeps_the_first_copy_of_each_pair(self):
        entradas = [("a", "1"), ("b", "2"), ("a", "1"), ("a", "1"), ("b", "2"), ("c", "3")]
        self.assertEqual(
            glossary_editor.duplicate_extras_indices(entradas, range(len(entradas))), [2, 3, 4]
        )
        # So entre os EXIBIDOS: fora da lista, a primeira copia nao conta.
        self.assertEqual(glossary_editor.duplicate_extras_indices(entradas, [2, 3]), [3])
        self.assertEqual(glossary_editor.duplicate_extras_indices(entradas, [5]), [])

    def test_no_bulk_deletion_is_available_after_catalog_migration(self):
        self.filtrar("Duplicadas")
        self.assertFalse(self.botao().winfo_manager())
        before = self.entries_on_disk()
        self.assertIsNone(self.editor.delete_shown_duplicates())
        self.assertEqual(self.entries_on_disk(), before)

    def test_import_and_restore_are_available_with_atomic_catalog_operations(self):
        before = self.entries_on_disk()
        for label in ("Importar CSV", "Restaurar backup"):
            self.assertEqual(self.editor.buttons[label].cget("state"), "normal")
            self.editor.buttons[label].invoke()
        self.assertEqual(self.entries_on_disk(), before)


class GlossaryFileRecoveryWindowTests(EditorWindowTestCase):
    module = glossary_editor

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries([("rook", "torre", "suggestion", 0, "pt")],
                              self.glossary_path, create_backup=False)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.win = self.editor.win
        self.csv = Path(self.base) / "incoming.csv"
        self.csv.write_text("original,replacement,type,priority,lang\n"
                            "rook,torre,suggestion,9,pt\nrook,castelo,suggestion,0,pt\n"
                            "pin,cravada,suggestion,0,it\nx,y,unknown,0,pt\n", encoding="utf-8")
        self.pump()

    def open_preview(self, path=None, restore=False):
        self.file_dialogs.answer = str(path or self.csv)
        (self.editor.restore_backup if restore else self.editor.import_csv)()
        self.pump()
        self.assertIsNotNone(self.editor.import_preview_window)
        return self.editor.import_preview_window

    def restore_backup_with_inline_preview(self):
        def run(_parent, _title, work, on_success=None, on_error=None, **_kwargs):
            task = types.SimpleNamespace(raise_if_canceled=lambda: None)
            try:
                value = work(task)
            except Exception as exc:
                if on_error is None:
                    raise
                on_error(exc)
            else:
                if on_success is not None:
                    on_success(value)
        with unittest.mock.patch.object(glossary_editor, "run_with_progress", side_effect=run):
            self.editor.restore_backup()

    def test_inspect_backup_reports_counts_without_restoring(self):
        from tradutor_pgn.command_palette import run_glossary_command
        backup = Path(self.base) / "inspection.db"
        self.editor.catalog.backup(str(backup))
        before = self.editor.catalog.list_entries()
        data = backup.read_bytes()
        self.file_dialogs.answer = str(backup)
        def inline(_parent, _title, work, on_success=None, **_kwargs):
            result = work(types.SimpleNamespace(raise_if_canceled=lambda: None))
            on_success(result)
        with unittest.mock.patch.object(glossary_editor, "run_with_progress", side_effect=inline), \
             unittest.mock.patch.object(glossary_editor, "show_backup_inspection_report") as report:
            self.assertIsNone(run_glossary_command(self.editor, "inspect_backup"))
        text = report.call_args.args[1]
        self.assertIn("1 entrada", text)
        self.assertIn("SHA-256", text)
        self.assertNotIn("rook", text)
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.assertEqual(backup.read_bytes(), data)

    def test_canceling_backup_inspection_keeps_catalog_unchanged(self):
        backup = Path(self.base) / "inspection.db"
        self.editor.catalog.backup(str(backup))
        before = self.editor.catalog.list_entries()
        self.file_dialogs.answer = str(backup)
        def cancel(_parent, _title, work, on_cancel=None, **_kwargs):
            on_cancel(None)
        with unittest.mock.patch.object(glossary_editor, "run_with_progress", side_effect=cancel), \
             unittest.mock.patch.object(glossary_editor, "show_backup_inspection_report") as report:
            self.editor.inspect_glossary_backup()
        report.assert_not_called()
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.assertFalse(self.editor.backup_inspection_pending)

    def test_backup_inspection_manifest_can_be_saved_and_compared(self):
        backup = Path(self.base) / "inspection.db"
        manifest = Path(self.base) / "inspection.json"
        self.editor.catalog.backup(str(backup))
        inspection = self.editor.catalog.inspect_backup(str(backup))
        window = glossary_editor.show_backup_inspection_report(self.win, "Inspeção", inspection)
        self.addCleanup(lambda: window.win.destroy() if window.win.winfo_exists() else None)
        self.file_dialogs.answer = str(manifest)
        with unittest.mock.patch.object(glossary_editor.messagebox, "showinfo") as info:
            window.save_manifest()
            self.assertTrue(manifest.exists())
            window.compare_manifest()
            self.assertIn("corresponde", info.call_args.args[1].lower())
        before = manifest.read_bytes()
        with unittest.mock.patch.object(glossary_editor.messagebox, "showerror") as error:
            window.save_manifest()
        self.assertTrue(error.called)
        self.assertEqual(manifest.read_bytes(), before)

    def test_import_preview_filters_compare_conflict_but_imports_all_new_rows(self):
        dialog = self.open_preview()
        dialog.status_var.set("Conflitantes")
        dialog.apply_filters()
        text = dialog.rows_text.get("1.0", "end-1c")
        self.assertIn("castelo", text)
        self.assertIn("Catálogo", text)
        self.assertIn("torre", text)
        self.assertNotIn("cravada", text)
        self.assertIn("todas", dialog.scope_label.cget("text").lower())
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual([e.original_text for e in self.editor.catalog.list_entries().entries], ["rook", "pin"])

    def test_copy_import_report_includes_all_rows_even_when_filtered(self):
        dialog = self.open_preview()
        dialog.status_var.set("Conflitantes")
        dialog.apply_filters()
        dialog.copy_report()
        import json
        report = json.loads(self.root.clipboard_get())
        self.assertEqual(report["tipo"], "previa")
        self.assertEqual(len(report["linhas"]), 4)
        self.assertEqual(report["contagens"]["new"], 1)
        self.assertIn("pin", self.root.clipboard_get())
        self.assertIn("textos completos", dialog.scope_label.cget("text"))
        self.assertEqual(len(self.editor.catalog.list_entries().entries), 1)

    def test_save_preview_report_preserves_existing_file_and_filters_are_visual(self):
        import json
        dialog = self.open_preview()
        dialog.status_var.set("Conflitantes")
        dialog.apply_filters()
        path = Path(self.base) / "preview.json"
        self.file_dialogs.answer = str(path)
        dialog.save_report()
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["tipo"], "previa")
        self.assertEqual(len(data["linhas"]), 4)
        previous = path.read_bytes()
        dialog.save_report()
        self.assertEqual(path.read_bytes(), previous)
        self.assertEqual(len(self.editor.catalog.list_entries().entries), 1)

    def test_save_completed_import_report_through_palette(self):
        import json
        from tradutor_pgn.command_palette import run_glossary_command
        self.assertTrue(run_glossary_command(self.editor, "save_import_report"))
        dialog = self.open_preview()
        dialog.confirm_button.invoke()
        self.pump()
        path = Path(self.base) / "completed.json"
        self.file_dialogs.answer = str(path)
        self.assertIsNone(run_glossary_command(self.editor, "save_import_report"))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["tipo"], "importacao_concluida")
        self.assertTrue(data["id_operacao"])
        self.assertEqual(data["inseridas"], 1)
        previous = path.read_bytes()
        self.assertIsNone(run_glossary_command(self.editor, "save_import_report"))
        self.assertEqual(path.read_bytes(), previous)

    def test_completed_import_report_available_through_palette(self):
        from tradutor_pgn.command_palette import run_glossary_command
        import json
        self.assertTrue(run_glossary_command(self.editor, "copy_import_report"))
        dialog = self.open_preview()
        dialog.confirm_button.invoke()
        self.pump()
        self.assertIsNone(run_glossary_command(self.editor, "copy_import_report"))
        report = json.loads(self.root.clipboard_get())
        self.assertEqual(report["tipo"], "importacao_concluida")
        self.assertEqual(report["inseridas"], 1)
        self.assertTrue(report["id_operacao"])
        self.assertEqual(report["previa"]["contagens"]["conflict"], 1)
        self.assertEqual(report["revisao_resultante"], self.editor.catalog.list_entries().catalog_revision)

    def test_import_side_by_side_navigates_filtered_rows_without_changing_import(self):
        dialog = self.open_preview()
        dialog.status_var.set("Conflitantes")
        dialog.apply_filters()
        dialog.compare_button.invoke()
        comparison = dialog.comparison_window
        self.pump()
        self.assertIn("castelo", comparison.import_text.get("1.0", "end"))
        self.assertIn("torre", comparison.references_text.get("1.0", "end"))
        self.assertIn("1/1", comparison.position_label.cget("text"))
        comparison.copy_comparison()
        self.assertIn("castelo", self.root.clipboard_get())
        self.assertIn("torre", self.root.clipboard_get())
        comparison.close()
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual([e.original_text for e in self.editor.catalog.list_entries().entries], ["rook", "pin"])

    def test_import_comparison_starts_on_page_and_navigates_captured_filter(self):
        self.csv.write_text("original,replacement,type\n" + "".join(
            f"termo{i:03},traducao{i:03},suggestion\n" for i in range(52)), encoding="utf-8")
        dialog = self.open_preview()
        dialog.next_page()
        dialog.open_comparison()
        comparison = dialog.comparison_window
        self.assertIn("termo050", comparison.import_text.get("1.0", "end"))
        comparison.next()
        self.assertIn("termo051", comparison.import_text.get("1.0", "end"))
        comparison.next()
        self.assertIn("52/52", comparison.position_label.cget("text"))
        dialog.search_var.set("sem correspondência")
        self.assertEqual(dialog.compare_button.cget("state"), "disabled")
        self.assertIn("termo051", comparison.import_text.get("1.0", "end"))
        comparison.previous()
        self.assertIn("termo050", comparison.import_text.get("1.0", "end"))
        dialog.close()
        self.assertTrue(comparison.closed)

    def test_import_preview_search_pagination_shortcuts_and_copy(self):
        self.csv.write_text("original,replacement,type\n" + "".join(
            f"termo{i:03},traducao{i:03},suggestion\n" for i in range(125)), encoding="utf-8")
        dialog = self.open_preview()
        self.assertEqual(dialog.page_count, 3)
        self.assertTrue(dialog.win.bind("<Alt-Right>"))
        dialog.next_page()
        self.assertEqual(dialog.page_index, 1)
        dialog.copy_page()
        copied = self.root.clipboard_get()
        self.assertIn("termo050", copied)
        self.assertNotIn("termo000", copied)
        dialog.search_var.set("termo124")
        self.pump()
        self.assertEqual(dialog.page_count, 1)
        self.assertIn("termo124", dialog.rows_text.get("1.0", "end-1c"))
        dialog.clear_filters()
        self.assertEqual(dialog.search_var.get(), "")
        self.assertEqual(dialog.page_count, 3)

    def test_import_preview_controls_fit_at_minimum_window_size(self):
        dialog = self.open_preview()
        dialog.win.geometry("600x350")
        self.pump()
        right = dialog.win.winfo_rootx() + dialog.win.winfo_width()
        bottom = dialog.win.winfo_rooty() + dialog.win.winfo_height()
        for control in (dialog.search_entry, dialog.status_menu, dialog.report_button, dialog.save_report_button, dialog.previous_button,
                        dialog.next_button, dialog.clear_button, dialog.copy_button, dialog.confirm_button):
            self.assertLessEqual(control.winfo_rootx() + control.winfo_width(), right)
            self.assertLessEqual(control.winfo_rooty() + control.winfo_height(), bottom)
        self.assertLessEqual(dialog.next_button.winfo_rootx() + dialog.next_button.winfo_width(),
                             dialog.save_report_button.winfo_rootx())

    def test_canceling_save_report_creates_no_file_and_keeps_preview(self):
        dialog = self.open_preview()
        self.file_dialogs.answer = ""
        self.assertFalse(dialog.save_report())
        self.assertFalse(dialog.closed)
        self.assertEqual(len(self.editor.catalog.list_entries().entries), 1)

    def test_csv_requires_line_preview_and_applies_only_confirmed_new_rows(self):
        before = self.editor.catalog.list_entries()
        dialog = self.open_preview()
        contents = dialog.rows_text.get("1.0", "end")
        for label in ("duplicada", "conflitante", "nova", "inválida", "pin", "it"):
            self.assertIn(label, contents)
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.csv.write_text("original,replacement\nevil,changed\n", encoding="utf-8")
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual([(e.original_text, e.scope) for e in self.editor.catalog.list_entries().entries],
                         [("rook", "pt"), ("pin", "it")])
        self.assertIsNone(self.editor.import_preview_window)

    def test_cancel_preview_and_invalid_only_rows_never_mutate(self):
        before = self.editor.catalog.list_entries()
        self.open_preview().cancel_button.invoke()
        self.pump()
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.csv.write_text("original,replacement,type\nx,y,unknown\n", encoding="utf-8")
        dialog = self.open_preview()
        self.assertEqual(dialog.confirm_button.cget("state"), "disabled")
        self.assertIn("inválida", dialog.rows_text.get("1.0", "end"))

    def test_catalog_change_during_preview_refuses_import_and_reloads(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        dialog = self.open_preview()
        self.editor.catalog.add(GlossaryEntryDraft("queen", "dama"), 1)
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual([e.original_text for e in self.editor.state.snapshot.entries], ["rook", "queen"])
        self.assertIn("Conflito de revisão", self.dialogs.titles("askyesno"))

    def test_canceling_import_conflict_preserves_the_open_draft(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        self.editor.set_text(self.editor.new_text, "rascunho preservado")
        self.editor.mark_dirty()
        dialog = self.open_preview()
        self.editor.catalog.add(GlossaryEntryDraft("queen", "dama"), 1)
        self.dialogs.askyesno_result = False

        dialog.confirm_button.invoke()
        self.pump()

        self.assertEqual(self.editor.current_pair()[1], "rascunho preservado")
        self.assertTrue(self.editor.state.dirty)
        self.assertEqual(self.editor.state.catalog_revision, 1)
        self.assertIn("Conflito de revisão", self.dialogs.titles("askyesno"))
        self.assertIsNone(self.editor.last_import_result)

    def test_declining_discard_of_draft_typed_during_preview_prevents_import(self):
        dialog = self.open_preview()
        before = self.editor.catalog.list_entries()
        self.editor.set_text(self.editor.new_text, "rascunho posterior à prévia")
        self.editor.mark_dirty()
        self.dialogs.askyesno_result = False
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.assertEqual(self.editor.current_pair()[1], "rascunho posterior à prévia")
        self.assertTrue(self.editor.state.dirty)

    def test_restore_text_routes_through_append_preview(self):
        source = Path(self.base) / "legacy.txt"
        source.write_text("escopo='it'\nsubstituicoes=[('pin','cravada')]\n", encoding="utf-8")
        self.open_preview(source, restore=True).confirm_button.invoke()
        self.pump()
        self.assertEqual([e.original_text for e in self.editor.catalog.list_entries().entries], ["rook", "pin"])

    def test_sqlite_restore_reloads_all_open_glossary_windows(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.editor.catalog.add(GlossaryEntryDraft("pin", "cravada"), 1)
        self.editor.reload_all()
        other = glossary_editor.open_glossary_editor(self.app)
        other.set_text(other.new_text, "rascunho antigo")
        other.mark_dirty()
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        self.pump()
        self.assertIsNotNone(self.editor.restore_preview_window)
        with unittest.mock.patch.object(glossary_editor, "create_glossary_backup",
                                        wraps=glossary_editor.create_glossary_backup) as safety_backup:
            self.editor.restore_preview_window.confirm_button.invoke()
        safety_backup.assert_called_once_with(protect=(str(backup),), prune=False)
        self.pump()
        for window in (self.editor, other):
            self.assertEqual([e.original_text for e in window.state.snapshot.entries], ["rook"])
            self.assertEqual(window.state.catalog_revision, 3)
            self.assertFalse(window.state.dirty, {
                "window": str(window.win), "pair": window.current_pair(),
                "type": window.current_rule_type(), "priority": window.current_priority(),
                "scope": window.current_scope(), "baseline": window.form_baseline,
            })
        self.assertEqual(self.editor.catalog.list_entries().catalog_revision, 3)

    def test_restore_preview_compares_sides_and_cancel_preserves_catalog(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.editor.catalog.add(GlossaryEntryDraft("pin", "cravada"), 1)
        self.editor.reload_all()
        before = self.editor.catalog.list_entries()
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        self.pump()
        dialog = self.editor.restore_preview_window
        self.assertIsNotNone(dialog)
        self.assertIn("pin", dialog.current_text.get("1.0", "end-1c"))
        self.assertIn("ausente", dialog.backup_text.get("1.0", "end-1c").lower())
        for coluna in (dialog.current_text, dialog.backup_text):
            coluna.configure(state="normal")
            coluna.insert("1.0", "linha\n" * 200)
        self.pump()
        rola = lambda delta: dialog.wheel_both(types.SimpleNamespace(delta=delta))  # noqa: E731
        topo = dialog.current_text.yview()[0]
        self.assertEqual(rola(0), "break")
        self.assertEqual(dialog.current_text.yview()[0], topo, "roda parada nao rola")
        rola(-120)
        self.pump()
        baixo = dialog.current_text.yview()[0]
        self.assertGreater(baixo, topo)
        self.assertAlmostEqual(dialog.backup_text.yview()[0], baixo, places=2)
        rola(120)
        self.pump()
        self.assertLess(dialog.backup_text.yview()[0], baixo)
        dialog.cancel_button.invoke()
        self.assertEqual(self.editor.catalog.list_entries(), before)

    def test_restore_preview_filters_and_copies_summary_without_exposing_entry_text(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.editor.catalog.add(GlossaryEntryDraft("termo privado", "tradução"), 1)
        self.editor.reload_all()
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        dialog = self.editor.restore_preview_window
        dialog.status_var.set("Removidas")
        dialog.search_var.set("privado")
        self.pump()
        self.assertIn("termo privado", dialog.current_text.get("1.0", "end-1c"))
        dialog.copy_summary()
        summary = self.root.clipboard_get()
        self.assertIn("Removidas: 1", summary)
        self.assertNotIn("termo privado", summary)
        dialog.clear_filters()
        self.assertEqual(dialog.status_var.get(), "Todas")
        self.assertEqual(dialog.search_var.get(), "")
        dialog.cancel_button.invoke()

    def test_restore_preview_not_started_twice_while_pending(self):
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.file_dialogs.answer = str(backup)
        with unittest.mock.patch.object(glossary_editor, "run_with_progress") as run:
            self.editor.restore_backup()
            self.editor.restore_backup()
        run.assert_called_once()
        self.assertTrue(self.editor.restore_preview_pending)

    def test_restore_preview_rejects_backup_modified_after_display(self):
        from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        self.pump()
        dialog = self.editor.restore_preview_window
        before = self.editor.catalog.list_entries()
        GlossaryCatalog(str(backup)).add(GlossaryEntryDraft("pin", "cravada"), 1)
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.assertTrue(self.dialogs.messages("error"))

    def test_restore_preview_refuses_concurrent_catalog_change(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        dialog = self.editor.restore_preview_window
        self.editor.catalog.add(GlossaryEntryDraft("pin", "cravada"), 1)
        before = self.editor.catalog.list_entries()
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual(self.editor.catalog.list_entries(), before)
        self.assertIn("Conflito de revisão", self.dialogs.titles("askyesno"))

    def test_restore_preview_filter_does_not_limit_replacement(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        for index in range(25):
            self.editor.catalog.add(GlossaryEntryDraft(f"novo {index}", "termo"), index + 1)
        self.editor.reload_all()
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        dialog = self.editor.restore_preview_window
        self.assertEqual(dialog.page_count, 2)
        self.assertTrue(dialog.win.bind("<Alt-Right>"))
        dialog.current_text.yview_moveto(1.0)
        self.pump()
        self.assertAlmostEqual(dialog.current_text.yview()[0], dialog.backup_text.yview()[0], places=2)
        dialog.next_page()
        self.assertEqual(dialog.page_index, 1)
        dialog.search_var.set("inexistente")
        self.pump()
        self.assertEqual(dialog.page_count, 0)
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual([entry.original_text for entry in self.editor.catalog.list_entries().entries], ["rook"])

    def test_restore_preview_preserves_draft_typed_after_preview_when_discard_declined(self):
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        dialog = self.editor.restore_preview_window
        self.editor.set_text(self.editor.new_text, "rascunho novo")
        self.editor.mark_dirty()
        self.dialogs.askyesno_result = False
        dialog.confirm_button.invoke()
        self.assertTrue(self.editor.state.dirty)
        self.assertEqual(self.editor.current_pair()[1], "rascunho novo")
        self.assertEqual(self.editor.catalog.list_entries().catalog_revision, 1)

    def test_restore_confirmation_uses_displayed_revision_and_reports_invalid_backup(self):
        from tradutor_pgn.glossary_catalog import GlossaryEntryDraft
        backup = Path(self.base) / "snapshot.db"
        self.editor.catalog.backup(str(backup))
        self.editor.catalog.add(GlossaryEntryDraft("pin", "cravada"), 1)
        self.file_dialogs.answer = str(backup)
        self.restore_backup_with_inline_preview()
        self.assertIn("Conflito de revisão", self.dialogs.titles("askyesno"))
        self.assertEqual(len(self.editor.catalog.list_entries().entries), 2)
        backup.write_bytes(b"corrupt")
        self.restore_backup_with_inline_preview()
        self.assertTrue(self.dialogs.messages("error"))
        self.assertEqual(len(self.editor.catalog.list_entries().entries), 2)


class GlossaryEditorZoomTests(EditorWindowTestCase):
    """`Ctrl+roda`/`Ctrl+±` nos dois textos do glossario (ROADMAP 28.9, item 5)."""

    module = glossary_editor

    def setUp(self):
        super().setUp()
        self.glossary_path = glossario._default_substitutions_path()
        save_glossary_entries([("rook", "torre", "suggestion")], self.glossary_path, create_backup=False)
        self.editor = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.win = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def test_the_wheel_and_the_keys_change_both_texts_and_it_is_remembered(self):
        self.assertEqual(self.editor.font_size, 12)
        self.editor.zoom_with_wheel(types.SimpleNamespace(delta=120))
        self.assertEqual(self.editor.font_size, 13)
        self.editor.adjust_font(-2)
        self.assertEqual(self.editor.font_size, 11)
        self.assertEqual(self.editor.text_font.cget("size"), 11)
        self.assertIs(self.editor.orig_text.cget("font"), self.editor.text_font)
        self.assertIs(self.editor.new_text.cget("font"), self.editor.text_font)
        # Limites, como no outro editor.
        self.editor.adjust_font(-50)
        self.assertEqual(self.editor.font_size, 9)
        self.editor.adjust_font(50)
        self.assertEqual(self.editor.font_size, 24)

        self.editor.close_editor()
        self.pump()
        gravado = settings.load_settings(settings.default_settings_path())
        self.assertEqual(gravado["glossary_editor"]["font_size"], 24)
        outro = glossary_editor.open_glossary_editor(self.app)
        self.pump()
        self.addCleanup(outro.win.destroy)
        self.assertEqual(outro.font_size, 24)

    def test_the_keys_are_bound_on_the_window(self):
        ligados = {str(seq).replace("-Key-", "-") for seq in self.editor.win.bind()}
        for seq in ("<Control-plus>", "<Control-equal>", "<Control-minus>", "<Control-MouseWheel>"):
            self.assertIn(seq, ligados)


class ReviewStatusShortcutTests(EditorWindowTestCase):
    """ROADMAP 28.9, item 6: rejeitar / por em duvida AVANCANDO so pelo
    atalho; botoes de status dormem sem linha; Consolas na posicao; separador
    entre edicao e qualidade na segunda fileira."""

    module = edit_window

    def setUp(self):
        super().setUp()
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in ("primeira", "segunda", "terceira"):
            save_translation(cur, texto, f"T {texto}", "pt", "en")
        conn.commit()
        conn.close()
        self.editor = edit_window.open_translation_editor(self.app)
        self.pump()
        self.win = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def status_de(self, texto):
        conn = initialize_database(self.db_path)
        try:
            return conn.execute(
                "SELECT review_status FROM comments WHERE original_comment = ?", (texto,)
            ).fetchone()[0]
        finally:
            conn.close()

    def test_the_shortcut_rejects_and_moves_on_while_the_button_stays(self):
        self.editor.select_index(0)
        self.pump()
        self.assertEqual(self.editor.current["orig"], "primeira")

        self.editor.set_review_status_and_next(REVIEW_STATUS_REJECTED)
        self.pump()
        self.assertEqual(self.status_de("primeira"), REVIEW_STATUS_REJECTED)
        self.assertEqual(self.editor.current["orig"], "segunda", "o atalho anda uma linha")

        # O botao continua parado na linha (F12).
        self.editor.btn_doubt.invoke()
        self.pump()
        self.assertEqual(self.status_de("segunda"), REVIEW_STATUS_DOUBT)
        self.assertEqual(self.editor.current["orig"], "segunda")

    def test_the_shortcut_puts_in_doubt_and_moves_on(self):
        self.editor.select_index(1)
        self.pump()
        self.editor.set_review_status_and_next(REVIEW_STATUS_DOUBT)
        self.pump()
        self.assertEqual(self.status_de("segunda"), REVIEW_STATUS_DOUBT)
        self.assertEqual(self.editor.current["orig"], "terceira")

    def test_at_the_end_of_the_list_it_stays_on_the_last(self):
        self.editor.select_index(2)
        self.pump()
        self.editor.set_review_status_and_next(REVIEW_STATUS_REJECTED)
        self.pump()
        self.assertEqual(self.status_de("terceira"), REVIEW_STATUS_REJECTED)
        self.assertEqual(self.editor.current["orig"], "terceira")

    def test_when_the_row_leaves_the_list_the_replacement_is_already_next(self):
        """A regra de F15: com o filtro "Verificadas", rejeitar tira a linha da
        lista e quem ocupou o lugar dela JA e a proxima — andar pularia uma."""
        conn = initialize_database(self.db_path)
        cur = conn.cursor()
        for texto in ("primeira", "segunda", "terceira"):
            set_translation_verified_by_id(
                cur, resolve_comment_ids(cur, "pt", [texto], "en")[texto], True
            )
        conn.commit()
        conn.close()
        self.editor.status_segment.set("Verificadas")
        self.editor.toggle_filter()
        self.pump()
        self.assertEqual([l[1] for l in self.editor.state.rows], ["primeira", "segunda", "terceira"])
        self.editor.select_index(0)
        self.pump()

        self.editor.set_review_status_and_next(REVIEW_STATUS_REJECTED)
        self.pump()
        self.assertEqual([l[1] for l in self.editor.state.rows], ["segunda", "terceira"])
        self.assertEqual(self.editor.current["orig"], "segunda", "andou uma a mais")

    def test_without_an_open_row_nothing_is_written(self):
        self.editor.clear_current()
        self.pump()
        self.assertEqual(self.editor.set_review_status_and_next(REVIEW_STATUS_REJECTED), 0)
        for texto in ("primeira", "segunda", "terceira"):
            self.assertEqual(self.status_de(texto), REVIEW_STATUS_PENDING)

    def test_the_keys_are_bound_and_in_the_table(self):
        ligados = {str(seq).replace("-Key-", "-") for seq in self.editor.win.bind()}
        self.assertIn("<Control-R>", ligados)
        self.assertIn("<Control-D>", ligados)
        tabela = {
            seq
            for _t, atalhos in edit_window.KEYBOARD_SHORTCUTS
            for _r, seqs, _d in atalhos
            for seq in (seqs if isinstance(seqs, tuple) else (seqs,))
        }
        self.assertIn("<Control-R>", tabela)
        self.assertIn("<Control-D>", tabela)

    def test_the_status_buttons_sleep_without_a_row_and_wake_with_one(self):
        """Parte da lista VAZIA e depois carrega uma linha: so assim os dois
        estados sao vistos (o padrao 4 da memoria de testes)."""
        self.editor.clear_current()
        self.pump()
        for botao in (self.editor.btn_reject, self.editor.btn_doubt, self.editor.btn_clear_status):
            self.assertEqual(botao.cget("state"), "disabled", botao.cget("text"))
        self.editor.select_index(0)
        self.pump()
        for botao in (self.editor.btn_reject, self.editor.btn_doubt, self.editor.btn_clear_status):
            self.assertEqual(botao.cget("state"), "normal", botao.cget("text"))
        self.editor.clear_current()
        self.pump()
        self.assertEqual(self.editor.btn_reject.cget("state"), "disabled")

    def test_the_position_label_is_monospaced_and_the_counts_are_not(self):
        self.assertEqual(self.editor.selection_label.cget("font").cget("family"), "Consolas")
        self.assertNotEqual(
            self.editor.counts_label.cget("font").cget("family"), "Consolas",
            "medido: em Consolas o pior caso das contagens estoura a faixa",
        )

    def test_a_separator_sits_between_the_edit_and_the_quality_buttons(self):
        coluna = lambda w: int(w.grid_info()["column"])  # noqa: E731
        sep = self.editor.secondary_separator
        self.assertTrue(sep.winfo_manager())
        self.assertLess(coluna(self.editor.btn_redo), coluna(sep))
        self.assertLess(coluna(sep), coluna(self.editor.btn_next_qa))
        self.assertEqual(int(sep.cget("width")), 2)

    def test_the_separator_does_not_stretch_the_button_row(self):
        """O `CTkFrame` pede 200 px de altura por padrao: sem `height` o
        separador fazia a fileira medir 208 px e o rodape 322, tirados do
        original e da traducao. A fileira dos botoes de QA tem de ter a altura
        da fileira dos botoes principais, que nao tem separador."""
        self.editor.win.update_idletasks()
        self.assertEqual(
            self.editor.secondary_actions.winfo_reqheight(),
            self.editor.primary_actions.winfo_reqheight(),
        )

    def test_save_and_advance_sits_in_the_button_row_after_save(self):
        """Numa fileira propria a caixa custava ~30 px de altura do rodape."""
        caixa = self.editor.save_and_advance_checkbox
        self.assertIs(caixa.master, self.editor.primary_actions)
        coluna = lambda w: int(w.grid_info()["column"])  # noqa: E731
        self.assertEqual(coluna(caixa), coluna(self.editor.btn_save_plain) + 1)


if __name__ == "__main__":
    unittest.main()


class WritingEditorTests(GuiTestCase):
    def test_progressive_fixture_retires_previous_editor_and_draft_timer(self):
        old = self.editor
        old.set_translation_text("rascunho", mark_dirty=True)
        self.assertIsNotNone(old.state.draft_save_after)
        self.progressive_ready()
        self.assertIsNone(old.state.draft_save_after)
        self.assertFalse(old.win.winfo_exists())
        self.assertIsNone(self.editor.state.draft_save_after)

    def test_database_reset_invalidates_bulk_undo_in_two_open_editors_and_preserves_drafts(self):
        self.check_database_replacement_preserves_drafts(restore=False)

    def test_database_restore_invalidates_bulk_undo_in_two_open_editors_and_preserves_drafts(self):
        self.check_database_replacement_preserves_drafts(restore=True)

    def check_database_replacement_preserves_drafts(self, *, restore):
        from helpers import SynchronousProgress
        from tradutor_pgn import db_tools
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertIsNotNone(self.editor._current_writing_bulk())
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.editor.set_translation_text("private draft one", mark_dirty=True, keep_undo=True)
        other.set_translation_text("private draft two", mark_dirty=True, keep_undo=True)
        tokens = self.editor._writing_history.undo_token, other._writing_history.undo_token
        SynchronousProgress().install(self, db_tools)
        source = self.base / "replacement.db"
        initialize_database(str(source)).close()
        with (unittest.mock.patch.object(db_tools, "ask_typed_confirmation", return_value=True),
              unittest.mock.patch.object(db_tools.filedialog, "askopenfilename", return_value=str(source)),
              unittest.mock.patch.object(db_tools.messagebox, "askyesno", return_value=True),
              unittest.mock.patch.object(db_tools.messagebox, "showinfo")):
            (db_tools.restore_database if restore else db_tools.reset_translations)(self.app)
        self.assertIsNone(self.editor._current_writing_bulk())
        self.assertIsNone(other._current_writing_bulk())
        self.assertEqual(self.editor.draft_text(), "private draft one")
        self.assertEqual(other.draft_text(), "private draft two")
        self.assertTrue(self.editor.state.dirty)
        self.assertTrue(other.state.dirty)
        self.assertEqual((self.editor._writing_history.undo_token, other._writing_history.undo_token), tokens)
        self.editor.undo_writing_bulk()
        other.undo_writing_bulk()
        with closing(initialize_database(self.db_path)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM comments").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM comment_history").fetchone()[0], 0)

    def setUp(self):
        gc.collect()  # Dispose old Tk fixtures on their owning thread.
        super().setUp()
        self.app = FakeApp(self.root, self.db_path)
        save_glossary_entries([], glossario._default_substitutions_path(), create_backup=False)
        self.book = str(self.base / "book.pgn")
        conn = initialize_database(self.db_path)
        for source, text in (("One", "errao errao"), ("Two", "errao")):
            save_translation(conn.cursor(), source, text, "pt", source_language="en")
        ids = resolve_comment_ids(conn.cursor(), "pt", ["One", "Two"], source_language="en")
        record_occurrences(conn.cursor(), self.book, [(1, 1, 1, "One"), (2, 1, 2, "Two")], ids)
        conn.commit()
        conn.close()
        self.release = threading.Event()
        self.release.set()
        self.started = threading.Event()
        self.worker_threads = []
        outer = self

        class Service:
            def analyze(self, request):
                outer.worker_threads.append(threading.get_ident())
                outer.started.set()
                outer.release.wait(5)
                issues = tuple(WritingIssue("", "SPELLING_UNKNOWN_WORD", "SPELLING", m.start(), m.end(),
                                           "errao", "Grafia", "Confira.", ("erro", "errao errao"), "error", "test", request.text_version)
                               for m in __import__("re").finditer("errao", request.text))
                return WritingResult(request.text_version, issues, "spelling_only")

            def status(self):
                return AssistantStatus("ready", "spelling_only")

            def invalidate_cache(self):
                pass

        self.app.writing_assistant = Service()
        self.addCleanup(self.release.set)
        self.editor = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(self.close_writing_editors)

    def close_writing_editors(self):
        self.release.set()
        for editor in {self.editor, *self.app.writing_editors}:
            editor.shutdown_writing()
            editor._writing_executor.shutdown(wait=True, cancel_futures=True)
            editor.writing_controller._executor.shutdown(wait=True, cancel_futures=True)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.pump()
            time.sleep(0.01)
        self.assertTrue(predicate())

    def ready(self):
        self.wait_for(lambda: bool(self.editor.writing_panel.issues)
                      and self.editor._valid_writing_issue(self.editor.writing_panel.issues[0]))
        return self.editor.writing_panel.issues[0]

    def progressive_ready(self):
        from test_writing_progressive import assistant
        from tradutor_pgn.spelling_suggestions_process import SuggestionSnapshot
        self.editor.cancel_draft_save()
        self.editor.shutdown_writing()
        self.editor.win.destroy()
        number = getattr(self, "_progressive_count", 0) + 1
        self._progressive_count = number
        service, suggestions, vocabulary = assistant(self.base / f"progressive-{number}")
        self.app.writing_assistant = service
        self.addCleanup(service.shutdown)
        self.editor = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.editor.set_translation_text(
            "errao errao!", mark_dirty=True, keep_undo=True, autosave_draft=False
        )
        self.ready()
        self.wait_for(lambda: bool(suggestions.callbacks))
        suggestions.callbacks[-1](SuggestionSnapshot(("erro",), "partial"))
        self.wait_for(lambda: bool(self.editor.writing_panel.issues[0].suggestions))
        return service, suggestions, vocabulary, self.editor.writing_panel.issues[0]

    def test_external_vocabulary_revokes_displayed_prefix_in_two_editors_without_editing_drafts(self):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        from tradutor_pgn.spelling_suggestions_process import SuggestionSnapshot
        service, suggestions, vocabulary, first = self.progressive_ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        other.set_translation_text("errao errao?", mark_dirty=True, keep_undo=True)
        self.wait_for(lambda: bool(other.writing_panel.issues) and len(suggestions.callbacks) >= 2)
        suggestions.callbacks[-1](SuggestionSnapshot(("erro",), "partial"))
        self.wait_for(lambda: bool(other.writing_panel.issues[0].suggestions))
        second = other.writing_panel.issues[0]
        before = [(editor.draft_text(), editor.state.dirty, editor.writing_version,
                   editor._writing_history.undo_token) for editor in (self.editor, other)]
        PersonalDictionary(vocabulary.path).add("errao")
        for editor, item in ((self.editor, first), (other, second)):
            editor.apply_issue(item, "erro")
        self.wait_for(lambda: not self.editor.writing_panel.issues and not other.writing_panel.issues)
        after = [(editor.draft_text(), editor.state.dirty, editor.writing_version,
                  editor._writing_history.undo_token) for editor in (self.editor, other)]
        self.assertEqual(before, after)
        self.assertEqual(service.analyze_initial(self.editor.writing_request()).issues, ())

    def test_clicking_a_marked_word_selects_its_issue(self):
        item = self.ready()
        text, panel = self.editor.trans_text, self.editor.writing_panel

        def clicar(indice):
            self.pump_until(lambda: text.bbox(indice))
            x, y, _w, _h = text.bbox(indice)
            text.event_generate("<ButtonRelease-1>", x=x + 1, y=y + 1)
            self.pump()

        text.insert("end-1c", " fim")
        self.ready()
        panel.selected_index = None
        clicar("end-2c")
        self.assertIsNone(panel.selected_index, "fora da marca nada muda")
        clicar(self.editor.writing_index(item.start))
        self.assertEqual(panel.selected_index, 0)

    def test_revision_change_between_replacement_calculation_and_mutation_preserves_draft(self):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        original = edit_window.apply_writing_issue
        for revision in ("file", "cache", "rules", "glossary"):
            with self.subTest(revision=revision):
                service, _, vocabulary, item = self.progressive_ready()
                before = (self.editor.draft_text(), self.editor.state.dirty,
                          self.editor._writing_history.undo_token)
                calculated = []
                def calculate_then_change(request, issue, replacement):
                    updated = original(request, issue, replacement)
                    calculated.append(True)
                    if revision == "file":
                        PersonalDictionary(vocabulary.path).add("errao")
                    elif revision == "cache":
                        service.invalidate_cache()
                    else:
                        service.set_cache_revisions(**{revision: "updated"})
                    return updated
                with unittest.mock.patch.object(edit_window, "apply_writing_issue", calculate_then_change):
                    self.editor.apply_issue(item, "erro")
                self.assertEqual(calculated, [True])
                self.assertEqual((self.editor.draft_text(), self.editor.state.dirty,
                                  self.editor._writing_history.undo_token), before)

    def test_nonblocking_vocabulary_lock_refuses_apply_and_keeps_tk_responsive(self):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        _, _, vocabulary, item = self.progressive_ready()
        entered, release = threading.Event(), threading.Event()
        def hold_writer():
            with PersonalDictionary(vocabulary.path)._locked():
                entered.set()
                release.wait(4)
        holder = threading.Thread(target=hold_writer)
        holder.start()
        self.assertTrue(entered.wait(3))
        try:
            before = self.editor.draft_text()
            started = time.monotonic()
            self.editor.apply_issue(item, "erro")
            self.assertLess(time.monotonic() - started, .1)
            beats = []
            for index in range(10):
                self.root.after(0, lambda value=index: beats.append(value))
            self.pump()
            self.assertEqual(beats, list(range(10)))
            self.assertEqual(self.editor.draft_text(), before)
        finally:
            release.set()
            holder.join(4)

    def test_glossary_change_during_calculation_keeps_newly_protected_draft(self):
        _, _, _, item = self.progressive_ready()
        before = self.editor.draft_text()
        terms = [self.editor.writing_glossary_terms()]
        original = edit_window.apply_writing_issue
        def calculate_then_protect(request, issue, replacement):
            updated = original(request, issue, replacement)
            terms[0] = terms[0] | {"errao"}
            return updated
        with unittest.mock.patch.object(self.editor, "writing_glossary_terms", lambda **kwargs: terms[0]):
            with unittest.mock.patch.object(edit_window, "apply_writing_issue", calculate_then_protect):
                self.editor.apply_issue(item, "erro")
        self.assertEqual(self.editor.draft_text(), before)

    def test_bulk_revision_change_at_confirmation_preserves_database_and_draft(self):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        _, _, vocabulary, item = self.progressive_ready()
        before = self.editor.draft_text()
        with initialize_database(self.db_path) as conn:
            saved = conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall()
        conn.close()
        def confirm_then_change(*args, **kwargs):
            PersonalDictionary(vocabulary.path).add("errao")
            return True
        with unittest.mock.patch.object(edit_window.messagebox, "askyesno", confirm_then_change):
            self.editor.apply_all_identical(item, "erro")
            self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), before)
        with initialize_database(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(), saved)
        conn.close()

    def test_bulk_revision_change_after_sql_updates_rolls_back_every_row(self):
        from tradutor_pgn import database
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        original = database._write_bulk_translation
        for change in ("file", "cache", "rules", "glossary"):
            with self.subTest(change=change):
                service, _, vocabulary, item = self.progressive_ready()
                before = (self.editor.draft_text(), self.editor.state.dirty,
                          self.editor.writing_version, self.editor._writing_history.undo_token)
                with initialize_database(self.db_path) as conn:
                    saved = conn.execute("SELECT translated_comment, writing_revision FROM comments ORDER BY id").fetchall()
                conn.close()
                def write_then_change(*args, **kwargs):
                    original(*args, **kwargs)
                    if change == "file":
                        PersonalDictionary(vocabulary.path).add("errao")
                    elif change == "cache":
                        service.invalidate_cache()
                    else:
                        service.set_cache_revisions(**{change: "updated"})
                with unittest.mock.patch.object(database, "_write_bulk_translation", write_then_change):
                    self.editor.apply_all_identical(item, "erro")
                    self.wait_for(lambda: not self.editor._writing_busy)
                self.assertEqual((self.editor.draft_text(), self.editor.state.dirty,
                                  self.editor.writing_version, self.editor._writing_history.undo_token), before)
                with initialize_database(self.db_path) as conn:
                    self.assertEqual(conn.execute("SELECT translated_comment, writing_revision FROM comments ORDER BY id").fetchall(), saved)
                    self.assertEqual(conn.execute("SELECT count(*) FROM writing_bulk_rows").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT count(*) FROM comment_history").fetchone()[0], 0)
                conn.close()

    def test_bulk_busy_vocabulary_rolls_back_and_keeps_tk_responsive(self):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        _, _, vocabulary, item = self.progressive_ready()
        before = (self.editor.draft_text(), self.editor.state.dirty,
                  self.editor._writing_history.undo_token)
        with initialize_database(self.db_path) as conn:
            saved = conn.execute("SELECT translated_comment, writing_revision FROM comments ORDER BY id").fetchall()
        conn.close()
        entered, release = threading.Event(), threading.Event()
        def hold_writer():
            with PersonalDictionary(vocabulary.path)._locked():
                entered.set()
                release.wait(5)
        holder = threading.Thread(target=hold_writer)
        holder.start()
        self.assertTrue(entered.wait(3))
        try:
            beats = []
            self.root.after(0, lambda: beats.append(True))
            started = time.monotonic()
            self.editor.apply_all_identical(item, "erro")
            self.wait_for(lambda: not self.editor._writing_busy)
            self.assertTrue(beats)
            self.assertLess(time.monotonic() - started, 1)
            self.assertEqual((self.editor.draft_text(), self.editor.state.dirty,
                              self.editor._writing_history.undo_token), before)
            with initialize_database(self.db_path) as conn:
                self.assertEqual(conn.execute("SELECT translated_comment, writing_revision FROM comments ORDER BY id").fetchall(), saved)
                self.assertEqual(conn.execute("SELECT count(*) FROM writing_bulk_rows").fetchone()[0], 0)
            conn.close()
        finally:
            release.set()
            holder.join(6)

    def test_preference_sync_during_worker_commit_is_nonblocking_and_revokes_old_issues(self):
        from tradutor_pgn.spelling_suggestions_process import SuggestionSnapshot
        service, suggestions, _, item = self.progressive_ready()
        before = (self.editor.draft_text(), self.editor.state.dirty,
                  self.editor._writing_history.undo_token)
        callback = suggestions.callbacks[-1]
        entered, release = threading.Event(), threading.Event()
        def hold_commit():
            with service.guard_revision(item.revision):
                entered.set()
                release.wait(2)
        holder = threading.Thread(target=hold_commit)
        holder.start()
        self.assertTrue(entered.wait(3))
        try:
            beats = []
            self.root.after(0, lambda: beats.append(True))
            for enabled in (False, True, False, True):
                settings.write_writing_settings({"spelling_enabled": enabled})
                started = time.monotonic()
                self.assertTrue(self.editor._sync_writing_preferences())
                # O dono segura a trava por ate 2 s; meio segundo ainda prova
                # que ninguem esperou por ela, e nao acusa a maquina ocupada.
                self.assertLess(time.monotonic() - started, .5)
            callback(SuggestionSnapshot(("erro", "nova"), "partial"))
            self.editor.apply_issue(item, "erro")
            self.pump()
            self.assertTrue(beats)
            self.assertTrue(holder.is_alive())
            self.assertFalse(self.editor._valid_writing_issue(item))
            self.assertEqual(self.editor.writing_panel.issues, ())
            self.assertEqual((self.editor.draft_text(), self.editor.state.dirty,
                              self.editor._writing_history.undo_token), before)
        finally:
            release.set()
            holder.join(3)
        fresh = self.ready()
        self.assertNotEqual(fresh.revision, item.revision)
        self.editor.apply_issue(item, "erro")
        self.assertEqual((self.editor.draft_text(), self.editor.state.dirty,
                          self.editor._writing_history.undo_token), before)

    def test_settings_button_opens_real_window_and_preferences_reach_both_editors(self):
        from tradutor_pgn import settings_window
        self.ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        self.editor.set_translation_text("errao rascunho", mark_dirty=True, keep_undo=True)
        self.editor.writing_panel.action_buttons["settings"].invoke()
        self.pump()
        window = self.app.writing_settings_windows[-1]
        self.assertIsInstance(window, settings_window.SettingsWindow)
        self.addCleanup(lambda: window.win.winfo_exists() and window.win.destroy())
        window.spelling_var.set(False)
        self.assertTrue(window.save())
        self.wait_for(lambda: not self.editor.writing_settings["spelling_enabled"]
                      and not other.writing_settings["spelling_enabled"])
        self.assertEqual(self.editor.draft_text(), "errao rascunho")
        self.assertTrue(self.editor.state.dirty)
        self.assertEqual(self.editor.writing_panel.issues, ())
        self.assertIsNone(self.editor._writing_debounce)
        window.spelling_var.set(True)
        window.category_vars["SPELLING"].set(False)
        self.assertTrue(window.save())
        self.wait_for(lambda: "SPELLING" not in self.editor.writing_settings["visible_categories"])
        self.assertEqual(self.editor.writing_panel.issues, ())
        window.category_vars["SPELLING"].set(True)
        self.assertTrue(window.save())
        self.ready()

    def test_disable_grammar_cancels_pending_new_analysis_and_preserves_other_controller(self):
        self.ready()
        settings.write_writing_settings({"grammar_enabled": True})
        self.wait_for(lambda: self.editor.writing_settings["grammar_enabled"])
        self.release.clear()
        self.started.clear()
        self.editor.set_translation_text("errao ativo", mark_dirty=True)
        self.wait_for(self.started.is_set)
        settings.write_writing_settings({"spelling_enabled": False, "grammar_enabled": False})
        self.wait_for(lambda: not self.editor.writing_settings["grammar_enabled"])
        self.release.set()
        self.pump()
        self.assertEqual(self.editor.writing_panel.issues, ())
        self.assertIsNone(self.editor._writing_debounce)
        self.assertEqual(self.editor.draft_text(), "errao ativo")

    def test_real_vocabulary_and_rule_settings_reanalyze_both_editors_without_editing_drafts(self):
        from tradutor_pgn import settings_window
        from tradutor_pgn.writing_assistant import PortugueseWritingAssistant, SpyllsAdapter
        class Dictionary:
            def lookup(self, word):
                return False
            def suggest(self, word):
                return ["erro"]
        self.editor.shutdown_writing()
        self.app.writing_assistant = PortugueseWritingAssistant(spelling_adapter=SpyllsAdapter(dictionary_loader=lambda _language: Dictionary()))
        self.editor = edit_window.TranslationEditor(self.app, source_file=self.book)
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        self.ready()
        self.wait_for(lambda: bool(other.writing_panel.issues))
        self.editor.set_translation_text("errao errao errao", mark_dirty=True, keep_undo=True)
        self.ready()
        window = settings_window.open_settings_window(self.app)
        self.addCleanup(lambda: window.win.winfo_exists() and window.win.destroy())
        window.word_entry_var.set("errao")
        window.add_vocabulary_word()
        self.wait_for(lambda: window._writing_future is None)
        self.wait_for(lambda: not self.editor.writing_panel.issues and not other.writing_panel.issues)
        self.assertEqual(self.editor.draft_text(), "errao errao errao")
        self.assertTrue(self.editor.state.dirty)
        window.word_list.selection_set(0)
        with unittest.mock.patch.object(settings_window.messagebox, "askyesno", return_value=True):
            window.remove_vocabulary_word()
        self.wait_for(lambda: window._writing_future is None)
        self.ready()
        self.wait_for(lambda: bool(other.writing_panel.issues))
        self.editor.disable_rule(self.editor.writing_panel.issues[0])
        self.wait_for(lambda: not self.editor._writing_busy)
        self.wait_for(lambda: not self.editor.writing_panel.issues and not other.writing_panel.issues)
        window.poll_writing_settings()
        window.rule_list.selection_set(0)
        window.reactivate_rule()
        self.wait_for(lambda: window._writing_future is None)
        self.ready()
        self.wait_for(lambda: bool(other.writing_panel.issues))
        self.assertEqual(self.editor.draft_text(), "errao errao errao")

    def test_vocabulary_commit_after_editor_close_notifies_remaining_windows(self):
        self.ready()
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        item = self.editor.writing_panel.issues[0]
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = PersonalDictionary.add
        def slow_add(vocabulary, word):
            started.set()
            release.wait(5)
            return original(vocabulary, word)
        with unittest.mock.patch.object(PersonalDictionary, "add", slow_add):
            self.editor.add_personal_word(item)
            self.assertTrue(started.wait(2))
            future = self.editor._writing_job[0]
            self.editor.shutdown_writing()
            revision = settings.writing_settings_revision()
            release.set()
            future.result(timeout=5)
            self.assertGreater(settings.writing_settings_revision(), revision)

    def assert_pending_vocabulary_survives_dialog_idle_interruption(self, *, reentrant):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        item = self.ready()
        draft = self.editor.draft_text()
        dirty = self.editor.state.dirty
        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall()
        conn.close()
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = PersonalDictionary.add

        def slow_add(vocabulary, word):
            started.set()
            release.wait(5)
            return original(vocabulary, word)

        with unittest.mock.patch.object(PersonalDictionary, "add", slow_add):
            self.editor.add_personal_word(item)
            self.assertTrue(started.wait(2))
            future = self.editor._writing_job[0]
            dialog = self.editor._writing_dialog
            # Settle the real native window before injecting an idle failure;
            # otherwise the fault injection itself leaves a Tk native job.
            dialog.update_idletasks()

            def interrupted_idle():
                if reentrant:
                    self.editor._close_writing_dialog()
                else:
                    raise tk.TclError("injected idle failure")

            with unittest.mock.patch.object(dialog, "update_idletasks", interrupted_idle):
                self.editor.shutdown_writing()
            self.assertIsNone(self.editor._writing_dialog)
            self.assertFalse(dialog.winfo_exists())
            release.set()
            future.result(timeout=5)
        self.assertIn(item.original, PersonalDictionary().list_words())
        self.assertEqual(self.editor.draft_text(), draft)
        self.assertEqual(self.editor.state.dirty, dirty)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(), before)
        conn.close()

    def test_dialog_idle_error_still_destroys_window_and_preserves_vocabulary_commit(self):
        self.assert_pending_vocabulary_survives_dialog_idle_interruption(reentrant=False)

    def test_dialog_idle_reentrant_close_preserves_window_cleanup_and_vocabulary_commit(self):
        self.assert_pending_vocabulary_survives_dialog_idle_interruption(reentrant=True)

    def test_disabled_preferences_block_a_debounce_that_fires_before_the_event_poll(self):
        self.ready()
        self.editor.set_translation_text("errao pendente", mark_dirty=True)
        pending = self.editor._writing_debounce
        self.editor.win.after_cancel(pending)
        self.editor._writing_debounce = None
        settings.write_writing_settings({"spelling_enabled": False, "grammar_enabled": False})
        self.editor._submit_writing()
        self.assertIsNone(self.editor._writing_request)
        self.assertFalse(self.editor.writing_settings["spelling_enabled"])
        self.assertEqual(self.editor.writing_panel.issues, ())

    def test_independent_category_edits_merge_live_without_losing_editor_draft(self):
        from tradutor_pgn import settings_window
        self.ready()
        self.editor.set_translation_text("errao rascunho", mark_dirty=True, keep_undo=True)
        first, second = (settings_window.open_settings_window(self.app) for _ in range(2))
        for window in (first, second):
            self.addCleanup(lambda win=window.win: win.winfo_exists() and win.destroy())
        first.category_vars["SPELLING"].set(False)
        second.category_vars["PUNCTUATION"].set(False)
        self.assertTrue(first.save())
        second.poll_writing_settings()
        self.assertTrue(second.save())
        self.wait_for(lambda: "SPELLING" not in self.editor.writing_settings["visible_categories"]
                      and "PUNCTUATION" not in self.editor.writing_settings["visible_categories"])
        self.assertEqual(self.editor.draft_text(), "errao rascunho")
        self.assertTrue(self.editor.state.dirty)
        self.assertEqual(self.editor.writing_panel.issues, ())
        first.poll_writing_settings()
        first.category_vars["SPELLING"].set(True)
        self.assertTrue(first.save())
        self.ready()
        self.assertNotIn("PUNCTUATION", self.editor.writing_settings["visible_categories"])

    @contextmanager
    def committed_bulk_waiting_for_delivery(self, *, pending_text="manual durante espera"):
        original = edit_window.apply_identical_replacements
        committed, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow(conn, preview):
            operation = original(conn, preview)
            committed.set()
            release.wait(10)
            return operation
        with unittest.mock.patch.object(edit_window, "apply_identical_replacements", slow):
            self.editor.apply_all_identical(self.ready(), "erro")
            self.wait_for(committed.is_set)
            if pending_text is not None:
                self.editor.set_translation_text(pending_text, mark_dirty=True, keep_undo=True)
            self.editor.state.selected_ids = {self.editor.current["id"]}
            snapshot = dict(current=dict(self.editor.current), rows=list(self.editor.state.rows),
                            view=self.editor.current_view(), history=list(self.editor.state.history_stack),
                            selected=set(self.editor.state.selected_ids), page=self.editor.state.page_index,
                            release=release)
            try:
                yield snapshot
            finally:
                release.set()
                self.wait_for(lambda: not self.editor._writing_busy)

    def assert_committed_bulk_survives_idle_action(self, action, *, during_reconciliation=False):
        calls = []
        with self.committed_bulk_waiting_for_delivery(pending_text=None) as snapshot:
            future = self.editor._writing_job[0]
            snapshot["release"].set()
            future.result(timeout=5)
            self.editor.win.after_cancel(self.editor._writing_poll)
            self.editor._writing_poll = None

            def idle_action():
                calls.append(self.editor._writing_busy)
                action()

            original = self.editor._writing_committed

            def reconcile(*args, **kwargs):
                if during_reconciliation:
                    self.editor.win.after_idle(idle_action)
                    self.editor.win.update_idletasks()
                return original(*args, **kwargs)

            if not during_reconciliation:
                self.editor.win.after_idle(idle_action)
            with unittest.mock.patch.object(self.editor, "_writing_committed", reconcile):
                self.editor.poll_writing()
            with closing(sqlite3.connect(self.db_path)) as conn:
                self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                                 [("erro erro",), ("erro",)])
            self.assertEqual(calls, [True])
            self.assertTrue(self.editor.win.winfo_exists())
            self.assertEqual(self.editor.draft_text(), "erro erro")
            self.assertEqual(self.editor.current["saved_trans"], "erro erro")
            self.assertFalse(self.editor.state.dirty)
            pending = self.editor.win.tk.splitlist(self.editor.win.tk.call("after", "info"))
            polls = [ident for ident in pending
                     if "poll_writing" in str(self.editor.win.tk.call("after", "info", ident))]
            self.assertEqual(polls, [self.editor._writing_poll])
        self.assertFalse(self.editor._writing_busy)
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("errao errao",), ("errao",)])

    def test_delivery_idle_save_cannot_overwrite_the_committed_bulk(self):
        self.assert_committed_bulk_survives_idle_action(self.editor.save_shortcut)

    def test_delivery_idle_close_cannot_overwrite_the_committed_bulk(self):
        self.assert_committed_bulk_survives_idle_action(self.editor.close_editor)

    def test_delivery_stays_blocked_until_bulk_widget_reconciliation(self):
        self.assert_committed_bulk_survives_idle_action(self.editor.save_shortcut, during_reconciliation=True)

    def test_delivery_idle_close_is_blocked_during_widget_reconciliation(self):
        self.assert_committed_bulk_survives_idle_action(self.editor.close_editor, during_reconciliation=True)

    def test_delivery_reentrant_idle_poll_cannot_consume_or_unlock_the_bulk_twice(self):
        self.assert_committed_bulk_survives_idle_action(self.editor.poll_writing)

    def test_delivery_idle_cannot_start_a_competing_vocabulary_job(self):
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        issue = self.ready()
        self.assert_committed_bulk_survives_idle_action(lambda: self.editor.add_personal_word(issue))
        self.assertFalse(PersonalDictionary().contains(issue.original))
        self.editor.add_personal_word(self.ready())
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertTrue(PersonalDictionary().contains(issue.original))

    def test_delivery_worker_error_keeps_idle_commands_blocked_and_allows_a_new_bulk(self):
        issue = self.ready()
        with unittest.mock.patch.object(edit_window, "preview_identical_replacements", side_effect=ValueError("preview failure")):
            self.editor.apply_all_identical(issue, "erro")
            with self.assertRaises(ValueError):
                self.editor._writing_job[0].result(timeout=5)
            self.editor.win.after_cancel(self.editor._writing_poll)
            self.editor._writing_poll = None
            self.editor.win.after_idle(self.editor.save_shortcut)
            self.editor.win.after_idle(self.editor.close_editor)
            self.editor.win.after_idle(self.editor.poll_writing)
            self.editor.poll_writing()
        self.assertFalse(self.editor._writing_busy)
        self.assertFalse(self.editor._writing_delivering)
        self.assertIsNone(self.editor._writing_dialog)
        self.assertTrue(self.editor.win.winfo_exists())
        self.assertEqual(self.editor.draft_text(), "errao errao")
        self.assertEqual(self.dialogs.titles("warning"), ["Revisão linguística"])
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "erro erro")
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("erro erro",), ("erro",)])

    def assert_pending_context_unchanged(self, snapshot):
        self.assertEqual(self.editor.current, snapshot["current"])
        self.assertEqual(self.editor.draft_text(), "manual durante espera")
        self.assertTrue(self.editor.state.dirty)
        self.assertEqual(self.editor.state.rows, snapshot["rows"])
        self.assertEqual(self.editor.current_view(), snapshot["view"])
        self.assertEqual(self.editor.state.history_stack, snapshot["history"])
        self.assertEqual(self.editor.state.selected_ids, snapshot["selected"])
        self.assertEqual(self.editor.state.page_index, snapshot["page"])

    def test_busy_search_return_keeps_manual_draft_and_can_persist_it_after_delivery(self):
        self.ready()
        self.editor.focus_search()
        self.pump()
        with self.committed_bulk_waiting_for_delivery() as snapshot:
            # The modal owns native focus. Target these synthetic key events
            # explicitly so they exercise the guards rather than get dropped.
            self.editor.win.focus_force()
            self.editor.win.event_generate("<Control-l>")
            self.editor.search_text.set("nao-existe-nenhuma-linha")
            self.editor.search_entry._entry.focus_force()
            self.editor.search_entry._entry.event_generate("<Return>")
            self.pump()
            self.assert_pending_context_unchanged(snapshot)
            self.assertIn("Aguarde", self.editor.msg_label.cget("text"))
        self.assertEqual(self.editor.current["id"], snapshot["current"]["id"])
        self.assertEqual(self.editor.current["saved_trans"], "erro erro")
        self.assertEqual(self.editor.draft_text(), "manual durante espera")
        self.assertTrue(self.editor.state.dirty)
        self.editor.persist_current_draft()
        self.wait_for(lambda: any(draft["text"] == "manual durante espera"
                                  for draft in settings.load_settings().get("editor_drafts", {}).values()))
        recovered = settings.get_editor_draft(settings.load_settings(), self.db_path, "pt",
                                             snapshot["current"]["id"], "erro erro")
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered["text"], "manual durante espera")
        self.assertEqual(recovered["base_translation"], "erro erro")
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("erro erro",), ("erro",)])

    def test_busy_filter_callbacks_restore_controls_before_changing_context(self):
        with self.committed_bulk_waiting_for_delivery() as snapshot:
            choices = ((self.editor.status_segment, "Verificadas", self.editor.toggle_filter, "status"),
                       (self.editor.source_menu, "Espanhol", self.editor.change_language_filter, "source"),
                       (self.editor.target_menu, edit_window.LANGUAGE_NAMES["en"], self.editor.change_language_filter, "target"),
                       (self.editor.file_menu, edit_window.FILE_FILTER_ALL, self.editor.change_file_filter, "file"),
                       (self.editor.search_mode_segment, edit_window.SEARCH_MODE_LABEL_SUBSTRING, self.editor.apply_search, "mode"))
            for control, value, action, field in choices:
                control.set(value)  # CTk updates the value before invoking its command.
                action()
                self.assert_pending_context_unchanged(snapshot)
                expected = snapshot["view"][field]
                if field == "target":
                    expected = edit_window.LANGUAGE_NAMES[expected]
                self.assertEqual(control.get(), expected)
        self.assertEqual(self.editor.draft_text(), "manual durante espera")

    def test_busy_clear_search_keeps_pending_input_and_active_view(self):
        self.editor.search_text.set("One")
        self.editor.apply_search()
        with self.committed_bulk_waiting_for_delivery() as snapshot:
            self.editor.search_text.set("pending query")
            self.editor.clear_search()
            self.assert_pending_context_unchanged(snapshot)
            self.assertEqual(self.editor.search_text.get(), "pending query")
            self.assertEqual(self.editor.state.active_search, "One")

    def test_busy_page_back_id_and_qa_commands_preserve_navigation_state(self):
        with unittest.mock.patch.object(edit_window, "PAGE_SIZE", 1):
            self.editor.reload_rows()
            self.editor.select_index(0)
            target_id = self.editor.current["id"] + 1
            earlier = dict(self.editor.current_view(), id=target_id)
            self.editor.state.history_stack.append(earlier)
            self.editor.go_page_text.set("2")
            self.editor.go_id_text.set(str(target_id))
            with self.committed_bulk_waiting_for_delivery() as snapshot:
                for action in (lambda: self.editor.change_page(1), self.editor.go_to_page,
                               self.editor.go_to_id, self.editor.go_back,
                               self.editor.go_to_next_quality_warning,
                               lambda: self.editor.win.event_generate("<Control-Next>"),
                               lambda: self.editor.win.event_generate("<Alt-BackSpace>")):
                    action()
                    self.pump()
                    self.assert_pending_context_unchanged(snapshot)
                self.assertIs(self.editor.jump_to_id(target_id), False)
                self.assertIs(self.editor.restore_view(earlier), False)
                self.assert_pending_context_unchanged(snapshot)

    def test_busy_editor_actions_do_not_write_or_claim_success_after_skipped_save(self):
        with self.committed_bulk_waiting_for_delivery() as snapshot:
            dialogs_before = list(self.dialogs.calls)
            for action in (self.editor.mark_and_next, self.editor.mark_pending,
                           self.editor.verify_selected_rows,
                           lambda: self.editor.set_review_status(edit_window.REVIEW_STATUS_REJECTED),
                           lambda: self.editor.set_review_status_and_next(edit_window.REVIEW_STATUS_DOUBT),
                           self.editor.export_selected_rows, self.editor.export_quality_report,
                           self.editor.open_history_window, self.editor.open_repeated_edits_window,
                           self.editor.apply_automatic_rules_for_current_language,
                           self.editor.discard_unreviewed_in_file,
                           self.editor.save_shortcut, self.editor.verify_shortcut,
                           self.editor.mark_and_next_shortcut):
                action()
                self.assert_pending_context_unchanged(snapshot)
                self.assertIn("Aguarde", self.editor.msg_label.cget("text"))
                self.assertEqual(self.dialogs.calls, dialogs_before)
            with closing(sqlite3.connect(self.db_path)) as conn:
                self.assertEqual(conn.execute("SELECT verified, review_status FROM comments ORDER BY id").fetchall(),
                                 [(0, ""), (0, "")])

    def test_busy_low_level_view_commands_cannot_clear_or_reload_the_draft(self):
        with self.committed_bulk_waiting_for_delivery() as snapshot:
            for action in (self.editor.clear_current, self.editor.reload_rows, self.editor.load_first_page):
                action()
                self.assert_pending_context_unchanged(snapshot)

    def test_current_issue_dirty_undo_and_stale_refusal(self):
        item = self.ready()
        self.editor.focus_writing_issue(item)
        self.assertEqual(self.editor.trans_text.get(tk.SEL_FIRST, tk.SEL_LAST), "errao")
        self.editor.apply_issue(item, "erro")
        self.assertEqual(self.editor.draft_text(), "erro errao")
        self.assertTrue(self.editor.state.dirty)
        self.editor.undo_translation()
        self.assertEqual(self.editor.draft_text(), "errao errao")
        self.editor.set_translation_text("manual", mark_dirty=True, keep_undo=True)
        self.editor.apply_issue(item, "erro")
        self.assertEqual(self.editor.draft_text(), "manual")
        self.assertTrue(all(ident != threading.get_ident() for ident in self.worker_threads))

    def test_pending_result_after_edit_navigation_and_close_never_tags(self):
        self.release.clear()
        self.wait_for(self.started.is_set)
        version = self.editor.writing_version
        self.editor.set_translation_text("manual", mark_dirty=True, keep_undo=True)
        self.assertGreater(self.editor.writing_version, version)
        self.editor.select_index(1)
        self.editor.set_translation_text("segunda", mark_dirty=True, keep_undo=True)
        self.release.set()
        self.wait_for(lambda: not self.editor.writing_panel.issues)
        self.assertFalse(self.editor.trans_text.tag_ranges("writing_spelling"))
        self.editor.win.destroy()
        self.assertTrue(self.editor._writing_closed)
        self.editor.poll_writing()

    def test_book_apply_confirmation_cancel_then_atomic_undo_keeps_draft_and_selection(self):
        self.ready()
        self.editor.set_translation_text("errao errao extra", mark_dirty=True, keep_undo=True)
        item = self.ready()
        self.editor.state.selected_ids = {self.editor.current["id"]}
        self.dialogs.askyesno_result = False
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao extra")
        self.assertTrue(self.editor.state.dirty)
        self.assertTrue(any("3 ocorrência" in call[2] for call in self.dialogs.calls if call[0] == "askyesno"), self.dialogs.calls)
        self.dialogs.askyesno_result = True
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "erro erro extra")
        self.assertEqual(self.editor.state.selected_ids, {self.editor.current["id"]})
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao extra")
        self.assertTrue(self.editor.state.dirty)
        conn = initialize_database(self.db_path)
        self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(), [("errao errao",), ("errao",)])
        conn.close()

    def test_book_preview_that_is_cancelled_or_empty_changes_nothing(self):
        from tradutor_pgn.verbal_agreement_bulk import VerbalPreviewCancelled
        messages = []
        self.editor.show_message = messages.append
        empty = types.SimpleNamespace(count=0, rows=())
        for outcome, expected in ((VerbalPreviewCancelled(), "Prévia cancelada; nenhuma alteração foi feita."),
                                  (empty, "Nenhuma ocorrência aplicável encontrada fora dos trechos protegidos.")):
            with self.subTest(expected):
                messages.clear()
                effect = {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}
                with unittest.mock.patch.object(edit_window, "preview_identical_replacements", **effect):
                    self.editor.apply_all_identical(self.ready(), "erro")
                    self.wait_for(lambda: not self.editor._writing_busy)
                self.assertEqual(messages, [expected])
                self.assertEqual(self.editor.draft_text(), "errao errao")
                self.assertNotIn("askyesno", [call[0] for call in self.dialogs.calls])

    def test_book_undo_waits_for_a_draft_open_in_another_window(self):
        self.dialogs.askyesno_result = True
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        other.set_translation_text("rascunho da outra janela", mark_dirty=True)
        messages = []
        self.editor.show_message = messages.append
        self.editor.undo_writing_bulk()
        self.assertEqual(messages, ["Há edições posteriores abertas. Desfaça ou salve-as primeiro."])
        self.assertFalse(self.editor._writing_busy)
        conn = initialize_database(self.db_path)
        self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                         [("erro erro",), ("erro",)])
        conn.close()

    def test_render_hides_ignored_protected_hidden_and_session_issues(self):
        editor = self.editor
        self.ready()
        editor.set_translation_text("errao Nf3 errao lance tempo", mark_dirty=True)
        self.wait_for(lambda: editor.writing_panel.issues
                      and editor.writing_panel.issues[0].text_version == editor.writing_version)
        text, version = editor.draft_text(), editor.writing_version

        def issue(category, start, rule="R", state="active"):
            end = text.index(" ", start) if " " in text[start:] else len(text)
            return WritingIssue("", rule, category, start, end, text[start:end], "m", "e", ("x",),
                                "error", "test", version, state=state)

        shown_spelling = issue("SPELLING", 0)
        shown_grammar = issue("GRAMMAR", 16)
        ignored = issue("SPELLING", 10)
        issues = (shown_spelling, issue("GRAMMAR", 6), issue("SPELLING", 10, state="suppressed_by_glossary"),
                  ignored, issue("PUNCTUATION", 0, rule="P"), issue("GRAMMAR", 22, rule="R_SESSION"),
                  issue("SPELLING", 16), shown_grammar)
        editor._writing_ignored_once.add(ignored.issue_id)
        self.app.writing_session_rules.add("R_SESSION")
        self.app.writing_session_words.add("LANCE")
        editor.writing_settings = dict(editor.writing_settings, visible_categories=[
            category for category in editor.writing_settings["visible_categories"] if category != "PUNCTUATION"])
        editor._writing_result = WritingResult(version, issues, "spelling_only")
        editor._render_writing_result()
        self.assertEqual(editor.writing_panel.issues, (shown_spelling, shown_grammar))
        self.assertEqual([str(i) for i in editor.trans_text.tag_ranges("writing_spelling")], ["1.0", "1.5"])
        self.assertEqual([str(i) for i in editor.trans_text.tag_ranges("spell_error")], ["1.0", "1.5"])
        self.assertEqual([str(i) for i in editor.trans_text.tag_ranges("writing_grammar")], ["1.16", "1.21"])
        editor.writing_settings = dict(editor.writing_settings, spelling_enabled=False)
        editor._render_writing_result()
        self.assertEqual(editor.writing_panel.issues, (shown_grammar,))
        self.assertEqual(editor.trans_text.tag_ranges("spell_error"), ())

    def test_native_undo_is_refused_while_busy_or_after_close(self):
        editor = self.editor
        self.ready()
        editor.trans_text.insert("end", " extra")
        editor._writing_busy = True
        editor.trans_text.edit_undo()
        self.assertEqual(editor.draft_text(), "errao errao extra")
        editor._writing_busy = False
        editor.shutdown_writing()
        editor.trans_text.edit_undo()
        self.assertEqual(editor.draft_text(), "errao errao extra")

    def test_ignore_once_session_personal_and_rule_never_create_glossary(self):
        item = self.ready()
        self.editor.ignore_once(item)
        self.assertEqual(len(self.editor.writing_panel.issues), 1)
        self.editor.ignore_session(self.editor.writing_panel.issues[0])
        self.wait_for(lambda: not self.editor.writing_panel.issues)
        self.assertIn("errao", self.app.writing_session_words)
        self.app.writing_session_words.clear()
        self.editor.highlight_spelling()
        item = self.ready()
        self.editor.add_personal_word(item)
        self.wait_for(lambda: not self.editor._writing_busy)
        from tradutor_pgn.personal_dictionary import PersonalDictionary
        self.assertTrue(PersonalDictionary().contains("errao"))
        self.editor.disable_rule(item)
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertIn(item.rule_id, settings.read_writing_settings(settings.load_settings())["disabled_rule_ids"])
        self.assertEqual(self.app.glossary_substitutions, [])

    def test_f7_prioritizes_issues_then_uses_qa(self):
        first = self.ready()
        self.editor.next_quality_warning_shortcut()
        self.assertNotEqual(self.editor.writing_panel.active_issue.issue_id, first.issue_id)
        self.editor.previous_writing_shortcut()
        self.assertEqual(self.editor.writing_panel.active_issue.issue_id, first.issue_id)
        self.editor.set_translation_text("manual", mark_dirty=True)
        with unittest.mock.patch.object(self.editor, "go_to_next_quality_warning") as qa:
            self.editor.next_quality_warning_shortcut()
            qa.assert_called_once()

    def test_bulk_undo_preserves_earlier_native_undo(self):
        self.ready()
        self.editor.set_translation_text("errao errao extra", mark_dirty=True, keep_undo=True)
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao extra")
        self.editor.undo_translation()
        self.assertEqual(self.editor.draft_text(), "errao errao")

    def test_slow_bulk_blocks_alt_navigation_and_undo_without_crossing_rows(self):
        item = self.ready()
        original_apply = edit_window.apply_identical_replacements
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        first_id = self.editor.current["id"]
        def slow_apply(conn, preview):
            entered.set()
            release.wait(5)
            return original_apply(conn, preview)
        with unittest.mock.patch.object(edit_window, "apply_identical_replacements", slow_apply):
            self.editor.apply_all_identical(item, "erro")
            self.wait_for(entered.is_set)
            self.editor.win.event_generate("<Alt-Right>")
            self.pump()
            self.editor.next_shortcut()
            self.editor.select_index(1)
            self.editor.undo_translation()
            self.editor.redo_translation()
            self.assertEqual(self.editor.current["id"], first_id)
            release.set()
            self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "erro erro")
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao")
        self.editor.next_shortcut()
        self.assertNotEqual(self.editor.current["id"], first_id)
        self.assertEqual(self.editor.draft_text(), "errao")
        self.assertEqual(self.editor.current["saved_trans"], "errao")

    def test_bulk_undo_follows_actions_when_later_edits_return_to_batch_text(self):
        self.ready()
        self.editor.set_translation_text("errao errao draft", mark_dirty=True, keep_undo=True)
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.set_translation_text("later", mark_dirty=True, keep_undo=True)
        self.editor.set_translation_text("erro erro draft", mark_dirty=True, keep_undo=True)
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "later")
        self.assertIsNotNone(self.editor._current_writing_bulk())
        self.editor.redo_translation()
        self.assertEqual(self.editor.draft_text(), "erro erro draft")
        self.editor.undo_translation()
        self.editor.undo_translation()
        self.assertEqual(self.editor.draft_text(), "erro erro draft")
        self.assertIsNotNone(self.editor._current_writing_bulk())
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao draft")
        self.assertIsNone(self.editor._current_writing_bulk())
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("errao errao",), ("errao",)])

    def test_bulk_undo_cannot_skip_later_native_paste_delete_or_redo(self):
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        text = self.editor.trans_text
        text.edit_separator()
        text.insert("end-1c", " pasted")
        text.edit_separator()
        text.delete("end-8c", "end-1c")
        self.pump()
        self.assertEqual(self.editor.draft_text(), "erro erro")
        self.editor.undo_writing_bulk()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertIsNotNone(self.editor._current_writing_bulk())
        self.editor.undo_translation()
        self.assertEqual(self.editor.draft_text(), "erro erro pasted")
        self.editor.redo_translation()
        self.assertEqual(self.editor.draft_text(), "erro erro")
        self.editor.undo_translation()
        self.editor.undo_translation()
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertIsNone(self.editor._current_writing_bulk())
        self.editor.redo_translation()
        self.assertEqual(self.editor.draft_text(), "errao errao")

    def test_two_bulk_actions_undo_in_order_and_conflict_keeps_native_history(self):
        self.editor.apply_all_identical(self.ready(), "errao errao")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        last = self.editor._current_writing_bulk()
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            update_translation_by_id(conn.cursor(), last["record_id"], "concurrent", history_action="edit")
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertIs(self.editor._current_writing_bulk(), last)
        self.assertEqual(self.editor.draft_text(), "erro erro erro erro")

    def test_two_bulk_actions_restore_each_draft_before_earlier_native_edit(self):
        self.ready()
        self.editor.set_translation_text("errao draft", mark_dirty=True, keep_undo=True)
        self.editor.apply_all_identical(self.ready(), "errao errao")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao draft")
        self.editor.undo_translation()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao draft")
        self.editor.undo_translation()
        self.assertEqual(self.editor.draft_text(), "errao errao")

    def test_late_apply_and_undo_keep_changes_made_while_worker_finishes(self):
        for action_name, expected_saved in (("apply_identical_replacements", "erro erro"),
                                             ("undo_identical_replacements", "errao errao")):
            with self.subTest(action=action_name):
                original = getattr(edit_window, action_name)
                entered, release = threading.Event(), threading.Event()
                self.addCleanup(release.set)
                def slow(conn, operation):
                    result = original(conn, operation)
                    entered.set()
                    release.wait(5)
                    return result
                with unittest.mock.patch.object(edit_window, action_name, slow):
                    if action_name.startswith("apply"):
                        self.editor.apply_all_identical(self.ready(), "erro")
                    else:
                        self.editor.undo_writing_bulk()
                    self.wait_for(entered.is_set)
                    self.editor.set_translation_text("manual during " + action_name,
                                                     mark_dirty=True, keep_undo=True)
                    release.set()
                    self.wait_for(lambda: not self.editor._writing_busy)
                self.assertEqual(self.editor.draft_text(), "manual during " + action_name)
                self.assertEqual(self.editor.current["saved_trans"], expected_saved)
                self.assertTrue(self.editor.state.dirty)
                if action_name.startswith("apply"):
                    self.editor.undo_translation()
                    self.assertEqual(self.editor.draft_text(), "errao errao")
                    self.editor.set_translation_text("erro erro")

    def test_closed_editor_discards_late_bulk_delivery(self):
        original = edit_window.apply_identical_replacements
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow(conn, operation):
            result = original(conn, operation)
            entered.set()
            release.wait(5)
            return result
        with unittest.mock.patch.object(edit_window, "apply_identical_replacements", slow):
            self.editor.apply_all_identical(self.ready(), "erro")
            self.wait_for(entered.is_set)
            future = self.editor._writing_job[0]
            self.editor.win.destroy()
            release.set()
            self.wait_for(future.done)
            self.editor.poll_writing()
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("erro erro",), ("erro",)])

    def test_other_window_dirty_draft_aborts_bulk_without_saving_either(self):
        item = self.ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        other.select_index(1)
        other.set_translation_text("revisão manual", mark_dirty=True, keep_undo=True)
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(other.draft_text(), "revisão manual")
        self.assertTrue(other.state.dirty)
        conn = initialize_database(self.db_path)
        self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(), [("errao errao",), ("errao",)])
        conn.close()

    def test_unicode_spans_protected_text_and_main_thread_rendering(self):
        self.ready()
        self.editor.set_translation_text("😀 errao [%cal errao]", mark_dirty=True, keep_undo=True)
        item = self.ready()
        self.assertEqual(len(self.editor.writing_panel.issues), 1)
        self.editor.focus_writing_issue(item)
        self.assertEqual(self.editor.trans_text.get(tk.SEL_FIRST, tk.SEL_LAST), "errao")
        self.editor.apply_issue(item, "erro")
        self.assertEqual(self.editor.draft_text(), "😀 erro [%cal errao]")
        protected = WritingIssue("", "SPELLING_UNKNOWN_WORD", "SPELLING", 13, 18,
                                 "errao", "Grafia", "Confira.", ("erro",), "error", "test", self.editor.writing_version)
        self.editor.apply_issue(protected, "erro")
        self.assertEqual(self.editor.draft_text(), "😀 erro [%cal errao]")

    def test_sidecar_starting_and_stale_response_cannot_repaint(self):
        self.ready()
        self.release.clear()
        self.started.clear()
        self.editor.writing_settings["grammar_enabled"] = True
        self.editor.set_translation_text("errao novo", mark_dirty=True, keep_undo=True)
        self.app.writing_assistant.status = lambda: AssistantStatus("starting", "spelling_only", "Concordância iniciando")
        self.wait_for(self.started.is_set)
        self.wait_for(lambda: "Concordância iniciando" in self.editor.writing_panel.diagnostic_label.cget("text"))
        self.editor.set_translation_text("novo texto", mark_dirty=True, keep_undo=True)
        self.release.set()
        self.wait_for(lambda: self.editor._writing_result is not None)
        self.assertEqual(self.editor.writing_panel.issues, ())
        self.assertEqual(self.editor.trans_text.tag_ranges("writing_spelling"), ())

    def test_main_close_shutdowns_shared_service_in_worker(self):
        from tradutor_pgn import app_actions, writing_controller
        closed = threading.Event()
        threads = []
        class Shared:
            def shutdown(self):
                threads.append(threading.get_ident())
                closed.set()
        self.app.is_processing = False
        with unittest.mock.patch.object(writing_controller, "_shared_assistant", Shared()):
            self.assertTrue(app_actions.close_main_window(self.app))
            self.assertTrue(closed.wait(2))
        self.assertTrue(all(ident != threading.get_ident() for ident in threads))

    def test_main_close_waits_for_pending_book_operation(self):
        from tradutor_pgn import app_actions
        release = threading.Event()
        self.addCleanup(release.set)
        self.editor._run_writing_job(lambda: release.wait(5), lambda _result: None)
        self.app.is_processing = False
        self.assertFalse(app_actions.close_main_window(self.app))
        self.assertTrue(self.root.winfo_exists())
        release.set()
        self.wait_for(lambda: not self.editor._writing_busy)

    def test_bulk_preserves_unsaved_reviewer_note_and_dirty_indicator(self):
        item = self.ready()
        self.editor.reviewer_note_text.set("Conferir com autor")
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.reviewer_note_text.get(), "Conferir com autor")
        self.assertTrue(self.editor.state.dirty)

    def test_manual_panel_collapse_reclaims_editor_width(self):
        self.editor.writing_panel.set_available_width(1800)
        self.editor.writing_panel.toggle_collapsed()
        self.assertEqual(int(self.editor.main_pane.panecget(self.editor.writing_panel, "width")), 42)
        self.editor.writing_panel.toggle_collapsed()
        self.assertEqual(int(self.editor.main_pane.panecget(self.editor.writing_panel, "width")), 300)

    def test_narrow_editor_manual_panel_is_whole_without_shrinking_text(self):
        self.ready()
        self.editor.win.state("normal")
        self.editor.win.geometry("1360x768+0+0")
        self.pump()
        panel = self.editor.writing_panel
        self.assertTrue(panel.collapsed)
        panel.toggle_button.invoke()
        self.pump()
        self.assertFalse(panel.collapsed)
        self.assertGreaterEqual(panel.winfo_width(), 300)
        self.assertLessEqual(panel.winfo_rootx() + panel.winfo_width(),
                             self.editor.win.winfo_rootx() + self.editor.win.winfo_width())
        self.assertGreaterEqual(self.editor.text_frame.winfo_width(), edit_window.EDITOR_PANE_MIN)
        panel.action_buttons["undo_bulk"].focus_set()
        self.pump()
        button = panel.action_buttons["undo_bulk"]
        self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                             panel.winfo_rooty() + panel.winfo_height())

    def test_direct_native_undo_redo_cannot_bypass_book_transaction(self):
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.trans_text.edit_undo()
        self.wait_for(lambda: not self.editor._writing_busy)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("errao errao",), ("errao",)])
        self.editor.trans_text.edit_redo()
        self.assertEqual(self.editor.draft_text(), "errao errao")

    def test_book_undo_after_row_navigation_does_not_use_old_native_history(self):
        self.editor.apply_all_identical(self.ready(), "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.editor.next_shortcut()
        self.editor.previous_shortcut()
        self.editor.undo_writing_bulk()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "errao errao")
        self.assertIsNone(self.editor._current_writing_bulk())

    def test_minimum_height_review_actions_scroll_into_view_with_keyboard_focus(self):
        self.ready()
        self.editor.win.state("normal")
        self.editor.win.maxsize(2200, 1600)
        self.editor.win.geometry("1600x680+0+0")
        self.wait_for(lambda: self.editor.win.winfo_width() == 1600)
        panel = self.editor.writing_panel
        self.assertFalse(panel.collapsed)
        for name in ("apply", "apply_all", "ignore_once", "ignore_session",
                     "add_personal", "disable_rule", "undo_bulk"):
            with self.subTest(action=name):
                button = panel.action_buttons[name]
                button.focus_set()
                self.pump()
                self.assertGreaterEqual(button.winfo_rooty(), panel.body._parent_canvas.winfo_rooty())
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                     panel.winfo_rooty() + panel.winfo_height())

    def test_glossary_change_invalidates_analysis_using_current_row_scope(self):
        self.ready()
        before = self.editor.writing_version
        save_glossary_entries([("errao", "termo", "suggestion", 0, "en>pt")],
                              path=glossario._default_substitutions_path(), create_backup=False)
        self.editor.reload_glossary(show_feedback=False)
        self.assertGreater(self.editor.writing_version, before)
        self.wait_for(lambda: self.editor._writing_result is not None)
        self.assertEqual(self.editor.writing_panel.issues, ())

    def test_actions_log_metadata_without_the_comment(self):
        item = self.ready()
        with self.assertLogs("tradutor_pgn.edit_window", level="INFO") as captured:
            self.editor.apply_issue(item, "erro")
        message = " ".join(captured.output)
        self.assertIn("SPELLING_UNKNOWN_WORD", message)
        self.assertIn("aplicada", message)
        self.assertNotIn("errao", message)

    def test_book_operation_preserves_current_draft_when_only_other_rows_match(self):
        from dataclasses import replace

        self.ready()
        self.editor.set_translation_text("erraos rascunho", mark_dirty=True, keep_undo=True)
        # Grammar may target a substring, while book replacements require a
        # whole form. Only the second database row belongs to this operation.
        service = self.app.writing_assistant
        original = service.analyze
        def grammar(request):
            result = original(request)
            return replace(result, mode="full", issues=tuple(
                replace(issue, category="GRAMMAR", issue_id="") for issue in result.issues))
        with unittest.mock.patch.object(service, "analyze", grammar):
            self.editor._writing_signature = None
            self.editor.highlight_spelling()
            item = self.ready()
            self.assertEqual(item.category, "GRAMMAR")
            self.editor.apply_all_identical(item, "erro")
            self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "erraos rascunho")
        self.assertTrue(self.editor.state.dirty)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("errao errao",), ("erro",)])
        conn.close()
        self.editor.undo_writing_bulk()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(self.editor.draft_text(), "erraos rascunho")
        self.assertTrue(self.editor.state.dirty)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT translated_comment FROM comments ORDER BY id").fetchall(),
                             [("errao errao",), ("errao",)])
        conn.close()


    def test_ignoring_selected_issue_resumes_previous_partial_suggestions(self):
        from tradutor_pgn.spelling_suggestions_process import SuggestionSnapshot
        _, suggestions, _, first = self.progressive_ready()
        self.assertEqual(len(self.editor.writing_panel.issues), 2)
        self.editor.writing_panel.select(1)
        self.wait_for(lambda: len(suggestions.callbacks) >= 2)
        suggestions.callbacks[-1](SuggestionSnapshot(("erro",), "partial"))
        self.wait_for(lambda: self.editor.writing_panel.active_issue.suggestions_state == "partial")
        self.editor.ignore_once(self.editor.writing_panel.active_issue)
        self.assertEqual(self.editor.writing_panel.active_issue.issue_id, first.issue_id)
        self.wait_for(lambda: len(suggestions.callbacks) >= 3)


    def test_bulk_refreshes_other_window_rows_and_preserves_selection(self):
        item = self.ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        selected_id = other.current["id"]
        self.dialogs.askyesno_result = True
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(other.current["id"], selected_id)
        self.assertEqual([row[2] for row in other.state.rows], ["erro erro", "erro"])
        self.assertEqual(other.draft_text(), "erro erro")
        gc.collect()
        self.editor.undo_writing_bulk()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual([row[2] for row in other.state.rows], ["errao errao", "errao"])
        self.assertEqual(other.draft_text(), "errao errao")


    def test_bulk_refresh_keeps_other_unrelated_dirty_draft(self):
        with closing(initialize_database(self.db_path)) as conn:
            save_translation(conn.cursor(), "Three", "correto", "pt", source_language="en")
            ids = resolve_comment_ids(conn.cursor(), "pt", ["One", "Two", "Three"], source_language="en")
            record_occurrences(conn.cursor(), self.book, [(1, 1, 1, "One"), (2, 1, 2, "Two"), (3, 1, 3, "Three")], ids)
            conn.commit()
        item = self.ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        other.select_index(2)
        other.set_translation_text("rascunho manual", mark_dirty=True, keep_undo=True)
        token = other._writing_history.undo_token
        self.dialogs.askyesno_result = True
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(other.draft_text(), "rascunho manual")
        self.assertTrue(other.state.dirty)
        self.assertIs(other._writing_history.undo_token, token)
        self.assertEqual([row[2] for row in other.state.rows], ["erro erro", "erro", "correto"])


    def test_bulk_refresh_waits_for_other_window_operation(self):
        item = self.ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        release = threading.Event()
        self.addCleanup(release.set)
        other._run_writing_job(lambda: release.wait(5), lambda _result: None)
        self.dialogs.askyesno_result = True
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertTrue(other._writing_busy)
        release.set()
        self.wait_for(lambda: not other._writing_busy)
        self.assertEqual([row[2] for row in other.state.rows], ["erro erro", "erro"])
        self.assertEqual(other.draft_text(), "erro erro")


    def test_external_bulk_undo_refreshes_current_after_filter_removes_it(self):
        item = self.ready()
        other = edit_window.TranslationEditor(self.app, source_file=self.book)
        self.addCleanup(other.shutdown_writing)
        other.search_text.set("errao")
        other.apply_search()
        self.assertEqual(other.draft_text(), "errao errao")
        self.dialogs.askyesno_result = True
        self.editor.apply_all_identical(item, "erro")
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertIsNone(other.state.selected_index)
        self.assertEqual(other.draft_text(), "erro erro")
        gc.collect()
        self.editor.undo_writing_bulk()
        self.wait_for(lambda: not self.editor._writing_busy)
        self.assertEqual(other.draft_text(), "errao errao")
        self.assertEqual(other.current["saved_trans"], "errao errao")
        with closing(initialize_database(self.db_path)) as conn:
            revision = conn.execute("SELECT writing_revision FROM comments WHERE id=?", (other.current["id"],)).fetchone()[0]
        self.assertEqual(other.current["writing_revision"], revision)


class TextUndoHistoryTests(GuiTestCase):
    def setUp(self):
        super().setUp()
        from tradutor_pgn.editor_undo import TextUndoHistory
        self.text = tk.Text(self.root, undo=True)
        self.history = TextUndoHistory(self.text)

    def test_copying_with_nothing_selected_does_not_end_the_main_loop(self):
        """Ctrl+C sem selecao fechava o programa: o Tcl trata o erro de
        `get sel.first`, mas o tkinter sai do `mainloop` se a excecao passou
        por um comando Python."""
        self.text.insert("1.0", "abc")
        self.root.clipboard_clear()
        self.root.clipboard_append("antes")
        depois = []
        self.root.after(1, lambda: self.text.event_generate("<<Copy>>"))
        self.root.after(100, lambda: (depois.append(True), self.root.quit()))

        self.root.mainloop()

        self.assertEqual(depois, [True])
        self.assertEqual(self.root.clipboard_get(), "antes")
        with self.assertRaisesRegex(tk.TclError, "sel"):
            self.text.get("sel.first", "sel.last")

    def test_copying_a_selection_still_copies_it(self):
        self.text.insert("1.0", "um {dois} $tres [quatro]")
        self.text.tag_add("sel", "1.3", "end-1c")
        self.text.event_generate("<<Copy>>")
        self.assertEqual(self.root.clipboard_get(), "{dois} $tres [quatro]")

    def test_native_typing_delete_and_redo_keep_distinct_group_identities(self):
        text, history = self.text, self.history
        text.insert("1.0", "a")
        first = history.undo_token
        text.insert("end-1c", "b")
        self.assertIs(history.undo_token, first)
        text.delete("end-2c")
        second = history.undo_token
        self.assertIsNot(second, first)
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "ab")
        self.assertIs(history.undo_token, first)
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "")
        self.assertIsNone(history.undo_token)
        text.edit_redo()
        self.assertIs(history.undo_token, first)
        text.edit_redo()
        self.assertEqual(text.get("1.0", "end-1c"), "a")
        self.assertIs(history.undo_token, second)

    def test_whole_text_paste_replace_noops_and_reset_follow_native_boundaries(self):
        text, history = self.text, self.history
        text.configure(autoseparators=False)
        text.edit_separator()
        text.insert("1.0", "pasted", (), " text", ("bold",))
        text.delete("1.0", "1.1")
        text.edit_separator()
        text.configure(autoseparators=True)
        pasted = history.undo_token
        text.replace("1.0", "1.1", "A")
        self.assertIsNot(history.undo_token, pasted)
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "asted text")
        self.assertIs(history.undo_token, pasted)
        text.insert("1.0", "")
        text.delete("1.0", "1.0")
        text.configure(state="disabled")
        text.insert("1.0", "ignored")
        text.configure(state="normal")
        self.assertIs(history.undo_token, pasted)
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "")
        text.edit_redo()
        self.assertEqual(text.get("1.0", "end-1c"), "asted text")
        text.edit_undo()
        text.insert("1.0", "branch")
        self.assertIsNone(history.redo_token)
        text.edit_reset()
        self.assertIsNone(history.undo_token)
        self.assertIsNone(history.redo_token)
        with self.assertRaises(tk.TclError):
            text.edit_undo()

    def test_noop_ranges_and_terminal_newline_do_not_hide_the_next_undo(self):
        text, history = self.text, self.history
        text.insert("1.0", "batch")
        batch = history.undo_token
        text.edit_separator()
        text.delete("end-1c", "end")
        text.tk.call(text._w, "delete", "1.0", "1.0", "1.2", "1.2")
        text.replace("1.0", "1.0", "")
        self.assertIs(history.undo_token, batch)
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "")
        self.assertIsNone(history.undo_token)

    def test_cget_reports_requested_autoseparators_while_native_widget_stays_off(self):
        text, history = self.text, self.history
        text.configure(autoseparators=False)
        self.assertFalse(text.tk.getboolean(text.cget("autoseparators")))
        text.configure(autoseparators=True)
        self.assertTrue(text.tk.getboolean(text.cget("autoseparators")))
        self.assertFalse(text.tk.getboolean(text.tk.call(history.original, "cget", "-autoseparators")))

    def test_refused_undo_and_redo_keep_text_and_report_the_group_asked_for(self):
        text, history = self.text, self.history
        text.insert("1.0", "a")
        group = history.undo_token
        asked, allow = [], [False]
        history.allow_action = lambda action, token: asked.append((action, token)) or allow[0]
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "a")
        self.assertIs(history.undo_token, group)
        allow[0] = True
        text.edit_undo()
        self.assertEqual(text.get("1.0", "end-1c"), "")
        allow[0] = False
        text.edit_redo()
        self.assertEqual(text.get("1.0", "end-1c"), "")
        self.assertIs(history.redo_token, group)
        self.assertEqual(asked, [("undo", group), ("undo", group), ("redo", group)])


class WritingFixtureIsolationTests(GuiTestCase):
    def test_closing_pending_vocabulary_dialog_allows_next_native_window(self):
        # Keep native crashes observable as a test failure, with the original
        # commit-after-close and next-window tests unchanged in a fresh process.
        result = subprocess.run(
            [sys.executable, "-m", "pytest",
             f"{__file__}::WritingEditorTests::test_vocabulary_commit_after_editor_close_notifies_remaining_windows",
             f"{__file__}::{type(self).__name__}::test_legacy_window_uses_injected_service_without_starting_real_engine",
             "-q"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_legacy_window_uses_injected_service_without_starting_real_engine(self):
        app = FakeApp(self.root, self.db_path)
        save_glossary_entries([], glossario._default_substitutions_path(), create_backup=False)
        with initialize_database(self.db_path) as conn:
            save_translation(conn.cursor(), "One", "errao", "pt", source_language="en")
        conn.close()
        with unittest.mock.patch.object(edit_window, "get_shared_writing_assistant",
                                        side_effect=AssertionError("real engine started in legacy fixture")):
            editor = edit_window.TranslationEditor(app)
            self.addCleanup(editor.shutdown_writing)
            deadline = time.monotonic() + 5
            while editor._writing_result is None and time.monotonic() < deadline:
                self.pump()
                time.sleep(0.01)
        self.assertIsNotNone(editor._writing_result)
        self.assertEqual(editor.writing_panel.issues, ())
        self.assertEqual(editor.draft_text(), "errao")


class WritingRealEngineTests(GuiTestCase):
    def test_editor_and_real_spylls_in_fresh_interpreter(self):
        # A fresh interpreter exercises the real provider without hundreds of
        # destroyed Tk interpreters from unrelated window tests.
        flag = "PGN_TEST_REAL_WRITING_CHILD"
        if os.environ.get(flag) != "1":
            result = subprocess.run(
                [sys.executable, "-m", "pytest", f"{__file__}::{type(self).__name__}::{self._testMethodName}", "-q", "--tb=short"],
                env={**os.environ, flag: "1"}, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=45,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return
        from tradutor_pgn import writing_controller

        app = FakeApp(self.root, self.db_path)
        if hasattr(app, "writing_assistant"):
            del app.writing_assistant
        save_glossary_entries([], glossario._default_substitutions_path(), create_backup=False)
        with initialize_database(self.db_path) as conn:
            save_translation(conn.cursor(), "A position.", "Uma posiçao.", "pt", source_language="en")
        conn.close()
        editor = edit_window.TranslationEditor(app)
        self.addCleanup(writing_controller.shutdown_shared_writing_assistant)
        self.addCleanup(editor.shutdown_writing)
        deadline = time.monotonic() + 20
        while editor._writing_result is None and time.monotonic() < deadline:
            self.pump()
            time.sleep(0.01)
        self.assertIsNotNone(editor._writing_result)
        issues = editor.writing_panel.issues
        item = next((issue for issue in issues if issue.original == "posiçao"), None)
        self.assertIsNotNone(item, (issues, editor._writing_result))
        self.assertIn(item.suggestions_state, {"pending", "loading"})
        self.assertEqual(editor.draft_text(), "Uma posiçao.")
        # Detection is a result of its own. Keep pumping real Tk while the
        # isolated worker loads and publishes its first ranked alternative.
        beats = []
        active = [True]
        def heartbeat():
            if active[0]:
                beats.append(time.monotonic())
                self.root.after(10, heartbeat)
        heartbeat()
        deadline = time.monotonic() + 20
        while not item.suggestions and time.monotonic() < deadline:
            self.pump()
            time.sleep(.002)
            item = next(issue for issue in editor.writing_panel.issues if issue.original == "posiçao")
        active[0] = False
        self.assertGreater(len(beats), 2)
        self.assertLess(max(b - a for a, b in zip(beats, beats[1:])), .2)
        self.assertIn("posição", item.suggestions)
        self.assertTrue(editor.trans_text.tag_ranges("writing_spelling"))
        editor.apply_issue(item, "posição")
        self.assertEqual(editor.draft_text(), "Uma posição.")
        self.assertTrue(editor.state.dirty)
        editor.undo_translation()
        self.assertEqual(editor.draft_text(), "Uma posiçao.")

class GlossaryMirrorReviewWindowTests(GlossaryFileRecoveryWindowTests):
    def test_existing_only_external_mirror_can_be_reviewed_and_synchronized(self):
        self.editor.catalog.initialize()
        self.dialogs.askyesno_result = True
        with open(self.glossary_path, 'a', encoding='utf-8') as external:
            external.write('\n# external edit\n')
        original = Path(self.glossary_path).read_bytes()
        dialog = self.open_preview(self.glossary_path)
        self.assertEqual(dialog.confirm_button.cget('state'), 'normal')
        dialog.confirm_button.invoke()
        self.pump()
        backups = list(Path(self.base).glob('Substituicoes.txt.revisao-*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertFalse(self.editor.catalog.initialize().mirror_pending)

    def test_new_external_entries_are_imported_before_sync(self):
        self.editor.catalog.initialize()
        self.dialogs.askyesno_result = True
        path = Path(self.glossary_path)
        external = "substituicoes = [('rook', 'torre', 'suggestion', 0, 'pt'), ('pin', 'cravada')]\n"
        path.write_text(external, encoding='utf-8')
        dialog = self.open_preview(path)
        dialog.confirm_button.invoke()
        self.pump()
        self.assertEqual([e.original_text for e in self.editor.catalog.list_entries().entries], ['rook', 'pin'])
        self.assertEqual(list(Path(self.base).glob('Substituicoes.txt.revisao-*.bak'))[0].read_text(encoding='utf-8'), external)
        self.assertFalse(self.editor.catalog.initialize().mirror_pending)
