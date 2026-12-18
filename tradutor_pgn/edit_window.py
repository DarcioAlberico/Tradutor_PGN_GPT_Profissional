import csv
import hashlib
import os
import sqlite3
import threading
import logging
import queue
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from contextlib import closing
from datetime import datetime
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, simpledialog

import customtkinter as ctk

from .app_config import LANGUAGE_NAMES, LANGUAGES, UNKNOWN_SOURCE_LABEL, language_label
from .background_task import run_with_progress
from .review_session import ReviewSession
from .review_session_identity import session_identity_hashes
from .occurrence_context import summarize_occurrence_contexts, format_occurrence_context_summary
from .board_widget import BoardCanvas
from .pgn_positions import describe_fen
from .database import (
    WritingConflictError,
    preview_identical_replacements,
    apply_identical_replacements,
    undo_identical_replacements,
    ORDER_BY_ID,
    ORDER_BY_OCCURRENCE,
    REVIEW_STATUS_DOUBT,
    REVIEW_STATUS_PENDING,
    REVIEW_STATUS_REJECTED,
    SEARCH_MODE_SUBSTRING,
    SEARCH_MODE_TERMS,
    SOURCE_LANGUAGE_UNKNOWN,
    count_from_status_counts,
    count_review_rows,
    fetch_comment_occurrences,
    fetch_occurrence_fen,
    find_frequent_pending_warning,
    find_similar_translations,
    open_database_readonly,
    fetch_exact_translation_match_candidates,
    fetch_review_row_ids,
    fetch_review_rows,
    fetch_review_rows_page,
    fetch_review_status_by_id,
    fetch_translation_by_id,
    get_review_row_offset,
    get_review_status_counts,
    initialize_database,
    list_occurrence_files,
    quality_warning_flag,
    set_exact_translation_matches_verified,
    set_review_status_by_id,
    set_translation_verified_by_id,
    update_translation_by_id,
)
from .db_tools import (
    apply_automatic_rules_to_database,
    discard_unreviewed_translations,
    export_translations_to_csv,
)
from .editor_text import diff_spans, find_text_ranges, replace_all_text
from .glossario import (
    initialize_catalog_glossary,
    _default_substitutions_path,
    apply_automatic_substitutions,
    case_adjusted_replacement,
    find_glossary_matches,
    find_glossary_suggestions,
    glossary_default_scope,
    load_automatic_substitutions,
    load_interactive_substitutions,
    load_glossary_entry_details,
    versioned_rules,
    scope_matches,
    scope_languages,
)
from .app_paths import glossary_catalog_path
from .glossary_catalog import (
    GlossaryCatalog, GlossaryConflictError, GlossaryDuplicateError, GlossaryEntryDraft,
)
from .editor_common import (
    apply_writing_issue,
    DESTRUCTIVE_COLOR,
    DESTRUCTIVE_HOVER_COLOR,
    ERROR_TEXT_COLOR,
    MUTED_TEXT_COLOR,
    OK_TEXT_COLOR,
    ROW_COLOR,
    ROW_HOVER_COLOR,
    ROW_TEXT_COLOR,
    SELECTED_ROW_COLOR,
    SELECTED_ROW_TEXT_COLOR,
    WARNING_TEXT_COLOR,
    clamp_page,
    format_timestamp,
    local_index_for_offset,
    page_count as compute_page_count,
    page_offset,
    page_of_offset,
    preview,
    review_bookmark_hashes,
    review_bookmark_valid,
    row_identity_hash,
    row_index_for_id,
    window_safe_geometry,
)
from .editor_widgets import (
    SegmentedRows,
    attach_tooltip,
    flash_message,
    render_row_buttons,
    restore_sash,
    save_window_section,
)
from .glossary_editor import open_glossary_editor
from .history_window import HistoryWindow
from .repeated_edits_window import RepeatedEditsWindow
from . import prose_spellcheck
from .review_quality import (
    QUALITY_REPORT_HEADERS,
    build_quality_report_rows,
    evaluate_translation_quality,
    find_first_quality_warning,
    row_has_quality_warning,
    row_language_pair,
    row_quality_flag,
    row_quality_warnings,
)
from .settings import (
    read_writing_settings,
    change_disabled_writing_rules,
    notify_writing_settings_changed,
    writing_settings_revision,
    clear_editor_draft,
    get_editor_draft,
    load_settings,
    set_editor_draft,
    update_settings,
)
from .window_utils import bring_window_to_front, restore_or_maximize
from .personal_dictionary import PersonalDictionary
from .writing_controller import WritingController, get_shared_writing_assistant
from .writing_panel import WritingPanel
from .editor_undo import TextUndoHistory
from .writing_types import AssistantStatus, WritingRequest
from .verbal_agreement_bulk import VerbalPreviewCancelled, filter_verbal_preview
from .writing_metrics import is_valid_writing_action, record_writing_action
from .writing_protection import protect_text


# `ROW_COLOR` vem de `editor_common`, como o resto da paleta (22.9). Uma
# redefinicao local com o mesmo valor sobreviveu ate 2026-09-14 sombreando o
# import (ruff F811): o dia em que a paleta central mudasse, esta janela
# ficaria com a cor velha sem erro nenhum (ROADMAP 28.1).
VERIFIED_ROW_COLOR = ("#d1fae5", "#14532d")
VERIFIED_ROW_TEXT_COLOR = ("#065f46", "#d1fae5")
SUGGESTION_COLOR = ("#f8fafc", "#1f2937")
SUGGESTION_TEXT_COLOR = ("#111827", "#e5e7eb")
SUGGESTION_SELECTED_COLOR = ("#2563eb", "#1d4ed8")
PAGE_SIZE = 100
SEARCH_MODE_LABEL_TERMS = "Termos"
SEARCH_MODE_LABEL_SUBSTRING = "Trecho"
# A largura minima da janela e a SOMA dos minimos dos tres paineis, e nao um
# numero escolhido a parte (ROADMAP 22.10). Ela era 1120 contra 1176 de soma, e
# quem pagava a diferenca era sempre o mesmo painel: medido na janela real em
# 1120 px, o de sugestoes ficava com **109** dos 300 px que declara, e os seis
# botoes dele apareciam com 40 px dos 140 de que precisam — seis rotulos
# ilegiveis. Derivar a constante da soma e o que impede a conta de voltar a
# divergir quando um dos minimos mudar.
SASH_WIDTH = 8
LIST_PANE_MIN = 320
EDITOR_PANE_MIN = 520
# 308, e nao os 300 declarados antes: 300 e a largura do painel, e os seis
# botoes dele pedem 140 px cada em duas colunas — com os `padx` de 10/4 sobram
# 136, e todos os seis ficavam 4 px curtos. O numero e o `winfo_reqwidth` do
# painel montado, medido na janela real.
SUGGESTION_PANE_MIN = 308

# Quantas traducoes semelhantes o painel lista (ROADMAP 28.13, F30). Cinco e o
# que cabe sem rolagem sob os botoes; a consulta ja vem ordenada da mais
# parecida para a menos.
SIMILAR_PANEL_LIMIT = 5

# O painel de baixo contem o editor e as sugestoes: o minimo dele e o dos dois
# mais o divisor. Declarar 620 aqui (o que havia) autorizava arrastar o divisor
# da lista ate esmagar as sugestoes, mesmo com a janela larga.
BOTTOM_PANE_MIN = EDITOR_PANE_MIN + SASH_WIDTH + SUGGESTION_PANE_MIN
MAIN_PANE_PADX = 20
WRITING_RAIL_MIN = 42
MIN_WIDTH = LIST_PANE_MIN + SASH_WIDTH + BOTTOM_PANE_MIN + MAIN_PANE_PADX + SASH_WIDTH + WRITING_RAIL_MIN
MIN_HEIGHT = 680

# Largura PEDIDA pelo painel da lista na primeira abertura, quando ainda nao ha
# posicao de divisor gravada. E um pedido e nao uma garantia: numa janela
# estreita o `minsize` dos outros dois paineis vence, e a lista recua ate os 320
# dela — foi assim que a largura minima passou a fechar (ROADMAP 22.10).
LIST_PANE_DEFAULT = 400

# Quanto da mensagem transitoria do rodape cabe na fileira dos rotulos, medido
# na janela real na largura minima (ROADMAP 22.10). A faixa tem 1.144 px; o caso
# tipico gasta 700 deles com o "?" (32), o "Salvo" (31), o "Item n/N · par"
# (~200), as quatro contagens (389) e os `padx`, e o rascunho leva mais ~140 —
# sobram ~304 px, e a fonte da faixa gasta 5,66 px por caractere (48 caracteres
# tipicos medem 270 px).
#
# As duas mensagens de propagacao do editor passam disso (73 e 56 caracteres) e
# ficam com reticencias. E o certo: elas sao recibo de uma acao que o usuario
# acabou de confirmar num dialogo que ja dizia o efeito por extenso (garantia
# V1), e a contagem que fica — que este mesmo item protegeu — mostra o resultado.
MESSAGE_PREVIEW_CHARS = 52

# Rotulo do filtro de origem que nao filtra nada. Precisa ser diferente de
# `UNKNOWN_SOURCE_LABEL`: "Todos" traz a tabela inteira, "Não informado" traz so
# as linhas cuja origem ninguem declarou. Confundir os dois foi exatamente o que
# esta janela passou a existir para evitar.
SOURCE_FILTER_ALL = "Todos"

# O mesmo para o filtro por arquivo. O rotulo diz "arquivos" no plural porque este
# menu convive com o de origem na mesma barra, e dois "Todos" lado a lado nao
# dizem de que.
FILE_FILTER_ALL = "Todos os arquivos"

# Os filtros de status da lista: rotulo na tela -> filtro que o banco entende
# (ROADMAP 19, item 12). Um dicionario, e nao dois lugares (a lista de valores do
# botao segmentado e um `if/elif` traduzindo), porque era assim antes e acrescentar
# um filtro exigia mexer nos dois — esquecer um dava um botao que nao filtra nada.
#
# "Rejeitadas" e "Em duvida" sao RECORTES das pendentes, e a ordem na tela diz isso:
# elas vem depois de "Pendentes".
# O nome do status da linha aberta, em palavras (garantia F19, ROADMAP 22.9). A
# pendente nao tem rotulo: e o padrao, e escrever "Pendente" em toda linha faria
# o normal virar ruido e esconderia a excecao — a mesma regra da prioridade no
# editor de glossario e das contagens do rodape.
REVIEW_STATUS_LABELS = {
    REVIEW_STATUS_REJECTED: "Rejeitada",
    REVIEW_STATUS_DOUBT: "Em dúvida",
}

STATUS_FILTER_LABELS = {
    "Todas": "all",
    "Pendentes": "pending",
    "Rejeitadas": REVIEW_STATUS_REJECTED,
    "Em dúvida": REVIEW_STATUS_DOUBT,
    "Verificadas": "verified",
    # So as pendentes (garantia F28, ROADMAP 28.2): o aviso e sobre o texto
    # e nao sabe quem o revisou; sem o recorte, cada versao nova das
    # heuristicas devolveria a fila as linhas ja aprovadas. As verificadas
    # com aviso continuam alcancaveis pelo filtro "Verificadas" + F7, e o
    # relatorio "Exportar QA" continua levando todas.
    "Avisos QA": "pending_warnings",
}

# Pausa na digitacao que dispara a gravacao do rascunho. Eram 700 ms (ROADMAP 19,
# item 10): quem digita uma frase de comentario para varias vezes por mais de 700 ms
# — para pensar, para ler o original —, e cada parada custava uma releitura e uma
# regravacao do JSON inteiro. 2,5 s ainda salva antes de qualquer coisa que se possa
# perder (fechar a janela grava na hora) e reduz as gravacoes de uma revisao longa a
# uma fracao.
DRAFT_SAVE_DELAY_MS = 2500

# Quantos saltos a pilha do "voltar" guarda. Uma sessao de revisao dura horas e
# cada busca empilha um retrato; sem limite, a pilha cresce com a sessao. Cinquenta
# cobre qualquer ida-e-volta de concordancia — e o corte e pelo comeco, que e a
# parte a que ninguem mais volta.
HISTORY_STACK_LIMIT = 50

# Quantas ocorrencias o rodape do original mostra por extenso. **Uma**, e o numero
# saiu de uma captura de tela: com duas, o texto passava da linha do "Original:" e
# o Tk cortava o COMECO dele — o rotulo aparecia sem o "Lido em: cap01.pgn", e o
# que sobrava na tela era um "· comentário 2 | cap02.pgn ..." colado no rotulo,
# ilegivel. A posicao mostrada e a do arquivo que esta sendo lido, e as outras
# viram contagem — que e o que informa mesmo, porque editar ali muda todas.
OCCURRENCE_PREVIEW_LIMIT = 1

# Quantos originais a confirmacao da propagacao lista por extenso. Acima disso a
# lista deixa de ser legivel num dialogo e o que fica e a contagem — mas os
# primeiros ja mostram DO QUE se trata, que e o que a contagem sozinha nao diz.
PROPAGATION_PREVIEW_LIMIT = 8


# Os atalhos da janela, agrupados como o dialogo "Atalhos" os mostra (garantia
# F18, ROADMAP 22.8). Sao treze, e ate aqui **nenhum aparecia na interface**: nao
# ha menu, o CustomTkinter nao tem tooltip, e o README documentava tres. O
# criterio e do proprio projeto — "um atalho que ninguem descobre nao devolve a
# pagina a ninguem" (item 19.3) —, aplicado ate entao so ao botao "< Voltar".
#
# O caso extremo era o `Ctrl+B`: ele nao tem botao (o "B" da barra faz outra
# coisa), nao estava no README, e portanto nao tinha caminho de descoberta
# NENHUM — um recurso restaurado no item 4.1 que so quem lesse o fonte acharia.
#
# A sequencia do Tk vai junto de proposito: e ela que um teste compara com os
# binds reais da janela, e e o que impede a lista de envelhecer sozinha. Sem
# isso, esta tabela seria documentacao — a especie que fica errada em silencio.
# Quantas sugestoes tem tecla propria: `Alt+1` a `Alt+9` (ROADMAP 28.9). Nove
# porque e o que cabe numa fileira de digitos sem `Alt+10`.
ALT_SUGGESTION_KEYS = 9
# O lado da caixa de marcar da lista, em px (ROADMAP 28.9, item 3).
ROW_CHECKBOX_SIZE = 32

# Cada item e `(rotulo, sequencia, descricao)`; a sequencia pode ser UMA string
# ou uma tupla delas quando um rotulo cobre varias teclas ("Alt+1 a Alt+9").
KEYBOARD_SHORTCUTS = (
    (
        "Navegar",
        (
            ("Alt+←", "<Alt-Left>", "Linha anterior"),
            ("Alt+→", "<Alt-Right>", "Próxima linha"),
            ("Ctrl+PageUp", "<Control-Prior>", "Página anterior da lista"),
            ("Ctrl+PageDown", "<Control-Next>", "Próxima página da lista"),
            ("Alt+Backspace", "<Alt-BackSpace>", "Voltar ao ponto anterior"),
            ("F7", "<F7>", "Próxima ocorrência linguística; sem ocorrência ativa, próximo aviso QA"),
            ("Shift+F7", "<Shift-F7>", "Ocorrência linguística anterior"),
            ("F8", "<F8>", "Descrição textual da posição de xadrez"),
            ("Ctrl+F7", "<Control-F7>", "Outro aviso QA pendente mais frequente"),
        ),
    ),
    (
        "Buscar",
        (
            ("Ctrl+L", "<Control-l>", "Buscar na lista (troca a página)"),
            ("Ctrl+F", "<Control-f>", "Buscar dentro da tradução aberta"),
            ("F3", "<F3>", "Próxima ocorrência no texto"),
        ),
    ),
    (
        "Editar e gravar",
        (
            ("Ctrl+S", "<Control-s>", "Salvar"),
            ("Ctrl+Enter", "<Control-Return>", "Salvar e marcar como verificada"),
            (
                "Ctrl+Shift+Enter",
                "<Control-Shift-Return>",
                "Marcar como verificada e ir para a próxima",
            ),
            ("Ctrl+Z", "<Control-z>", "Desfazer"),
            ("Ctrl+Y", "<Control-y>", "Refazer"),
            ("Ctrl+B", "<Control-b>", "Negrito no trecho selecionado da tradução"),
            ("Ctrl+Shift+R", "<Control-R>", "Rejeitar e ir para a próxima"),
            ("Ctrl+Shift+D", "<Control-D>", "Pôr em dúvida e ir para a próxima"),
            (
                "Alt+1 a Alt+9",
                tuple(f"<Alt-Key-{n}>" for n in range(1, 10)),
                "Aplicar a sugestão de número N do painel",
            ),
            ("Ctrl+M", "<Control-m>", "Marcar (ou desmarcar) a linha aberta para o lote"),
        ),
    ),
    (
        "Ver",
        (
            ("Ctrl++", "<Control-plus>", "Aumentar a fonte dos dois textos"),
            ("Ctrl+=", "<Control-equal>", "Aumentar a fonte (teclado sem Shift)"),
            ("Ctrl+-", "<Control-minus>", "Diminuir a fonte dos dois textos"),
        ),
    ),
    (
        "Janelas",
        (
            ("Ctrl+H", "<Control-h>", "Histórico da tradução aberta"),
            ("Ctrl+K", "<Control-k>", "Abrir a paleta de comandos"),
            ("F1", "<F1>", "Esta lista de atalhos"),
        ),
    ),
)

# Os gestos de MOUSE ficam numa tabela propria, e nao no fim da de cima
# (ROADMAP 22.11). A razao e de teste, e vale registra-la: a parceria entre a
# lista e a janela e conferida nos dois sentidos, e o lado "todo bind aparece na
# lista" so consegue separar atalho de evento de ciclo de vida porque o Tk poe
# `Key` em toda sequencia de TECLA. Um `<Double-Button-1>` na mesma tupla ficaria
# fora dessa conferencia — listado e nunca verificado, que e a forma de
# envelhecer que a garantia F18 existe para impedir.
MOUSE_GESTURES = (
    ("Ctrl+roda", "Aumentar e diminuir a fonte dos dois textos"),
    ("Duplo clique numa sugestão", "Aplicar a sugestão na tradução"),
    ("Clique em \"Lido em:\"", "Todas as posições em que este comentário aparece"),
)


# O estado LIGADO do botao "B" (ROADMAP 22.8). Cores de outra familia que a do
# botao padrao, e diferentes nos dois temas — o par anterior era identico ao
# desligado no tema escuro. A borda e a segunda diferenca, e a que funciona para
# quem nao distingue os dois azuis.
BOLD_ACTIVE_COLOR = ("#1d4ed8", "#1e40af")
BOLD_ACTIVE_HOVER_COLOR = ("#1e40af", "#1d4ed8")
BOLD_ACTIVE_BORDER_COLOR = ("#bfdbfe", "#93c5fd")


def theme_button_colors():
    """`(fg_color, hover_color)` padrao do botao, lidos do TEMA.

    Transcrever os hexes do tema para restaurar um botao — que era o que o "B"
    fazia — congela a aparencia dele no tema que existia quando alguem copiou.
    Se a leitura falhar (um tema sem essas chaves), o par de fabrica do
    CustomTkinter 5.2.2 e melhor do que uma excecao no meio de um clique.
    """
    try:
        tema = ctk.ThemeManager.theme["CTkButton"]
        return tema["fg_color"], tema["hover_color"]
    except (AttributeError, KeyError, TypeError):  # pragma: no cover - tema exotico
        return ("#3B8ED0", "#1F6AA5"), ("#36719F", "#144870")


def source_filter_labels():
    return [SOURCE_FILTER_ALL, UNKNOWN_SOURCE_LABEL] + [nome for nome, _ in LANGUAGES]


def target_language_labels():
    return [nome for nome, _ in LANGUAGES]


def source_filter_code(label):
    """O que o rotulo do seletor de origem significa para o banco.

    Tres respostas diferentes, e o `None` e a que nao pode ser confundida com as
    outras duas: `None` nao filtra, `""` filtra pelas linhas sem origem
    declarada, e um codigo filtra por aquele idioma. Devolver `""` para "Todos"
    esconderia a tabela inteira menos as legadas.
    """
    if label == SOURCE_FILTER_ALL:
        return None
    if label == UNKNOWN_SOURCE_LABEL:
        return SOURCE_LANGUAGE_UNKNOWN
    for nome, codigo in LANGUAGES:
        if nome == label:
            return codigo
    return None


def target_language_code(label):
    for nome, codigo in LANGUAGES:
        if nome == label:
            return codigo
    return None


def occurrence_file_labels(paths):
    """`{rotulo: caminho}` — nome curto e UNICO para cada arquivo do menu.

    O banco guarda o caminho inteiro (e a chave da ocorrencia), e o caminho
    inteiro nao cabe num menu de 200 pixels. O que o tradutor chama de capitulo e
    o nome do arquivo, entao e ele que aparece.

    Quando dois caminhos tem o mesmo nome, o rotulo ganha a pasta imediata: sem
    isso, `Livro A/cap01.pgn` e `Livro B/cap01.pgn` viriam como duas opcoes com o
    mesmo texto, e escolher uma seria sorteio. Se a pasta tambem repetir — duas
    arvores com a mesma estrutura —, o rotulo passa a ser o caminho inteiro, feio
    e correto.

    A ordem de entrada e preservada: ela vem ordenada por nome de arquivo do
    banco, que e a ordem em que capitulo se le.
    """
    repetidos = Counter(os.path.basename(caminho) for caminho in paths)
    rotulos = {}
    for caminho in paths:
        nome = os.path.basename(caminho) or caminho
        rotulo = nome
        if repetidos[nome] > 1:
            pasta = os.path.basename(os.path.dirname(caminho))
            rotulo = f"{pasta}/{nome}" if pasta else caminho
        if rotulo in rotulos:
            rotulo = caminho
        rotulos[rotulo] = caminho
    return rotulos


def format_occurrence_context(occurrences, total):
    """"Onde este comentario foi lido", para o rodape do original.

    Vazio quando nao ha ocorrencia — que e o estado de toda linha gravada antes
    desta versao (ROADMAP 18) e o de toda linha importada por CSV. Um rotulo fixo
    dizendo "sem arquivo" apareceria em 201.607 linhas do banco real e nao
    informaria nada.

    As posicoes que nao cabem viram contagem, e a contagem diz que a traducao e a
    mesma nelas: e a informacao que muda o que o revisor faz. Cabe UMA por vez —
    ver `OCCURRENCE_PREVIEW_LIMIT` para o que a tela fez com duas.

    **Um localizador por posicao, e nao dois.** O lance e o que um leitor de xadrez
    usa para achar o comentario no PGN; o indice do comentario e a ordem da
    extracao, que ninguem ve em lugar nenhum — ele entra so quando nao ha lance
    (um comentario antes do primeiro lance da partida). Levar os dois somava ~90 px
    a uma linha que ja estourava.
    """
    if not occurrences:
        return ""

    partes = []
    for source_file, game_index, comment_index, move_number in occurrences:
        pedaco = os.path.basename(source_file) or source_file
        if game_index:
            pedaco += f" · partida {game_index}"
        if move_number:
            pedaco += f" · lance {move_number}"
        else:
            pedaco += f" · comentário {comment_index}"
        partes.append(pedaco)

    texto = "Lido em: " + " | ".join(partes)
    restantes = total - len(occurrences)
    if restantes > 0:
        plural = "posição" if restantes == 1 else "posições"
        texto += f" · e mais {restantes} {plural} (a mesma tradução)"
    return texto


def format_occurrence_lines(occurrences):
    """Uma linha por posicao, para a janela que as mostra TODAS (ROADMAP 22.11).

    Diferente de `format_occurrence_context` em tres coisas, e cada uma vem de a
    janela nao ter o aperto de largura do rodape: o caminho vem INTEIRO (e o que
    distingue dois capitulos com o mesmo nome de arquivo em pastas diferentes), o
    lance e o indice do comentario aparecem juntos, e nada e resumido em
    contagem.

    Pura, para poder ser conferida sem abrir janela.
    """
    linhas = []
    for source_file, game_index, comment_index, move_number in occurrences:
        pedaco = source_file or "(sem arquivo)"
        if game_index:
            pedaco += f" · partida {game_index}"
        if move_number:
            pedaco += f" · lance {move_number}"
        pedaco += f" · comentário {comment_index}"
        linhas.append(pedaco)
    return linhas


def format_propagation_confirmation(translation, candidates, limit=PROPAGATION_PREVIEW_LIMIT):
    """A pergunta da verificacao em massa, por ORIGINAL (garantia V1).

    A mensagem antiga era um aviso depois do fato: "N iguais também verificadas".
    "Iguais" descreve as traducoes, e e justamente por isso que ela nao alarmava
    ninguem — o que esta sendo dado por revisado sao N originais DIFERENTES, cada
    um com um texto que o usuario nao leu.

    O caso que isto existe para pegar e o das traducoes curtas: se o tradutor
    verteu "Checkmate." errado como "Empate.", verificar o "Draw." -> "Empate."
    legitimo marca a linha errada junto. Com os originais na tela, quem revisa ve
    "Checkmate." na lista e responde "Nao".
    """
    linhas = [
        f"Esta tradução também está gravada para {len(candidates)} "
        f"original(is) diferente(s), ainda não verificado(s):",
        "",
        f'  Tradução: "{preview(translation, 90)}"',
        "",
        "Originais que seriam marcados como verificados:",
    ]
    for _row_id, original in candidates[:limit]:
        linhas.append(f'  - "{preview(original, 90)}"')
    if len(candidates) > limit:
        linhas.append(f"  ... e mais {len(candidates) - limit}.")
    linhas.extend(
        [
            "",
            "Marcar todos como verificados?",
            "Não: verifica só a linha aberta.",
        ]
    )
    return "\n".join(linhas)


def safe_geometry(win, geometry):
    return window_safe_geometry(win, geometry, MIN_WIDTH, MIN_HEIGHT)


def row_label(row):
    """As tres linhas de um item da lista (ROADMAP 19, item 4).

    A primeira linha carrega o que decide se vale abrir a linha, e nada mais: o
    status, o id, o **marcador de aviso QA** e o **idioma de origem**. Os dois
    ultimos faltavam, e cada um por um motivo diferente:

    - sem o marcador, achar as linhas com aviso exigia trocar o filtro para
      "Avisos QA" — e ai a lista deixava de mostrar o resto da obra, que e
      justamente o contexto de quem revisa;
    - sem a origem, em "Origem: Todos" nao havia como saber de que lingua a linha
      veio sem carrega-la. O rodape diz, mas so depois de clicar.

    O marcador sai da COLUNA materializada, e nao de reavaliar o texto: e a mesma
    resposta que o filtro usa (garantia R6). Uma linha que nao traz a coluna — as
    tuplas de sete campos — nao ganha marcador nenhum, em vez de ganhar "sem
    aviso", que seria uma afirmacao que ninguem fez.
    """
    status = "OK" if len(row) > 3 and row[3] == 1 else "PEND"
    aviso = " ⚠ QA" if row_quality_flag(row) == 1 else ""
    origem, _destino = row_language_pair(row)
    idioma = f"  {language_label(origem)}" if origem is not None else ""
    return (
        f"{status}  #{row[0]}{aviso}{idioma}\n"
        f"O: {preview(row[1], 54)}\n"
        f"T: {preview(row[2], 54)}"
    )


def row_color(row):
    if len(row) > 3 and row[3] == 1:
        return VERIFIED_ROW_COLOR
    return ROW_COLOR


def row_text_color(row):
    if len(row) > 3 and row[3] == 1:
        return VERIFIED_ROW_TEXT_COLOR
    return ROW_TEXT_COLOR


def _row_verified(row):
    return row[3] if len(row) > 3 else 0


def _pending_quality_warning(row, verified):
    return row_has_quality_warning(row) and verified != 1


def _verified_message(propagated):
    if propagated:
        return f"Verificada; {propagated} outro(s) original(is) também verificado(s)"
    return "Marcada como verificada"


def _list_tools_label(collapsed, filtros, marcadas):
    """O rotulo do botao que abre e fecha o quadro de filtros e acoes."""
    partes = ["Filtros e ações"]
    if filtros:
        partes.append(f"{filtros} filtro" + ("s" if filtros > 1 else ""))
    if marcadas:
        partes.append(f"{marcadas} marcada" + ("s" if marcadas > 1 else ""))
    seta = "▸" if collapsed else "▾"
    return f"{seta}  " + " · ".join(partes)


def _writing_scope_applies(scope, source, target, whole_book):
    """O termo de glossario vale para o texto conferido: a linha aberta, ou o livro inteiro."""
    if whole_book:
        return scope_languages(scope)[1] in {"", target}
    return scope_matches(scope, source, target)


def _writing_idle_status(enabled):
    if enabled:
        return AssistantStatus("starting", "spelling_only", "Carregando dicionário / analisando texto")
    return AssistantStatus("stopped", "unavailable", "Revisão linguística desativada")


def _overlaps_protected(issue, protected):
    return any(r.start < issue.end and issue.start < r.end for r in protected.ranges)


class EditorState:
    """Estado mutavel da janela de edicao, em atributos.

    Antes cada um destes campos era um dict de um item so, lido e escrito pelo
    indice: `page_index = {...}` e depois `page_index[...]` em toda parte.
    Isso nao era estilo: as dezenas de funcoes aninhadas de
    `open_translation_editor` precisam ESCREVER no estado compartilhado, e uma
    atribuicao simples dentro de uma funcao aninhada cria uma variavel local em
    vez de alterar a de fora. O dict contornava isso porque mutar um objeto nao
    e atribuir a um nome.

    Um objeto com atributos resolve o mesmo problema sem o ruido do
    `["value"]`, e — o que importa mais — deixa o estado da janela declarado num
    lugar so, em vez de espalhado por onze linhas soltas no meio da construcao
    da interface. E o primeiro passo para a janela virar uma classe (item 3.1
    do ROADMAP): quando as funcoes aninhadas virarem metodos, este estado ja
    esta reunido.
    """

    def __init__(self, font_size=12):
        # Paginacao e contagens da lista.
        self.rows = []
        self.total_rows = 0
        self.page_index = 0
        self.status_counts = {"total": 0, "pending": 0, "verified": 0, "qa": 0}
        self.active_search = ""

        # Selecao.
        self.selected_index = None
        self.selected_suggestion = None
        # Selecao em LOTE (ROADMAP 19, item 9), por id: ela sobrevive a trocar de
        # pagina, que e o que torna "exportar so a selecao" util — juntar 30 linhas
        # de tres paginas e o caso real de quem prepara uma entrega.
        self.selected_ids = set()

        # Edicao em andamento. `loading` suprime o marcador de "nao salvo"
        # enquanto o proprio programa preenche os campos.
        self.dirty = False
        self.loading = False
        self.draft_save_after = None

        # Aparencia e busca dentro do texto.
        self.font_size = font_size
        self.bold_view = False
        self.current_find_match = None

        # Pilha do "voltar" (ROADMAP 19, item 3). Cada item e um retrato do que a
        # janela mostrava antes de um SALTO — a linha aberta e os filtros que a
        # traziam —, e nao so o id: usar a busca como concordancia troca a lista, e
        # voltar para um id que a busca nova nao contem nao e voltar.
        self.history_stack = []

        # Os filtros que a ULTIMA consulta da lista usou, gravados por
        # `reload_rows`. E daqui que sai o retrato do "voltar", e nao dos
        # seletores: cada seletor chama o seu comando com o widget ja no valor
        # NOVO, entao ler o widget gravava para onde o usuario estava indo
        # (garantia F13, ROADMAP 22.3).
        self.applied_view = {}


class TranslationEditor:
    """A janela de edicao de traducoes.

    Era uma funcao de 2.2 mil linhas com 86 funcoes aninhadas, todas presas ao
    mesmo escopo de closure: mudar qualquer coisa exigia ler o arquivo inteiro
    para saber o que estava no escopo, e escrever no estado compartilhado so
    funcionava por meio de dicts de um item so. Os nomes agora sao atributos e as
    funcoes sao metodos (ROADMAP 3.1).

    A conversao nao mudou comportamento nenhum: cada funcao virou metodo com o
    mesmo corpo. O estado ja tinha sido reunido em `EditorState` na etapa 1, que
    e o que tornou este passo viavel.
    """

    def __init__(self, app, source_file=None, status_filter=None, target_language=None, source_language=None):
        """`source_file`/`status_filter`/`target_language` abrem a janela ja
        filtrada — o "Revisar as pendentes desta execucao" da janela principal
        (ROADMAP 28.10). Sem eles, a janela abre como da ultima vez, que e o que
        sempre fez."""
        self.app = app
        self.initial_target_language = target_language
        self.initial_source_language = source_language
        self.initial_status_filter = status_filter
        self.build_state()
        self.build_list_pane()
        self.build_editor_pane()
        self.build_suggestion_pane()
        self.build_status_bar()
        self.suggestions_collapsed = self.editor_settings.get("suggestions_collapsed") is True
        if self.suggestions_collapsed:
            self.bottom_pane.forget(self.sugg_frame)
        self.update_suggestion_toggle()
        self.build_writing_panel()
        self.connect_events()
        # Depois de `build_list_pane`, que cria os seletores de origem e destino:
        # o recorte do glossario depende dos dois (garantia S11).
        self.glossary = self.load_scoped_interactive_glossary()
        self.automatic_glossary = self.load_scoped_automatic_glossary()
        # Antes da primeira pagina: o filtro por arquivo participa da consulta que
        # a carrega, e restaurar a escolha depois faria a janela abrir na lista
        # inteira e recarregar em seguida.
        self.refresh_file_filter(
            restore=source_file or self.editor_settings.get("file_filter")
        )
        self.load_first_page()

    def read_theme_colors(self):
        """As cores que o Tk puro usa, no tema de agora.

        Os widgets do CustomTkinter recebem pares `("claro", "escuro")` e trocam
        sozinhos quando o tema muda. Estes aqui nao: os tres `PanedWindow`, os
        dois `tk.Text`, as tags deles e as bordas sao Tk puro, e recebem UMA cor
        — a escolhida no instante em que sao configurados.

        Por isso elas ficam reunidas num metodo, e nao espalhadas por dois
        `build_*`: o programa roda em `set_appearance_mode("System")`, o Windows
        troca de tema sozinho ao anoitecer, e `apply_theme_colors` precisa saber
        onde estao todas para reaplica-las (garantia F18, ROADMAP 22.8).
        """
        escuro = ctk.get_appearance_mode() == "Dark"

        def cor(no_escuro, no_claro):
            return no_escuro if escuro else no_claro

        self.pane_bg = cor("#2b2b2b", "#d1d5db")
        self.text_bg = cor("#111827", "#f9fafb")
        self.text_fg = cor("#e5e7eb", "#111827")
        self.text_border = cor("#374151", "#d1d5db")
        # A borda de quem tem o foco do teclado. Ela e a unica cor daqui que nao
        # existia: sem ela, o anel do container tinha a MESMA cor com e sem foco.
        self.focus_border = cor("#60a5fa", "#1d4ed8")
        self.highlight_bg = cor("#7c5800", "#fff3bf")
        self.highlight_fg = cor("#fef3c7", "#111827")
        self.find_bg = cor("#334155", "#fde68a")
        self.find_fg = cor("#f8fafc", "#111827")
        self.current_find_bg = cor("#ea580c", "#fb923c")
        # Onde a sugestao SELECIONADA vai bater (ROADMAP 28.9, item 2): o azul
        # do botao selecionado no painel, para o trecho no texto e o item na
        # lista serem visivelmente a mesma coisa. Branco sobre ele da 5,2:1 no
        # claro e 6,7:1 no escuro — os mesmos pares da linha selecionada.
        self.selected_hit_bg = cor("#1d4ed8", "#2563eb")
        self.selected_hit_fg = "#ffffff"
        # Texto ESCURO sobre o laranja, nos dois temas (ROADMAP 22.9). Era branco,
        # e branco sobre laranja da 2,3:1 no claro e 3,6:1 no escuro — as duas
        # reprovadas. `#111827` da 7,8:1 e 5,0:1. Quem muda e a cor do TEXTO, e nao
        # a do fundo: o fundo e o que distingue a ocorrencia atual das outras, e
        # escurece-lo o bastante para o branco passar apagaria essa diferenca.
        self.current_find_fg = "#111827"
        # As duas cores do diff da previa (ROADMAP 19, item 5). Vermelho e verde
        # apagados, e nao os saturados: o que se le ali e texto, e um fundo forte
        # atras de uma frase inteira e ilegivel.
        self.diff_removed_bg = cor("#7f1d1d", "#fecaca")
        self.diff_added_bg = cor("#14532d", "#bbf7d0")
        # O sublinhado do corretor de prosa (ROADMAP 26). Sublinhado e nao fundo:
        # a marca cai sobre uma palavra ISOLADA no meio da revisao, e pintar o
        # fundo dela competiria com o realce do glossario e o da busca, que sao
        # dois fundos ja disputando a mesma caixa. A cor tem contraste sobre o
        # fundo do texto nos dois temas (5,0:1 no escuro, 5,9:1 no claro).
        self.spell_error_fg = cor("#fca5a5", "#b91c1c")
        self.grammar_error_fg = cor("#93c5fd", "#1d4ed8")

    def apply_theme_colors(self, _mode=None):
        """Reaplica as cores do Tk puro. Chamada pelo rastreador de tema do CTk.

        Recebe o modo como argumento porque e assim que o rastreador chama, e o
        ignora: `read_theme_colors` pergunta ao proprio CustomTkinter, que e a
        mesma resposta e uma fonte a menos.

        Sai calada se a janela ja morreu — o rastreador guarda o callback numa
        lista de classe, e uma janela fechada nao pode virar erro na proxima
        troca de tema.
        """
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:  # pragma: no cover - interpretador ja sem Tk
            return

        self.read_theme_colors()
        for pane in (self.main_pane, self.bottom_pane, self.texts_pane):
            pane.configure(bg=self.pane_bg)

        for texto in (self.orig_text, self.trans_text):
            texto.configure(
                bg=self.text_bg, fg=self.text_fg, insertbackground=self.text_fg
            )
            texto.tag_configure(
                "glossary_hit",
                background=self.highlight_bg,
                foreground=self.highlight_fg,
            )
            texto.tag_configure(
                "find_match", background=self.find_bg, foreground=self.find_fg
            )
            texto.tag_configure(
                "glossary_selected",
                background=self.selected_hit_bg,
                foreground=self.selected_hit_fg,
            )
            texto.tag_configure(
                "find_current",
                background=self.current_find_bg,
                foreground=self.current_find_fg,
            )
            texto.tag_configure(
                "spell_error", foreground=self.spell_error_fg, underline=True
            )
            texto.tag_configure("writing_spelling", foreground=self.spell_error_fg, underline=True)
            texto.tag_configure("writing_grammar", foreground=self.grammar_error_fg, underline=True)
            self.paint_focus_border(texto, texto is self.focused_text)

        # A borda "neutra" do campo de nota e `text_border`, entao ela tambem
        # mudou de cor (garantia F10 continua valendo: quem manda na cor e o
        # status).
        self.update_review_status_label()
        if getattr(self, "board_canvas", None) is not None:
            self.board_canvas.apply_theme(ctk.get_appearance_mode())

    def paint_focus_border(self, texto, com_foco):
        """Pinta o anel do container do texto conforme ele tem ou nao o foco.

        Quem recebe o foco do teclado e o `tk.Text`; quem desenha a borda visivel
        e o `tk.Frame` em volta dele. Por isso o bind fica num e o efeito no
        outro — e por isso o `highlightcolor` do proprio Text nao resolveria.
        """
        cor = self.focus_border if com_foco else self.text_border
        try:
            texto.master.configure(highlightbackground=cor, highlightcolor=cor)
        except tk.TclError:  # pragma: no cover - widget ja destruido
            pass

    def build_state(self):
        """Estado da janela, variaveis de controle e fontes."""
        # Antes de qualquer widget: os `build_*` leem estas cores.
        self.read_theme_colors()
        # Qual dos dois textos tem o foco, para a troca de tema saber qual anel
        # repintar de qual cor.
        self.focused_text = None
        # O destino comeca no que a janela principal tem selecionado — que e o
        # que esta janela sempre fez — mas deixa de estar preso a ele: o seletor
        # abaixo permite trocar sem fechar o editor.
        self.lang = self.initial_target_language or self.app.target_language.get()

        self.win = ctk.CTkToplevel(self.app.root)
        self.win.title(f"Editar traduções ({self.lang})")
        self.win.geometry("1280x760")
        # As mesmas constantes que `safe_geometry` usa. Escritos a mao aqui, os
        # dois numeros eram uma segunda fonte da largura minima — e foi por ela
        # que a soma dos paineis pode divergir sem ninguem notar.
        self.win.minsize(MIN_WIDTH, MIN_HEIGHT)

        self.settings = load_settings()
        self.editor_settings = self.settings.get("editor", {})
        if not isinstance(self.editor_settings, dict):
            self.editor_settings = {}

        # Restaurar a geometria salva OU maximizar — nunca as duas, que era o que
        # estava escrito aqui e fazia a restauracao perder sempre (o maximizar e
        # agendado e roda depois). Ver `restore_or_maximize`.
        saved_geometry = self.editor_settings.get("geometry")
        if isinstance(saved_geometry, str) and saved_geometry:
            saved_geometry = safe_geometry(self.win, saved_geometry)
        restore_or_maximize(self.win, self.app.root, saved_geometry)

        self.row_buttons = []
        self.row_checkboxes = []
        # Quantas posicoes tem a linha aberta. Decide se o rodape da procedencia
        # e clicavel (ROADMAP 22.11).
        self.origin_occurrences = 0
        # `{rotulo do menu: caminho no banco}`. Refeito a cada troca de par, e nao
        # a cada consulta: agrupar as ocorrencias por arquivo custa O(ocorrencias),
        # e faze-lo por tecla digitada seria a regressao de R5 que o proprio filtro
        # veio evitar.
        self.file_options = {}
        saved_font_size = self.editor_settings.get("font_size", 12)
        if not isinstance(saved_font_size, int):
            saved_font_size = 12
        self.state = EditorState(font_size=max(9, min(24, saved_font_size)))
        self.review_session = ReviewSession()
        self.current = {
            "id": None,
            "orig": "",
            "trans": "",
            "saved_trans": "",
            "created_at": "",
            "updated_at": "",
            "verified_at": "",
            "source_language": "",
            "target_language": "",
            # Status de revisao e nota da linha aberta (ROADMAP 19, item 12).
            "review_status": REVIEW_STATUS_PENDING,
            "reviewer_note": "",
            # True quando o texto exibido difere do banco apenas por causa das regras
            # automaticas, sem o usuario ter digitado nada. Nesse estado a gravacao
            # silenciosa (a que acontece ao navegar) e suprimida: so uma acao
            # deliberada altera o banco (garantia R1 da SPEC.md).
            "auto_only": False,
        }
        # O glossario desta janela e o recorte do PAR dela (garantia S11), e nao
        # o do app: a lista do app e o arquivo inteiro. Carregado depois de
        # `self.lang` e dos seletores existirem — ver `scoped_languages`.
        self.glossary = self.app.glossary_substitutions
        self.automatic_glossary = []
        self._prose_glossary_key = None
        self._prose_glossary_vocabulary = frozenset()
        self.current_suggestions = []
        self.suggestion_buttons = []
        self.search_text = tk.StringVar(master=self.win, value="")
        self.editor_find_text = tk.StringVar(master=self.win, value="")
        self.editor_replace_text = tk.StringVar(master=self.win, value="")
        self.editor_case_sensitive = tk.BooleanVar(master=self.win, value=False)
        self.go_page_text = tk.StringVar(master=self.win, value="")
        self.go_id_text = tk.StringVar(master=self.win, value="")
        self.reviewer_note_text = tk.StringVar(master=self.win, value="")
        self.body_font = tkfont.Font(family="Segoe UI", size=self.state.font_size)
        self.body_bold_font = tkfont.Font(family="Segoe UI", size=self.state.font_size, weight="bold")
        self.row_font = ctk.CTkFont(family="Segoe UI", size=11)
        self.suggestion_font = ctk.CTkFont(size=11)

        if not hasattr(self.app, "glossary_change_callbacks"):
            self.app.glossary_change_callbacks = []

        self.win.columnconfigure(0, weight=1)
        self.win.rowconfigure(0, weight=1)


    def build_list_pane(self):
        """Painel esquerdo: paginacao, busca, filtros e a lista."""
        self.main_pane = tk.PanedWindow(
            self.win,
            orient=tk.HORIZONTAL,
            sashwidth=SASH_WIDTH,
            sashrelief=tk.FLAT,
            bd=0,
            bg=self.pane_bg,
        )
        self.main_pane.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 6))

        self.list_frame = ctk.CTkFrame(
            self.main_pane, corner_radius=8, width=LIST_PANE_DEFAULT
        )
        self.main_pane.add(self.list_frame, minsize=LIST_PANE_MIN)
        self.list_frame.columnconfigure(0, weight=1)
        # A lista e a unica que cresce. Na linha 5 fica o botao "Filtros e acoes" e
        # na 6 o quadro que ele recolhe, com os idiomas, o arquivo e a selecao em
        # lote (`build_list_tools`).
        self.list_frame.rowconfigure(7, weight=1)

        self.header = ctk.CTkFrame(self.list_frame, fg_color="transparent")
        self.header.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        self.header.columnconfigure(1, weight=1)
        ctk.CTkLabel(self.header, text="Traduções", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, sticky="w"
        )
        self.page_label = ctk.CTkLabel(self.header, text="", anchor="e")
        self.page_label.grid(row=0, column=1, sticky="e", padx=(8, 0))

        self.page_nav = ctk.CTkFrame(self.list_frame, fg_color="transparent")
        self.page_nav.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.page_nav.columnconfigure(1, weight=1)
        self.btn_page_prev = ctk.CTkButton(self.page_nav, text="< Página", width=92)
        self.btn_page_prev.grid(row=0, column=0, sticky="w", padx=(0, 6))
        # O "voltar" fica entre as duas viradas de pagina, e nao na barra de
        # salto (ROADMAP 22.10). A razao e medida, e nao estetica: na barra de
        # salto ele era o que fazia a fileira pedir 406 px, e `grid` distribui a
        # falta entre TODAS as colunas — a sobra caia nos dois campos de digitar,
        # que ficavam com **11 px** (o da pagina) e 29 px (o do id) com o divisor
        # no minimo, e com 51 px mesmo na largura padrao do painel. Fora dali, os
        # mesmos campos medem 54 e 72 px no minimo.
        #
        # A decisao do 19.3 — que o "voltar" precisa de botao, e nao so do
        # `Alt+Backspace` — continua de pe: ele continua visivel, e agora ao lado
        # das outras duas setas, que e o que ele tambem e.
        self.btn_go_back = ctk.CTkButton(self.page_nav, text="< Voltar", width=76)
        self.btn_go_back.grid(row=0, column=1, padx=6)
        self.btn_page_next = ctk.CTkButton(self.page_nav, text="Página >", width=92)
        self.btn_page_next.grid(row=0, column=2, sticky="e", padx=(6, 0))

        self.search_bar = ctk.CTkFrame(self.list_frame, fg_color="transparent")
        self.search_bar.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.search_bar.columnconfigure(0, weight=1)
        # O placeholder fica, e nao vira rotulo: o botao "Buscar" ao lado ja
        # nomeia o campo, e o que este texto acrescenta e o ESCOPO da busca —
        # informacao de quem esta comecando, nao de quem usa a janela o dia
        # inteiro. Ele nao aparece hoje (ver `find_bar`, garantia F17), e voltaria
        # sozinho se o CustomTkinter corrigir a comparacao. Um rotulo permanente
        # com esta frase custaria ~230 px numa coluna de 320 px de minimo.
        self.search_entry = ctk.CTkEntry(
            self.search_bar,
            textvariable=self.search_text,
            placeholder_text="Buscar no original ou tradução",
        )
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.btn_search = ctk.CTkButton(self.search_bar, text="Buscar", width=82)
        self.btn_search.grid(row=0, column=1, padx=(0, 6))
        # "Limpar busca", e nao "Limpar": a janela tinha TRES botoes escritos
        # "Limpar" fazendo tres coisas diferentes — este, o da selecao em lote e
        # o do status de revisao, que GRAVA no banco (ROADMAP 22.10). Um rotulo
        # que nao carrega o objeto obriga a deduzi-lo da posicao, e a posicao e
        # justamente o que muda quando a janela e reorganizada.
        self.btn_clear_search = ctk.CTkButton(
            self.search_bar, text="Limpar busca", width=100
        )
        self.btn_clear_search.grid(row=0, column=2)

        # As duas buscas nao sao a mesma coisa e nenhuma serve para tudo, entao a
        # escolha e do usuario e fica a vista (garantia R8):
        #   Termos  — indexado, custa o tamanho da pagina, casa palavra inteira
        #   Trecho  — varre a tabela, mas acha qualquer pedaco literal
        self.search_mode_segment = ctk.CTkSegmentedButton(
            self.search_bar,
            values=[SEARCH_MODE_LABEL_TERMS, SEARCH_MODE_LABEL_SUBSTRING],
        )
        saved_mode = self.editor_settings.get("search_mode", SEARCH_MODE_LABEL_TERMS)
        if saved_mode not in {SEARCH_MODE_LABEL_TERMS, SEARCH_MODE_LABEL_SUBSTRING}:
            saved_mode = SEARCH_MODE_LABEL_TERMS
        self.search_mode_segment.set(saved_mode)
        self.search_mode_segment.grid(
            row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0)
        )

        self.jump_bar = ctk.CTkFrame(self.list_frame, fg_color="transparent")
        self.jump_bar.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 8))
        self.jump_bar.columnconfigure(1, weight=1)
        self.jump_bar.columnconfigure(4, weight=1)
        ctk.CTkLabel(self.jump_bar, text="Página").grid(row=0, column=0, sticky="w")
        self.page_entry = ctk.CTkEntry(self.jump_bar, textvariable=self.go_page_text, width=64)
        self.page_entry.grid(row=0, column=1, sticky="ew", padx=(6, 4))
        self.btn_go_page = ctk.CTkButton(self.jump_bar, text="Ir", width=46)
        self.btn_go_page.grid(row=0, column=2, padx=(0, 10))
        ctk.CTkLabel(self.jump_bar, text="ID").grid(row=0, column=3, sticky="w")
        self.id_entry = ctk.CTkEntry(self.jump_bar, textvariable=self.go_id_text, width=82)
        self.id_entry.grid(row=0, column=4, sticky="ew", padx=(6, 4))
        self.btn_go_id = ctk.CTkButton(self.jump_bar, text="Ir", width=46)
        self.btn_go_id.grid(row=0, column=5)

        # Duas fileiras de tres, e nao uma de seis: numa coluna de 300 px cada
        # segmento ficava com ~50 px e todos os seis rotulos saiam cortados
        # ("oda", "endente", "m dúvic"). Um menu caberia numa fileira, mas
        # esconderia as opcoes e poria dois cliques em cada troca de filtro.
        self.status_segment = SegmentedRows(
            self.list_frame,
            values=list(STATUS_FILTER_LABELS),
            per_row=3,
        )
        saved_status = self.initial_status_filter or self.editor_settings.get(
            "status_filter", "Todas"
        )
        if saved_status not in STATUS_FILTER_LABELS:
            saved_status = "Todas"
        self.status_segment.set(saved_status)
        self.status_segment.grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 6))

        self.build_list_tools()
        self.build_language_bar()
        self.build_batch_bar()
        self.update_list_tools()

        self.rows_frame = ctk.CTkScrollableFrame(self.list_frame, height=420)
        self.rows_frame.grid(row=7, column=0, sticky="nsew", padx=10, pady=(0, 10))

    def build_list_tools(self):
        """O botao "Filtros e acoes" e o quadro que ele abre e fecha.

        Medido na tela de 1360x768 do usuario, com a janela no tamanho minimo
        (1355x680): o painel tem 538 px de altura, as doze fileiras de controles
        empilhadas levavam ~430 e a lista mostrava UMA linha e meia. As cinco
        fileiras que vao para ca (idiomas, arquivo, as duas ferramentas do
        arquivo e as duas da selecao em lote) sao as de uso raro: mudam uma vez
        por livro, nao uma vez por linha.

        Nasce FECHADO, como o tabuleiro e as semelhantes, e o estado e lembrado.
        Um filtro escondido que corta a lista sem aviso seria pior do que a falta
        de espaco, entao o rotulo diz quantos filtros estao ativos e quantas
        linhas estao marcadas — as caixas de marcar continuam na lista, e quem
        marca com o quadro fechado ve a contagem subir no botao.
        """
        self.list_tools_collapsed = bool(
            self.editor_settings.get("list_tools_collapsed", True)
        )
        self.list_tools_toggle = ctk.CTkButton(
            self.list_frame, text="", anchor="w", command=self.toggle_list_tools
        )
        self.list_tools_toggle.grid(row=5, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.list_tools = ctk.CTkFrame(self.list_frame, fg_color="transparent")
        self.list_tools.grid(row=6, column=0, sticky="ew")
        self.list_tools.columnconfigure(0, weight=1)

    def toggle_list_tools(self):
        self.list_tools_collapsed = not self.list_tools_collapsed
        self.update_list_tools()
        self.save_editor_settings()

    def active_list_filter_count(self):
        """Os filtros do quadro recolhivel que estao cortando a lista agora.

        O destino nao conta: ele nunca e "todos" — a janela edita um idioma de
        destino por vez —, entao nao ha estado "sem filtro" para comparar.
        """
        ativos = 0
        if self.source_menu.get() != SOURCE_FILTER_ALL:
            ativos += 1
        if self.selected_source_file():
            ativos += 1
        return ativos

    def update_list_tools(self):
        """Abre ou fecha o quadro e reescreve o rotulo do botao."""
        texto = _list_tools_label(
            self.list_tools_collapsed, self.active_list_filter_count(), len(self.state.selected_ids)
        )
        # So mexe no widget quando algo mudou. Esta funcao roda a cada recarga e
        # a cada marcacao, e o `configure(text=)` de um CTkButton redesenha o
        # botao e refaz a geometria do painel mesmo com o texto igual — nos
        # testes do lote do assistente de escrita isso custou ~3 s por teste.
        if self.list_tools_toggle.cget("text") != texto:
            self.list_tools_toggle.configure(text=texto)
        aberto = bool(self.list_tools.winfo_manager())
        if self.list_tools_collapsed and aberto:
            self.list_tools.grid_remove()
        elif not self.list_tools_collapsed and not aberto:
            self.list_tools.grid()

    def build_batch_bar(self):
        """A barra da selecao em lote, entre os filtros e a lista.

        Fica ai porque e onde ela se explica: as acoes valem para o que esta
        marcado NA LISTA, e a lista comeca logo abaixo. No rodape da janela ela
        ficaria junto das acoes da linha ABERTA, e as duas seriam confundidas —
        "Marcar como verificada" e "Marcar selecionadas" fazem coisas diferentes.

        **Duas fileiras e `grid`, e nao uma fileira e `pack`** (ROADMAP 22.10).
        Medido na janela real com o divisor no minimo da lista (320 px, que da
        300 uteis): a fileira unica pedia 435 px, o "Verificar" aparecia com 25
        dos seus 80 e o "Exportar" comecava em x=355 — inteiramente fora da
        faixa. Nao era o ultimo botao que sumia por acaso: `pack` nao encolhe
        filho nenhum, entrega a largura pedida a quem chega primeiro e simplesmente
        nao desenha o que sobrar. `grid` com peso divide a falta entre todos —
        medido, quatro botoes de 120 px num quadro de 300 ficam com 71 px cada.

        Os rotulos tambem mudaram, e por isso a fileira unica deixou de caber de
        vez: "Página" (que MARCA) lido a duas linhas dos botoes "< Página" e
        "Página >" (que NAVEGAM) e "Limpar" (que desmarca) ao lado de outros dois
        "Limpar" que fazem outras coisas.
        """
        self.batch_bar = ctk.CTkFrame(self.list_tools, fg_color="transparent")
        self.batch_bar.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.batch_bar.columnconfigure(0, weight=1)

        marcar = ctk.CTkFrame(self.batch_bar, fg_color="transparent")
        marcar.grid(row=0, column=0, sticky="ew")
        for coluna in range(3):
            marcar.columnconfigure(coluna, weight=1)

        self.btn_batch_page = ctk.CTkButton(marcar, text="Marcar página", width=104)
        self.btn_batch_page.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        # "Marcar tudo" e o filtro inteiro, e nao a pagina (ROADMAP 22.11):
        # marcar os 3.000 resultados de um capitulo eram 30 idas ao botao da
        # pagina mais 29 viradas.
        self.btn_batch_all = ctk.CTkButton(marcar, text="Marcar tudo", width=92)
        self.btn_batch_all.grid(row=0, column=1, sticky="ew", padx=(0, 4))
        self.btn_batch_clear = ctk.CTkButton(marcar, text="Desmarcar", width=86)
        self.btn_batch_clear.grid(row=0, column=2, sticky="ew")

        acoes = ctk.CTkFrame(self.batch_bar, fg_color="transparent")
        acoes.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        acoes.columnconfigure(0, weight=1)

        self.batch_label = ctk.CTkLabel(
            acoes,
            text="nenhuma selecionada",
            text_color=MUTED_TEXT_COLOR,
            anchor="w",
        )
        self.batch_label.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.btn_batch_verify = ctk.CTkButton(acoes, text="Verificar", width=80)
        self.btn_batch_verify.grid(row=0, column=1, padx=(0, 4))
        self.btn_batch_export = ctk.CTkButton(acoes, text="Exportar", width=80)
        self.btn_batch_export.grid(row=0, column=2)

    def build_language_bar(self):
        """Os seletores de idioma e o de arquivo, acima da lista.

        Ficam junto dos outros filtros, e nao numa barra propria no topo da
        janela, porque e isso que eles sao: filtram a mesma lista que o status e
        a busca filtram, e a lista e o que muda quando qualquer um dos tres muda.

        O de ARQUIVO tem uma linha propria porque ele nao e um par com os outros
        dois — e mais largo (nome de capitulo) e escolher um muda tambem a ORDEM
        da lista, que e o que a secao 18 do ROADMAP existe para dar.

        **Sao menus, e nao botoes segmentados como o status.** Oito idiomas em
        botoes lado a lado nao cabem na largura do painel, e a forma segmentada so
        se paga quando todas as opcoes ficam visiveis de uma vez.

        A ORIGEM e o filtro que este item existe para dar (ver ROADMAP), e por
        isso ela e a primeira e a unica com a opcao "Todos": o destino nunca e
        "todos", porque a janela edita as traducoes de um idioma so — o rascunho,
        o titulo e a aplicacao das regras automaticas sao todos por idioma de
        destino.
        """
        self.language_bar = ctk.CTkFrame(self.list_tools, fg_color="transparent")
        self.language_bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.language_bar.columnconfigure(1, weight=1)
        self.language_bar.columnconfigure(3, weight=1)

        ctk.CTkLabel(self.language_bar, text="Arquivo").grid(
            row=1, column=0, sticky="w", pady=(6, 0)
        )
        self.file_menu = ctk.CTkOptionMenu(
            self.language_bar,
            values=[FILE_FILTER_ALL],
            command=lambda _value: self.change_file_filter(),
        )
        self.file_menu.set(FILE_FILTER_ALL)
        self.file_menu.grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=(6, 0), pady=(6, 0)
        )
        # As duas ferramentas DO ARQUIVO numa fileira propria, logo abaixo do
        # menu dele. "Trocas repetidas" ficava ao lado do menu e, com o painel
        # no minimo, o `grid` dividia a falta entre os dois: o botao saia com o
        # rotulo cortado ("rocas repetida"). Aqui os dois pedem 120 + 170 px
        # numa faixa de 300 e cabem inteiros.
        self.file_tools = ctk.CTkFrame(self.language_bar, fg_color="transparent")
        self.file_tools.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.file_tools.columnconfigure((0, 1), weight=1)
        # Os pares que a revisao mais trocou nas linhas desta obra (garantia
        # S21, ROADMAP 28.5). Desabilitado em "Todos os arquivos" — sem obra nao
        # ha "nesta obra" —, e `refresh_repeated_edits_button` acompanha o
        # filtro a cada recarga.
        self.btn_repeated_edits = ctk.CTkButton(
            self.file_tools,
            text="Trocas repetidas",
            width=120,
            state="disabled",
        )
        self.btn_repeated_edits.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        # A rede de seguranca do ROADMAP 28.6 (garantia Z4): joga fora o que a
        # maquina deixou neste livro e nenhum humano tocou. Em vermelho, como os
        # "Zerar" da janela principal — a palavra digitada e a defesa, a cor e o
        # aviso.
        self.btn_discard_unreviewed = ctk.CTkButton(
            self.file_tools,
            text="Descartar não revisadas",
            width=170,
            state="disabled",
            fg_color=DESTRUCTIVE_COLOR,
            hover_color=DESTRUCTIVE_HOVER_COLOR,
        )
        self.btn_discard_unreviewed.grid(row=0, column=1, sticky="ew")

        ctk.CTkLabel(self.language_bar, text="Origem").grid(row=0, column=0, sticky="w")
        self.source_menu = ctk.CTkOptionMenu(
            self.language_bar,
            values=source_filter_labels(),
            command=lambda _value: self.change_language_filter(),
        )
        saved_source = self.editor_settings.get("source_filter", SOURCE_FILTER_ALL)
        if self.initial_source_language is not None:
            saved_source = (LANGUAGE_NAMES.get(self.initial_source_language, SOURCE_FILTER_ALL)
                            if self.initial_source_language else UNKNOWN_SOURCE_LABEL)
        if saved_source not in source_filter_labels():
            saved_source = SOURCE_FILTER_ALL
        self.source_menu.set(saved_source)
        self.source_menu.grid(row=0, column=1, sticky="ew", padx=(6, 10))

        ctk.CTkLabel(self.language_bar, text="Destino").grid(row=0, column=2, sticky="w")
        self.target_menu = ctk.CTkOptionMenu(
            self.language_bar,
            values=target_language_labels(),
            command=lambda _value: self.change_language_filter(),
        )
        # Um idioma que nao esteja na lista (um banco antigo com um codigo que o
        # programa nao oferece mais) cai no primeiro em vez de deixar o menu em
        # branco — e o `change_language_filter` que roda depois grava a troca.
        self.target_menu.set(LANGUAGE_NAMES.get(self.lang, LANGUAGES[0][0]))
        self.target_menu.grid(row=0, column=3, sticky="ew", padx=(6, 0))


    def build_editor_pane(self):
        """Painel central: original, traducao e busca no texto."""
        self.bottom_pane = tk.PanedWindow(
            self.main_pane,
            orient=tk.HORIZONTAL,
            sashwidth=SASH_WIDTH,
            sashrelief=tk.FLAT,
            bd=0,
            bg=self.pane_bg,
        )
        self.main_pane.add(self.bottom_pane, minsize=BOTTOM_PANE_MIN)

        self.text_frame = ctk.CTkFrame(self.bottom_pane, corner_radius=8)
        self.bottom_pane.add(self.text_frame, minsize=EDITOR_PANE_MIN)
        self.text_frame.columnconfigure(0, weight=1)
        # Row 0 e o divisor dos dois textos; as barras que sobram vem depois dele.
        self.text_frame.rowconfigure(0, weight=1, minsize=300)

        # Os dois textos vivem num divisor proprio (ROADMAP 19, item 1). Empilhados,
        # o original tem 6 linhas contra as 12 da traducao, e um comentario longo de
        # livro obriga a rolar a FONTE enquanto se escreve a traducao. Lado a lado,
        # os dois crescem juntos. E um divisor, e nao dois layouts alternativos,
        # porque assim a proporcao entre eles continua sendo do usuario nas duas
        # orientacoes — e trocar a orientacao e uma linha (`configure(orient=...)`),
        # sem destruir os widgets e perder o texto e o desfazer de dentro deles.
        self.side_by_side = bool(self.editor_settings.get("side_by_side", False))
        self.texts_pane = tk.PanedWindow(
            self.text_frame,
            orient=tk.HORIZONTAL if self.side_by_side else tk.VERTICAL,
            sashwidth=8,
            sashrelief=tk.FLAT,
            bd=0,
            bg=self.pane_bg,
        )
        self.texts_pane.grid(row=0, column=0, sticky="nsew")

        self.original_block = ctk.CTkFrame(self.texts_pane, fg_color="transparent")
        self.texts_pane.add(self.original_block, minsize=120)
        self.original_block.columnconfigure(0, weight=1)
        self.original_block.rowconfigure(1, weight=1)

        self.translation_block = ctk.CTkFrame(self.texts_pane, fg_color="transparent")
        self.texts_pane.add(self.translation_block, minsize=180)
        self.translation_block.columnconfigure(0, weight=1)
        self.translation_block.rowconfigure(1, weight=1)

        # "Original:" e, embaixo dele, de onde este original foi lido. O lugar e
        # aqui e nao no rodape da janela porque a procedencia e do ORIGINAL: e o
        # texto do livro que tem arquivo, partida e lance — a traducao e a do
        # acervo, e pode servir a doze livros (ROADMAP 18).
        self.original_header = ctk.CTkFrame(self.original_block, fg_color="transparent")
        self.original_header.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 2))
        self.original_header.columnconfigure(0, weight=1)
        ctk.CTkLabel(self.original_header, text="Original:").grid(
            row=0, column=0, sticky="w"
        )
        # **Linha propria, e medida.** Na mesma linha do rotulo, um nome de capitulo
        # de verdade ("Move by Move - Sicilian - capitulo 01.pgn") pedia 728 px numa
        # faixa de 596: o Tk cortava o texto e, encostado a direita, cortava o
        # COMECO dele — o nome do arquivo, que e a parte que responde a pergunta.
        # Em linha propria e ancorado a oeste, a faixa inteira e dele e o que falta
        # sai do fim.
        self.origin_label = ctk.CTkLabel(
            self.original_header,
            text="",
            anchor="w",
            justify=tk.LEFT,
            text_color=MUTED_TEXT_COLOR,
        )
        # Clicavel quando ha mais de uma posicao (ROADMAP 22.11). O rodape dizia
        # "e mais N posições (a mesma tradução)" e nenhum gesto mostrava QUAIS —
        # e antes de editar um texto que serve a doze posicoes, "em que capitulos
        # isto aparece" e o que decide se a edicao vale para todas. O bind fica
        # sempre ligado e quem decide e o metodo: ligar e desligar conforme a
        # linha aberta deixaria o estado do bind e o da tela divergirem.
        self.origin_label.bind("<Button-1>", self.open_occurrences_window)
        self.orig_text = self.create_text_editor(self.original_block, 1, readonly=True)
        self.translation_header = ctk.CTkFrame(
            self.translation_block, fg_color="transparent"
        )
        self.translation_header.grid(row=0, column=0, sticky="ew", padx=10, pady=(0, 2))
        ctk.CTkLabel(self.translation_header, text="Tradução:").pack(side=tk.LEFT)
        self.font_controls = ctk.CTkFrame(self.translation_header, fg_color="transparent")
        self.font_controls.pack(side=tk.RIGHT)
        # O primeiro dos controles, e nao um item de menu: a orientacao e uma
        # escolha que se experimenta — o revisor a troca, olha, e decide.
        self.btn_layout = ctk.CTkButton(self.font_controls, text="", width=42)
        self.btn_layout.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_font_down = ctk.CTkButton(self.font_controls, text="A-", width=42)
        self.btn_font_down.pack(side=tk.LEFT, padx=(0, 4))
        self.font_label = ctk.CTkLabel(self.font_controls, text=f"{self.state.font_size} pt", width=46)
        self.font_label.pack(side=tk.LEFT)
        self.btn_font_up = ctk.CTkButton(self.font_controls, text="A+", width=42)
        self.btn_font_up.pack(side=tk.LEFT, padx=4)
        self.btn_bold = ctk.CTkButton(
            self.font_controls,
            text="B",
            width=42,
            font=ctk.CTkFont(weight="bold"),
        )
        self.btn_bold.pack(side=tk.LEFT, padx=(4, 0))
        # As dicas dos controles sem palavra (ROADMAP 28.9, item 4): o que
        # 22.8 deixou de fora por falta de largura, e nao gasta largura.
        attach_tooltip(self.btn_layout, "Textos lado a lado ou um sobre o outro")
        attach_tooltip(self.btn_font_down, "Diminuir a letra dos textos (Ctrl+-)")
        attach_tooltip(self.btn_font_up, "Aumentar a letra dos textos (Ctrl++)")
        attach_tooltip(self.btn_bold, "Negrito na seleção (Ctrl+B)")
        self.trans_text = self.create_text_editor(
            self.translation_block, 1, bottom_pad=4
        )
        self.update_layout_button()

        # Os dois campos tem ROTULO, e nao placeholder (garantia F17, ROADMAP
        # 22.7). Eram os unicos campos da janela sem nada que os nomeasse: dois
        # retangulos iguais lado a lado, um que busca e um que substitui. O
        # placeholder que deveria distingui-los nunca apareceu — o CustomTkinter
        # 5.2.2 compara o OBJETO `StringVar` com `""` para decidir se o mostra, e
        # essa comparacao e falsa sempre —, e mesmo se aparecesse ele some na
        # primeira tecla, que e justamente quando os dois campos ficam parecidos.
        self.find_bar = ctk.CTkFrame(self.text_frame, fg_color="transparent")
        self.find_bar.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
        self.find_bar.columnconfigure(1, weight=1)
        self.find_bar.columnconfigure(3, weight=1)

        ctk.CTkLabel(self.find_bar, text="Buscar:").grid(row=0, column=0, sticky="w")
        self.editor_find_entry = ctk.CTkEntry(
            self.find_bar,
            textvariable=self.editor_find_text,
            width=120,
        )
        self.editor_find_entry.grid(row=0, column=1, sticky="ew", padx=(6, 10))
        # "Trocar por:" e nao "Substituir:": o botao que aplica este campo se
        # chama "Trocar", e o rotulo tem de usar a palavra do botao.
        ctk.CTkLabel(self.find_bar, text="Trocar por:").grid(
            row=0, column=2, sticky="w"
        )
        self.editor_replace_entry = ctk.CTkEntry(
            self.find_bar,
            textvariable=self.editor_replace_text,
            width=120,
        )
        self.editor_replace_entry.grid(row=0, column=3, sticky="ew", padx=(6, 0))
        self.find_buttons = ctk.CTkFrame(self.find_bar, fg_color="transparent")
        self.find_buttons.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.btn_find_next = ctk.CTkButton(self.find_buttons, text="Prox.", width=58)
        self.btn_find_next.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_replace_current = ctk.CTkButton(self.find_buttons, text="Trocar", width=68)
        self.btn_replace_current.pack(side=tk.LEFT, padx=4)
        self.btn_replace_all = ctk.CTkButton(self.find_buttons, text="Todos", width=62)
        self.btn_replace_all.pack(side=tk.LEFT, padx=4)
        self.case_check = ctk.CTkCheckBox(
            self.find_buttons,
            text="Aa",
            variable=self.editor_case_sensitive,
            width=46,
        )
        self.case_check.pack(side=tk.LEFT, padx=(4, 0))
        attach_tooltip(self.case_check, "Diferenciar maiúsculas de minúsculas na busca")

        # A nota do revisor (ROADMAP 19, item 12). Uma linha de entrada, e nao um
        # bloco de texto: ela e um recado curto — "conferir com o autor", "termo
        # inventado" —, e um campo alto roubaria altura da traducao para um texto que
        # quase sempre tem cinco palavras.
        self.note_bar = ctk.CTkFrame(self.text_frame, fg_color="transparent")
        self.note_bar.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 4))
        self.note_bar.columnconfigure(1, weight=1)
        ctk.CTkLabel(self.note_bar, text="Nota:").grid(row=0, column=0, sticky="w")
        self.note_entry = ctk.CTkEntry(
            self.note_bar,
            textvariable=self.reviewer_note_text,
            placeholder_text="Por que esta linha volta (rejeitada ou em dúvida)",
        )
        self.note_entry.grid(row=0, column=1, sticky="ew", padx=(6, 6))
        # O status EM PALAVRAS (garantia F19, ROADMAP 22.9). Ele era comunicado so
        # pela cor da borda do campo, e cor sozinha nao e informacao: para um
        # protanope as duas viram tons de oliva com 2,8:1 entre si, e a mensagem
        # "Marcada como rejeitada" some em segundos. Sai do grid quando a linha
        # esta pendente — o padrao nao precisa de rotulo —, como o rodape da
        # procedencia faz.
        self.review_status_label = ctk.CTkLabel(
            self.note_bar, text="", anchor="w", font=ctk.CTkFont(weight="bold")
        )
        self.btn_reject = ctk.CTkButton(self.note_bar, text="Rejeitar", width=90)
        self.btn_reject.grid(row=0, column=3, padx=(0, 4))
        self.btn_doubt = ctk.CTkButton(self.note_bar, text="Em dúvida", width=96)
        self.btn_doubt.grid(row=0, column=4, padx=(0, 4))
        # "Limpar status" (ROADMAP 22.10). Era o mais perigoso dos tres "Limpar"
        # da janela: os outros dois mexem so na tela, e este GRAVA no banco.
        self.btn_clear_status = ctk.CTkButton(
            self.note_bar, text="Limpar status", width=102
        )
        self.btn_clear_status.grid(row=0, column=5)

        self.qa_label = ctk.CTkLabel(
            self.text_frame,
            text="",
            anchor="w",
            justify=tk.LEFT,
            text_color=OK_TEXT_COLOR,
        )
        self.qa_label.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 2))
        self.history_label = ctk.CTkLabel(
            self.text_frame,
            text="",
            anchor="w",
            justify=tk.LEFT,
        )
        self.history_label.grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 10))


    def create_text_editor(self, parent, row, readonly=False, bottom_pad=8):
        container = tk.Frame(
            parent,
            bg=self.text_border,
            highlightthickness=1,
            highlightbackground=self.text_border,
        )
        container.grid(row=row, column=0, sticky="nsew", padx=10, pady=(0, bottom_pad))
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)

        text = tk.Text(
            container,
            wrap=tk.WORD,
            undo=not readonly,
            relief=tk.FLAT,
            borderwidth=0,
            font=self.body_font,
            bg=self.text_bg,
            fg=self.text_fg,
            insertbackground=self.text_fg,
            selectbackground="#2563eb",
            selectforeground="#ffffff",
            padx=8,
            pady=6,
            height=6 if readonly else 12,
        )
        scrollbar = tk.Scrollbar(container, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        text.tag_configure("bold", font=self.body_bold_font)
        text.tag_configure(
            "glossary_hit",
            background=self.highlight_bg,
            foreground=self.highlight_fg,
            font=self.body_bold_font,
        )
        text.tag_configure(
            "find_match",
            background=self.find_bg,
            foreground=self.find_fg,
        )
        # Acima de `glossary_hit` e de `find_match`, abaixo de `find_current`:
        # a sugestao que o revisor acabou de escolher e a intencao mais recente,
        # mas a ocorrencia ATUAL da busca continua sendo o unico lugar em que a
        # tecla seguinte vai agir (ROADMAP 28.9, item 2). A ordem de criacao e a
        # prioridade, e `highlight_find_ranges` ainda levanta `find_current`.
        text.tag_configure(
            "glossary_selected",
            background=self.selected_hit_bg,
            foreground=self.selected_hit_fg,
            font=self.body_bold_font,
        )
        text.tag_configure(
            "find_current",
            background=self.current_find_bg,
            foreground=self.current_find_fg,
        )
        text.tag_configure(
            "spell_error", foreground=self.spell_error_fg, underline=True
        )

        # O foco do teclado passa a ter sinal (garantia F18, ROADMAP 22.8). Numa
        # janela com ~30 botoes e 6 campos, o unico sinal de onde o Tab parou era
        # o cursor piscando dentro de um texto — e nenhum widget do CustomTkinter
        # desenha indicador de foco (o unico que reage a `<FocusIn>` e o
        # `CTkEntry`, e so para trocar o placeholder, que nem aparece — F17).
        text.bind("<FocusIn>", lambda _event, t=text: self.on_text_focus(t, True))
        text.bind("<FocusOut>", lambda _event, t=text: self.on_text_focus(t, False))

        if readonly:
            text.configure(state=tk.DISABLED)
        return text

    def on_text_focus(self, texto, ganhou):
        """Guarda quem tem o foco e pinta o anel dele.

        O estado e guardado, e nao so pintado, porque a troca de tema repinta os
        dois aneis e precisa saber qual deles e o do campo em foco.
        """
        self.focused_text = texto if ganhou else None
        self.paint_focus_border(texto, ganhou)


    def build_suggestion_pane(self):
        """Painel direito: sugestoes do glossario."""
        self.sugg_frame = ctk.CTkFrame(self.bottom_pane, corner_radius=8)
        self.bottom_pane.add(self.sugg_frame, minsize=SUGGESTION_PANE_MIN)
        self.sugg_frame.columnconfigure(0, weight=1)
        self.sugg_frame.columnconfigure(1, weight=1)
        self.sugg_frame.rowconfigure(1, weight=1)

        ctk.CTkLabel(self.sugg_frame, text="Sugestões do glossário:").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(10, 4)
        )

        self.suggestions_frame = ctk.CTkScrollableFrame(self.sugg_frame, height=160)
        self.suggestions_frame.grid(
            row=1,
            column=0,
            columnspan=2,
            sticky="nsew",
            padx=10,
            pady=(0, 8),
        )

        self.btn_refresh = ctk.CTkButton(self.sugg_frame, text="Recarregar sugestões")
        self.btn_apply_one = ctk.CTkButton(self.sugg_frame, text="Aplicar selecionada")
        self.btn_apply_all = ctk.CTkButton(self.sugg_frame, text="Aplicar todas")
        self.btn_add_gloss = ctk.CTkButton(self.sugg_frame, text="Adicionar ao glossário")
        self.btn_reload_gloss = ctk.CTkButton(self.sugg_frame, text="Atualizar glossário")
        self.btn_open_gloss = ctk.CTkButton(self.sugg_frame, text="Editar glossário")

        self.btn_refresh.grid(row=2, column=0, sticky="ew", padx=(10, 4), pady=4)
        self.btn_apply_one.grid(row=2, column=1, sticky="ew", padx=(4, 10), pady=4)
        self.btn_apply_all.grid(row=3, column=0, sticky="ew", padx=(10, 4), pady=4)
        self.btn_add_gloss.grid(row=3, column=1, sticky="ew", padx=(4, 10), pady=4)
        self.btn_reload_gloss.grid(row=4, column=0, sticky="ew", padx=(10, 4), pady=(0, 10))
        self.btn_open_gloss.grid(row=4, column=1, sticky="ew", padx=(4, 10), pady=(0, 10))

        self.build_board_row()
        self.build_similar_row()

    def build_similar_row(self):
        """"Traducoes semelhantes" (ROADMAP 28.13, garantia F30), sob o quadro.

        As linhas do MESMO par cujo original mais se parece com o aberto, com a
        traducao delas para copiar — o que sobrou da "memoria de traducao"
        depois da medicao (99 linhas nao verificadas do banco de dev tem um
        vizinho verificado a 90 %).

        **A consulta roda na thread do Tk, de proposito.** O plano pedia uma
        thread com contador de geracao (o padrao de F8), e a implementacao
        chegou a existir: a thread devolvia por fila, o Tk drenava por
        `after`, um `WeakSet` guardava as threads para a suite esperar por
        elas. Custou tres defeitos que a medicao achou e o plano nao previa:
        o `after` de dentro da thread so funciona com a thread principal no
        `mainloop`; uma consulta atras de um escritor dormia ate 30 s e cada
        teste esperava 5 s por ela; e, o pior, o coletor de lixo rodando NA
        thread finalizava `Variable`s do Tk de janelas ja destruidas — Tcl
        chamado fora da thread dele, "Windows fatal exception 0x80000003" no
        meio da suite. Tudo isso para esconder **21 ms** (medido no banco de
        dev; o FTS limita as candidatas a 200 antes do `SequenceMatcher`). O
        carregamento de uma linha ja faz cinco consultas nessa ordem de
        grandeza; a sexta nao se ve. Sem thread nao ha resposta atrasada,
        fila, geracao nem `join`.

        Nasce FECHADO pela razao do tabuleiro: o painel de sugestoes nao tem
        altura para mais uma lista aberta por padrao. O titulo diz quantas ha
        ("Semelhantes · 3") — e "indice indisponivel" num SQLite sem FTS5.
        """
        self.similar_row = ctk.CTkFrame(self.sugg_frame, fg_color="transparent")
        self.similar_row.columnconfigure(1, weight=1)
        self.similar_collapsed = bool(self.editor_settings.get("similar_collapsed", True))
        self.similar_items = []
        self.similar_buttons = []
        self.similar_toggle = ctk.CTkButton(
            self.similar_row, text="", width=28, command=self.toggle_similar
        )
        self.similar_toggle.grid(row=0, column=0, sticky="w", padx=(10, 4), pady=(0, 4))
        self.similar_label = ctk.CTkLabel(self.similar_row, text="Semelhantes", anchor="w")
        self.similar_label.grid(row=0, column=1, sticky="w", pady=(0, 4))
        self.similar_list = ctk.CTkFrame(self.similar_row, fg_color="transparent")
        self.similar_list.grid(row=1, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 8))
        self.similar_list.columnconfigure(0, weight=1)
        self.similar_row.grid_remove()

    def toggle_similar(self):
        self.similar_collapsed = not self.similar_collapsed
        self.update_similar_row()

    def request_similar(self):
        """As semelhantes da linha aberta, agora, na thread do Tk."""
        comment_id = self.current.get("id")
        original = self.current.get("orig") or ""
        if comment_id is None or not original.strip():
            self.show_similar([])
            return
        destino = self.current.get("target_language") or self.lang
        origem = self.selected_source_language()
        try:
            # So de leitura e sem espera (`open_database_readonly`): se o
            # banco estiver ocupado, o painel simplesmente nao aparece nesta
            # linha — nunca uma interface parada atras de um escritor.
            with closing(open_database_readonly(self.app.output_db)) as conn:
                itens = find_similar_translations(
                    conn.cursor(), comment_id, original, destino, origem,
                    limit=SIMILAR_PANEL_LIMIT,
                )
        except sqlite3.Error:
            itens = []
        self.show_similar(itens)

    def show_similar(self, itens):
        """Pinta o painel com `itens` (`None` = sem FTS5)."""
        self.similar_items = itens
        self.update_similar_row()

    def update_similar_row(self):
        for botao in self.similar_buttons:
            botao.destroy()
        self.similar_buttons = []
        itens = self.similar_items
        if itens is None:
            self.similar_row.grid(row=6, column=0, columnspan=2, sticky="ew")
            self.similar_label.configure(text="Semelhantes · índice FTS5 indisponível")
            self.similar_toggle.configure(text="·", state="disabled")
            self.similar_list.grid_remove()
            return
        if not itens:
            self.similar_row.grid_remove()
            return
        self.similar_row.grid(row=6, column=0, columnspan=2, sticky="ew")
        self.similar_toggle.configure(state="normal")
        self.similar_label.configure(text=f"Semelhantes · {len(itens)}")
        if self.similar_collapsed:
            self.similar_toggle.configure(text="▸")
            self.similar_list.grid_remove()
            return
        self.similar_toggle.configure(text="▾")
        self.similar_list.grid()
        for indice, (_id, _orig, traducao, verificada, ratio) in enumerate(itens):
            marca = "✓ " if verificada else ""
            botao = ctk.CTkButton(
                self.similar_list,
                text=f"{marca}{int(round(ratio * 100))}%  {preview(traducao, 34)}",
                anchor="w",
                fg_color=ROW_COLOR,
                hover_color=ROW_HOVER_COLOR,
                text_color=ROW_TEXT_COLOR,
                font=self.suggestion_font,
                height=26,
                command=lambda i=indice: self.preview_similar(i),
            )
            botao.grid(row=indice, column=0, sticky="ew", pady=1)
            botao.bind("<Double-Button-1>", lambda _e, i=indice: self.apply_similar(i))
            self.similar_buttons.append(botao)

    def preview_similar(self, indice):
        """Um clique mostra de onde veio; o duplo clique aplica."""
        if not (0 <= indice < len(self.similar_items or [])):
            return
        _id, original, traducao, _verificada, _ratio = self.similar_items[indice]
        self.show_message(f"Semelhante: {preview(original, 60)} -> {preview(traducao, 60)}")

    def apply_similar(self, indice):
        """Poe a traducao semelhante na linha aberta, como UM passo de desfazer
        (F14): e uma reescrita da mesma linha, e o Ctrl+Z tem de devolver o que
        estava — a semelhante e um ponto de partida, nao uma resposta."""
        if not (0 <= indice < len(self.similar_items or [])):
            return None
        _id, _original, traducao, _verificada, _ratio = self.similar_items[indice]
        self.set_translation_text(
            traducao, mark_dirty=True, focus_editor=True, keep_undo=True
        )
        self.show_message("Tradução semelhante aplicada (Ctrl+Z desfaz)")
        return traducao

    def build_board_row(self):
        """O tabuleiro da linha aberta (ROADMAP 28.8, O5), sob os botoes.

        So aparece quando a ocorrencia tem FEN gravada — uma linha antiga, uma
        importada ou um banco sem `python-chess` nao ganham um quadro vazio
        dizendo "sem posicao" em cada clique. Abaixo dos botoes de proposito:
        o quadro entra como linha SEM peso, entao quem encolhe e a lista de
        sugestoes (a unica linha com peso), e nunca um botao sai da tela.

        **Nasce FECHADO, e a escolha e lembrada.** Medido: o painel de
        sugestoes tem ~563 px de altura com o divisor no lugar de sempre, e
        o quadro aberto (230 px com o titulo) deixa a lista de sugestoes com
        40 px — uma sugestao e meia. E a familia "correto e nao cabe" do
        22.10: aberto por padrao, ele tiraria a lista de todo mundo para
        servir os ~10 % das linhas em que a posicao decide. Fechado, sobra a
        linha do titulo com o lado a jogar — o sinal de que ha posicao —, e
        quem a quer clica uma vez; a partir dai fica aberto ate fechar de
        novo, e quem precisa dos dois arrasta o divisor de cima.
        """
        self.board_row = ctk.CTkFrame(self.sugg_frame, fg_color="transparent")
        self.board_row.columnconfigure(1, weight=1)
        self.board_collapsed = bool(self.editor_settings.get("board_collapsed", True))
        self.board_toggle = ctk.CTkButton(
            self.board_row, text="", width=28, command=self.toggle_board
        )
        self.board_toggle.grid(row=0, column=0, sticky="w", padx=(10, 4), pady=(0, 2))
        self.board_label = ctk.CTkLabel(self.board_row, text="Posição", anchor="w")
        self.board_label.grid(row=0, column=1, sticky="w", pady=(0, 2))
        self.board_description_button = ctk.CTkButton(
            self.board_row, text="Descrição (F8)", width=120, command=self.show_board_description
        )
        self.board_description_button.grid(row=0, column=2, padx=(4, 10), pady=(0, 2))
        self.board_canvas = BoardCanvas(self.board_row, mode=ctk.get_appearance_mode())
        # Margens curtas de proposito: na altura MINIMA da janela, com o quadro
        # aberto, o painel tem 387 px e o quadro terminava em 388 — um pixel
        # cortado (medido depois de a segunda fileira do rodape ganhar o
        # separador). Seis pixels a menos aqui e ele cabe inteiro.
        self.board_canvas.grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 6))
        self.board_fen = None
        self.board_fit_pending = False
        self.sugg_frame.bind("<Configure>", self.schedule_board_fit, add="+")
        self.update_board_row()

    # Altura minima que a lista de sugestoes conserva quando o quadro aperta o
    # painel: uma sugestao e meia, como no lugar de sempre.
    BOARD_FIT_LIST_MIN = 40

    def schedule_board_fit(self, _event=None):
        if self.board_fit_pending:
            return
        self.board_fit_pending = True
        try:
            self.win.after_idle(self.fit_board)
        except tk.TclError:
            self.board_fit_pending = False

    def fit_board(self):
        """RG-034: o quadro aberto encolhe para caber no painel.

        Medido no tamanho minimo: painel de 357 px, cabecalho e botoes 152,
        quadro aberto 230 e semelhantes 32 — o fim do quadro passava do
        painel. Em vez de esconder uma das secoes, o lado do quadro e a
        altura que sobra depois das outras linhas (com a lista de sugestoes
        reduzida a `BOARD_FIT_LIST_MIN`), entre `MIN_SQUARE` e `SQUARE` px
        por casa. Com espaco, volta ao tamanho cheio.
        """
        self.board_fit_pending = False
        try:
            if not self.sugg_frame.winfo_exists():
                return
            if self.board_collapsed or not self.board_fen:
                return
            altura = self.sugg_frame.winfo_height()
            if altura <= 1:
                return
            self.sugg_frame.update_idletasks()
            canvas_req = self.board_canvas.winfo_reqheight()
            borda = canvas_req - int(self.board_canvas.cget("height"))
            # O `CTkScrollableFrame` e gradeado pela moldura externa dele: a
            # altura pedida que conta e a do widget que ocupa a linha 1.
            lista = self.sugg_frame.grid_slaves(row=1, column=0)
            lista_req = lista[0].winfo_reqheight() if lista else 0
            outras = (
                self.sugg_frame.winfo_reqheight()
                - canvas_req
                - lista_req
                + self.BOARD_FIT_LIST_MIN
            )
            livre = altura - outras - borda
            if self.board_canvas.set_square(livre // 8):
                self.sugg_frame.update_idletasks()
        except tk.TclError:
            return

    def toggle_board(self):
        self.board_collapsed = not self.board_collapsed
        self.update_board_row()

    def show_board_description(self, _event=None):
        if not self.board_fen:
            self.show_message("Não há posição disponível para esta linha.")
            return "break"
        previous = getattr(self, "board_description_window", None)
        if previous is not None and previous.winfo_exists():
            previous.destroy()
        dialog = ctk.CTkToplevel(self.win)
        self.board_description_window = dialog
        dialog.title("Descrição textual da posição")
        dialog.geometry("640x480")
        dialog.transient(self.win)
        dialog.grid_columnconfigure(0, weight=1)
        dialog.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(dialog, text="Posição ao abrir esta janela", anchor="w").grid(row=0, column=0, sticky="ew", padx=12, pady=8)
        text = tk.Text(dialog, wrap=tk.WORD, takefocus=True)
        self.board_description_text = text
        text.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        text.insert("1.0", describe_fen(self.board_fen))
        text.configure(state="disabled")
        controls = ctk.CTkFrame(dialog, fg_color="transparent")
        controls.grid(row=2, column=0, sticky="e", padx=12, pady=(0, 12))
        ctk.CTkButton(controls, text="Copiar descrição", command=self.copy_board_description).pack(side="left", padx=(0, 8))
        ctk.CTkButton(controls, text="Fechar", command=dialog.destroy).pack(side="left")
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        bring_window_to_front(dialog, self.win, maximize=False)
        text.focus_set()
        return "break"

    def copy_board_description(self):
        dialog = self.board_description_window
        dialog.clipboard_clear()
        dialog.clipboard_append(self.board_description_text.get("1.0", "end-1c"))

    def show_board(self, fen):
        """A FEN da linha aberta, ou `None`: decide se a linha do quadro existe."""
        self.board_fen = fen or None
        self.board_canvas.set_fen(self.board_fen)
        self.update_board_row()

    def update_board_row(self):
        if not self.board_fen:
            self.board_row.grid_remove()
            return
        self.board_row.grid(row=5, column=0, columnspan=2, sticky="ew")
        lado = self.board_canvas.describe()
        self.board_label.configure(text=f"Posição · {lado}" if lado else "Posição")
        if self.board_collapsed:
            self.board_toggle.configure(text="▸")
            self.board_canvas.grid_remove()
        else:
            self.board_toggle.configure(text="▾")
            self.board_canvas.grid()
            self.fit_board()


    def build_status_bar(self):
        """Rodape: mensagens, contagens e os botoes de acao."""
        self.status_frame = ctk.CTkFrame(self.win, corner_radius=8)
        self.status_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
        self.status_frame.columnconfigure(0, weight=1)

        self.status_info = ctk.CTkFrame(self.status_frame, fg_color="transparent")
        self.status_info.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 2))

        # **A ORDEM DE EMPACOTAMENTO decide quem some quando falta espaco**, e nao
        # a ordem na tela (ROADMAP 22.10). `pack` atende quem chega primeiro e
        # simplesmente nao desenha o que sobrar. Os cinco rotulos eram todos
        # `side=LEFT` na ordem em que se leem, e o pior caso medido pedia 1.167 px
        # numa faixa de 1.080: quem sumia era o ULTIMO empacotado, o
        # `counts_label` — a contagem que FICA, empurrada por uma mensagem que ia
        # embora sozinha em 1,5 s.
        #
        # A ordem abaixo e a de importancia, e nao a da leitura. As tres decisoes,
        # da mais protegida para a menos:
        #
        #   1. o aviso de que ha texto nao salvo, que e o unico rotulo da faixa
        #      cuja ausencia custa trabalho ao usuario;
        #   2. as duas contagens estaveis, que respondem "onde estou" e "quanto
        #      falta" e ficam ancoradas a direita;
        #   3. a mensagem transitoria, cortada por `preview` (ver `show_message`),
        #      e o estado do rascunho — os dois que se repoem sozinhos.
        #
        # A posicao na tela continua saindo do `side`: os dois `RIGHT` vao para a
        # direita mesmo tendo sido empacotados no meio.
        self.btn_shortcuts = ctk.CTkButton(self.status_info, text="?", width=32)
        attach_tooltip(self.btn_shortcuts, "Atalhos de teclado (F1)")
        self.btn_shortcuts.pack(side=tk.RIGHT)
        self.dirty_label = ctk.CTkLabel(self.status_info, text="Salvo", text_color=OK_TEXT_COLOR)
        self.dirty_label.pack(side=tk.LEFT, padx=(0, 12))

        # `Consolas` no rotulo da posicao (item 6): "Item 9/120" e "Item
        # 10/120" tem larguras diferentes numa fonte proporcional, e a cada
        # linha os rotulos vizinhos pulam; monoespacada, o que muda e o
        # digito. O plano pedia nos DOIS rotulos de contagem, e a medicao
        # disse nao: o `counts_label` do pior caso (seis contagens de seis
        # digitos) em Consolas 12 estoura a faixa na largura minima e rouba
        # 69 px justamente do rotulo da posicao (F20). Ele fica proporcional
        # — muda de largura so quando um filtro muda, nao a cada linha.
        self.counts_font = ctk.CTkFont(family="Consolas", size=12)
        self.counts_label = ctk.CTkLabel(
            self.status_info,
            text="Todas: 0 · Pendentes: 0 · Verificadas: 0 · QA: 0",
        )
        self.counts_label.pack(side=tk.RIGHT, padx=(12, 12))

        self.selection_label = ctk.CTkLabel(
            self.status_info, text="Item 0/0", font=self.counts_font
        )
        self.selection_label.pack(side=tk.RIGHT, padx=(12, 0))

        self.command_palette_button = ctk.CTkButton(
            self.status_info, text="Comandos (Ctrl+K)", width=145,
            command=self.open_command_palette,
        )
        self.command_palette_button.pack(side=tk.RIGHT, padx=(0, 6))

        self.btn_toggle_suggestions = ctk.CTkButton(
            self.status_info, text="Sugestões", width=120, command=self.toggle_suggestions
        )
        self.btn_toggle_suggestions.pack(side=tk.RIGHT, padx=(0, 6))

        self.msg_label = ctk.CTkLabel(self.status_info, text="", text_color=OK_TEXT_COLOR)
        self.msg_label.pack(side=tk.LEFT)

        self.draft_label = ctk.CTkLabel(self.status_info, text="", text_color=MUTED_TEXT_COLOR)
        self.draft_label.pack(side=tk.LEFT, padx=(12, 0))

        self.primary_actions = ctk.CTkFrame(self.status_frame, fg_color="transparent")
        self.primary_actions.grid(row=1, column=0, sticky="ew", padx=10, pady=(2, 4))
        self.secondary_actions = ctk.CTkFrame(self.status_frame, fg_color="transparent")
        self.secondary_actions.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 8))

        self.save_and_advance_var = tk.BooleanVar(
            master=self.win, value=self.editor_settings.get("save_and_advance") is True
        )

        self.btn_save_verify = ctk.CTkButton(
            self.primary_actions,
            text="Salvar e verificar",
            width=150,
        )
        self.btn_save_plain = ctk.CTkButton(self.primary_actions, text="Salvar", width=90)
        # A caixa mora na fileira dos botoes, logo depois do "Salvar" cujo
        # comportamento ela muda (criada aqui para o Tab passar por ela nessa
        # ordem). Numa fileira propria (row=3) ela custava 30 px de altura do
        # rodape inteiro para um controle de 130 px de largura.
        self.save_and_advance_checkbox = ctk.CTkCheckBox(
            self.primary_actions, text="Avançar ao salvar", variable=self.save_and_advance_var,
            command=self.save_editor_settings,
        )
        self.btn_mark = ctk.CTkButton(
            self.primary_actions,
            text="Marcar como verificada",
            width=170,
        )
        self.btn_pending = ctk.CTkButton(
            self.primary_actions,
            text="Marcar como pendente",
            width=165,
        )
        self.btn_prev = ctk.CTkButton(self.primary_actions, text="< Anterior", width=110)
        self.btn_next = ctk.CTkButton(self.primary_actions, text="Próxima >", width=110)

        for index, button in enumerate(
            [
                self.btn_save_verify,
                self.btn_save_plain,
                self.save_and_advance_checkbox,
                self.btn_mark,
                self.btn_pending,
                self.btn_prev,
                self.btn_next,
            ]
        ):
            if button is self.save_and_advance_checkbox:
                # Sem peso: a caixa fica do tamanho do texto e a sobra vai
                # para os botoes.
                button.grid(row=0, column=index, sticky="w", padx=(4, 10), pady=2)
                continue
            button.grid(row=0, column=index, sticky="ew", padx=(0, 6), pady=2)
            self.primary_actions.columnconfigure(index, weight=1)

        self.btn_copy_original = ctk.CTkButton(
            self.secondary_actions,
            text="Copiar original",
            width=120,
        )
        self.btn_restore = ctk.CTkButton(self.secondary_actions, text="Restaurar", width=90)
        self.btn_undo = ctk.CTkButton(self.secondary_actions, text="Desfazer", width=86)
        self.btn_redo = ctk.CTkButton(self.secondary_actions, text="Refazer", width=78)
        self.btn_next_qa = ctk.CTkButton(
            self.secondary_actions,
            text="Próximo aviso QA",
            width=150,
        )
        self.btn_export_qa = ctk.CTkButton(self.secondary_actions, text="Exportar QA", width=110)
        self.btn_apply_auto = ctk.CTkButton(
            self.secondary_actions,
            text="Aplicar automaticas",
            width=150,
        )
        self.btn_history = ctk.CTkButton(self.secondary_actions, text="Hist\u00f3rico", width=100)

        # Um separador entre os quatro de EDICAO (mexem no texto aberto) e os
        # quatro de QUALIDADE (andam pela lista ou gravam em massa): sao duas
        # familias com o mesmo tamanho de botao, e sem a linha a fileira le
        # como oito acoes iguais (ROADMAP 28.9, item 6). Uma coluna de 2 px sem
        # peso: nao custa largura que os botoes sentiriam.
        #
        # `height=1` NAO e cosmetico: o `CTkFrame` pede 200 px de altura quando
        # ninguem diz outra coisa, e o `sticky="ns"` so estica, nunca encolhe.
        # Sem ele a fileira media 208 px para botoes de 28 e o rodape inteiro
        # 322 px — espaco tirado do original e da traducao. Com 1 px pedido, o
        # `sticky` o estica ate a altura dos botoes e para ai.
        self.secondary_separator = ctk.CTkFrame(
            self.secondary_actions, width=2, height=1, fg_color=MUTED_TEXT_COLOR
        )
        coluna = 0
        for grupo in (
            [self.btn_copy_original, self.btn_restore, self.btn_undo, self.btn_redo],
            [self.btn_next_qa, self.btn_export_qa, self.btn_apply_auto, self.btn_history],
        ):
            if coluna:
                self.secondary_separator.grid(row=0, column=coluna, sticky="ns", padx=(2, 8), pady=4)
                coluna += 1
            for button in grupo:
                button.grid(row=0, column=coluna, sticky="ew", padx=(0, 6), pady=2)
                self.secondary_actions.columnconfigure(coluna, weight=1)
                coluna += 1


    def connect_events(self):
        """Liga cada botao, atalho e evento ao metodo correspondente."""
        self.btn_copy_original.configure(command=self.copy_original_to_translation)
        self.btn_restore.configure(command=self.restore_saved_translation)
        self.btn_undo.configure(command=self.undo_translation)
        self.btn_redo.configure(command=self.redo_translation)
        self.btn_save_plain.configure(command=self.save_with_optional_advance)
        self.btn_save_verify.configure(command=lambda: self.save_changes(False, mark_verified=True))
        self.btn_font_down.configure(command=lambda: self.adjust_font(-1))
        self.btn_font_up.configure(command=lambda: self.adjust_font(1))
        self.btn_bold.configure(command=self.toggle_bold_view)
        self.btn_layout.configure(command=self.toggle_side_by_side)
        self.btn_search.configure(command=self.apply_search)
        self.btn_clear_search.configure(command=self.clear_search)
        self.btn_go_page.configure(command=self.go_to_page)
        self.btn_go_id.configure(command=self.go_to_id)
        self.btn_go_back.configure(command=self.go_back)
        self.btn_batch_page.configure(command=self.select_page_rows)
        self.btn_batch_all.configure(command=self.select_all_filtered_rows)
        self.btn_batch_clear.configure(command=self.clear_row_selection)
        self.btn_batch_verify.configure(command=self.verify_selected_rows)
        self.btn_batch_export.configure(command=self.export_selected_rows)
        self.btn_reject.configure(
            command=lambda: self.set_review_status(REVIEW_STATUS_REJECTED)
        )
        self.btn_doubt.configure(
            command=lambda: self.set_review_status(REVIEW_STATUS_DOUBT)
        )
        self.btn_clear_status.configure(
            command=lambda: self.set_review_status(REVIEW_STATUS_PENDING)
        )
        self.btn_page_prev.configure(command=lambda: self.change_page(-1))
        self.btn_page_next.configure(command=lambda: self.change_page(1))
        self.btn_prev.configure(command=lambda: self.navigate(-1))
        self.btn_next.configure(command=lambda: self.navigate(1))
        self.btn_mark.configure(command=self.mark_and_next)
        self.btn_pending.configure(command=self.mark_pending)
        self.btn_next_qa.configure(command=self.go_to_next_quality_warning)
        self.btn_export_qa.configure(command=self.export_quality_report)
        self.btn_apply_auto.configure(command=self.apply_automatic_rules_for_current_language)
        self.btn_history.configure(command=self.open_history_window)
        self.btn_repeated_edits.configure(command=self.open_repeated_edits_window)
        self.btn_discard_unreviewed.configure(command=self.discard_unreviewed_in_file)
        self.status_segment.configure(command=lambda _value: self.toggle_filter())
        # Trocar o modo refaz a busca na hora: deixar o resultado antigo na tela
        # com o seletor novo faria a lista mentir sobre o que esta mostrando.
        self.search_mode_segment.configure(command=lambda _value: self.apply_search())
        self.btn_refresh.configure(command=self.refresh_suggestions)
        self.btn_apply_one.configure(command=self.apply_one)
        self.btn_apply_all.configure(command=self.apply_all)
        self.btn_add_gloss.configure(command=self.add_gloss_popup)
        self.btn_reload_gloss.configure(command=self.reload_glossary)
        self.btn_open_gloss.configure(command=self.open_integrated_glossary_editor)
        self.btn_find_next.configure(command=self.find_next_in_translation)
        self.btn_replace_current.configure(command=self.replace_current_in_translation)
        self.btn_replace_all.configure(command=self.replace_all_in_translation)
        self.editor_find_text.trace_add(
            "write",
            lambda *_args: self.refresh_find_matches(keep_current=False),
        )
        self.editor_case_sensitive.trace_add(
            "write",
            lambda *_args: self.refresh_find_matches(keep_current=False),
        )
        # A nota do revisor fecha o ciclo do teclado (ROADMAP 22.11): digitar e
        # navegar a descartava em silencio, e `Enter` no campo nao fazia nada.
        self.reviewer_note_text.trace_add("write", lambda *_args: self.on_note_edited())
        self.note_entry.bind("<Return>", self.save_note_shortcut)
        self.search_entry.bind("<Return>", lambda _event: self.apply_search())
        self.editor_find_entry.bind("<Return>", self.find_next_in_translation)
        self.editor_replace_entry.bind("<Return>", self.replace_current_in_translation)
        self.page_entry.bind("<Return>", lambda _event: self.go_to_page())
        self.id_entry.bind("<Return>", lambda _event: self.go_to_id())
        self.trans_text.bind("<<Modified>>", self.on_translation_modified)
        self.trans_text.bind("<Control-z>", lambda _event: (self.undo_translation(), "break")[1])
        self.trans_text.bind("<Control-Z>", lambda _event: (self.undo_translation(), "break")[1])
        self.trans_text.bind("<Control-y>", lambda _event: (self.redo_translation(), "break")[1])
        self.trans_text.bind("<Control-Y>", lambda _event: (self.redo_translation(), "break")[1])
        self.trans_text.bind("<Control-b>", self.toggle_bold_selection)
        self.trans_text.bind("<Control-B>", self.toggle_bold_selection)
        # `Ctrl+F` no TEXTO e `Ctrl+L` na LISTA (ROADMAP 19, item 2).
        self.win.bind("<Control-f>", self.focus_editor_find)
        self.win.bind("<Control-F>", self.focus_editor_find)
        self.win.bind("<Control-k>", self.open_command_palette)
        self.win.bind("<Control-K>", self.open_command_palette)
        self.win.bind("<Control-l>", self.focus_search)
        self.win.bind("<Control-L>", self.focus_search)
        # Voltar de onde a busca tirou o revisor (ROADMAP 19, item 3).
        self.win.bind("<Alt-BackSpace>", self.go_back_shortcut)
        self.win.bind("<Control-h>", lambda _event: (self.open_history_window(), "break")[1])
        self.win.bind("<Control-H>", lambda _event: (self.open_history_window(), "break")[1])
        self.win.bind("<Control-s>", self.save_shortcut)
        self.win.bind("<Control-S>", self.save_shortcut)
        self.win.bind("<Control-Return>", self.verify_shortcut)
        # Verificar-e-avancar, que era a unica acao do fluxo alcancavel so pelo
        # botao (ROADMAP 22.11). `Ctrl+Enter` verifica e FICA na linha: so no
        # filtro "Pendentes" a linha sai da lista e a proxima entra de brinde —
        # em "Todas", que e o contexto que o 19.4 defende para quem revisa, eram
        # dois acordes por linha. `mark_and_next` faz a coisa certa nos dois
        # filtros, e ganha o acorde vizinho do que ja existia em vez de tomar o
        # lugar dele: quem tem o Ctrl+Enter na memoria dos dedos continua com ele.
        self.win.bind("<Control-Shift-Return>", self.mark_and_next_shortcut)
        # Rejeitar / por em duvida AVANCANDO, so pelo atalho (ROADMAP 28.9,
        # item 6): os botoes continuam parados na linha, como F12 fixou. O
        # keysym e o MAIUSCULO com Shift: `<Control-Shift-r>` nunca dispara
        # no Windows, e `<Control-r>`/`<Control-d>` sem Shift sao do `Text`.
        self.win.bind(
            "<Control-R>",
            lambda _event: (self.set_review_status_and_next(REVIEW_STATUS_REJECTED), "break")[1],
        )
        self.win.bind(
            "<Control-D>",
            lambda _event: (self.set_review_status_and_next(REVIEW_STATUS_DOUBT), "break")[1],
        )
        # As viradas de pagina existiam so nos botoes. O `Control` e o que impede
        # de roubar a rolagem nativa do texto — `PageDown` dentro de um
        # comentario longo tem de continuar rolando o comentario.
        self.win.bind("<Control-Prior>", lambda _event: (self.change_page(-1), "break")[1])
        self.win.bind("<Control-Next>", lambda _event: (self.change_page(1), "break")[1])
        # Zoom pelo teclado e pela roda. Ir de 12 a 18 pt eram seis cliques num
        # botao de 42 px. As tres teclas sao a mesma acao em teclados diferentes:
        # onde o "+" exige Shift, o Tk entrega `<Control-plus>`; onde nao, chega
        # `<Control-equal>`.
        self.win.bind("<Control-plus>", lambda _event: (self.adjust_font(1), "break")[1])
        self.win.bind("<Control-equal>", lambda _event: (self.adjust_font(1), "break")[1])
        self.win.bind("<Control-minus>", lambda _event: (self.adjust_font(-1), "break")[1])
        self.win.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        self.win.bind("<Control-z>", lambda _event: (self.undo_translation(), "break")[1])
        self.win.bind("<Control-Z>", lambda _event: (self.undo_translation(), "break")[1])
        self.win.bind("<Control-y>", lambda _event: (self.redo_translation(), "break")[1])
        self.win.bind("<Control-Y>", lambda _event: (self.redo_translation(), "break")[1])
        self.win.bind("<Alt-Left>", self.previous_shortcut)
        self.win.bind("<Alt-Right>", self.next_shortcut)
        self.win.bind("<F3>", self.find_next_in_translation)
        self.win.bind("<F7>", self.next_quality_warning_shortcut)
        self.win.bind("<Shift-F7>", self.previous_writing_shortcut)
        self.win.bind("<Control-F7>", lambda _event: (self.go_to_frequent_warning(), "break")[1])
        # `Alt+1..9` e `Ctrl+M` (ROADMAP 28.9, itens 1 e 3). O `Text` do Tk
        # liga `<Alt-KeyPress>` e `<Control-KeyPress>` a nada, entao os dois
        # chegam a janela sem inserir caractere — conferido em `text.tcl`.
        for numero in range(1, ALT_SUGGESTION_KEYS + 1):
            self.win.bind(
                f"<Alt-Key-{numero}>",
                lambda _event, n=numero: self.apply_suggestion_number(n),
            )
        self.win.bind("<Control-m>", self.toggle_current_row_selection)
        self.win.bind("<Control-M>", self.toggle_current_row_selection)
        # F1 e o "?" do rodape: os dois unicos caminhos de descoberta dos treze
        # atalhos (garantia F18, ROADMAP 22.8).
        self.win.bind("<F1>", self.open_shortcuts_window)
        self.win.bind("<F8>", self.show_board_description)
        self.btn_shortcuts.configure(command=self.open_shortcuts_window)
        self.win.bind(
            "<Destroy>",
            lambda event: (self.unregister_glossary_callback(), self.shutdown_writing()) if event.widget is self.win else None,
        )
        self.win.protocol("WM_DELETE_WINDOW", self.close_editor)

        # O tema do sistema pode trocar com a janela aberta — o programa roda em
        # `set_appearance_mode("System")` e o CustomTkinter re-detecta o tema do
        # Windows a cada 30 ms. Os widgets CTk se atualizam sozinhos; o Tk puro
        # daqui, nao (garantia F18, ROADMAP 22.8). O registrador e interno da
        # biblioteca, entao a falta dele nao pode impedir a janela de abrir: o
        # preco de nao ter o gancho e a janela ficar com as cores do tema
        # anterior ate ser reaberta, que e exatamente o que acontecia antes.
        try:
            ctk.AppearanceModeTracker.add(self.apply_theme_colors, self.win)
        except Exception:  # pragma: no cover - versao sem o registrador
            pass

        self.app.glossary_change_callbacks.append(self.on_glossary_editor_change)

    def load_first_page(self):
        """Carrega a primeira pagina e seleciona o primeiro item."""
        if self._writing_action_blocked():
            return
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)
        else:
            self.clear_current()

        self.win.after(100, self.restore_pane_positions)

    def show_message(self, text):
        """Escreve no rodape — cortando o texto que nao cabe na faixa.

        O corte e aqui e nao em quem chama porque a razao dele e a LARGURA do
        rodape, e nao o conteudo da mensagem (ROADMAP 22.10). Cortar com
        reticencias e diferente de deixar o Tk cortar: o `pack` corta sem sinal
        nenhum, e uma frase que termina no meio parece uma frase que acabou.

        `flash_message` recebe o texto JA cortado, e e o certo — o tempo de tela
        de F16 e o tempo de ler o que esta na tela.
        """
        flash_message(self.msg_label, self.win, preview(text, MESSAGE_PREVIEW_CHARS))

    def save_editor_settings(self):
        save_window_section(
            self.settings,
            "editor",
            {
                "font_size": self.state.font_size,
                "status_filter": self.status_segment.get(),
                "search_mode": self.search_mode_segment.get(),
                # So a ORIGEM e lembrada. O destino volta a cada abertura para o
                # que a janela principal tem selecionado, que e o comportamento
                # que esta janela sempre teve: lembra-lo faria quem marcasse
                # "Inglês" na janela principal abrir o editor em portugues, sem
                # nada na tela explicando de onde veio aquilo.
                "source_filter": self.source_menu.get(),
                # O arquivo e lembrado pelo CAMINHO, e nao pelo rotulo do menu:
                # o rotulo depende de quais outros arquivos existem hoje (ele
                # ganha a pasta quando dois nomes coincidem), e guardar um rotulo
                # que amanha significa outro arquivo seria guardar a resposta
                # errada. Revisar um livro leva dias — reabrir no capitulo em que
                # se estava e o ponto.
                "file_filter": self.selected_source_file() or "",
                # A orientacao dos dois textos (ROADMAP 19, item 1).
                "side_by_side": self.side_by_side,
                # O quadro do tabuleiro fechado ou aberto (ROADMAP 28.8).
                "board_collapsed": self.board_collapsed,
                "similar_collapsed": self.similar_collapsed,
                "suggestions_collapsed": self.suggestions_collapsed,
                "list_tools_collapsed": self.list_tools_collapsed,
                "save_and_advance": bool(self.save_and_advance_var.get()),
            },
            window=self.win,
            sashes=(
                ("main_sash_y", self.main_pane, 0),
                *((("bottom_sash_x", self.bottom_pane, 0),) if not self.suggestions_collapsed else ()),
                # O divisor dos textos grava sob a chave da orientacao ATIVA, e no
                # eixo dela: as duas posicoes convivem no arquivo, e trocar de
                # orientacao devolve a proporcao que o usuario escolheu para
                # aquela — e nao a da outra, que mediria a dimensao errada.
                (
                    self.texts_sash_key(),
                    self.texts_pane,
                    0,
                    0 if self.side_by_side else 1,
                ),
            ),
        )

    def update_suggestion_toggle(self):
        self.btn_toggle_suggestions.configure(
            text="Mostrar sugestões" if self.suggestions_collapsed else "Ocultar sugestões"
        )

    def toggle_suggestions(self):
        if self.suggestions_collapsed:
            self.bottom_pane.add(self.sugg_frame, minsize=SUGGESTION_PANE_MIN)
            self.suggestions_collapsed = False
            self.win.update_idletasks()
            restore_sash(self.bottom_pane, self.editor_settings.get("bottom_sash_x"), EDITOR_PANE_MIN)
        else:
            self.save_editor_settings()
            self.bottom_pane.forget(self.sugg_frame)
            self.suggestions_collapsed = True
        self.update_suggestion_toggle()
        self.save_editor_settings()

    def restore_pane_positions(self):
        """Recoloca os divisores nas posicoes gravadas.

        **Quem impede o terceiro painel de pagar a conta e o `minsize`, e nao um
        teto calculado aqui.** Isto foi medido (ROADMAP 22.10): o `PanedWindow`
        do Tk honra o `minsize` dos vizinhos ao POSICIONAR um divisor, e nao so
        ao arrasta-lo — com `BOTTOM_PANE_MIN` declarado, uma posicao gravada de
        900 px numa tela larga e recolocada em 320 numa janela estreita, sozinha.

        A primeira versao deste metodo calculava um teto do que a janela tinha
        naquele instante, e uma mutacao mostrou que ele era uma segunda tranca —
        removida, nada mudava. Pior: `restore_pane_positions` roda agendado, a
        largura ainda pode nao ser a final, e o teto tirado de uma largura velha
        ENCOLHIA a lista abaixo do que o usuario tinha escolhido (442 px medidos
        onde ele pediu 900).

        Os maximos tambem sairam. O antigo prendia a lista em 520 px: quem
        arrumasse um painel de 700 numa tela grande o perdia a cada abertura, e o
        que protegia a janela nunca foi esse numero.
        """
        restore_sash(
            self.main_pane, self.editor_settings.get("main_sash_y"), LIST_PANE_MIN
        )
        restore_sash(
            self.bottom_pane,
            self.editor_settings.get("bottom_sash_x"),
            EDITOR_PANE_MIN,
        )
        self.restore_texts_sash()

    def cancel_draft_save(self):
        if self.state.draft_save_after is None:
            return
        try:
            self.win.after_cancel(self.state.draft_save_after)
        except tk.TclError:
            pass
        self.state.draft_save_after = None

    def draft_text(self):
        return self.trans_text.get("1.0", tk.END).rstrip("\n")

    def clear_current_draft(self, persist=True):
        if not self.current["id"]:
            self.draft_label.configure(text="")
            return

        comment_id = self.current["id"]
        # Mantem o snapshot local coerente...
        clear_editor_draft(self.settings, self.app.output_db, self.lang, comment_id)

        if persist:
            # ...e limpa o rascunho relendo o disco, para nao apagar o que a
            # outra janela gravou (garantia R4 da SPEC.md).
            try:
                update_settings(
                    lambda disk: clear_editor_draft(
                        disk, self.app.output_db, self.lang, comment_id
                    )
                )
            except OSError:
                self.draft_label.configure(
                    text="Falha ao limpar rascunho",
                    text_color=ERROR_TEXT_COLOR,
                )
                return
        self.draft_label.configure(text="", text_color=MUTED_TEXT_COLOR)

    def persist_current_draft(self):
        """Grava o rascunho da linha aberta — o disco, fora da thread do Tk.

        Cada gravacao rele o JSON inteiro de configuracoes, serializa tudo e troca o
        arquivo de nome (garantia R4). Na thread do Tk, isso e um engasgo na
        digitacao em disco lento ou com antivirus no caminho — o programa parava
        entre duas teclas (ROADMAP 19, item 10).

        O que roda na thread e SO o disco. Os valores sao capturados aqui, na thread
        principal, e o resultado volta por `after`: a thread nao le widget e nao
        escreve rotulo, que e a garantia C1.

        O snapshot em memoria (`self.settings`) e atualizado AQUI, e nao la: ele e
        lido pela propria janela — se a linha for reaberta antes de a gravacao
        terminar, o rascunho tem de estar visivel.
        """
        self.state.draft_save_after = None
        if not self.current["id"]:
            self.draft_label.configure(text="")
            return

        comment_id = self.current["id"]
        text = self.draft_text()
        base = self.current["saved_trans"]

        if text == base:
            self.clear_current_draft(persist=True)
            return

        set_editor_draft(
            self.settings, self.app.output_db, self.lang, comment_id, text, base
        )
        db_path = self.app.output_db
        lang = self.lang
        resultado = queue.SimpleQueue()

        def gravar():
            try:
                update_settings(
                    lambda disk: set_editor_draft(
                        disk, db_path, lang, comment_id, text, base
                    )
                )
            except OSError:
                resultado.put(False)
                return
            except Exception:
                logging.exception("Falha inesperada ao salvar rascunho")
                resultado.put(False)
                return
            resultado.put(True)

        def acompanhar():
            try:
                ok = resultado.get_nowait()
            except queue.Empty:
                self.win.after(20, acompanhar)
                return
            self.report_draft_saved(ok)

        self.win.after(20, acompanhar)
        threading.Thread(target=gravar, daemon=True).start()

    def report_draft_saved(self, ok):
        """Volta para a thread do Tk e escreve o rotulo (garantia C1).

        Tolera a janela ter sumido no meio da gravacao: fechar o editor durante um
        `after` pendente levanta `TclError`, e nao ha mais ninguem a quem avisar.
        """
        def aplicar():
            if not self.win.winfo_exists():
                return
            if ok:
                self.draft_label.configure(
                    text=f"Rascunho salvo {datetime.now().strftime('%H:%M:%S')}",
                    text_color=MUTED_TEXT_COLOR,
                )
            else:
                self.draft_label.configure(
                    text="Falha ao salvar rascunho",
                    text_color=ERROR_TEXT_COLOR,
                )

        try:
            self.win.after(0, aplicar)
        except (tk.TclError, RuntimeError):  # pragma: no cover - janela ja fechada
            pass

    def schedule_draft_save(self):
        if self.state.loading or not self.current["id"]:
            return
        self.cancel_draft_save()
        self.draft_label.configure(text="Salvando rascunho...", text_color=MUTED_TEXT_COLOR)
        self.state.draft_save_after = self.win.after(
            DRAFT_SAVE_DELAY_MS, self.persist_current_draft
        )

    def set_dirty(self, value, autosave_draft=True):
        self.state.dirty = value
        if value:
            self.dirty_label.configure(text="Alterações não salvas", text_color=WARNING_TEXT_COLOR)
            if autosave_draft:
                self.schedule_draft_save()
        else:
            self.cancel_draft_save()
            self.dirty_label.configure(text="Salvo", text_color=OK_TEXT_COLOR)

    def update_counts_label(self):
        contagens = self.state.status_counts
        # Rejeitadas e em duvida so aparecem quando existem: um "Rejeitadas: 0" fixo
        # no rodape de quem nunca usou o recurso e ruido, e o rodape ja e a linha mais
        # cheia da janela.
        extras = ""
        rejeitadas = contagens.get(REVIEW_STATUS_REJECTED, 0)
        duvidas = contagens.get(REVIEW_STATUS_DOUBT, 0)
        if rejeitadas:
            extras += f" · Rejeitadas: {rejeitadas}"
        if duvidas:
            extras += f" · Em dúvida: {duvidas}"
        self.counts_label.configure(
            text=(
                f"Todas: {contagens['total']} · "
                f"Pendentes: {contagens['pending']} · "
                f"Verificadas: {contagens['verified']} · "
                f"QA: {contagens['qa']}{extras}"
            )
        )

    def update_selection_label(self):
        index = self.get_index()
        if index is None or not self.state.rows:
            self.selection_label.configure(text=f"Item 0/{self.state.total_rows}")
            return

        absolute_index = page_offset(self.state.page_index, PAGE_SIZE) + index + 1
        self.selection_label.configure(
            text=f"Item {absolute_index}/{self.state.total_rows} · {self.current_pair()}"
        )

    def set_origin_text(self, texto, total=0):
        """Poe (ou tira) a linha de procedencia do original.

        Sem procedencia ela **sai do grid**, e nao fica como rotulo vazio: as
        linhas gravadas antes desta versao sao a maioria de um banco antigo, e uma
        faixa em branco acima do texto em todas elas seria altura roubada do
        comentario para nao dizer nada. E o mesmo padrao do aviso de conflito do
        editor de glossario.

        `total` e quantas posicoes existem ao todo, e nao quantas cabem no
        rotulo. Com mais de uma, o rotulo vira um alvo de clique — e o cursor de
        mao e o unico sinal disso, porque um "(ver todas)" no texto gastaria a
        largura que o item 18.4 mediu como escassa justamente aqui.
        """
        self.origin_occurrences = total
        self.origin_label.configure(text=texto)
        try:
            self.origin_label.configure(cursor="hand2" if total > 1 else "")
        except tk.TclError:  # pragma: no cover - cursor sem suporte
            pass
        if texto:
            self.origin_label.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        else:
            self.origin_label.grid_remove()

    def open_occurrences_window(self, _event=None):
        """A lista de TODAS as posicoes deste comentario (ROADMAP 22.11).

        Modeless e copiavel, como a janela de estatisticas e a de historico: o
        revisor confere os capitulos com a traducao a vista, e cola a lista num
        recado se precisar. So abre com mais de uma posicao — com uma so, o
        rodape ja e a lista inteira, e uma janela para repetir o que esta na tela
        seria um clique acidental com janela de premio.

        A consulta e a mesma do rodape, sem limite. Ela ja e paga a cada troca de
        linha; esta e a segunda vez, e so quando alguem pede.
        """
        if not self.current["id"] or getattr(self, "origin_occurrences", 0) <= 1:
            return None

        janela = getattr(self, "occurrences_win", None)
        if janela is not None and janela.winfo_exists():
            janela.destroy()

        with closing(initialize_database(self.app.output_db)) as conn:
            posicoes, total = fetch_comment_occurrences(
                conn.cursor(),
                self.current["id"],
                limit=None,
                preferred_file=self.selected_source_file(),
            )

        janela = ctk.CTkToplevel(self.win)
        self.occurrences_win = janela
        janela.title(f"Posições deste comentário ({total})")
        janela.geometry("560x360")
        janela.minsize(360, 220)
        janela.transient(self.win)
        bring_window_to_front(janela, self.win, maximize=False)
        janela.columnconfigure(0, weight=1)
        janela.rowconfigure(1, weight=1)

        ctk.CTkLabel(
            janela,
            text=f"A mesma tradução serve a {total} posição(oes):",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))

        texto = tk.Text(
            janela,
            wrap=tk.NONE,
            relief=tk.FLAT,
            borderwidth=0,
            font=self.body_font,
            bg=self.text_bg,
            fg=self.text_fg,
            insertbackground=self.text_fg,
            padx=8,
            pady=6,
        )
        barra = tk.Scrollbar(janela, orient=tk.VERTICAL, command=texto.yview)
        texto.configure(yscrollcommand=barra.set)
        texto.grid(row=1, column=0, sticky="nsew", padx=(12, 0), pady=(0, 8))
        barra.grid(row=1, column=1, sticky="ns", pady=(0, 8), padx=(0, 12))
        texto.insert("1.0", "\n".join(format_occurrence_lines(posicoes)))
        # `disabled` e o mesmo estado do texto do original: no Tk ele impede
        # digitar e continua permitindo selecionar e copiar, que e metade do
        # motivo desta janela existir.
        texto.configure(state=tk.DISABLED)

        ctk.CTkButton(janela, text="Fechar", width=100, command=janela.destroy).grid(
            row=2, column=0, columnspan=2, sticky="e", padx=12, pady=(0, 12)
        )
        return janela

    def show_occurrence_contexts(self):
        """Compara as posições registradas sem alterar tradução ou memória."""
        if getattr(self, "context_diagnostic_pending", False) or not self.current.get("id"):
            return
        identity = tuple(self.current.get(key) for key in ("id", "orig", "source_language", "target_language"))
        db_path = self.app.output_db
        self.context_diagnostic_pending = True

        def work(task):
            task.raise_if_canceled()
            with closing(open_database_readonly(db_path)) as conn:
                conn.set_progress_handler(lambda: 1 if task.cancelado() else 0, 1000)
                try:
                    return summarize_occurrence_contexts(conn.cursor(), identity[0],
                                                         check_canceled=task.raise_if_canceled)
                except sqlite3.OperationalError:
                    task.raise_if_canceled()
                    raise

        def done(result):
            self.context_diagnostic_pending = False
            now = tuple(self.current.get(key) for key in ("id", "orig", "source_language", "target_language"))
            if now != identity:
                self.show_message("A linha mudou durante a consulta; tente novamente")
                return
            messagebox.showinfo("Contextos registrados", format_occurrence_context_summary(result), parent=self.win)

        def failed(exc):
            self.context_diagnostic_pending = False
            self.show_message(f"Não foi possível consultar contextos: {exc}")

        def canceled(_value):
            self.context_diagnostic_pending = False
            self.show_message("Consulta de contextos cancelada")

        run_with_progress(self.win, "Consultar contextos", work, on_success=done, on_error=failed,
                          on_cancel=canceled, message="Comparando posições registradas...")

    def current_pair(self):
        """O par de idiomas da linha carregada, como `Inglês -> pt`.

        Sai da LINHA e nao do filtro: com "Origem: Todos" os dois divergem, e e
        justamente nesse caso que a informacao importa — e o unico momento em que
        a lista mistura idiomas de origem.
        """
        origem = self.current.get("source_language") or ""
        return f"{language_label(origem)} -> {self.lang}"

    def current_row_languages(self):
        """`(origem, destino)` da LINHA aberta — o par com que a QA a avalia.

        Nao confundir com `scoped_languages`, que e o par do FILTRO: la "Todos"
        vira `""` de proposito, porque uma regra de glossario com escopo nao pode
        valer para uma lista que mistura origens. Aqui a pergunta e outra — de
        que lingua veio ESTE texto —, e quem responde e a linha que o `load_item`
        carregou.

        Existe para que a avaliacao da TELA e a da COLUNA materializada leiam o
        par do mesmo lugar. As duas divergindo e a garantia R6 quebrada por
        dentro da janela (garantia Q3, ROADMAP 22.2).
        """
        return (
            self.current.get("source_language") or "",
            self.current.get("target_language") or self.lang,
        )

    def update_quality_warnings(self):
        """Os avisos do texto que esta NA TELA, avaliado com o par da linha.

        **O par nao e detalhe.** A heuristica de terminologia (garantia Q1) so
        roda com ele, e a coluna materializada — que e quem decide o marcador da
        lista e o filtro "Avisos QA" — sempre o passou. Sem o par aqui, uma linha
        cujo unico problema fosse terminologia dizia "QA: sem avisos" em verde
        enquanto a lista a marcava com "⚠ QA" e o filtro a mostrava: R6 violada
        entre dois pontos da MESMA janela (garantia Q3, ROADMAP 22.2).

        O texto avaliado e o do WIDGET, e nao o do banco — e ele que o revisor
        esta vendo, e o aviso tem de acompanhar o que ele acabou de digitar.

        **Sem linha aberta nao ha o que avaliar**, e a saida vem antes de tudo. O
        codigo anterior avaliava assim mesmo: com o editor vazio, "traducao
        vazia" e um aviso VERDADEIRO sobre coisa nenhuma, e ele aparecia em ambar
        na abertura de um banco sem linhas. O ramo que existia para esse caso
        nunca era alcancado, porque o aviso chegava antes dele.
        """
        if not self.current["id"]:
            self.qa_label.configure(text="", text_color=OK_TEXT_COLOR)
            self.highlight_spelling()
            return

        origem, destino = self.current_row_languages()
        warnings = evaluate_translation_quality(
            self.current["orig"],
            self.trans_text.get("1.0", tk.END),
            origem,
            destino,
        )
        # O corretor de prosa e o unico recurso da janela que pode estar AUSENTE
        # por idioma, e um sublinhado que nunca aparece nao distingue "sem erro"
        # de "sem dicionario". A frase entra na mesma linha do QA porque e a
        # mesma pergunta ("o que esta errado nesta linha?"), e sai sozinha
        # quando nao ha aviso nenhum (ROADMAP 26).
        sem_dicionario = prose_spellcheck.unsupported_language_notice(destino)
        if warnings:
            self.qa_label.configure(
                text="QA: " + " | ".join(warnings),
                text_color=WARNING_TEXT_COLOR,
            )
        elif sem_dicionario:
            self.qa_label.configure(text=sem_dicionario, text_color=OK_TEXT_COLOR)
        else:
            self.qa_label.configure(text="QA: sem avisos", text_color=OK_TEXT_COLOR)

        self.highlight_spelling()

    def update_history_label(self):
        if not self.current["id"]:
            self.history_label.configure(text="")
            return

        self.history_label.configure(
            text=(
                f"Criada: {format_timestamp(self.current['created_at'])} | "
                f"Editada: {format_timestamp(self.current['updated_at'])} | "
                f"Verificada: {format_timestamp(self.current['verified_at'])}"
            )
        )

    def set_current_history(self, row):
        self.current["created_at"] = row[2] or "" if len(row) > 2 else ""
        self.current["updated_at"] = row[3] or "" if len(row) > 3 else ""
        self.current["verified_at"] = row[4] or "" if len(row) > 4 else ""
        self.update_history_label()

    def text_index_for_offset(self, offset):
        return f"1.0+{max(0, int(offset))}c"

    def clear_find_highlights(self):
        self.trans_text.tag_remove("find_match", "1.0", tk.END)
        self.trans_text.tag_remove("find_current", "1.0", tk.END)
        self.state.current_find_match = None

    def editor_find_ranges(self):
        return find_text_ranges(
            self.draft_text(),
            self.editor_find_text.get(),
            case_sensitive=self.editor_case_sensitive.get(),
        )

    def highlight_find_ranges(self, ranges, current_range=None):
        self.trans_text.tag_remove("find_match", "1.0", tk.END)
        self.trans_text.tag_remove("find_current", "1.0", tk.END)

        for start, end in ranges:
            self.trans_text.tag_add(
                "find_match",
                self.text_index_for_offset(start),
                self.text_index_for_offset(end),
            )

        if current_range is not None:
            start, end = current_range
            self.trans_text.tag_add(
                "find_current",
                self.text_index_for_offset(start),
                self.text_index_for_offset(end),
            )
            self.trans_text.tag_raise("find_current")

    def refresh_find_matches(self, keep_current=True):
        if not self.editor_find_text.get():
            self.clear_find_highlights()
            return []

        ranges = self.editor_find_ranges()
        current_range = None
        if keep_current and self.state.current_find_match in ranges:
            current_range = self.state.current_find_match
        self.state.current_find_match = current_range
        self.highlight_find_ranges(ranges, current_range)
        return ranges

    def select_find_match(self, ranges, index):
        if not ranges:
            self.clear_find_highlights()
            return

        index = index % len(ranges)
        current_range = ranges[index]
        self.state.current_find_match = current_range
        self.highlight_find_ranges(ranges, current_range)

        start, end = current_range
        start_index = self.text_index_for_offset(start)
        end_index = self.text_index_for_offset(end)
        self.trans_text.tag_remove(tk.SEL, "1.0", tk.END)
        self.trans_text.tag_add(tk.SEL, start_index, end_index)
        self.trans_text.mark_set(tk.INSERT, end_index)
        self.trans_text.see(start_index)
        self.trans_text.focus_set()
        self.show_message(f"Ocorrencia {index + 1}/{len(ranges)}")

    def find_next_in_translation(self, _event=None):
        if not self.editor_find_text.get():
            self.editor_find_entry.focus_set()
            self.show_message("Digite o texto da busca")
            return "break"

        ranges = self.refresh_find_matches()
        if not ranges:
            self.show_message("Nenhuma ocorrencia encontrada")
            return "break"

        if self.state.current_find_match in ranges:
            offset = self.state.current_find_match[1]
        else:
            try:
                offset = len(self.trans_text.get("1.0", tk.INSERT))
            except tk.TclError:
                offset = 0

        for index, (start, _end) in enumerate(ranges):
            if start >= offset:
                self.select_find_match(ranges, index)
                return "break"

        self.select_find_match(ranges, 0)
        return "break"

    def replace_current_in_translation(self, _event=None):
        if not self.current["id"]:
            return "break"
        if not self.editor_find_text.get():
            self.editor_find_entry.focus_set()
            self.show_message("Digite o texto da busca")
            return "break"

        ranges = self.refresh_find_matches()
        if not ranges:
            self.show_message("Nenhuma ocorrencia para substituir")
            return "break"

        match = self.state.current_find_match
        if match not in ranges:
            match = ranges[0]
        start, end = match
        replacement = self.editor_replace_text.get()
        self.trans_text.delete(self.text_index_for_offset(start), self.text_index_for_offset(end))
        self.trans_text.insert(self.text_index_for_offset(start), replacement)
        self.set_dirty(True)
        self.refresh_suggestions()
        self.update_quality_warnings()

        next_offset = start + len(replacement)
        ranges = self.refresh_find_matches(keep_current=False)
        if ranges:
            for index, (match_start, _match_end) in enumerate(ranges):
                if match_start >= next_offset:
                    self.select_find_match(ranges, index)
                    break
            else:
                self.select_find_match(ranges, 0)

        self.show_message("Ocorrencia substituida")
        return "break"

    def replace_all_in_translation(self):
        if not self.current["id"]:
            return
        if not self.editor_find_text.get():
            self.editor_find_entry.focus_set()
            self.show_message("Digite o texto da busca")
            return

        new_text, count = replace_all_text(
            self.draft_text(),
            self.editor_find_text.get(),
            self.editor_replace_text.get(),
            case_sensitive=self.editor_case_sensitive.get(),
        )
        if count == 0:
            self.show_message("Nenhuma ocorrencia para substituir")
            return

        self.set_translation_text(new_text, mark_dirty=True, keep_undo=True)
        self.refresh_find_matches(keep_current=False)
        self.show_message(f"{count} ocorrencia(s) substituida(s)")

    def set_translation_text(self,
        text,
        mark_dirty=False,
        autosave_draft=True,
        insert_offset=None,
        focus_editor=False,
        keep_undo=False,
    ):
        """Poe `text` no editor da traducao.

        `keep_undo` decide se a pilha de desfazer do Tk sobrevive, e a pergunta
        que responde e uma so: **a linha aberta mudou?**

        **Trocando de linha, a pilha tem de morrer.** Um Ctrl+Z que atravessasse
        a troca traria o texto da linha ANTERIOR para dentro desta — e a gravacao
        ao navegar o levaria para o banco, escrevendo numa linha a traducao de
        outra. Por isso o padrao e apagar: um chamador novo que esqueca o
        argumento erra para o lado seguro.

        **Reescrevendo a MESMA linha, ela tem de sobreviver** (garantia F14,
        ROADMAP 22.4). "Copiar original", "Aplicar selecionada", "Aplicar todas"
        e o "Todos" da busca-e-troca reescrevem o texto inteiro de uma vez — sao
        as acoes que mais pedem um Ctrl+Z — e eram justamente as que o
        desligavam. "Trocar", que edita o widget com `delete`/`insert` sem passar
        por aqui, sempre teve desfazer: a diferenca era efeito colateral do
        caminho de carga, e nao decisao.

        A substituicao inteira entra como **um** passo de desfazer. Os
        separadores automaticos sao desligados no meio dela de proposito: sem
        isso o `delete` e o `insert` viram dois Ctrl+Z para uma acao so, e o
        primeiro deles deixa o editor vazio.
        """
        self.state.loading = True
        try:
            if keep_undo:
                self.trans_text.configure(autoseparators=False)
                self.trans_text.edit_separator()
            self.trans_text.delete("1.0", tk.END)
            self.trans_text.insert("1.0", text or "")
            if keep_undo:
                self.trans_text.edit_separator()
            else:
                self.trans_text.edit_reset()
            self.trans_text.edit_modified(False)
        except tk.TclError:
            pass
        finally:
            if keep_undo:
                try:
                    self.trans_text.configure(autoseparators=True)
                except tk.TclError:  # pragma: no cover - widget ja destruido
                    pass
        self.state.loading = False
        self.set_dirty(mark_dirty, autosave_draft=autosave_draft)
        self.refresh_suggestions()
        self.update_quality_warnings()
        self.refresh_find_matches(keep_current=False)
        if insert_offset is not None:
            insert_index = self.text_index_for_offset(insert_offset)
            self.trans_text.mark_set(tk.INSERT, insert_index)
            self.trans_text.see(insert_index)
            self.trans_text.tag_remove(tk.SEL, "1.0", tk.END)
        if focus_editor:
            self.trans_text.focus_set()

    def on_translation_modified(self, _event=None):
        try:
            modified = self.trans_text.edit_modified()
            self.trans_text.edit_modified(False)
        except tk.TclError:
            return
        if modified and not self.state.loading:
            # A partir daqui a alteracao e do usuario, nao mais das regras
            # automaticas: a gravacao ao navegar volta a ser legitima.
            self.current["auto_only"] = False
            self.set_dirty(True)
            self.update_quality_warnings()
            self.refresh_find_matches()

    def update_layout_button(self):
        """O botao mostra o que ele VAI fazer, e nao o estado atual.

        Um botao que anuncia o estado obriga a decorar qual desenho significa o
        que; anunciando o destino, ele se le como um comando. O texto vai junto do
        simbolo no tooltip — que o CustomTkinter nao tem —, entao o simbolo carrega
        a orientacao de destino: colunas para lado a lado, linhas para empilhado.
        """
        self.btn_layout.configure(text="▤" if self.side_by_side else "▥")

    def toggle_side_by_side(self):
        """Troca a orientacao dos dois textos (ROADMAP 19, item 1).

        `configure(orient=...)` em vez de reconstruir os painéis: o texto digitado,
        a pilha de desfazer do Tk, a selecao e as marcas de busca vivem DENTRO dos
        widgets, e recria-los perderia os quatro — no meio de uma edicao nao
        salva.
        """
        self.side_by_side = not self.side_by_side
        self.texts_pane.configure(
            orient=tk.HORIZONTAL if self.side_by_side else tk.VERTICAL
        )
        self.update_layout_button()
        # A posicao gravada e por orientacao: o divisor horizontal mede largura e o
        # vertical mede altura, e reaproveitar o numero de um no outro poria o
        # divisor num lugar sem relacao com o que o usuario escolheu.
        self.win.after_idle(self.restore_texts_sash)
        self.save_editor_settings()

    def texts_sash_key(self):
        return "texts_sash_x" if self.side_by_side else "texts_sash_y"

    def restore_texts_sash(self):
        restore_sash(
            self.texts_pane,
            self.editor_settings.get(self.texts_sash_key()),
            120,
            axis=0 if self.side_by_side else 1,
        )

    def apply_font_size(self):
        size = self.state.font_size
        self.body_font.configure(size=size)
        self.body_bold_font.configure(size=size, weight="bold")
        self.row_font.configure(size=max(10, size - 1))
        self.suggestion_font.configure(size=max(10, size - 1))
        self.font_label.configure(text=f"{size} pt")
        for text in (self.orig_text, self.trans_text):
            text.tag_configure("bold", font=self.body_bold_font)
            text.tag_configure("glossary_hit", font=self.body_bold_font)

    def adjust_font(self, delta):
        self.state.font_size = max(9, min(24, self.state.font_size + delta))
        self.apply_font_size()
        self.save_editor_settings()

    def toggle_bold_view(self):
        """Liga e desliga o negrito de LEITURA do editor inteiro.

        O estado ligado tem de se ver nos DOIS temas (garantia F18, ROADMAP
        22.8). Ele era `("#3b82f6", "#1f6aa5")` contra `("#3B8ED0", "#1F6AA5")`
        do desligado: no escuro, `#1f6aa5` e `#1F6AA5` sao a MESMA cor, byte a
        byte — clicar o botao no tema escuro nao mudava nada na tela. No claro a
        diferenca era (0, -12, +38) em RGB, sutil demais para um estado.

        Hoje a cor ligada e de outra familia e vem com borda: duas diferencas, e
        a borda funciona mesmo para quem nao distingue os dois azuis.

        E o desligado volta ao par do TEMA, e nao a um par copiado a mao: os
        hexes que estavam aqui eram os do tema padrao transcritos, e nao
        acompanhariam uma troca de tema do CustomTkinter.
        """
        self.state.bold_view = not self.state.bold_view
        if self.state.bold_view:
            self.trans_text.configure(font=self.body_bold_font)
            self.btn_bold.configure(
                fg_color=BOLD_ACTIVE_COLOR,
                hover_color=BOLD_ACTIVE_HOVER_COLOR,
                border_width=2,
                border_color=BOLD_ACTIVE_BORDER_COLOR,
            )
        else:
            self.trans_text.configure(font=self.body_font)
            fg_color, hover_color = theme_button_colors()
            self.btn_bold.configure(
                fg_color=fg_color, hover_color=hover_color, border_width=0
            )

    def toggle_bold_selection(self, _event=None):
        """Marca (ou desmarca) em negrito o trecho selecionado da traducao.

        Existia no projeto original e se perdeu quando o botao "B" passou a
        alternar a fonte do editor inteiro (`toggle_bold_view`). Sao recursos
        diferentes e ambos uteis: um e leitura, o outro e marcacao. O botao
        continua com o alternador de fonte, junto dos controles A-/A+ onde ele
        pertence; a marcacao voltou no `Ctrl+B`, que e o gesto universal para
        "negrito no que esta selecionado".

        A marca e **visual e da sessao**: a tag do Tk nao vai para o banco, e
        recarregar a traducao a desfaz. Era assim no original, e faz sentido —
        o que se grava e o texto do comentario, nao a formatacao de quem revisa.
        """
        try:
            inicio = self.trans_text.index(tk.SEL_FIRST)
            fim = self.trans_text.index(tk.SEL_LAST)
        except tk.TclError:
            self.show_message("Selecione um trecho da tradução")
            return "break"

        if "bold" in self.trans_text.tag_names(inicio):
            self.trans_text.tag_remove("bold", inicio, fim)
        else:
            self.trans_text.tag_add("bold", inicio, fim)
        return "break"

    def glossary_vocabulary(self):
        """A terminologia do glossario DESTA janela, para o corretor nao marca-la.

        Calculada uma vez por carga do glossario e nao por tecla: sao ~2.000
        palavras varridas de ~6.000 regras, e refaze-las a cada caractere e o
        mesmo desperdicio que `highlight_glossary_hits` ja tinha corrigido lendo
        o texto uma vez em vez de por regra.

        O cache e invalidado comparando a IDENTIDADE das listas, e nao o
        conteudo: `reload_glossary` troca os objetos, entao `is` responde a
        pergunta sem varrer nada.
        """
        atual = (id(self.glossary), id(self.automatic_glossary))
        if self._prose_glossary_key != atual:
            self._prose_glossary_key = atual
            self._prose_glossary_vocabulary = (
                prose_spellcheck.glossary_vocabulary(self.glossary)
                | prose_spellcheck.glossary_vocabulary(self.automatic_glossary)
            )
        return self._prose_glossary_vocabulary

    def build_writing_panel(self):
        self.writing_assistant = getattr(self.app, "writing_assistant", None) or get_shared_writing_assistant()
        self.writing_controller = WritingController(self.writing_assistant)
        self.writing_version = 0
        self._writing_history = TextUndoHistory(self.trans_text)
        self._writing_history.allow_action = self._allow_writing_native_action
        self._writing_undone_tokens = set()
        self._writing_window_token = object()
        self._writing_closed = False
        self._writing_busy = False
        self._writing_delivering = False
        self._writing_deferred_refresh = set()
        self._writing_internal_undo_token = None
        self._writing_signature = None
        self._writing_request = None
        self._writing_result = None
        self._writing_debounce = None
        self._writing_poll = None
        self._writing_ignored_once = set()
        self._writing_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="writing-editor")
        self._writing_job = None
        self._writing_dialog = None
        self.writing_settings = read_writing_settings(self.settings)
        self._writing_settings_revision = writing_settings_revision()
        for name, default in (("writing_session_words", set()), ("writing_session_rules", set()),
                              ("writing_editors", []), ("writing_bulk_undo", {})):
            if not hasattr(self.app, name):
                setattr(self.app, name, default)
        self.app.writing_editors.append(self)
        self.writing_panel = WritingPanel(
            self.main_pane, on_select=self.focus_writing_issue, on_apply=self.apply_issue,
            on_apply_all=self.apply_all_identical, on_ignore_once=self.ignore_once,
            on_ignore_session=self.ignore_session, on_add_personal=self.add_personal_word,
            on_disable_rule=self.disable_rule, on_undo_bulk=self.undo_writing_bulk,
            on_settings=self.open_writing_settings,
            on_retry_suggestions=lambda issue: self.writing_controller.request_suggestions(issue, retry=True),
        )
        self.main_pane.add(self.writing_panel, minsize=WRITING_RAIL_MIN, width=300, stretch="never")
        self.writing_panel.on_collapse = self._layout_writing_panel
        self.win.bind("<Configure>", self._writing_resize, add="+")
        self.trans_text.bind("<ButtonRelease-1>", self._writing_click, add="+")
        self.trans_text.bind("<<Undo>>", lambda _event: (self.undo_translation(), "break")[1])
        self.trans_text.bind("<<Redo>>", lambda _event: (self.redo_translation(), "break")[1])
        self.trans_text.tag_configure("writing_spelling", foreground=self.spell_error_fg, underline=True)
        self.trans_text.tag_configure("writing_grammar", foreground=self.grammar_error_fg, underline=True)
        self._writing_poll = self.win.after(60, self.poll_writing)

    def open_writing_settings(self):
        from .settings_window import open_settings_window
        return open_settings_window(self.app)

    def _writing_resize(self, event):
        if event.widget is self.win and not self._writing_closed:
            self.writing_panel.set_available_width(event.width)

    def _layout_writing_panel(self, collapsed):
        panel = self.writing_panel
        attached = str(panel) in {str(pane) for pane in self.main_pane.panes()}
        # A narrow window cannot fit three full-width panes. Open the review
        # as a drawer over the right side, preserving the text pane's minimum.
        if not collapsed and panel.available_width < 1550:
            if attached:
                self.main_pane.forget(panel)
            panel.place(relx=1, rely=0, relheight=1, anchor="ne")
            panel.lift()
        else:
            panel.place_forget()
            width = 42 if collapsed else 300
            if not attached:
                self.main_pane.add(panel, minsize=WRITING_RAIL_MIN, width=width, stretch="never")
            else:
                self.main_pane.paneconfigure(panel, width=width)

    def _allow_writing_native_action(self, action, token):
        if self._writing_closed:
            return False
        if action == "undo" and token is not None and token is self._writing_internal_undo_token:
            self._writing_internal_undo_token = None
            return True
        if self._writing_busy:
            return False
        if action == "undo":
            return self._allow_native_undo(token)
        if token in self._writing_undone_tokens:
            self.show_message("Para reaplicar o lote, crie uma nova prévia no livro.")
            return False
        return True

    def _allow_native_undo(self, token):
        """Ctrl+Z sobre o lote do assistente desfaz o lote inteiro, e nao so este texto."""
        bulk = self._current_writing_bulk()
        if (bulk and token is not None and token is bulk["native_token"]
                and bulk["window"] is self._writing_window_token):
            self.undo_writing_bulk()
            return False
        return True

    def writing_glossary_terms(self, *, whole_book=False):
        terms = {str(term) for entry in (*self.glossary, *self.automatic_glossary)
                 for term in entry[:2] if term}
        entries = self._writing_scoped_terms()
        source, target = self.current_row_languages()
        for original, replacement, scope in entries:
            if _writing_scope_applies(scope, source, target, whole_book):
                terms.update(term for term in (original, replacement) if term)
        return frozenset(terms)

    def _writing_scoped_terms(self):
        snapshot = getattr(self, "suggestion_catalog_snapshot", None)
        if snapshot is not None:
            return ((e.original_text, e.replacement_text, e.scope) for e in snapshot.entries)
        return ((entry[0], entry[1], entry[4]) for entry in getattr(self, "_writing_legacy_terms", ()))

    def writing_request(self):
        return WritingRequest(
            self.draft_text(), self.writing_version, self.current_row_languages()[1] or self.lang,
            self.current["orig"], self.writing_glossary_terms(),
            frozenset(self.app.writing_session_words),
            frozenset(self.writing_settings["disabled_rule_ids"]) | frozenset(self.app.writing_session_rules),
            self.writing_settings["grammar_enabled"],
        )

    def highlight_spelling(self):
        """Invalidate immediately; schedule providers without touching Tk in workers."""
        if not hasattr(self, "writing_controller") or self._writing_closed:
            return
        request = self.writing_request()
        signature = (self.current["id"], request.text, request.target_language, request.source_text,
                     request.glossary_terms, request.session_ignored_words, request.disabled_rule_ids,
                     request.grammar_enabled, self.writing_settings["spelling_enabled"],
                     tuple(self.writing_settings["visible_categories"]))
        if signature == self._writing_signature:
            return
        self._writing_signature = signature
        self.writing_version += 1
        self.writing_controller.cancel_context()
        self._writing_request = None
        self._writing_result = None
        self._writing_ignored_once.clear()
        if self._writing_debounce is not None:
            self.win.after_cancel(self._writing_debounce)
            self._writing_debounce = None
        self._clear_writing_tags()
        enabled = self.writing_settings["spelling_enabled"] or self.writing_settings["grammar_enabled"]
        self.writing_panel.set_snapshot((), _writing_idle_status(enabled))
        if self.current["id"] and enabled:
            self._writing_debounce = self.win.after(280, self._submit_writing)

    def _clear_writing_tags(self):
        for tag in ("spell_error", "writing_spelling", "writing_grammar"):
            self.trans_text.tag_remove(tag, "1.0", tk.END)

    def _submit_writing(self):
        self._writing_debounce = None
        if self._writing_closed:
            return
        # A debounce may fire before the periodic event consumer. Honor a
        # committed disable before scheduling any new provider work.
        if self._sync_writing_preferences():
            return
        if not (self.writing_settings["spelling_enabled"] or self.writing_settings["grammar_enabled"]):
            return
        self._writing_request = self.writing_request()
        self.writing_controller.submit(self._writing_request, record_id=str(self.current["id"]))

    def _sync_writing_preferences(self):
        revision = writing_settings_revision()
        if revision != self._writing_settings_revision:
            self._writing_settings_revision = revision
            self.writing_settings = read_writing_settings(load_settings())
            self.writing_assistant.invalidate_cache()
            self._writing_signature = None
            self.highlight_spelling()
            return True
        return False

    def poll_writing(self):
        if self._writing_delivering:
            return
        self._writing_poll = None
        if self._writing_closed:
            return
        self._sync_writing_preferences()
        for event in self.writing_controller.poll():
            if self._writing_event_current(event):
                self._apply_writing_event(event)
        try:
            self._deliver_writing_job()
        finally:
            if not self._writing_closed and self._writing_poll is None:
                self._writing_poll = self.win.after(60, self.poll_writing)

    def _writing_event_current(self, event):
        """O evento ainda e da linha, do idioma e do texto que estao no editor."""
        request = self.writing_request()
        return (event.context.record_id == str(self.current["id"])
                and event.context.target_language == request.target_language
                and event.text_version == self.writing_version
                and event.text_digest == hashlib.sha256(request.text.encode("utf-8")).hexdigest()
                and request == self._writing_request)

    def _apply_writing_event(self, event):
        if event.kind == "status":
            self.writing_panel.set_snapshot(self.writing_panel.issues, event.status)
        elif event.kind == "result":
            self._writing_result = event.result
            self._render_writing_result()
        elif event.kind == "invalidated":
            self._writing_result = None
            self.writing_panel.set_snapshot((), AssistantStatus("starting", "spelling_only", event.diagnostic))
            self._clear_writing_tags()
        else:
            self.writing_panel.set_snapshot((), AssistantStatus("failed", "unavailable", event.diagnostic))

    def _deliver_writing_job(self):
        job = self._writing_job
        if not (job and job[0].done()):
            return
        self._writing_job = None
        self._writing_delivering = True
        next_job = None
        try:
            # Idle callbacks must see busy until the committed result
            # has reconciled the widget, saved text and undo history.
            self._close_writing_dialog()
            next_job = self._writing_job_continuation(job)
        finally:
            self._writing_delivering = False
            self._writing_busy = False
        if next_job is not None:
            self._run_writing_job(*next_job)
        elif self._writing_deferred_refresh and not self._writing_closed:
            changed = self._writing_deferred_refresh
            self._writing_deferred_refresh = set()
            self._refresh_writing_rows_after_external_change(changed)

    def _writing_job_continuation(self, job):
        """Entrega o resultado do trabalho ao seu callback; a falha vira aviso, e nao excecao."""
        try:
            result = job[0].result()
        except VerbalPreviewCancelled:
            if not self._writing_closed:
                self.show_message("Prévia cancelada; nenhuma alteração foi feita.")
        except Exception as error:
            message = str(error) if isinstance(error, (WritingConflictError, ValueError)) else "Não foi possível concluir a operação. Nada foi alterado."
            if not self._writing_closed:
                messagebox.showwarning("Revisão linguística", message, parent=self.win)
        else:
            return job[1](result)
        return None

    def _render_writing_result(self):
        if self._writing_result is None:
            return
        result = self._writing_result
        protected = protect_text(self.writing_request())
        issues = tuple(issue for issue in result.issues if self._writing_issue_shown(issue, protected))
        self.writing_panel.set_snapshot(issues, AssistantStatus(
            "failed" if result.mode == "unavailable" else "ready", result.mode, result.diagnostic))
        selected = self.writing_panel.active_issue
        if selected is not None and selected.suggestions_state in {"pending", "partial"}:
            self.writing_controller.request_suggestions(selected)
        self._clear_writing_tags()
        self._tag_writing_issues(issues)

    def _tag_writing_issues(self, issues):
        for issue in issues:
            tag = "writing_spelling" if issue.category == "SPELLING" else "writing_grammar"
            self.trans_text.tag_add(tag, self.writing_index(issue.start), self.writing_index(issue.end))
            if issue.category == "SPELLING":
                self.trans_text.tag_add("spell_error", self.writing_index(issue.start), self.writing_index(issue.end))

    def _writing_issue_shown(self, issue, protected):
        """A marca passa pelo que a janela esconde: ignoradas, protegidas, categorias e sessao."""
        if issue.state != "active" or issue.issue_id in self._writing_ignored_once:
            return False
        if _overlaps_protected(issue, protected):
            return False
        if issue.category not in self.writing_settings["visible_categories"]:
            return False
        if issue.rule_id in self.app.writing_session_rules:
            return False
        return issue.category != "SPELLING" or self._spelling_issue_shown(issue)

    def _spelling_issue_shown(self, issue):
        return bool(self.writing_settings["spelling_enabled"]) and (
            issue.original.casefold() not in {word.casefold() for word in self.app.writing_session_words})

    def writing_index(self, offset):
        # Text's +Nc arithmetic counts code points even on Tcl builds whose
        # string length and line.column indices count UTF-16 units.
        return self.text_index_for_offset(offset)

    def _writing_click(self, event):
        index = self.trans_text.index(f"@{event.x},{event.y}")
        for number, issue in enumerate(self.writing_panel.issues):
            if (self.trans_text.compare(index, ">=", self.writing_index(issue.start))
                    and self.trans_text.compare(index, "<", self.writing_index(issue.end))):
                self.writing_panel.select(number)
                break

    def focus_writing_issue(self, issue):
        if not self._valid_writing_issue(issue):
            return
        self.writing_controller.request_suggestions(issue)
        start, end = self.writing_index(issue.start), self.writing_index(issue.end)
        self.trans_text.tag_remove(tk.SEL, "1.0", tk.END)
        self.trans_text.tag_add(tk.SEL, start, end)
        self.trans_text.mark_set(tk.INSERT, end)
        self.trans_text.see(start)
        self.trans_text.focus_set()

    def _valid_writing_issue(self, issue):
        if self._sync_writing_preferences():
            return False
        if self._writing_closed or self._writing_request != self.writing_request():
            return False
        try:
            issue.validate_for(self.writing_request())
        except ValueError:
            return False
        return issue in self.writing_panel.issues and self.writing_controller.is_current_issue(issue)

    def apply_issue(self, issue, replacement):
        if not self._valid_writing_issue(issue):
            self.show_message("Ocorrência desatualizada; aguarde uma nova análise.")
            return
        try:
            request = self.writing_request()
            updated = apply_writing_issue(request, issue, replacement)
            with self.writing_controller.guard_issue(issue):
                if request != self.writing_request() or not self._valid_writing_issue(issue):
                    raise ValueError("writing context changed")
                self.current["auto_only"] = False
                self.set_translation_text(updated, mark_dirty=True, focus_editor=True, keep_undo=True)
        except ValueError:
            self.show_message("Trecho protegido ou desatualizado; nenhuma alteração.")
            return
        self.trans_text.mark_set(tk.INSERT, self.writing_index(issue.start + len(replacement)))
        self._record_writing_action(issue, "aplicada")

    def _record_writing_action(self, issue, action):
        try:
            if not is_valid_writing_action(category=issue.category, rule_id=issue.rule_id, action=action):
                return
            logging.getLogger(__name__).info("writing category=%s rule=%s action=%s",
                                             issue.category, issue.rule_id, action)
            record_writing_action(category=issue.category, rule_id=issue.rule_id, action=action)
        except Exception:
            # Metrics are optional and cannot change an editorial operation.
            pass

    def ignore_once(self, issue):
        if self._valid_writing_issue(issue):
            self._writing_ignored_once.add(issue.issue_id)
            self._render_writing_result()
            self._record_writing_action(issue, "ignorada_uma_vez")

    def ignore_session(self, issue):
        if not self._valid_writing_issue(issue):
            return
        if issue.category == "SPELLING":
            self.app.writing_session_words.add(issue.original)
        else:
            self.app.writing_session_rules.add(issue.rule_id)
        self.refresh_writing_editors()
        self._record_writing_action(issue, "ignorada_sessao")

    def refresh_writing_editors(self):
        notify_writing_settings_changed()
        self.writing_assistant.invalidate_cache()
        for editor in tuple(self.app.writing_editors):
            if not editor._writing_closed:
                editor.writing_settings = read_writing_settings(load_settings())
                editor._writing_signature = None
                editor.highlight_spelling()

    def _run_writing_job(self, work, success, cancel_event=None):
        if self._writing_closed or self._writing_busy:
            return
        self._writing_busy = True
        dialog = ctk.CTkToplevel(self.win)
        dialog.title("Revisão linguística")
        dialog.geometry("420x150" if cancel_event else "420x100")
        dialog.transient(self.win)
        ctk.CTkLabel(dialog, text="Conferindo o livro. Aguarde…").pack(padx=20, pady=24)
        if cancel_event:
            ctk.CTkButton(dialog, text="Cancelar", command=cancel_event.set).pack(pady=(0, 12))
        dialog.protocol("WM_DELETE_WINDOW", cancel_event.set if cancel_event else lambda: None)
        dialog.grab_set()
        self._writing_dialog = dialog
        self._writing_job = (self._writing_executor.submit(work), success)

    def _writing_action_blocked(self):
        """Reject commands before they change the view or assume a save succeeded."""
        if not getattr(self, "_writing_busy", False):
            return False
        # CTk selectors change before their command runs. Restore the controls
        # to the applied view without reloading it or touching pending input.
        view = self.state.applied_view
        for control, field in ((self.status_segment, "status"), (self.source_menu, "source"),
                               (self.file_menu, "file"), (self.search_mode_segment, "mode")):
            if field in view:
                control.set(view[field])
        if "target" in view:
            self.target_menu.set(LANGUAGE_NAMES.get(view["target"], self.target_menu.get()))
        self.show_message("Aguarde a operação de revisão terminar.")
        return True

    def _close_writing_dialog(self):
        dialog, self._writing_dialog = self._writing_dialog, None
        if dialog is not None:
            try:
                dialog.grab_release()
                # On Windows Tk 8.6.15, destroying a just-created transient
                # before its geometry idle runs can leave UpdateGeometryInfo
                # pointing at a dead window. Drain while the window is alive;
                # detach first so an idle callback can safely reenter close.
                dialog.update_idletasks()
            except tk.TclError:
                pass
            try:
                dialog.destroy()
            except tk.TclError:
                pass

    def add_personal_word(self, issue):
        if self._valid_writing_issue(issue):
            vocabulary = PersonalDictionary()
            def added(_value):
                self.refresh_writing_editors()
                self._record_writing_action(issue, "vocabulario")
            def work():
                changed = vocabulary.add(issue.original)
                if changed:
                    # Publication belongs to the commit, even if this editor
                    # closes before Tk can deliver its completion callback.
                    notify_writing_settings_changed()
                return changed
            self._run_writing_job(work, added)

    def disable_rule(self, issue):
        rule_id = issue.rule_id
        def work():
            return change_disabled_writing_rules(disable=[rule_id])
        def disabled(_value):
            self.refresh_writing_editors()
            self._record_writing_action(issue, "regra_desativada")
        self._run_writing_job(work, disabled)

    def apply_all_identical(self, issue, replacement):
        if not self._valid_writing_issue(issue):
            self.show_message("Ocorrência desatualizada; crie uma nova prévia.")
            return
        try:
            apply_writing_issue(self.writing_request(), issue, replacement)
        except ValueError:
            return
        source_file = self.selected_source_file()
        if not source_file:
            self.show_message("Selecione um livro no filtro Arquivo para aplicar todas iguais.")
            return
        request = self.writing_request()
        book_terms = self.writing_glossary_terms(whole_book=True)
        record_id = self.current["id"]
        saved_before = self.current["saved_trans"]
        revision = self.current.get("writing_revision", 0)
        db_path = self.app.output_db
        cancel_event = threading.Event() if issue.category == "VERBAL_AGREEMENT" else None
        def work():
            with closing(initialize_database(db_path)) as conn:
                preview = preview_identical_replacements(
                    conn, source_file, request.target_language, issue.original, replacement,
                    glossary_terms=book_terms, draft=(record_id, revision, request.text))
            if issue.category == "VERBAL_AGREEMENT":
                return filter_verbal_preview(preview, issue, request, self.writing_assistant,
                                             cancelled=cancel_event.is_set)
            return preview
        def context_changed():
            return (not self._valid_writing_issue(issue)
                    or self.current["id"] != record_id or self.writing_request() != request
                    or self.selected_source_file() != source_file
                    or self.writing_glossary_terms(whole_book=True) != book_terms)
        def confirm(preview):
            if self._writing_closed:
                return
            if not self._confirm_identical_preview(preview, source_file, cancel_event):
                return
            if self._writing_closed:
                return
            if context_changed():
                self.show_message("O contexto mudou; crie uma nova prévia.")
                return
            ids = {row.comment_id for row in preview.rows}
            if self._other_writing_drafts(ids):
                self.show_message("Há edições abertas em outra janela. Salve-as antes de criar outra prévia.")
                return
            def apply():
                with closing(initialize_database(db_path)) as conn:
                    guard = getattr(self.writing_assistant, "guard_revision", None)
                    if callable(guard):
                        operation = apply_identical_replacements(
                            conn, preview, commit_guard=lambda: guard(issue.revision))
                    else:
                        operation = apply_identical_replacements(conn, preview)
                    text = conn.execute("SELECT translated_comment FROM comments WHERE id = ?", (record_id,)).fetchone()[0]
                    revision = conn.execute("SELECT writing_revision FROM comments WHERE id = ?", (record_id,)).fetchone()[0]
                return operation, text, revision
            def applied(result):
                operation, text, revision = result
                entry = dict(operation=operation, record_id=record_id, before=request.text,
                             after=text, saved_before=saved_before, ids=ids,
                             window=self._writing_window_token, native_token=None)
                key = (os.path.abspath(db_path), source_file)
                self.app.writing_bulk_undo.setdefault(key, []).append(entry)
                if self._writing_closed:
                    return
                context_matches = (self.current["id"] == record_id
                                   and self.writing_request() == request
                                   and self.selected_source_file() == source_file
                                   and os.path.abspath(self.app.output_db) == os.path.abspath(db_path))
                if record_id in ids and self.current["id"] == record_id:
                    self._writing_committed(text, revision, keep_undo=context_matches,
                                            preserve_widget=not context_matches)
                    if context_matches:
                        entry["native_token"] = self._writing_history.undo_token
                else:
                    self._reload_writing_rows()
                self._refresh_other_writing_rows(ids)
                self._record_writing_action(issue, "aplicada_lote")
                self.show_message(f"{preview.count} ocorrência(s) aplicadas. Ctrl+Z desfaz o lote.")
            # The poller starts the continuation after this delivery releases
            # its barrier; idle callbacks cannot start a competing operation.
            return apply, applied
        if cancel_event:
            self._run_writing_job(work, confirm, cancel_event)
        else:
            self._run_writing_job(work, confirm)

    def _confirm_identical_preview(self, preview, source_file, cancel_event):
        """A previa do lote tem o que aplicar, e o usuario aceitou."""
        if cancel_event and cancel_event.is_set():
            self.show_message("Prévia cancelada; nenhuma alteração foi feita.")
            return False
        if not preview.count:
            self.show_message("Nenhuma ocorrência aplicável encontrada fora dos trechos protegidos.")
            return False
        return messagebox.askyesno("Aplicar todas iguais neste livro",
                f"Substituir {preview.count} ocorrência(s) em {len(preview.rows)} tradução(ões) de {os.path.basename(source_file)}?\n\n"
                "O rascunho da linha aberta será incluído. O lote poderá ser desfeito em uma única ação.", parent=self.win)

    def _other_writing_drafts(self, ids):
        return any(editor is not self and not editor._writing_closed
                   and os.path.abspath(editor.app.output_db) == os.path.abspath(self.app.output_db)
                   and editor.current["id"] in ids and editor.state.dirty
                   for editor in self.app.writing_editors)

    def _refresh_other_writing_rows(self, ids):
        for editor in tuple(self.app.writing_editors):
            if (editor is self or editor._writing_closed
                    or os.path.abspath(editor.app.output_db) != os.path.abspath(self.app.output_db)):
                continue
            if editor._writing_busy:
                editor._writing_deferred_refresh.update(ids)
            else:
                editor._refresh_writing_rows_after_external_change(ids)

    def _refresh_writing_rows_after_external_change(self, ids):
        if self.current["id"] in ids and not self.state.dirty:
            self.load_item(comment_id=self.current["id"])
        # Refresh the list even when another record is open. A dirty draft is
        # kept in its widget; only the list, filters and counts are reloaded.
        self._reload_writing_rows()

    def _writing_committed(self, text, revision, *, keep_undo=False, preserve_widget=False):
        self.current["trans"] = self.current["saved_trans"] = text
        self.current["writing_revision"] = revision
        self.current["auto_only"] = False
        self.clear_current_draft()
        if preserve_widget:
            self.set_dirty(self.draft_text() != text)
            self.refresh_suggestions()
            self.update_quality_warnings()
            self.refresh_find_matches()
        else:
            self.set_translation_text(text, keep_undo=keep_undo)
        if self.reviewer_note_text.get().strip() != (self.current.get("reviewer_note") or "").strip():
            self.set_dirty(True, autosave_draft=False)
        self._reload_writing_rows()

    def _reload_writing_rows(self):
        row_id = self.current["id"]
        self._reload_rows()
        index = row_index_for_id(self.state.rows, row_id, fallback=None)
        self.update_row_selection(index)
        self.update_selection_label()

    def _current_writing_bulk(self):
        if not hasattr(self.app, "writing_bulk_undo"):
            return None
        key = (os.path.abspath(self.app.output_db), self.selected_source_file())
        stack = self.app.writing_bulk_undo.get(key, [])
        return stack[-1] if stack else None

    def undo_writing_bulk(self):
        if self._writing_closed or self._writing_busy:
            return
        entry = self._current_writing_bulk()
        if not entry:
            self.show_message("Nenhum lote deste livro para desfazer.")
            return
        same_row = self.current["id"] == entry["record_id"]
        native = self._bulk_in_native_history(entry, same_row)
        if native and self._writing_history.undo_token is not entry["native_token"]:
            self.show_message("Há edições posteriores abertas. Desfaça-as primeiro.")
            return
        if self._bulk_has_later_drafts(entry, same_row):
            self.show_message("Há edições posteriores abertas. Desfaça ou salve-as primeiro.")
            return
        db_path = self.app.output_db
        row_id = self.current["id"]
        request = self.writing_request()
        key = (os.path.abspath(db_path), self.selected_source_file())
        def work():
            with closing(initialize_database(db_path)) as conn:
                undo_identical_replacements(conn, entry["operation"])
                return conn.execute("SELECT translated_comment, writing_revision FROM comments WHERE id = ?", (row_id,)).fetchone()
        def restore_open_row(text, revision):
            context_matches = self._writing_context_matches(request, key[1], db_path)
            use_native = (native and context_matches
                          and self._writing_history.undo_token is entry["native_token"])
            if use_native:
                use_native = self._undo_bulk_natively(entry["native_token"])
            self._writing_committed(text, revision, preserve_widget=use_native or not context_matches)
            if same_row and not use_native and context_matches and entry["before"] != text:
                self.set_translation_text(entry["before"], mark_dirty=True)
        def undone(result):
            self.app.writing_bulk_undo[key].pop()
            if self._writing_closed:
                return
            if entry["native_token"] is not None:
                self._writing_undone_tokens.add(entry["native_token"])
            if result and row_id in entry["ids"] and self.current["id"] == row_id:
                restore_open_row(*result)
            else:
                self._reload_writing_rows()
            self._refresh_other_writing_rows(entry["ids"])
            self.show_message("Lote desfeito integralmente.")
        self._run_writing_job(work, undone)

    def _bulk_in_native_history(self, entry, same_row):
        """O lote ainda esta na pilha de desfazer do proprio widget desta janela."""
        return (same_row and entry["window"] is self._writing_window_token
                and entry["native_token"] is not None
                and entry["native_token"] in self._writing_history.undo + self._writing_history.redo)

    def _bulk_has_later_drafts(self, entry, same_row):
        return self._other_writing_drafts(entry["ids"]) or (
            self.current["id"] in entry["ids"] and self.state.dirty
            and (not same_row or self.draft_text() != entry["after"]))

    def _writing_context_matches(self, request, source_file, db_path):
        return (self.writing_request() == request
                and self.selected_source_file() == source_file
                and os.path.abspath(self.app.output_db) == os.path.abspath(db_path))

    def _undo_bulk_natively(self, token):
        """Desfaz o lote pelo Ctrl+Z do widget; `False` se o Tk recusar."""
        self.state.loading = True
        self._writing_internal_undo_token = token
        try:
            self.trans_text.edit_undo()
            self.trans_text.edit_modified(False)
        except tk.TclError:
            return False
        finally:
            self._writing_internal_undo_token = None
            self.state.loading = False
        return True

    def shutdown_writing(self):
        if self._writing_closed:
            return
        self._writing_closed = True
        for name in ("_writing_debounce", "_writing_poll"):
            after_id = getattr(self, name)
            if after_id is not None:
                try:
                    self.win.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, name, None)
        self._close_writing_dialog()
        self.writing_controller.shutdown()
        self._writing_executor.shutdown(wait=False, cancel_futures=True)
        if self in self.app.writing_editors:
            self.app.writing_editors.remove(self)

    def highlight_glossary_hits(self):
        self.trans_text.tag_remove("glossary_hit", "1.0", tk.END)
        # Lido UMA vez: estava dentro do laco, o que fazia ate 80 travessias
        # Tk->Python do texto inteiro para pintar sempre a mesma coisa.
        text = self.trans_text.get("1.0", tk.END)
        for orig, _new in self.current_suggestions:
            for start, end in find_glossary_matches(text, orig):
                self.trans_text.tag_add(
                    "glossary_hit",
                    self.text_index_for_offset(start),
                    self.text_index_for_offset(end),
                )

    def clear_current(self):
        if self._writing_action_blocked():
            return
        self.orig_text.configure(state="normal")
        self.orig_text.delete("1.0", tk.END)
        self.orig_text.configure(state="disabled")
        self.trans_text.delete("1.0", tk.END)
        self.current["id"] = None
        self.current["orig"] = ""
        self.current["trans"] = ""
        self.current["saved_trans"] = ""
        self.current["created_at"] = ""
        self.current["updated_at"] = ""
        self.current["verified_at"] = ""
        # Sem isto o rotulo continuaria anunciando o par da linha que acabou de
        # sair da tela — a informacao errada e mais cara que nenhuma.
        self.current["source_language"] = ""
        self.current["target_language"] = ""
        try:
            self.trans_text.edit_reset()
            self.trans_text.edit_modified(False)
        except tk.TclError:
            pass
        self.set_dirty(False)
        self.clear_find_highlights()
        self.draft_label.configure(text="")
        # Mesma razao do par de idiomas acima: a procedencia da linha anterior na
        # tela, sem linha nenhuma aberta, e uma afirmacao sobre o vazio. A nota do
        # revisor sai junto, e por um motivo mais grave: deixada na tela, o proximo
        # "Rejeitar" a gravaria na linha errada.
        self.set_origin_text("")
        self.show_board(None)
        self.show_similar([])
        self.current["review_status"] = REVIEW_STATUS_PENDING
        self.current["reviewer_note"] = ""
        self.reviewer_note_text.set("")
        self.update_review_status_label()
        self.refresh_suggestions()
        self.update_selection_label()
        self.update_quality_warnings()
        self.update_history_label()

    def page_count(self):
        return compute_page_count(self.state.total_rows, PAGE_SIZE)

    def selected_status_filter(self):
        # "warnings" e os dois status de revisao sao resolvidos em SQL, cada um pela
        # sua coluna, entao todos os filtros usam exatamente o mesmo caminho
        # paginado — nada de carregar a tabela inteira para depois fatiar.
        return STATUS_FILTER_LABELS.get(self.status_segment.get(), "all")

    def selected_search_mode(self):
        """O modo escolhido no seletor, na forma que o banco entende.

        Lido a cada consulta, e nao guardado no estado: assim trocar o modo e o
        proprio recarregamento ja bastam para o resultado mudar, sem uma copia
        do valor para ficar desatualizada.
        """
        if self.search_mode_segment.get() == SEARCH_MODE_LABEL_SUBSTRING:
            return SEARCH_MODE_SUBSTRING
        return SEARCH_MODE_TERMS

    def qa_filter_active(self):
        return self.status_segment.get() == "Avisos QA"

    def selected_source_language(self):
        """O filtro de origem na forma que o banco entende (`None` = todos).

        Lido a cada consulta pelo mesmo motivo de `selected_search_mode`: o
        seletor e a fonte da verdade, e uma copia no estado so daria uma segunda
        coisa para ficar desatualizada.
        """
        return source_filter_code(self.source_menu.get())

    def selected_source_file(self):
        """O arquivo escolhido, como o banco o guarda, ou `None` para todos."""
        return self.file_options.get(self.file_menu.get())

    def selected_order(self):
        """A ordem da lista, que segue o filtro por arquivo.

        Nao ha um seletor de ordem, e a ausencia e a decisao: escolher um arquivo E
        pedir a obra em ordem de leitura, e ninguem quer o capitulo 7 na ordem em
        que as traducoes dele foram inseridas no cache. Sem arquivo, a ordem de
        leitura nao existe — o mesmo comentario esta em varios — e a lista volta ao
        `id`, que e o que ela sempre foi.
        """
        if self.selected_source_file():
            return ORDER_BY_OCCURRENCE
        return ORDER_BY_ID

    def list_filters(self):
        """Os filtros da lista, num lugar so.

        TODA consulta da lista — o resumo por status, o total, a pagina, o offset
        do "Ir para ID", a varredura do "Proximo aviso QA" — tem de receber
        EXATAMENTE estes filtros. A garantia R10 nasceu de duas que recebiam um a
        menos, e o sintoma nao foi erro: foi uma posicao calculada na lista errada,
        que na tela parece uma selecao qualquer. Montar aqui e o que impede a
        proxima — o filtro por arquivo teria sido a terceira.
        """
        return {
            "search_text": self.state.active_search,
            "search_mode": self.selected_search_mode(),
            "source_language": self.selected_source_language(),
            "source_file": self.selected_source_file(),
        }

    def list_query_args(self):
        """`list_filters` mais a ORDEM, para quem posiciona linha.

        Sao dois metodos porque sao duas perguntas: o resumo por status conta
        linhas e nao se importa com a ordem; contar, paginar e achar a posicao de
        um id se importam, e para esses a ordem faz parte do resultado.
        """
        return dict(self.list_filters(), order=self.selected_order())

    def current_view(self):
        """Retrato do que a janela mostra: a linha aberta e os filtros que a trazem.

        Guardar so o id nao serviria (ROADMAP 19, item 3): quem usa a busca como
        concordancia — "como traduzi *outpost* ate aqui?" — troca a lista, e o id
        de antes pode nao estar no resultado novo. Voltar so e voltar se os filtros
        voltarem com ele.

        **O retrato tem de guardar tudo que decide QUAL lista aparece**, e nao so
        o que se ve nos filtros mais obvios. Dois campos faltavam (garantia F13,
        ROADMAP 22.3):

        - o MODO da busca, porque `bisp` em "Trecho" e `bisp` em "Termos" sao
          duas listas diferentes com o mesmo texto no campo;
        - o DESTINO, porque trocar de par e um dos saltos que F3 promete desfazer
          — e sem ele o retrato era reposto contra o par novo, onde nenhum id do
          antigo existe.

        **E os campos que ja existiam guardavam o valor errado.** O retrato lia os
        SELETORES, e o comando de um seletor roda com o widget ja no valor novo:
        trocar de "Todas" para "Verificadas" empilhava "Verificadas", e "voltar"
        nao repunha filtro nenhum. Hoje os filtros saem de `state.applied_view` —
        o que a ultima consulta da lista usou —, e so a linha aberta e lida na
        hora, porque ela nao passa por seletor nenhum.
        """
        return dict(self.state.applied_view, id=self.current["id"])

    def remember_position(self):
        """Empilha o retrato atual, antes de um salto.

        Chamada pelas operacoes que **trocam a lista** — buscar, limpar a busca, ir
        para um id ou uma pagina, trocar de filtro, de arquivo, de par, e o salto
        para o proximo aviso QA. Navegar de uma linha para a vizinha nao empilha: a
        pilha existe para desfazer o salto que descarta a pagina, e um "voltar" que
        andasse linha por linha nao devolveria nada a quem revisa um livro.

        Nao empilha sem linha aberta (nao ha para onde voltar) nem o mesmo retrato
        duas vezes seguidas — dois cliques em "Buscar" com o mesmo texto sao um
        salto, nao dois.

        **Nos caminhos que trocam um SELETOR, esta chamada vem antes do
        `save_changes`** (garantia F13). A gravacao pode recarregar a lista por
        conta propria — com o filtro "Avisos QA" ativo, corrigir o aviso tira a
        linha (R7) —, e esse recarregamento atualizaria `applied_view` ja com o
        seletor que o usuario acabou de mexer. O retrato tem de ser tirado antes de
        qualquer coisa acontecer: ele e o "de onde", e tudo o que vem depois e o
        "para onde".
        """
        if self._writing_action_blocked():
            return
        if not self.current["id"]:
            return
        retrato = self.current_view()
        if self.state.history_stack and self.state.history_stack[-1] == retrato:
            return
        self.state.history_stack.append(retrato)
        # A pilha e memoria de sessao, e uma sessao de revisao dura horas: sem
        # limite ela cresce com cada salto. O corte e pelo comeco, que e a parte a
        # que ninguem mais volta.
        if len(self.state.history_stack) > HISTORY_STACK_LIMIT:
            del self.state.history_stack[0]

    def apply_language_selection(self):
        """Poe em vigor o par que esta nos seletores: idioma, titulo e glossario.

        Sao os efeitos da troca de par que NAO sao o proprio seletor. Viviam
        dentro de `change_language_filter`, e por isso o "voltar" repunha o
        seletor e nada mais: a lista voltava para o par certo e as sugestoes
        continuavam sendo as do par que se deixou (garantias S11 e F13).

        Nao inclui `refresh_file_filter`: quem chama decide se o menu de arquivos
        e reconstruido antes ou depois de escolher o arquivo do retrato.
        """
        novo_destino = target_language_code(self.target_menu.get())
        if novo_destino and novo_destino != self.lang:
            self.lang = novo_destino
            self.win.title(f"Editar traduções ({self.lang})")

        # O par decide QUAIS regras do glossario existem (garantia S11), entao
        # trocar de par troca as sugestoes oferecidas. Sem isto, a janela
        # continuaria propondo a terminologia do par anterior.
        self.glossary = self.load_scoped_interactive_glossary()
        self.automatic_glossary = self.load_scoped_automatic_glossary()

    def restore_view(self, retrato, *, bookmark_file=None):
        """Repoe os filtros do retrato e seleciona a linha dele.

        Devolve `True` se a linha foi encontrada. Os seletores sao repostos ANTES
        da consulta porque e deles que `list_filters` le — e o `refresh_file_filter`
        entra no meio porque trocar de par muda quais arquivos existem.

        A ordem nao e arbitraria: o par entra antes do menu de arquivos porque e
        `self.lang` que decide quais obras existem, e o menu de arquivos entra
        antes do `jump_to_id` porque o arquivo escolhido decide a ORDEM da lista,
        e a ordem decide a posicao do id (garantia R10).
        """
        if self._writing_action_blocked():
            return False
        self.search_text.set(retrato["search"])
        self.state.active_search = retrato["search"]
        self.search_mode_segment.set(retrato["mode"])
        self.status_segment.set(retrato["status"])
        self.source_menu.set(retrato["source"])

        # O retrato guarda o CODIGO do destino (`self.lang`), e o menu mostra o
        # nome: a conversao e aqui, como na abertura da janela.
        destino_anterior = self.lang
        self.target_menu.set(
            LANGUAGE_NAMES.get(retrato["target"], LANGUAGES[0][0])
        )
        self.apply_language_selection()
        if self.lang != destino_anterior:
            # Mesma razao de `change_language_filter`: a selecao em lote e por id,
            # e um id do par que se deixou nao esta na lista nova (ROADMAP 19,
            # item 9).
            self.state.selected_ids.clear()

        self.refresh_file_filter()
        if bookmark_file is not None:
            if bookmark_file:
                labels = [label for label, path in self.file_options.items() if path == bookmark_file]
                if not labels:
                    return False
                retrato = dict(retrato, file=labels[0])
            else:
                retrato = dict(retrato, file=FILE_FILTER_ALL)
        if retrato["file"] in self.file_menu.cget("values"):
            self.file_menu.set(retrato["file"])
        self.state.page_index = retrato["page"]
        return self.jump_to_id(retrato["id"])

    def save_review_bookmark(self):
        if not self.current.get("id"):
            self.show_message("Selecione uma tradução")
            return False
        self.save_changes()
        if not self.current.get("id"):
            self.show_message("A linha saiu do filtro; selecione uma tradução")
            return False
        view = self.current_view()
        identity = "\0".join((self.current.get("orig") or "", self.current.get("source_language") or "",
                               self.current.get("target_language") or ""))
        session = self.review_session.snapshot()
        try:
            with closing(open_database_readonly(self.app.output_db)) as conn:
                conn.execute("BEGIN")
                hashes = session_identity_hashes(conn.cursor(), session["verified_ids"])
        except (sqlite3.Error, ValueError):
            self.show_message("Não foi possível conferir os itens contados; ponto anterior preservado")
            return False
        bookmark = {"view": view, "file": self.selected_source_file() or "",
                    "db": os.path.normcase(os.path.abspath(str(self.app.output_db))),
                    "identity": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
                    "session": session,
                    "session_identities": {"version": 1, "hashes": hashes}}
        try:
            update_settings(lambda data: data.__setitem__("review_bookmark", bookmark))
        except (OSError, ValueError):
            self.show_message("Não foi possível guardar o ponto de revisão")
            return False
        self.show_message("Ponto de revisão guardado")
        return True

    def clear_review_bookmark(self):
        try:
            update_settings(lambda data: data.pop("review_bookmark", None))
        except (OSError, ValueError):
            self.show_message("Não foi possível apagar o ponto de revisão")
            return False
        self.show_message("Ponto de revisão apagado")
        return True

    def restore_review_bookmark(self):
        bookmark = load_settings().get("review_bookmark")
        if not isinstance(bookmark, dict) or not isinstance(bookmark.get("view"), dict):
            self.show_message("Não há ponto de revisão guardado")
            return False
        choices = (self.search_mode_segment.cget("values"), self.status_segment.cget("values"),
                   self.source_menu.cget("values"))
        db = os.path.normcase(os.path.abspath(str(self.app.output_db)))
        if not review_bookmark_valid(bookmark, db, choices, LANGUAGE_NAMES):
            self.show_message("Ponto de revisão incompatível com este banco")
            return False
        loaded = self._load_bookmark_session(bookmark)
        if loaded is None:
            return False
        restored_session, hashes = loaded
        if not self._bookmark_row_matches(bookmark, restored_session, hashes):
            return False
        if not self._confirm_bookmark_session(restored_session, "session_identities" in bookmark):
            return False
        return self._resume_bookmark(bookmark, restored_session)

    def _load_bookmark_session(self, bookmark):
        """A sessao do ponto e as identidades que a conferem; `None` (ja avisado) se nao servem."""
        if "session" not in bookmark:
            return None, None
        try:
            restored_session = ReviewSession.from_snapshot(bookmark["session"])
        except ValueError:
            self.show_message("A sessão guardada é inválida; ponto não retomado")
            return None
        if "session_identities" not in bookmark:
            return restored_session, None
        hashes = review_bookmark_hashes(bookmark["session_identities"], restored_session.count)
        if hashes is None:
            self.show_message("Identidades da sessão inválidas; ponto não retomado")
            return None
        return restored_session, hashes

    def _bookmark_row_matches(self, bookmark, restored_session, hashes):
        """A linha do ponto ainda e a mesma traducao, e os itens contados nao mudaram."""
        try:
            with closing(open_database_readonly(self.app.output_db)) as conn:
                conn.execute("BEGIN")
                row = fetch_translation_by_id(conn.cursor(), bookmark["view"]["id"])
                if hashes is not None:
                    actual = session_identity_hashes(conn.cursor(), restored_session.snapshot()["verified_ids"])
                    if actual != hashes:
                        self.show_message("Itens contados mudaram no banco; ponto não retomado")
                        return False
        except (sqlite3.Error, ValueError):
            self.show_message("Não foi possível conferir os itens contados; ponto não retomado")
            return False
        if not row or row_identity_hash(row[0], row[5], row[6]) != bookmark["identity"]:
            self.show_message("A tradução guardada não está mais disponível")
            return False
        return True

    def _confirm_bookmark_session(self, restored_session, has_identities):
        if restored_session is None:
            return True
        if (restored_session.count and not has_identities and
                not messagebox.askyesno("Ponto antigo",
                    "Este ponto não registra a identidade dos itens já contados. "
                    "Eles podem ter mudado ou sido reutilizados. Retomar mesmo assim?", parent=self.win)):
            return False
        return (self.review_session.goal is None or
                restored_session.snapshot() == self.review_session.snapshot() or
                messagebox.askyesno("Retomar sessão de revisão",
                    "Substituir a meta e o progresso desta janela pelos do ponto guardado?",
                    parent=self.win))

    def _resume_bookmark(self, bookmark, restored_session):
        self.save_changes()
        previous = self.current_view()
        if not self.restore_view(bookmark["view"], bookmark_file=bookmark["file"]):
            self.restore_view(previous)
            self.show_message("O ponto guardado não está mais no filtro")
            return False
        if restored_session is not None:
            self.review_session = restored_session
        self.show_message("Ponto de revisão retomado")
        return True

    def go_back(self):
        """Volta ao ultimo retrato empilhado (`Alt+Backspace`).

        Repor um retrato mexe nos seletores ANTES de saber se a linha dele ainda
        existe, entao um retrato que falha deixa a janela no meio do caminho.
        Enquanto ha proximo isso nao aparece — ele repoe tudo de novo —, mas
        quando nenhum serve a janela ficava com os filtros do ultimo que falhou, e
        desde que o par entrou no retrato (F13) ate em outro idioma de destino.
        Por isso o ponto de partida e guardado e reposto: "Nada para voltar" passa
        a querer dizer que nada mudou.
        """
        if self._writing_action_blocked():
            return False
        self.save_changes()
        partida = self.current_view()
        tentou = False
        while self.state.history_stack:
            tentou = True
            retrato = self.state.history_stack.pop()
            if self.restore_view(retrato):
                self.show_message("Voltou para o ponto anterior")
                return True
            # A linha pode ter deixado de existir — o "Zerar Traducoes" de outra
            # janela, ou uma importacao. Um retrato que nao da para repor nao pode
            # travar a pilha: o proximo assume.
        if tentou:
            self.restore_view(partida)
        self.show_message("Nada para voltar")
        return False

    def refresh_file_filter(self, restore=None):
        """Reconstroi o menu de arquivos do par atual.

        `restore` e um caminho a reselecionar — a escolha da sessao anterior, ou a
        da sessao atual quando o par muda. Um arquivo que nao esta mais na lista
        (outro par de idiomas, banco zerado) cai em "Todos os arquivos" em vez de
        deixar o menu apontando para um filtro que nao devolve linha nenhuma: uma
        lista vazia sem explicacao e o pior desfecho possivel de um filtro
        lembrado.
        """
        anterior = restore if restore is not None else self.selected_source_file()
        with closing(initialize_database(self.app.output_db)) as conn:
            arquivos = list_occurrence_files(
                conn.cursor(), self.lang, self.selected_source_language()
            )

        self.file_options = occurrence_file_labels([linha[0] for linha in arquivos])
        self.file_menu.configure(values=[FILE_FILTER_ALL] + list(self.file_options))

        escolhido = FILE_FILTER_ALL
        if anterior:
            for rotulo, caminho in self.file_options.items():
                if caminho == anterior:
                    escolhido = rotulo
                    break
        self.file_menu.set(escolhido)

    def change_file_filter(self):
        """Troca de obra: grava o que estava aberto e recomeca na primeira pagina.

        Nao reconstroi a lista de arquivos, de proposito: quem acabou de escolher
        um item de um menu nao espera que o menu mude sozinho embaixo do dedo. A
        lista e refeita quando o PAR muda, que e quando ela pode de fato ter outro
        conteudo.
        """
        if self._writing_action_blocked():
            return
        self.remember_position()
        if self.current["id"]:
            self.save_changes()

        self.state.page_index = 0
        self.clear_current()
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)
        self.save_editor_settings()

    def change_language_filter(self):
        """Troca de par de idiomas: grava o que estava aberto e recomeca.

        Grava ANTES de trocar (`save_changes`), e nao depois: a linha em edicao
        pertence ao par antigo, e apos a troca ela nao esta mais na lista — o
        rascunho seria gravado contra um item que a janela nao mostra mais, ou
        perdido em silencio.

        Volta para a primeira pagina porque a pagina 40 do par anterior nao quer
        dizer nada no novo: o filtro pode ter 3 linhas, e `clamp_page` deixaria o
        usuario numa lista vazia sem explicar por que.
        """
        if self._writing_action_blocked():
            return
        self.remember_position()
        if self.current["id"]:
            self.save_changes()

        # Idioma, titulo e o recorte do glossario (garantia S11). O mesmo bloco
        # que o "voltar" usa — eram estas linhas, aqui dentro, que faltavam la
        # (garantia F13).
        self.apply_language_selection()

        # O par decide quais ARQUIVOS existem: um par sem execucao nenhuma nao tem
        # obra, e manter no menu os arquivos do par anterior daria um filtro que
        # devolve zero linhas sempre. A escolha atual e reposta quando o arquivo
        # existe nos dois pares — um mesmo PGN traduzido para dois idiomas.
        self.refresh_file_filter()

        # A selecao em lote morre na troca de par (ROADMAP 19, item 9). Ela e por
        # id, e um id do par anterior nao esta na lista nova: "Verificar" marcaria
        # linhas que o revisor nao ve, que e o oposto do que a selecao serve.
        self.state.selected_ids.clear()

        self.state.page_index = 0
        self.clear_current()
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)
        self.save_editor_settings()

    def fetch_quality_warning_rows(self, cur):
        """Linhas com aviso — usado pelo relatorio QA, que precisa de todas."""
        return fetch_review_rows(
            cur,
            self.lang,
            status_filter="warnings",
            **self.list_query_args(),
        )

    def update_page_controls(self):
        pages = self.page_count()
        current_page = self.state.page_index + 1 if pages else 0
        search_suffix = " · busca ativa" if self.state.active_search else ""
        status_suffix = f" · {self.status_segment.get().lower()}"
        # A ordem muda quando um arquivo e escolhido, e uma lista que reordena sem
        # dizer nada parece embaralhada. O rotulo e o unico lugar em que isso cabe
        # sem um controle novo na tela.
        order_suffix = (
            " · ordem de leitura"
            if self.selected_order() == ORDER_BY_OCCURRENCE
            else ""
        )
        self.page_label.configure(
            text=(
                f"Página {current_page}/{pages} · "
                f"{self.state.total_rows} traduções"
                f"{status_suffix}{search_suffix}{order_suffix}"
            )
        )
        self.btn_page_prev.configure(
            state="normal" if self.state.page_index > 0 else "disabled"
        )
        self.btn_page_next.configure(
            state="normal" if self.state.page_index + 1 < pages else "disabled"
        )

    def render_rows(self):
        self.row_buttons.clear()
        self.row_checkboxes.clear()
        self.state.selected_index = None
        self.update_page_controls()
        self.update_counts_label()
        self.update_selection_label()

        if self.qa_filter_active():
            vazio = "Nenhum aviso QA encontrado."
        elif self.state.active_search:
            vazio = "Nenhuma tradução encontrada para a busca."
        else:
            vazio = "Nenhuma tradução encontrada."

        # O retorno de `render_row_buttons` sao os QUADROS; os botoes e as marcas
        # foram guardados por `build_row_button`, que e quem sabe qual e qual.
        render_row_buttons(
            self.rows_frame, self.state.rows, self.build_row_button, vazio
        )
        self.update_selection_controls()

    def build_row_button(self, parent, index, row):
        """A linha da lista: uma marca de selecao e o botao (ROADMAP 19, item 9).

        Devolve o QUADRO, que e o que `render_row_buttons` empacota; o botao vai
        para `self.row_buttons` e a marca para `self.row_checkboxes`, porque quem
        pinta a selecao mexe no botao e quem le a selecao em lote le as marcas.

        A marca fica FORA do botao porque um `CTkButton` nao aceita filho: clicar
        nela nao pode carregar a linha, e clicar na linha nao pode marcar. Sao duas
        acoes diferentes no mesmo lugar, e confundi-las faria o revisor marcar como
        verificada uma linha que ele so queria ler.
        """
        quadro = ctk.CTkFrame(parent, fg_color="transparent")
        quadro.columnconfigure(1, weight=1)

        marcada = tk.BooleanVar(master=self.win, value=row[0] in self.state.selected_ids)
        # 32 px, e nao os 24 padrao (ROADMAP 28.9, item 3): a caixa e o unico
        # alvo de clique da lista que nao e o botao inteiro, e 24 px ao lado de
        # uma linha de 64 e o alvo que se erra.
        marca = ctk.CTkCheckBox(
            quadro,
            text="",
            width=ROW_CHECKBOX_SIZE,
            checkbox_width=ROW_CHECKBOX_SIZE,
            checkbox_height=ROW_CHECKBOX_SIZE,
            variable=marcada,
            command=lambda i=index: self.toggle_row_selection(i),
        )
        marca.grid(row=0, column=0, sticky="n", padx=(2, 4), pady=2)
        marca.selection_var = marcada

        botao = ctk.CTkButton(
            quadro,
            text=row_label(row),
            anchor="w",
            height=64,
            fg_color=row_color(row),
            text_color=row_text_color(row),
            hover_color=ROW_HOVER_COLOR,
            font=self.row_font,
            command=lambda i=index: self.select_row_from_click(i),
        )
        # O `anchor="w"` do CTkButton so posiciona o `Label` interno; o texto
        # DENTRO dele continua centrado. Com o painel estreito o `Label` fica
        # menor que o texto e o Tk corta dos DOIS lados — a linha mostrava
        # "ites. Isto foi feito", sem o comeco. Ancorado a esquerda, o corte
        # fica so no fim, que e onde quem le ainda nao chegou.
        rotulo = getattr(botao, "_text_label", None)
        if rotulo is not None:
            rotulo.configure(anchor="w", justify="left")
        botao.grid(row=0, column=1, sticky="ew")

        self.row_buttons.append(botao)
        self.row_checkboxes.append(marca)
        return quadro

    def select_row_from_click(self, index):
        """Carrega a linha clicada E poe o foco na traducao (ROADMAP 22.11).

        So no caminho do CLIQUE. Depois de escolher uma linha na lista o gesto
        seguinte e sempre digitar, e o segundo clique — dentro do texto — era
        obrigatorio: sem ele a digitacao ia para o botao da lista. E a mesma
        razao pela qual `apply_one` ja pedia `focus_editor=True`.

        Os recarregamentos programaticos ficam de fora de proposito: eles rodam
        depois de gravar, de filtrar e de buscar, e roubar o foco do campo de
        busca no meio de uma busca seria trocar um incomodo por outro pior.
        """
        if self._writing_action_blocked():
            return
        self.select_index(index, save_previous=True)
        try:
            self.trans_text.focus_set()
        except tk.TclError:  # pragma: no cover - janela fechando
            pass

    def toggle_row_selection(self, index):
        """Marca ou desmarca a linha `index`, pelo ID.

        Por id, e nao por posicao: a selecao sobrevive a trocar de pagina, que e o
        que torna "exportar so a selecao" util em vez de uma curiosidade — juntar 30
        linhas de tres paginas diferentes e o caso real.
        """
        if not (0 <= index < len(self.state.rows)):
            return
        row_id = self.state.rows[index][0]
        if row_id in self.state.selected_ids:
            self.state.selected_ids.discard(row_id)
        else:
            self.state.selected_ids.add(row_id)
        self.update_selection_controls()

    def select_page_rows(self):
        """Marca todas as linhas da pagina (o "marcar a pagina" do item 9)."""
        for row in self.state.rows:
            self.state.selected_ids.add(row[0])
        self.sync_row_checkboxes()
        self.update_selection_controls()

    def select_all_filtered_rows(self):
        """Marca TODAS as linhas do filtro, e nao so as da pagina (22.11).

        Confirma quando passa de uma pagina porque e ai que o gesto deixa de ser
        verificavel na tela: com 100 linhas o revisor ve o que marcou, com 3.000
        ele so ve o contador. O dialogo diz o numero ANTES — e o unico ponto em
        que ele aparece, e por isso ele existe: um "Marcar tudo (N)" com o N no
        rotulo nao cabe na faixa de 300 px medida em 22.10.

        Devolve quantas ficaram marcadas, ou `None` se o usuario desistiu.
        """
        # Com o `status_filter` junto, e nao so os filtros de lista: o que a
        # lista mostra e o que "tudo" tem de querer dizer. Sem ele, "Marcar tudo"
        # sob o filtro "Avisos QA" marcaria tambem as linhas limpas.
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            ids = fetch_review_row_ids(
                cur,
                self.lang,
                status_filter=self.selected_status_filter(),
                **self.list_filters(),
            )

        if not ids:
            self.show_message("Nenhuma linha no filtro atual")
            return 0

        if len(ids) > PAGE_SIZE and not messagebox.askyesno(
            "Marcar tudo",
            f"Marcar as {len(ids)} traduções do filtro atual?\n\n"
            "São mais do que cabe numa página: o que estiver marcado fora da "
            "tela também entra em \"Verificar\" e \"Exportar\".",
            parent=self.win,
        ):
            return None

        self.state.selected_ids.update(ids)
        self.sync_row_checkboxes()
        self.update_selection_controls()
        self.show_message(f"{len(ids)} linha(s) marcada(s)")
        return len(self.state.selected_ids)

    def clear_row_selection(self):
        self.state.selected_ids.clear()
        self.sync_row_checkboxes()
        self.update_selection_controls()

    def sync_row_checkboxes(self):
        for indice, marca in enumerate(self.row_checkboxes):
            if indice >= len(self.state.rows):
                break
            if self.state.rows[indice][0] in self.state.selected_ids:
                marca.select()
            else:
                marca.deselect()

    def update_selection_controls(self):
        """Habilita as acoes em lote so quando ha selecao, e diz quantas.

        Um botao "Marcar selecionadas" clicavel com nada marcado nao tem resposta
        boa: ou ele nao faz nada em silencio, ou avisa que nao ha selecao — e as
        duas sao piores do que um botao apagado que se explica pelo contador ao
        lado.
        """
        quantas = len(self.state.selected_ids)
        self.batch_label.configure(
            text=f"{quantas} selecionada(s)" if quantas else "nenhuma selecionada"
        )
        estado = "normal" if quantas else "disabled"
        self.btn_batch_verify.configure(state=estado)
        self.btn_batch_export.configure(state=estado)
        self.btn_batch_clear.configure(state=estado)
        # A contagem tambem vai para o botao do quadro: com ele fechado, e o
        # unico lugar da tela que diz que ha linhas marcadas.
        self.update_list_tools()

    def reload_rows(self):
        if self._writing_action_blocked():
            return
        self._reload_rows()

    def _reload_rows(self):
        filtros = self.list_filters()
        consulta = self.list_query_args()
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            self.state.status_counts.update(
                get_review_status_counts(cur, self.lang, **filtros)
            )
            # A contagem de avisos ja vem agregada junto com as demais — a dos
            # PENDENTES, que e o que o filtro "Avisos QA" lista (F28).
            self.state.status_counts["qa"] = self.state.status_counts.get(
                "pending_warnings", 0
            )

            # O total do filtro ativo tambem ja veio no resumo acima: as duas
            # consultas varriam a mesma tabela com o mesmo `WHERE`. Com busca
            # ativa, cada varredura dessas custa ~100 ms e nao usa indice
            # (`LIKE '%termo%'`), entao e uma por interacao a menos (ROADMAP 2.8).
            status_filter = self.selected_status_filter()
            self.state.total_rows = count_from_status_counts(
                self.state.status_counts,
                status_filter,
            )
            if self.state.total_rows is None:
                self.state.total_rows = count_review_rows(
                    cur, self.lang, status_filter=status_filter, **filtros
                )
            self.state.page_index = clamp_page(
                self.state.page_index, self.state.total_rows, PAGE_SIZE
            )
            offset = page_offset(self.state.page_index, PAGE_SIZE)
            self.state.rows = list(
                fetch_review_rows_page(
                    cur,
                    self.lang,
                    limit=PAGE_SIZE,
                    offset=offset,
                    status_filter=status_filter,
                    **consulta,
                )
            )

        # O retrato do "voltar" sai DAQUI (garantia F13). Estes sao os filtros que
        # esta consulta usou — o que a janela esta mostrando agora —, e o proximo
        # salto empilha exatamente isto. Lidos dos seletores no momento do salto,
        # eles ja seriam os do destino: o comando de um seletor roda com o widget
        # no valor novo, e "voltar" repunha o filtro que o usuario acabou de
        # escolher em vez do que ele deixou.
        #
        # O destino sai de `self.lang`, e nao do menu, pela mesma razao: `lang` so
        # muda quando a troca de par entra em vigor, e o menu muda no clique.
        self.state.applied_view = {
            "search": self.state.active_search,
            "mode": self.search_mode_segment.get(),
            "status": self.status_segment.get(),
            "source": self.source_menu.get(),
            "target": self.lang,
            "file": self.file_menu.get(),
            "page": self.state.page_index,
        }
        self.render_rows()
        self.refresh_repeated_edits_button()
        self.update_list_tools()

    def refresh_repeated_edits_button(self):
        """Os dois botoes "desta obra" so com um arquivo escolhido.

        "Trocas repetidas" porque a lista e por obra; "Descartar nao revisadas"
        porque sem arquivo o alvo seria o banco inteiro — e para isso existe
        "Zerar Traducoes", com o nome que diz o que faz.
        """
        estado = "normal" if self.selected_source_file() else "disabled"
        self.btn_repeated_edits.configure(state=estado)
        self.btn_discard_unreviewed.configure(state=estado)

    def get_index(self):
        return self.state.selected_index

    def update_row_selection(self, new_index):
        old_index = self.state.selected_index
        if old_index is not None and 0 <= old_index < len(self.row_buttons):
            self.row_buttons[old_index].configure(
                fg_color=row_color(self.state.rows[old_index]),
                text_color=row_text_color(self.state.rows[old_index]),
            )

        self.state.selected_index = new_index
        if new_index is not None and 0 <= new_index < len(self.row_buttons):
            self.row_buttons[new_index].configure(
                fg_color=SELECTED_ROW_COLOR,
                text_color=SELECTED_ROW_TEXT_COLOR,
            )
        self.update_selection_label()

    def select_index(self, index, save_previous=False):
        if self._writing_action_blocked():
            return
        if not self.state.rows:
            return

        if save_previous and self.current["id"]:
            # `save_changes` pode trocar `state.rows` por baixo: com o filtro "Avisos
            # QA" ativo, corrigir o aviso tira a linha atual da lista; com o
            # filtro "pendentes", marcar como verificada faz o mesmo. Nos dois
            # casos ele recarrega e chama `select_index` por conta propria, e a
            # posicao que chegou aqui passa a apontar para outra linha.
            #
            # Guardar o id do alvo antes de gravar e reencontra-lo depois e o
            # que garante que o clique em B nao acabe carregando C.
            target_id = self.state.rows[index][0] if 0 <= index < len(self.state.rows) else None
            self.save_changes()
            if not self.state.rows:
                return
            index = row_index_for_id(self.state.rows, target_id, fallback=index)
            if index is None:
                return

        index = max(0, min(index, len(self.state.rows) - 1))
        self.update_row_selection(index)
        self.load_item()

    def load_item(self, *, comment_id=None):
        if self._writing_action_blocked():
            return
        if comment_id is None:
            index = self.get_index()
            if index is None or not (0 <= index < len(self.state.rows)):
                return
            comment_id = self.state.rows[index][0]
        row, revision_row, ocorrencias, total_ocorrencias, status_revisao, nota_revisao, fen = (
            self._fetch_item(comment_id)
        )

        if row is None:
            return

        self.show_board(fen)

        self.current["review_status"] = status_revisao
        self.current["reviewer_note"] = nota_revisao
        self.reviewer_note_text.set(nota_revisao)
        self.update_review_status_label()

        self.set_origin_text(
            format_occurrence_context(ocorrencias, total_ocorrencias),
            total_ocorrencias,
        )

        self._set_current_row(comment_id, row, revision_row)
        self.set_current_history(row)

        self.orig_text.configure(state="normal")
        self.orig_text.delete("1.0", tk.END)
        self.orig_text.insert("1.0", self.current["orig"])
        self.orig_text.configure(state="disabled")

        self._show_loaded_translation(comment_id)

        # DEPOIS de carregar, e nao antes. `select_index` pinta a selecao — o que
        # ja atualiza o rotulo — e so entao chama este metodo; sem esta segunda
        # chamada o rotulo anuncia o par da linha ANTERIOR, que e o pior tipo de
        # informacao errada porque parece certa.
        self.update_selection_label()
        # Os botoes de status acordam AQUI, e nao no `update_review_status_label`
        # de cima: la o `current["id"]` ainda e o da linha anterior (o rotulo e
        # pintado antes de o id ser trocado), e a primeira linha carregada
        # ficaria com os botoes dormindo.
        self.update_review_status_buttons()
        self.request_similar()

    def _set_current_row(self, comment_id, row, revision_row):
        orig, trans = row[0], row[1]
        self.current["id"] = comment_id
        self.current["writing_revision"] = revision_row[0] if revision_row else 0
        self.current["orig"] = orig or ""
        self.current["trans"] = trans or ""
        self.current["saved_trans"] = self.current["trans"]
        # O par de idiomas da LINHA, que nao e o mesmo que o filtro: com
        # "Origem: Todos" ativo a lista mistura pares de proposito, e sem isto
        # nada na tela diz de qual delas veio o texto que esta sendo revisado.
        self.current["source_language"] = row[5] if len(row) > 5 else ""
        # O destino tambem sai da LINHA, e nao de `self.lang`: os dois coincidem
        # hoje (a lista e filtrada por destino), e guardar o da linha e o que
        # mantem a avaliacao de qualidade da tela igual a da coluna materializada
        # se algum dia a lista misturar destinos (garantia R6).
        self.current["target_language"] = row[6] if len(row) > 6 else self.lang

    def _fetch_item(self, comment_id):
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            row = fetch_translation_by_id(cur, comment_id)
            revision_row = cur.execute("SELECT writing_revision FROM comments WHERE id = ?", (comment_id,)).fetchone()
            # Na MESMA conexao da linha: sao duas consultas indexadas por id, e
            # abrir o banco de novo custaria mais do que as duas juntas.
            ocorrencias, total_ocorrencias = fetch_comment_occurrences(
                cur,
                comment_id,
                limit=OCCURRENCE_PREVIEW_LIMIT,
                preferred_file=self.selected_source_file(),
            )
            status_revisao, nota_revisao = fetch_review_status_by_id(cur, comment_id)
            fen = fetch_occurrence_fen(
                cur, comment_id, preferred_file=self.selected_source_file()
            )
        return row, revision_row, ocorrencias, total_ocorrencias, status_revisao, nota_revisao, fen

    def _show_loaded_translation(self, comment_id):
        """Poe no editor o rascunho guardado, a sugestao das regras automaticas ou a traducao."""
        draft = get_editor_draft(
            self.settings,
            self.app.output_db,
            self.lang,
            comment_id,
            self.current["trans"],
        )
        if draft is None:
            auto_text = apply_automatic_substitutions(self.current["trans"], self.automatic_glossary)
            if auto_text != self.current["trans"]:
                # Sugestao das regras automaticas: mostra e sinaliza como nao
                # salva, mas nao grava sozinha nem gera rascunho. Aplicar em
                # massa continua sendo o caminho deliberado, com preview e backup.
                self.current["auto_only"] = True
                self.set_translation_text(auto_text, mark_dirty=True, autosave_draft=False)
            else:
                self.current["auto_only"] = False
                self.set_translation_text(self.current["trans"], mark_dirty=False)
        else:
            self.current["auto_only"] = False
            self.set_translation_text(
                draft["text"],
                mark_dirty=True,
                autosave_draft=False,
            )
            self.draft_label.configure(
                text=f"Rascunho restaurado {format_timestamp(draft['updated_at'])}",
                text_color=MUTED_TEXT_COLOR,
            )
            self.show_message("Rascunho restaurado")

    def update_current_row_cache(self, verified=None):
        index = self.get_index()
        if index is None or not (0 <= index < len(self.state.rows)):
            return

        if verified is None:
            verified = self.state.rows[index][3] if len(self.state.rows[index]) > 3 else 0

        # O par de idiomas vai junto, nas duas ultimas posicoes, como nas linhas
        # que vem do banco. Sem ele a linha reconstruida aqui seria avaliada sem
        # par e a mesma linha relida do banco seria avaliada com par: a contagem
        # de avisos da tela passaria a depender de a linha ter sido editada nesta
        # sessao (garantia R6).
        #
        # E o bit de aviso vai junto pelo mesmo motivo, agora que o rotulo da linha
        # o mostra: calculado pela MESMA funcao que a gravacao usa. Copiar o bit
        # antigo faria o marcador da lista ficar mostrando o veredito de antes da
        # edicao — a linha corrigida continuaria marcada, e a que passou a ter aviso
        # nao apareceria.
        #
        # O par sai de `current_row_languages`, que e de onde o rotulo "QA:" da
        # tela tambem o le: a linha reconstruida aqui e a avaliacao exibida tem de
        # concordar, e para isso o par tem de vir de um lugar so (garantia Q3).
        origem, destino = self.current_row_languages()
        self.state.rows[index] = (
            self.current["id"],
            self.current["orig"],
            self.current["trans"],
            verified,
            self.current["created_at"],
            self.current["updated_at"],
            self.current["verified_at"],
            origem,
            destino,
            quality_warning_flag(
                self.current["orig"], self.current["trans"], origem, destino
            ),
        )
        self.row_buttons[index].configure(text=row_label(self.state.rows[index]))
        if self.state.selected_index == index:
            self.row_buttons[index].configure(
                fg_color=SELECTED_ROW_COLOR,
                text_color=SELECTED_ROW_TEXT_COLOR,
            )
        else:
            self.row_buttons[index].configure(
                fg_color=row_color(self.state.rows[index]),
                text_color=row_text_color(self.state.rows[index]),
            )

    def confirm_and_propagate(self, translation, candidates):
        """Pergunta, e so entao propaga a verificacao. Devolve quantas marcou.

        Garantia V1. A propagacao acontecia sem nenhuma pergunta e era anunciada
        depois — "N iguais também verificadas" —, e o que ela marca sao N
        originais DIFERENTES que ninguem leu. Marcar por acidente e o oposto exato
        do que "verificada" quer dizer.

        Os ids sao os que a previa mostrou (`only_ids`): se o worker gravar uma
        linha nova com a mesma traducao enquanto o dialogo estiver aberto, ela nao
        entra na propagacao — o usuario nao a viu.
        """
        if not candidates:
            return 0

        if not messagebox.askyesno(
            "Verificar traduções iguais",
            format_propagation_confirmation(translation, candidates),
            parent=self.win,
        ):
            return 0

        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            propagated = set_exact_translation_matches_verified(
                cur,
                self.current["id"],
                only_ids=[row_id for row_id, _original in candidates],
            )
            conn.commit()
        return propagated

    def save_changes(self, silent=True, mark_verified=False):
        if self._writing_action_blocked():
            return
        if not self.current["id"]:
            return

        nova_nota = self.reviewer_note_text.get().strip()
        # Os dois lados aparados: a nota vem do banco como esta la, e comparar
        # uma ponta aparada com uma nao aparada faria toda navegacao numa linha
        # com espaco sobrando gravar de novo — o oposto de R1.
        nota_mudou = nova_nota != (self.current.get("reviewer_note") or "").strip()

        # Gravacao silenciosa e a que acontece ao navegar pela lista. Se a unica
        # diferenca veio das regras automaticas, o usuario nao pediu nada: rolar
        # 50 linhas nao pode reescrever 50 traducoes e gerar 50 registros de
        # historico (garantia R1 da SPEC.md). Salvar explicitamente ou marcar
        # como verificada continua funcionando normalmente.
        #
        # Uma nota digitada e acao do usuario, e por isso ela atravessa esta
        # saida: sem a excecao, anotar numa linha que so as regras automaticas
        # tocaram e navegar perderia a nota — que e justamente o caminho que este
        # item veio fechar (ROADMAP 22.11).
        if silent and not mark_verified and self.current["auto_only"] and not nota_mudou:
            return
        return self._store_current(nova_nota, nota_mudou, silent, mark_verified)

    def _store_current(self, nova_nota, nota_mudou, silent, mark_verified):
        """Grava a linha aberta e acerta a lista; devolve quantas outras a verificacao propagou."""
        new_trans = self.trans_text.get("1.0", tk.END).rstrip("\n")
        updated_row, propagation_candidates = self._write_current_row(
            new_trans, nova_nota, nota_mudou, mark_verified
        )

        if mark_verified and updated_row is not None:
            self.review_session.record_verification(self.current["id"])

        # A pergunta vem com a conexao JA fechada e a transacao comitada
        # (garantia C3): um dialogo modal aberto sobre uma transacao de escrita
        # seguraria o banco enquanto ninguem clica, e o "Salvar" do worker
        # esperaria o `busy_timeout` inteiro. O que ficou gravado ate aqui e o que
        # o usuario pediu — a propagacao e uma segunda decisao.
        propagated_rows = self.confirm_and_propagate(new_trans, propagation_candidates)

        self._mark_current_saved(new_trans, nova_nota, updated_row)
        if mark_verified and propagated_rows:
            self._reselect_after_propagation(propagated_rows, silent)
            return propagated_rows
        self._refresh_list_after_save(silent, mark_verified)
        return None

    def _write_current_row(self, new_trans, nova_nota, nota_mudou, mark_verified):
        propagation_candidates = []
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            # A nota do revisor vai junto (ROADMAP 22.11). Ela so era gravada por
            # "Rejeitar", "Em dúvida" e "Limpar status": escrever a nota e navegar
            # a descartava em silencio, e e o caso comum — anotar "conferir com o
            # autor" numa linha que continua pendente.
            #
            # ANTES da traducao, e nao depois: `set_review_status_by_id` mantem o
            # `verified` em lockstep com o status (garantia F10), e chama-la
            # depois de um `mark_verified` desfaria a verificacao que o usuario
            # acabou de pedir. Com o status ATUAL, que e o que a linha ja tem —
            # esta gravacao e da nota, e nao do status.
            if nota_mudou:
                set_review_status_by_id(
                    cur,
                    self.current["id"],
                    self.current.get("review_status") or REVIEW_STATUS_PENDING,
                    note=nova_nota,
                )
            update_translation_by_id(cur, self.current["id"], new_trans, mark_verified)
            if mark_verified:
                propagation_candidates = fetch_exact_translation_match_candidates(
                    cur, self.current["id"]
                )
            updated_row = fetch_translation_by_id(cur, self.current["id"])
            self.current["writing_revision"] = cur.execute("SELECT writing_revision FROM comments WHERE id = ?", (self.current["id"],)).fetchone()[0]
            conn.commit()
        return updated_row, propagation_candidates

    def _mark_current_saved(self, new_trans, nova_nota, updated_row):
        self.current["trans"] = new_trans
        self.current["saved_trans"] = new_trans
        self.current["reviewer_note"] = nova_nota
        self.current["auto_only"] = False
        self.clear_current_draft()
        if updated_row is not None:
            self.set_current_history(updated_row)
        try:
            self.trans_text.edit_modified(False)
        except tk.TclError:
            pass
        self.set_dirty(False)

    def _reselect_after_propagation(self, propagated_rows, silent):
        idx = self.get_index()
        self.reload_rows()
        if self.state.rows:
            # Verificar propaga para as traducoes iguais, entao a lista
            # inteira pode ter mudado de tamanho. A linha atual continua
            # sendo a certa; a posicao dela, nao.
            self.select_index(
                row_index_for_id(self.state.rows, self.current["id"], fallback=idx or 0)
            )
        else:
            self.clear_current()
        if not silent:
            self.show_message(
                f"Tradução salva e verificada; {propagated_rows} outro(s) "
                f"original(is) também verificado(s)"
            )

    def _refresh_list_after_save(self, silent, mark_verified):
        old_warning, new_warning = self._recount_saved_row(mark_verified)

        if self.qa_filter_active() and old_warning and not new_warning:
            self._reload_and_reselect(self.get_index())

        if mark_verified and self.selected_status_filter() == "pending":
            self._reload_and_reselect(self.get_index())

        if not silent:
            self.show_message("Tradução salva e verificada" if mark_verified else "Tradução salva")

    def _recount_saved_row(self, mark_verified):
        """Atualiza a linha gravada na lista e os contadores; devolve o aviso antes e depois."""
        index = self.get_index()
        if index is None or not (0 <= index < len(self.state.rows)):
            return False, False
        old_verified = _row_verified(self.state.rows[index])
        # "qa" conta avisos PENDENTES (F28): verificar uma linha com aviso
        # a tira da fila tanto quanto corrigir o aviso.
        old_warning = _pending_quality_warning(self.state.rows[index], old_verified)
        verified = 1 if mark_verified else old_verified
        self.update_current_row_cache(verified)
        new_warning = _pending_quality_warning(self.state.rows[index], verified)
        if old_warning != new_warning:
            self._shift_qa_count(new_warning)
        if mark_verified and old_verified != 1:
            self.state.status_counts["pending"] = max(0, self.state.status_counts["pending"] - 1)
            self.state.status_counts["verified"] += 1
            self.update_counts_label()
        return old_warning, new_warning

    def _shift_qa_count(self, new_warning):
        if new_warning:
            self.state.status_counts["qa"] += 1
        else:
            self.state.status_counts["qa"] = max(0, self.state.status_counts["qa"] - 1)
        self.update_counts_label()

    def _reload_and_reselect(self, index):
        """Recarrega a lista e fica na mesma posicao, limitada ao tamanho novo."""
        self.reload_rows()
        if self.state.rows:
            self.select_index(0 if index is None else min(index, len(self.state.rows) - 1))
        else:
            self.clear_current()

    def index_after_save(self, comment_id, previous_index, delta=1):
        """Para onde ir depois de uma gravacao que pode ter encolhido a lista.

        `save_changes` pode tirar a linha aberta do filtro ativo — com "Avisos
        QA", corrigir o aviso faz exatamente isso — e ja selecionar quem ocupou o
        lugar dela (garantia R7). **Quem esta naquela posicao JA e a proxima**, e
        somar mais uma casa pula uma traducao sem nada na tela dizendo que ela
        existiu (garantia F15, ROADMAP 22.5).

        Para TRAS a conta nao muda: a linha que vinha antes continua uma casa
        antes da posicao vaga.

        A regra vivia dentro de `mark_and_next`, que era o unico dos tres
        caminhos a aplica-la. Aqui ela e uma so — e por isso o `navigate` e o F7
        deixaram de ser duas copias que ninguem escreveu.

        Devolve `None` quando nao ha lista para onde ir.
        """
        position = row_index_for_id(
            self.state.rows, comment_id, fallback=previous_index or 0
        )
        if position is None:
            return None
        saiu_da_lista = self.state.rows[position][0] != comment_id
        if saiu_da_lista and delta > 0:
            return position
        return position + delta

    def navigate(self, delta):
        """Anda uma linha na lista, gravando o que estava aberto.

        O id e a posicao sao capturados ANTES da gravacao: depois dela, a posicao
        lida pode ja ser a de quem ainda nao foi visto. Ver `index_after_save`.
        """
        if self._writing_action_blocked():
            return
        current_id = self.current["id"]
        index = self.get_index()
        self.save_changes()
        if index is None:
            index = 0

        new_index = self.index_after_save(current_id, index, delta)
        if new_index is None or not self._open_list_position(new_index):
            self.show_message("Fim da lista")

    def _open_list_position(self, new_index):
        """Abre a linha `new_index`, atravessando para a pagina vizinha; `False` no fim da lista."""
        if 0 <= new_index < len(self.state.rows):
            self.select_index(new_index)
        elif new_index < 0 and self.state.page_index > 0:
            self._open_page_edge(self.state.page_index - 1, last=True)
        elif new_index >= len(self.state.rows) and self.state.page_index + 1 < self.page_count():
            self._open_page_edge(self.state.page_index + 1, last=False)
        else:
            return False
        return True

    def _open_page_edge(self, page_index, *, last):
        self.state.page_index = page_index
        self.reload_rows()
        if self.state.rows:
            self.select_index(len(self.state.rows) - 1 if last else 0)

    def change_page(self, delta):
        if self._writing_action_blocked():
            return
        self.save_changes()
        new_page = self.state.page_index + delta
        if 0 <= new_page < self.page_count():
            self.state.page_index = new_page
            self.reload_rows()
            if self.state.rows:
                self.select_index(0)

    def go_to_page(self):
        if self._writing_action_blocked():
            return
        self.save_changes()
        try:
            target_page = int(self.go_page_text.get().strip())
        except ValueError:
            self.show_message("Página inválida")
            return

        pages = self.page_count()
        if not (1 <= target_page <= pages):
            self.show_message("Página fora do intervalo")
            return

        self.remember_position()
        self.state.page_index = target_page - 1
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)

    def jump_to_id(self, target_id):
        """Seleciona a linha `target_id` dentro dos filtros ativos. `True` se achou.

        Extraida de `go_to_id` para que o "voltar" (item 3) use a MESMA maquina:
        offset calculado na lista filtrada e na ordem ativa, pagina derivada dele.
        Duas implementacoes de "posicionar num id" divergiriam no dia em que uma
        das duas ganhasse um filtro novo — que e a historia da garantia R10.
        """
        if self._writing_action_blocked():
            return False
        if not target_id:
            return False

        with closing(initialize_database(self.app.output_db)) as conn:
            offset = get_review_row_offset(
                conn.cursor(),
                self.lang,
                target_id,
                status_filter=self.selected_status_filter(),
                **self.list_query_args(),
            )

        if offset is None:
            return False

        self.state.page_index = page_of_offset(offset, PAGE_SIZE)
        self.reload_rows()
        target_index = local_index_for_offset(offset, PAGE_SIZE, len(self.state.rows))
        if target_index is None:
            return False
        self.select_index(target_index)
        return True

    def go_to_id(self):
        if self._writing_action_blocked():
            return
        self.save_changes()
        try:
            target_id = int(self.go_id_text.get().strip())
        except ValueError:
            self.show_message("ID inválido")
            return

        self.remember_position()
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            # Vale para todos os filtros, inclusive "Avisos QA": o offset sai de
            # um COUNT indexado em vez de uma varredura ate achar o ID.
            #
            # Os filtros entram aqui pelo mesmo motivo que entram no `reload_rows`
            # (garantia R10): o offset e uma posicao NA LISTA FILTRADA. Sem eles,
            # digitar um ID ingles com "Origem: Espanhol" ativo calculava a posicao
            # na tabela inteira e selecionava uma linha espanhola arbitraria — sem
            # mensagem nenhuma. E a mesma classe do bug que a garantia R7 fechou:
            # navegar pela posicao errada. A ORDEM vai junto: com a obra em ordem
            # de leitura, "quantas linhas vem antes" nao e mais "quantas tem id
            # menor".
            offset = get_review_row_offset(
                cur,
                self.lang,
                target_id,
                status_filter=self.selected_status_filter(),
                **self.list_query_args(),
            )

        if offset is None:
            self.show_message("ID não encontrado nos filtros atuais")
            return

        self.state.page_index = page_of_offset(offset, PAGE_SIZE)
        self.reload_rows()
        target_index = local_index_for_offset(offset, PAGE_SIZE, len(self.state.rows))
        if target_index is not None:
            self.select_index(target_index)

    def find_quality_warning_offset(self, start_offset, stop_offset):
        """Varre da posicao `start_offset` ate `stop_offset` procurando um aviso.

        As posicoes sao offsets NA LISTA FILTRADA, e `stop_offset` vem de
        `state.total_rows` — que ja e o total filtrado. Sem passar o filtro de
        origem para a consulta (garantia R10), F7 varria as primeiras N linhas da
        tabela INTEIRA usando o total filtrado como limite, e anunciava o aviso de
        uma linha que nao esta na tela.
        """
        if start_offset >= stop_offset:
            return None

        offset = start_offset
        consulta = self.list_query_args()
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            while offset < stop_offset:
                page_start = page_offset(page_of_offset(offset, PAGE_SIZE), PAGE_SIZE)
                local_start = offset - page_start
                page_rows = list(
                    fetch_review_rows_page(
                        cur,
                        self.lang,
                        limit=PAGE_SIZE,
                        offset=page_start,
                        status_filter=self.selected_status_filter(),
                        **consulta,
                    )
                )
                if not page_rows:
                    break

                page_limit = stop_offset - page_start
                if page_limit < len(page_rows):
                    page_rows = page_rows[:page_limit]

                found = find_first_quality_warning(
                    page_rows,
                    local_start,
                    # F28: a fila pula as verificadas, salvo quando o revisor
                    # esta olhando justamente elas.
                    include_verified=self.selected_status_filter() == "verified",
                )
                if found is not None:
                    found_index, _row, warnings = found
                    return page_start + found_index, warnings

                offset = page_start + len(page_rows)

        return None

    def go_to_frequent_warning(self):
        """Busca outro aviso pendente pela frequência de ocorrências registradas."""
        if getattr(self, "frequent_warning_pending", False):
            return
        self.save_changes()
        current_id = self.current["id"]
        filters = self.list_filters()
        status = self.selected_status_filter()
        language = self.lang
        initial_text = self.trans_text.get("1.0", tk.END)
        initial_note = self.reviewer_note_text.get()
        db_path = self.app.output_db
        self.frequent_warning_pending = True

        def work(task):
            task.raise_if_canceled()
            with closing(open_database_readonly(db_path)) as conn:
                conn.set_progress_handler(lambda: 1 if task.cancelado() else 0, 1000)
                try:
                    result = find_frequent_pending_warning(
                        conn.cursor(), language, exclude_id=current_id, status_filter=status, **filters
                    )
                except sqlite3.OperationalError:
                    task.raise_if_canceled()
                    raise
            task.raise_if_canceled()
            return result

        def canceled(_value):
            self.frequent_warning_pending = False
            self.show_message("Busca de avisos cancelada")

        def failed(exc):
            self.frequent_warning_pending = False
            self.show_message(f"Não foi possível buscar avisos: {exc}")

        def review_changed():
            return (self.current["id"] != current_id or self.lang != language or
                    self.list_filters() != filters or self.selected_status_filter() != status or
                    self.state.dirty or self.trans_text.get("1.0", tk.END) != initial_text or
                    self.reviewer_note_text.get() != initial_note)

        def done(result):
            self.frequent_warning_pending = False
            if review_changed():
                self.show_message("A revisão mudou durante a busca; tente novamente")
                return
            if result is None:
                self.show_message("Nenhum outro aviso QA pendente nos filtros atuais")
                return
            target_id, frequency = result
            problem = self._pending_warning_problem(db_path, target_id)
            if problem:
                self.show_message(problem)
                return
            self.remember_position()
            if not self.jump_to_id(target_id):
                self.show_message("O aviso não está mais nos filtros atuais")
                return
            detail = f"{frequency} ocorrência(s) registrada(s)" if frequency is not None else "frequência desconhecida"
            self.show_message(f"Aviso QA pendente: {detail} na consulta")

        run_with_progress(self.win, "Buscar aviso frequente", work, on_success=done,
                          on_error=failed, on_cancel=canceled, message="Consultando avisos e ocorrências...")

    def _pending_warning_problem(self, db_path, target_id):
        """Por que o aviso achado pela busca nao serve mais; `None` se ainda serve."""
        try:
            with closing(open_database_readonly(db_path)) as conn:
                eligible = conn.execute(
                    "SELECT 1 FROM comments WHERE id = ? AND verified <> 1 AND quality_warning = 1",
                    (target_id,),
                ).fetchone()
        except sqlite3.Error as exc:
            return f"Não foi possível conferir o aviso: {exc}"
        if not eligible:
            return "O aviso mudou durante a busca; tente novamente"
        return None

    def go_to_next_quality_warning(self):
        if self._writing_action_blocked():
            return
        # Capturados antes da gravacao, como em `navigate`: e aqui que pular uma
        # linha mais doi, porque a fila de avisos existe justamente para nao
        # deixar nenhuma para tras (garantia F15, ROADMAP 22.5).
        current_id = self.current["id"]
        previous_index = self.get_index()
        self.save_changes()
        total = self.state.total_rows
        if total == 0:
            self.show_message("Nenhum item nos filtros atuais")
            return

        # F7 tambem e um salto: ele pode atravessar a obra inteira e dar a volta.
        self.remember_position()

        base_offset = page_offset(self.state.page_index, PAGE_SIZE)
        local_index = self.index_after_save(current_id, previous_index, 1)
        start_offset = base_offset + (local_index or 0)

        if start_offset >= total:
            start_offset = 0

        if self.qa_filter_active():
            self._open_qa_filter_offset(start_offset)
        else:
            self._open_next_warning_from(start_offset, total)

    def _open_qa_filter_offset(self, target_offset):
        # Todas as linhas do filtro ja tem aviso: basta ir para a proxima.
        self.state.page_index = page_of_offset(target_offset, PAGE_SIZE)
        self.reload_rows()
        # `state.rows` vem de um reload novo e pode ser menor que a pagina
        # anterior
        # (o worker de traducao escreve no mesmo banco), entao o indice
        # precisa ser limitado antes de indexar a lista.
        local_index = local_index_for_offset(target_offset, PAGE_SIZE, len(self.state.rows))
        if local_index is not None:
            self.select_index(local_index)
            # `row_quality_warnings`, e nao `evaluate_translation_quality`: a
            # primeira le o par das proprias posicoes 7 e 8 da linha. Sem o
            # par, uma linha marcada SO por terminologia devolvia lista vazia
            # aqui — o F7 parava nela (ela esta na lista pela coluna) e ficava
            # mudo sobre o motivo. E o ramo sem filtro, logo abaixo, sempre
            # acertou: ele passa por `find_first_quality_warning`, que usa a
            # mesma funcao (garantia Q3, ROADMAP 22.2).
            warnings = row_quality_warnings(self.state.rows[local_index])
            if warnings:
                self.show_message("Aviso QA: " + warnings[0])

    def _open_next_warning_from(self, start_offset, total):
        found = self.find_quality_warning_offset(start_offset, total)
        if found is None and start_offset > 0:
            found = self.find_quality_warning_offset(0, start_offset)

        if found is None:
            self.show_message("Nenhum aviso QA nos filtros atuais")
            return

        target_offset, warnings = found
        self.state.page_index = page_of_offset(target_offset, PAGE_SIZE)
        self.reload_rows()
        local_index = local_index_for_offset(target_offset, PAGE_SIZE, len(self.state.rows))
        if local_index is not None:
            self.select_index(local_index)
        self.show_message("Aviso QA: " + warnings[0])

    def export_quality_report(self):
        if self._writing_action_blocked():
            return
        self.save_changes()
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            report_rows = build_quality_report_rows(
                self.fetch_quality_warning_rows(cur),
                self.lang,
            )

        if not report_rows:
            self.show_message("Nenhum aviso QA para exportar")
            return

        save_path = filedialog.asksaveasfilename(
            title="Salvar relatorio QA",
            defaultextension=".csv",
            filetypes=[("Arquivos CSV", "*.csv"), ("Todos os arquivos", "*.*")],
        )
        if not save_path:
            return

        try:
            with open(save_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(QUALITY_REPORT_HEADERS)
                writer.writerows(report_rows)
        except OSError as exc:
            messagebox.showerror("Erro", f"Erro ao exportar relatorio QA:\n{exc}")
            return

        messagebox.showinfo(
            "Exportar QA",
            f"Relatorio QA exportado com {len(report_rows)} avisos:\n{save_path}",
        )

    def mark_and_next(self):
        if self._writing_action_blocked():
            return
        if not self.current["id"]:
            return

        # Mesma raiz do `select_index`: `save_changes(mark_verified=True)` pode
        # recarregar a lista — propagando para as traducoes iguais, ou tirando
        # esta linha do filtro ativo — e ai a posicao capturada agora aponta
        # para outra linha. Guardamos o id e reencontramos a posicao depois.
        current_id = self.current["id"]
        index = self.get_index()
        propagated = self.save_changes(mark_verified=True) or 0

        if self.selected_status_filter() == "pending":
            if propagated:
                self.show_message(_verified_message(propagated))
            else:
                self.show_message("Marcada como verificada" if self.current["id"] else "Sem traduções pendentes")
            return

        # A regra de "se a linha saiu da lista, quem ocupou o lugar dela ja E a
        # proxima" nasceu aqui e agora vive em `index_after_save`, que e onde o
        # `navigate` e o F7 tambem a leem (garantia F15).
        new_index = self.index_after_save(current_id, index, 1)
        if new_index is None or not self._open_list_position(new_index):
            self.show_message("Fim da lista")
            return
        self.show_message(_verified_message(propagated))

    def mark_pending(self):
        if self._writing_action_blocked():
            return
        if not self.current["id"]:
            return

        self.save_changes()
        updated_row = None
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            set_translation_verified_by_id(cur, self.current["id"], False)
            updated_row = fetch_translation_by_id(cur, self.current["id"])
            conn.commit()
        if updated_row is not None:
            self.set_current_history(updated_row)

        index = self.get_index()
        if self.selected_status_filter() == "verified":
            self._reload_and_reselect(index)
        elif index is not None and 0 <= index < len(self.state.rows):
            self._uncount_verified_row(index)

        self.show_message("Marcada como pendente")

    def _uncount_verified_row(self, index):
        old_verified = _row_verified(self.state.rows[index])
        self.update_current_row_cache(0)
        if old_verified == 1:
            self.state.status_counts["verified"] = max(0, self.state.status_counts["verified"] - 1)
            self.state.status_counts["pending"] += 1
            self.update_counts_label()

    def verify_selected_rows(self):
        """Marca como verificadas as linhas selecionadas (ROADMAP 19, item 9).

        Passa pelo MESMO caminho de uma linha so (`set_translation_verified_by_id`),
        entao cada uma ganha carimbo e entrada de historico. Um `UPDATE` em massa
        seria mais rapido e deixaria N linhas verificadas sem historico — e a
        garantia R2 existe porque a pergunta "quem marcou isto, e quando" e a
        primeira que se faz numa revisao que deu errado.

        **NAO propaga para traducoes iguais.** A propagacao tem confirmacao propria
        (garantia V1) porque marca originais que ninguem leu; encadea-la aqui faria
        um clique em "Verificar" com 100 linhas marcadas abrir 100 dialogos, ou —
        pior — nenhum.
        """
        if self._writing_action_blocked():
            return
        if not self.state.selected_ids:
            return
        self.save_changes()
        alvos = sorted(self.state.selected_ids)
        aberto = self.current["id"]
        indice_antes = self.get_index()

        if not messagebox.askyesno(
            "Verificar selecionadas",
            f"Marcar {len(alvos)} tradução(oes) selecionada(s) como verificada(s)?\n\n"
            f"{self.describe_selection_outside_filters(alvos)}"
            "Traduções iguais em outras linhas NÃO são afetadas.",
            parent=self.win,
        ):
            return

        marcadas = 0
        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            for comment_id in alvos:
                marcadas += set_translation_verified_by_id(cur, comment_id) or 0
            conn.commit()

        self.clear_row_selection()
        self.reload_rows()
        if self.state.rows:
            # A linha ABERTA de volta, e nao a primeira da pagina (ROADMAP
            # 22.11). Era o unico recarregamento pos-acao que nao reencontrava a
            # linha pelo id: quem verificava um lote no meio de um capitulo de
            # 3.000 linhas voltava ao comeco da pagina e tinha de se achar de
            # novo. Os outros dois caminhos ja usavam `row_index_for_id`.
            self.select_index(
                row_index_for_id(self.state.rows, aberto, fallback=indice_antes or 0)
                or 0
            )
        self.show_message(f"{marcadas} tradução(oes) verificada(s)")
        return marcadas

    def describe_selection_outside_filters(self, alvos):
        """"N das marcadas estao fora do que a lista mostra", ou "".

        A selecao e por id e **sobrevive** a trocar de arquivo, de status e de
        busca — so a troca de PAR a apaga. Isso e util de proposito: juntar
        linhas de tres capitulos e o caso que a barra existe para servir
        (garantia F7).

        Mas a razao registrada para mata-la na troca de par — "um id do par
        anterior nao esta na lista nova, e Verificar marcaria linhas que o revisor
        nao ve" — vale letra por letra para os outros tres, e a diferenca e que
        deles da para voltar: os ids continuam validos. **Entao a sobrevivencia
        fica, e quem passa a dizer a verdade e a confirmacao** (ROADMAP 22.11);
        matar a selecao a cada troca de filtro trocaria um risco silencioso por
        uma perda de trabalho garantida.

        A consulta e a mesma lista de ids do "Marcar tudo", e custa o que ela
        custa: 3,03 ms no banco de dev. Uma vez por lote, contra uma confirmacao
        que hoje afirma menos do que sabe.
        """
        with closing(initialize_database(self.app.output_db)) as conn:
            visiveis = set(
                fetch_review_row_ids(
                    conn.cursor(),
                    self.lang,
                    status_filter=self.selected_status_filter(),
                    **self.list_filters(),
                )
            )
        fora = [alvo for alvo in alvos if alvo not in visiveis]
        if not fora:
            return ""
        return (
            f"{len(fora)} dela(s) está(ão) fora dos filtros atuais — "
            "marcada(s) antes de você trocar de arquivo, de status ou de busca, "
            "e não aparece(m) nesta lista.\n\n"
        )

    def export_selected_rows(self):
        """Exporta so as linhas selecionadas para CSV (ROADMAP 19, item 9)."""
        if self._writing_action_blocked():
            return
        if not self.state.selected_ids:
            return
        self.save_changes()
        alvos = sorted(self.state.selected_ids)

        save_path = filedialog.asksaveasfilename(
            title="Exportar selecao",
            defaultextension=".csv",
            filetypes=[("Arquivos CSV", "*.csv"), ("Todos os arquivos", "*.*")],
        )
        if not save_path:
            return

        try:
            escritas = export_translations_to_csv(
                self.app.output_db, save_path, only_ids=alvos
            )
        except OSError as exc:
            messagebox.showerror("Erro", f"Erro ao exportar a selecao:\n{exc}")
            return

        messagebox.showinfo(
            "Exportar selecao",
            f"{escritas} tradução(oes) exportada(s) para:\n{save_path}",
        )

    def set_review_status(self, status):
        """Grava o status de revisao e a nota da linha aberta (item 12).

        A nota vai junto com o status na mesma gravacao porque na tela e um gesto so:
        quem rejeita escreve por que. Uma linha rejeitada ou em duvida deixa de estar
        verificada — dizer que a verificacao estava errada e o proposito do botao.

        **A edicao aberta e gravada antes** (garantia F12, ROADMAP 22.1): rejeitar
        e anotar por que e justamente o gesto de quem estava mexendo no texto e
        desistiu, e o recarregamento que vem depois descartava o que ele digitou.
        """
        if self._writing_action_blocked():
            return 0
        if not self.current["id"]:
            return 0

        # Lidos ANTES de gravar, e nao depois: `save_changes` pode recarregar a
        # lista — com o filtro "Avisos QA" ativo, corrigir o aviso tira a propria
        # linha (garantia R7) — e ai `current` ja aponta para outra, cuja nota o
        # `load_item` acabou de por no campo. O status iria para a linha errada,
        # com a nota errada, e as duas na tela pareceriam certas.
        comment_id = self.current["id"]
        nota = self.reviewer_note_text.get().strip()
        self.save_changes()

        with closing(initialize_database(self.app.output_db)) as conn:
            cur = conn.cursor()
            mudou = set_review_status_by_id(cur, comment_id, status, note=nota)
            conn.commit()

        # So anuncia na tela se a tela ainda for desta linha. Depois de um
        # recarregamento a janela pode estar mostrando outra, e pintar nela o
        # status que foi para esta e a mesma classe de erro que a garantia R3
        # evita na janela de historico. A linha certa reaparece logo abaixo, pelo
        # id — e `load_item` rele status e nota do banco.
        if self.current["id"] == comment_id:
            self.current["review_status"] = status
            self.current["reviewer_note"] = nota
            self.update_review_status_label()

        if status:
            self.show_message(
                "Marcada como rejeitada" if status == REVIEW_STATUS_REJECTED
                else "Marcada como em dúvida"
            )
        else:
            self.show_message("Status de revisão limpo")

        # A linha pode ter saido do filtro ativo (era verificada e deixou de ser, ou
        # o filtro e "Rejeitadas"), entao a lista e recarregada e a posicao
        # reencontrada pelo id — a mesma regra de `mark_and_next`.
        if mudou:
            indice = self.get_index()
            self.reload_rows()
            if self.state.rows:
                self.select_index(
                    row_index_for_id(
                        self.state.rows, comment_id, fallback=indice or 0
                    )
                )
            else:
                self.clear_current()
        return mudou

    def set_review_status_and_next(self, status):
        """O atalho: grava o status e anda uma linha (ROADMAP 28.9, item 6).

        `set_review_status` recarrega a lista e reencontra a linha pelo id;
        se ela ainda esta na tela, o proximo passo e o `navigate` de sempre.
        Se saiu do filtro (o filtro era "Verificadas", ou "Pendentes" com uma
        linha que virou rejeitada num filtro que nao a mostra), quem ocupou o
        lugar dela JA e a proxima — a regra de F15 —, e andar seria pular uma.
        """
        if self._writing_action_blocked():
            return 0
        comment_id = self.current["id"]
        if not comment_id:
            return 0
        mudou = self.set_review_status(status)
        if self.current["id"] == comment_id:
            self.navigate(1)
        return mudou

    def update_review_status_buttons(self):
        """Sem linha aberta, os tres botoes de status dormem (item 6): um
        clique neles sem linha nao fazia nada e nao dizia nada."""
        estado = "normal" if self.current.get("id") else "disabled"
        for botao in (self.btn_reject, self.btn_doubt, self.btn_clear_status):
            botao.configure(state=estado)

    def update_review_status_label(self):
        """Diz o status da linha aberta EM PALAVRAS, e pinta o campo de nota.

        A cor continua no campo, porque e ali que o olho vai quando a pergunta e
        "esta linha volta para alguem?" — mas ela deixou de ser a unica forma de
        saber (garantia F19, ROADMAP 22.9).

        **A docstring que estava aqui dizia "e diz qual e no rodape", e o metodo
        nao escrevia rodape nenhum.** Nenhum outro ponto da janela dizia o nome do
        status: o rodape mostra contagens do filtro inteiro, e a linha da lista
        rotula a rejeitada de "PEND", igual a uma pendente comum. Quem perdesse a
        mensagem de confirmacao ficava com uma borda colorida — que para um
        protanope e a mesma cor nos dois casos.

        Sem status, o rotulo sai do grid e o campo volta ao neutro: a nota de uma
        linha pendente e um lembrete, e nao um alarme.
        """
        self.update_review_status_buttons()
        status = self.current.get("review_status") or REVIEW_STATUS_PENDING
        cor = {
            REVIEW_STATUS_REJECTED: ERROR_TEXT_COLOR,
            REVIEW_STATUS_DOUBT: WARNING_TEXT_COLOR,
        }.get(status, self.text_border)
        try:
            self.note_entry.configure(border_color=cor)
        except tk.TclError:  # pragma: no cover - tema sem essa propriedade
            pass

        texto = REVIEW_STATUS_LABELS.get(status, "")
        self.review_status_label.configure(text=texto, text_color=cor)
        if texto:
            self.review_status_label.grid(row=0, column=2, sticky="w", padx=(0, 8))
        else:
            self.review_status_label.grid_remove()

    def open_shortcuts_window(self, _event=None):
        """A lista de atalhos, em janela propria (garantia F18, ROADMAP 22.8).

        E o unico lugar possivel para os tres que nao tem botao — `Ctrl+F`,
        `Ctrl+L` e `Ctrl+B` —, e por isso a correcao foi esta e nao pendurar o
        atalho no rotulo dos botoes: os rotulos alcancam dez dos treze, e as duas
        fileiras do rodape ja estao apertadas (ROADMAP 22.10).

        **Modeless, e de proposito**: ela existe para ser consultada enquanto se
        experimenta o atalho. Um modal obrigaria a fechar para usar o que se
        acabou de ler. Reabrir traz a que ja esta aberta para a frente, em vez de
        empilhar copias.
        """
        janela = getattr(self, "shortcuts_win", None)
        if janela is not None and janela.winfo_exists():
            bring_window_to_front(janela, self.win, maximize=False)
            return janela

        janela = ctk.CTkToplevel(self.win)
        self.shortcuts_win = janela
        janela.title("Atalhos do editor")
        janela.geometry("460x520")
        janela.minsize(380, 360)
        janela.transient(self.win)
        bring_window_to_front(janela, self.win, maximize=False)
        janela.columnconfigure(0, weight=1)

        linha = 0

        def escrever(titulo, itens):
            nonlocal linha
            ctk.CTkLabel(
                janela, text=titulo, font=ctk.CTkFont(weight="bold"), anchor="w"
            ).grid(row=linha, column=0, sticky="ew", padx=16, pady=(14, 2))
            linha += 1
            for rotulo, descricao in itens:
                item = ctk.CTkFrame(janela, fg_color="transparent")
                item.grid(row=linha, column=0, sticky="ew", padx=16)
                item.columnconfigure(1, weight=1)
                ctk.CTkLabel(
                    item, text=rotulo, width=140, anchor="w",
                    font=ctk.CTkFont(weight="bold"),
                ).grid(row=0, column=0, sticky="w")
                ctk.CTkLabel(item, text=descricao, anchor="w", justify=tk.LEFT).grid(
                    row=0, column=1, sticky="ew"
                )
                linha += 1

        for titulo, atalhos in KEYBOARD_SHORTCUTS:
            escrever(titulo, [(rotulo, descricao) for rotulo, _seq, descricao in atalhos])
        # Os gestos de mouse entram na MESMA janela (ROADMAP 22.11): sao tao
        # invisiveis quanto os atalhos, e quem procura "como faco isto mais
        # rapido" abre um lugar so.
        escrever("Mouse", MOUSE_GESTURES)

        ctk.CTkButton(janela, text="Fechar", width=100, command=janela.destroy).grid(
            row=linha, column=0, sticky="e", padx=16, pady=16
        )
        return janela

    def open_history_window(self):
        if self._writing_action_blocked():
            return
        if not self.current["id"]:
            self.show_message("Selecione uma traducao")
            return

        self.save_changes()
        # O item e fixado AQUI, e nao lido pela subjanela a cada acao: ela e
        # modeless e a lista principal continua clicavel enquanto ela esta
        # aberta (garantia R3).
        return HistoryWindow(self, self.current["id"], self.current["orig"])

    def open_repeated_edits_window(self):
        """Abre "Trocas repetidas nesta obra" para o arquivo do filtro (S21).

        O arquivo e o par sao fixados AQUI, como o id no historico: a janela e
        modeless e fala de uma obra; trocar o filtro por baixo dela nao pode
        mudar o assunto dela.
        """
        if self._writing_action_blocked():
            return
        arquivo = self.selected_source_file()
        if not arquivo:
            self.show_message("Escolha um arquivo no filtro \"Arquivo\"")
            return None
        self.save_changes()
        return RepeatedEditsWindow(
            self, arquivo, self.lang, self.selected_source_language()
        )

    def discard_unreviewed_in_file(self):
        """"Descartar nao revisadas": joga fora o que a maquina deixou nesta obra (Z4).

        O escopo e o que a tela mostra, pela regra de S19: o arquivo do filtro,
        o destino da janela e a origem do filtro. O criterio do que e "nao
        revisada" mora no banco (`_unreviewed_file_rows_query`); aqui ficam a
        guarda T5 — e uma escrita em massa, e o worker pode estar gravando neste
        mesmo arquivo — e o que a janela faz depois: a lista e refeita do zero,
        porque as linhas que ela mostrava podem nao existir mais, e o menu de
        arquivos tambem, porque o arquivo pode ter ficado sem ocorrencia nenhuma.
        """
        if self._writing_action_blocked():
            return
        arquivo = self.selected_source_file()
        if not arquivo:
            self.show_message("Escolha um arquivo no filtro \"Arquivo\"")
            return
        if getattr(self.app, "is_processing", False):
            messagebox.showinfo(
                "Descartar não revisadas",
                "Há uma tradução em andamento. Aguarde ou cancele antes de "
                "descartar traduções.",
                parent=self.win,
            )
            return
        self.save_changes()

        def concluido(apagadas):
            if not apagadas or not self.win.winfo_exists():
                return
            self.remember_position()
            self.refresh_file_filter()
            self.state.page_index = 0
            self.clear_current()
            self.reload_rows()
            if self.state.rows:
                self.select_index(0)
            self.show_message(f"{apagadas} traducao(oes) descartada(s)")

        discard_unreviewed_translations(
            self.app,
            arquivo,
            self.lang,
            source_language=self.selected_source_language(),
            parent=self.win,
            on_finish=concluido,
        )

    def undo_translation(self):
        if self._writing_closed or self._writing_busy:
            return
        bulk = self._current_writing_bulk()
        if (bulk and self.current["id"] == bulk["record_id"]
                and bulk["window"] is self._writing_window_token
                and bulk["native_token"] is not None
                and self._writing_history.undo_token is bulk["native_token"]):
            self.undo_writing_bulk()
            return
        try:
            self.trans_text.edit_undo()
        except tk.TclError:
            self.show_message("Nada para desfazer")
            return
        self.set_dirty(True)
        self.refresh_suggestions()
        self.update_quality_warnings()
        self.refresh_find_matches()

    def redo_translation(self):
        if self._writing_closed or self._writing_busy:
            return
        if self._writing_history.redo_token in self._writing_undone_tokens:
            self.show_message("Para reaplicar o lote, crie uma nova prévia no livro.")
            return
        try:
            self.trans_text.edit_redo()
        except tk.TclError:
            self.show_message("Nada para refazer")
            return
        self.set_dirty(True)
        self.refresh_suggestions()
        self.update_quality_warnings()
        self.refresh_find_matches()

    def restore_saved_translation(self):
        """"Restaurar": devolve a linha ao texto que esta no banco.

        `keep_undo` tambem aqui, e este vai alem dos quatro que o ROADMAP 22.4
        nomeia — pela mesma regra, que e a linha nao ter mudado. E o caso em que
        o desfazer vale mais: "Restaurar" era o unico caminho de volta das outras
        quatro acoes e descartava TUDO, inclusive o que o revisor queria manter.
        Com a pilha de pe, ele deixa de ser um penhasco.
        """
        if not self.current["id"]:
            return
        self.set_translation_text(
            self.current["saved_trans"], mark_dirty=False, keep_undo=True
        )
        self.current["trans"] = self.current["saved_trans"]
        self.clear_current_draft()
        self.show_message("Tradução restaurada")

    def copy_original_to_translation(self):
        if not self.current["id"]:
            return
        self.set_translation_text(
            self.current["orig"], mark_dirty=True, keep_undo=True
        )
        self.show_message("Original copiado para tradução")

    def toggle_filter(self):
        """Troca o filtro de status: grava o que estava aberto e recomeca.

        A gravacao vem primeiro porque a troca RECARREGA a lista, e o
        recarregamento passa por `set_translation_text` — que sobrescreve o
        widget e, pior, chama `set_dirty(False)`, que cancela o rascunho ainda
        agendado. Sem ela, o que o revisor digitou desde a ultima pausa de 2,5 s
        nao estava no widget, nem no banco, nem no rascunho (garantia F12,
        ROADMAP 22.1).
        """
        if self._writing_action_blocked():
            return
        self.remember_position()
        self.save_changes()
        self.state.page_index = 0
        self.save_editor_settings()
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)
        else:
            self.clear_current()

    def apply_search(self):
        if self._writing_action_blocked():
            return
        # Antes de tudo: e este o salto que o item 3 existe para desfazer — usar a
        # busca como concordancia descartava a pagina em que se estava. Antes do
        # `save_changes` tambem, pelo motivo que `remember_position` explica.
        self.remember_position()
        self.save_changes()
        self.state.active_search = self.search_text.get().strip()
        self.state.page_index = 0
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)
        else:
            self.clear_current()

    def clear_search(self):
        """Limpa a busca da lista: grava o que estava aberto e recomeca.

        `apply_search` sempre gravou e este, o botao ao lado dela na mesma
        barra, nao gravava — dois gestos vizinhos com desfechos opostos para a
        edicao aberta (garantia F12, ROADMAP 22.1).

        A gravacao fica DEPOIS da saida antecipada: sem busca ativa o clique nao
        troca lista nenhuma, e gravar ali seria um efeito colateral de um botao
        que nao fez nada.
        """
        if self._writing_action_blocked():
            return
        if not self.state.active_search and not self.search_text.get():
            return
        self.remember_position()
        self.save_changes()
        self.search_text.set("")
        self.state.active_search = ""
        self.state.page_index = 0
        self.reload_rows()
        if self.state.rows:
            self.select_index(0)
        else:
            self.clear_current()

    def apply_automatic_rules_for_current_language(self):
        if self._writing_action_blocked():
            return
        self.save_changes()
        previous_id = self.current["id"]

        def concluido(stats):
            # Chega pela thread do Tk quando a operacao termina; `None` quando
            # o usuario cancelou, nao confirmou ou nao havia o que mudar.
            if not stats or stats.get("changed", 0) == 0:
                return
            if not self.win.winfo_exists():
                return

            self.reload_rows()
            if not self.state.rows:
                self.clear_current()
                return

            self.select_index(row_index_for_id(self.state.rows, previous_id, fallback=0))
            self.show_message(f"{stats['changed']} traducao(oes) atualizada(s)")

        # Restrito ao mesmo filtro que a lista mostra: com "Origem: Espanhol"
        # ativo, o usuario esta olhando as traducoes vindas do espanhol, e
        # reescrever tambem as das outras linguas seria uma alteracao em massa
        # que ele nao pediu nem consegue ver na tela. O ARQUIVO entra pela mesma
        # regra (garantia S19): com "cap03.pgn" escolhido, e o capitulo 3 que
        # esta na tela.
        #
        # As VERIFICADAS ficam de fora por padrao, e so entram quando o filtro
        # de status e "Verificadas" — que e o unico momento em que a lista as
        # mostra — e mesmo ai depois de perguntar. Antes desta versao a
        # ferramenta reescrevia toda linha aprovada do par sem dizer nada.
        include_verified = self.ask_to_include_verified()
        if include_verified is None:
            return
        apply_automatic_rules_to_database(
            self.app,
            target_language=self.lang,
            parent=self.win,
            on_finish=concluido,
            source_language=self.selected_source_language(),
            source_file=self.selected_source_file(),
            include_verified=include_verified,
        )

    def ask_to_include_verified(self):
        """`True`/`False` = incluir ou nao as verificadas; `None` = desistiu.

        Pergunta SO quando a lista esta no filtro "Verificadas": fora dele as
        verificadas nem aparecem, e a resposta e "nao" sem pergunta (S19).
        """
        if self.status_segment.get() != "Verificadas":
            return False
        resposta = messagebox.askyesnocancel(
            "Aplicar autom\u00e1ticas",
            (
                "A lista est\u00e1 no filtro \"Verificadas\".\n\n"
                "Incluir as tradu\u00e7\u00f5es J\u00c1 VERIFICADAS nesta aplica\u00e7\u00e3o?\n"
                "Sim = pendentes e verificadas; N\u00e3o = s\u00f3 as pendentes."
            ),
            parent=self.win,
        )
        if resposta is None:
            return None
        return bool(resposta)

    def select_suggestion(self, index):
        old = self.state.selected_suggestion
        if old is not None and 0 <= old < len(self.suggestion_buttons):
            self.suggestion_buttons[old].configure(
                fg_color=SUGGESTION_COLOR,
                text_color=SUGGESTION_TEXT_COLOR,
            )

        self.state.selected_suggestion = index
        if 0 <= index < len(self.suggestion_buttons):
            self.suggestion_buttons[index].configure(
                fg_color=SUGGESTION_SELECTED_COLOR,
                text_color=SELECTED_ROW_TEXT_COLOR,
            )
        self.highlight_selected_suggestion()

    def highlight_selected_suggestion(self):
        """Realca no texto o trecho que a sugestao selecionada vai trocar.

        So "Aplicar todas" tinha previa (F11); "Aplicar selecionada" trocava um
        trecho que o revisor tinha de achar com os olhos (ROADMAP 28.9, item 2).
        E o PRIMEIRO casamento, e so ele, porque e exatamente o que `apply_one`
        troca (`count=1`): pintar todos prometeria uma substituicao que o botao
        nao faz. Aplicada, a sugestao seguinte — ou a mesma, no casamento
        seguinte — e escolhida de novo e o realce acompanha.
        """
        self.trans_text.tag_remove("glossary_selected", "1.0", tk.END)
        index = self.state.selected_suggestion
        if index is None or not (0 <= index < len(self.current_suggestions)):
            return
        orig, _new = self.current_suggestions[index]
        text = self.trans_text.get("1.0", tk.END)
        for start, end in find_glossary_matches(text, orig)[:1]:
            self.trans_text.tag_add(
                "glossary_selected",
                self.text_index_for_offset(start),
                self.text_index_for_offset(end),
            )

    def delete_suggestion_from_glossary(self, orig, new, record=None):
        record = self.suggestion_record(orig, new) if record is None else record
        if record is None:
            self.reload_glossary(show_feedback=False)
            self.show_message("Registro completo indisponível ou ambíguo; abra o editor de glossário.")
            return
        try:
            result = GlossaryCatalog(glossary_catalog_path(), _default_substitutions_path()).delete(record.stable_id, record.revision)
        except GlossaryConflictError:
            self.reload_glossary(show_feedback=False)
            messagebox.showwarning("Conflito de revisão", "A regra mudou em outra janela. Nada foi excluído; sugestões recarregadas.", parent=self.win)
            return
        except Exception as exc:
            messagebox.showerror("Glossário", f"Erro ao excluir a regra:\n{exc}", parent=self.win)
            return
        self.reload_glossary(show_feedback=False)
        self.show_message(result.warning or f'Removido do glossário: "{preview(orig, 30)}"')

    def suggestion_record(self, orig, new):
        snapshot = getattr(self, "suggestion_catalog_snapshot", None)
        if snapshot is None:
            return None
        matches = [entry for entry in snapshot.entries
                   if entry.original_text == orig and entry.replacement_text == new
                   and entry.rule_type in {"suggestion", "automatic"}]
        return matches[0] if len(matches) == 1 else None

    def show_suggestion_context_menu(self, event, orig, new):
        record = self.suggestion_record(orig, new)
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(
            label="Excluir do glossário",
            command=lambda: self.delete_suggestion_from_glossary(orig, new, record),
            state="normal" if record else "disabled",
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def refresh_suggestions(self):
        for child in self.suggestions_frame.winfo_children():
            child.destroy()
        self.suggestion_buttons.clear()
        self.state.selected_suggestion = None

        text = self.trans_text.get("1.0", tk.END)
        self.current_suggestions = find_glossary_suggestions(text, self.glossary)
        self.highlight_glossary_hits()
        self.highlight_spelling()
        self.highlight_selected_suggestion()

        if not self.current_suggestions:
            ctk.CTkLabel(self.suggestions_frame, text="Nenhuma sugestão.").pack(
                anchor="w", padx=6, pady=6
            )
            return

        for index, (orig, new) in enumerate(self.current_suggestions):
            # O numero e o atalho (`Alt+N`, ROADMAP 28.9, item 1): um atalho
            # que so existe no dialogo do "?" e um atalho que ninguem usa (F18).
            # So ate 9 — nao ha `Alt+10`, e um "10." sem tecla mentiria.
            numero = f"{index + 1}. " if index < ALT_SUGGESTION_KEYS else ""
            btn = ctk.CTkButton(
                self.suggestions_frame,
                text=f'{numero}"{preview(orig, 45)}" -> "{preview(new, 45)}"',
                anchor="w",
                fg_color=SUGGESTION_COLOR,
                text_color=SUGGESTION_TEXT_COLOR,
                hover_color=ROW_HOVER_COLOR,
                font=self.suggestion_font,
                command=lambda i=index: self.select_suggestion(i),
            )
            btn.pack(fill=tk.X, padx=2, pady=2)
            btn.bind(
                "<Button-3>",
                lambda event, o=orig, n=new: self.show_suggestion_context_menu(event, o, n),
            )
            # Aplicar uma sugestao custava dois cliques com deslocamento — marcar
            # na lista e ir ate "Aplicar selecionada", no canto oposto do painel
            # (ROADMAP 22.11). O clique simples continua so selecionando: quem
            # quer ler a regra antes de aplicar nao pode ser obrigado a aplicar
            # para le-la.
            btn.bind(
                "<Double-Button-1>",
                lambda _event, i=index: self.apply_suggestion_at(i),
            )
            self.suggestion_buttons.append(btn)

    def apply_suggestion_at(self, index):
        """Seleciona a sugestao e a aplica — o duplo clique (ROADMAP 22.11)."""
        self.select_suggestion(index)
        self.apply_one()
        return "break"

    def apply_suggestion_number(self, number):
        """`Alt+N` aplica a sugestao N do painel, sem mouse (ROADMAP 28.9, item 1).

        O duplo clique ja era um gesto, mas exigia a mao no mouse no meio da
        digitacao. Sem a sugestao N a tecla diz isso em vez de nao fazer nada —
        pela regra de T5: um gesto que acontece e nao responde parece travamento.
        """
        index = number - 1
        if not (0 <= index < len(self.current_suggestions)):
            self.show_message(f"Não há sugestão {number}")
            return "break"
        return self.apply_suggestion_at(index)

    def toggle_current_row_selection(self, _event=None):
        """`Ctrl+M` marca (ou desmarca) a linha ABERTA para o lote (28.9, item 3).

        A caixa da lista continua sendo o gesto de mouse; este e o de teclado,
        para quem esta na traducao e decide que esta linha vai junto com as
        outras para "Verificar"/"Exportar". Pelo id, como `toggle_row_selection`,
        e a caixa da lista e sincronizada — as duas sao a mesma marca.
        """
        row_id = self.current["id"]
        if not row_id:
            self.show_message("Selecione uma tradução")
            return "break"
        if row_id in self.state.selected_ids:
            self.state.selected_ids.discard(row_id)
            self.show_message("Linha desmarcada")
        else:
            self.state.selected_ids.add(row_id)
            self.show_message("Linha marcada para o lote")
        self.sync_row_checkboxes()
        self.update_selection_controls()
        return "break"

    def apply_glossary_pair_with_cursor(self, text, orig, new, count=0):
        matches = find_glossary_matches(text, orig)
        if count > 0:
            matches = matches[:count]
        if not matches:
            return text, None

        parts = []
        last = 0
        cursor_offset = 0
        insert_offset = None
        for start, end in matches:
            before = text[last:start]
            parts.append(before)
            cursor_offset += len(before)
            replacement = case_adjusted_replacement(text[start:end], new)
            parts.append(replacement)
            cursor_offset += len(replacement)
            insert_offset = cursor_offset
            last = end
        parts.append(text[last:])
        return "".join(parts), insert_offset

    def apply_suggestions_with_cursor(self, text, suggestions):
        insert_offset = None
        for orig, new in suggestions:
            text, pair_offset = self.apply_glossary_pair_with_cursor(text, orig, new)
            if pair_offset is not None:
                insert_offset = pair_offset
        return text, insert_offset

    def apply_one(self):
        index = self.state.selected_suggestion
        if index is None or not (0 <= index < len(self.current_suggestions)):
            return

        orig, new = self.current_suggestions[index]
        text = self.draft_text()
        updated_text, insert_offset = self.apply_glossary_pair_with_cursor(
            text,
            orig,
            new,
            count=1,
        )
        if insert_offset is None:
            self.show_message("Sugestão não encontrada no texto")
            return
        self.set_translation_text(
            updated_text,
            mark_dirty=True,
            insert_offset=insert_offset,
            focus_editor=True,
            keep_undo=True,
        )

    def apply_all(self):
        text = self.draft_text()
        preview_text, preview_offset = self.apply_suggestions_with_cursor(
            text,
            self.current_suggestions,
        )
        if preview_text == text:
            self.show_message("Nenhuma alteração sugerida")
            return

        pop = ctk.CTkToplevel(self.win)
        pop.title("Pré-visualizar substituições")
        pop.geometry("980x560")
        bring_window_to_front(pop, self.win, maximize=True)

        ctk.CTkLabel(pop, text="Antes").grid(row=0, column=0, sticky="w", padx=10, pady=(10, 2))
        ctk.CTkLabel(pop, text="Depois").grid(row=0, column=1, sticky="w", padx=10, pady=(10, 2))

        before_text = ctk.CTkTextbox(pop, wrap=tk.WORD)
        after_text = ctk.CTkTextbox(pop, wrap=tk.WORD)
        before_text.grid(row=1, column=0, sticky="nsew", padx=(10, 5), pady=(0, 10))
        after_text.grid(row=1, column=1, sticky="nsew", padx=(5, 10), pady=(0, 10))
        before_text.insert("1.0", text)
        after_text.insert("1.0", preview_text)

        # As faixas trocadas, pintadas (ROADMAP 19, item 5). Sem isto, conferir 80
        # substituicoes era comparar dois blocos de texto a olho nu — que e o mesmo
        # que nao conferir. As cores sao as duas que a janela ja usa para "mudou":
        # a de remocao no lado de antes, a de acerto no lado de depois.
        faixas_antes, faixas_depois = diff_spans(text, preview_text)
        for caixa, faixas, cor in (
            (before_text, faixas_antes, self.diff_removed_bg),
            (after_text, faixas_depois, self.diff_added_bg),
        ):
            caixa.tag_config("diff", background=cor)
            for inicio, fim in faixas:
                caixa.tag_add(
                    "diff",
                    f"1.0+{inicio}c",
                    f"1.0+{fim}c",
                )
        # DEPOIS de pintar: um `CTkTextbox` desabilitado nao aceita `tag_add`.
        before_text.configure(state="disabled")
        after_text.configure(state="disabled")

        actions = ctk.CTkFrame(pop, fg_color="transparent")
        actions.grid(row=2, column=0, columnspan=2, sticky="e", padx=10, pady=(0, 10))
        ctk.CTkLabel(
            actions,
            text=f"{len(faixas_depois)} trecho(s) alterado(s)",
            text_color=MUTED_TEXT_COLOR,
        ).pack(side=tk.LEFT, padx=(0, 12))

        def confirm():
            self.set_translation_text(
                preview_text,
                mark_dirty=True,
                insert_offset=preview_offset,
                focus_editor=True,
                keep_undo=True,
            )
            pop.destroy()

        ctk.CTkButton(actions, text="Cancelar", width=100, command=pop.destroy).pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        ctk.CTkButton(actions, text="Aplicar", width=100, command=confirm).pack(side=tk.RIGHT)

        pop.columnconfigure(0, weight=1)
        pop.columnconfigure(1, weight=1)
        pop.rowconfigure(1, weight=1)

    def scoped_languages(self):
        """O par que decide quais regras do glossario existem nesta janela.

        O destino e o da janela; a origem sai do filtro, e `None` ali significa
        "Todos" — que para o escopo (garantia S11) e o mesmo que nao declarar:
        uma regra que exige `en>pt` nao pode ser aplicada a uma lista que mistura
        origens, porque ela nao vale para todas as linhas dela.
        """
        return self.selected_source_language() or "", self.lang

    def load_scoped_automatic_glossary(self):
        origem, destino = self.scoped_languages()
        return load_automatic_substitutions(
            source_language=origem, target_language=destino
        )

    def load_scoped_interactive_glossary(self):
        origem, destino = self.scoped_languages()
        rules = load_interactive_substitutions(source_language=origem, target_language=destino)
        # The legacy adapter may import an external edit into the catalog.
        # Capture the catalog after that import so protection sees the same rules.
        try:
            self.suggestion_catalog_snapshot = (
                GlossaryCatalog(glossary_catalog_path()).list_entries()
                if os.path.exists(glossary_catalog_path()) else None
            )
        except (OSError, sqlite3.Error):
            self.suggestion_catalog_snapshot = None
        self._writing_legacy_terms = load_glossary_entry_details() if self.suggestion_catalog_snapshot is None else ()
        return rules

    def reload_glossary(self, show_feedback=True):
        self.glossary = self.load_scoped_interactive_glossary()
        self.automatic_glossary = self.load_scoped_automatic_glossary()
        # A lista do app fica SEM escopo de proposito: ela e o glossario inteiro,
        # e quem a le e a contagem do "Zerar Glossario" — que precisa dizer
        # quantas regras existem, e nao quantas valem para o par desta janela.
        self.app.glossary_substitutions = load_interactive_substitutions()
        self.refresh_suggestions()
        if show_feedback:
            self.show_message(f"Glossário atualizado: {len(self.glossary)} entradas")

    def on_glossary_editor_change(self, updated_entries):
        if not self.win.winfo_exists():
            self.unregister_glossary_callback()
            return
        # `updated_entries` vem do editor de glossario e nao tem escopo aplicado:
        # ele edita o arquivo inteiro. O que esta janela oferece e o recorte do
        # par dela, entao a lista dela e recarregada com filtro.
        #
        # `versioned_rules` e nao `list`: esta lista e a que a PROXIMA janela do
        # editor adota como glossario inicial, e sem a marca de versao a ordenacao
        # dela volta a custar a chave por conteudo em cada tecla (ROADMAP 20.6).
        self.app.glossary_substitutions = versioned_rules(updated_entries)
        self.glossary = self.load_scoped_interactive_glossary()
        self.automatic_glossary = self.load_scoped_automatic_glossary()
        self.refresh_suggestions()
        self.show_message(f"Glossário atualizado: {len(self.glossary)} entradas")

    def selected_translation_text(self):
        try:
            return self.trans_text.get(tk.SEL_FIRST, tk.SEL_LAST).strip()
        except tk.TclError:
            return ""

    def open_integrated_glossary_editor(self):
        selection = self.selected_translation_text()
        if selection:
            open_glossary_editor(self.app, initial_original=selection)
            self.show_message("Selecao enviada ao editor de glossario")
        else:
            open_glossary_editor(self.app)
            self.show_message("Selecione um trecho para pre-preencher o glossario")

    def unregister_glossary_callback(self):
        callbacks = getattr(self.app, "glossary_change_callbacks", [])
        if self.on_glossary_editor_change in callbacks:
            callbacks.remove(self.on_glossary_editor_change)


    def add_gloss_popup(self):
        sel_text = self.selected_translation_text()
        default_scope = glossary_default_scope()
        catalog = GlossaryCatalog(glossary_catalog_path(), _default_substitutions_path())
        try:
            if not os.path.exists(catalog.db_path):
                initialize_catalog_glossary()
            snapshot = catalog.list_entries()
        except Exception as exc:
            messagebox.showerror("Adicionar ao glossário", f"Erro ao carregar catálogo:\n{exc}", parent=self.win)
            return

        pop = ctk.CTkToplevel(self.win)
        pop.title("Adicionar ao glossário")
        pop.geometry("380x255")
        # `maximize=False`: sao tres campos e um botao. Maximizado, o formulario
        # ficava num canto de uma janela do tamanho da tela, cobrindo o editor —
        # e o texto que o usuario acabou de selecionar para copiar dali.
        bring_window_to_front(pop, self.win, maximize=False)

        ctk.CTkLabel(pop, text="Texto original:").pack(anchor="w", padx=12, pady=(12, 2))
        original_entry = ctk.CTkEntry(pop, width=350)
        original_entry.pack(padx=12, fill=tk.X)
        original_entry.insert(0, sel_text)

        ctk.CTkLabel(pop, text="Substituir por:").pack(anchor="w", padx=12, pady=(10, 2))
        replacement_entry = ctk.CTkEntry(pop, width=350)
        replacement_entry.pack(padx=12, fill=tk.X)

        ctk.CTkLabel(pop, text="Tipo:").pack(anchor="w", padx=12, pady=(10, 2))
        type_var = tk.StringVar(master=pop, value="Sugestão")
        ctk.CTkSegmentedButton(
            pop,
            values=["Sugestão", "Automático", "Limpeza"],
            variable=type_var,
        ).pack(padx=12, fill=tk.X)

        _type_map = {"Sugestão": "suggestion", "Automático": "automatic", "Limpeza": "cleanup"}

        def confirm():
            """Grava a regra, e nao fecha a janela sem dizer o que aconteceu.

            Antes, os tres desfechos — gravou, campo vazio, gravacao falhou —
            terminavam na MESMA coisa: a janela fechada. Sem regra nenhuma no
            glossario e sem uma palavra na tela, o usuario tinha todo motivo para
            achar que gravou.
            """
            nonlocal snapshot
            orig = original_entry.get().strip()
            new = replacement_entry.get().strip()
            rule_type = _type_map.get(type_var.get(), "suggestion")

            if not orig:
                messagebox.showwarning(
                    "Adicionar ao glossário",
                    "Informe o texto original da regra.",
                    parent=pop,
                )
                return
            if not new and rule_type != "cleanup":
                messagebox.showwarning(
                    "Adicionar ao glossário",
                    "Informe a substituição.\n\n"
                    "Só as regras de limpeza podem ter substituição vazia — elas "
                    "existem justamente para remover o trecho.",
                    parent=pop,
                )
                return

            try:
                result = catalog.add(
                    GlossaryEntryDraft(orig, new, rule_type, scope=default_scope),
                    snapshot.catalog_revision,
                )
            except GlossaryConflictError:
                snapshot = catalog.list_entries()
                self.reload_glossary(show_feedback=False)
                messagebox.showwarning("Conflito de revisão", "O catálogo mudou. Nada foi adicionado. Revise a regra e salve novamente.", parent=pop)
                return
            except GlossaryDuplicateError:
                messagebox.showinfo("Adicionar ao glossário", "Esta regra já existe neste tipo e escopo.", parent=pop)
                return
            except Exception:
                messagebox.showerror(
                    "Adicionar ao glossário",
                    "Não foi possível gravar a regra no glossário.\n\n"
                    "Nada foi adicionado.",
                    parent=pop,
                )
                return

            self.reload_glossary(show_feedback=False)
            self.show_message(result.warning or "Entrada adicionada ao glossário")
            pop.destroy()

        ctk.CTkButton(pop, text="Adicionar", command=confirm).pack(pady=14)

    def focus_search(self, _event=None):
        """`Ctrl+L`: busca da LISTA (ROADMAP 19, item 2).

        Era o que `Ctrl+F` fazia. A troca nao e questao de gosto: `Ctrl+F` e o
        gesto universal de "procurar no que estou lendo", e quem revisa um
        comentario longo de livro o aperta para achar uma palavra NO TEXTO. Caindo
        no campo da lista, ele fazia a coisa mais destrutiva possivel — a busca da
        lista TROCA a pagina, e o revisor perdia o lugar em que estava.
        """
        if self._writing_action_blocked():
            return "break"
        self.search_entry.focus_set()
        self.search_entry.select_range(0, tk.END)
        return "break"

    def open_command_palette(self, event=None):
        from .command_palette import open_review_command_palette
        return open_review_command_palette(self, event)

    def set_review_session_goal(self):
        goal = simpledialog.askinteger(
            "Meta de revisão", "Itens a verificar individualmente nesta janela:",
            parent=self.win, minvalue=1, maxvalue=10000,
            initialvalue=self.review_session.goal or 20,
        )
        if goal is not None:
            self.review_session.set_goal(goal)
            self.show_message(self.review_session.summary())

    def show_review_session(self):
        messagebox.showinfo("Sessão de revisão", self.review_session.summary(), parent=self.win)

    def copy_review_session(self):
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(self.review_session.summary())
        except tk.TclError:
            self.show_message("Não foi possível copiar o progresso da sessão")
            return
        self.show_message("Progresso da sessão copiado")

    def reset_review_session(self):
        if self.review_session.goal is None:
            self.show_message("Nenhuma meta de revisão definida nesta janela")
            return
        if messagebox.askyesno("Reiniciar sessão", "Apagar a meta e a contagem desta janela?", parent=self.win):
            self.review_session.reset()
            self.show_message("Sessão de revisão reiniciada")

    def focus_editor_find(self, _event=None):
        """`Ctrl+F`: busca dentro da traducao aberta."""
        self.editor_find_entry.focus_set()
        self.editor_find_entry.select_range(0, tk.END)
        return "break"

    def go_back_shortcut(self, _event=None):
        self.go_back()
        return "break"

    def save_shortcut(self, _event=None):
        self.save_with_optional_advance()
        return "break"

    def save_with_optional_advance(self):
        if not self.current["id"]:
            return
        if not self.save_and_advance_var.get():
            self.save_changes(False)
            return
        current_id, index = self.current["id"], self.get_index()
        self.save_changes(False)
        next_index = self.index_after_save(current_id, index, 1)
        if next_index is None:
            return
        if 0 <= next_index < len(self.state.rows):
            self.select_index(next_index)
        elif next_index >= len(self.state.rows) and self.state.page_index + 1 < self.page_count():
            self.state.page_index += 1
            self.reload_rows()
            if self.state.rows:
                self.select_index(0)
        else:
            self.show_message("Fim da lista")

    def verify_shortcut(self, _event=None):
        self.save_changes(False, mark_verified=True)
        return "break"

    def mark_and_next_shortcut(self, _event=None):
        self.mark_and_next()
        return "break"

    def on_note_edited(self):
        """Nota diferente da carregada e sujeira — e o rodape passa a dize-lo.

        `autosave_draft=False` porque o rascunho e do TEXTO da traducao: agendar
        uma gravacao dele porque alguem digitou na nota gravaria o mesmo texto de
        sempre num arquivo de rascunho, a cada tecla.

        A comparacao e com `current["reviewer_note"]`, que `load_item` acerta
        ANTES de povoar o campo — e o que impede a propria carga da linha de
        marcar a janela como suja.
        """
        if self.state.loading or not self.current["id"]:
            return
        mudou = self.reviewer_note_text.get().strip() != (
            self.current.get("reviewer_note") or ""
        ).strip()
        if mudou and not self.state.dirty:
            self.set_dirty(True, autosave_draft=False)

    def save_note_shortcut(self, _event=None):
        self.save_changes(False)
        return "break"

    def zoom_with_wheel(self, event):
        """Ctrl+roda muda o tamanho da fonte dos dois textos (ROADMAP 22.11).

        O sinal de `event.delta` e o que diz a direcao; o valor absoluto (120 por
        entalhe no Windows) nao entra na conta, porque um entalhe da roda tem de
        valer um ponto — o mesmo que um clique em "A+". Multiplicar pelos 120
        levaria a fonte de 12 a 24 pt num giro.
        """
        self.adjust_font(1 if getattr(event, "delta", 0) > 0 else -1)
        return "break"

    def previous_shortcut(self, _event=None):
        self.navigate(-1)
        return "break"

    def next_shortcut(self, _event=None):
        self.navigate(1)
        return "break"

    def next_quality_warning_shortcut(self, _event=None):
        if self.writing_panel.active_issue:
            self.writing_panel.navigate(1)
        else:
            self.go_to_next_quality_warning()
        return "break"

    def previous_writing_shortcut(self, _event=None):
        self.writing_panel.navigate(-1)
        return "break"

    def close_editor(self):
        if self._writing_busy:
            self.show_message("Aguarde a operação de revisão terminar antes de fechar.")
            return
        self.save_changes()
        self.save_editor_settings()
        self.unregister_glossary_callback()
        # O rastreador guarda os callbacks numa lista de CLASSE: sem tirar o
        # desta janela, cada abrir-e-fechar deixaria mais um la, e todos seriam
        # chamados na proxima troca de tema (garantia F18).
        try:
            ctk.AppearanceModeTracker.remove(self.apply_theme_colors)
        except Exception:  # pragma: no cover - versao sem o registrador
            pass
        self.win.destroy()


def open_translation_editor(app, source_file=None, status_filter=None, target_language=None, source_language=None):
    """Abre a janela de edicao de traducoes.

    Continua sendo uma funcao porque e assim que o resto do programa chama, e
    porque quem abre a janela nao tem o que fazer com a instancia. Os tres
    opcionais sao a porta de entrada do dia (ROADMAP 28.10): o arquivo que
    acabou de ser traduzido, "Pendentes", e o destino daquela execucao.
    """
    return TranslationEditor(
        app,
        source_file=source_file,
        status_filter=status_filter,
        target_language=target_language,
        source_language=source_language,
    )
