import os
import threading
import time
import traceback
from collections import namedtuple
from datetime import datetime
from tkinter import messagebox

import requests

from .annotation_mask import (
    has_player_name_tokens,
    mask_annotations,
    restore_annotations,
)
from . import app_paths
from .build_provider_policy import provider_enabled
from .translation_events import BatchStarted, CommentsFailed, RunFinished, emit_translation_event
from .chess_notation import (
    anchor_divergence,
    describe_anchor_divergence,
    fix_move_notation,
    supports_notation,
)
from .database import (
    RUN_ABORTED,
    RUN_CANCELED,
    RUN_COMPLETED,
    RUN_CRASHED,
    RUN_FAILED,
    SOURCE_LANGUAGE_UNKNOWN,
    adopt_unknown_source_language,
    begin_translation_run,
    finish_translation_run,
    initialize_database,
    load_translation_cache,
    record_occurrences,
    resolve_comment_ids,
    save_translation,
)
from .glossario import (
    apply_automatic_substitutions,
    clean_comment_for_translation,
    load_automatic_substitutions,
    load_cleanup_substitutions,
    load_interactive_substitutions,
)
from .pgn_utils import (
    BATCH_MAX_CHARS,
    batch_index_groups,
    isolate_batch_separator_groups,
    collect_pgn_files,
    create_comment_batches,
    extract_comment_texts_from_file,
    extract_comments_from_content,
    generate_translated_pgn,
    join_comments_for_batch,
    misaligned_batch_part,
    read_pgn_text,
    split_batch_translation,
)
from .prose_fixes import normalize_prose
from .translation_output import _PublicationCanceled, publish_translation_bundle, source_sha256
from .translation_library_links import register_link
from itertools import chain

from .app_config import TRANSLATION_REQUEST_DELAY_SECONDS  # noqa: F401 (compat)
from .failed_runs import build_failed_run_record, save_failed_run
from .google_cooldown import GoogleCooldown
from .deep_translation import DeepTranslatorAdapter
from .libre_translation import LibreTranslator, DEFAULT_URL
from .google_cloud_translation import (
    ENV_VAR as GOOGLE_CLOUD_ENV_VAR,
    GoogleCloudTranslator,
    estimate_cost_usd as google_cloud_estimate_usd,
)
from . import api_keys
from .llm_costs import describe_estimate, describe_estimate_line, describe_outcome, estimate_cost
from .llm_providers import GOOGLE_PROVIDER, build_translator, model_setting_key
from .pgn_positions import chess_available, compute_comment_fens
from .settings import (
    TRANSLATION_PROVIDER_DEEP,
    TRANSLATION_PROVIDER_GOOGLE_CLOUD,
    TRANSLATION_PROVIDER_LIBRE,
    load_settings,
    read_board_settings,
    read_llm_settings,
    read_output_settings,
)
from .translation_api import TRANSLATION_PROVIDER, RequestPacer, translate_text

# Disjuntor (garantia B3): tantos lotes seguidos sem NENHUMA resposta da API e a
# conexao ou o endpoint, nao o conteudo. Cada lote ja gastou 3 tentativas com
# ate 30 s de timeout cada, entao insistir custa minutos por lote para terminar
# com tudo falhando igual. Tres da margem para uma instabilidade passageira sem
# transformar uma queda em horas de espera.
MAX_CONSECUTIVE_FAILED_BATCHES = 3

GoogleWorkEstimate = namedtuple("GoogleWorkEstimate", "comments batches characters")


def estimate_google_work(comments_by_file, cache, cleanup_rules):
    """Estimativa otimista, assumindo sucesso e reutilização entre arquivos."""
    seen = set()
    count = batches = characters = 0
    for comments in comments_by_file.values():
        for batch in create_comment_batches(comments):
            masked = []
            for comment in batch:
                if comment in cache or comment in seen:
                    continue
                seen.add(comment)
                cleaned = clean_comment_for_translation(comment, cleanup_rules)
                if not cleaned:
                    continue
                text, _ = mask_annotations(cleaned)
                masked.append(text)
                count += 1
                characters += len(text)
            batches += len(isolate_batch_separator_groups(masked, batch_index_groups(masked)))
    return GoogleWorkEstimate(count, batches, characters)


def format_eta(seconds):
    """`~40 s`, `~3 min`, `~1 h 20 min`: uma estimativa, e com cara de estimativa."""
    if seconds is None:
        return ""
    if seconds < 60:
        return f"~{max(1, int(round(seconds)))} s"
    minutos = int(round(seconds / 60))
    if minutos < 60:
        return f"~{max(1, minutos)} min"
    horas, resto = divmod(minutos, 60)
    return f"~{horas} h {resto} min" if resto else f"~{horas} h"


def format_progress_status(
    file_index, file_count, batch_index, batch_count, processed, total, elapsed
):
    """O texto ao lado da barra (ROADMAP 28.10): "Arquivo 2/5 · Lote 37/125 · 2.410/6.500 · ~1 min".

    Puro, para o teste nao precisar de worker. O "Arquivo" so aparece com mais
    de um arquivo — num livro de um capitulo ele e ruido. O tempo restante e uma
    regra de tres sobre o que ja foi processado, e por isso so aparece com pelo
    menos um comentario feito e falta de pelo menos um: no comeco nao ha de onde
    tirar a conta, e no fim ela e zero. O cache faz a conta otimista (um acerto
    custa milissegundos) — e uma estimativa, e o `~` diz isso.
    """
    partes = []
    if file_count > 1:
        partes.append(f"Arquivo {file_index}/{file_count}")
    partes.append(f"Lote {batch_index}/{batch_count}")
    partes.append(f"{processed:,}/{total:,}".replace(",", "."))
    restante = total - processed
    if processed > 0 and restante > 0 and elapsed > 0:
        partes.append(format_eta(elapsed / processed * restante))
    return " \u00b7 ".join(partes)


def set_progress_text(app, text):
    """Poe `text` ao lado da barra, na thread do Tk.

    `getattr` porque o worker e chamado com apps de teste que tem `progress` e
    nao tem o rotulo — o rotulo e cosmetico, a barra nao.
    """
    rotulo = getattr(app, "progress_label", None)
    if rotulo is None:
        return
    app.root.after(0, lambda t=text: rotulo.configure(text=t))


def confirm_on_main_thread(app, ask):
    """Faz a pergunta `ask()` na thread do Tk e espera a resposta (garantia C1).

    O worker roda numa thread propria e nao pode abrir dialogo; a thread do Tk
    nao pode ficar esperando por ninguem. A ponte: `after(0)` agenda a
    pergunta na thread principal e um `Event` segura o worker ate ela ser
    respondida — o dialogo e modal, entao a janela de tras nao recebe clique
    nesse meio-tempo. Um cancelamento que chegue enquanto se espera vale
    "nao", e uma pergunta que quebre tambem. Nos testes o `after` do `FakeRoot`
    executa na hora, e o `wait` nem chega a esperar.
    """
    resposta = {"valor": False}
    pronto = threading.Event()

    def perguntar():
        try:
            resposta["valor"] = bool(ask())
        finally:
            pronto.set()

    app.root.after(0, perguntar)
    while not pronto.wait(0.2):
        if app.cancel_flag.is_set():
            return False
    return resposta["valor"]


def _first_pass(app, pgn_files, with_contexts=False):
    """Le so o que a adocao (P2) e a carga de cache precisam: os TEXTOS.

    Devolve `{"total", "distintos", "semicolon", "por_arquivo", "contextos"}`,
    ou `None` se o usuario cancelou no meio. `por_arquivo` e
    `{caminho: [textos distintos]}`, na ordem em que os comentarios aparecem
    no arquivo. `contextos` e `{texto: (lance anterior, lance seguinte)}` da
    primeira ocorrencia de cada texto, so com `with_contexts` — e o que o
    modelo de linguagem recebe (ROADMAP 28.7); o Google nao usa e nao paga.

    **O que fica guardado sao os textos, e nada mais** (ROADMAP 20.4). Antes,
    `info_by_file` guardava o resultado COMPLETO da extracao de todos os PGN —
    comentarios, posicoes e contexto de leitura de cada um — pela execucao
    inteira. Posicao e contexto agora nascem na vez do arquivo, junto com o
    conteudo dele, e morrem com ela; os textos ficam porque a adocao e a carga de
    cache precisam de todos de uma vez.

    Os textos distintos por arquivo sao os MESMOS objetos em `por_arquivo` e nas
    consultas ao banco: a lista de cada arquivo custa um ponteiro por texto, e
    nao uma copia.

    E uma funcao, e nao um laco dentro de `run_translation`, por causa da
    memoria: as variaveis de um laco Python sobrevivem ao laco, entao o `info` do
    ULTIMO arquivo continuava vivo ate o fim da execucao. A medicao mostrou esse
    vazamento — o pico nao caiu quando a lista foi liberada "de proposito" —, e um
    escopo proprio e o unico jeito confiavel de nao ter esse tipo de sobra.
    """
    total_comments = 0
    total_distintos = 0
    total_semicolon = 0
    por_arquivo = {}
    contextos = {}
    fingerprints = {}

    for pgn_file in pgn_files:
        if app.cancel_flag.is_set():
            app.log_message("Traducao cancelada antes da extracao completa.")
            return None

        try:
            fingerprint_before = source_sha256(pgn_file, app.cancel_flag.is_set)
            info = extract_comment_texts_from_file(
                pgn_file, app.log_message, with_contexts=with_contexts
            )
            fingerprint_after = source_sha256(pgn_file, app.cancel_flag.is_set)
        except _PublicationCanceled:
            app.log_message("Traducao cancelada antes da extracao completa.")
            return None
        if fingerprint_before != fingerprint_after:
            raise OSError(
                f"O arquivo de origem foi alterado durante a leitura: {pgn_file}"
            )
        fingerprints[pgn_file] = fingerprint_after
        total_comments += len(info["comments"])
        for texto, contexto in (info.get("contexts") or {}).items():
            contextos.setdefault(texto, contexto)
        # `dict.fromkeys` preservando a ordem: o mesmo comentario repetido no
        # arquivo — "Diagram", "(D)", a legenda de cada figura — era enviado
        # tantas vezes quantas aparecia, porque o cache so aprende a traducao
        # DEPOIS da resposta e o lote inteiro sai antes dela (ROADMAP 20.3).
        distintos = list(dict.fromkeys(info["comments"]))
        total_distintos += len(distintos)
        por_arquivo[pgn_file] = distintos
        # Garantia X3: o que o pipeline ignora e contado e anunciado. Sem isto,
        # um PGN anotado so com `;` termina em "nenhum comentario encontrado" e o
        # usuario conclui que o programa falhou.
        ignorados = info.get("semicolon_comments", 0)
        if ignorados:
            total_semicolon += ignorados
            app.log_message(
                f"  - {ignorados} comentario(s) no formato ';' ignorados "
                f"(nao suportado)."
            )

    return {
        "total": total_comments,
        "distintos": total_distintos,
        "semicolon": total_semicolon,
        "por_arquivo": por_arquivo,
        "contextos": contextos,
        "fingerprints": fingerprints,
    }


def run_translation(
    app,
    source_path,
    target_language,
    process_subdirs,
    only_files=None,
    source_language=SOURCE_LANGUAGE_UNKNOWN,
    provider=GOOGLE_PROVIDER,
    approved_libre_url=None,
    on_event=None,
):
    """Traduz os comentarios dos PGN de `source_path`.

    `provider` e o motor (ROADMAP 28.7): `"google"` e o de sempre; um id de
    `llm_providers.PROVIDERS` monta um `LLMTranslator` com a chave do usuario
    e o prompt do par, e TODAS as chamadas a API desta execucao passam por
    ele — pela mesma costura de lote ` ||| ` do Google, de modo que B1/B2/B3,
    a mascara X1 e o que vem depois dela nao sabem qual motor respondeu.

    `only_files` restringe a execucao a uma lista explicita, que e como o
    "Reprocessar falhas" reaproveita esta funcao inteira em vez de duplicar o
    laco (ROADMAP 7.3).

    `source_language` e o idioma em que os PGN estao. Vazio significa "detectar
    automaticamente", que e o que o programa sempre fez. Declara-lo tem dois
    efeitos: a API recebe `sl=<idioma>` em vez de `sl=auto` — deixa de adivinhar
    —, e a traducao e gravada dentro do par de idiomas, o que e o que permite ao
    editor mostrar so um par de cada vez.
    """
    source_language = source_language or SOURCE_LANGUAGE_UNKNOWN
    conn = None
    canceled = False
    # A barra de progresso precisa terminar num estado DEFINIDO, e quem decide
    # qual e este par. Interrompida pelo disjuntor — ou por uma excecao geral — ela
    # congelava no valor em que estava: 43% para sempre, sem nada na tela
    # distinguindo "ainda trabalhando" de "acabou mal". Ver o `finally`.
    completed = False
    # Declarados FORA do `try` de proposito: sem isso, uma excecao geral no meio
    # da execucao chegava ao tratador sem que eles existissem, e a lista de falhas
    # desta execucao era perdida — a lista da execucao ANTERIOR continuava
    # valendo, e "Reprocessar Falhas" reprocessava os arquivos errados (T4).
    failed_count = 0
    delivery_failed_count = 0
    failed_files = set()
    failures_recorded = False
    # O registro da execucao (garantia Z5, ROADMAP 28.6). Fora do `try` pelo
    # mesmo motivo dos contadores de falha: o `finally` fecha a linha com o
    # desfecho, e precisa dos numeros mesmo quando a excecao veio antes de o
    # laco comecar. `run_id` fica `None` ate a primeira passada dizer QUAIS
    # arquivos a execucao tem — sao eles que "reverter" usa para nao apagar
    # uma linha que outro livro reaproveitou.
    run_id = None
    translated_count = 0
    # A estimativa de custo (ROADMAP 28.7) so existe com modelo de linguagem;
    # fora do `try` porque o resumo do fim a compara com o real.
    custo_estimado = None
    aborted_by_api = False
    crashed = False
    http_session = requests.Session()

    def registrar_falhas():
        """Grava (ou apaga) a lista para o "Reprocessar falhas" (garantia T4).

        Uma execucao CANCELADA nao registra: os arquivos ainda nao visitados nao
        foram avaliados, e gravar essa lista parcial por cima da anterior
        perderia o que ela ja sabia. Uma execucao que morreu de excecao esta na
        situacao oposta — a lista anterior fala de outra execucao, e mante-la e
        que seria mentir sobre o que ficou devendo.

        Uma vez so: o caminho normal chama no fim, e o tratador de excecao chama
        se o normal nao chegou la.
        """
        nonlocal failures_recorded
        if canceled or failures_recorded:
            return
        failures_recorded = True
        try:
            save_failed_run(
                build_failed_run_record(
                    target_language,
                    failed_files,
                    failed_count,
                    when=datetime.now().isoformat(timespec="seconds"),
                    source_language=source_language,
                    delivery_failed_count=delivery_failed_count,
                )
            )
        except Exception as exc:  # pragma: no cover - defensivo
            # Anotar a lista e conveniencia; falhar aqui nao pode transformar
            # uma traducao concluida em erro.
            app.log_message(f"[AVISO] Nao foi possivel anotar as falhas: {exc}")
    # Um por execucao: o ritmo aprendido com os 429 vale para o resto da
    # traducao, e nao so para o lote em que a reclamacao apareceu (ROADMAP 7.2).
    pacer = RequestPacer(
        shared_cooldown=GoogleCooldown(app_paths.data_path("google-cooldown.db")),
        **({"on_event": on_event, "provider": provider}
           if on_event is not None and provider in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP) else {}),
    )

    try:
        if not provider_enabled(provider):
            app.log_message("[ERRO] Motor desabilitado nesta distribuição; tradução não iniciada.")
            aborted_by_api = True
            return
        origem_dita = source_language or "detectar automaticamente"
        app.log_message(
            f"Iniciando traducao de {origem_dita} para o idioma: {target_language}"
        )
        app.log_message(f"Banco de dados: {app.output_db}")

        conn = initialize_database(app.output_db)
        cursor = conn.cursor()
        # O cache e carregado depois da extracao, quando ja se sabe QUAIS
        # comentarios esta execucao vai consultar (ROADMAP 2.9).
        app.translation_cache = {}
        # O par de idiomas decide QUAIS regras existem nesta execucao (garantia
        # S11). Uma regra escopada para o portugues nao alcanca uma traducao para
        # o italiano — e era esse o defeito: `('movimento', 'lance')` corrompia
        # `il movimento` porque o glossario nao sabia para que lingua traduzia.
        cleanup_rules = load_cleanup_substitutions(
            source_language=source_language, target_language=target_language
        )
        if cleanup_rules:
            app.log_message(f"Regras de limpeza carregadas: {len(cleanup_rules)}")
        automatic_rules = load_automatic_substitutions(
            source_language=source_language, target_language=target_language
        )
        if automatic_rules:
            app.log_message(f"Regras automaticas carregadas: {len(automatic_rules)}")

        # O motor. Sem chave ou sem SDK a execucao nem comeca — o dialogo ja
        # recusou antes (M1) —, mas a guarda fica: uma chave apagada entre o
        # dialogo e este ponto nao pode virar uma execucao no Google sem aviso.
        llm = None
        deep_translator = None
        if provider == TRANSLATION_PROVIDER_DEEP:
            try:
                deep_translator = DeepTranslatorAdapter(source_language, target_language)
            except Exception as exc:
                app.log_message(f"[ERRO] deep-translator indisponivel ({type(exc).__name__}).")
                aborted_by_api = True
                return
        elif provider == TRANSLATION_PROVIDER_LIBRE:
            config = load_settings().get("libretranslate", {})
            if not isinstance(config, dict):
                config = {}
            try:
                llm = LibreTranslator(
                    approved_libre_url if approved_libre_url is not None else config.get("url", DEFAULT_URL),
                    api_keys.load_api_key("libretranslate", "LIBRETRANSLATE_API_KEY"),
                    source_language, target_language,
                )
            except (ValueError, TypeError):
                app.log_message("[ERRO] Endereço LibreTranslate inválido. Confira Configurações.")
                aborted_by_api = True
                return
            app.log_message(llm.describe())
        elif provider == TRANSLATION_PROVIDER_GOOGLE_CLOUD:
            # RG-001: a API oficial, com a chave do usuario. Sem chave, a
            # execucao nao comeca — e nunca cai no gtx em silencio.
            try:
                llm = GoogleCloudTranslator(
                    api_keys.load_api_key(TRANSLATION_PROVIDER_GOOGLE_CLOUD, GOOGLE_CLOUD_ENV_VAR),
                    source_language, target_language,
                )
            except ValueError:
                app.log_message("[ERRO] Sem chave do Google Cloud Translation. Confira Configurações.")
                aborted_by_api = True
                return
            app.log_message(llm.describe())
        elif provider != GOOGLE_PROVIDER:
            modelos = read_llm_settings(load_settings())
            try:
                llm = build_translator(
                    provider,
                    modelos.get(model_setting_key(provider), ""),
                    source_language,
                    target_language,
                    automatic_rules,
                    load_interactive_substitutions(
                        source_language=source_language, target_language=target_language
                    ),
                )
            except (ValueError, LookupError, ImportError) as exc:
                app.log_message(f"[ERRO] Motor {provider!r} indisponivel: {exc}")
                aborted_by_api = True
                return
            app.log_message(llm.describe())
        provider_name = (llm.run_label if llm is not None else
                         "google-deep-translator" if deep_translator is not None else TRANSLATION_PROVIDER)

        def traduzir(texto, contextos=None, nova=False):
            """UMA porta para a API, seja qual for o motor. `translate_text` e
            resolvido na chamada, e nao no import, para os testes que o
            substituem continuarem valendo. `contextos` — o lance anterior e o
            seguinte de cada parte — so o modelo de linguagem recebe.

            `nova=True` e a segunda chance de um comentario que o portao
            recusou: o modelo esquece a resposta do lote para esse texto, ou o
            "reenvio" devolveria da memoria a mesma traducao recusada."""
            if nova and llm is not None and hasattr(llm, "forget"):
                llm.forget(texto)
            if deep_translator is not None:
                return deep_translator.translate(texto, app.log_message, app.cancel_flag, pacer)
            if llm is not None:
                if hasattr(llm, "translate_batch"):
                    partes = llm.translate_batch(
                        [texto], target_language, app.log_message, app.cancel_flag,
                        contexts=contextos,
                    )
                    return partes[0] if partes else None
                return llm.translate(
                    texto, target_language, app.log_message, app.cancel_flag,
                    contexts=contextos,
                )
            return translate_text(
                texto,
                target_language,
                app.log_message,
                app.cancel_flag,
                session=http_session,
                pacer=pacer,
                source_language=source_language,
            )

        if only_files is None:
            pgn_files, skipped_generated = collect_pgn_files(source_path, process_subdirs)
            if skipped_generated:
                app.log_message(
                    f"Arquivos PGN gerados anteriormente ignorados: {skipped_generated}"
                )
        else:
            # Lista explicita: nao passa por `collect_pgn_files` de proposito. Ela
            # descarta arquivos com sufixo de idioma, e um PGN de origem que por
            # acaso se chame "algo-BR.pgn" sairia da lista de reprocessamento
            # justamente por ter falhado antes.
            pgn_files = list(only_files)
            app.log_message(f"Reprocessando {len(pgn_files)} arquivo(s) com falhas.")

        if not pgn_files:
            app.log_message("Nenhum arquivo PGN encontrado.")
            return

        # Opcao de gravacao lida uma vez por execucao, como as regras do
        # glossario: e uma escolha do usuario no arquivo de configuracoes, e
        # nao muda no meio de uma traducao (ROADMAP 13.6).
        opcoes_de_saida = read_output_settings(load_settings())
        use_bom = opcoes_de_saida["utf8_bom"]
        wrap_columns = opcoes_de_saida["wrap_columns"]
        if wrap_columns:
            app.log_message(
                f"Requebra dos comentarios ligada: {wrap_columns} colunas."
            )

        # O tabuleiro (ROADMAP 28.8): a opcao decide, e o pacote decide
        # depois dela. Sem o `python-chess` o aviso sai UMA vez por execucao
        # e diz onde desligar — ligado por padrao, e a instalacao do `.exe`
        # nao tem o pacote de proposito (licenca), entao o aviso e a resposta
        # a "cade o tabuleiro?".
        calcular_fen = read_board_settings(load_settings())["fen"]
        if calcular_fen and not chess_available():
            calcular_fen = False
            app.log_message(
                "Posicoes (FEN) nao calculadas: o pacote python-chess nao esta "
                "instalado. O tabuleiro do editor fica sem posicao; desligue a "
                "opcao em Configuracoes para nao ver este aviso."
            )

        primeira = _first_pass(app, pgn_files, with_contexts=llm is not None)
        if primeira is None:
            canceled = True
            return
        total_comments = primeira["total"]
        # O contexto de leitura de cada comentario, para o modelo (ROADMAP
        # 28.7): e o que o piloto tinha — 198 de 200 com contexto — e o worker
        # nao mandava. Vazio com o Google, que nao o usa.
        contextos_de_leitura = primeira["contextos"]
        # O denominador do progresso, e o numero de comentarios que a execucao de
        # fato traduz: um comentario repetido no proprio arquivo e processado uma
        # vez so (ROADMAP 20.3).
        total_distintos = primeira["distintos"]
        total_semicolon = primeira["semicolon"]
        comentarios_por_arquivo = primeira["por_arquivo"]
        fingerprints_por_arquivo = primeira["fingerprints"]
        primeira = None

        def comentarios_do_lote():
            """Todos os textos, um iterador novo a cada chamada.

            Iterador, e nao uma lista a mais: os textos ja estao guardados por
            arquivo, e uma copia global deles seria o acervo em memoria duas vezes
            (ROADMAP 20.4). Quem consome deduplica sozinho — `adopt` e
            `load_translation_cache` fazem `dict.fromkeys` internamente —, e cada
            chamada devolve um iterador novo porque um gerador esgotado nao serve
            para a segunda pergunta.
            """
            return chain.from_iterable(comentarios_por_arquivo.values())

        if total_comments == 0:
            if total_semicolon:
                app.log_message(
                    f"Nenhum comentario {{...}} encontrado, mas ha "
                    f"{total_semicolon} comentario(s) no formato ';', que o "
                    f"programa nao traduz."
                )
            else:
                app.log_message("Nenhum comentario encontrado nos arquivos PGN.")
            return

        app.log_message(f"Total de comentarios detectados: {total_comments}")
        repetidos = total_comments - total_distintos
        if repetidos:
            # So quando existe, como a linha dos lances e a dos `;`. E dito aqui
            # porque muda o que o usuario ve na barra e no resumo: sao os
            # comentarios que o programa NAO envia de novo (ROADMAP 20.3).
            app.log_message(
                f"Comentarios repetidos dentro do proprio arquivo: {repetidos} "
                f"(traduzidos uma vez so)"
            )

        # ANTES da carga do cache, e nao depois: adotar rotula as linhas destes
        # comentarios que ainda nao tem idioma de origem, e e isso que faz o
        # cache ja gravado continuar valendo quando o usuario passa a declarar o
        # idioma. Depois da carga, a adocao chegaria tarde — o cache ja teria
        # vindo vazio e a execucao ja teria decidido pagar tudo de novo.
        adotadas = adopt_unknown_source_language(
            cursor, target_language, source_language, comentarios_do_lote()
        )
        if adotadas:
            conn.commit()
            app.log_message(
                f"{adotadas} traducao(oes) sem idioma de origem foram marcadas "
                f"como '{source_language}'."
            )

        # So agora, e so o que estes arquivos usam: carregar o idioma inteiro
        # trazia 195 mil traducoes (58 MB) para traduzir uma pasta com algumas
        # centenas de comentarios (ROADMAP 2.9).
        app.translation_cache = load_translation_cache(
            cursor,
            target_language,
            comentarios_do_lote(),
            source_language=source_language,
        )
        # Contado sobre a lista, e nao por `len(cache)`: acima do limite a carga
        # completa sai mais barata e o dicionario vem com o idioma inteiro, entao
        # o tamanho dele nao diz nada sobre ESTES arquivos.
        reaproveitaveis = len(
            {c for c in comentarios_do_lote() if c in app.translation_cache}
        )
        app.log_message(
            f"Cache carregado: {reaproveitaveis} destes comentarios ja estavam "
            f"traduzidos"
        )

        if llm is None:
            estimate = estimate_google_work(comentarios_por_arquivo, app.translation_cache, cleanup_rules)
            per_minute, per_day = pacer.shared_cooldown.get_limits()
            app.log_message(
                f"Estimativa Google: {estimate.comments} comentario(s), "
                f"{estimate.characters} caracteres de comentarios (sem separadores) e "
                f"{estimate.batches} lote(s) inicial(is). "
                f"Limites compartilhados: {per_minute}/minuto e {per_day}/24 horas. "
                "Divisões, falhas e novas tentativas podem aumentar as requisições."
            )

        # O custo, DEPOIS da carga do cache e ANTES da primeira requisicao
        # (ROADMAP 28.7): o que ja esta no banco nao vai para a API e nao entra
        # na conta — antes do cache a estimativa cobraria o que o programa nao
        # vai pagar. O dialogo e bloqueante, na thread do Tk pela ponte (C1),
        # e a execucao so continua com o "Sim"; recusada, nada foi enviado nem
        # aberto (a linha da execucao vem depois). Sem nada a enviar nao ha o
        # que perguntar. O texto limpo, e nao o cru: e o que a API recebe.
        if provider == TRANSLATION_PROVIDER_GOOGLE_CLOUD:
            a_enviar = [
                clean_comment_for_translation(comentario, cleanup_rules)
                for comentario in dict.fromkeys(comentarios_do_lote())
                if comentario not in app.translation_cache
            ]
            app.log_message(
                f"Estimativa Google Cloud: {len(a_enviar)} comentario(s), "
                f"{sum(len(t) for t in a_enviar)} caracteres; custo indicativo "
                f"US$ {google_cloud_estimate_usd(a_enviar):.4f} (sem a cota gratuita mensal)."
            )
        ia_local = llm is not None and getattr(getattr(llm, "spec", None), "kind", "") in ("cli", "local_http")
        if ia_local:
            # Sem dialogo de custo: o modelo roda nesta maquina, sem tokens
            # cobrados. O que ele custa e tempo — e isso o log da execucao mostra.
            app.log_message(
                "IA local: sem custo por token; o tempo depende do modelo e do computador."
            )
        elif llm is not None and provider not in (TRANSLATION_PROVIDER_LIBRE, TRANSLATION_PROVIDER_GOOGLE_CLOUD):
            a_enviar = [
                clean_comment_for_translation(comentario, cleanup_rules)
                for comentario in dict.fromkeys(comentarios_do_lote())
                if comentario not in app.translation_cache
            ]
            estimativa = estimate_cost(llm.model, a_enviar)
            custo_estimado = estimativa.cost_usd
            app.log_message(describe_estimate_line(estimativa, llm.model, reaproveitaveis))
            if estimativa.comments:
                pergunta = (
                    describe_estimate(estimativa, llm.spec.label, llm.model, reaproveitaveis)
                    + "\n\nIniciar a tradução?"
                )
                if not confirm_on_main_thread(
                    app, lambda: messagebox.askyesno("Custo estimado", pergunta)
                ):
                    canceled = True
                    app.log_message(
                        "Traducao nao iniciada: a estimativa de custo foi recusada."
                    )
                    return

        # A correcao de lances precisa do idioma de origem declarado: ela le os
        # lances do comentario ORIGINAL para saber o que cada letra significa, e
        # sem saber em que alfabeto ele esta nao ha o que ler. Dito uma vez, no
        # comeco, para o usuario saber o que ganhou (ou o que esta deixando de
        # ganhar) ao escolher "Detectar".
        corrige_lances = supports_notation(source_language) and supports_notation(
            target_language
        )
        if corrige_lances:
            app.log_message(
                "Correcao de lances ligada: as letras das pecas serao conferidas "
                f"contra o comentario original ({source_language} -> {target_language})."
            )
        elif not source_language:
            app.log_message(
                "Correcao de lances desligada: o idioma de origem nao foi "
                "declarado, entao nao da para saber o que as letras dos lances "
                "significam no original."
            )

        # A linha da execucao abre aqui — depois da primeira passada, com a
        # lista de arquivos, e antes do primeiro INSERT. Comitada na hora: uma
        # execucao que morrer no meio precisa existir na tabela para a proxima
        # marca-la `crashed` e para "Reverter execucao" alcancar o que ela
        # chegou a gravar.
        run_id = begin_translation_run(
            cursor,
            target_language,
            source_language,
            source_path,
            pgn_files,
            provider_name,
            getattr(app, "_log_file_path", None),
        )
        conn.commit()

        processed_comments = 0
        move_fixes = 0
        prose_fixes = 0
        names_resent = 0
        anchors_resent = 0
        anchors_rejected = 0
        filled_empty_count = 0
        cache_count = 0
        cleaned_empty_count = 0
        generated_files = 0
        consecutive_failed_batches = 0

        # Onde a execucao esta, para o texto da barra (ROADMAP 28.10). Um dict e
        # nao variaveis do laco: `update_progress` e uma closure, e ler o
        # `batch_idx` do laco de dentro dela e contar com a ordem de definicao.
        progresso = {"arquivo": 0, "arquivos": len(pgn_files), "lote": 0, "lotes": 0}
        run_started = time.perf_counter()
        # Os arquivos cujas posicoes foram gravadas: sao os que o editor sabe
        # filtrar, e por isso os que "Revisar as pendentes desta execucao" abre.
        arquivos_revisaveis = []
        arquivos_gerados = []

        def update_progress():
            # Sobre os DISTINTOS, e nao sobre o total: com a deduplicacao do lote
            # (ROADMAP 20.3) um comentario repetido e processado uma vez, e um
            # denominador maior que o numero de passos deixaria a barra parada
            # antes do fim num arquivo cheio de "Diagram".
            value = (
                (processed_comments / total_distintos) * 100
                if total_distintos > 0
                else 0
            )
            app.root.after(0, lambda v=value: app.progress.set(v / 100))
            set_progress_text(
                app,
                format_progress_status(
                    progresso["arquivo"],
                    progresso["arquivos"],
                    progresso["lote"],
                    progresso["lotes"],
                    processed_comments,
                    total_distintos,
                    time.perf_counter() - run_started,
                ),
            )

        def wait_if_paused():
            pause_started = None
            while app.pause_flag.is_set() and not app.cancel_flag.is_set():
                if pause_started is None:
                    pause_started = time.perf_counter()
                time.sleep(0.2)
            if pause_started is None:
                return 0.0
            return time.perf_counter() - pause_started

        def contexto_de(original):
            """`(lance anterior, lance seguinte)` do comentario, ou vazios."""
            return contextos_de_leitura.get(original, ("", ""))

        def acabar(translated, original):
            """As tres etapas entre a resposta da API e a restauracao."""
            translation = apply_automatic_substitutions(translated, automatic_rules)
            translation, corrigidos = fix_move_notation(
                original, translation, source_language, target_language
            )
            translation, consertos = normalize_prose(
                original, translation, source_language, target_language
            )
            return translation, corrigidos, consertos

        def portao_de_ancoras(translation, masked):
            """Garantia T6: com um modelo de linguagem, um lance reescrito e recusado.

            Compara as ancoras de lance do texto ENVIADO — limpo e mascarado,
            o que o modelo viu — com as da resposta ja passada por regras,
            correcao de lances e prosa: dessas tres so a letra da peca e o
            espaco do lance mudam, e nenhum dos dois toca na ancora. Devolve a
            divergencia por escrito, ou `None` quando bate.

            So para os modelos, de proposito. O Google troca a letra e cola o
            numero no lance — o que P3 e P5 consertam — e nao inventa lance:
            medido no banco de desenvolvimento, 6 divergencias em 6.500,
            quatro delas o numero colado que a prosa ja desfaz e uma um defeito
            do ORIGINAL; para ele, o aviso Q1 do QA na revisao e a medida
            certa. Um modelo pode "corrigir" o lance que julga errado, e esse
            texto le bem e diz outra coisa — o erro mais grave que um
            comentario de xadrez pode ter, e que nao pode chegar ao banco com
            cara de certo.
            """
            if llm is None:
                return None
            divergencia = anchor_divergence(masked, translation)
            if divergencia is None:
                return None
            return describe_anchor_divergence(divergencia)

        def resend_without_names(original, tokens):
            """Segunda tentativa quando um sentinela de NOME nao voltou (X4).

            A mascara de nomes e a de anotacoes usam a mesma restauracao
            verificada, mas o custo de falhar e diferente: uma anotacao
            corrompida nao pode ser gravada, enquanto um nome que a maquina
            traduziu e o defeito que existia ANTES da mascara — e menor do que
            um comentario inteiro no idioma original. Entao, se os tokens que
            faltaram eram so nomes, o comentario e reenviado sozinho, com as
            anotacoes ainda mascaradas e os nomes crus. O que volta passa pelo
            mesmo portao de ancoras (sem outra chance: esta JA e a segunda) e
            pela mesma restauracao; se ainda falhar, ai e falha (T2/T3).

            Devolve `(traducao, corrigidos, consertos)` ou `None`. Custa uma
            requisicao, e so acontece quando ha nome na mascara.
            """
            nonlocal anchors_rejected
            if not has_player_name_tokens(tokens):
                return None
            cleaned = clean_comment_for_translation(original, cleanup_rules)
            masked, annotation_only = mask_annotations(cleaned, player_names=False)
            translated = traduzir(masked, [contexto_de(original)])
            if not translated:
                return None
            translation, corrigidos, consertos = acabar(translated, original)
            divergencia = portao_de_ancoras(translation, masked)
            if divergencia is not None:
                anchors_rejected += 1
                app.log_message(
                    f"  - Aviso: o reenvio sem a mascara de nomes reescreveu um "
                    f"lance ({divergencia})."
                )
                return None
            translation, intactas = restore_annotations(translation, annotation_only)
            if not intactas:
                return None
            return translation, corrigidos, consertos

        def concluir(translated, original, masked, tokens):
            """Da resposta da API ao texto gravavel — ou `None`, com o motivo no log.

            As MESMAS etapas nos dois caminhos, o do lote e o individual, de
            proposito (a licao da secao 10.4 do ROADMAP): `acabar` (regras
            automaticas, correcao de lances, prosa), o portao de ancoras (T6)
            e a restauracao verificada das anotacoes (X1), que e o ULTIMO
            passo antes de gravar. Cada verificacao tem UMA segunda chance, e
            cada segunda chance custa uma requisicao: o lance reescrito e
            reenviado sozinho — um modelo nao e deterministico, e o que errou
            uma vez costuma acertar na segunda —, e o sentinela de nome
            engolido e reenviado sem a mascara de nomes (X4). Depois disso e
            falha (T2/T3): o comentario fica no idioma original, contado e
            informado, e nada com cara de certo chega ao banco.

            Devolve `(translation, corrigidos, consertos)`.
            """
            nonlocal batch_api_requests, names_resent, anchors_resent, anchors_rejected
            translation, corrigidos, consertos = acabar(translated, original)
            divergencia = portao_de_ancoras(translation, masked)
            if divergencia is not None:
                app.log_message(
                    f"  - Aviso: lance reescrito pelo modelo ({divergencia}), "
                    f"reenviando sozinho: \"{original[:60]}\""
                )
                outra = traduzir(masked, [contexto_de(original)], nova=True)
                batch_api_requests += 1
                anchors_resent += 1
                if not outra:
                    anchors_rejected += 1
                    app.log_message(
                        f"  - [FALHA] O reenvio nao teve resposta; o comentario "
                        f"fica no idioma original: \"{original[:60]}\""
                    )
                    return None
                translation, corrigidos, consertos = acabar(outra, original)
                divergencia = portao_de_ancoras(translation, masked)
                if divergencia is not None:
                    anchors_rejected += 1
                    app.log_message(
                        f"  - [FALHA] Lance reescrito pelo modelo nas duas "
                        f"tentativas ({divergencia}); o comentario fica no "
                        f"idioma original: \"{original[:60]}\""
                    )
                    return None
            translation, intactas = restore_annotations(translation, tokens)
            if not intactas:
                segunda = resend_without_names(original, tokens)
                if segunda is None:
                    app.log_message(
                        f"  - [FALHA] Anotacoes [%...] ou nomes "
                        f"nao voltaram intactos da traducao: "
                        f"\"{original[:60]}\""
                    )
                    return None
                translation, corrigidos, consertos = segunda
                names_resent += 1
                batch_api_requests += 1
            return translation, corrigidos, consertos

        for pgn_index, pgn_file in enumerate(pgn_files, start=1):
            file_failed_start = failed_count
            if app.cancel_flag.is_set():
                canceled = True
                app.log_message("Traducao cancelada pelo usuario.")
                return

            app.log_message(
                f"Processando arquivo {pgn_index}/{len(pgn_files)}: {os.path.basename(pgn_file)}"
            )
            # Os textos distintos vem da primeira passada, e o ARQUIVO nao e lido
            # aqui: ele so serve para gravar, e a fase da API que vem a seguir
            # dura minutos — segurar um livro de 40 MB por todo esse tempo e o
            # custo que este item existe para nao pagar (ROADMAP 20.4). Posicao e
            # contexto de leitura nascem depois do laco dos lotes, junto com o
            # conteudo, e vao direto para a gravacao.
            #
            # Sao os DISTINTOS: o mesmo comentario repetido no arquivo — "Diagram",
            # "(D)", a legenda de cada figura — era enviado tantas vezes quantas
            # aparecia, porque o cache so aprende a traducao DEPOIS da resposta e o
            # lote inteiro sai antes dela (ROADMAP 20.3). A geracao continua
            # trocando todas as ocorrencias: ela procura o texto no
            # `translated_map`, e nao a posicao.
            comments = comentarios_por_arquivo.get(pgn_file) or []

            if not comments:
                app.log_message("  - Nenhum comentario neste arquivo.")
                continue

            batches = create_comment_batches(comments)
            translated_map = {}
            progresso["arquivo"] = pgn_index
            progresso["lotes"] = len(batches)

            for batch_idx, batch in enumerate(batches, start=1):
                progresso["lote"] = batch_idx
                batch_started = time.perf_counter()
                batch_api_time = 0.0
                batch_wait_time = 0.0
                batch_pause_time = wait_if_paused()
                batch_api_requests = 0
                start_translated_count = translated_count
                start_filled_empty_count = filled_empty_count
                start_cache_count = cache_count
                start_cleaned_empty_count = cleaned_empty_count

                if app.cancel_flag.is_set():
                    canceled = True
                    conn.commit()
                    app.log_message("Traducao cancelada pelo usuario.")
                    return

                if on_event is not None:
                    emit_translation_event(on_event, BatchStarted(pgn_index, len(pgn_files), batch_idx,
                                                                  len(batches), len(batch)))

                # Fase 1: separar comentários em cache dos que precisam de tradução
                to_translate = []  # lista de (original, mascarado, tokens)
                for comment in batch:
                    batch_pause_time += wait_if_paused()

                    if app.cancel_flag.is_set():
                        canceled = True
                        conn.commit()
                        app.log_message("Traducao cancelada pelo usuario.")
                        return

                    if comment in app.translation_cache:
                        translated_map[comment] = app.translation_cache[comment]
                        cache_count += 1
                        processed_comments += 1
                        update_progress()
                    else:
                        cleaned_comment = clean_comment_for_translation(
                            comment,
                            cleanup_rules,
                        )
                        if not cleaned_comment:
                            translated_map[comment] = ""
                            cleaned_empty_count += 1
                            processed_comments += 1
                            update_progress()
                        else:
                            # DEPOIS da limpeza, para que uma regra de limpeza
                            # ainda possa remover uma anotacao inteira se o
                            # usuario quiser; ANTES da API, que e de quem a
                            # mascara protege (garantia X1). As regras
                            # automaticas e a correcao de lances rodam sobre o
                            # texto ainda mascarado — anotacao escondida nao e
                            # reescrita por engano — e a restauracao e o ultimo
                            # passo antes de gravar.
                            masked_comment, annotation_tokens = mask_annotations(
                                cleaned_comment
                            )
                            to_translate.append(
                                (comment, masked_comment, annotation_tokens)
                            )

                # Fase 2: traduzir em lote os comentários restantes
                if to_translate:
                    # O lote foi montado sobre o texto CRU, e o que vai para a
                    # API e o texto limpo e MASCARADO — que pode ser mais longo
                    # (uma regra de limpeza que expande, uma sentinela de mascara
                    # maior que o `[%cal ...]` que ela substitui). Reagrupar aqui,
                    # pelo mesmo algoritmo do `create_comment_batches`, e o que
                    # torna a garantia B1 uma garantia: no caminho comum sai um
                    # grupo so e nada muda; no caso que estourava o limite, o
                    # envio e dividido em vez de chegar a camada de API grande
                    # demais e ser cortado por sentenca no meio de um `|||`.
                    grupos = batch_index_groups([item[1] for item in to_translate])
                    if llm is None or not hasattr(llm, "translate_batch"):
                        grupos = isolate_batch_separator_groups(
                            [item[1] for item in to_translate], grupos
                        )
                    if len(grupos) > 1:
                        app.log_message(
                            f"  - Lote {batch_idx} dividido em {len(grupos)} "
                            f"envios para respeitar o limite de {BATCH_MAX_CHARS} "
                            f"caracteres e preservar separadores literais."
                        )

                    for grupo in grupos:
                        grupo_items = [to_translate[i] for i in grupo]
                        batch_pause_time += wait_if_paused()

                        if app.cancel_flag.is_set():
                            canceled = True
                            conn.commit()
                            app.log_message("Traducao cancelada pelo usuario.")
                            return

                        originals = [item[0] for item in grupo_items]
                        masked_texts = [item[1] for item in grupo_items]
                        joined = join_comments_for_batch(masked_texts)

                        api_started = time.perf_counter()
                        structured_parts = None
                        if llm is not None and hasattr(llm, "translate_batch"):
                            structured_parts = llm.translate_batch(
                                masked_texts, target_language, app.log_message,
                                app.cancel_flag,
                                contexts=[contexto_de(item[0]) for item in grupo_items],
                            )
                            translated_joined = bool(structured_parts and any(structured_parts))
                        else:
                            translated_joined = traduzir(
                                joined, [contexto_de(item[0]) for item in grupo_items]
                            )
                        batch_api_time += time.perf_counter() - api_started
                        batch_api_requests += 1

                        parts = None
                        if structured_parts is not None:
                            parts = structured_parts if len(structured_parts) == len(originals) else None
                        elif translated_joined:
                            parts = split_batch_translation(
                                translated_joined, len(originals)
                            )
                        if parts:
                            # A contagem bateu; a razao de tamanho e a segunda
                            # peneira (ROADMAP 28.12). Uma parte que dobrou ou
                            # sumiu contra o texto enviado e um lote que voltou
                            # com o numero certo de pedacos nos lugares errados
                            # — e desalinhamento (B2), com o mesmo destino da
                            # contagem errada: o modo individual, logo abaixo.
                            deslocada = misaligned_batch_part(parts, masked_texts)
                            if deslocada is not None:
                                app.log_message(
                                    f"  - Aviso: parte {deslocada + 1} do lote "
                                    f"nao tem o tamanho do comentario "
                                    f"correspondente ({len(originals)} "
                                    f"comentarios), traduzindo individualmente."
                                )
                                parts = None

                        if parts:
                            # A API respondeu alinhado: o disjuntor zera aqui.
                            # Desalinhamento e um problema do conteudo, nao da
                            # conexao — mas quem decide se o lote desalinhado
                            # estava vivo e o ramo individual, DEPOIS de tentar
                            # (garantia B4). Zerar antes dele, como era, fazia
                            # um grupo pequeno morto nunca contar.
                            consecutive_failed_batches = 0
                            for (original, masked, tokens), part in zip(
                                grupo_items, parts
                            ):
                                # Regras automaticas, correcao de lances e
                                # normalizacoes de prosa, o portao de ancoras e
                                # a restauracao verificada, nessa ordem, depois
                                # da API e ANTES de gravar: o que vai para o
                                # banco e para o PGN e o mesmo texto (P3, P5,
                                # P7, T6, X1). O que `concluir` recusa conta
                                # como falha e fica no idioma original (T2/T3).
                                resultado = concluir(part, original, masked, tokens)
                                if resultado is None:
                                    failed_count += 1
                                    if on_event is not None:
                                        emit_translation_event(on_event, CommentsFailed(pgn_index, batch_idx, 1, "rejected"))
                                    failed_files.add(pgn_file)
                                    continue
                                translation, corrigidos, consertos = resultado
                                move_fixes += corrigidos
                                prose_fixes += consertos
                                app.translation_cache[original] = translation
                                translated_map[original] = translation
                                save_status = save_translation(
                                    cursor, original, translation, target_language,
                                    source_language, run_id=run_id,
                                )
                                if save_status == "inserted":
                                    translated_count += 1
                                elif save_status == "filled_empty":
                                    filled_empty_count += 1
                        elif not translated_joined:
                            # A CHAMADA falhou (garantia B3). Nao e
                            # desalinhamento: o `translate_text` acabou de gastar
                            # as 3 tentativas dele contra o endpoint e voltou de
                            # maos vazias.
                            #
                            # Reprocessar comentario a comentario aqui era o pior
                            # caminho possivel. Cada um gasta outras 3
                            # tentativas, cada tentativa espera ate os 30 s de
                            # timeout: um lote de 40 comentarios contra um
                            # endpoint que pendura a conexao levava perto de uma
                            # hora para terminar com os 40 contados como falha do
                            # mesmo jeito. E, ate agora, este era o unico caminho
                            # SEM log — o `if translated_joined` deixava a
                            # mensagem de fora justamente quando a causa era a
                            # pior.
                            #
                            # T2/T3 continuam valendo: os comentarios ficam no
                            # idioma original e sao contados e informados.
                            failed_count += len(grupo_items)
                            if on_event is not None:
                                emit_translation_event(on_event, CommentsFailed(pgn_index, batch_idx, len(grupo_items), "provider_no_response"))
                            failed_files.add(pgn_file)
                            consecutive_failed_batches += 1
                            app.log_message(
                                f"  - [FALHA] A API nao respondeu para o lote "
                                f"({len(originals)} comentarios). Eles ficam no "
                                f"idioma original."
                            )
                            if consecutive_failed_batches >= MAX_CONSECUTIVE_FAILED_BATCHES:
                                # Disjuntor: se N lotes seguidos falharam
                                # inteiros, o problema nao e um comentario, e a
                                # conexao ou o endpoint. Insistir so arrasta a
                                # execucao por horas para terminar com tudo
                                # falhando igual.
                                app.log_message(
                                    f"[ABORTADO] {consecutive_failed_batches} lotes "
                                    f"seguidos sem resposta da API. Verifique a "
                                    f"conexao e reprocesse depois."
                                )
                                aborted_by_api = True
                                conn.commit()
                                break
                        else:
                            # Desalinhamento: a resposta VEIO, mas nao deu para
                            # separar de volta. Aqui o fallback individual e a
                            # resposta certa — e a garantia B2.
                            app.log_message(
                                f"  - Aviso: divisao do lote falhou "
                                f"({len(originals)} comentarios), traduzindo individualmente."
                            )
                            # Garantia B4: o disjuntor (B3) alcanca este ramo. Sem isto, a
                            # rede caindo DEPOIS de um desalinhamento custava 3 tentativas
                            # x 30 s por comentario, para o lote inteiro, sem que nada
                            # abortasse — o unico caminho fora do alcance do disjuntor
                            # (ROADMAP 28.1). Tres seguidos sem resposta valem tres lotes
                            # mortos; um grupo em que algum respondeu zera o contador.
                            sem_resposta_seguidas = 0
                            respondidos = 0
                            for posicao, (original, masked, tokens) in enumerate(grupo_items):
                                if app.cancel_flag.is_set():
                                    canceled = True
                                    conn.commit()
                                    app.log_message("Traducao cancelada pelo usuario.")
                                    return
                                api_started = time.perf_counter()
                                translated = traduzir(masked, [contexto_de(original)])
                                batch_api_time += time.perf_counter() - api_started
                                batch_api_requests += 1
                                if translated:
                                    respondidos += 1
                                    sem_resposta_seguidas = 0
                                    # As mesmas etapas do caminho do lote, e
                                    # nao por zelo: uma verificacao que so
                                    # existisse num dos dois daria uma execucao
                                    # cujo resultado depende de a rede ter
                                    # respondido alinhada — a licao da secao
                                    # 10.4 do ROADMAP.
                                    resultado = concluir(translated, original, masked, tokens)
                                    if resultado is None:
                                        failed_count += 1
                                        if on_event is not None:
                                            emit_translation_event(on_event, CommentsFailed(pgn_index, batch_idx, 1, "rejected"))
                                        failed_files.add(pgn_file)
                                        wait_seconds = pacer.next_delay()
                                        time.sleep(wait_seconds)
                                        batch_wait_time += wait_seconds
                                        continue
                                    translation, corrigidos, consertos = resultado
                                    move_fixes += corrigidos
                                    prose_fixes += consertos
                                    app.translation_cache[original] = translation
                                    translated_map[original] = translation
                                    save_status = save_translation(
                                        cursor, original, translation, target_language,
                                        source_language, run_id=run_id,
                                    )
                                    # Comita AQUI, e nao no fim do lote
                                    # (garantia C3). O primeiro INSERT abre a
                                    # transacao de escrita; deixar para comitar
                                    # depois do laco a manteria aberta
                                    # atravessando todas as chamadas de rede
                                    # restantes — num lote de 40 comentarios a
                                    # ~1 s por requisicao sao 40 s de lock
                                    # retido, mais que o `busy_timeout` do
                                    # editor. O caminho do lote alinhado nao
                                    # precisa disso: la as gravacoes acontecem
                                    # todas depois da unica chamada de API.
                                    conn.commit()
                                    if save_status == "inserted":
                                        translated_count += 1
                                    elif save_status == "filled_empty":
                                        filled_empty_count += 1
                                else:
                                    # Garantia T2/T3: o comentario fica no
                                    # idioma original no arquivo de saida, mas
                                    # isso precisa ser contado e informado ao
                                    # usuario.
                                    failed_count += 1
                                    if on_event is not None:
                                        emit_translation_event(on_event, CommentsFailed(pgn_index, batch_idx, 1, "provider_no_response"))
                                    failed_files.add(pgn_file)
                                    app.log_message(
                                        f"  - [FALHA] Nao foi possivel traduzir: "
                                        f"\"{original[:60]}\""
                                    )
                                    sem_resposta_seguidas += 1
                                    limite = MAX_CONSECUTIVE_FAILED_BATCHES
                                    if sem_resposta_seguidas >= limite:
                                        # Os que nao foram tentados continuam no
                                        # idioma original E sao contados (T2/T3):
                                        # abortar nao e esquecer.
                                        restantes = len(grupo_items) - posicao - 1
                                        failed_count += restantes
                                        if on_event is not None and restantes:
                                            emit_translation_event(on_event, CommentsFailed(pgn_index, batch_idx, restantes, "not_attempted"))
                                        app.log_message(
                                            f"[ABORTADO] {sem_resposta_seguidas} "
                                            f"comentarios seguidos sem resposta da API "
                                            f"no modo individual; {restantes} restantes "
                                            f"do lote ficam no idioma original. "
                                            f"Verifique a conexao e reprocesse depois."
                                        )
                                        aborted_by_api = True
                                        conn.commit()
                                        break
                                wait_seconds = pacer.next_delay()
                                time.sleep(wait_seconds)
                                batch_wait_time += wait_seconds
                            if aborted_by_api:
                                break
                            if respondidos:
                                consecutive_failed_batches = 0
                            else:
                                # Um grupo pequeno (1 ou 2) que nao respondeu a
                                # nada nao chega ao limite acima, mas e um lote
                                # morto como os outros.
                                consecutive_failed_batches += 1
                                limite = MAX_CONSECUTIVE_FAILED_BATCHES
                                if consecutive_failed_batches >= limite:
                                    app.log_message(
                                        f"[ABORTADO] {consecutive_failed_batches} lotes "
                                        f"seguidos sem resposta da API. Verifique a "
                                        f"conexao e reprocesse depois."
                                    )
                                    aborted_by_api = True
                                    conn.commit()
                                    break

                        wait_seconds = pacer.next_delay()
                        time.sleep(wait_seconds)
                        batch_wait_time += wait_seconds

                        processed_comments += len(grupo_items)
                        update_progress()

                    if aborted_by_api:
                        # O `break` do disjuntor saiu do laco dos envios; este
                        # tira a execucao do laco dos lotes, como antes de o
                        # reagrupamento existir.
                        break

                conn.commit()
                batch_total_time = time.perf_counter() - batch_started
                batch_local_time = max(
                    0.0,
                    batch_total_time - batch_api_time - batch_wait_time - batch_pause_time,
                )
                batch_new = translated_count - start_translated_count
                batch_filled = filled_empty_count - start_filled_empty_count
                batch_cache = cache_count - start_cache_count
                batch_cleaned = cleaned_empty_count - start_cleaned_empty_count
                average_api_time = (
                    batch_api_time / batch_api_requests
                    if batch_api_requests
                    else 0.0
                )
                app.log_message(
                    f"  - Lote {batch_idx}/{len(batches)} concluido. "
                    f"Novas: {translated_count} (+{batch_new}) | "
                    f"Preenchidas: {filled_empty_count} (+{batch_filled}) | "
                    f"Cache: {cache_count} (+{batch_cache}) | "
                    f"Limpeza: {cleaned_empty_count} (+{batch_cleaned})"
                )
                app.log_message(
                    f"    Tempos do lote: total {batch_total_time:.1f}s | "
                    f"API {batch_api_time:.1f}s ({batch_api_requests} req, "
                    f"media {average_api_time:.1f}s) | "
                    f"espera {batch_wait_time:.1f}s | "
                    f"pausa {batch_pause_time:.1f}s | "
                    f"local {batch_local_time:.1f}s"
                )

            # A vez do arquivo: aqui — e so aqui — ele vive inteiro na memoria,
            # com as posicoes e o contexto de leitura (ROADMAP 20.4). Uma leitura
            # so: o conteudo segue para a geracao, que o recebe pronto em vez de
            # reler o arquivo e redetectar a codificacao (ROADMAP 20.2).
            #
            # Depois do laco dos lotes, e nao antes: entre a extracao e a gravacao
            # esta a fase da API, e o que nao precisa atravessa-la nao atravessa.
            try:
                content, encoding = read_pgn_text(pgn_file)
                current_sha256 = source_sha256(pgn_file, app.cancel_flag.is_set)
                input_sha256 = fingerprints_por_arquivo[pgn_file]
                if current_sha256 != input_sha256:
                    raise OSError("O arquivo de origem foi alterado durante a tradução")
                # `known_texts`: os textos que a primeira passada ja tem na mao
                # voltam como os MESMOS objetos, e nao como copias de igual
                # conteudo. Sem isso, ler o arquivo duas vezes faria o texto do
                # livro viver duas vezes justamente no momento da gravacao, que e
                # onde o pico da execucao acontece (ROADMAP 20.4).
                info = extract_comments_from_content(
                    content,
                    count_semicolons=False,
                    known_texts={texto: texto for texto in comments},
                )
            except _PublicationCanceled:
                canceled = True
                app.log_message("  - Verificacao do arquivo de origem cancelada.")
                break
            except Exception as exc:
                # A primeira passada leu este arquivo; se agora nao da, algo mudou
                # no disco no meio da execucao. Um arquivo ilegivel nao derruba o
                # acervo — e o mesmo criterio do normalizador. As traducoes dele ja
                # estao no banco; o que se perde e o PGN de saida e as posicoes.
                app.log_message(
                    f"  - [ERRO] Nao foi possivel reler "
                    f"{os.path.basename(pgn_file)}: {exc}"
                )
                delivery_failed_count += 1
                failed_files.add(pgn_file)
                if aborted_by_api:
                    break
                continue

            positions = info["positions"]

            # ANTES do `break` do disjuntor de proposito: as traducoes que este
            # arquivo conseguiu ja estao no banco, e registrar de onde elas vieram
            # e o unico momento em que o programa tem essa informacao na mao. Uma
            # execucao interrompida grava as posicoes que conseguiu; a proxima
            # encontra o resto no cache e completa (ROADMAP 18).
            posicoes = info.get("occurrences") or []
            if posicoes:
                # A posicao de cada comentario (O5, ROADMAP 28.8), AQUI e nao
                # na primeira passada: e a vez do arquivo, o texto ja esta na
                # mao e a gravacao das ocorrencias e logo abaixo — a FEN e uma
                # coluna delas. Cancelavel entre partidas; ~2 s por 800 KB.
                fens = None
                if calcular_fen:
                    inicio_fen = time.perf_counter()
                    fens = compute_comment_fens(
                        content, posicoes, should_cancel=app.cancel_flag.is_set
                    )
                    com_fen = sum(1 for fen in fens if fen)
                    app.log_message(
                        f"  - Posicoes (FEN) calculadas: {com_fen}/{len(posicoes)} "
                        f"em {time.perf_counter() - inicio_fen:.1f} s"
                    )
                ids_por_texto = resolve_comment_ids(
                    cursor,
                    target_language,
                    [texto for _i, _p, _l, texto in posicoes],
                    source_language,
                )
                gravadas, sem_linha = record_occurrences(
                    cursor, pgn_file, posicoes, ids_por_texto, fens=fens
                )
                conn.commit()
                if gravadas:
                    arquivos_revisaveis.append(os.path.abspath(pgn_file))
                sufixo = (
                    f" ({sem_linha} sem traducao no banco)" if sem_linha else ""
                )
                app.log_message(
                    f"  - Posicoes registradas: {gravadas}/{len(posicoes)}{sufixo}"
                )

            if aborted_by_api:
                # Nao gera o PGN deste arquivo: com a API fora, ele sairia quase
                # todo no idioma original e pareceria pronto. O que ja foi
                # traduzido esta gravado no banco (mesma logica de C2), entao
                # reprocessar depois so paga o que falta.
                break

            if translated_map:
                def generate_bundle_output(output_pgn):
                    return generate_translated_pgn(
                        pgn_file,
                        output_pgn,
                        translated_map,
                        positions,
                        app.log_message,
                        use_bom=use_bom,
                        wrap_columns=wrap_columns,
                        content=content,
                        encoding=encoding,
                        cancel_flag=app.cancel_flag,
                    )

                bundle = publish_translation_bundle(
                    pgn_file,
                    target_language,
                    app_paths.translations_dir(),
                    generate_bundle_output,
                    is_canceled=app.cancel_flag.is_set,
                    expected_source_sha256=input_sha256,
                    source_language=source_language,
                    provider=provider_name,
                    failed_comments=failed_count - file_failed_start,
                    **({"on_event": on_event} if on_event is not None else {}),
                )
                if bundle.status == "canceled":
                    canceled = True
                    app.log_message("Traducao cancelada durante a geracao do arquivo final.")
                    return
                if bundle.status == "published":
                    output_pgn = bundle.translated_path
                    generated_files += 1
                    arquivos_gerados.append(os.path.abspath(output_pgn))
                    app.log_message(f"  - Arquivo traduzido gerado: {output_pgn}")
                    try:
                        register_link(conn, bundle.bundle_id, os.path.abspath(pgn_file), source_language, target_language)
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        app.log_message("[AVISO] Pacote publicado, mas não foi possível vinculá-lo à revisão no banco.")
                else:
                    delivery_failed_count += 1
                    failed_files.add(pgn_file)
                    detalhe = f": {bundle.error}" if bundle.error else ""
                    app.log_message(
                        f"  - [FALHA DE ENTREGA] Nao foi possivel publicar o "
                        f"pacote de {os.path.basename(pgn_file)}{detalhe}"
                    )

        conn.commit()

        if aborted_by_api:
            app.log_message("====== TRADUCAO INTERROMPIDA: API SEM RESPOSTA ======")
        elif failed_count or delivery_failed_count:
            app.log_message("====== TRADUCAO FINALIZADA COM FALHAS ======")
        else:
            app.log_message("====== TRADUCAO FINALIZADA ======")
        app.log_message(f"Total de comentarios: {total_comments}")
        if repetidos:
            app.log_message(
                f"Comentarios repetidos no proprio arquivo (nao reenviados): "
                f"{repetidos}"
            )
        app.log_message(f"Comentarios novos traduzidos nesta execucao: {translated_count}")
        app.log_message(f"Traducoes vazias preenchidas: {filled_empty_count}")
        app.log_message(f"Comentarios removidos por limpeza: {cleaned_empty_count}")
        app.log_message(f"Traducoes reutilizadas do cache: {cache_count}")
        app.log_message(f"Comentarios que falharam: {failed_count}")
        app.log_message(f"Falhas de entrega: {delivery_failed_count}")
        app.log_message(f"Arquivos PGN traduzidos gerados: {generated_files}")
        if provider == TRANSLATION_PROVIDER_GOOGLE_CLOUD and llm is not None:
            app.log_message(llm.usage_summary())
        if llm is not None and getattr(getattr(llm, "spec", None), "kind", "") == "cli":
            app.log_message(
                f"{llm.spec.label} ({llm.model or llm.command}): {llm.usage.requests} "
                f"chamada(s) ao programa, {llm.usage.failures} falha(s)."
            )
        elif llm is not None and getattr(getattr(llm, "spec", None), "kind", "") == "local_http":
            # Tokens contados pelo servidor, sem dolares: o modelo e local.
            app.log_message(f"{llm.spec.label} ({llm.model}): {llm.usage.summary()}")
        elif llm is not None and provider not in (TRANSLATION_PROVIDER_LIBRE, TRANSLATION_PROVIDER_GOOGLE_CLOUD):
            # O que o modelo custou, em tokens e em dolares — estimado antes,
            # real agora: a fatura e do provedor, mas o numero que a explica
            # fica no log da execucao (ROADMAP 28.7).
            app.log_message(f"{llm.spec.label} ({llm.model}): {llm.usage.summary()}")
            app.log_message(describe_outcome(llm.model, custo_estimado, llm.usage))
        if anchors_resent or anchors_rejected:
            # O portao de ancoras (T6) so tem o que dizer com modelo de
            # linguagem, e so quando agiu: um "0" fixo faria o usuario procurar
            # o que nao houve.
            app.log_message(
                f"Lances reescritos pelo modelo: {anchors_resent} comentario(s) "
                f"reenviado(s) sozinho(s), {anchors_rejected} recusado(s) e "
                f"deixado(s) no idioma original"
            )
        if corrige_lances:
            app.log_message(f"Lances com a letra da peca corrigida: {move_fixes}")
        if names_resent:
            # Nomes de jogador que a maquina engoliu junto com o sentinela e
            # que voltaram sem mascara numa segunda requisicao (X4). So quando
            # houve — e o numero que diz se a mascara esta custando caro.
            app.log_message(
                f"Comentarios reenviados sem a mascara de nomes: {names_resent}"
            )
        if prose_fixes:
            # So quando houve: parte dos consertos e de um par de idiomas, e um
            # "0" fixo faria quem traduz para o italiano procurar o que nao ha.
            app.log_message(
                f"Consertos de prosa (espaco do lance, hifen peca-casa, U+200B, "
                f"preposicao final): {prose_fixes}"
            )
        if total_semicolon:
            # So quando existe (garantia X3): um "0 ignorados" fixo faria o
            # usuario procurar um problema que nao ha — o mesmo criterio da
            # linha de lances acima.
            app.log_message(
                f"Comentarios ';' ignorados (nao suportado): {total_semicolon}"
            )
        app.log_message(f"Banco de dados: {app.output_db}")

        if failed_count:
            if generated_files:
                # So faz sentido mandar reprocessar o que foi gerado quando algo
                # foi gerado. Com a API fora, ou com todos os comentarios de um
                # arquivo falhando, nao ha arquivo de saida nenhum — e a
                # instrucao antiga mandava reprocessar um arquivo inexistente.
                onde = "Reprocesse os arquivos gerados para completar a traducao."
            else:
                onde = (
                    "Nenhum arquivo de saida foi gerado; reprocesse os arquivos "
                    "de origem quando a traducao voltar a funcionar."
                )
            app.log_message(
                f"ATENCAO: {failed_count} comentario(s) permaneceram no idioma "
                f"original em {len(failed_files)} arquivo(s). {onde}"
            )
            for failed_file in sorted(failed_files):
                app.log_message(f"  - {os.path.basename(failed_file)}")

        # Registra (ou apaga) a lista para o "Reprocessar falhas" (ROADMAP 7.3).
        # A condicao de cancelamento vive dentro de `registrar_falhas`, porque
        # agora ha duas chamadas — esta e a do tratador de excecao — e a regra
        # precisa valer para as duas.
        registrar_falhas()

        # Chegou ao fim sem cancelamento e sem excecao: a barra pode ir a 100%.
        # Com o disjuntor a execucao passa por aqui tambem (`aborted_by_api`), e
        # ai o `finally` a devolve ao repouso — nada foi concluido.
        completed = not aborted_by_api and not delivery_failed_count

        # O que a janela principal precisa para "Revisar as pendentes desta
        # execucao" e "Abrir pasta" (ROADMAP 28.10): os arquivos com posicoes
        # gravadas — os unicos que o filtro do editor conhece — e os gerados.
        # Registrado mesmo interrompida pelo disjuntor ou com falhas: o que foi
        # traduzido esta no banco e e exatamente o que ha para revisar. So o
        # cancelamento nao chega aqui (`return` no laco), e ai a ultima execucao
        # completa continua valendo.
        if arquivos_revisaveis:
            app.last_run = {
                "files": list(arquivos_revisaveis),
                "generated": list(arquivos_gerados),
                "target_language": target_language,
                "completed": completed,
            }

        if not canceled:
            # A linha dos lances so aparece quando houve o que corrigir: uma
            # execucao entre idiomas que compartilham as letras (es -> pt) nunca
            # corrige nada, e um "Lances corrigidos: 0" fixo so faria o usuario
            # procurar um problema que nao existe.
            linha_lances = f"\nLances corrigidos: {move_fixes}" if move_fixes else ""
            linha_semicolon = (
                f"\nComentarios ';' ignorados: {total_semicolon}"
                if total_semicolon
                else ""
            )
            # Mesmo criterio das duas linhas acima: aparece quando ha o que
            # dizer. Sem ela, "Total de comentarios: 1.000" com "Reutilizados do
            # cache: 300" e "Novas: 400" nao fecha a conta, e o usuario fica
            # procurando os 300 que sumiram (eles sao repeticoes).
            linha_repetidos = (
                f"\nRepetidos no proprio arquivo: {repetidos}" if repetidos else ""
            )
            resumo = (
                f"Total de comentarios: {total_comments}{linha_repetidos}\n"
                f"Novas traducoes: {translated_count}\n"
                f"Vazias preenchidas: {filled_empty_count}\n"
                f"Removidos por limpeza: {cleaned_empty_count}\n"
                f"Reutilizados do cache: {cache_count}\n"
                f"Falharam: {failed_count}\n"
                f"Falhas de entrega: {delivery_failed_count}\n"
                f"Arquivos gerados: {generated_files}{linha_lances}{linha_semicolon}"
            )

            if aborted_by_api:
                app.root.after(
                    0,
                    lambda texto=resumo, n=MAX_CONSECUTIVE_FAILED_BATCHES: (
                        messagebox.showwarning(
                            "Interrompido: API sem resposta",
                            f"A traducao foi interrompida depois de {n} lotes "
                            f"seguidos sem resposta da API.\n\n"
                            f"O que ja havia sido traduzido esta gravado no "
                            f"banco. Verifique a conexao e execute de novo — "
                            f"so o que falta sera traduzido.\n\n{texto}"
                        )
                    )
                )
            elif failed_count or delivery_failed_count:
                app.root.after(
                    0,
                    lambda texto=resumo, n=failed_count, entregas=delivery_failed_count,
                    arquivos=len(failed_files): (
                        messagebox.showwarning(
                            "Concluido com falhas",
                            f"Traducao finalizada com {n} comentario(s) sem "
                            f"traducao e {entregas} falha(s) de entrega em "
                            f"{arquivos} arquivo(s).\n\n{texto}"
                        )
                    )
                )
            else:
                app.root.after(
                    0,
                    lambda texto=resumo: messagebox.showinfo(
                        "Concluido",
                        f"Traducao finalizada!\n\n{texto}"
                    )
                )

    except Exception as e:
        crashed = True
        app.log_message(f"[ERRO GERAL] {e}")
        # O traceback vai para o log, como o relator de callbacks do Tk ja faz
        # (`window_utils`): so `str(e)` de um `IndexError` no meio de um livro
        # nao diz em qual das etapas ele nasceu, e o log e o unico artefato que
        # sobra depois (ROADMAP 28.1).
        app.log_message(traceback.format_exc().rstrip())
        # A lista de falhas desta execucao, ANTES de a excecao levar tudo. O que
        # existia antes deste registro era pior do que nao ter lista: a da
        # execucao anterior continuava valendo, e "Reprocessar Falhas" reprocessava
        # com confianca os arquivos de uma execucao que nao era esta (garantia T4).
        registrar_falhas()
        app.root.after(
            0,
            lambda err=str(e): messagebox.showerror(
                "Erro",
                f"Ocorreu um erro durante o processamento:\n{err}"
            )
        )

    finally:
        if provider in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP):
            metrics = pacer.metrics
            app.log_message(
                f"Métricas Google: {metrics.attempts} tentativa(s) HTTP; "
                f"{metrics.characters} caracteres nas tentativas; "
                f"403: {metrics.forbidden}; 429: {metrics.rate_limited}; "
                f"consulta e espera compartilhada: {metrics.shared_wait_seconds:.1f} s "
                f"(cota: {metrics.quota_wait_seconds:.1f} s; "
                f"cooldown: {metrics.cooldown_wait_seconds:.1f} s; "
                f"ambos: {metrics.overlap_wait_seconds:.1f} s)."
            )
        if conn is not None:
            try:
                conn.close()
            except Exception as e:
                app.log_message(f"[ERRO] Falha ao fechar banco de dados: {e}")
        http_session.close()

        # A linha da execucao fecha com conexao PROPRIA (garantia Z5): a do
        # pipeline acabou de ser fechada acima, e pode ter morrido junto com a
        # excecao que trouxe a execucao ate aqui — uma transacao aberta numa
        # conexao quebrada e o pior lugar para gravar o desfecho. Cinco
        # desfechos, e a ordem importa: a excecao vence tudo; o cancelamento
        # vence o disjuntor (um "Cancelar" depois do aborto continua sendo a
        # decisao do usuario); com falhas e "falhou", sem falhas "concluiu".
        if run_id is not None:
            if crashed:
                desfecho = RUN_CRASHED
            elif canceled:
                desfecho = RUN_CANCELED
            elif aborted_by_api:
                desfecho = RUN_ABORTED
            elif failed_count or delivery_failed_count:
                desfecho = RUN_FAILED
            else:
                desfecho = RUN_COMPLETED
            registro_gravado = False
            try:
                registro = initialize_database(app.output_db)
                try:
                    linhas_atualizadas = finish_translation_run(
                        registro.cursor(), run_id, desfecho, translated_count,
                        failed_count + delivery_failed_count
                    )
                    registro.commit()
                    registro_gravado = linhas_atualizadas == 1
                finally:
                    registro.close()
            except Exception as exc:  # pragma: no cover - defensivo
                # Registrar e conveniencia: uma execucao concluida nao vira erro
                # porque o desfecho dela nao coube no banco. A proxima execucao
                # a marca `crashed`, que e o que ela parece de fora.
                app.log_message(f"[AVISO] Nao foi possivel registrar o fim da execucao: {exc}")

            if on_event is not None:
                emit_translation_event(on_event, RunFinished(desfecho, translated_count, failed_count,
                                                            delivery_failed_count, registro_gravado))

        # A barra termina num estado que significa algo: cheia quando a execucao
        # concluiu, vazia quando nao — cancelada, interrompida pelo disjuntor ou
        # morta por excecao. Congelada no meio ela dizia "estou trabalhando" para
        # sempre, e era o unico sinal na tela que continuava mentindo depois do
        # dialogo de aviso.
        app.root.after(0, lambda v=1.0 if completed else 0.0: app.progress.set(v))
        set_progress_text(app, "Concluída" if completed else "")

        app.is_processing = False
        app.pause_flag.clear()
        app.cancel_flag.clear()
        app.root.after(0, app._reset_buttons)
