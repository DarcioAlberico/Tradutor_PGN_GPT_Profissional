"""Janela de consulta não destrutiva da biblioteca de traduções."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from .translation_library import _legacy_bundle, _manifest_bundle, bundle_summary, list_bundles, review_percentage, search_bundles, sort_bundles, verify_bundle
from .translation_library import (StagingInspectionCanceled, format_staging_inspection, inspect_staging_directories,
                                  format_staging_details, inspect_staging_details,
                                  format_staging_verification, verify_staging_bundles)
from .library_integrity_batch import BatchIntegrityCanceled, format_integrity_batch, verify_bundles
from .background_task import TaskCanceled, run_with_progress
from .app_config import LANGUAGE_NAMES
from .library_preferences import parse_preferences, save_preferences
from .settings import load_settings
from .editor_widgets import attach_tooltip
from .window_utils import bring_window_to_front

PAGE_SIZE = 20
STATUS_OPTIONS = {"Todos": None, "Com manifesto": "ready", "Sem manifesto": "legacy",
                  "Incompleto": "incomplete", "Manifesto inválido": "invalid"}
ORDER_OPTIONS = {"Nome (A–Z)": "name", "Nome (Z–A)": "reverse_name",
                 "Mais recentes": "recent", "Mais antigos": "oldest",
                 "Mais falhas": "failures_desc", "Menos falhas": "failures_asc"}
FAILURE_OPTIONS = {"Falhas: Todas": None, "Falhas: Com falhas": "with",
                   "Falhas: Sem falhas": "without", "Falhas: Não informado": "unknown"}


def _staging_work(operation, root, **kwargs):
    """O trabalho de uma operacao sobre os temporarios, para `run_with_progress`.

    O "Cancelar" da barra chega a operacao como `should_cancel`, e a desistencia
    dela volta como `TaskCanceled`, que e o que a barra entende.
    """
    def work(task):
        try:
            return operation(root, should_cancel=task.cancelado, **kwargs)
        except StagingInspectionCanceled as exc:
            raise TaskCanceled() from exc
    return work


def _facet_values(items, attribute):
    return {getattr(item, attribute) or "" for item in items}


def _facet_options(prefix, values, describe):
    """Opcoes de um filtro de faceta: Todos, Nao informado (se houver) e os valores em ordem."""
    result = {f"{prefix}: Todos": None}
    if "" in values:
        result[f"{prefix}: Não informado"] = ""
    for value in sorted(values - {""}, key=str.casefold):
        result[f"{prefix}: {describe(value)}"] = value
    return result


def _language_label(code):
    return f"{LANGUAGE_NAMES.get(code, code)} ({code})"


def _provider_label(provider):
    return f"[{provider}]"


def _card_metadata(status_text, bundle):
    metadata = status_text
    if bundle.target_language:
        metadata += f"  •  {bundle.source_language or 'auto'} → {bundle.target_language}"
    if bundle.provider:
        metadata += f"  •  {bundle.provider}"
    if bundle.created_at:
        metadata += f"  •  {bundle.created_at[:10]}"
    if bundle.failed_comments is not None:
        metadata += f"  •  Falhas na geração: {bundle.failed_comments}"
    return metadata


def _library_status_message(load_error, ever_loaded, visible_count, total):
    if load_error:
        message = "Não foi possível ler a biblioteca. Confira o acesso e atualize."
        if ever_loaded:
            message += " A lista anterior pode estar desatualizada."
        return message
    if visible_count:
        return f"{total} pacote(s) encontrado(s)."
    return "Nenhum pacote encontrado. Traduza um PGN ou ajuste a busca."


_PROGRESS_MESSAGES = {
    "compatible": "sem vínculo confiável neste banco para consultar progresso.",
    "unlinked": "sem vínculo confiável neste banco para consultar progresso.",
    "ambiguous": "sem vínculo confiável neste banco para consultar progresso.",
    "integrity": "integridade do pacote não confirmada.",
    "no_occurrences": "sem ocorrências registradas para este arquivo e idioma.",
}
_PROGRESS_SUBSETS = ("doubt", "rejected", "pending_warnings", "pending_without_warnings")


def _progress_detail(result):
    """Detalhe dos subconjuntos dos pendentes, ou None se algum nao foi contado."""
    if not all(getattr(result, key, None) is not None for key in _PROGRESS_SUBSETS):
        return None
    return (f"Subconjuntos dos pendentes — dúvida: {result.doubt}; rejeitados: {result.rejected}; "
            f"com alerta QA: {result.pending_warnings}; sem alerta QA: {result.pending_without_warnings}. "
            "As categorias podem se sobrepor.")


def _progress_message(result, canceled):
    """Mensagem da consulta de progresso e o detalhe dos subconjuntos (None se nao ha)."""
    status = None if result is None else result.status
    if canceled or status == "canceled":
        return "consulta de progresso cancelada.", None
    if status == "ready":
        percentage = review_percentage(result.verified, result.total)
        message = f"{result.verified} de {result.total} comentários distintos verificados ({percentage}%); {result.pending} pendentes."
        return message, _progress_detail(result)
    return _PROGRESS_MESSAGES.get(status, "não foi possível consultar o progresso."), None


_INTEGRITY_MESSAGES = {
    "unavailable": "não pôde ser verificado",
    "changed": "mudou durante a verificação; tente novamente",
    "verified": "original e traduzido correspondem ao manifesto",
}


def _integrity_message(result, canceled):
    status = None if result is None else result.status
    if canceled or status == "canceled":
        return "verificação cancelada"
    if status == "mismatch":
        changed = [name for name, ok in (("original", result.original_ok), ("traduzido", result.translation_ok))
                   if ok is False]
        return f"divergência no arquivo {' e '.join(changed)}"
    return _INTEGRITY_MESSAGES.get(status, "não pôde ser verificado")


_REVIEW_FAILURE_MESSAGES = {
    "integrity": "Não foi possível confirmar a integridade do pacote para revisão.",
    "unlinked": "Este pacote não possui vínculo de revisão neste banco.",
    "no_occurrences": "Não há ocorrências registradas para este arquivo e idioma.",
    "ambiguous": "Há várias obras ou pares compatíveis; não é possível escolher automaticamente.",
}


def _published_message(result):
    message = f"Novo PGN criado:\n{result.translated_path}\n\nA versão anterior foi preservada."
    if not result.link_saved:
        message += "\n\nO vínculo de revisão não pôde ser salvo para o novo pacote."
    return message


def _missing_message(result):
    examples = "\n".join(f"• {item}" for item in result.missing_examples)
    message = (f"Não foi possível gerar: {result.missing} comentário(s) distinto(s) não têm tradução salva "
               "para este par de idiomas. Conclua as traduções e tente novamente.")
    if examples:
        message += f"\n\nExemplos:\n{examples}"
        if result.missing > len(result.missing_examples):
            message += "\nOutros comentários não foram exibidos."
    return message


def _regeneration_problem(result):
    """Dialogo e texto de uma regeracao que nao publicou nem pede confirmacao."""
    if result.status == "missing":
        return messagebox.showwarning, _missing_message(result)
    if result.status == "unsupported":
        return messagebox.showwarning, (f"Não foi possível gerar: o original contém {result.unsupported} "
                                        "comentário(s) no formato ';', que ainda não é traduzido pelo programa.")
    if result.status == "failed":
        return messagebox.showerror, ("Não foi possível gravar o novo pacote. "
                                      "Confira o espaço disponível e as permissões; a versão anterior foi preservada.")
    return messagebox.showwarning, ("Não foi possível confirmar a integridade ou o vínculo "
                                    "deste pacote com o banco de traduções.")


def show_selectable_report(parent, title, report):
    """Abre relatório somente leitura, selecionável e copiável."""
    dialog = ctk.CTkToplevel(parent)
    dialog.title(title)
    dialog.geometry("700x480")
    dialog.transient(parent)
    dialog.grid_columnconfigure(0, weight=1)
    dialog.grid_rowconfigure(0, weight=1)
    body = ctk.CTkFrame(dialog, fg_color="transparent")
    body.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
    body.grid_columnconfigure(0, weight=1)
    body.grid_rowconfigure(0, weight=1)
    dialog.report_text = tk.Text(body, wrap=tk.WORD, takefocus=True)
    dialog.report_text.grid(row=0, column=0, sticky="nsew")
    scrollbar = tk.Scrollbar(body, command=dialog.report_text.yview)
    scrollbar.grid(row=0, column=1, sticky="ns")
    dialog.report_text.configure(yscrollcommand=scrollbar.set)
    dialog.report_text.insert("1.0", report)
    dialog.report_text.configure(state="disabled")
    controls = ctk.CTkFrame(dialog, fg_color="transparent")
    controls.grid(row=1, column=0, sticky="e", padx=12, pady=(0, 12))

    def copy_report():
        try:
            dialog.clipboard_clear()
            dialog.clipboard_append(report)
        except tk.TclError:
            messagebox.showwarning(title, "Não foi possível copiar o relatório.", parent=dialog)

    def save_report():
        path = filedialog.asksaveasfilename(
            parent=dialog, title="Salvar relatório em novo arquivo", defaultextension=".txt",
            filetypes=[("Texto UTF-8", "*.txt"), ("Todos os arquivos", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as stream:
                stream.write(report)
        except FileExistsError:
            messagebox.showwarning(title, "O arquivo já existe. Escolha outro nome; ele não foi alterado.", parent=dialog)
        except OSError:
            messagebox.showwarning(title, "Não foi possível salvar. Um arquivo incompleto pode ter sido criado.", parent=dialog)

    dialog.copy_button = ctk.CTkButton(controls, text="Copiar relatório", command=copy_report)
    dialog.copy_button.pack(side=tk.LEFT, padx=(0, 8))
    dialog.save_button = ctk.CTkButton(controls, text="Salvar relatório…", command=save_report)
    dialog.save_button.pack(side=tk.LEFT, padx=(0, 8))
    ctk.CTkButton(controls, text="Fechar", width=100, command=dialog.destroy).pack(side=tk.LEFT)
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    bring_window_to_front(dialog, parent, maximize=False)
    dialog.report_text.focus_set()
    return dialog


class TranslationLibraryWindow:
    def __init__(self, parent, root_path, open_path, loader=list_bundles, verifier=verify_bundle,
                 review_resolver=None, on_review=None, progress_resolver=None, regenerator=None,
                 progress_resolver_cancellable=False):
        self.root_path = root_path
        self.open_path = open_path
        self.loader = loader
        self.verifier = verifier
        self.review_resolver = review_resolver
        self.on_review = on_review
        self.progress_resolver = progress_resolver
        self.progress_resolver_cancellable = progress_resolver_cancellable
        self.regenerator = regenerator
        self.preferences = parse_preferences(load_settings().get("translation_library"))
        self._preferences_pending = True
        self._loaded_successfully = False
        self._ever_loaded_successfully = False
        self._load_error = False
        self.items = []
        self.visible_bundles = []
        self.page_index = 0
        self.page_count = 0
        self.loading = False
        self._load_cancel = threading.Event()
        self._batching_filters = False
        self.closed = False
        self._poll_id = None
        self._results = queue.Queue()
        self.verifying = False
        self._batch_verifying = False
        self._batch_integrity_task = None
        self._integrity_cancel = threading.Event()
        self._verify_results = queue.Queue()
        self._verify_poll_id = None
        self.resolving_review = False
        self._review_results = queue.Queue()
        self._review_poll_id = None
        self.loading_progress = False
        self._progress_cancel = threading.Event()
        self._progress_results = queue.Queue()
        self._progress_poll_id = None
        self.win = ctk.CTkToplevel(parent)
        self.win.title("Biblioteca de traduções")
        self.win.geometry("850x600")
        self.win.minsize(600, 400)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.transient(parent)
        bring_window_to_front(self.win, parent, maximize=False)
        self.win.grid_columnconfigure(0, weight=1)
        self.win.grid_rowconfigure(3, weight=1)

        title = ctk.CTkLabel(self.win, text="Biblioteca de traduções", font=ctk.CTkFont(size=20, weight="bold"))
        title.grid(row=0, column=0, sticky="w", padx=20, pady=(16, 3))
        self.command_palette_button = ctk.CTkButton(
            self.win, text="Comandos (Ctrl+K)", width=155, command=self.open_command_palette,
        )
        self.command_palette_button.grid(row=0, column=0, sticky="e", padx=20, pady=(16, 3))
        ctk.CTkLabel(self.win, text="Busque sem acentos. Exemplos: origem:en, destino:pt, motor:google ou data:>=2026-01-01.",
                     anchor="w", text_color=("#555555", "#b0b0b0")).grid(row=1, column=0, sticky="ew", padx=20)
        controls = ctk.CTkFrame(self.win, fg_color="transparent")
        controls.grid(row=2, column=0, sticky="ew", padx=20, pady=12)
        controls.grid_columnconfigure(0, weight=1)
        self.query = tk.StringVar(master=self.win)
        self.search_entry = ctk.CTkEntry(controls, textvariable=self.query, placeholder_text="Buscar traduções (Ctrl+F)")
        attach_tooltip(self.search_entry, "Combine nome:abertura original:ingles traduzido:br idioma:pt; "
                       "origem:en destino:pt motor:google; "
                       "situação:com-manifesto, sem-manifesto, incompleto ou inválido; "
                       "data:2026, data:2026-01, data:2026-01-01, data:>=2026-01-01 ou data:?. "
                       "Use ? para dados não informados; "
                       "falhas:3, falhas:>=3 ou falhas:? filtram a contagem.")
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.refresh_button = ctk.CTkButton(controls, text="Atualizar", width=110, command=self.refresh)
        self.refresh_button.grid(row=0, column=1)
        self.clear_filters_button = ctk.CTkButton(controls, text="Limpar filtros (Ctrl+L)", width=145,
                                                  command=self.clear_filters)
        self.clear_filters_button.grid(row=0, column=2, padx=(8, 0))
        attach_tooltip(self.clear_filters_button, "Filtros e ordenação são lembrados; a busca textual não é salva.")
        self.staging_button = ctk.CTkButton(controls, text="Temporários…", width=120, command=self.inspect_staging)
        self.staging_button.grid(row=0, column=3, padx=(8, 0))
        filters = ctk.CTkFrame(controls, fg_color="transparent")
        filters.grid(row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))
        self.status_filter = tk.StringVar(master=self.win, value=self._label_for(STATUS_OPTIONS, self.preferences["status"]))
        self.order_var = tk.StringVar(master=self.win, value=self._label_for(ORDER_OPTIONS, self.preferences["order"]))
        ctk.CTkLabel(filters, text="Situação:").pack(side="left", padx=(0, 5))
        ctk.CTkOptionMenu(filters, variable=self.status_filter, values=list(STATUS_OPTIONS), width=145).pack(side="left", padx=(0, 12))
        ctk.CTkLabel(filters, text="Ordenar:").pack(side="left", padx=(0, 5))
        ctk.CTkOptionMenu(filters, variable=self.order_var, values=list(ORDER_OPTIONS), width=135).pack(side="left")
        self.failure_filter = tk.StringVar(master=self.win, value=self._label_for(FAILURE_OPTIONS, self.preferences["failures"]))
        ctk.CTkOptionMenu(filters, variable=self.failure_filter, values=list(FAILURE_OPTIONS), width=135).pack(side="left", padx=(8, 0))
        facets = ctk.CTkFrame(controls, fg_color="transparent")
        facets.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        self.source_filter = tk.StringVar(master=self.win, value="Origem: Todos")
        self.target_filter = tk.StringVar(master=self.win, value="Destino: Todos")
        self.provider_filter = tk.StringVar(master=self.win, value="Motor: Todos")
        self._source_options = {"Origem: Todos": None}
        self._target_options = {"Destino: Todos": None}
        self._provider_options = {"Motor: Todos": None}
        self.source_menu = ctk.CTkOptionMenu(facets, variable=self.source_filter, values=list(self._source_options), width=160)
        self.source_menu.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.target_menu = ctk.CTkOptionMenu(facets, variable=self.target_filter, values=list(self._target_options), width=160)
        self.target_menu.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.provider_menu = ctk.CTkOptionMenu(facets, variable=self.provider_filter, values=list(self._provider_options), width=160)
        self.provider_menu.pack(side="left", fill="x", expand=True)
        self.cards = ctk.CTkScrollableFrame(self.win, fg_color="transparent")
        self.cards.grid(row=3, column=0, sticky="nsew", padx=16)
        self.cards.grid_columnconfigure(0, weight=1)
        pager = ctk.CTkFrame(self.win, fg_color="transparent")
        pager.grid(row=4, column=0, sticky="ew", padx=20, pady=(5, 0))
        self.previous_button = ctk.CTkButton(pager, text="Anterior (Alt+←)", width=135, command=self.previous_page)
        self.previous_button.pack(side="left")
        self.page_label = ctk.CTkLabel(pager, text="Página 0 de 0", width=120)
        self.page_label.pack(side="left", padx=8)
        self.next_button = ctk.CTkButton(pager, text="Próxima (Alt+→)", width=135, command=self.next_page)
        self.next_button.pack(side="left")
        self.active_filters_label = ctk.CTkLabel(pager, text="Filtros: 0", anchor="e", text_color=("#555555", "#b0b0b0"))
        self.active_filters_label.pack(side="right")
        status = ctk.CTkFrame(self.win, fg_color="transparent")
        status.grid(row=5, column=0, sticky="ew", padx=20, pady=(6, 2))
        self.cancel_integrity_button = ctk.CTkButton(status, text="Cancelar verificação", width=150,
                                                    command=self.cancel_integrity, state="disabled")
        self.cancel_integrity_button.pack(side="right", padx=(8, 0))
        self.batch_integrity_button = ctk.CTkButton(status, text="Verificar filtrados", width=145,
                                                    command=self.check_filtered_integrity)
        self.batch_integrity_button.pack(side="right", padx=(8, 0))
        attach_tooltip(self.batch_integrity_button, "Verifica todos os pacotes dos filtros, inclusive outras páginas.")
        self.status_label = ctk.CTkLabel(status, text="", anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.progress_detail_label = ctk.CTkLabel(self.win, text="", anchor="w", justify=tk.LEFT, wraplength=500)
        self.progress_detail_label.grid(row=6, column=0, sticky="ew", padx=20, pady=(0, 10))
        self.query.trace_add("write", self._filter)
        self.status_filter.trace_add("write", self._filter)
        self.order_var.trace_add("write", self._filter)
        self.failure_filter.trace_add("write", self._filter)
        self.source_filter.trace_add("write", self._filter)
        self.target_filter.trace_add("write", self._filter)
        self.provider_filter.trace_add("write", self._filter)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.bind("<Control-f>", lambda _event: self.focus_search())
        self.win.bind("<Control-k>", self.open_command_palette)
        self.win.bind("<Control-K>", self.open_command_palette)
        self.win.bind("<Alt-Left>", lambda _event: self._page_shortcut(-1))
        self.win.bind("<Alt-Right>", lambda _event: self._page_shortcut(1))
        self.win.bind("<Control-l>", lambda _event: self.clear_filters_shortcut())
        self.win.bind("<F5>", lambda _event: self.refresh_shortcut())
        self.win.bind("<Alt-Home>", lambda _event: self.first_page_shortcut())
        self.win.bind("<Alt-End>", lambda _event: self.last_page_shortcut())
        self.refresh()

    def open_command_palette(self, event=None):
        from .command_palette import open_library_command_palette
        return open_library_command_palette(self, event)

    @staticmethod
    def card_status(bundle):
        return {"ready": "Pacote com manifesto", "legacy": "Pacote anterior, sem manifesto",
                "incomplete": "Pacote incompleto", "invalid": "Manifesto inválido"}.get(bundle.status, "Estado desconhecido")

    @staticmethod
    def _label_for(options, value):
        return next((label for label, candidate in options.items() if candidate == value), next(iter(options)))

    def refresh(self):
        if self.closed or self.loading:
            return
        self.loading = True
        self._load_cancel.clear()
        self.refresh_button.configure(text="Cancelar", command=self.cancel_loading, state="normal")
        self.status_label.configure(text="Carregando biblioteca…")

        def work():
            try:
                if self.loader is list_bundles:
                    result = self.loader(self.root_path, should_cancel=self._load_cancel.is_set)
                else:
                    result = self.loader(self.root_path)
                self._results.put((True, result))
            except Exception:
                self._results.put((False, None))

        threading.Thread(target=work, daemon=True).start()
        self._poll_id = self.win.after(30, self._poll)

    def cancel_loading(self):
        if self.loading and not self.closed:
            self._load_cancel.set()
            self.refresh_button.configure(state="disabled")
            self.status_label.configure(text="Cancelando leitura da biblioteca…")

    def inspect_staging(self):
        if self.closed:
            return
        work = _staging_work(inspect_staging_directories, self.root_path)

        def done(result):
            if not self.closed:
                messagebox.showinfo("Temporários de tradução", format_staging_inspection(result), parent=self.win)

        run_with_progress(self.win, "Inspecionar temporários", work, on_success=done,
                          on_error=lambda error: messagebox.showerror(
                              "Temporários de tradução", f"Não foi possível concluir a inspeção:\n{error}", parent=self.win),
                          message="Procurando pastas temporárias antigas…")

    def inspect_staging_details(self, *, include_recent=False):
        if self.closed:
            return

        work = _staging_work(inspect_staging_details, self.root_path,
                             min_age_seconds=0 if include_recent else 86400)

        def done(result):
            if not self.closed:
                show_selectable_report(self.win, "Detalhes de temporários",
                                       format_staging_details(result, include_recent=include_recent))

        run_with_progress(self.win, "Detalhes de temporários", work, on_success=done,
                          on_error=lambda _error: messagebox.showerror(
                              "Detalhes de temporários", "Não foi possível concluir a inspeção.", parent=self.win),
                          message=("Lendo metadados das pastas temporárias…" if include_recent else
                                   "Lendo metadados das pastas temporárias antigas…"))

    def inspect_recent_staging(self):
        """Inclui pastas de qualquer idade, inclusive as de execuções ativas."""
        if self.closed:
            return

        work = _staging_work(inspect_staging_directories, self.root_path, min_age_seconds=0)

        def done(result):
            if not self.closed:
                show_selectable_report(self.win, "Temporários de qualquer idade", format_staging_inspection(result))

        run_with_progress(self.win, "Listar temporários", work, on_success=done,
                          on_error=lambda _error: messagebox.showerror(
                              "Temporários", "Não foi possível concluir a listagem.", parent=self.win),
                          message="Procurando pastas temporárias…")

    def inspect_recent_staging_details(self):
        return self.inspect_staging_details(include_recent=True)

    def verify_staging(self, *, include_recent=False):
        if self.closed:
            return

        work = _staging_work(verify_staging_bundles, self.root_path,
                             min_age_seconds=0 if include_recent else 86400)

        def done(result):
            if not self.closed:
                show_selectable_report(self.win, "Integridade de temporários",
                                       format_staging_verification(result, include_recent=include_recent))

        run_with_progress(self.win, "Verificar temporários", work, on_success=done,
                          on_error=lambda _error: messagebox.showerror(
                              "Integridade de temporários", "Não foi possível concluir a verificação.", parent=self.win),
                          message="Conferindo arquivos temporários e manifestos…")

    def verify_recent_staging(self):
        return self.verify_staging(include_recent=True)

    def recover_staging(self):
        """RG-000B: publica os temporários antigos cujo manifesto confere."""
        self._run_staging_maintenance("recover")

    def quarantine_staging(self):
        """RG-000B: move os temporários antigos para a quarentena, sem apagar."""
        self._run_staging_maintenance("quarantine")

    def _run_staging_maintenance(self, kind):
        if self.closed:
            return
        from .staging_maintenance import (QUARANTINE_DIRNAME, format_staging_actions,
                                          quarantine_old_staging, recover_verified_staging)
        if kind == "recover":
            titulo = "Recuperar temporários"
            pergunta = ("Publicar como pacotes as pastas temporárias com pelo menos 24 horas cujos "
                        "hashes conferem com o manifesto?\n\nA idade não comprova abandono: se outra "
                        "instância ainda estiver traduzindo, ela perderá a publicação daquele arquivo. "
                        "Pastas sem manifesto conferido ficam onde estão.")
            operacao = recover_verified_staging
        else:
            titulo = "Quarentena de temporários"
            pergunta = ("Mover as pastas temporárias com pelo menos 24 horas para "
                        f"{QUARANTINE_DIRNAME}, dentro da biblioteca?\n\nNada é apagado e a operação "
                        "pode ser desfeita movendo as pastas de volta. Recupere antes as que conferem, "
                        "se quiser publicá-las.")
            operacao = quarantine_old_staging
        if not messagebox.askyesno(titulo, pergunta, parent=self.win):
            return
        work = _staging_work(operacao, self.root_path)

        def done(result):
            if self.closed:
                return
            show_selectable_report(self.win, titulo, format_staging_actions(result, kind=kind))
            if any(acao.outcome == "recovered" for acao in result):
                self.refresh()

        run_with_progress(self.win, titulo, work, on_success=done,
                          on_error=lambda error: messagebox.showerror(
                              titulo, "Não foi possível concluir a operação.", parent=self.win),
                          message="Processando pastas temporárias antigas…")

    def _poll(self):
        self._poll_id = None
        if self.closed:
            return
        try:
            ok, result = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self.win.after(30, self._poll)
            return
        self.refresh_button.configure(text="Atualizar", command=self.refresh, state="normal")
        if self._load_cancel.is_set():
            self.loading = False
            self._render()
            message = ("Leitura da biblioteca cancelada; lista anterior preservada."
                       if self._ever_loaded_successfully else "Leitura da biblioteca cancelada. Atualize para carregar a lista.")
            self.status_label.configure(text=message)
            return
        if not ok:
            self._loaded_successfully = False
            self._load_error = True
            self.loading = False
            self._render()
            return
        self.items = result
        self._refresh_facets(restore_preferences=True)
        self._loaded_successfully = True
        self._ever_loaded_successfully = True
        self._load_error = False
        self.loading = False
        self._render()

    def _refresh_facets(self, restore_preferences=False):
        self._source_options = _facet_options("Origem", _facet_values(self.items, "source_language"), _language_label)
        self._target_options = _facet_options("Destino", _facet_values(self.items, "target_language"), _language_label)
        self._provider_options = _facet_options("Motor", _facet_values(self.items, "provider"), _provider_label)
        for menu, variable, options in (
            (self.source_menu, self.source_filter, self._source_options),
            (self.target_menu, self.target_filter, self._target_options),
            (self.provider_menu, self.provider_filter, self._provider_options),
        ):
            menu.configure(values=list(options))
            if variable.get() not in options:
                variable.set(next(iter(options)))
        if self._preferences_pending and restore_preferences:
            for variable, options, key in (
                (self.source_filter, self._source_options, "source"),
                (self.target_filter, self._target_options, "target"),
                (self.provider_filter, self._provider_options, "provider"),
            ):
                variable.set(self._label_for(options, self.preferences[key]))
            self._preferences_pending = False

    def _filter(self, *_args):
        self.page_index = 0
        if not self.closed and not self.loading and not self._batching_filters:
            self._render()

    def clear_filters(self):
        self._batching_filters = True
        try:
            self.query.set("")
            self.status_filter.set("Todos")
            self.failure_filter.set("Falhas: Todas")
            self.source_filter.set("Origem: Todos")
            self.target_filter.set("Destino: Todos")
            self.provider_filter.set("Motor: Todos")
        finally:
            self._batching_filters = False
        self.page_index = 0
        if not self.closed and not self.loading:
            self._render()

    def clear_filters_shortcut(self):
        self.clear_filters()
        return "break"

    def clear_source_filter(self):
        self.source_filter.set("Origem: Todos")

    def clear_target_filter(self):
        self.target_filter.set("Destino: Todos")

    def clear_provider_filter(self):
        self.provider_filter.set("Motor: Todos")

    def refresh_shortcut(self):
        self.refresh()
        return "break"

    def first_page_shortcut(self):
        if not self.loading and self.page_index:
            self.page_index = 0
            self._render()
        return "break"

    def last_page_shortcut(self):
        if not self.loading and self.page_count and self.page_index != self.page_count - 1:
            self.page_index = self.page_count - 1
            self._render()
        return "break"

    def previous_page(self):
        if not self.loading and self.page_index > 0:
            self.page_index -= 1
            self._render()

    def focus_search(self):
        self.search_entry.focus_set()
        return "break"

    def _page_shortcut(self, direction):
        if direction < 0:
            self.previous_page()
        else:
            self.next_page()
        return "break"

    def next_page(self):
        if not self.loading and self.page_index + 1 < self.page_count:
            self.page_index += 1
            self._render()

    def _filtered_bundles(self):
        filtered = search_bundles(
            self.items, self.query.get(), STATUS_OPTIONS.get(self.status_filter.get()),
            source=self._source_options.get(self.source_filter.get()),
            target=self._target_options.get(self.target_filter.get()),
            provider=self._provider_options.get(self.provider_filter.get()),
            failures=FAILURE_OPTIONS.get(self.failure_filter.get()),
        )
        order = ORDER_OPTIONS.get(self.order_var.get(), "name")
        filtered = sort_bundles(filtered, "name" if order == "reverse_name" else order)
        if order == "reverse_name":
            filtered.reverse()
        return filtered

    def _render(self):
        active = sum((bool(self.query.get().strip()), self.status_filter.get() != "Todos",
                      self.failure_filter.get() != "Falhas: Todas", self.source_filter.get() != "Origem: Todos",
                      self.target_filter.get() != "Destino: Todos", self.provider_filter.get() != "Motor: Todos"))
        self.active_filters_label.configure(text=f"Filtros: {active}")
        for child in self.cards.winfo_children():
            child.destroy()
        filtered = self._filtered_bundles()
        self.page_count = (len(filtered) + PAGE_SIZE - 1) // PAGE_SIZE
        self.page_index = min(self.page_index, max(0, self.page_count - 1))
        start = self.page_index * PAGE_SIZE
        self.visible_bundles = filtered[start:start + PAGE_SIZE]
        self.page_label.configure(text=f"Página {self.page_index + 1 if self.page_count else 0} de {self.page_count}")
        self.previous_button.configure(state="normal" if self.page_index else "disabled")
        self.next_button.configure(state="normal" if self.page_index + 1 < self.page_count else "disabled")
        for row, bundle in enumerate(self.visible_bundles):
            self._render_card(row, bundle)
        self.status_label.configure(text=_library_status_message(
            self._load_error, self._ever_loaded_successfully, len(self.visible_bundles), len(filtered)))

    def _render_card(self, row, bundle):
        card = ctk.CTkFrame(self.cards, corner_radius=8)
        card.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text=bundle.directory.name, anchor="w",
                     font=ctk.CTkFont(weight="bold", size=15)).grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 0))
        ctk.CTkLabel(card, text=_card_metadata(self.card_status(bundle), bundle), anchor="w",
                     wraplength=650).grid(row=1, column=0, sticky="ew", padx=12)
        openable = bundle.status in ("ready", "legacy")
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.grid(row=2, column=0, sticky="w", padx=12, pady=(4, 10))
        ctk.CTkButton(buttons, text="Abrir pasta", width=100,
                      command=lambda item=bundle: self._open(item.directory)).pack(side="left", padx=(0, 6))
        if openable:
            ctk.CTkButton(buttons, text="Original", width=90,
                          command=lambda item=bundle: self.open_bundle_file(item, "original")).pack(side="left", padx=(0, 6))
            ctk.CTkButton(buttons, text="Traduzido", width=100,
                          command=lambda item=bundle: self.open_bundle_file(item, "translation")).pack(side="left")
        if bundle.status == "ready":
            ctk.CTkButton(buttons, text="Verificar integridade", width=145,
                          command=lambda item=bundle: self.check_integrity(item)).pack(side="left", padx=(6, 0))
        if openable:
            self._render_review_buttons(card, bundle)
        if openable and self.regenerator is not None:
            regenerate_button = ctk.CTkButton(card, text="Regerar PGN", width=145,
                                              command=lambda item=bundle: self.regenerate(item))
            regenerate_button.grid(row=4, column=0, sticky="w", padx=12, pady=(0, 10))
            attach_tooltip(regenerate_button, "Cria um novo pacote usando apenas correções salvas, sem retraduzir.")

    def _render_review_buttons(self, card, bundle):
        review_buttons = ctk.CTkFrame(card, fg_color="transparent")
        review_buttons.grid(row=3, column=0, sticky="w", padx=12, pady=(0, 10))
        if self.review_resolver is not None and self.on_review is not None:
            ctk.CTkButton(review_buttons, text="Revisar pendentes", width=145,
                          command=lambda item=bundle: self.review_bundle(item)).pack(side="left")
        if bundle.status == "ready" and self.progress_resolver is not None:
            ctk.CTkButton(review_buttons, text="Consultar progresso", width=145,
                          command=lambda item=bundle: self.show_review_progress(item)).pack(side="left", padx=(6, 0))
        ctk.CTkButton(review_buttons, text="Copiar resumo", width=120,
                      command=lambda item=bundle: self.copy_summary(item)).pack(side="left", padx=(6, 0))

    def open_bundle_file(self, bundle, kind):
        directory = bundle.directory
        if directory.is_symlink() or not directory.is_dir():
            self.status_label.configure(text="O pacote não está mais disponível. Atualize a biblioteca.")
            return
        current = _manifest_bundle(directory) if bundle.status == "ready" else _legacy_bundle(directory)
        path = current.original if kind == "original" else current.translated
        expected = bundle.original if kind == "original" else bundle.translated
        if current.status != bundle.status or path is None or path != expected:
            self.status_label.configure(text="O arquivo não está mais disponível. Atualize a biblioteca.")
            return
        self._open(path)

    def copy_summary(self, bundle):
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(bundle_summary(bundle))
            self.status_label.configure(text="Resumo copiado para a área de transferência.")
        except tk.TclError:
            self.status_label.configure(text="Não foi possível copiar o resumo.")

    def regenerate(self, bundle, confirmed_link=None):
        if self.closed or self.regenerator is None:
            return
        def work(task):
            if confirmed_link is None:
                return self.regenerator(bundle.directory, task)
            return self.regenerator(bundle.directory, task, confirmed_link)
        def done(result):
            if not self.closed:
                self._show_regeneration(bundle, result)
        def canceled(_unused):
            if not self.closed:
                self.status_label.configure(text="Cancelamento solicitado. Confira a biblioteca para ver o resultado.")
                self.refresh()
        run_with_progress(self.win, "Regerar PGN", work, on_success=done, on_cancel=canceled,
                          on_error=lambda _error: messagebox.showerror("Regerar PGN", "Não foi possível regerar o PGN.", parent=self.win),
                          message="Preparando PGN com as traduções salvas…")

    def _show_regeneration(self, bundle, result):
        if result.status == "published":
            messagebox.showinfo("Regerar PGN", _published_message(result), parent=self.win)
            self.refresh()
        elif result.status == "compatible" and result.link is not None:
            link = result.link
            accepted = messagebox.askyesno("Regerar PGN", "Foi encontrada uma obra com o mesmo original "
                                           f"e idiomas {link.source_language or 'não declarado'} → {link.target_language}.\n\n"
                                           f"Arquivo registrado: {link.source_file}\n\n"
                                           "Ela pode pertencer a outra execução. Usar as traduções dessa obra?",
                                           parent=self.win)
            if accepted:
                self.regenerate(bundle, confirmed_link=link)
        elif result.status == "canceled":
            self.status_label.configure(text="Geração cancelada.")
        else:
            dialog, message = _regeneration_problem(result)
            dialog("Regerar PGN", message, parent=self.win)

    def check_filtered_integrity(self):
        if self.closed:
            return
        if self.loading or self.verifying or self._batch_verifying or self.loading_progress:
            self.status_label.configure(text="Aguarde a operação em andamento.")
            return
        bundles = tuple(self._filtered_bundles())
        if not bundles:
            self.status_label.configure(text="Nenhum pacote corresponde aos filtros.")
            return
        self._batch_verifying = True
        self.batch_integrity_button.configure(state="disabled")
        verifier = self.verifier

        def work(task):
            def check(path, should_cancel=None):
                if verifier is verify_bundle:
                    return verifier(path, should_cancel=should_cancel)
                return verifier(path)
            try:
                return verify_bundles(bundles, verifier=check, should_cancel=task.cancelado, progress=task.report)
            except BatchIntegrityCanceled as exc:
                raise TaskCanceled() from exc

        def finish():
            self._batch_verifying = False
            self._batch_integrity_task = None
            if not self.closed:
                self.batch_integrity_button.configure(state="normal")

        def done(result):
            finish()
            if not self.closed:
                messagebox.showinfo("Integridade dos pacotes", format_integrity_batch(result), parent=self.win)

        def canceled(_result):
            finish()
            if not self.closed:
                self.status_label.configure(text="Verificação em lote cancelada; resultados parciais descartados.")

        def failed(_error):
            finish()
            if not self.closed:
                messagebox.showerror("Integridade dos pacotes", "Não foi possível concluir a verificação.", parent=self.win)

        try:
            task = run_with_progress(self.win, "Verificar pacotes filtrados", work, on_success=done,
                                     on_cancel=canceled, on_error=failed, message="Conferindo integridade dos pacotes…")
            if self._batch_verifying:
                self._batch_integrity_task = task
        except Exception:
            finish()
            raise

    def check_integrity(self, bundle):
        if self.closed:
            return
        if self.verifying or self._batch_verifying or self.loading_progress:
            self.status_label.configure(text="Aguarde a verificação em andamento.")
            return
        self.verifying = True
        self._integrity_cancel.clear()
        self.cancel_integrity_button.configure(state="normal")
        self.status_label.configure(text=f"Verificando {bundle.directory.name}…")

        def work():
            try:
                if self.verifier is verify_bundle:
                    result = self.verifier(bundle.directory, should_cancel=self._integrity_cancel.is_set)
                else:
                    result = self.verifier(bundle.directory)
            except Exception:
                result = None
            self._verify_results.put((bundle.directory.name, result))

        threading.Thread(target=work, daemon=True).start()
        self._verify_poll_id = self.win.after(30, self._poll_integrity)

    def cancel_integrity(self):
        if self.verifying and not self.closed:
            self._integrity_cancel.set()
            self.cancel_integrity_button.configure(state="disabled")
            self.status_label.configure(text="Cancelando verificação de integridade…")

    def review_bundle(self, bundle):
        if self.closed or self.review_resolver is None or self.on_review is None:
            return
        if self.resolving_review:
            self.status_label.configure(text="Aguarde a busca da revisão em andamento.")
            return
        self.resolving_review = True
        self.status_label.configure(text=f"Localizando revisão de {bundle.directory.name}…")

        def work():
            try:
                result = self.review_resolver(bundle.directory)
            except Exception:
                result = None
            self._review_results.put(result)

        threading.Thread(target=work, daemon=True).start()
        self._review_poll_id = self.win.after(30, self._poll_review)

    def show_review_progress(self, bundle):
        if self.closed or self.progress_resolver is None:
            return
        if self.loading_progress or self.verifying or self._batch_verifying:
            self.status_label.configure(text="Aguarde a verificação ou consulta em andamento.")
            return
        self.loading_progress = True
        self._progress_cancel.clear()
        self.progress_detail_label.configure(text="")
        self.cancel_integrity_button.configure(text="Cancelar consulta", command=self.cancel_review_progress, state="normal")
        self.status_label.configure(text=f"Consultando progresso de {bundle.directory.name}…")

        def work():
            try:
                if self.progress_resolver_cancellable:
                    result = self.progress_resolver(bundle.directory, should_cancel=self._progress_cancel.is_set)
                else:
                    result = self.progress_resolver(bundle.directory)
            except Exception:
                result = None
            self._progress_results.put((bundle.directory.name, result))

        threading.Thread(target=work, daemon=True).start()
        self._progress_poll_id = self.win.after(30, self._poll_progress)

    def cancel_review_progress(self):
        if self.loading_progress and not self.closed:
            self._progress_cancel.set()
            self.cancel_integrity_button.configure(state="disabled")
            self.status_label.configure(text="Cancelando consulta de progresso…")

    def _poll_progress(self):
        self._progress_poll_id = None
        if self.closed:
            return
        try:
            name, result = self._progress_results.get_nowait()
        except queue.Empty:
            self._progress_poll_id = self.win.after(30, self._poll_progress)
            return
        self.loading_progress = False
        self.cancel_integrity_button.configure(text="Cancelar verificação", command=self.cancel_integrity, state="disabled")
        message, detail = _progress_message(result, self._progress_cancel.is_set())
        if detail is not None:
            self.progress_detail_label.configure(text=detail)
        self.status_label.configure(text=f"{name}: {message}")

    def _poll_review(self):
        self._review_poll_id = None
        if self.closed:
            return
        try:
            result = self._review_results.get_nowait()
        except queue.Empty:
            self._review_poll_id = self.win.after(30, self._poll_review)
            return
        self.resolving_review = False
        if result is not None and result.status in ("ready", "compatible") and result.link is not None:
            self._open_resolved_review(result)
            return
        self.status_label.configure(text=_REVIEW_FAILURE_MESSAGES.get(getattr(result, "status", None),
                                                                      "Não foi possível localizar a revisão."))

    def _open_resolved_review(self, result):
        link = result.link
        if result.status == "ready":
            self.status_label.configure(text="Abrindo revisão dos comentários pendentes.")
            self.on_review(link)
        else:
            accepted = messagebox.askyesno(
                "Revisão compatível",
                "Foi encontrada no banco uma obra com o mesmo conteúdo original e os idiomas "
                f"{link.source_language or 'não declarado'} → {link.target_language}.\n\n"
                f"Arquivo registrado: {link.source_file}\n\n"
                "Ela pode pertencer a outra execução. Abrir os comentários pendentes dessa obra?",
                parent=self.win,
            )
            if accepted:
                self.status_label.configure(text="Abrindo revisão compatível dos comentários pendentes.")
                self.on_review(link)
            else:
                self.status_label.configure(text="Revisão compatível não aberta.")

    def _poll_integrity(self):
        self._verify_poll_id = None
        if self.closed:
            return
        try:
            name, result = self._verify_results.get_nowait()
        except queue.Empty:
            self._verify_poll_id = self.win.after(30, self._poll_integrity)
            return
        self.verifying = False
        self.cancel_integrity_button.configure(state="disabled")
        message = _integrity_message(result, self._integrity_cancel.is_set())
        self.status_label.configure(text=f"{name}: {message}.")

    def open_library_folder(self):
        if self.closed:
            return
        path = Path(self.root_path)
        if not path.is_dir():
            self.status_label.configure(text="A pasta da biblioteca não está disponível.")
            return
        self._open(path)

    def _open(self, path):
        try:
            self.open_path(str(path))
        except OSError as exc:
            messagebox.showerror("Biblioteca", f"Não foi possível abrir o item:\n{exc}", parent=self.win)

    def close(self):
        if self.closed:
            return
        if self._loaded_successfully and not self.loading:
            self._save_filter_preferences()
        self.closed = True
        self._load_cancel.set()
        self._integrity_cancel.set()
        self._progress_cancel.set()
        if self._batch_integrity_task is not None:
            self._batch_integrity_task.cancel()
        for poll_id in (self._poll_id, self._verify_poll_id, self._review_poll_id, self._progress_poll_id):
            if poll_id is not None:
                self.win.after_cancel(poll_id)
        self.win.destroy()

    def _save_filter_preferences(self):
        values = parse_preferences({
            "status": STATUS_OPTIONS.get(self.status_filter.get()),
            "order": ORDER_OPTIONS.get(self.order_var.get()),
            "failures": FAILURE_OPTIONS.get(self.failure_filter.get()),
            "source": self._source_options.get(self.source_filter.get()),
            "target": self._target_options.get(self.target_filter.get()),
            "provider": self._provider_options.get(self.provider_filter.get()),
        })
        try:
            save_preferences(values)
        except (OSError, ValueError):
            messagebox.showwarning(
                "Biblioteca", "Não foi possível salvar os filtros e a ordenação. "
                "As configurações existentes foram preservadas.", parent=self.win,
            )
