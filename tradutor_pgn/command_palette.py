"""Paleta de comandos da janela principal e suas condições de disponibilidade."""
from dataclasses import dataclass
import os
import tkinter as tk
from tkinter import messagebox
import unicodedata

import customtkinter as ctk

from .window_utils import bring_window_to_front


@dataclass(frozen=True)
class Command:
    id: str
    label: str
    keywords: str
    action: str
    reason: str | None = None
    shortcut: str = ""


def _start_reason(app):
    source = app.source_path.get().strip()
    if app.is_processing:
        return "Há uma tradução em andamento."
    if not source:
        return "Selecione um arquivo ou pasta PGN."
    if not os.path.exists(source):
        return "O arquivo ou pasta selecionado não existe."
    return None


def _review_run_reason(app):
    last_run = getattr(app, "last_run", None)
    if isinstance(last_run, dict) and last_run.get("files"):
        return None
    return "Nenhuma execução registrou arquivos para revisão."


def _flow_reasons(app):
    """Motivos de pausar, continuar e cancelar, nessa ordem."""
    canceled = app.cancel_flag.is_set()
    paused = app.pause_flag.is_set()
    if not app.is_processing:
        return ("Nenhuma tradução está em andamento.",) * 3
    if canceled:
        return ("O cancelamento já foi solicitado.",) * 3
    if paused:
        return "A tradução já está pausada.", None, None
    return None, "A tradução não está pausada.", None


def _retry_reason(app):
    if app.is_processing:
        return "Há uma tradução em andamento."
    if app.retry_button.cget("state") == "disabled":
        return "Não há falhas disponíveis para reprocessar."
    return None


def commands_for(app):
    reason = _start_reason(app)
    review_reason = _review_run_reason(app)
    verification_reason = ("A verificação de dados já está em andamento."
                           if getattr(app, "_data_verification_active", False) else None)
    metrics_reason = ("Nenhuma execução nesta janela para exportar."
                      if getattr(app, "_translation_metrics", None) is None else None)
    pause_reason, resume_reason, cancel_reason = _flow_reasons(app)
    retry_reason = _retry_reason(app)
    return (
        Command("file", "Selecionar arquivo PGN", "abrir arquivo escolher", "select_file"),
        Command("directory", "Selecionar pasta de PGNs", "abrir pasta escolher diretorio", "select_directory"),
        Command("start", "Iniciar tradução", "traduzir iniciar arquivo", "start_translation", reason),
        Command("retry", "Reprocessar falhas", "tentar novamente arquivos pendentes", "retry_failed_translation", retry_reason),
        Command("pause", "Pausar tradução", "pausar suspender processamento", "pause_translation", pause_reason),
        Command("resume", "Continuar tradução", "retomar prosseguir processamento", "resume_translation", resume_reason),
        Command("cancel", "Cancelar tradução", "interromper parar processamento", "cancel_translation", cancel_reason),
        Command("library", "Abrir Biblioteca", "traduzidos livros pacotes", "open_translation_library"),
        Command("edit_translations", "Editar traduções", "editor revisar comentarios", "open_edit_window"),
        Command("review", "Revisar pendentes da última execução", "revisao pendencias traduzidos", "review_last_run", review_reason),
        Command("glossary", "Abrir glossário", "regras termos editar", "open_glossary_window"),
        Command("new_rule", "Criar regra no glossário", "nova entrada termos", "_new_glossary_entry"),
        Command("export_tmx", "Exportar memória TMX", "exportar tmx memoria traducao", "export_tmx"),
        Command("verify_data", "Verificar meus dados", "integridade diagnostico banco glossario", "verify_user_data", verification_reason),
        Command("export_metrics", "Exportar métricas locais da execução", "eventos contagens relatório json", "export_translation_metrics", metrics_reason),
        Command("settings", "Abrir configurações", "preferencias opcoes ajustes", "open_settings_window"),
    )


def _normalize(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if unicodedata.category(c) != "Mn")


def filter_commands(commands, query):
    """Termos sem acento em rotulo, palavras-chave e atalho. Um termo com `+`
    e um atalho e casa o atalho INTEIRO: `ctrl+f` nao traz o `Ctrl+F7`."""
    terms = _normalize(query).split()

    def casa(item, term):
        texto = _normalize(item.label + " " + item.keywords)
        if "+" in term:
            return term == _normalize(item.shortcut) or term in texto
        return term in texto + " " + _normalize(item.shortcut)

    return [item for item in commands if all(casa(item, term) for term in terms)]


def _glossary_save_reason(editor):
    save_button = getattr(editor, "buttons", {}).get("Salvar")
    if save_button is not None and save_button.cget("state") == "disabled":
        return "Salvar está indisponível no estado atual do glossário."
    return None


def _glossary_editor_reasons(editor, state):
    """Motivos que so existem com um editor aberto: marcacao e ultima importacao."""
    if editor is None:
        return {}
    return {
        "marked": None if getattr(state, "marked_ids", ()) else "Não há regras marcadas.",
        "mark_current": "Selecione uma regra para marcar." if getattr(state, "selected_id", None) is None else None,
        "mark_filtered": None if getattr(state, "filtered_indices", ()) else "Não há regras no filtro atual.",
        "import": ("Nenhuma importação concluída nesta janela."
                   if getattr(editor, "last_import_result", None) is None else None),
    }


def _glossary_step_reasons(state):
    """Motivos de regra anterior e proxima pela posicao da regra aberta no filtro."""
    if state is None:
        return None, None
    visible = state.filtered_indices
    if not visible:
        return "Não há regras no filtro atual.", "Não há regras no filtro atual."
    if state.selected_index not in visible:
        return None, None
    index = visible.index(state.selected_index)
    return ("Esta é a primeira regra do filtro." if index == 0 else None,
            "Esta é a última regra do filtro." if index == len(visible) - 1 else None)


def glossary_commands(editor=None):
    save_reason = _glossary_save_reason(editor)
    state = getattr(editor, "state", None)
    editor_reasons = _glossary_editor_reasons(editor, state)
    marked_reason = editor_reasons.get("marked")
    mark_current_reason = editor_reasons.get("mark_current")
    mark_filtered_reason = editor_reasons.get("mark_filtered")
    import_reason = editor_reasons.get("import")
    previous_reason, next_reason = _glossary_step_reasons(state)
    return (
        Command("new", "Nova regra", "criar entrada", "new_entry", shortcut="Ctrl+N"),
        Command("save", "Salvar regra", "gravar", "save_current", save_reason, shortcut="Ctrl+S"),
        Command("search", "Buscar regras", "pesquisar lista", "focus_search", shortcut="Ctrl+L"),
        Command("preview", "Testar regra", "focar texto previa", "focus_preview", shortcut="Ctrl+T"),
        Command("clear_preview", "Limpar texto de teste", "apagar previa", "clear_preview_shortcut", shortcut="Ctrl+Shift+T"),
        Command("previous", "Regra anterior", "entrada anterior", "previous", previous_reason, shortcut="Alt+←"),
        Command("next", "Próxima regra", "entrada seguinte", "next", next_reason, shortcut="Alt+→"),
        Command("preview_all", "Aplicar catálogo à prévia", "testar regras texto", "apply_all_to_preview"),
        Command("explain", "Entender esta regra", "analisar precedência impacto", "explain_current_rule"),
        Command("copy_preview", "Copiar resultado da prévia", "copiar teste", "copy_preview"),
        Command("clear_filters", "Limpar filtros do glossário", "busca diagnóstico", "clear_all_filters"),
        Command("mark_selected", "Marcar ou desmarcar regra aberta", "seleção lote", "toggle_marked_entry", mark_current_reason, shortcut="Ctrl+M"),
        Command("mark_filtered", "Marcar todas as regras do filtro", "seleção lote páginas", "mark_filtered", mark_filtered_reason),
        Command("clear_marked", "Limpar regras marcadas", "seleção lote", "clear_marked", marked_reason),
        Command("copy_marked_summary", "Copiar resumo das regras marcadas", "seleção lote contagens", "copy_marked_summary", marked_reason),
        Command("bulk_priority", "Alterar prioridade das regras marcadas", "seleção lote", "bulk_priority", marked_reason),
        Command("bulk_scope", "Alterar escopo das regras marcadas", "seleção lote idiomas", "bulk_scope", marked_reason),
        Command("bulk_type", "Alterar tipo das regras marcadas", "seleção lote automática sugestão limpeza", "bulk_type", marked_reason),
        Command("bulk_delete", "Excluir regras marcadas", "seleção lote apagar remover", "bulk_delete", marked_reason),
        Command("compare_sample", "Comparar edição no texto de teste", "simular impacto regra amostra", "compare_draft_preview"),
        Command("compare_pending", "Comparar edição nas traduções pendentes", "simular impacto banco", "compare_draft_preview"),
        Command("explain_preview", "Explicar resultado da prévia", "regras aplicadas substituições", "show_preview_explanation"),
        Command("restore_backup", "Restaurar backup do glossário", "restauração prévia sqlite", "restore_backup"),
        Command("backup", "Criar backup do glossário", "cópia segurança", "create_backup_now"),
        Command("inspect_backup", "Inspecionar backup do glossário", "validar hash contagem sqlite", "inspect_glossary_backup"),
        Command("export", "Exportar glossário CSV", "arquivo regras", "export_csv"),
        Command("import", "Importar glossário CSV", "arquivo regras prévia", "import_csv"),
        Command("copy_import_report", "Copiar relatório da última importação (contém textos)",
                "relatorio importacao auditoria json", "copy_last_import_report", import_reason),
        Command("save_import_report", "Salvar relatório da última importação (contém textos)",
                "exportar relatorio importacao auditoria json", "save_last_import_report", import_reason),
        Command("copy_summary", "Copiar resumo do filtro", "estatísticas tipos escopos prioridades avisos", "copy_filtered_summary"),
    )


def run_glossary_command(editor, command_id):
    command = next((item for item in glossary_commands(editor) if item.id == command_id), None)
    if command is None:
        return "Comando desconhecido."
    if command.reason:
        return command.reason
    if command.id in ("compare_sample", "compare_pending"):
        editor.compare_draft_preview(database=command.id == "compare_pending")
    elif command.action in ("previous", "next"):
        editor.step_entry(-1 if command.action == "previous" else 1)
    else:
        getattr(editor, command.action)()
    return None


def _review_line_reasons(editor):
    """Motivos ligados a linha aberta no editor de revisao; sem editor, nenhum."""
    if editor is None:
        return {}
    row_reason = None if editor.current.get("id") else "Selecione uma tradução para usar este comando."
    single_position = row_reason or getattr(editor, "origin_occurrences", 0) <= 1
    return {
        "row": row_reason,
        "history": (None if getattr(getattr(editor, "state", None), "history_stack", ())
                    else "Não há ponto anterior para retornar."),
        "board": None if getattr(editor, "board_fen", None) else "Não há posição disponível para esta linha.",
        "occurrences": "Esta tradução não possui múltiplas posições disponíveis." if single_position else None,
        "source": (None if getattr(editor, "selected_source_file", lambda: None)()
                   else "Escolha um arquivo no filtro Arquivo."),
    }


def _review_batch_reasons(editor, state):
    if editor is None:
        return None, None
    return (None if getattr(state, "rows", ()) else "Não há traduções na página atual.",
            None if getattr(state, "selected_ids", ()) else "Não há traduções marcadas.")


def _review_suggestion_reasons(editor, state, row_reason):
    """Motivos de aplicar a sugestao escolhida e de pre-visualizar todas."""
    suggestions = getattr(editor, "current_suggestions", ())
    suggestion_index = getattr(state, "selected_suggestion", None)
    if row_reason or editor is None:
        return row_reason, row_reason
    chosen = isinstance(suggestion_index, int) and 0 <= suggestion_index < len(suggestions)
    return (None if chosen else "Selecione uma sugestão disponível.",
            None if suggestions else "Não há sugestões disponíveis.")


def review_commands(editor=None):
    line_reasons = _review_line_reasons(editor)
    row_reason = line_reasons.get("row")
    history_reason = line_reasons.get("history")
    board_reason = line_reasons.get("board")
    occurrences_reason = line_reasons.get("occurrences")
    source_reason = line_reasons.get("source")
    state = getattr(editor, "state", None)
    page_reason, selection_reason = _review_batch_reasons(editor, state)
    one_suggestion_reason, suggestions_reason = _review_suggestion_reasons(editor, state, row_reason)
    return (
        Command("search_list", "Buscar na lista", "pesquisar comentarios", "focus_search", shortcut="Ctrl+L"),
        Command("search_text", "Buscar na tradução", "procurar texto", "focus_editor_find", shortcut="Ctrl+F"),
        Command("save", "Salvar tradução", "gravar alteracoes", "save_shortcut", row_reason, shortcut="Ctrl+S"),
        Command("verify", "Salvar e verificar", "aprovar traducao", "verify_shortcut", row_reason, shortcut="Ctrl+Enter"),
        Command("history", "Abrir histórico", "edicoes anteriores", "open_history_window", row_reason, shortcut="Ctrl+H"),
        Command("qa", "Próximo aviso de qualidade", "revisar alerta qa", "next_quality_warning_shortcut", shortcut="F7"),
        Command("frequent_warning", "Outro aviso QA pendente mais frequente", "revisar alerta ocorrências", "go_to_frequent_warning", shortcut="Ctrl+F7"),
        Command("shortcuts", "Lista de atalhos", "ajuda teclado", "open_shortcuts_window", shortcut="F1"),
        Command("previous", "Linha anterior", "navegar voltar revisão", "previous_shortcut", row_reason, shortcut="Alt+←"),
        Command("next", "Próxima linha", "navegar avançar revisão", "next_shortcut", row_reason, shortcut="Alt+→"),
        Command("back", "Voltar ao ponto anterior", "retornar busca navegação", "go_back_shortcut", history_reason, shortcut="Alt+Backspace"),
        Command("verify_next", "Verificar e avançar", "salvar aprovar próxima", "mark_and_next_shortcut", row_reason, shortcut="Ctrl+Shift+Enter"),
        Command("board", "Descrição da posição", "tabuleiro xadrez fen", "show_board_description", board_reason, shortcut="F8"),
        Command("occurrences", "Ver todas as posições", "ocorrências comentário capítulos", "open_occurrences_window", occurrences_reason),
        Command("context_comparison", "Comparar contextos registrados", "ocorrências posições fen repetição", "show_occurrence_contexts", row_reason),
        Command("repeated", "Abrir trocas repetidas", "curadoria obra glossário", "open_repeated_edits_window", source_reason),
        Command("pending", "Marcar como pendente", "revisão status", "mark_pending", row_reason),
        Command("copy_original", "Copiar original para tradução", "texto substituir", "copy_original_to_translation", row_reason),
        Command("restore", "Restaurar tradução salva", "descartar alterações", "restore_saved_translation", row_reason),
        Command("select_row", "Marcar linha para lote", "seleção", "toggle_current_row_selection", row_reason, shortcut="Ctrl+M"),
        Command("clear_search", "Limpar busca da lista", "filtro pesquisa", "clear_search"),
        Command("glossary", "Abrir editor de glossário", "regras termos", "open_integrated_glossary_editor"),
        Command("qa_export", "Exportar relatório de qualidade", "avisos qa", "export_quality_report"),
        Command("toggle_suggestions", "Mostrar ou ocultar painel de sugestões", "recolher expandir painel lateral", "toggle_suggestions"),
        Command("bookmark_save", "Guardar ponto de revisão", "salvar posição sessão", "save_review_bookmark", row_reason),
        Command("bookmark_restore", "Retomar ponto de revisão", "voltar sessão guardada", "restore_review_bookmark"),
        Command("bookmark_clear", "Apagar ponto de revisão", "remover sessão guardada", "clear_review_bookmark"),
        Command("session_goal", "Definir meta da sessão", "revisão objetivo", "set_review_session_goal"),
        Command("session_show", "Ver progresso da sessão", "revisão meta contagem", "show_review_session"),
        Command("session_copy", "Copiar progresso da sessão", "revisão meta contagem", "copy_review_session"),
        Command("session_reset", "Reiniciar sessão de revisão", "apagar meta contagem", "reset_review_session"),
        Command("select_page", "Marcar traduções da página", "seleção lote", "select_page_rows", page_reason),
        Command("select_filtered", "Marcar traduções do filtro", "seleção todas páginas lote", "select_all_filtered_rows", page_reason),
        Command("clear_selection", "Limpar traduções marcadas", "seleção lote desmarcar", "clear_row_selection", selection_reason),
        Command("verify_selection", "Verificar traduções marcadas", "seleção lote aprovar", "verify_selected_rows", selection_reason),
        Command("export_selection", "Exportar traduções marcadas", "seleção lote csv", "export_selected_rows", selection_reason),
        Command("apply_suggestion", "Aplicar sugestão selecionada", "glossário substituir", "apply_one", one_suggestion_reason),
        Command("preview_suggestions", "Pré-visualizar todas as sugestões", "glossário aplicar substituir", "apply_all", suggestions_reason),
        Command("review_reject", "Rejeitar tradução", "status revisão nota", "set_review_status", row_reason),
        Command("review_doubt", "Marcar tradução em dúvida", "status revisão nota", "set_review_status", row_reason),
        Command("review_clear_status", "Limpar estado de revisão", "status dúvida rejeitada", "set_review_status", row_reason),
        Command("review_reject_next", "Rejeitar e avançar", "status revisão próxima", "set_review_status_and_next", row_reason, shortcut="Ctrl+Shift+R"),
        Command("review_doubt_next", "Marcar dúvida e avançar", "status revisão próxima", "set_review_status_and_next", row_reason, shortcut="Ctrl+Shift+D"),
        Command("review_save_note", "Salvar nota de revisão", "nota revisor gravar", "save_note_shortcut", row_reason),
        Command("review_find_next", "Próxima ocorrência no texto", "busca localizar tradução", "find_next_in_translation", row_reason),
    )


def run_review_command(editor, command_id):
    command = next((item for item in review_commands(editor) if item.id == command_id), None)
    if command is None:
        return "Comando desconhecido."
    if command.reason:
        return command.reason
    if command.action in ("set_review_status", "set_review_status_and_next"):
        from .database import REVIEW_STATUS_DOUBT, REVIEW_STATUS_PENDING, REVIEW_STATUS_REJECTED
        statuses = {"review_reject": REVIEW_STATUS_REJECTED, "review_reject_next": REVIEW_STATUS_REJECTED,
                    "review_doubt": REVIEW_STATUS_DOUBT, "review_doubt_next": REVIEW_STATUS_DOUBT,
                    "review_clear_status": REVIEW_STATUS_PENDING}
        getattr(editor, command.action)(statuses[command.id])
    else:
        getattr(editor, command.action)()
    return None


def settings_commands(window):
    limits_unavailable = ("Não foi possível consultar os limites Google."
                          if window.google_quota_save_button.cget("state") == "disabled" else None)
    libre_busy = ("Teste LibreTranslate em andamento."
                  if window.libre_test_button.cget("state") == "disabled" else None)
    keys_busy = ("Teste de credenciais em andamento."
                 if window.btn_test_keys.cget("state") == "disabled" else None)
    return (
        Command("save", "Salvar configurações", "gravar preferências", "save"),
        Command("limits", "Salvar limites Google", "cota requisições", "save_google_limits", limits_unavailable),
        Command("test_libre", "Testar LibreTranslate", "conexão idiomas", "test_libre_instance", libre_busy),
        Command("test_keys", "Testar credenciais", "chaves provedores", "test_credentials", keys_busy),
        Command("data", "Abrir pasta de dados", "arquivos local", "open_data_dir"),
        Command("forget", "Esquecer consentimentos", "provedores privacidade", "forget_provider_consents"),
        Command("close", "Cancelar e fechar", "sair configurações", "close"),
        Command("section_0", "Ir para gravação dos PGNs", "saída bom colunas", "section"),
        Command("section_1", "Ir para aparência", "tema claro escuro", "section"),
        Command("section_2", "Ir para tabuleiro", "fen posição", "section"),
        Command("section_3", "Ir para modelos de linguagem", "provedores chaves", "section"),
        Command("section_4", "Ir para pasta de dados", "diretório arquivos", "section"),
        Command("section_5", "Ir para revisão linguística", "corretor ortografia concordância", "section"),
        Command("section_6", "Ir para limites Google", "cota requisições", "section"),
        Command("section_7", "Ir para LibreTranslate", "servidor endereço", "section"),
        Command("section_8", "Ir para Google Cloud Translation", "oficial chave api", "section"),
        Command("section_9", "Ir para IA local (linha de comando)", "lms ollama comando", "section"),
        Command("section_10", "Ir para IA local (interface gráfica)", "lm studio ollama jan gpt4all servidor", "section"),
    )


def run_settings_command(window, command_id):
    command = next((item for item in settings_commands(window) if item.id == command_id), None)
    if command is None:
        return "Comando desconhecido."
    if command.reason:
        return command.reason
    if command.action == "section":
        window.show_section(int(command.id.removeprefix("section_")))
    elif command.action == "close":
        window.win.destroy()
    else:
        getattr(window, command.action)()
    return None


def _library_page_reasons(library):
    """Motivos de atualizar, voltar e avancar pagina, nessa ordem."""
    if library.loading:
        return ("Aguarde a leitura da biblioteca.",) * 3
    return (None,
            "Já está na primeira página." if library.page_index <= 0 else None,
            "Já está na última página." if library.page_index + 1 >= library.page_count else None)


def _library_busy_reason(library):
    busy = library.loading or library.verifying or library._batch_verifying or library.loading_progress
    return "Aguarde a operação em andamento." if busy else None


def _cancel_reason(active, cancel_event, idle_message, repeated_message):
    if not active:
        return idle_message
    if cancel_event.is_set():
        return repeated_message
    return None


def _all_values_reason(variable, everything, message):
    return message if variable.get() == everything else None


def library_commands(library):
    waiting, before, after = _library_page_reasons(library)
    busy_reason = _library_busy_reason(library)
    verify = busy_reason or ("Nenhum pacote corresponde aos filtros." if not library._filtered_bundles() else None)
    cancel_loading_reason = _cancel_reason(library.loading, library._load_cancel,
                                           "Nenhuma leitura ativa para cancelar.",
                                           "O cancelamento da leitura já foi solicitado.")
    cancel_integrity_reason = _cancel_reason(library.verifying, library._integrity_cancel,
                                             "Nenhuma verificação individual ativa para cancelar.",
                                             "O cancelamento da verificação já foi solicitado.")
    cancel_progress_reason = _cancel_reason(library.loading_progress, library._progress_cancel,
                                            "Nenhuma consulta de progresso ativa para cancelar.",
                                            "O cancelamento da consulta já foi solicitado.")
    return (
        Command("search", "Buscar na biblioteca", "pesquisar", "focus_search", shortcut="Ctrl+F"),
        Command("clear", "Limpar filtros", "limpar busca", "clear_filters", shortcut="Ctrl+L"),
        Command("refresh", "Atualizar biblioteca", "recarregar", "refresh", waiting, shortcut="F5"),
        Command("previous", "Página anterior", "voltar", "previous_page", before, shortcut="Alt+←"),
        Command("next", "Próxima página", "avançar", "next_page", after, shortcut="Alt+→"),
        Command("first", "Primeira página", "início", "first_page_shortcut", before, shortcut="Alt+Home"),
        Command("last", "Última página", "fim", "last_page_shortcut", after, shortcut="Alt+End"),
        Command("verify", "Verificar pacotes filtrados", "integridade lote", "check_filtered_integrity", verify),
        Command("staging_details", "Inspecionar detalhes dos temporários", "recuperação arquivos incompletos", "inspect_staging_details"),
        Command("staging_verify", "Verificar integridade dos temporários", "recuperação hashes manifesto", "verify_staging"),
        Command("staging_all", "Listar temporários de qualquer idade", "recentes ativos recuperação", "inspect_recent_staging"),
        Command("staging_details_all", "Detalhes dos temporários de qualquer idade", "recentes ativos recuperação", "inspect_recent_staging_details"),
        Command("staging_verify_all", "Verificar temporários de qualquer idade", "recentes ativos hashes recuperação", "verify_recent_staging"),
        Command("staging_recover", "Recuperar temporários antigos verificados", "recuperação publicar manifesto hashes",
                "recover_staging", busy_reason),
        Command("staging_quarantine", "Mover temporários antigos para quarentena", "limpeza descartar recuperação",
                "quarantine_staging", busy_reason),
        Command("open_library_folder", "Abrir pasta da biblioteca", "explorador temporários arquivos", "open_library_folder"),
        Command("staging", "Inspecionar temporários antigos", "recuperação pastas antigas", "inspect_staging"),
        Command("cancel_loading", "Cancelar leitura da biblioteca", "parar carregamento", "cancel_loading", cancel_loading_reason),
        Command("cancel_integrity", "Cancelar verificação individual", "parar integridade", "cancel_integrity", cancel_integrity_reason),
        Command("cancel_progress", "Cancelar consulta de progresso", "parar revisão", "cancel_review_progress", cancel_progress_reason),
        Command("clear_source", "Limpar filtro de origem", "idioma faceta", "clear_source_filter",
                _all_values_reason(library.source_filter, "Origem: Todos", "O filtro de origem já inclui todos.")),
        Command("clear_target", "Limpar filtro de destino", "idioma faceta", "clear_target_filter",
                _all_values_reason(library.target_filter, "Destino: Todos", "O filtro de destino já inclui todos.")),
        Command("clear_provider", "Limpar filtro de motor", "provedor faceta", "clear_provider_filter",
                _all_values_reason(library.provider_filter, "Motor: Todos", "O filtro de motor já inclui todos.")),
    )


def run_library_command(library, command_id):
    command = next((item for item in library_commands(library) if item.id == command_id), None)
    if command is None:
        return "Comando desconhecido."
    if command.reason:
        return command.reason
    getattr(library, command.action)()
    return None


def curation_commands(window):
    selected = None if window.current_item() is not None else "Selecione uma troca."

    def availability(button):
        return selected or ("A ação está indisponível para esta troca."
                            if button.cget("state") == "disabled" else None)

    def button_availability(button):
        return "A ação está indisponível no filtro ou página atual." if button.cget("state") == "disabled" else None

    return (
        Command("search", "Buscar trocas", "pesquisar", "focus_search", shortcut="Ctrl+F"),
        Command("clear", "Limpar filtros", "remover filtros busca", "clear_candidate_filters", shortcut="Ctrl+L"),
        Command("copy", "Copiar troca", "copiar par", "copy_candidate", selected, shortcut="Ctrl+Shift+C"),
        Command("copy_summary", "Copiar resumo da troca", "frequencia comentarios regra", "copy_candidate_summary", selected),
        Command("copy_filter_summary", "Copiar resumo das trocas filtradas", "contagens frequências curadoria", "copy_filtered_summary"),
        Command("copy_filter_pairs", "Copiar até 200 trocas filtradas", "exportar pares texto antes depois", "copy_filtered_pairs"),
        Command("example", "Ver exemplo atual", "comentario", "show_example", availability(window.btn_example)),
        Command("history", "Ver edição histórica", "antes depois", "show_example_history", availability(window.btn_example_history)),
        Command("ignore", "Ignorar ou restaurar troca", "curadoria", "toggle_ignored", availability(window.btn_ignore)),
        Command("suggest", "Criar sugestão", "regra glossario", "create_suggestion_rule", availability(window.btn_suggest)),
        Command("defer", "Adiar ou retomar troca", "curadoria depois", "toggle_deferred", availability(window.btn_defer)),
        Command("previous_page", "Página anterior de trocas", "voltar", "previous", button_availability(window.btn_previous), shortcut="Alt+←"),
        Command("next_page", "Próxima página de trocas", "avançar", "next", button_availability(window.btn_next), shortcut="Alt+→"),
        Command("first_page", "Primeira página de trocas", "início", "first", button_availability(window.btn_previous), shortcut="Alt+Home"),
        Command("last_page", "Última página de trocas", "fim", "last", button_availability(window.btn_next), shortcut="Alt+End"),
        Command("restore_ignored", "Restaurar ignoradas da lista", "curadoria lote filtros", "restore_all_ignored", button_availability(window.btn_restore_ignored)),
        Command("restore_deferred", "Retomar adiadas da lista", "curadoria lote filtros", "restore_all_deferred", button_availability(window.btn_restore_deferred)),
        Command("automatic", "Criar regra automática e aplicar", "promover simular glossário", "create_automatic_rule", availability(window.btn_create)),
    )


def run_curation_command(window, command_id):
    command = next((item for item in curation_commands(window) if item.id == command_id), None)
    if command is None:
        return "Comando desconhecido."
    if command.reason:
        return command.reason
    if command.id in ("previous_page", "next_page", "first_page", "last_page"):
        window.page_shortcut(command.action)
    else:
        getattr(window, command.action)()
    return None


def _open_glossary_editor(app):
    from .glossary_editor import open_glossary_editor
    return open_glossary_editor(app)


def _new_glossary_entry(app):
    editor = _open_glossary_editor(app)
    editor.new_entry()


def run_command(app, command_id):
    command = next((item for item in commands_for(app) if item.id == command_id), None)
    if command is None:
        return "Comando desconhecido."
    if command.reason:
        return command.reason
    if command.action == "_new_glossary_entry":
        _new_glossary_entry(app)
    else:
        getattr(app, command.action)()
    return None


class CommandPalette:
    def __init__(self, app, *, parent=None, command_source=None, command_runner=None):
        self.app = app
        self.parent = parent if parent is not None else app.root
        self.command_source = command_source if command_source is not None else lambda: commands_for(app)
        self.command_runner = command_runner if command_runner is not None else lambda command_id: run_command(app, command_id)
        self.win = ctk.CTkToplevel(self.parent)
        self.win.title("Comandos")
        self.win.geometry("550x420")
        self.win.minsize(400, 300)
        self.win.transient(self.parent)
        self.win.grid_columnconfigure(0, weight=1)
        self.win.grid_rowconfigure(2, weight=1)
        ctk.CTkLabel(self.win, text="Comandos", font=ctk.CTkFont(size=20, weight="bold"), anchor="w").grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
        self.query = tk.StringVar(master=self.win)
        self.entry = ctk.CTkEntry(self.win, textvariable=self.query, placeholder_text="Buscar comando")
        self.entry.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        results = ctk.CTkFrame(self.win, fg_color="transparent")
        results.grid(row=2, column=0, sticky="nsew", padx=16)
        results.grid_columnconfigure(0, weight=1)
        results.grid_rowconfigure(0, weight=1)
        self.listbox = tk.Listbox(results, exportselection=False, activestyle="dotbox", font=("Segoe UI", 12))
        self.listbox.grid(row=0, column=0, sticky="nsew")
        scrollbar = tk.Scrollbar(results, orient=tk.VERTICAL, command=self.listbox.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=scrollbar.set)
        self.status = ctk.CTkLabel(self.win, text="", anchor="w", justify=tk.LEFT, wraplength=500)
        self.status.grid(row=3, column=0, sticky="ew", padx=16, pady=(8, 2))
        controls = ctk.CTkFrame(self.win, fg_color="transparent")
        controls.grid(row=4, column=0, sticky="e", padx=16, pady=(4, 14))
        ctk.CTkButton(controls, text="Cancelar", width=100, command=self.win.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(controls, text="Executar", width=100, command=self.execute).pack(side="right")
        self.items = []
        self.query.trace_add("write", self.refresh)
        self.entry.bind("<Down>", self.down)
        self.entry.bind("<Up>", self.up)
        self.entry.bind("<Return>", self.execute)
        self.listbox.bind("<<ListboxSelect>>", self.update_status)
        self.listbox.bind("<Double-Button-1>", self.execute)
        self.listbox.bind("<Return>", self.execute)
        self.win.bind("<Escape>", lambda event: self.win.destroy())
        self.refresh()
        bring_window_to_front(self.win, self.parent, maximize=False)
        self.entry.focus_set()

    def refresh(self, *_args):
        self.items = filter_commands(self.command_source(), self.query.get())
        self.listbox.delete(0, tk.END)
        for item in self.items:
            self.listbox.insert(tk.END, item.label + (f"  ({item.shortcut})" if item.shortcut else "")
                                + (" — indisponível" if item.reason else ""))
        if self.items:
            self.listbox.selection_set(0)
            self.listbox.activate(0)
        self.update_status()

    def update_status(self, _event=None):
        selected = self.listbox.curselection()
        item = self.items[selected[0]] if selected else None
        self.status.configure(text=(item.reason or "Enter executa o comando selecionado.") if item else "Nenhum comando encontrado.")

    def move(self, amount):
        if self.items:
            current = self.listbox.curselection()
            index = max(0, min(len(self.items) - 1, (current[0] if current else 0) + amount))
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.listbox.see(index)
            self.update_status()
        return "break"

    def down(self, _event=None):
        return self.move(1)

    def up(self, _event=None):
        return self.move(-1)

    def execute(self, _event=None):
        selected = self.listbox.curselection()
        if not selected:
            return "break"
        command_id = self.items[selected[0]].id
        current = next((item for item in self.command_source() if item.id == command_id), None)
        if current is None:
            self.refresh()
            self.status.configure(text="Comando não está mais disponível.")
            return "break"
        if current.reason:
            self.status.configure(text=current.reason)
            return "break"
        self.win.destroy()
        reason = self.command_runner(command_id)
        if reason:
            messagebox.showinfo("Comandos", reason, parent=self.parent)
        return "break"


def open_command_palette(app, _event=None):
    previous = getattr(app, "command_palette", None)
    if previous is not None and previous.win.winfo_exists():
        previous.win.lift()
        previous.entry.focus_set()
    else:
        app.command_palette = CommandPalette(app)
    return "break"


def open_settings_command_palette(window, _event=None):
    previous = getattr(window, "command_palette", None)
    if previous is not None and previous.win.winfo_exists():
        previous.win.lift()
        previous.entry.focus_set()
    else:
        window.command_palette = CommandPalette(
            window.app, parent=window.win, command_source=lambda: settings_commands(window),
            command_runner=lambda command_id: run_settings_command(window, command_id),
        )
    return "break"


def open_glossary_command_palette(editor, _event=None):
    previous = getattr(editor, "command_palette", None)
    if previous is not None and previous.win.winfo_exists():
        previous.win.lift()
        previous.entry.focus_set()
    else:
        editor.command_palette = CommandPalette(
            editor.app, parent=editor.win, command_source=lambda: glossary_commands(editor),
            command_runner=lambda command_id: run_glossary_command(editor, command_id),
        )
    return "break"


def open_review_command_palette(editor, _event=None):
    previous = getattr(editor, "command_palette", None)
    if previous is not None and previous.win.winfo_exists():
        previous.win.lift()
        previous.entry.focus_set()
    else:
        editor.command_palette = CommandPalette(
            editor.app, parent=editor.win, command_source=lambda: review_commands(editor),
            command_runner=lambda command_id: run_review_command(editor, command_id),
        )
    return "break"


def open_library_command_palette(library, _event=None):
    previous = getattr(library, "command_palette", None)
    if previous is not None and previous.win.winfo_exists():
        previous.win.lift()
        previous.entry.focus_set()
    else:
        library.command_palette = CommandPalette(
            library, parent=library.win, command_source=lambda: library_commands(library),
            command_runner=lambda command_id: run_library_command(library, command_id),
        )
    return "break"


def open_curation_command_palette(window, _event=None):
    previous = getattr(window, "command_palette", None)
    if previous is not None and previous.win.winfo_exists():
        previous.win.lift()
        previous.entry.focus_set()
    else:
        window.command_palette = CommandPalette(
            window.app, parent=window.win, command_source=lambda: curation_commands(window),
            command_runner=lambda command_id: run_curation_command(window, command_id),
        )
    return "break"
