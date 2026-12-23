"""Driver do PGN Tradutor Pro: sobe o app de verdade e deixa mexer nele.

O app e Tkinter/CustomTkinter, entao nao ha Playwright nem DevTools: o jeito de
dirigi-lo e carrega-lo NO PROPRIO PROCESSO e bombear o laco de eventos a mao
(`pump`), em vez de entregar o controle ao `mainloop()`.

A excecao e esperar a traducao: ela roda em outra thread, e o Tk so aceita
chamadas de outra thread com a main thread DENTRO do `mainloop()`. Por isso
`wait_translation` entra nele e sai por `quit()` — ver o metodo.

Uso como biblioteca:

    from driver import Driver
    with Driver() as d:
        editor = d.open_translation_editor()
        editor.select_index(0)
        d.pump()
        d.shot("editor.png", editor.win)

Uso como smoke test (abre tudo, captura, sai):

    python .claude/skills/run-tradutor-pgn/driver.py

Por padrao roda em SANDBOX: a pasta de dados e apontada para um diretorio
temporario, e o app cria banco, glossario, settings, backups e logs la dentro.
Isso nao e preciosismo — na abertura o programa roda a retencao de `backups/`
(garantia S8), entao dirigi-lo sobre o diretorio real APAGA backups do usuario.
Use `Driver(sandbox=False)` so quando o alvo for exatamente o dado real.
"""

import argparse
import contextlib
import os
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
from unittest import mock

PROJETO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CAPTURAS = os.path.join(PROJETO, ".claude", "skills", "run-tradutor-pgn", "capturas")


class _SemDialogos:
    """Todo `messagebox` responde sem abrir nada.

    Sem isto qualquer erro inesperado abre um dialogo modal de verdade e o
    driver trava para sempre — o app chama `showerror` de dentro de um
    `except Exception`, e ninguem vai clicar em OK.
    """

    showinfo = staticmethod(lambda *a, **k: None)
    showwarning = staticmethod(lambda *a, **k: None)
    showerror = staticmethod(lambda *a, **k: None)
    askyesno = staticmethod(lambda *a, **k: True)
    askokcancel = staticmethod(lambda *a, **k: True)
    askyesnocancel = staticmethod(lambda *a, **k: True)


class _SemSeletorDeArquivo:
    """Todo seletor de arquivo responde "cancelado" (tambem sao modais)."""

    asksaveasfilename = staticmethod(lambda **k: "")
    askopenfilename = staticmethod(lambda **k: "")
    askdirectory = staticmethod(lambda **k: "")


@contextlib.contextmanager
def _dados_em(pasta):
    """Faz o app inteiro ler e gravar em `pasta`, e desfaz ao sair.

    As duas portas sao trocadas: `PGN_TRADUTOR_DATA` decide a pasta de dados e
    VENCE `sys.argv[0]`, entao mudar so o `argv` deixaria o sandbox escapar para
    os dados reais de quem tem a variavel definida; e o `argv` decide a pasta do
    programa, onde a primeira execucao procura dados antigos para migrar.
    """
    if PROJETO not in sys.path:
        sys.path.insert(0, PROJETO)
    from tradutor_pgn.app_paths import DATA_DIR_ENV

    programa = os.path.join(pasta, "PGN_Tradutor_Pro.py")
    with (
        mock.patch.dict(os.environ, {DATA_DIR_ENV: pasta}),
        mock.patch.object(sys, "argv", [programa, *sys.argv[1:]]),
    ):
        yield


def _traducao_falsa(texto, *_a, **_k):
    """Traducao determinista, que preserva o separador de lote.

    Sem ele o worker cai no caminho individual e voce mede outra coisa
    (garantia B2).
    """
    return " ||| ".join(f"[{p.strip()}]" for p in texto.split(" ||| "))


def _pgn_gerado(app):
    """O primeiro PGN que a ultima traducao gerou, ou `None`.

    Quem diz onde ele esta e o proprio worker: a pasta de saida ja mudou uma vez
    (`Minhas Traducoes/<nome>-BR/`), e adivinha-la aqui quebrou o driver calado.
    """
    return next(iter((app.last_run or {}).get("generated", ())), None)


class Driver:
    def __init__(self, sandbox=True, silenciar_dialogos=True):
        self.sandbox = sandbox
        self.silenciar = silenciar_dialogos
        self.dir_dados = None
        self.root = None
        self.app = None
        # Cada passo do `start` registra aqui como se desfaz; o `stop` roda tudo
        # na ordem inversa.
        self._desfazer = contextlib.ExitStack()

    # ---------------------------------------------------------- ciclo de vida

    def start(self):
        try:
            self._abre()
        except BaseException:
            self.stop()
            raise
        return self

    def stop(self):
        self._desfazer.close()

    def _abre(self):
        self.dir_dados = self._cria_sandbox() if self.sandbox else PROJETO
        self._desfazer.enter_context(_dados_em(self.dir_dados))

        import customtkinter as ctk

        from tradutor_pgn import (
            app,
            app_actions,
            edit_window,
            glossary_editor,
            translation_worker,
        )

        self.ctk = ctk
        self.app_actions = app_actions
        self.edit_window = edit_window
        self.glossary_editor = glossary_editor
        self.translation_worker = translation_worker

        if self.silenciar:
            self._silencia_dialogos()

        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        self.root = ctk.CTk()
        self._desfazer.callback(self._destroi_janela)
        self.app = app.PGNTranslatorApp(self.root)
        # `bring_window_to_front` agenda `after(50)` e `after(200)`: antes disso
        # a janela ainda nao tem posicao e a captura sai preta ou torta.
        self.pump(1.5)

    def _cria_sandbox(self):
        pasta = tempfile.mkdtemp(prefix="pgn-driver-")
        # No Windows um arquivo SQLite aberto nao pode ser apagado; se o app
        # deixou conexao viva, apagar falha. Nao e motivo para erro.
        self._desfazer.callback(shutil.rmtree, pasta, ignore_errors=True)
        # O programa vem com um glossario; sem o arquivo a abertura acusa erro.
        with open(os.path.join(pasta, "Substituicoes.txt"), "w", encoding="utf-8") as f:
            f.write("substituicoes = []\n")
        return pasta

    def _silencia_dialogos(self):
        """Troca `messagebox` e `filedialog` em TODO modulo do app que os use.

        Varre os modulos em vez de lista-los: uma lista esquece o modulo novo, e
        um so esquecido trava o driver num dialogo modal.
        """
        falsos = {"messagebox": _SemDialogos, "filedialog": _SemSeletorDeArquivo}
        modulos = [m for nome, m in sys.modules.items() if nome.startswith("tradutor_pgn.")]
        for modulo in modulos:
            for atributo in falsos.keys() & vars(modulo).keys():
                self._troca(modulo, atributo, falsos[atributo])
        # A janela que pergunta o motor tambem e modal: responde o lembrado, como
        # quem so aperta Enter.
        self._troca(
            self.app_actions,
            "ask_translation_provider",
            lambda _app, _configurados, _modelos, lembrado: lembrado,
        )
        # `tk_popup` e modal: chamado de verdade, espera um clique humano.
        self._troca(tk.Menu, "tk_popup", lambda *_a: None)

    def _troca(self, alvo, atributo, valor):
        self._desfazer.enter_context(mock.patch.object(alvo, atributo, valor))

    def _destroi_janela(self):
        # Cancelar os `after` pendentes antes de destruir, senao o Tk imprime
        # "invalid command name" no meio da saida. Quem dirige pode ja ter
        # fechado a janela; ai nao ha o que desfazer.
        with contextlib.suppress(tk.TclError):
            for after_id in self.root.tk.eval("after info").split():
                self.root.tk.call("after", "cancel", after_id)
            self.root.destroy()
        self.root = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *_exc):
        self.stop()

    # --------------------------------------------------------------- controle

    def pump(self, segundos=0.8):
        """Roda o laco de eventos do Tk por um tempo. Substitui o `mainloop`."""
        fim = time.time() + segundos
        while time.time() < fim:
            if self.root is None:
                return
            self.root.update()
            time.sleep(0.02)

    def seed(self, traducoes=(), glossario_entradas=(), idioma="pt"):
        """Poe traducoes no banco e ACRESCENTA regras ao glossario do sandbox."""
        if not self.sandbox:
            raise RuntimeError("seed so escreve no sandbox: aqui os dados sao os do usuario")
        self._semeia_traducoes(traducoes, idioma)
        self._semeia_glossario(glossario_entradas)

    def _semeia_traducoes(self, traducoes, idioma):
        from tradutor_pgn.database import initialize_database, save_translation

        with contextlib.closing(initialize_database(self.app.output_db)) as conn, conn:
            for original, traduzido in traducoes:
                save_translation(conn.cursor(), original, traduzido, idioma)

    def _semeia_glossario(self, entradas):
        from tradutor_pgn import glossario
        from tradutor_pgn.app_paths import glossary_catalog_path
        from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft

        catalogo = GlossaryCatalog(
            glossary_catalog_path(), os.path.join(self.dir_dados, "Substituicoes.txt")
        )
        for original, troca, tipo in entradas:
            revisao = catalogo.list_entries().catalog_revision
            catalogo.add(GlossaryEntryDraft(original, troca, tipo), revisao)
        self.app.glossary_substitutions = glossario.load_interactive_substitutions()

    def open_translation_editor(self):
        """Devolve a instancia de `TranslationEditor` — da para chamar metodos."""
        editor = self.edit_window.open_translation_editor(self.app)
        self.pump(1.2)
        return editor

    def open_glossary_editor(self, **kwargs):
        """Devolve a instancia de `GlossaryEditor` — da para chamar metodos.

        Ate o item 3.5 do ROADMAP isto devolvia so o `Toplevel`, porque
        `open_glossary_editor` era uma funcao com tudo em closures. As duas
        janelas se dirigem do mesmo jeito agora.

        Os helpers de arvore (`button`, `button_containing`, `label_starting`)
        continuam existindo e recebem `editor.win`: para conferir o que esta na
        TELA eles seguem sendo o caminho certo — um metodo diz o que o programa
        acha, um widget diz o que o usuario ve.
        """
        editor = self.glossary_editor.open_glossary_editor(self.app, **kwargs)
        self.pump(1.2)
        return editor

    # ------------------------------------------- janela principal: a traducao

    def fake_network(self, funcao=None):
        """Troca a camada de rede do worker. Chame ANTES de iniciar a traducao.

        Sem isso, clicar em "Iniciar Traducao" faz requisicoes de verdade.
        """
        self._troca(self.translation_worker, "translate_text", funcao or _traducao_falsa)

    def pgn_gerado(self):
        """O PGN que a ultima traducao gerou, ou `None`."""
        return _pgn_gerado(self.app)

    def escreve_pgn(self, nome, conteudo):
        """Cria um PGN dentro do sandbox e devolve o caminho."""
        caminho = os.path.join(self.dir_dados, nome)
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(conteudo)
        return caminho

    def start_translation(self, caminho):
        """Preenche o caminho e clica em "Iniciar Traducao", como um usuario.

        Diferente de `run_worker`: aqui passa por `app_actions.start_translation`
        — arquivo de log, estado dos botoes, `cancel_flag`/`pause_flag` e a
        thread. O worker roda em OUTRA thread; use `wait_translation`.
        """
        self.app.source_path.set(caminho)
        self.pump(0.3)
        self.app.start_button.invoke()
        self.pump(0.3)

    def wait_translation(self, timeout=120):
        """Espera a traducao terminar. `True` se terminou a tempo.

        **Aqui e `mainloop()`, e nao `pump()`** — e a unica parte do driver onde
        isso vale, por um motivo que so aparece com thread no meio.

        O worker roda em outra thread e agenda tudo por `root.after` (garantia
        C1). O Tk so aceita chamadas de outra thread enquanto a main thread esta
        DENTRO do `mainloop()`; bombeando com `update()` num laco ela nao esta, e
        o worker morre com `RuntimeError: main thread is not in main loop` — o
        que na tela aparece como `[ERRO GERAL]` e nenhum PGN gerado.

        O padrao correto e entrar no `mainloop()` e sair dele por `quit()` a
        partir de um `after` periodico. `quit()` encerra o laco sem destruir os
        widgets, entao a janela continua utilizavel depois.
        """
        estado = {"terminou": False}
        limite = time.time() + timeout

        def checa():
            if not self.app.is_processing:
                estado["terminou"] = True
                self.root.quit()
                return
            if time.time() > limite:
                self.root.quit()
                return
            self.root.after(100, checa)

        self.root.after(100, checa)
        self.root.mainloop()
        self.pump(0.5)          # deixa os `after` finais rodarem
        return estado["terminou"]

    def log(self):
        """O texto do log da janela principal."""
        return self.app.log_text.get("1.0", tk.END).strip()

    # ------------------------------------------------- achar widget sem handle

    @staticmethod
    def walk(widget):
        yield widget
        for filho in widget.winfo_children():
            yield from Driver.walk(filho)

    def widgets(self, raiz, kind):
        return [w for w in self.walk(raiz) if isinstance(w, kind)]

    def _texto(self, w):
        try:
            return w.cget("text") or ""
        except tk.TclError:
            return ""

    def button(self, raiz, rotulo):
        """Botao cujo rotulo e exatamente `rotulo`."""
        for w in self.widgets(raiz, self.ctk.CTkButton):
            if self._texto(w).strip() == rotulo:
                return w
        raise LookupError(
            f"botao {rotulo!r} nao encontrado; ha: "
            f"{sorted({self._texto(w).strip() for w in self.widgets(raiz, self.ctk.CTkButton)})}"
        )

    def button_containing(self, raiz, trecho):
        """Botao cujo rotulo CONTEM `trecho`.

        As linhas das listas tem rotulo de tres linhas
        (`AVISO  #1  -  Sugestao\\nDe: rook\\nPara: torre`), entao selecionar uma
        entrada e achar o botao por um pedaco do texto e invocar.
        """
        for w in self.widgets(raiz, self.ctk.CTkButton):
            if trecho in self._texto(w):
                return w
        raise LookupError(f"nenhum botao contem {trecho!r}")

    def label_starting(self, raiz, prefixo, so_visiveis=True):
        """Textos dos rotulos que comecam com `prefixo`.

        `so_visiveis` importa: o aviso de conflito existe sempre como widget e
        sai do grid quando nao ha conflito. Ler o texto sem checar
        `winfo_ismapped()` acha aviso que nao esta na tela.
        """
        achados = []
        for w in self.widgets(raiz, self.ctk.CTkLabel):
            texto = self._texto(w)
            if texto.startswith(prefixo) and (not so_visiveis or w.winfo_ismapped()):
                achados.append(texto)
        return achados

    def key(self, widget, atalho):
        """Dispara um atalho DE VERDADE no widget.

        `focus_set` primeiro nao e supersticao: sem um widget com foco o Tk
        simplesmente NAO entrega alguns eventos sinteticos (`<Control-f>` e um
        deles, enquanto `<Control-s>` chega).
        """
        widget.focus_set()
        self.pump(0.3)
        widget.event_generate(atalho)
        self.pump(0.5)

    def shot(self, nome, alvo=None):
        """Captura um widget (ou a janela toda) num PNG.

        Quem e fotografada e a JANELA, e nao a tela: sai certa com outro programa
        por cima e tambem numa area de trabalho oculta
        (`ferramentas/rodar_oculto.py`). Uma janela `withdraw()`n nao sai.
        """
        from PIL import ImageGrab

        alvo = alvo if alvo is not None else self.root
        alvo.update_idletasks()
        self.pump(0.3)
        janela = alvo.winfo_toplevel()
        # A imagem e a da area do cliente, que comeca no `rootx`/`rooty` da janela.
        x = alvo.winfo_rootx() - janela.winfo_rootx()
        y = alvo.winfo_rooty() - janela.winfo_rooty()
        w, h = alvo.winfo_width(), alvo.winfo_height()
        os.makedirs(CAPTURAS, exist_ok=True)
        caminho = os.path.join(CAPTURAS, nome)
        imagem = ImageGrab.grab(window=janela.winfo_id())
        imagem.crop((x, y, x + w, y + h)).save(caminho)
        print(f"  captura {caminho} ({w}x{h})")
        return caminho


# ===========================================================================
# Worker de traducao — invocacao direta, sem abrir janela nenhuma
# ===========================================================================


class _RaizImediata:
    """`root.after(ms, cb)` executando na hora.

    O worker roda numa thread e agenda toda atualizacao de interface pela fila
    do Tk (garantia C1). Sem janela, executar na hora e o equivalente honesto —
    e e o que expoe os dialogos do fim da execucao, que precisam ser silenciados.
    """

    def after(self, _ms, callback=None, *a):
        if callback is not None:
            callback(*a)


class _ProgressoMudo:
    def set(self, _valor):
        pass


class HeadlessApp:
    """O minimo que `run_translation` exige; nenhum atributo e widget."""

    def __init__(self, output_db, verboso=True):
        self.output_db = output_db
        self.translation_cache = {}
        self.pause_flag = threading.Event()
        self.cancel_flag = threading.Event()
        self.is_processing = True
        self.last_run = None
        self.root = _RaizImediata()
        self.progress = _ProgressoMudo()
        self.logs = []
        self.verboso = verboso

    def log_message(self, mensagem):
        self.logs.append(mensagem)
        if self.verboso:
            print(f"    [worker] {mensagem}")

    def _reset_buttons(self):
        pass


def run_worker(pgn, idioma="pt", traduzir=None, online=False, verboso=True,
               idioma_origem=""):
    """Roda o worker de traducao de verdade sobre um PGN, sem abrir janela.

    `pgn` e o conteudo do arquivo. Devolve
    `(app, caminho_do_pgn_gerado, diretorio)`.

    Por padrao a rede e substituida por uma funcao determinista: o worker inteiro
    roda — lotes, cache, regras, gravacao, geracao do PGN —, so a chamada HTTP
    que nao acontece. Use `online=True` para exercitar a rede de verdade (endpoint
    publico do Google Translate; deixe o arquivo pequeno).

    `idioma_origem` e o que o usuario declararia no seletor da janela principal.
    Vazio e "detectar", o padrao. Declara-lo liga duas coisas que so existem com
    ele: a gravacao dentro do par de idiomas e a correcao das letras dos lances
    contra o comentario original.

    O diretorio devolvido NAO e apagado: e onde estao o PGN gerado, o banco e o
    log para voce inspecionar.
    """
    dados = tempfile.mkdtemp(prefix="pgn-worker-")
    origem = os.path.join(dados, "entrada.pgn")
    with open(origem, "w", encoding="utf-8") as f:
        f.write(pgn)
    app = HeadlessApp(os.path.join(dados, "traducoes.db"), verboso=verboso)

    with contextlib.ExitStack() as trocas:
        trocas.enter_context(_dados_em(dados))
        from tradutor_pgn import translation_worker

        # O worker termina chamando `messagebox` pela fila do Tk. Com a raiz
        # imediata isso abre um dialogo modal DE VERDADE e trava o processo.
        trocas.enter_context(
            mock.patch.object(translation_worker, "messagebox", _SemDialogos)
        )
        if traduzir is not None or not online:
            trocas.enter_context(
                mock.patch.object(
                    translation_worker, "translate_text", traduzir or _traducao_falsa
                )
            )
        translation_worker.run_translation(
            app, origem, idioma, False, source_language=idioma_origem
        )

    return app, _pgn_gerado(app), dados


def smoke():
    """Abre o app, as duas janelas de edicao, captura cada uma e sai."""
    with Driver() as d:
        print(f"app aberto  | dados em {d.dir_dados}")
        d.seed(
            traducoes=[
                ("The bishop dominates the long diagonal.", "O bispo domina a diagonal longa."),
                ("White has a decisive advantage.", "As brancas tem vantagem decisiva."),
            ],
            glossario_entradas=[("bishop", "bispo", "suggestion")],
        )
        d.shot("00-janela-principal.png")
        _smoke_traducao(d)
        _smoke_editor(d)
        _smoke_glossario(d)
        print("\nOK")


def _smoke_traducao(d):
    """O fluxo principal, pelo botao: "Iniciar Traducao" -> thread -> worker ->
    PGN gerado -> botoes de volta ao estado inicial."""
    d.fake_network()
    pgn = d.escreve_pgn(
        "partida.pgn",
        '[Event "Smoke"]\n\n1. e4 {The bishop eyes the diagonal.} e5 {Careful.} *\n',
    )
    d.start_translation(pgn)
    durante = d.app.start_button.cget("state")
    terminou = d.wait_translation(90)
    gerado = d.pgn_gerado()
    print(f"traducao    | terminou={terminou} | PGN gerado={gerado} "
          f"| botao: {durante} -> {d.app.start_button.cget('state')}")
    d.shot("01-apos-traducao.png")

    assert terminou, "a traducao nao terminou no tempo"
    assert gerado and os.path.exists(gerado), "nenhum PGN de saida foi gerado"
    assert durante == "disabled", "o botao Iniciar nao foi desabilitado durante"
    assert d.app.start_button.cget("state") == "normal", "os botoes nao voltaram"


def _smoke_editor(d):
    """Um fluxo de usuario de ponta a ponta: marcar em negrito com Ctrl+B."""
    editor = d.open_translation_editor()
    editor.select_index(0)
    d.pump()
    print(f"editor      | {editor.state.total_rows} traducoes; "
          f"carregada: {editor.draft_text()[:40]!r}")
    d.shot("02-editor-traducoes.png", editor.win)

    editor.trans_text.tag_add("sel", "1.0", "1.0+8c")
    d.key(editor.trans_text, "<Control-b>")
    marcas = len(editor.trans_text.tag_ranges("bold")) // 2
    print(f"Ctrl+B      | {marcas} trecho(s) em negrito")
    d.shot("03-negrito-selecao.png", editor.trans_text)
    assert marcas == 1, "o Ctrl+B nao marcou o trecho"


def _smoke_glossario(d):
    """Selecionar a regra que PERDE um conflito e ler o aviso que diz qual esta
    valendo (garantia S9)."""
    d.seed(glossario_entradas=[
        ("rook", "torre", "suggestion"),
        ("rook", "torre alta", "suggestion"),   # perde para a de cima
        ("queen", "dama", "suggestion"),
    ])
    glossario = d.open_glossary_editor()
    d.shot("04-editor-glossario.png", glossario.win)
    print(f"glossario   | {len(glossario.state.entries)} entradas carregadas")
    d.button_containing(glossario.win, "torre alta").invoke()
    d.pump()

    # O aviso e lido do WIDGET, de proposito: o que importa aqui e que a frase
    # chegou a tela, e nao que o metodo saberia monta-la.
    avisos = d.label_starting(glossario.win, "Conflito em")
    print(f"conflito    | {avisos[0] if avisos else 'NENHUM AVISO'}")
    d.shot("05-glossario-conflito.png", glossario.win)

    assert avisos, "o aviso de conflito (S9) nao apareceu na tela"
    assert "vence a regra" in avisos[0], "o aviso nao diz qual regra vence"
    assert glossario.state.selected_index is not None, "nenhuma regra selecionada"


def smoke_worker(online=False):
    """Roda o worker de traducao de ponta a ponta. Nenhuma janela e aberta."""
    pgn = (
        '[Event "Smoke"]\n\n'
        "1. e4 {The bishop eyes the long diagonal.} e5 {Black must be careful.}\n"
        "2. Nf3 {White develops with tempo.} Nc6 *\n"
    )
    app, saida, dados = run_worker(pgn, online=online)
    assert saida, "nenhum PGN de saida foi gerado"
    conteudo = open(saida, encoding="utf-8").read()
    print(f"\n  PGN gerado: {saida}")
    print(f"  dados em:   {dados}")
    assert "1. e4" in conteudo and "Nc6" in conteudo, "os lances nao sobreviveram (G1)"
    assert "{" in conteudo, "os comentarios sumiram"
    assert not any("FALHA" in linha for linha in app.logs), "houve falha de traducao"
    print("\nOK")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--worker", action="store_true",
                   help="roda o worker de traducao em vez da interface (sem janela)")
    p.add_argument("--online", action="store_true",
                   help="com --worker: usa a rede de verdade em vez da traducao falsa")
    args = p.parse_args()

    if args.worker:
        smoke_worker(online=args.online)
    else:
        smoke()
