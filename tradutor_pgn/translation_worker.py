import os
import threading
import time
import traceback
from collections import namedtuple
from dataclasses import dataclass, field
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


class _RunCanceled(Exception):
    """O usuario cancelou entre lotes, comentarios, envios ou na publicacao.

    A execucao para ali mesmo, sem resumo nem dialogo; quem levanta ja marcou
    `canceled` e escreveu a linha do log, e o `finally` de `run_translation` fecha o resto.
    """


@dataclass
class _FileWork:
    """O arquivo da vez: de onde ele vem, o que tem e o que ja foi traduzido."""

    index: int
    path: str
    comments: list
    failed_start: int
    translated_map: dict = field(default_factory=dict)


@dataclass
class _BatchWork:
    """O lote da vez: a posicao, os tempos da linha "Tempos do lote" e os
    contadores do comeco dele, para a linha "Lote N/M concluido"."""

    index: int
    count: int
    started: float
    pause_time: float
    start_translated: int
    start_filled_empty: int
    start_cache: int
    start_cleaned_empty: int
    api_time: float = 0.0
    wait_time: float = 0.0
    api_requests: int = 0


class _TranslationRun:
    """Uma execucao de `run_translation`: o estado da rodada e uma fase por metodo.

    O app, o banco, o motor, os contadores e as flags sao da execucao inteira;
    as fases — preparar a entrada, primeira passada, lotes, posicoes, pacote,
    resumo — leem e escrevem neles. O `try` continua em `run_translation`, e o
    traceback do `[ERRO GERAL]` comeca nela: o cancelamento no meio dos lotes
    chega como `_RunCanceled`, uma excecao geral vira o `[ERRO GERAL]`, e o
    `finally` deixa a barra, o banco e os botoes num estado definido em
    qualquer caso.
    """

    def __init__(
        self, app, source_path, target_language, process_subdirs, only_files,
        source_language, provider, approved_libre_url, on_event,
    ):
        self.app = app
        self.source_path = source_path
        self.target_language = target_language
        self.process_subdirs = process_subdirs
        self.only_files = only_files
        self.source_language = source_language or SOURCE_LANGUAGE_UNKNOWN
        self.provider = provider
        self.approved_libre_url = approved_libre_url
        self.on_event = on_event
        self.conn = None
        self.cursor = None
        self.canceled = False
        # A barra de progresso precisa terminar num estado DEFINIDO, e quem decide
        # qual e este par. Interrompida pelo disjuntor — ou por uma excecao geral — ela
        # congelava no valor em que estava: 43% para sempre, sem nada na tela
        # distinguindo "ainda trabalhando" de "acabou mal". Ver `_finish`.
        self.completed = False
        # Existem desde o comeco de proposito: uma excecao geral no meio da
        # execucao chegava ao tratador sem que eles existissem, e a lista de falhas
        # desta execucao era perdida — a lista da execucao ANTERIOR continuava
        # valendo, e "Reprocessar Falhas" reprocessava os arquivos errados (T4).
        self.failed_count = 0
        self.delivery_failed_count = 0
        self.failed_files = set()
        self.failures_recorded = False
        # O registro da execucao (garantia Z5, ROADMAP 28.6). Pelo mesmo motivo
        # dos contadores de falha: o `finally` fecha a linha com o desfecho, e
        # precisa dos numeros mesmo quando a excecao veio antes de o laco
        # comecar. `run_id` fica `None` ate a primeira passada dizer QUAIS
        # arquivos a execucao tem — sao eles que "reverter" usa para nao apagar
        # uma linha que outro livro reaproveitou.
        self.run_id = None
        self.translated_count = 0
        # A estimativa de custo (ROADMAP 28.7) so existe com modelo de linguagem;
        # o resumo do fim a compara com o real.
        self.custo_estimado = None
        self.aborted_by_api = False
        self.crashed = False
        self.http_session = requests.Session()
        # Um por execucao: o ritmo aprendido com os 429 vale para o resto da
        # traducao, e nao so para o lote em que a reclamacao apareceu (ROADMAP 7.2).
        self.pacer = RequestPacer(
            shared_cooldown=GoogleCooldown(app_paths.data_path("google-cooldown.db")),
            **({"on_event": on_event, "provider": provider}
               if on_event is not None and provider in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP) else {}),
        )
        self.llm = None
        self.deep_translator = None
        self.processed_comments = 0
        self.move_fixes = 0
        self.prose_fixes = 0
        self.names_resent = 0
        self.anchors_resent = 0
        self.anchors_rejected = 0
        self.filled_empty_count = 0
        self.cache_count = 0
        self.cleaned_empty_count = 0
        self.generated_files = 0
        self.consecutive_failed_batches = 0

    # -- a execucao ----------------------------------------------------------

    def _execute(self):
        if not provider_enabled(self.provider):
            self._abort_setup("[ERRO] Motor desabilitado nesta distribuição; tradução não iniciada.")
            return
        self._open_database()
        self._load_rules()
        if not self._prepare_engine():
            return
        self.provider_name = self._engine_label()
        if not self._collect_files():
            return
        self._read_output_options()
        self._read_board_option()
        if not self._run_first_pass() or not self._announce_comments():
            return
        self._adopt_and_load_cache()
        self._estimate_google()
        self._estimate_google_cloud()
        if not self._confirm_cost():
            return
        self._announce_move_fix()
        self._open_run()
        self._translate_files()
        self._close_normally()

    def _abort_setup(self, message):
        """O motor nao sobe: a execucao nem comeca, e conta como abortada."""
        self.app.log_message(message)
        self.aborted_by_api = True
        return False

    def _stop_canceled(self, message, commit=False):
        self.canceled = True
        if commit:
            self.conn.commit()
        self.app.log_message(message)
        raise _RunCanceled()

    def _stop_if_canceled(self, commit):
        if self.app.cancel_flag.is_set():
            self._stop_canceled("Traducao cancelada pelo usuario.", commit=commit)

    def _emit(self, event):
        if self.on_event is not None:
            emit_translation_event(self.on_event, event)

    def _record_failures(self):
        """Grava (ou apaga) a lista para o "Reprocessar falhas" (garantia T4).

        Uma execucao CANCELADA nao registra: os arquivos ainda nao visitados nao
        foram avaliados, e gravar essa lista parcial por cima da anterior
        perderia o que ela ja sabia. Uma execucao que morreu de excecao esta na
        situacao oposta — a lista anterior fala de outra execucao, e mante-la e
        que seria mentir sobre o que ficou devendo.

        Uma vez so: o caminho normal chama no fim, e o tratador de excecao chama
        se o normal nao chegou la.
        """
        if self.canceled or self.failures_recorded:
            return
        self.failures_recorded = True
        try:
            save_failed_run(
                build_failed_run_record(
                    self.target_language,
                    self.failed_files,
                    self.failed_count,
                    when=datetime.now().isoformat(timespec="seconds"),
                    source_language=self.source_language,
                    delivery_failed_count=self.delivery_failed_count,
                )
            )
        except Exception as exc:  # pragma: no cover - defensivo
            # Anotar a lista e conveniencia; falhar aqui nao pode transformar
            # uma traducao concluida em erro.
            self.app.log_message(f"[AVISO] Nao foi possivel anotar as falhas: {exc}")

    # -- preparar a entrada --------------------------------------------------

    def _open_database(self):
        origem_dita = self.source_language or "detectar automaticamente"
        self.app.log_message(
            f"Iniciando traducao de {origem_dita} para o idioma: {self.target_language}"
        )
        self.app.log_message(f"Banco de dados: {self.app.output_db}")

        self.conn = initialize_database(self.app.output_db)
        self.cursor = self.conn.cursor()
        # O cache e carregado depois da extracao, quando ja se sabe QUAIS
        # comentarios esta execucao vai consultar (ROADMAP 2.9).
        self.app.translation_cache = {}

    def _load_rules(self):
        # O par de idiomas decide QUAIS regras existem nesta execucao (garantia
        # S11). Uma regra escopada para o portugues nao alcanca uma traducao para
        # o italiano — e era esse o defeito: `('movimento', 'lance')` corrompia
        # `il movimento` porque o glossario nao sabia para que lingua traduzia.
        self.cleanup_rules = load_cleanup_substitutions(
            source_language=self.source_language, target_language=self.target_language
        )
        if self.cleanup_rules:
            self.app.log_message(f"Regras de limpeza carregadas: {len(self.cleanup_rules)}")
        self.automatic_rules = load_automatic_substitutions(
            source_language=self.source_language, target_language=self.target_language
        )
        if self.automatic_rules:
            self.app.log_message(f"Regras automaticas carregadas: {len(self.automatic_rules)}")

    def _prepare_engine(self):
        """O motor. Sem chave ou sem SDK a execucao nem comeca — o dialogo ja
        recusou antes (M1) —, mas a guarda fica: uma chave apagada entre o
        dialogo e este ponto nao pode virar uma execucao no Google sem aviso."""
        if self.provider == GOOGLE_PROVIDER:
            return True
        preparar = {
            TRANSLATION_PROVIDER_DEEP: self._prepare_deep,
            TRANSLATION_PROVIDER_LIBRE: self._prepare_libre,
            TRANSLATION_PROVIDER_GOOGLE_CLOUD: self._prepare_google_cloud,
        }.get(self.provider, self._prepare_model)
        return preparar()

    def _prepare_deep(self):
        try:
            self.deep_translator = DeepTranslatorAdapter(self.source_language, self.target_language)
        except Exception as exc:
            return self._abort_setup(f"[ERRO] deep-translator indisponivel ({type(exc).__name__}).")
        return True

    def _prepare_libre(self):
        config = load_settings().get("libretranslate", {})
        if not isinstance(config, dict):
            config = {}
        try:
            self.llm = LibreTranslator(
                self.approved_libre_url if self.approved_libre_url is not None else config.get("url", DEFAULT_URL),
                api_keys.load_api_key("libretranslate", "LIBRETRANSLATE_API_KEY"),
                self.source_language, self.target_language,
            )
        except (ValueError, TypeError):
            return self._abort_setup("[ERRO] Endereço LibreTranslate inválido. Confira Configurações.")
        self.app.log_message(self.llm.describe())
        return True

    def _prepare_google_cloud(self):
        # RG-001: a API oficial, com a chave do usuario. Sem chave, a
        # execucao nao comeca — e nunca cai no gtx em silencio.
        try:
            self.llm = GoogleCloudTranslator(
                api_keys.load_api_key(TRANSLATION_PROVIDER_GOOGLE_CLOUD, GOOGLE_CLOUD_ENV_VAR),
                self.source_language, self.target_language,
            )
        except ValueError:
            return self._abort_setup("[ERRO] Sem chave do Google Cloud Translation. Confira Configurações.")
        self.app.log_message(self.llm.describe())
        return True

    def _prepare_model(self):
        modelos = read_llm_settings(load_settings())
        try:
            self.llm = build_translator(
                self.provider,
                modelos.get(model_setting_key(self.provider), ""),
                self.source_language,
                self.target_language,
                self.automatic_rules,
                load_interactive_substitutions(
                    source_language=self.source_language, target_language=self.target_language
                ),
            )
        except (ValueError, LookupError, ImportError) as exc:
            return self._abort_setup(f"[ERRO] Motor {self.provider!r} indisponivel: {exc}")
        self.app.log_message(self.llm.describe())
        return True

    def _engine_label(self):
        if self.llm is not None:
            return self.llm.run_label
        if self.deep_translator is not None:
            return "google-deep-translator"
        return TRANSLATION_PROVIDER

    def _is_structured(self):
        return self.llm is not None and hasattr(self.llm, "translate_batch")

    def _is_local_model(self):
        return self.llm is not None and getattr(getattr(self.llm, "spec", None), "is_local", False)

    def _is_priced_model(self):
        """Um modelo de linguagem cobrado por token: nem IA local, nem os dois
        tradutores que so recebem a costura de lote (Libre e Google Cloud)."""
        return (
            self.llm is not None
            and not self._is_local_model()
            and self.provider not in (TRANSLATION_PROVIDER_LIBRE, TRANSLATION_PROVIDER_GOOGLE_CLOUD)
        )

    def _translate(self, texto, contextos=None, nova=False):
        """UMA porta para a API, seja qual for o motor. `translate_text` e
        resolvido na chamada, e nao no import, para os testes que o
        substituem continuarem valendo. `contextos` — o lance anterior e o
        seguinte de cada parte — so o modelo de linguagem recebe.

        `nova=True` e a segunda chance de um comentario que o portao
        recusou: o modelo esquece a resposta do lote para esse texto, ou o
        "reenvio" devolveria da memoria a mesma traducao recusada."""
        if nova and hasattr(self.llm, "forget"):
            self.llm.forget(texto)
        if self.deep_translator is not None:
            return self.deep_translator.translate(texto, self.app.log_message, self.app.cancel_flag, self.pacer)
        if self._is_structured():
            partes = self.llm.translate_batch(
                [texto], self.target_language, self.app.log_message, self.app.cancel_flag,
                contexts=contextos,
            )
            return partes[0] if partes else None
        if self.llm is not None:
            return self.llm.translate(
                texto, self.target_language, self.app.log_message, self.app.cancel_flag,
                contexts=contextos,
            )
        return translate_text(
            texto,
            self.target_language,
            self.app.log_message,
            self.app.cancel_flag,
            session=self.http_session,
            pacer=self.pacer,
            source_language=self.source_language,
        )

    def _collect_files(self):
        if self.only_files is None:
            pgn_files, skipped_generated = collect_pgn_files(self.source_path, self.process_subdirs)
            if skipped_generated:
                self.app.log_message(
                    f"Arquivos PGN gerados anteriormente ignorados: {skipped_generated}"
                )
        else:
            # Lista explicita: nao passa por `collect_pgn_files` de proposito. Ela
            # descarta arquivos com sufixo de idioma, e um PGN de origem que por
            # acaso se chame "algo-BR.pgn" sairia da lista de reprocessamento
            # justamente por ter falhado antes.
            pgn_files = list(self.only_files)
            self.app.log_message(f"Reprocessando {len(pgn_files)} arquivo(s) com falhas.")
        self.pgn_files = pgn_files

        if not pgn_files:
            self.app.log_message("Nenhum arquivo PGN encontrado.")
            return False
        return True

    def _read_output_options(self):
        # Opcao de gravacao lida uma vez por execucao, como as regras do
        # glossario: e uma escolha do usuario no arquivo de configuracoes, e
        # nao muda no meio de uma traducao (ROADMAP 13.6).
        opcoes_de_saida = read_output_settings(load_settings())
        self.use_bom = opcoes_de_saida["utf8_bom"]
        self.wrap_columns = opcoes_de_saida["wrap_columns"]
        if self.wrap_columns:
            self.app.log_message(
                f"Requebra dos comentarios ligada: {self.wrap_columns} colunas."
            )

    def _read_board_option(self):
        # O tabuleiro (ROADMAP 28.8): a opcao decide, e o pacote decide
        # depois dela. Sem o `python-chess` o aviso sai UMA vez por execucao
        # e diz onde desligar — ligado por padrao, e a instalacao do `.exe`
        # nao tem o pacote de proposito (licenca), entao o aviso e a resposta
        # a "cade o tabuleiro?".
        self.calcular_fen = read_board_settings(load_settings())["fen"]
        if self.calcular_fen and not chess_available():
            self.calcular_fen = False
            self.app.log_message(
                "Posicoes (FEN) nao calculadas: o pacote python-chess nao esta "
                "instalado. O tabuleiro do editor fica sem posicao; desligue a "
                "opcao em Configuracoes para nao ver este aviso."
            )

    def _run_first_pass(self):
        """A primeira passada, guardando so os numeros e os textos dela.

        O dict que `_first_pass` devolve morre com este metodo: o que a
        execucao precisa dele vira atributo, e nada mais fica (ROADMAP 20.4).
        """
        primeira = _first_pass(self.app, self.pgn_files, with_contexts=self.llm is not None)
        if primeira is None:
            self.canceled = True
            return False
        self.total_comments = primeira["total"]
        # O contexto de leitura de cada comentario, para o modelo (ROADMAP
        # 28.7): e o que o piloto tinha — 198 de 200 com contexto — e o worker
        # nao mandava. Vazio com o Google, que nao o usa.
        self.contextos_de_leitura = primeira["contextos"]
        # O denominador do progresso, e o numero de comentarios que a execucao de
        # fato traduz: um comentario repetido no proprio arquivo e processado uma
        # vez so (ROADMAP 20.3).
        self.total_distintos = primeira["distintos"]
        self.total_semicolon = primeira["semicolon"]
        self.comentarios_por_arquivo = primeira["por_arquivo"]
        self.fingerprints_por_arquivo = primeira["fingerprints"]
        return True

    def _all_comments(self):
        """Todos os textos, um iterador novo a cada chamada.

        Iterador, e nao uma lista a mais: os textos ja estao guardados por
        arquivo, e uma copia global deles seria o acervo em memoria duas vezes
        (ROADMAP 20.4). Quem consome deduplica sozinho — `adopt` e
        `load_translation_cache` fazem `dict.fromkeys` internamente —, e cada
        chamada devolve um iterador novo porque um gerador esgotado nao serve
        para a segunda pergunta.
        """
        return chain.from_iterable(self.comentarios_por_arquivo.values())

    def _announce_comments(self):
        if self.total_comments == 0:
            if self.total_semicolon:
                self.app.log_message(
                    f"Nenhum comentario {{...}} encontrado, mas ha "
                    f"{self.total_semicolon} comentario(s) no formato ';', que o "
                    f"programa nao traduz."
                )
            else:
                self.app.log_message("Nenhum comentario encontrado nos arquivos PGN.")
            return False

        self.app.log_message(f"Total de comentarios detectados: {self.total_comments}")
        self.repetidos = self.total_comments - self.total_distintos
        if self.repetidos:
            # So quando existe, como a linha dos lances e a dos `;`. E dito aqui
            # porque muda o que o usuario ve na barra e no resumo: sao os
            # comentarios que o programa NAO envia de novo (ROADMAP 20.3).
            self.app.log_message(
                f"Comentarios repetidos dentro do proprio arquivo: {self.repetidos} "
                f"(traduzidos uma vez so)"
            )
        return True

    def _adopt_and_load_cache(self):
        # ANTES da carga do cache, e nao depois: adotar rotula as linhas destes
        # comentarios que ainda nao tem idioma de origem, e e isso que faz o
        # cache ja gravado continuar valendo quando o usuario passa a declarar o
        # idioma. Depois da carga, a adocao chegaria tarde — o cache ja teria
        # vindo vazio e a execucao ja teria decidido pagar tudo de novo.
        adotadas = adopt_unknown_source_language(
            self.cursor, self.target_language, self.source_language, self._all_comments()
        )
        if adotadas:
            self.conn.commit()
            self.app.log_message(
                f"{adotadas} traducao(oes) sem idioma de origem foram marcadas "
                f"como '{self.source_language}'."
            )

        # So agora, e so o que estes arquivos usam: carregar o idioma inteiro
        # trazia 195 mil traducoes (58 MB) para traduzir uma pasta com algumas
        # centenas de comentarios (ROADMAP 2.9).
        self.app.translation_cache = load_translation_cache(
            self.cursor,
            self.target_language,
            self._all_comments(),
            source_language=self.source_language,
        )
        # Contado sobre a lista, e nao por `len(cache)`: acima do limite a carga
        # completa sai mais barata e o dicionario vem com o idioma inteiro, entao
        # o tamanho dele nao diz nada sobre ESTES arquivos.
        self.reaproveitaveis = len(
            {c for c in self._all_comments() if c in self.app.translation_cache}
        )
        self.app.log_message(
            f"Cache carregado: {self.reaproveitaveis} destes comentarios ja estavam "
            f"traduzidos"
        )

    def _texts_to_send(self):
        """O texto limpo, e nao o cru, do que nao esta no cache: e o que a API recebe."""
        return [
            clean_comment_for_translation(comentario, self.cleanup_rules)
            for comentario in dict.fromkeys(self._all_comments())
            if comentario not in self.app.translation_cache
        ]

    def _estimate_google(self):
        if self.llm is not None:
            return
        estimate = estimate_google_work(
            self.comentarios_por_arquivo, self.app.translation_cache, self.cleanup_rules
        )
        per_minute, per_day = self.pacer.shared_cooldown.get_limits()
        self.app.log_message(
            f"Estimativa Google: {estimate.comments} comentario(s), "
            f"{estimate.characters} caracteres de comentarios (sem separadores) e "
            f"{estimate.batches} lote(s) inicial(is). "
            f"Limites compartilhados: {per_minute}/minuto e {per_day}/24 horas. "
            "Divisões, falhas e novas tentativas podem aumentar as requisições."
        )

    def _estimate_google_cloud(self):
        if self.provider != TRANSLATION_PROVIDER_GOOGLE_CLOUD:
            return
        a_enviar = self._texts_to_send()
        self.app.log_message(
            f"Estimativa Google Cloud: {len(a_enviar)} comentario(s), "
            f"{sum(len(t) for t in a_enviar)} caracteres; custo indicativo "
            f"US$ {google_cloud_estimate_usd(a_enviar):.4f} (sem a cota gratuita mensal)."
        )

    def _confirm_cost(self):
        """O custo, DEPOIS da carga do cache e ANTES da primeira requisicao
        (ROADMAP 28.7): o que ja esta no banco nao vai para a API e nao entra
        na conta — antes do cache a estimativa cobraria o que o programa nao
        vai pagar. O dialogo e bloqueante, na thread do Tk pela ponte (C1),
        e a execucao so continua com o "Sim"; recusada, nada foi enviado nem
        aberto (a linha da execucao vem depois). Sem nada a enviar nao ha o
        que perguntar."""
        if self._is_local_model():
            # Sem dialogo de custo: o modelo roda nesta maquina, sem tokens
            # cobrados. O que ele custa e tempo — e isso o log da execucao mostra.
            self.app.log_message(
                "IA local: sem custo por token; o tempo depende do modelo e do computador."
            )
            return True
        if not self._is_priced_model():
            return True
        estimativa = estimate_cost(self.llm.model, self._texts_to_send())
        self.custo_estimado = estimativa.cost_usd
        self.app.log_message(describe_estimate_line(estimativa, self.llm.model, self.reaproveitaveis))
        if not estimativa.comments:
            return True
        pergunta = (
            describe_estimate(estimativa, self.llm.spec.label, self.llm.model, self.reaproveitaveis)
            + "\n\nIniciar a tradução?"
        )
        if confirm_on_main_thread(
            self.app, lambda: messagebox.askyesno("Custo estimado", pergunta)
        ):
            return True
        self.canceled = True
        self.app.log_message(
            "Traducao nao iniciada: a estimativa de custo foi recusada."
        )
        return False

    def _announce_move_fix(self):
        # A correcao de lances precisa do idioma de origem declarado: ela le os
        # lances do comentario ORIGINAL para saber o que cada letra significa, e
        # sem saber em que alfabeto ele esta nao ha o que ler. Dito uma vez, no
        # comeco, para o usuario saber o que ganhou (ou o que esta deixando de
        # ganhar) ao escolher "Detectar".
        self.corrige_lances = supports_notation(self.source_language) and supports_notation(
            self.target_language
        )
        if self.corrige_lances:
            self.app.log_message(
                "Correcao de lances ligada: as letras das pecas serao conferidas "
                f"contra o comentario original ({self.source_language} -> {self.target_language})."
            )
        elif not self.source_language:
            self.app.log_message(
                "Correcao de lances desligada: o idioma de origem nao foi "
                "declarado, entao nao da para saber o que as letras dos lances "
                "significam no original."
            )

    def _open_run(self):
        # A linha da execucao abre aqui — depois da primeira passada, com a
        # lista de arquivos, e antes do primeiro INSERT. Comitada na hora: uma
        # execucao que morrer no meio precisa existir na tabela para a proxima
        # marca-la `crashed` e para "Reverter execucao" alcancar o que ela
        # chegou a gravar.
        self.run_id = begin_translation_run(
            self.cursor,
            self.target_language,
            self.source_language,
            self.source_path,
            self.pgn_files,
            self.provider_name,
            getattr(self.app, "_log_file_path", None),
        )
        self.conn.commit()

        # Onde a execucao esta, para o texto da barra (ROADMAP 28.10).
        self.progresso = {"arquivo": 0, "arquivos": len(self.pgn_files), "lote": 0, "lotes": 0}
        self.run_started = time.perf_counter()
        # Os arquivos cujas posicoes foram gravadas: sao os que o editor sabe
        # filtrar, e por isso os que "Revisar as pendentes desta execucao" abre.
        self.arquivos_revisaveis = []
        self.arquivos_gerados = []

    # -- progresso e pausa ---------------------------------------------------

    def _update_progress(self):
        # Sobre os DISTINTOS, e nao sobre o total: com a deduplicacao do lote
        # (ROADMAP 20.3) um comentario repetido e processado uma vez, e um
        # denominador maior que o numero de passos deixaria a barra parada
        # antes do fim num arquivo cheio de "Diagram".
        value = (
            (self.processed_comments / self.total_distintos) * 100
            if self.total_distintos > 0
            else 0
        )
        self.app.root.after(0, lambda v=value: self.app.progress.set(v / 100))
        set_progress_text(
            self.app,
            format_progress_status(
                self.progresso["arquivo"],
                self.progresso["arquivos"],
                self.progresso["lote"],
                self.progresso["lotes"],
                self.processed_comments,
                self.total_distintos,
                time.perf_counter() - self.run_started,
            ),
        )

    def _count_processed(self, quantos):
        self.processed_comments += quantos
        self._update_progress()

    def _wait_if_paused(self):
        pause_started = None
        while self.app.pause_flag.is_set() and not self.app.cancel_flag.is_set():
            if pause_started is None:
                pause_started = time.perf_counter()
            time.sleep(0.2)
        if pause_started is None:
            return 0.0
        return time.perf_counter() - pause_started

    def _pace(self, lote):
        wait_seconds = self.pacer.next_delay()
        time.sleep(wait_seconds)
        lote.wait_time += wait_seconds

    # -- da resposta da API ao texto gravavel ----------------------------------

    def _context_of(self, original):
        """`(lance anterior, lance seguinte)` do comentario, ou vazios."""
        return self.contextos_de_leitura.get(original, ("", ""))

    def _finish_text(self, translated, original):
        """As tres etapas entre a resposta da API e a restauracao."""
        translation = apply_automatic_substitutions(translated, self.automatic_rules)
        translation, corrigidos = fix_move_notation(
            original, translation, self.source_language, self.target_language
        )
        translation, consertos = normalize_prose(
            original, translation, self.source_language, self.target_language
        )
        return translation, corrigidos, consertos

    def _anchor_gate(self, translation, masked):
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
        if self.llm is None:
            return None
        divergencia = anchor_divergence(masked, translation)
        if divergencia is None:
            return None
        return describe_anchor_divergence(divergencia)

    def _resend_without_names(self, original, tokens):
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
        if not has_player_name_tokens(tokens):
            return None
        cleaned = clean_comment_for_translation(original, self.cleanup_rules)
        masked, annotation_only = mask_annotations(cleaned, player_names=False)
        translated = self._translate(masked, [self._context_of(original)])
        if not translated:
            return None
        translation, corrigidos, consertos = self._finish_text(translated, original)
        divergencia = self._anchor_gate(translation, masked)
        if divergencia is not None:
            self.anchors_rejected += 1
            self.app.log_message(
                f"  - Aviso: o reenvio sem a mascara de nomes reescreveu um "
                f"lance ({divergencia})."
            )
            return None
        translation, intactas = restore_annotations(translation, annotation_only)
        if not intactas:
            return None
        return translation, corrigidos, consertos

    def _resend_rewritten(self, lote, original, masked, divergencia):
        """A segunda chance do lance reescrito: o comentario vai sozinho, uma vez.

        Um modelo nao e deterministico, e o que errou uma vez costuma acertar
        na segunda. Devolve `(translation, corrigidos, consertos)` ou `None`
        com o motivo no log.
        """
        self.app.log_message(
            f"  - Aviso: lance reescrito pelo modelo ({divergencia}), "
            f"reenviando sozinho: \"{original[:60]}\""
        )
        outra = self._translate(masked, [self._context_of(original)], nova=True)
        lote.api_requests += 1
        self.anchors_resent += 1
        if not outra:
            self.anchors_rejected += 1
            self.app.log_message(
                f"  - [FALHA] O reenvio nao teve resposta; o comentario "
                f"fica no idioma original: \"{original[:60]}\""
            )
            return None
        resultado = self._finish_text(outra, original)
        divergencia = self._anchor_gate(resultado[0], masked)
        if divergencia is not None:
            self.anchors_rejected += 1
            self.app.log_message(
                f"  - [FALHA] Lance reescrito pelo modelo nas duas "
                f"tentativas ({divergencia}); o comentario fica no "
                f"idioma original: \"{original[:60]}\""
            )
            return None
        return resultado

    def _conclude(self, lote, translated, original, masked, tokens):
        """Da resposta da API ao texto gravavel — ou `None`, com o motivo no log.

        As MESMAS etapas nos dois caminhos, o do lote e o individual, de
        proposito (a licao da secao 10.4 do ROADMAP): `_finish_text` (regras
        automaticas, correcao de lances, prosa), o portao de ancoras (T6)
        e a restauracao verificada das anotacoes (X1), que e o ULTIMO
        passo antes de gravar. Cada verificacao tem UMA segunda chance, e
        cada segunda chance custa uma requisicao: o lance reescrito e
        reenviado sozinho, e o sentinela de nome engolido e reenviado sem a
        mascara de nomes (X4). Depois disso e falha (T2/T3): o comentario
        fica no idioma original, contado e informado, e nada com cara de
        certo chega ao banco.

        Devolve `(translation, corrigidos, consertos)`.
        """
        resultado = self._finish_text(translated, original)
        divergencia = self._anchor_gate(resultado[0], masked)
        if divergencia is not None:
            resultado = self._resend_rewritten(lote, original, masked, divergencia)
            if resultado is None:
                return None
        translation, corrigidos, consertos = resultado
        translation, intactas = restore_annotations(translation, tokens)
        if intactas:
            return translation, corrigidos, consertos
        segunda = self._resend_without_names(original, tokens)
        if segunda is None:
            self.app.log_message(
                f"  - [FALHA] Anotacoes [%...] ou nomes "
                f"nao voltaram intactos da traducao: "
                f"\"{original[:60]}\""
            )
            return None
        self.names_resent += 1
        lote.api_requests += 1
        return segunda

    def _fail_comments(self, arquivo, lote, quantos, motivo):
        """Garantia T2/T3: o comentario fica no idioma original no arquivo de
        saida, mas isso precisa ser contado e informado ao usuario."""
        self.failed_count += quantos
        self._emit(CommentsFailed(arquivo.index, lote.index, quantos, motivo))
        self.failed_files.add(arquivo.path)

    def _store(self, arquivo, original, resultado, commit):
        translation, corrigidos, consertos = resultado
        self.move_fixes += corrigidos
        self.prose_fixes += consertos
        self.app.translation_cache[original] = translation
        arquivo.translated_map[original] = translation
        save_status = save_translation(
            self.cursor, original, translation, self.target_language,
            self.source_language, run_id=self.run_id,
        )
        if commit:
            self.conn.commit()
        if save_status == "inserted":
            self.translated_count += 1
        elif save_status == "filled_empty":
            self.filled_empty_count += 1

    def _conclude_and_store(self, arquivo, lote, translated, original, masked, tokens, commit):
        """Regras automaticas, correcao de lances e normalizacoes de prosa, o
        portao de ancoras e a restauracao verificada, nessa ordem, depois da
        API e ANTES de gravar: o que vai para o banco e para o PGN e o mesmo
        texto (P3, P5, P7, T6, X1). O que `_conclude` recusa conta como falha e
        fica no idioma original (T2/T3)."""
        resultado = self._conclude(lote, translated, original, masked, tokens)
        if resultado is None:
            self._fail_comments(arquivo, lote, 1, "rejected")
            return
        self._store(arquivo, original, resultado, commit)

    # -- os arquivos e os lotes ------------------------------------------------

    def _translate_files(self):
        for pgn_index, pgn_file in enumerate(self.pgn_files, start=1):
            self._stop_if_canceled(commit=False)
            if not self._translate_file(pgn_index, pgn_file):
                break

    def _translate_file(self, pgn_index, pgn_file):
        """Um arquivo, da API ao pacote. Devolve `False` quando a execucao para
        por aqui — o disjuntor ou a releitura cancelada —, e `True` para seguir."""
        file_failed_start = self.failed_count
        self.app.log_message(
            f"Processando arquivo {pgn_index}/{len(self.pgn_files)}: {os.path.basename(pgn_file)}"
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
        comments = self.comentarios_por_arquivo.get(pgn_file) or []
        if not comments:
            self.app.log_message("  - Nenhum comentario neste arquivo.")
            return True

        arquivo = _FileWork(pgn_index, pgn_file, comments, file_failed_start)
        self._translate_batches(arquivo)

        lido = self._reread(arquivo)
        if lido is None:
            return not (self.canceled or self.aborted_by_api)
        content, encoding, input_sha256, info = lido
        positions = info["positions"]

        # ANTES da parada do disjuntor de proposito: as traducoes que este
        # arquivo conseguiu ja estao no banco, e registrar de onde elas vieram
        # e o unico momento em que o programa tem essa informacao na mao. Uma
        # execucao interrompida grava as posicoes que conseguiu; a proxima
        # encontra o resto no cache e completa (ROADMAP 18).
        self._record_positions(arquivo, content, info)

        if self.aborted_by_api:
            # Nao gera o PGN deste arquivo: com a API fora, ele sairia quase
            # todo no idioma original e pareceria pronto. O que ja foi
            # traduzido esta gravado no banco (mesma logica de C2), entao
            # reprocessar depois so paga o que falta.
            return False

        if arquivo.translated_map:
            self._publish(arquivo, content, encoding, positions, input_sha256)
        return True

    def _translate_batches(self, arquivo):
        batches = create_comment_batches(arquivo.comments)
        self.progresso["arquivo"] = arquivo.index
        self.progresso["lotes"] = len(batches)
        for batch_idx, batch in enumerate(batches, start=1):
            self._translate_batch(arquivo, batch_idx, batch, len(batches))
            if self.aborted_by_api:
                # A parada do disjuntor saiu do laco dos envios; esta tira a
                # execucao do laco dos lotes, como antes de o reagrupamento
                # existir — sem o commit nem as linhas de tempo deste lote.
                break

    def _translate_batch(self, arquivo, batch_idx, batch, batch_count):
        self.progresso["lote"] = batch_idx
        lote = _BatchWork(
            index=batch_idx,
            count=batch_count,
            started=time.perf_counter(),
            pause_time=self._wait_if_paused(),
            start_translated=self.translated_count,
            start_filled_empty=self.filled_empty_count,
            start_cache=self.cache_count,
            start_cleaned_empty=self.cleaned_empty_count,
        )
        self._stop_if_canceled(commit=True)
        self._emit(BatchStarted(arquivo.index, len(self.pgn_files), batch_idx, batch_count, len(batch)))

        to_translate = self._separate_cached(arquivo, lote, batch)
        if to_translate:
            self._send_groups(arquivo, lote, to_translate)
        if self.aborted_by_api:
            return

        self.conn.commit()
        self._log_batch(lote)

    def _separate_cached(self, arquivo, lote, batch):
        """Fase 1: separar os comentarios em cache dos que precisam de traducao.

        Devolve a lista de `(original, mascarado, tokens)` a enviar."""
        to_translate = []
        for comment in batch:
            lote.pause_time += self._wait_if_paused()
            self._stop_if_canceled(commit=True)
            item = self._prepare_comment(arquivo, comment)
            if item is not None:
                to_translate.append(item)
        return to_translate

    def _prepare_comment(self, arquivo, comment):
        if comment in self.app.translation_cache:
            arquivo.translated_map[comment] = self.app.translation_cache[comment]
            self.cache_count += 1
            self._count_processed(1)
            return None
        cleaned_comment = clean_comment_for_translation(comment, self.cleanup_rules)
        if not cleaned_comment:
            arquivo.translated_map[comment] = ""
            self.cleaned_empty_count += 1
            self._count_processed(1)
            return None
        # DEPOIS da limpeza, para que uma regra de limpeza ainda possa remover
        # uma anotacao inteira se o usuario quiser; ANTES da API, que e de quem
        # a mascara protege (garantia X1). As regras automaticas e a correcao
        # de lances rodam sobre o texto ainda mascarado — anotacao escondida
        # nao e reescrita por engano — e a restauracao e o ultimo passo antes
        # de gravar.
        masked_comment, annotation_tokens = mask_annotations(cleaned_comment)
        return comment, masked_comment, annotation_tokens

    def _send_groups(self, arquivo, lote, to_translate):
        """Fase 2: traduzir em lote os comentarios restantes.

        O lote foi montado sobre o texto CRU, e o que vai para a API e o texto
        limpo e MASCARADO — que pode ser mais longo (uma regra de limpeza que
        expande, uma sentinela de mascara maior que o `[%cal ...]` que ela
        substitui). Reagrupar aqui, pelo mesmo algoritmo do
        `create_comment_batches`, e o que torna a garantia B1 uma garantia: no
        caminho comum sai um grupo so e nada muda; no caso que estourava o
        limite, o envio e dividido em vez de chegar a camada de API grande
        demais e ser cortado por sentenca no meio de um `|||`.
        """
        grupos = batch_index_groups([item[1] for item in to_translate])
        if not self._is_structured():
            grupos = isolate_batch_separator_groups(
                [item[1] for item in to_translate], grupos
            )
        if len(grupos) > 1:
            self.app.log_message(
                f"  - Lote {lote.index} dividido em {len(grupos)} "
                f"envios para respeitar o limite de {BATCH_MAX_CHARS} "
                f"caracteres e preservar separadores literais."
            )

        for grupo in grupos:
            grupo_items = [to_translate[i] for i in grupo]
            lote.pause_time += self._wait_if_paused()
            self._stop_if_canceled(commit=True)
            self._send_group(arquivo, lote, grupo_items)
            if self.aborted_by_api:
                return
            self._pace(lote)
            self._count_processed(len(grupo_items))

    def _send_group(self, arquivo, lote, grupo_items):
        masked_texts = [item[1] for item in grupo_items]
        structured_parts, translated_joined = self._request_group(lote, grupo_items, masked_texts)
        parts = self._aligned_parts(structured_parts, translated_joined, masked_texts)
        if parts:
            # A API respondeu alinhado: o disjuntor zera aqui.
            # Desalinhamento e um problema do conteudo, nao da
            # conexao — mas quem decide se o lote desalinhado
            # estava vivo e o ramo individual, DEPOIS de tentar
            # (garantia B4). Zerar antes dele, como era, fazia
            # um grupo pequeno morto nunca contar.
            self.consecutive_failed_batches = 0
            for (original, masked, tokens), part in zip(grupo_items, parts):
                self._conclude_and_store(arquivo, lote, part, original, masked, tokens, commit=False)
        elif not translated_joined:
            self._dead_group(arquivo, lote, grupo_items)
        else:
            self._translate_one_by_one(arquivo, lote, grupo_items)

    def _request_group(self, lote, grupo_items, masked_texts):
        """Uma requisicao para o grupo. Devolve `(partes, resposta)`: as partes
        prontas do motor estruturado (ou `None`) e o texto unido da resposta —
        para o estruturado, so se alguma parte veio."""
        joined = join_comments_for_batch(masked_texts)
        api_started = time.perf_counter()
        contextos = [self._context_of(item[0]) for item in grupo_items]
        structured_parts = None
        if self._is_structured():
            structured_parts = self.llm.translate_batch(
                masked_texts, self.target_language, self.app.log_message,
                self.app.cancel_flag,
                contexts=contextos,
            )
            translated_joined = bool(structured_parts and any(structured_parts))
        else:
            translated_joined = self._translate(joined, contextos)
        lote.api_time += time.perf_counter() - api_started
        lote.api_requests += 1
        return structured_parts, translated_joined

    def _aligned_parts(self, structured_parts, translated_joined, masked_texts):
        """As partes da resposta, uma por comentario — ou nada, se nao alinham."""
        quantos = len(masked_texts)
        if structured_parts is not None:
            parts = structured_parts if len(structured_parts) == quantos else None
        elif translated_joined:
            parts = split_batch_translation(translated_joined, quantos)
        else:
            return None
        if not parts:
            return parts
        # A contagem bateu; a razao de tamanho e a segunda peneira (ROADMAP
        # 28.12). Uma parte que dobrou ou sumiu contra o texto enviado e um lote
        # que voltou com o numero certo de pedacos nos lugares errados — e
        # desalinhamento (B2), com o mesmo destino da contagem errada: o modo
        # individual.
        deslocada = misaligned_batch_part(parts, masked_texts)
        if deslocada is None:
            return parts
        self.app.log_message(
            f"  - Aviso: parte {deslocada + 1} do lote "
            f"nao tem o tamanho do comentario "
            f"correspondente ({quantos} "
            f"comentarios), traduzindo individualmente."
        )
        return None

    def _dead_group(self, arquivo, lote, grupo_items):
        """A CHAMADA falhou (garantia B3). Nao e desalinhamento: o `translate_text`
        acabou de gastar as 3 tentativas dele contra o endpoint e voltou de maos
        vazias.

        Reprocessar comentario a comentario aqui era o pior caminho possivel.
        Cada um gasta outras 3 tentativas, cada tentativa espera ate os 30 s de
        timeout: um lote de 40 comentarios contra um endpoint que pendura a
        conexao levava perto de uma hora para terminar com os 40 contados como
        falha do mesmo jeito. E este era o unico caminho SEM log — a mensagem
        ficava de fora justamente quando a causa era a pior.

        T2/T3 continuam valendo: os comentarios ficam no idioma original e sao
        contados e informados.
        """
        self._fail_comments(arquivo, lote, len(grupo_items), "provider_no_response")
        self.consecutive_failed_batches += 1
        self.app.log_message(
            f"  - [FALHA] A API nao respondeu para o lote "
            f"({len(grupo_items)} comentarios). Eles ficam no "
            f"idioma original."
        )
        self._trip_breaker_if_needed()

    def _trip_breaker_if_needed(self):
        """Disjuntor: se N lotes seguidos falharam inteiros, o problema nao e um
        comentario, e a conexao ou o endpoint. Insistir so arrasta a execucao
        por horas para terminar com tudo falhando igual."""
        if self.consecutive_failed_batches < MAX_CONSECUTIVE_FAILED_BATCHES:
            return
        self.app.log_message(
            f"[ABORTADO] {self.consecutive_failed_batches} lotes "
            f"seguidos sem resposta da API. Verifique a "
            f"conexao e reprocesse depois."
        )
        self.aborted_by_api = True
        self.conn.commit()

    def _translate_one_by_one(self, arquivo, lote, grupo_items):
        """Desalinhamento: a resposta VEIO, mas nao deu para separar de volta.
        Aqui o fallback individual e a resposta certa — e a garantia B2.

        Garantia B4: o disjuntor (B3) alcanca este ramo. Sem isto, a rede caindo
        DEPOIS de um desalinhamento custava 3 tentativas x 30 s por comentario,
        para o lote inteiro, sem que nada abortasse — o unico caminho fora do
        alcance do disjuntor (ROADMAP 28.1). Tres seguidos sem resposta valem
        tres lotes mortos; um grupo em que algum respondeu zera o contador.
        """
        self.app.log_message(
            f"  - Aviso: divisao do lote falhou "
            f"({len(grupo_items)} comentarios), traduzindo individualmente."
        )
        respondidos = self._send_each(arquivo, lote, grupo_items)
        if self.aborted_by_api:
            return
        if respondidos:
            self.consecutive_failed_batches = 0
            return
        # Um grupo pequeno (1 ou 2) que nao respondeu a nada nao chega ao limite
        # de seguidos, mas e um lote morto como os outros.
        self.consecutive_failed_batches += 1
        self._trip_breaker_if_needed()

    def _send_each(self, arquivo, lote, grupo_items):
        """Cada comentario do grupo sozinho. Devolve quantos tiveram resposta.

        As mesmas etapas do caminho do lote, e nao por zelo: uma verificacao
        que so existisse num dos dois daria uma execucao cujo resultado depende
        de a rede ter respondido alinhada — a licao da secao 10.4 do ROADMAP.

        Comita a cada gravacao, e nao no fim do lote (garantia C3). O primeiro
        INSERT abre a transacao de escrita; deixar para comitar depois do laco a
        manteria aberta atravessando todas as chamadas de rede restantes — num
        lote de 40 comentarios a ~1 s por requisicao sao 40 s de lock retido,
        mais que o `busy_timeout` do editor. O caminho do lote alinhado nao
        precisa disso: la as gravacoes acontecem todas depois da unica chamada
        de API.
        """
        sem_resposta_seguidas = 0
        respondidos = 0
        for posicao, (original, masked, tokens) in enumerate(grupo_items):
            self._stop_if_canceled(commit=True)
            translated = self._timed_translate(lote, masked, original)
            if translated:
                respondidos += 1
                sem_resposta_seguidas = 0
                self._conclude_and_store(arquivo, lote, translated, original, masked, tokens, commit=True)
            else:
                sem_resposta_seguidas += 1
                self._no_answer(arquivo, lote, original)
                if sem_resposta_seguidas >= MAX_CONSECUTIVE_FAILED_BATCHES:
                    self._abort_one_by_one(
                        arquivo, lote, sem_resposta_seguidas, len(grupo_items) - posicao - 1
                    )
                    break
            self._pace(lote)
        return respondidos

    def _timed_translate(self, lote, masked, original):
        api_started = time.perf_counter()
        translated = self._translate(masked, [self._context_of(original)])
        lote.api_time += time.perf_counter() - api_started
        lote.api_requests += 1
        return translated

    def _no_answer(self, arquivo, lote, original):
        self._fail_comments(arquivo, lote, 1, "provider_no_response")
        self.app.log_message(
            f"  - [FALHA] Nao foi possivel traduzir: "
            f"\"{original[:60]}\""
        )

    def _abort_one_by_one(self, arquivo, lote, sem_resposta_seguidas, restantes):
        # Os que nao foram tentados continuam no idioma original E sao contados
        # (T2/T3): abortar nao e esquecer.
        self.failed_count += restantes
        if restantes:
            self._emit(CommentsFailed(arquivo.index, lote.index, restantes, "not_attempted"))
        self.app.log_message(
            f"[ABORTADO] {sem_resposta_seguidas} "
            f"comentarios seguidos sem resposta da API "
            f"no modo individual; {restantes} restantes "
            f"do lote ficam no idioma original. "
            f"Verifique a conexao e reprocesse depois."
        )
        self.aborted_by_api = True
        self.conn.commit()

    def _log_batch(self, lote):
        batch_total_time = time.perf_counter() - lote.started
        batch_local_time = max(
            0.0,
            batch_total_time - lote.api_time - lote.wait_time - lote.pause_time,
        )
        batch_new = self.translated_count - lote.start_translated
        batch_filled = self.filled_empty_count - lote.start_filled_empty
        batch_cache = self.cache_count - lote.start_cache
        batch_cleaned = self.cleaned_empty_count - lote.start_cleaned_empty
        average_api_time = (
            lote.api_time / lote.api_requests
            if lote.api_requests
            else 0.0
        )
        self.app.log_message(
            f"  - Lote {lote.index}/{lote.count} concluido. "
            f"Novas: {self.translated_count} (+{batch_new}) | "
            f"Preenchidas: {self.filled_empty_count} (+{batch_filled}) | "
            f"Cache: {self.cache_count} (+{batch_cache}) | "
            f"Limpeza: {self.cleaned_empty_count} (+{batch_cleaned})"
        )
        self.app.log_message(
            f"    Tempos do lote: total {batch_total_time:.1f}s | "
            f"API {lote.api_time:.1f}s ({lote.api_requests} req, "
            f"media {average_api_time:.1f}s) | "
            f"espera {lote.wait_time:.1f}s | "
            f"pausa {lote.pause_time:.1f}s | "
            f"local {batch_local_time:.1f}s"
        )

    # -- posicoes e pacote -----------------------------------------------------

    def _reread(self, arquivo):
        """A vez do arquivo: aqui — e so aqui — ele vive inteiro na memoria,
        com as posicoes e o contexto de leitura (ROADMAP 20.4). Uma leitura
        so: o conteudo segue para a geracao, que o recebe pronto em vez de
        reler o arquivo e redetectar a codificacao (ROADMAP 20.2).

        Depois do laco dos lotes, e nao antes: entre a extracao e a gravacao
        esta a fase da API, e o que nao precisa atravessa-la nao atravessa.

        Devolve `(content, encoding, input_sha256, info)`, ou `None` quando o
        arquivo nao pode ser relido ou a verificacao foi cancelada.
        """
        try:
            content, encoding = read_pgn_text(arquivo.path)
            current_sha256 = source_sha256(arquivo.path, self.app.cancel_flag.is_set)
            input_sha256 = self.fingerprints_por_arquivo[arquivo.path]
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
                known_texts={texto: texto for texto in arquivo.comments},
            )
        except _PublicationCanceled:
            self.canceled = True
            self.app.log_message("  - Verificacao do arquivo de origem cancelada.")
            return None
        except Exception as exc:
            # A primeira passada leu este arquivo; se agora nao da, algo mudou
            # no disco no meio da execucao. Um arquivo ilegivel nao derruba o
            # acervo — e o mesmo criterio do normalizador. As traducoes dele ja
            # estao no banco; o que se perde e o PGN de saida e as posicoes.
            self.app.log_message(
                f"  - [ERRO] Nao foi possivel reler "
                f"{os.path.basename(arquivo.path)}: {exc}"
            )
            self.delivery_failed_count += 1
            self.failed_files.add(arquivo.path)
            return None
        return content, encoding, input_sha256, info

    def _record_positions(self, arquivo, content, info):
        posicoes = info.get("occurrences") or []
        if not posicoes:
            return
        fens = self._compute_fens(content, posicoes)
        ids_por_texto = resolve_comment_ids(
            self.cursor,
            self.target_language,
            [texto for _i, _p, _l, texto in posicoes],
            self.source_language,
        )
        gravadas, sem_linha = record_occurrences(
            self.cursor, arquivo.path, posicoes, ids_por_texto, fens=fens
        )
        self.conn.commit()
        if gravadas:
            self.arquivos_revisaveis.append(os.path.abspath(arquivo.path))
        sufixo = (
            f" ({sem_linha} sem traducao no banco)" if sem_linha else ""
        )
        self.app.log_message(
            f"  - Posicoes registradas: {gravadas}/{len(posicoes)}{sufixo}"
        )

    def _compute_fens(self, content, posicoes):
        """A posicao de cada comentario (O5, ROADMAP 28.8), AQUI e nao na
        primeira passada: e a vez do arquivo, o texto ja esta na mao e a
        gravacao das ocorrencias e logo depois — a FEN e uma coluna delas.
        Cancelavel entre partidas; ~2 s por 800 KB."""
        if not self.calcular_fen:
            return None
        inicio_fen = time.perf_counter()
        fens = compute_comment_fens(
            content, posicoes, should_cancel=self.app.cancel_flag.is_set
        )
        com_fen = sum(1 for fen in fens if fen)
        self.app.log_message(
            f"  - Posicoes (FEN) calculadas: {com_fen}/{len(posicoes)} "
            f"em {time.perf_counter() - inicio_fen:.1f} s"
        )
        return fens

    def _publish(self, arquivo, content, encoding, positions, input_sha256):
        def generate_bundle_output(output_pgn):
            return generate_translated_pgn(
                arquivo.path,
                output_pgn,
                arquivo.translated_map,
                positions,
                self.app.log_message,
                use_bom=self.use_bom,
                wrap_columns=self.wrap_columns,
                content=content,
                encoding=encoding,
                cancel_flag=self.app.cancel_flag,
            )

        bundle = publish_translation_bundle(
            arquivo.path,
            self.target_language,
            app_paths.translations_dir(),
            generate_bundle_output,
            is_canceled=self.app.cancel_flag.is_set,
            expected_source_sha256=input_sha256,
            source_language=self.source_language,
            provider=self.provider_name,
            failed_comments=self.failed_count - arquivo.failed_start,
            **({"on_event": self.on_event} if self.on_event is not None else {}),
        )
        if bundle.status == "canceled":
            self._stop_canceled("Traducao cancelada durante a geracao do arquivo final.")
        if bundle.status == "published":
            self._register_bundle(arquivo, bundle)
            return
        self.delivery_failed_count += 1
        self.failed_files.add(arquivo.path)
        detalhe = f": {bundle.error}" if bundle.error else ""
        self.app.log_message(
            f"  - [FALHA DE ENTREGA] Nao foi possivel publicar o "
            f"pacote de {os.path.basename(arquivo.path)}{detalhe}"
        )

    def _register_bundle(self, arquivo, bundle):
        output_pgn = bundle.translated_path
        self.generated_files += 1
        self.arquivos_gerados.append(os.path.abspath(output_pgn))
        self.app.log_message(f"  - Arquivo traduzido gerado: {output_pgn}")
        try:
            register_link(
                self.conn, bundle.bundle_id, os.path.abspath(arquivo.path),
                self.source_language, self.target_language,
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            self.app.log_message("[AVISO] Pacote publicado, mas não foi possível vinculá-lo à revisão no banco.")

    # -- o fim -----------------------------------------------------------------

    def _close_normally(self):
        self.conn.commit()
        self._log_summary()

        # Registra (ou apaga) a lista para o "Reprocessar falhas" (ROADMAP 7.3).
        # A condicao de cancelamento vive dentro de `_record_failures`, porque
        # ha duas chamadas — esta e a do tratador de excecao — e a regra
        # precisa valer para as duas.
        self._record_failures()

        # Chegou ao fim sem cancelamento e sem excecao: a barra pode ir a 100%.
        # Com o disjuntor a execucao passa por aqui tambem (`aborted_by_api`), e
        # ai o `finally` a devolve ao repouso — nada foi concluido.
        self.completed = not self.aborted_by_api and not self.delivery_failed_count

        # O que a janela principal precisa para "Revisar as pendentes desta
        # execucao" e "Abrir pasta" (ROADMAP 28.10): os arquivos com posicoes
        # gravadas — os unicos que o filtro do editor conhece — e os gerados.
        # Registrado mesmo interrompida pelo disjuntor ou com falhas: o que foi
        # traduzido esta no banco e e exatamente o que ha para revisar. So o
        # cancelamento no meio dos lotes nao chega aqui, e ai a ultima execucao
        # completa continua valendo.
        if self.arquivos_revisaveis:
            self.app.last_run = {
                "files": list(self.arquivos_revisaveis),
                "generated": list(self.arquivos_gerados),
                "target_language": self.target_language,
                "completed": self.completed,
            }

        if not self.canceled:
            self._show_summary_dialog()

    def _log_summary(self):
        log = self.app.log_message
        if self.aborted_by_api:
            log("====== TRADUCAO INTERROMPIDA: API SEM RESPOSTA ======")
        elif self.failed_count or self.delivery_failed_count:
            log("====== TRADUCAO FINALIZADA COM FALHAS ======")
        else:
            log("====== TRADUCAO FINALIZADA ======")
        log(f"Total de comentarios: {self.total_comments}")
        if self.repetidos:
            log(
                f"Comentarios repetidos no proprio arquivo (nao reenviados): "
                f"{self.repetidos}"
            )
        log(f"Comentarios novos traduzidos nesta execucao: {self.translated_count}")
        log(f"Traducoes vazias preenchidas: {self.filled_empty_count}")
        log(f"Comentarios removidos por limpeza: {self.cleaned_empty_count}")
        log(f"Traducoes reutilizadas do cache: {self.cache_count}")
        log(f"Comentarios que falharam: {self.failed_count}")
        log(f"Falhas de entrega: {self.delivery_failed_count}")
        log(f"Arquivos PGN traduzidos gerados: {self.generated_files}")
        self._log_engine_usage()
        self._log_optional_counts()
        log(f"Banco de dados: {self.app.output_db}")
        self._log_failed_files()

    def _log_engine_usage(self):
        if self.provider == TRANSLATION_PROVIDER_GOOGLE_CLOUD and self.llm is not None:
            self.app.log_message(self.llm.usage_summary())
        if self._is_local_model() and self.llm.spec.kind == "cli":
            self.app.log_message(
                f"{self.llm.spec.label} ({self.llm.model or self.llm.command}): {self.llm.usage.requests} "
                f"chamada(s) ao programa, {self.llm.usage.failures} falha(s)."
            )
        elif self._is_local_model():
            # Tokens contados pelo servidor, sem dolares: o modelo e local.
            self.app.log_message(f"{self.llm.spec.label} ({self.llm.model}): {self.llm.usage.summary()}")
        elif self._is_priced_model():
            # O que o modelo custou, em tokens e em dolares — estimado antes,
            # real agora: a fatura e do provedor, mas o numero que a explica
            # fica no log da execucao (ROADMAP 28.7).
            self.app.log_message(f"{self.llm.spec.label} ({self.llm.model}): {self.llm.usage.summary()}")
            self.app.log_message(describe_outcome(self.llm.model, self.custo_estimado, self.llm.usage))

    def _log_optional_counts(self):
        """As linhas que so aparecem quando ha o que dizer: um "0" fixo faria o
        usuario procurar o que nao houve.

        - O portao de ancoras (T6) so age com modelo de linguagem.
        - A correcao de lances so existe com o par declarado.
        - Os nomes de jogador que a maquina engoliu junto com o sentinela e que
          voltaram sem mascara numa segunda requisicao (X4) dizem se a mascara
          esta custando caro.
        - Parte dos consertos de prosa e de um par de idiomas: quem traduz para
          o italiano nao deve procurar o que nao ha.
        - Os `;` ignorados (garantia X3), pelo mesmo criterio.
        """
        linhas = (
            (
                self.anchors_resent or self.anchors_rejected,
                f"Lances reescritos pelo modelo: {self.anchors_resent} comentario(s) "
                f"reenviado(s) sozinho(s), {self.anchors_rejected} recusado(s) e "
                f"deixado(s) no idioma original",
            ),
            (self.corrige_lances, f"Lances com a letra da peca corrigida: {self.move_fixes}"),
            (self.names_resent, f"Comentarios reenviados sem a mascara de nomes: {self.names_resent}"),
            (
                self.prose_fixes,
                f"Consertos de prosa (espaco do lance, hifen peca-casa, U+200B, "
                f"preposicao final): {self.prose_fixes}",
            ),
            (self.total_semicolon, f"Comentarios ';' ignorados (nao suportado): {self.total_semicolon}"),
        )
        for mostrar, linha in linhas:
            if mostrar:
                self.app.log_message(linha)

    def _log_failed_files(self):
        if not self.failed_count:
            return
        if self.generated_files:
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
        self.app.log_message(
            f"ATENCAO: {self.failed_count} comentario(s) permaneceram no idioma "
            f"original em {len(self.failed_files)} arquivo(s). {onde}"
        )
        for failed_file in sorted(self.failed_files):
            self.app.log_message(f"  - {os.path.basename(failed_file)}")

    def _summary_text(self):
        # A linha dos lances so aparece quando houve o que corrigir: uma
        # execucao entre idiomas que compartilham as letras (es -> pt) nunca
        # corrige nada, e um "Lances corrigidos: 0" fixo so faria o usuario
        # procurar um problema que nao existe.
        linha_lances = f"\nLances corrigidos: {self.move_fixes}" if self.move_fixes else ""
        linha_semicolon = (
            f"\nComentarios ';' ignorados: {self.total_semicolon}"
            if self.total_semicolon
            else ""
        )
        # Mesmo criterio das duas linhas acima: aparece quando ha o que
        # dizer. Sem ela, "Total de comentarios: 1.000" com "Reutilizados do
        # cache: 300" e "Novas: 400" nao fecha a conta, e o usuario fica
        # procurando os 300 que sumiram (eles sao repeticoes).
        linha_repetidos = (
            f"\nRepetidos no proprio arquivo: {self.repetidos}" if self.repetidos else ""
        )
        return (
            f"Total de comentarios: {self.total_comments}{linha_repetidos}\n"
            f"Novas traducoes: {self.translated_count}\n"
            f"Vazias preenchidas: {self.filled_empty_count}\n"
            f"Removidos por limpeza: {self.cleaned_empty_count}\n"
            f"Reutilizados do cache: {self.cache_count}\n"
            f"Falharam: {self.failed_count}\n"
            f"Falhas de entrega: {self.delivery_failed_count}\n"
            f"Arquivos gerados: {self.generated_files}{linha_lances}{linha_semicolon}"
        )

    def _show_summary_dialog(self):
        resumo = self._summary_text()
        if self.aborted_by_api:
            self.app.root.after(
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
        elif self.failed_count or self.delivery_failed_count:
            self.app.root.after(
                0,
                lambda texto=resumo, n=self.failed_count, entregas=self.delivery_failed_count,
                arquivos=len(self.failed_files): (
                    messagebox.showwarning(
                        "Concluido com falhas",
                        f"Traducao finalizada com {n} comentario(s) sem "
                        f"traducao e {entregas} falha(s) de entrega em "
                        f"{arquivos} arquivo(s).\n\n{texto}"
                    )
                )
            )
        else:
            self.app.root.after(
                0,
                lambda texto=resumo: messagebox.showinfo(
                    "Concluido",
                    f"Traducao finalizada!\n\n{texto}"
                )
            )

    def _on_crash(self, e):
        self.crashed = True
        self.app.log_message(f"[ERRO GERAL] {e}")
        # O traceback vai para o log, como o relator de callbacks do Tk ja faz
        # (`window_utils`): so `str(e)` de um `IndexError` no meio de um livro
        # nao diz em qual das etapas ele nasceu, e o log e o unico artefato que
        # sobra depois (ROADMAP 28.1).
        self.app.log_message(traceback.format_exc().rstrip())
        # A lista de falhas desta execucao, ANTES de a excecao levar tudo. O que
        # existia antes deste registro era pior do que nao ter lista: a da
        # execucao anterior continuava valendo, e "Reprocessar Falhas" reprocessava
        # com confianca os arquivos de uma execucao que nao era esta (garantia T4).
        self._record_failures()
        self.app.root.after(
            0,
            lambda err=str(e): messagebox.showerror(
                "Erro",
                f"Ocorreu um erro durante o processamento:\n{err}"
            )
        )

    def _finish(self):
        app = self.app
        self._log_google_metrics()
        self._close_connection()
        self.http_session.close()
        if self.run_id is not None:
            self._record_run_end()

        # A barra termina num estado que significa algo: cheia quando a execucao
        # concluiu, vazia quando nao — cancelada, interrompida pelo disjuntor ou
        # morta por excecao. Congelada no meio ela dizia "estou trabalhando" para
        # sempre, e era o unico sinal na tela que continuava mentindo depois do
        # dialogo de aviso.
        app.root.after(0, lambda v=1.0 if self.completed else 0.0: app.progress.set(v))
        set_progress_text(app, "Concluída" if self.completed else "")

        app.is_processing = False
        app.pause_flag.clear()
        app.cancel_flag.clear()
        app.root.after(0, app._reset_buttons)

    def _log_google_metrics(self):
        if self.provider not in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP):
            return
        metrics = self.pacer.metrics
        self.app.log_message(
            f"Métricas Google: {metrics.attempts} tentativa(s) HTTP; "
            f"{metrics.characters} caracteres nas tentativas; "
            f"403: {metrics.forbidden}; 429: {metrics.rate_limited}; "
            f"consulta e espera compartilhada: {metrics.shared_wait_seconds:.1f} s "
            f"(cota: {metrics.quota_wait_seconds:.1f} s; "
            f"cooldown: {metrics.cooldown_wait_seconds:.1f} s; "
            f"ambos: {metrics.overlap_wait_seconds:.1f} s)."
        )

    def _close_connection(self):
        if self.conn is None:
            return
        try:
            self.conn.close()
        except Exception as e:
            self.app.log_message(f"[ERRO] Falha ao fechar banco de dados: {e}")

    def _outcome(self):
        """Cinco desfechos, e a ordem importa: a excecao vence tudo; o
        cancelamento vence o disjuntor (um "Cancelar" depois do aborto continua
        sendo a decisao do usuario); com falhas e "falhou", sem falhas "concluiu"."""
        if self.crashed:
            return RUN_CRASHED
        if self.canceled:
            return RUN_CANCELED
        if self.aborted_by_api:
            return RUN_ABORTED
        if self.failed_count or self.delivery_failed_count:
            return RUN_FAILED
        return RUN_COMPLETED

    def _record_run_end(self):
        """A linha da execucao fecha com conexao PROPRIA (garantia Z5): a do
        pipeline acabou de ser fechada, e pode ter morrido junto com a excecao
        que trouxe a execucao ate aqui — uma transacao aberta numa conexao
        quebrada e o pior lugar para gravar o desfecho."""
        desfecho = self._outcome()
        registro_gravado = False
        try:
            registro = initialize_database(self.app.output_db)
            try:
                linhas_atualizadas = finish_translation_run(
                    registro.cursor(), self.run_id, desfecho, self.translated_count,
                    self.failed_count + self.delivery_failed_count
                )
                registro.commit()
                registro_gravado = linhas_atualizadas == 1
            finally:
                registro.close()
        except Exception as exc:  # pragma: no cover - defensivo
            # Registrar e conveniencia: uma execucao concluida nao vira erro
            # porque o desfecho dela nao coube no banco. A proxima execucao
            # a marca `crashed`, que e o que ela parece de fora.
            self.app.log_message(f"[AVISO] Nao foi possivel registrar o fim da execucao: {exc}")

        self._emit(RunFinished(desfecho, self.translated_count, self.failed_count,
                               self.delivery_failed_count, registro_gravado))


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
    execucao = _TranslationRun(
        app, source_path, target_language, process_subdirs, only_files,
        source_language, provider, approved_libre_url, on_event,
    )
    try:
        execucao._execute()
    except _RunCanceled:
        pass
    except Exception as e:
        execucao._on_crash(e)
    finally:
        execucao._finish()
