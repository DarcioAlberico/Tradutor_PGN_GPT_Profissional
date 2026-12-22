import functools
import os
import sqlite3
import time
import traceback


DATABASE_BUSY_TITLE = "Banco de dados ocupado"
DATABASE_ERROR_TITLE = "Erro no banco de dados"
UNEXPECTED_ERROR_TITLE = "Erro inesperado"

# Janela em que a MESMA mensagem nao reabre o dialogo. Curta de proposito: ela
# existe para conter uma rajada (um callback periodico que falha sempre encheria
# a tela de dialogos), e nao para calar o erro — quem clicar em "Salvar" de novo
# daqui a alguns segundos precisa ser avisado de novo.
ERROR_DIALOG_REPEAT_SECONDS = 2.0


def describe_callback_error(exc):
    """`(titulo, mensagem)` para uma excecao que escapou de um callback do Tk.

    Funcao pura, para ser testada sem abrir janela. O lock do SQLite tem texto
    proprio porque e o unico caso previsto e com causa conhecida: o worker e o
    editor usam o mesmo `traducoes.db` e duas conexoes nunca escrevem ao mesmo
    tempo, nem em WAL (garantia C3). Dizer "erro inesperado" ali seria esconder
    do usuario justamente a informacao que resolve o problema — esperar.
    """
    if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower():
        return (
            DATABASE_BUSY_TITLE,
            "O banco de dados esta sendo usado por outra parte do programa, "
            "provavelmente uma traducao em andamento.\n\n"
            "Nada foi gravado. Espere alguns segundos e tente de novo.",
        )
    if isinstance(exc, sqlite3.Error):
        return (
            DATABASE_ERROR_TITLE,
            f"Nao foi possivel acessar o banco de dados:\n\n"
            f"{type(exc).__name__}: {exc}\n\nNada foi gravado.",
        )
    return (
        UNEXPECTED_ERROR_TITLE,
        f"A operacao foi interrompida por um erro:\n\n{type(exc).__name__}: {exc}",
    )


def install_callback_error_reporter(
    root,
    log_message=None,
    show_error=None,
    now=time.monotonic,
):
    """Faz um erro em callback do Tk virar mensagem, e nao traceback invisivel.

    Empacotado com `pythonw` nao ha console nenhum: hoje qualquer excecao que
    escape de um callback simplesmente desaparece, e a operacao apenas nao
    acontece. Era o buraco que a garantia C3 deixou em aberto para o
    `sqlite3.OperationalError` — mas ele nunca foi so do lock, e sim de todo
    callback do programa.

    O gancho e o do proprio Tk: `Misc._report_exception` chama
    `self._root().report_callback_exception(...)`, entao instalar na raiz cobre
    tambem as janelas de edicao, que sao `Toplevel` dessa raiz.

    Tratar aqui, e nao em cada acesso ao banco, e o que mantem o comportamento
    atual: a excecao continua abortando o fluxo em andamento. Capturar dentro de
    `save_changes` e seguir seria pior do que hoje — a navegacao continuaria e a
    edicao do usuario seria descartada em silencio.
    """
    if show_error is None:
        from tkinter import messagebox

        show_error = messagebox.showerror

    ultimo = {"chave": None, "quando": None}

    def handler(exc_type, exc_value, exc_tb):
        titulo, mensagem = describe_callback_error(exc_value)

        if log_message is not None:
            log_message(f"[ERRO] {titulo}: {type(exc_value).__name__}: {exc_value}")
            detalhe = "".join(
                traceback.format_exception(exc_type, exc_value, exc_tb)
            ).rstrip()
            if detalhe:
                log_message(detalhe)

        chave = (titulo, mensagem)
        agora = now()
        if (
            ultimo["chave"] == chave
            and ultimo["quando"] is not None
            and agora - ultimo["quando"] < ERROR_DIALOG_REPEAT_SECONDS
        ):
            return
        ultimo["chave"] = chave
        ultimo["quando"] = agora

        try:
            show_error(titulo, mensagem)
        except Exception:
            # O relator de erros nao pode ser a proxima fonte de erro.
            pass

    # Resolvido para a raiz de verdade. `Misc._report_exception` procura o
    # handler em `self._root()`, entao instalar num `Toplevel` produziria o pior
    # resultado possivel: tudo parece configurado e nada nunca dispara — que e
    # exatamente a classe de defeito que este relator existe para eliminar.
    alvo = root
    resolver = getattr(root, "_root", None)
    if callable(resolver):
        try:
            alvo = resolver()
        except Exception:
            alvo = root

    alvo.report_callback_exception = handler
    return handler


def _widget_alive(widget):
    """`False` so para um widget do Tk que ja foi destruido.

    Qualquer outra coisa (`None`, um objeto que nao e widget) conta como viva:
    a guarda abaixo so pode SUPRIMIR chamadas contra janela morta, nunca
    engolir uma chamada legitima por nao saber classifica-la.
    """
    exists = getattr(widget, "winfo_exists", None)
    if exists is None:
        return True
    try:
        return bool(exists())
    except Exception:
        return False


def guard_ctk_toplevel_titlebar(toplevel_class=None):
    """Impede o CustomTkinter de mexer numa `CTkToplevel` que ja foi fechada.

    O defeito e do CustomTkinter 5.2 no Windows. `CTkToplevel.resizable` agenda
    `_windows_set_titlebar_color` para +10 ms; ele esconde a janela, chama
    `update()` e, DEPOIS, agenda `deiconify` (+5 ms) e `focus` (+10 ms). Se o
    fechamento da janela ja estiver na fila, e o proprio `update()` que o
    processa — e os dois agendamentos seguintes nascem apontando para uma janela
    morta. Disparam `TclError: bad window path name ".!ctktoplevel"`, que o
    relator de erros transforma no dialogo "Erro inesperado".

    Na pratica isso acontecia na PRIMEIRA abertura depois de instalar: a
    reavaliacao de qualidade da abertura abre a janela de progresso, o banco
    novo esta vazio, a tarefa acaba em milissegundos e a janela fecha bem no
    meio desse `update()`. Fechar antes ou depois dele nao da erro — o Tk apaga
    os callbacks registrados no widget ao destrui-lo —, por isso a corrida
    escapou dos testes (ver ROADMAP 5.2, "uma suspeita que a medicao derrubou").

    A correcao envolve o metodo: durante a chamada, todo `after` que ele agenda
    passa a conferir, na hora de rodar, se a janela (e o widget cujo metodo sera
    chamado) ainda existe. Com a janela viva, o comportamento e identico.

    Idempotente. Devolve `True` quando a guarda esta instalada e `False` quando
    a versao do CustomTkinter nao tem o metodo — e ai nao ha o que proteger.
    """
    if toplevel_class is None:
        import customtkinter

        toplevel_class = customtkinter.CTkToplevel

    original = getattr(toplevel_class, "_windows_set_titlebar_color", None)
    if original is None:
        return False
    if getattr(original, "_tradutor_pgn_guard", False):
        return True

    @functools.wraps(original)
    def guarded(self, *args, **kwargs):
        if not _widget_alive(self):
            return None
        if "after" in self.__dict__:
            # Recolor aninhado: o `update()` do de fora rodou este. A guarda do
            # de fora ja cobre os dois, e e ele quem a retira — retira-la aqui
            # deixava o `deiconify` do de fora sem protecao.
            return original(self, *args, **kwargs)

        agendar = self.after

        def after_if_alive(ms, func=None, *func_args):
            if func is None:
                return agendar(ms)

            def run():
                if _widget_alive(self) and _widget_alive(getattr(func, "__self__", None)):
                    func(*func_args)

            return agendar(ms, run)

        winfo_id = self.winfo_id

        def winfo_id_if_alive():
            # Fechada durante o `update()`, a janela nao tem mais id e o
            # original fazia `print(TclError)` no console. Com 0, o
            # `DwmSetWindowAttribute` so devolve um codigo de erro, calado.
            return winfo_id() if _widget_alive(self) else 0

        # Atributos de INSTANCIA, sombreando os metodos so durante esta chamada.
        self.after = after_if_alive
        self.winfo_id = winfo_id_if_alive
        try:
            return original(self, *args, **kwargs)
        finally:
            self.__dict__.pop("after", None)
            self.__dict__.pop("winfo_id", None)

    guarded._tradutor_pgn_guard = True
    toplevel_class._windows_set_titlebar_color = guarded
    return True


# O icone do programa, ao lado do MODULO — dado de programa, como o
# `spelling.ssp` e os dicionarios, e nao dado do usuario (ROADMAP 27).
ICON_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "recursos",
    "PGN_Tradutor_Pro.ico",
)


def apply_window_icon(window, path=ICON_PATH):
    """Poe o icone do programa na janela. Silencioso quando nao da.

    Vale para a janela **raiz**; os `Toplevel` herdam dela sozinhos, entao a
    chamada acontece uma vez e nao em cada janela.

    Nunca levanta, e a razao e a mesma do resto do modulo: um icone e enfeite, e
    um enfeite nao pode impedir o programa de abrir. Falta o arquivo (checkout
    sem `recursos/`, build sem o dado empacotado), o Tk desta plataforma nao
    aceita `.ico`, a janela ja morreu — em todos os casos a janela abre com o
    icone padrao, que e o que ela tinha antes deste recurso existir.
    """
    try:
        if os.path.exists(path):
            window.iconbitmap(path)
            return True
    except Exception:
        pass
    return False


def bring_window_to_front(window, parent=None, maximize=False):
    """Levanta a janela, e opcionalmente a maximiza.

    **`maximize` e agendado a +50 ms, e por isso ele VENCE qualquer
    `geometry()` chamado depois.** Era esse o defeito: os dois editores
    restauravam a geometria salva na construcao e a chamada agendada aqui a
    sobrescrevia meio segundo depois — todo o caminho de `safe_geometry`, com
    `clamp_geometry` e testes, estava morto na pratica. Quem quer restaurar
    tamanho e posicao nao pode pedir `maximize=True`; ver
    `restore_or_maximize`.
    """
    def maximize_window():
        try:
            window.state("zoomed")
            return
        except Exception:
            pass

        try:
            window.attributes("-zoomed", True)
            return
        except Exception:
            pass

        try:
            width = window.winfo_screenwidth()
            height = window.winfo_screenheight()
            window.geometry(f"{width}x{height}+0+0")
        except Exception:
            pass

    def raise_window():
        try:
            window.overrideredirect(False)
            window.resizable(True, True)
            try:
                window.attributes("-toolwindow", False)
            except Exception:
                pass
            window.deiconify()
            if maximize:
                maximize_window()
            window.lift(parent) if parent is not None else window.lift()
            window.attributes("-topmost", True)
            window.focus_force()
            window.after(200, lambda: window.attributes("-topmost", False))
        except Exception:
            pass

    window.after(50, raise_window)


def restore_or_maximize(window, parent, geometry):
    """Restaura a geometria salva; sem ela, maximiza.

    Os dois editores faziam as duas coisas — `bring_window_to_front(...,
    maximize=True)` na construcao e `geometry(saved)` logo depois — e a segunda
    perdia sempre, porque a primeira e agendada e roda por ultimo. O resultado
    era que a janela ignorava em silencio o tamanho e a posicao que o usuario
    tinha deixado, e nada no codigo parecia errado: as duas linhas estavam la.

    Escolher aqui, num lugar so, e o que torna a decisao visivel — sao
    alternativas, e nao duas configuracoes que se somam. Sem geometria salva
    (primeira abertura) maximizar continua sendo o certo: as duas janelas sao
    listas largas, e abrir em 1280x760 num monitor grande desperdicaria a tela.

    Devolve `True` se restaurou, `False` se maximizou — o teste precisa poder
    distinguir os dois sem inspecionar a janela.
    """
    if isinstance(geometry, str) and geometry:
        try:
            window.geometry(geometry)
        except Exception:
            bring_window_to_front(window, parent, maximize=True)
            return False
        bring_window_to_front(window, parent, maximize=False)
        return True

    bring_window_to_front(window, parent, maximize=True)
    return False
