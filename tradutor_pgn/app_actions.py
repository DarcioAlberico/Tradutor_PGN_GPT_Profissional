from datetime import datetime
import os
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from . import app_log, app_paths
from .build_provider_policy import provider_enabled
from .translation_metrics import TranslationMetrics, write_metrics_report
from .backup_retention import (
    prune_database_backups,
    prune_glossary_backups,
    prune_log_files,
)
from .db_tools import backup_database as backup_database_file
from .db_tools import apply_automatic_rules_to_database as apply_auto_rules_to_database
from .db_tools import export_csv as export_translations_csv
from .db_tools import export_tmx as export_translations_tmx
from .db_tools import import_csv as import_translations_csv
from .db_tools import fix_move_notation_in_database
from .db_tools import normalize_prose_in_database
from .db_tools import reevaluate_quality_in_database
from .db_tools import reset_glossary as reset_glossary_file
from .db_tools import reset_translations as reset_translations_database
from .db_tools import restore_database as restore_database_file
from .db_tools import revert_last_translation_run as revert_last_run_in_database
from .db_tools import show_db_stats as show_database_stats
from .edit_window import open_translation_editor
from .failed_runs import (
    clear_failed_run,
    describe_failed_run,
    load_failed_run,
    split_existing_files,
)
from .glossario import load_interactive_substitutions, report_glossary_error
from .glossary_editor import open_glossary_editor
from .pgn_spellcheck import normalize_pgn_metadata_path
from .llm_providers import (
    GOOGLE_PROVIDER,
    PROVIDERS,
    anthropic_sdk_available,
    configured_providers,
)
from .provider_dialog import ask_translation_provider
from .provider_consent import ConsentChanged, ConsentStore
from .provider_privacy import NOTICE_VERSION, notice_for
from .libre_translation import DEFAULT_URL
from .settings import (
    TRANSLATION_PROVIDER_DEEP,
    TRANSLATION_PROVIDER_LIBRE,
    TRANSLATION_PROVIDER_LOCAL_CLI,
    TRANSLATION_PROVIDER_LOCAL_SERVER,
    load_settings,
    read_llm_settings,
    write_main_window_settings,
)
from .settings_window import open_settings_window as open_settings_editor
from .translation_worker import run_translation


def _busy_with_translation(app, titulo, o_que, nota=""):
    """Recusa uma escrita em massa enquanto uma traducao roda (garantia T5).

    Um lugar so, porque a guarda estava em tres das seis ferramentas e faltava
    nas outras tres — e as que faltavam incluiam "Restaurar BD", que e a pior:
    restaurar um backup enquanto o worker grava produz um banco que nao e nem o
    backup nem a execucao, com o cache em memoria apontando para linhas que ja
    nao existem.

    E uma MENSAGEM, e nao um `return` mudo, e nao e detalhe: os botoes de
    "Ferramentas" sao criados anonimos e nao ha como desabilita-los, entao o
    clique acontece. Sem dialogo, ele simplesmente nao faz nada e o usuario
    conclui que o programa travou.

    `nota` acrescenta o motivo quando ele nao e obvio pelo nome da acao.

    Devolve `True` quando recusou, para quem chama sair na linha seguinte.
    """
    if not app.is_processing:
        return False
    messagebox.showinfo(
        titulo,
        f"Há uma tradução em andamento{nota}. Aguarde ou cancele antes de {o_que}.",
    )
    return True


def report_glossary_failure(app, message):
    """Handler do canal de erro do glossario: leva a falha para a interface.

    Garantia S5. Pode ser chamado da thread do worker (que carrega as regras de
    limpeza e automaticas), entao o `messagebox` vai por `root.after` — nenhum
    widget e tocado fora da thread do Tk (garantia C1).

    A mesma mensagem so abre o dialogo uma vez; as repeticoes ficam no log. Uma
    falha de carga se repete a cada recarregamento, e um modal por lote
    interromperia a traducao do inicio ao fim.
    """
    app.log_message(f"[GLOSSARIO] {message}")

    if getattr(app, "_glossary_error_shown", None) == message:
        return
    app._glossary_error_shown = message

    app.root.after(0, lambda texto=message: messagebox.showerror("Glossário", texto))


def report_settings_failure(app, message):
    """Handler do canal de aviso das configuracoes: leva o aviso a interface.

    Garantia M3. Pode ser chamado da thread que grava o rascunho, entao o
    `messagebox` vai por `root.after` (garantia C1). A mesma mensagem so abre o
    dialogo uma vez; as repeticoes ficam no log — um arquivo que o antivirus
    segura por alguns segundos falharia em varias gravacoes seguidas.
    """
    app.log_message(f"[CONFIGURACOES] {message}")

    if getattr(app, "_settings_warning_shown", None) == message:
        return
    app._settings_warning_shown = message

    app.root.after(
        0, lambda texto=message: messagebox.showwarning("Configurações", texto)
    )


def load_interactive_glossary(app):
    """Carrega o glossario da janela principal sem derrubar a inicializacao.

    `load_interactive_substitutions` propaga o erro de parse. Chamada na
    construcao da janela, isso fazia o programa simplesmente nao abrir — e, com
    `pythonw`, sem nenhuma mensagem. Degradar para "sem sugestoes" e
    recuperavel; o motivo vai para a interface pelo canal do glossario.
    """
    try:
        return load_interactive_substitutions()
    except Exception as exc:
        report_glossary_error(
            f"Erro ao carregar o glossário: {exc}\n"
            "As sugestões não estarão disponíveis até o arquivo ser corrigido."
        )
        return []


def prune_generated_files(base_dir):
    """Aplica a retencao de `backups/` e `logs/`. Devolve o que foi removido.

    Funcao pura o bastante para ser testada com um diretorio temporario: nao
    toca em widget nem depende do app.

    Existe porque a retencao (garantia S8) so era avaliada como efeito de criar
    um backup novo. Quem parasse de editar o glossario ficava com a pilha
    inteira para sempre — a pasta media 663 arquivos e 228 MB quando isto foi
    escrito, dois dias depois de a politica existir. O acoplamento original
    tambem tinha razao de ser (a limpeza so acontece quando ja ha copia nova,
    entao nunca esvazia a pasta), entao esta chamada e ADICIONAL, e nao um
    substituto.
    """
    backup_dir = os.path.join(base_dir, "backups")
    log_dir = os.path.join(base_dir, "logs")

    removidos = {"glossario": [], "banco": [], "logs": []}
    removidos["glossario"] = prune_glossary_backups(backup_dir, "Substituicoes")
    removidos["banco"] = prune_database_backups(backup_dir, "traducoes")
    removidos["logs"] = prune_log_files(log_dir)
    return removidos


def run_startup_cleanup(app):
    """Roda a retencao na abertura, numa thread, sem incomodar o usuario.

    Numa pasta com anos de uso isto apaga centenas de arquivos, e nada disso
    interessa a quem esta abrindo o programa: o resultado vai so para o log da
    janela. Falhar aqui nao pode impedir o programa de abrir — a limpeza e
    conveniencia, nao funcionalidade.
    """
    base_dir = app_paths.data_dir()

    def worker():
        try:
            removidos = prune_generated_files(base_dir)
        except Exception as exc:  # pragma: no cover - defensivo
            app.log_queue.put(f"[LIMPEZA] Falhou: {exc}")
            return

        total = sum(len(lista) for lista in removidos.values())
        if not total:
            return
        app.log_queue.put(
            f"Limpeza automatica: {len(removidos['glossario'])} backup(s) do "
            f"glossario, {len(removidos['banco'])} do banco e "
            f"{len(removidos['logs'])} log(s) antigos removidos."
        )

    threading.Thread(target=worker, daemon=True).start()


def reevaluate_quality_warnings(app):
    """Botao "Reavaliar QA": recalcula os avisos do banco (garantia Q2)."""
    if _busy_with_translation(app, "Avisos QA", "reavaliar os avisos de qualidade"):
        return
    reevaluate_quality_in_database(app)


def run_startup_quality_check(app):
    """Reavalia os avisos na abertura, se as heuristicas mudaram (garantia Q2).

    Roda aqui, e nao dentro do `initialize_database`, e a diferenca importa: essa
    funcao e chamada a cada clique de linha do editor, e reavaliar 200 mil linhas
    ali seria travar a interface em qualquer navegacao. Aqui acontece uma vez, com
    barra de progresso e cancelamento, como toda escrita em massa.

    E automatico, e nao uma pergunta, porque `quality_warning` e cache derivado:
    enquanto ele nao for recalculado, a contagem de avisos e o filtro "Avisos QA"
    mostram o veredito das heuristicas antigas — a garantia R6 esta violada, e nao
    ha decisao do usuario a tomar sobre isso. O que ele pode fazer e cancelar, e
    ai a versao NAO e gravada e a reavaliacao volta a ser oferecida na proxima
    abertura.

    Agendado com `after`, para a janela principal aparecer primeiro: um dialogo de
    progresso sobre uma tela ainda em branco parece que o programa travou ao
    abrir.
    """
    app.root.after(200, lambda: reevaluate_quality_in_database(
        app, announce_when_current=False
    ))


def select_file(app):
    file_path = filedialog.askopenfilename(
        title="Selecione um arquivo PGN",
        filetypes=[("Arquivos PGN", "*.pgn"), ("Todos os arquivos", "*.*")],
    )
    if file_path:
        app.source_path.set(file_path)


def select_directory(app):
    dir_path = filedialog.askdirectory(title="Selecione uma pasta com arquivos PGN")
    if dir_path:
        app.source_path.set(dir_path)


def open_translations_folder(app):
    """Cria e abre a pasta permanente onde ficam os pacotes traduzidos."""
    try:
        pasta = app_paths.translations_dir(create=True)
        open_path_in_explorer(pasta)
    except OSError as exc:
        messagebox.showerror(
            "Abrir Traduzidos",
            f"Não foi possível abrir a pasta de traduções:\n{exc}",
        )
        return None
    return pasta


def open_translation_library(app):
    from .translation_library_window import TranslationLibraryWindow
    from .translation_library_links import bundle_review_progress, resolve_bundle_review
    from .regenerate_pgn import regenerate_bundle
    from .settings import read_output_settings

    def regenerate(path, task, confirmed_link=None):
        options = read_output_settings(load_settings())
        return regenerate_bundle(app.output_db, path, app_paths.translations_dir(),
                                 should_cancel=task.cancelado, use_bom=options["utf8_bom"],
                                 wrap_columns=options["wrap_columns"], confirmed_link=confirmed_link)

    return TranslationLibraryWindow(
        app.root, app_paths.translations_dir(), open_path_in_explorer,
        review_resolver=lambda path: resolve_bundle_review(app.output_db, path),
        on_review=lambda link: open_library_review(app, link),
        progress_resolver=lambda path, should_cancel=None: bundle_review_progress(
            app.output_db, path, should_cancel=should_cancel),
        progress_resolver_cancellable=True,
        regenerator=regenerate,
    )


def open_library_review(app, link):
    editor = open_translation_editor(
        app, source_file=link.source_file, source_language=link.source_language,
        target_language=link.target_language, status_filter="Pendentes")
    if (editor.lang != link.target_language or editor.selected_source_file() != link.source_file or
            editor.selected_source_language() != link.source_language):
        editor.close_editor()
        messagebox.showerror(
            "Revisão indisponível",
            "O arquivo ou idioma deixou de estar disponível no banco. Atualize a biblioteca e tente novamente.",
        )
        return None
    return editor


def log_message(app, message: str):
    """A porta do log: pelo `logging` (ROADMAP 28.11), que leva a mensagem a
    fila do widget e ao arquivo da execucao do `app` instalado — este."""
    app_log.log(message)


def log_is_at_the_end(log_text):
    """A ultima linha do log esta visivel?

    E a pergunta que decide o autoscroll (ROADMAP 22.12). `yview()` devolve a
    fracao visivel `(inicio, fim)`; `fim >= 1.0` quer dizer que o fim do texto
    esta na tela. A tolerancia existe porque a fracao e calculada em pixels e uma
    linha parcialmente visivel devolve 0,999...

    Fora do Tk (um log ainda nao desenhado) a resposta e "sim": o comportamento
    de quem nunca rolou nada tem de ser o de sempre.
    """
    try:
        _inicio, fim = log_text.yview()
    except Exception:
        return True
    return fim >= 0.999


def update_log(app):
    try:
        while not app.log_queue.empty():
            try:
                msg = app.log_queue.get_nowait()
            except queue.Empty:
                break
            try:
                # **Autoscroll condicional** (ROADMAP 22.12). O `see(END)` era
                # incondicional: reler um `[AVISO]` no meio de uma execucao era
                # ser puxado de volta para o fim a cada mensagem nova — e numa
                # traducao longa elas chegam sem parar. Rolar so quando o fim ja
                # estava visivel e o padrao de console: quem esta lendo o meio
                # fica onde estava, e quem esta acompanhando continua acompanhando.
                #
                # A pergunta e feita ANTES de inserir: depois da insercao o fim ja
                # e outro, e a resposta seria sempre "nao".
                acompanhando = log_is_at_the_end(app.log_text)
                app.log_text.configure(state="normal")
                app.log_text.insert(tk.END, msg + "\n")
                if acompanhando:
                    app.log_text.see(tk.END)
                app.log_text.configure(state="disabled")
            except Exception:
                pass
    except Exception:
        pass
    finally:
        app.root.after(100, app.update_log)


def start_translation(app):
    if app.is_processing:
        return

    source_path = app.source_path.get().strip()
    if not source_path:
        messagebox.showerror("Erro", "Selecione um arquivo ou pasta PGN.")
        return

    if not os.path.exists(source_path):
        messagebox.showerror("Erro", "O caminho informado não existe.")
        return

    provider = choose_translation_provider(app)
    if provider is None:
        return

    _begin_translation_run(app)

    target_language = app.target_language.get()
    process_subdirs = app.process_subdirs.get()

    threading.Thread(
        target=run_translation,
        args=(app, source_path, target_language, process_subdirs),
        kwargs={"source_language": app.source_language.get(), "provider": provider,
                "on_event": app._translation_metrics.record,
                **({"approved_libre_url": app._consented_libre_url} if provider == TRANSLATION_PROVIDER_LIBRE else {})},
        daemon=True,
    ).start()


UNOFFICIAL_GOOGLE_CONSENT_VERSION = 1


def confirm_unofficial_google(app, provider):
    """Pede consentimento por motor e grava a versão aceita antes do envio."""
    store = ConsentStore(app_paths.data_path("provider-consent.db"))
    try:
        accepted, generation = store.snapshot(provider, UNOFFICIAL_GOOGLE_CONSENT_VERSION)
        if accepted:
            return True
    except (OSError, sqlite3.Error, ValueError):
        messagebox.showerror(
            "Serviço Google não oficial",
            "Não foi possível consultar sua escolha. A tradução não foi iniciada.",
        )
        return False
    label = "Google via deep-translator" if provider == TRANSLATION_PROVIDER_DEEP else "Google gtx"
    if not messagebox.askyesno(
        "Serviço Google não oficial",
        f"O motor {label} usa um serviço Google não oficial, sem garantia de disponibilidade.\n\n"
        "Os comentários a traduzir e os idiomas escolhidos serão enviados ao Google. "
        "O serviço pode limitar ou bloquear temporariamente o acesso.\n\n"
        "Você aceita usar este motor para a tradução?",
        parent=app.root if hasattr(app, "root") else None,
    ):
        return False

    try:
        store.accept_if_unchanged(provider, UNOFFICIAL_GOOGLE_CONSENT_VERSION, generation)
    except (OSError, sqlite3.Error, ValueError, ConsentChanged):
        messagebox.showerror(
            "Serviço Google não oficial",
            "Não foi possível salvar sua escolha. A tradução não foi iniciada.",
        )
        return False
    return True


def confirm_provider_privacy(app, notice):
    """Confirma uma execução ou lembra a escolha para a versão do aviso."""
    store = ConsentStore(app_paths.data_path("provider-consent.db"))
    try:
        accepted, generation = store.snapshot(notice.key, NOTICE_VERSION)
        if accepted:
            return True
    except (OSError, sqlite3.Error, ValueError):
        messagebox.showerror("Privacidade", "Não foi possível consultar o consentimento. A tradução não foi iniciada.")
        return False
    approved = messagebox.askyesno(
        "Dados enviados ao provedor",
        notice.message + "\n\nVocê permite o envio destes dados nesta execução?",
        parent=app.root if hasattr(app, "root") else None,
    )
    if not approved:
        return False
    remember = messagebox.askyesno(
        "Lembrar escolha",
        "Deseja lembrar sua autorização para esta versão do aviso? "
        "Se escolher Não, o aplicativo voltará a perguntar na próxima execução.",
        parent=app.root if hasattr(app, "root") else None,
    )
    if not remember:
        return True
    try:
        store.accept_if_unchanged(notice.key, NOTICE_VERSION, generation)
    except (OSError, sqlite3.Error, ValueError, ConsentChanged):
        messagebox.showerror("Privacidade", "Não foi possível salvar o consentimento. A tradução não foi iniciada.")
        return False
    return True


def choose_translation_provider(app):
    """Google ou um modelo de linguagem? `None` quando o usuario cancelou.

    O dialogo oferece ambos os motores Google e lembra a ultima escolha.
    Um provedor escolhido cujo SDK falta e recusado ANTES de a execucao
    comecar, com a instrucao de instalar: nunca trocar de motor em silencio
    (garantia M1).
    """
    configurados = configured_providers()
    settings = load_settings()
    lembrado = getattr(app, "translation_provider", GOOGLE_PROVIDER)
    escolhido = ask_translation_provider(
        app, configurados, read_llm_settings(settings), lembrado
    )
    if escolhido is None or not _provider_usable(escolhido, configurados):
        return None
    if escolhido in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP):
        if not confirm_unofficial_google(app, escolhido):
            return None
    elif not _confirm_provider_endpoint(app, escolhido, settings):
        return None
    if escolhido != lembrado:
        app.translation_provider = escolhido
        try:
            write_main_window_settings({"translation_provider": escolhido})
        except OSError:
            pass
    return escolhido


def _provider_usable(escolhido, configurados):
    """O motor escolhido pode rodar nesta instalacao? Diz por que, quando nao pode."""
    if not provider_enabled(escolhido):
        messagebox.showerror("Motor de tradução", "Este motor está desabilitado nesta distribuição.")
        return False
    if escolhido not in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP, TRANSLATION_PROVIDER_LIBRE) and escolhido not in configurados:
        return False
    spec = PROVIDERS.get(escolhido)
    if spec is not None and spec.kind == "anthropic" and not anthropic_sdk_available():
        messagebox.showerror(
            "Motor de tradução",
            f"O pacote 'anthropic' não está instalado, e sem ele o {spec.label} "
            f"não pode ser usado.\n\nInstale com:\n    uv sync --extra llm\n\n"
            f"A tradução não foi iniciada.",
        )
        return False
    return True


def _confirm_provider_endpoint(app, escolhido, settings):
    """Aviso de privacidade de um motor que nao e o Google; `False` se recusado."""
    config = settings.get("libretranslate", {})
    if not isinstance(config, dict):
        config = {}
    if escolhido == TRANSLATION_PROVIDER_LOCAL_CLI:
        # O aviso da IA local nomeia o PROGRAMA que vai receber o texto.
        endereco = read_llm_settings(settings)["local_cli_command"]
    elif escolhido == TRANSLATION_PROVIDER_LOCAL_SERVER:
        # E o do servidor, o ENDERECO que vai receber o texto.
        endereco = read_llm_settings(settings)["local_server_url"]
    else:
        endereco = config.get("url", DEFAULT_URL)
    try:
        notice = notice_for(escolhido, endereco)
    except (ValueError, TypeError):
        messagebox.showerror("Privacidade", "O endereço do provedor é inválido. A tradução não foi iniciada.")
        return False
    if not confirm_provider_privacy(app, notice):
        return False
    if escolhido == TRANSLATION_PROVIDER_LIBRE:
        app._consented_libre_url = notice.endpoint
    return True


def _begin_translation_run(app):
    """Preparo comum das duas formas de iniciar: log limpo, arquivo, botoes.

    Extraido para que "Reprocessar falhas" nao tenha uma copia disso. Esquecer um
    passo aqui — o `cancel_flag`, por exemplo — daria uma execucao que ja comeca
    querendo parar.
    """
    app._translation_metrics = TranslationMetrics()
    app.log_text.configure(state="normal")
    app.log_text.delete("1.0", tk.END)
    app.log_text.configure(state="disabled")

    log_dir = app_paths.data_path("logs")
    os.makedirs(log_dir, exist_ok=True)
    # Mesmo formato de carimbo dos backups (`AAAAMMDD-HHMMSS`), para que
    # `prune_log_files` reconheca o arquivo. Os logs antigos, com underscore,
    # nao casam com o padrao e por isso nunca sao removidos.
    log_filename = f"traducao-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
    log_path = os.path.join(log_dir, log_filename)
    try:
        app._log_file_handle = open(log_path, "w", encoding="utf-8")
        app._log_file_path = log_path
    except OSError:
        app._log_file_handle = None
        app._log_file_path = None

    app.is_processing = True
    app.start_button.configure(state="disabled")
    # Junto com o "Iniciar": as duas comecam uma traducao, e deixar so uma delas
    # apagada dizia que a outra estava disponivel. A guarda em
    # `retry_failed_translation` continua sendo a defesa de verdade; isto e o que
    # a torna visivel antes do clique.
    app.retry_button.configure(state="disabled")
    app.pause_button.configure(state="normal")
    app.resume_button.configure(state="disabled")
    app.cancel_button.configure(state="normal")
    app.progress.set(0)
    app.pause_flag.clear()
    app.cancel_flag.clear()


def _offer_to_forget_failed_run(record):
    """Nenhum arquivo da lista existe mais: oferece apagar a lista."""
    if messagebox.askyesno(
        "Reprocessar falhas",
        describe_failed_run(record) + "\n\nRemover a lista?",
    ):
        try:
            clear_failed_run()
        except OSError:
            # O canal das configuracoes (M3) ja avisou; um segundo dialogo
            # pelo relator de callbacks so repetiria a mensagem.
            pass


def _adopt_failed_run_languages(app, record):
    """Poe nos seletores o par de idiomas da execucao que falhou; devolve `(destino, origem)`."""
    idioma = record["target_language"]
    if idioma != app.target_language.get():
        app.target_language.set(idioma)
        app.log_message(f"Idioma ajustado para o da execucao com falhas: {idioma}")

    # O PAR inteiro vem do registro, e nao so o destino. Reprocessar declarando
    # outra origem gravaria as traducoes que faltam numa gaveta diferente da dos
    # comentarios que ja deram certo — o arquivo sairia dividido entre dois pares.
    origem = record["source_language"]
    if origem != app.source_language.get():
        app.source_language.set(origem)
        app.log_message(
            f"Idioma de origem ajustado para o da execucao com falhas: "
            f"{origem or 'detectar'}"
        )
    return idioma, origem


def retry_failed_translation(app):
    """Reprocessa apenas os arquivos que ficaram devendo (ROADMAP 7.3).

    Usa o idioma da execucao que falhou, e nao o selecionado agora: a lista foi
    montada traduzindo para aquele idioma, e reaproveita-la com outro produziria
    um arquivo misturado sem que ninguem tivesse pedido.
    """
    if _busy_with_translation(
        app, "Reprocessar falhas", "reprocessar os arquivos que ficaram devendo"
    ):
        return

    record = load_failed_run()
    if record is None:
        messagebox.showinfo(
            "Reprocessar falhas",
            "Nenhuma execucao recente deixou comentarios sem traduzir.",
        )
        return

    presentes, _ausentes = split_existing_files(record["files"])
    if not presentes:
        _offer_to_forget_failed_run(record)
        return

    if not messagebox.askyesno(
        "Reprocessar falhas",
        describe_failed_run(record) + "\n\nReprocessar agora?",
    ):
        return

    idioma, origem = _adopt_failed_run_languages(app, record)
    provider = choose_translation_provider(app)
    if provider is None:
        return

    _begin_translation_run(app)
    threading.Thread(
        target=run_translation,
        args=(app, presentes[0], idioma, False),
        kwargs={"only_files": presentes, "source_language": origem, "provider": provider,
                "on_event": app._translation_metrics.record,
                **({"approved_libre_url": app._consented_libre_url} if provider == TRANSLATION_PROVIDER_LIBRE else {})},
        daemon=True,
    ).start()


def export_translation_metrics(app):
    metrics = getattr(app, "_translation_metrics", None)
    if metrics is None:
        messagebox.showinfo("Métricas locais", "Nenhuma execução nesta janela para exportar.", parent=app.root)
        return
    path = filedialog.asksaveasfilename(title="Exportar métricas locais", parent=app.root,
                                        defaultextension=".json", filetypes=[("JSON", "*.json")])
    if not path:
        return
    snapshot = metrics.snapshot(in_progress=app.is_processing)
    try:
        write_metrics_report(path, snapshot)
    except (OSError, ValueError) as exc:
        messagebox.showerror("Métricas locais", f"Não foi possível criar o relatório:\n{exc}", parent=app.root)
        return
    messagebox.showinfo("Métricas locais", "Relatório criado. As contagens cobrem apenas eventos disponíveis.", parent=app.root)


def pause_translation(app):
    if app.is_processing and not app.pause_flag.is_set():
        app.pause_flag.set()
        app.pause_button.configure(state="disabled")
        app.resume_button.configure(state="normal")
        app.log_message("Pausa solicitada…")


def resume_translation(app):
    if app.is_processing and app.pause_flag.is_set():
        app.pause_flag.clear()
        app.pause_button.configure(state="normal")
        app.resume_button.configure(state="disabled")
        app.log_message("Continuação solicitada…")


def cancel_translation(app):
    if app.is_processing:
        app.cancel_flag.set()
        app.pause_flag.clear()
        app.pause_button.configure(state="disabled")
        app.resume_button.configure(state="disabled")
        app.cancel_button.configure(state="disabled")
        app.log_message("Cancelamento solicitado…")


def _close_child_windows(app):
    # As filhas primeiro, e cada uma pelo SEU fechamento: e ele que grava o que
    # esta aberto. Uma que falhe nao pode impedir as outras nem o programa de
    # fechar — o X ja foi clicado, e travar ai deixaria a janela sem saida.
    #
    # O `tk.call` executa o comando Tcl que o `protocol` registrou, e uma excecao
    # DENTRO do fechamento da filha nao volta por aqui: o Tk a entrega ao relator
    # de callbacks (garantia C3), que a transforma em log e dialogo. O `except`
    # abaixo cobre o outro caso — o comando ja nao existir, com a filha morrendo
    # no meio do laco.
    for filha in list(app.root.winfo_children()):
        if not isinstance(filha, tk.Toplevel):
            continue
        try:
            fechar = filha.protocol("WM_DELETE_WINDOW")
        except tk.TclError:
            continue
        try:
            if fechar:
                filha.tk.call(fechar)
            else:
                filha.destroy()
        except Exception:  # noqa: BLE001 - fechar nao pode falhar por causa de uma filha
            pass


def close_main_window(app):
    """O X da janela principal (ROADMAP 22.12). `True` se o programa vai fechar.

    A raiz nao tinha handler nenhum, e o X e o botao mais perto do cursor de quem
    acha que terminou. Ele matava o processo inteiro, e com ele duas coisas:

    - **a traducao em andamento**, no meio de um PGN — o arquivo da vez pode ficar
      truncado, e a lista de falhas (T4) so e gravada no caminho feliz, entao o
      que ficou por fazer some junto;
    - **os fechamentos das janelas filhas**, que nao sao decoracao: o
      `close_editor` do editor de traducoes grava a edicao aberta e a posicao da
      janela, e sem ele se perdem ate 2,5 s de digitacao (o `DRAFT_SAVE_DELAY_MS`).

    Com traducao ativa o X CANCELA em vez de fechar, e diz isso. Fechar depois de
    pedir o cancelamento seria matar a thread do mesmo jeito, so que depois de uma
    pergunta — e o worker precisa de tempo para fechar o arquivo que esta
    escrevendo.
    """
    if getattr(app, "_data_verification_active", False):
        messagebox.showinfo(
            "Verificar meus dados",
            "Aguarde a verificação terminar e limpar as cópias temporárias antes de fechar.",
            parent=app.root,
        )
        return False
    if any(editor._writing_busy for editor in getattr(app, "writing_editors", ())):
        messagebox.showinfo("Revisão linguística", "Aguarde a operação do livro terminar antes de fechar.", parent=app.root)
        return False
    if app.is_processing:
        if not messagebox.askyesno(
            "Fechar",
            "Há uma tradução em andamento.\n\n"
            "Fechar agora deixaria o arquivo em processamento pela metade e "
            "perderia a lista do que faltou.\n\n"
            "Cancelar a tradução? (o programa continua aberto para você fechar "
            "quando ela parar)",
            parent=app.root,
        ):
            return False
        cancel_translation(app)
        return False

    # O tamanho e a posicao, antes de destruir qualquer coisa: depois do
    # `destroy` a geometria nao existe mais para ser lida (ROADMAP 22.12).
    try:
        write_main_window_settings({"geometry": app.root.geometry()})
    except (OSError, tk.TclError):
        # Perder a posicao da janela e aborrecimento; impedir o programa de
        # fechar por causa disso, nao.
        pass

    _close_child_windows(app)

    from .writing_controller import shutdown_shared_writing_assistant
    threading.Thread(target=shutdown_shared_writing_assistant,
                     name="writing-shutdown", daemon=False).start()
    app.root.destroy()
    return True


def reset_buttons(app):
    app.start_button.configure(state="normal")
    app.retry_button.configure(state="normal")
    app.pause_button.configure(state="disabled")
    app.resume_button.configure(state="disabled")
    app.cancel_button.configure(state="disabled")
    refresh_last_run_buttons(app)
    log_handle = getattr(app, "_log_file_handle", None)
    if log_handle is not None:
        log_path = getattr(app, "_log_file_path", None)
        try:
            log_handle.close()
        except OSError:
            pass
        app._log_file_handle = None
        if log_path:
            app.log_queue.put(f"Log salvo em: {log_path}")


def refresh_last_run_buttons(app):
    """"Revisar pendentes" e "Abrir pasta" acordam quando ha uma execucao a rever.

    Chamado com os outros botoes no fim de cada execucao: e o worker quem grava
    `app.last_run`, e so grava quando alguma posicao foi registrada — sem isso o
    filtro do editor nao conhece o arquivo e nao haveria o que abrir.
    """
    ultima = getattr(app, "last_run", None)
    estado = "normal" if ultima and ultima.get("files") else "disabled"
    app.review_run_button.configure(state=estado)
    app.open_folder_button.configure(state=estado)


def review_last_run(app):
    """Abre o editor no arquivo que acabou de ser traduzido, em "Pendentes".

    E a porta de entrada do dia (ROADMAP 28.10): traduzir e revisar sao o mesmo
    fluxo, e ate aqui o segundo passo exigia abrir o editor, achar o arquivo no
    seletor e trocar o status. O destino e o DA EXECUCAO, e nao o que o radio
    marca agora — o usuario pode ter mudado o radio depois, e a revisao e do
    que foi gravado. Com mais de um arquivo abre no primeiro; os outros estao no
    seletor, e o log diz isso.
    """
    ultima = getattr(app, "last_run", None)
    if not ultima or not ultima.get("files"):
        messagebox.showinfo(
            "Revisar pendentes",
            "Nenhuma execução registrou posições ainda. Traduza um arquivo primeiro.",
        )
        return None
    arquivos = ultima["files"]
    if len(arquivos) > 1:
        app.log_message(
            f"Revisar pendentes: abrindo {os.path.basename(arquivos[0])}; os outros "
            f"{len(arquivos) - 1} arquivo(s) da execução estão no seletor \"Arquivo\"."
        )
    return open_translation_editor(
        app,
        source_file=arquivos[0],
        status_filter="Pendentes",
        target_language=ultima.get("target_language"),
    )


def revert_last_run(app):
    """"Reverter execucao" (Z5): a mais recente do banco. Guarda T5 como toda
    escrita em massa — reverter durante uma traducao apagaria linhas que o
    worker acabou de gravar e que o cache dele ainda considera existentes."""
    if _busy_with_translation(app, "Reverter execução", "reverter uma execução"):
        return
    revert_last_run_in_database(app)


def open_last_run_folder(app):
    """Abre no Explorer a pasta do PGN gerado (ou do de origem, se nada saiu).

    O PGN traduzido nasce no seu pacote dentro de "Minhas Traducoes"; a pasta
    dele vem primeiro porque e o arquivo que o usuario vai abrir no ChessBase.
    Se nada foi gerado, ainda e util abrir a pasta do original.
    """
    ultima = getattr(app, "last_run", None)
    if not ultima or not ultima.get("files"):
        messagebox.showinfo(
            "Abrir pasta", "Nenhuma execução registrou arquivos ainda."
        )
        return None
    caminhos = ultima.get("generated") or ultima["files"]
    pasta = os.path.dirname(caminhos[0])
    try:
        open_path_in_explorer(pasta)
    except OSError as exc:
        messagebox.showerror("Abrir pasta", f"Não foi possível abrir a pasta:\n{pasta}\n\n{exc}")
        return None
    return pasta


def open_path_in_explorer(path):
    """`os.startfile` no Windows; `xdg-open`/`open` fora dele. Separado para o
    teste substituir — abrir o Explorer de verdade numa suite e roubar o foco."""
    if hasattr(os, "startfile"):
        os.startfile(path)  # noqa: S606 - caminho de pasta, nao comando
        return
    import subprocess
    import sys

    abridor = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([abridor, path])


def show_db_stats(app):
    show_database_stats(app)


def export_csv(app):
    export_translations_csv(app)


def export_tmx(app):
    # Sem guarda de traducao em andamento, pelo mesmo motivo do "Backup BD": so LE
    # o banco. O que sair sera o acervo no instante da leitura, e uma execucao
    # gravando durante a exportacao apenas nao aparece nela.
    export_translations_tmx(app)


def import_csv(app):
    if _busy_with_translation(app, "Importar CSV", "importar traduções"):
        return
    import_translations_csv(app)


def backup_database(app):
    # Sem guarda de proposito: um backup so LE o banco de trabalho, e a copia sai
    # consistente mesmo com o worker escrevendo (a API de backup do SQLite ve o
    # banco logico). Recusar aqui seria negar a copia justamente a quem quer
    # guardar o estado de uma execucao longa.
    backup_database_file(app)


def _verify_data(path):
    from .data_verification import verify_data
    return verify_data(path)


_VERIFICATION_LABELS = {"ok": "íntegro", "missing": "não encontrado",
                        "invalid": "inválido ou incompatível", "inaccessible": "não acessível"}
_DIRECTORY_STATES = {"missing": "não encontrada.", "inaccessible": "não foi possível concluir a listagem."}


def _incomplete_listing(result, key):
    return " (listagem incompleta)" if result.get(key) == "inaccessible" else ""


def _verification_summary_lines(result):
    def status(key):
        return _VERIFICATION_LABELS.get(result[key], "resultado desconhecido")

    backups = result["backups"]
    return [
        f"Banco de traduções: {status('database')}",
        f"Glossário: {status('glossary')}",
        f"Configurações: {status('settings')}",
        f"Backups de traduções e glossário: {backups['valid']} íntegros, "
        f"{backups['invalid']} inválidos ou incompatíveis, {backups['inaccessible']} inacessíveis"
        + _incomplete_listing(result, "backup_directory"),
        f"Arquivos PGN encontrados: {result['translations']}"
        + _incomplete_listing(result, "translations_directory"),
        "",
        "A verificação de integridade não garante restauração completa ou compatibilidade.",
    ]


def _verification_detail_lines(result):
    """Pastas que faltaram, backups por tipo e pacotes, quando houver."""
    lines = []
    for key, label in (("backup_directory", "Pasta de backups"),
                       ("translations_directory", "Pasta de traduções")):
        if result.get(key) in _DIRECTORY_STATES:
            lines.append(f"{label}: {_DIRECTORY_STATES[result.get(key)]}")
    by_type = result["backups"].get("by_type")
    if by_type:
        for key, label in (("translations", "Backups de traduções"), ("glossary", "Backups de glossário")):
            counts = by_type[key]
            lines.append(f"{label}: {counts['valid']} íntegros, {counts['invalid']} inválidos, {counts['inaccessible']} inacessíveis.")
    packages = result.get("packages")
    if packages is not None:
        lines.append(f"Pacotes: {packages['ready']} com manifesto, {packages['legacy']} antigos, "
                     f"{packages['incomplete']} incompletos ou inacessíveis e "
                     f"{packages['invalid']} com manifesto inválido ou inacessível.")
        lines.append("A listagem confere metadados e arquivos presentes; não verifica hashes dos PGNs.")
    return lines


def _format_data_verification(result):
    backups = result["backups"]
    lines = _verification_summary_lines(result) + _verification_detail_lines(result)
    if backups.get("candidates"):
        lines.extend(["", "Candidatos para restauração (confira em cópia separada):",
                      *backups["candidates"]])
        if backups.get("candidates_omitted"):
            lines.append(f"Mais {backups['candidates_omitted']} candidato(s) não exibidos.")
    if result["warnings"]:
        lines.extend(["", *result["warnings"]])
    return "\n".join(lines)


def verify_user_data(app):
    """Confere os dados fora do Tk e entrega somente um resumo à interface."""
    if getattr(app, "_data_verification_active", False):
        messagebox.showinfo("Verificar meus dados", "A verificação já está em andamento.")
        return
    app._data_verification_active = True
    app.verify_data_button.configure(text="Verificando...", state="disabled")
    results = queue.SimpleQueue()
    data_dir = app_paths.data_dir()

    def work():
        try:
            results.put((True, _verify_data(data_dir)))
        except Exception:
            # Exceções podem conter caminhos ou conteúdo privado do acervo.
            results.put((False, None))

    def poll():
        try:
            ok, result = results.get_nowait()
        except queue.Empty:
            app.root.after(50, poll)
            return
        app._data_verification_active = False
        app.verify_data_button.configure(text="Verificar meus dados", state="normal")
        if ok:
            messagebox.showinfo("Verificar meus dados", _format_data_verification(result))
        else:
            messagebox.showerror("Verificar meus dados", "Não foi possível concluir a verificação.")

    app.root.after(50, poll)
    try:
        threading.Thread(target=work, daemon=True).start()
    except RuntimeError:
        results.put((False, None))


def restore_database(app):
    if _busy_with_translation(app, "Restaurar Banco de Dados", "restaurar o banco"):
        return
    restore_database_file(app)


def apply_automatic_rules(app):
    if _busy_with_translation(
        app, "Substituicoes automaticas", "reescrever as traduções gravadas"
    ):
        return
    apply_auto_rules_to_database(app, target_language=app.target_language.get())


def fix_move_notation(app):
    """Corrige os lances das traducoes ja gravadas do par selecionado.

    O par sai dos MESMOS seletores que dizem em que idioma estao os PGN. Nao ha
    dialogo proprio para escolher idioma porque nao ha uma segunda pergunta a
    fazer: "de que idioma vieram estas traducoes" e exatamente o que aqueles
    controles significam em todo o resto do programa.
    """
    if _busy_with_translation(
        app, "Corrigir Lances", "corrigir as traduções já gravadas"
    ):
        return
    fix_move_notation_in_database(
        app,
        app.source_language.get(),
        app.target_language.get(),
    )


def normalize_prose(app):
    """Conserta a prosa das traducoes pendentes ja gravadas do par selecionado.

    O par sai dos mesmos seletores que "Corrigir Lances" usa, pelo mesmo motivo:
    nao ha uma segunda pergunta a fazer. "Detectar" e aceito — as normalizacoes
    de prosa sao guiadas pelo texto do original, nao pelo alfabeto declarado.
    """
    if _busy_with_translation(
        app, "Consertar Prosa", "consertar as traduções já gravadas"
    ):
        return
    normalize_prose_in_database(
        app,
        app.source_language.get(),
        app.target_language.get(),
    )


def reset_translations(app):
    if _busy_with_translation(app, "Zerar Traduções", "zerar o banco"):
        return
    reset_translations_database(app)


def reset_glossary(app):
    if _busy_with_translation(
        app, "Zerar Glossário", "zerá-lo", nota=", e ela usa o glossário"
    ):
        return
    reset_glossary_file(app)


def _finish_metadata_normalization(app, summary=None, error=None):
    app.is_processing = False
    reset_buttons(app)
    if error:
        messagebox.showerror("Normalizar PGN", f"Erro ao normalizar PGN:\n{error}")
        app.log_message(f"[ERRO] Normalizacao PGN falhou: {error}")
        return

    app.progress.set(1)
    app.log_message(
        "Normalizacao PGN concluida: "
        f"{summary['changed_files']} arquivo(s) alterado(s), "
        f"{summary['unchanged_files']} sem alteracao, "
        f"{summary['changes']} correcao(oes)."
    )
    if summary["skipped_normalized"]:
        app.log_message(
            f"Arquivos -NORM.pgn ignorados: {summary['skipped_normalized']}"
        )

    # Um arquivo ilegivel no meio do lote nao interrompe mais os outros, entao o
    # resultado precisa dizer que ele existiu. Um "concluida" liso sobre um lote
    # com falhas seria pior do que o erro que este item tirou do caminho.
    falhas = summary.get("failed") or []
    linha_falhas = f"Falharam: {len(falhas)}\n" if falhas else ""
    for falha in falhas:
        app.log_message(
            f"[FALHA] {os.path.basename(falha['file'])}: {falha['error']}"
        )

    texto = (
        f"Arquivos analisados: {summary['files']}\n"
        f"Arquivos alterados: {summary['changed_files']}\n"
        f"Sem alteracao: {summary['unchanged_files']}\n"
        f"{linha_falhas}"
        f"Correcoes aplicadas: {summary['changes']}"
    )
    if falhas:
        messagebox.showwarning(
            "Normalizar PGN",
            f"Normalizacao concluida, com {len(falhas)} arquivo(s) que "
            f"falharam.\n\n{texto}\n\nOs motivos estao no log.",
        )
        return
    messagebox.showinfo("Normalizar PGN", f"Normalizacao concluida.\n\n{texto}")


def normalize_pgn_metadata(app):
    if _busy_with_translation(app, "Normalizar PGN", "normalizar os metadados"):
        return

    source_path = app.source_path.get().strip()
    if not source_path:
        messagebox.showerror("Erro", "Selecione um arquivo ou pasta PGN.")
        return

    if not os.path.exists(source_path):
        messagebox.showerror("Erro", "O caminho informado nao existe.")
        return

    confirmed = messagebox.askyesno(
        "Normalizar PGN",
        (
            "Corrigir metadados PGN usando spelling_ssp/spelling.ssp?\n\n"
            "Apenas tags White, Black, Site, Event e Round serao alteradas.\n"
            "Comentarios, lances e variacoes nao serao modificados.\n"
            "Os arquivos de saida serao criados com sufixo -NORM.pgn."
        ),
    )
    if not confirmed:
        return

    app.log_text.configure(state="normal")
    app.log_text.delete("1.0", tk.END)
    app.log_text.configure(state="disabled")

    app.is_processing = True
    app.start_button.configure(state="disabled")
    app.retry_button.configure(state="disabled")
    app.pause_button.configure(state="disabled")
    app.resume_button.configure(state="disabled")
    app.cancel_button.configure(state="disabled")
    app.progress.set(0)

    def worker():
        try:
            summary = normalize_pgn_metadata_path(
                source_path,
                process_subdirs=app.process_subdirs.get(),
                log_message=app.log_message,
                progress_callback=lambda value: app.root.after(
                    0,
                    lambda v=value: app.progress.set(v),
                ),
            )
        except Exception as exc:
            app.root.after(0, lambda e=exc: _finish_metadata_normalization(app, error=e))
            return

        app.root.after(
            0,
            lambda result=summary: _finish_metadata_normalization(app, summary=result),
        )

    threading.Thread(target=worker, daemon=True).start()


def open_edit_window(app):
    open_translation_editor(app)


def open_glossary_window(app):
    open_glossary_editor(app)


def open_settings_window(app):
    # Sem guarda de traducao em andamento: a tela so grava o JSON, e o worker
    # le as opcoes de saida no COMECO de cada execucao — o que se salvar agora
    # vale para a proxima, e a tela diz isso.
    return open_settings_editor(app)
