"""A tela de Configuracoes (garantia M4, ROADMAP 28.10).

Ate aqui `utf8_bom` e `wrap_columns` so existiam no JSON editado a mao — o
mesmo JSON que o Bloco de Notas ja apagou uma vez (ROADMAP 12.1). Esta janela
da a cada opcao do usuario um controle, e grava pela MESMA porta que as outras
janelas (`update_settings`, garantia R4): salvar daqui nunca apaga um rascunho
que o editor gravou enquanto ela estava aberta.

O que ela mostra e o que `settings.USER_OPTION_SECTIONS` declara, e um teste
enumera as chaves de la contra os controles daqui. A pasta de dados aparece,
mas nao se edita: ela e decidida antes de o programa abrir (`app_paths`), e
fingir um campo editavel para algo que so muda por variavel de ambiente seria
prometer o que a tela nao faz.

Sobre o BOM, sem vender o que ele nao e: a memoria de 2026-08-03 registra que
o caso dos acentos no ChessBase foi resolvido pela promocao para UTF-8, e que
o BOM sozinho nunca resolveria. O texto da tela diz o que o BOM faz, e so.
"""

import os
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from . import api_keys, app_paths, first_run
from .libre_translation import DEFAULT_URL, check_instance, validate_url
from . import google_cloud_translation
from .editor_common import ERROR_TEXT_COLOR, MUTED_TEXT_COLOR, OK_TEXT_COLOR
from .editor_widgets import flash_message
from .google_cooldown import (
    GoogleCooldown,
    MAX_REQUESTS_PER_DAY,
    MAX_REQUESTS_PER_MINUTE,
)
from .llm_providers import PROVIDERS, anthropic_sdk_available, check_credentials, model_setting_key
from .pgn_positions import chess_available
from .provider_consent import ConsentStore
from .pgn_utils import PGN_EXPORT_LINE_WIDTH
from .settings import (
    APPEARANCE_KEY,
    APPEARANCE_THEMES,
    BOARD_KEY,
    CTK_APPEARANCE_MODES,
    LLM_KEY,
    MIN_WRAP_COLUMNS,
    OUTPUT_KEY,
    load_settings,
    parse_wrap_columns,
    read_appearance_settings,
    read_board_settings,
    read_llm_settings,
    read_output_settings,
    write_settings_sections,
)
from .window_utils import bring_window_to_front


def key_storage_description():
    if api_keys.dpapi_available():
        return "As chaves gravadas são protegidas pelo DPAPI desta conta do Windows."
    if api_keys.storage_kind() == api_keys.CIFRA_KEYRING:
        return "As chaves gravadas ficam no chaveiro do sistema desta conta."
    return ("Neste sistema, as chaves salvas ficam sem criptografia. "
            "Prefira usar uma variável de ambiente para não gravá-las em disco.")

# Rotulo -> valor gravado. A ordem e a do seletor.
THEME_LABELS = {"Sistema": "system", "Claro": "light", "Escuro": "dark"}
THEME_BY_VALUE = {valor: rotulo for rotulo, valor in THEME_LABELS.items()}
assert tuple(THEME_LABELS.values()) == APPEARANCE_THEMES


def apply_appearance(theme):
    """Liga o tema no CustomTkinter. Separado para o teste substituir."""
    ctk.set_appearance_mode(CTK_APPEARANCE_MODES[theme])


class SettingsWindow:
    """A janela. Le o arquivo na abertura e grava no Salvar, secao por secao."""

    MIN_SIZE = (620, 650)
    HINT_WRAP = 520
    # A altura do corpo rolavel: as cinco secoes requerem ~1.000 px e a tela
    # nao tem isso; o corpo rola e o "Salvar" fica sempre a vista embaixo.
    BODY_HEIGHT = 540

    def __init__(self, app):
        self.app = app
        # `(secao, chave) -> widget`: o que a garantia M4 confere. Cada opcao de
        # `USER_OPTION_SECTIONS` precisa aparecer aqui, ou o teste acusa.
        self.controls = {}
        self.sections = {}

        settings = load_settings()
        self.output = read_output_settings(settings)
        self.appearance = read_appearance_settings(settings)
        self.board = read_board_settings(settings)
        self.llm = read_llm_settings(settings)
        libre = settings.get("libretranslate", {})
        self.libre_url = libre.get("url", DEFAULT_URL) if isinstance(libre, dict) else DEFAULT_URL
        # As chaves NAO sao lidas para a tela (K1): o campo nasce vazio, o
        # placeholder diz o estado, e so o que for digitado e gravado.
        self.clear_key_vars = {}
        self.key_entries = {}
        self.model_vars = {}

        self.build()

    # ------------------------------------------------------------- construcao

    def build(self):
        self.win = ctk.CTkToplevel(self.app.root)
        self.win.title("Configurações")
        # Medido: a janela requer 580 x 633 com os textos de ajuda requebrados
        # em 540 px; o minimo fica acima disso para nada ser cortado, e um
        # teste confere o requerido contra o minimo.
        self.win.geometry("680x700")
        self.win.minsize(*self.MIN_SIZE)
        self.win.transient(self.app.root)
        # `maximize=False`: e um formulario de meia duzia de campos, e
        # maximiza-lo seria esticar seis controles por um monitor inteiro.
        bring_window_to_front(self.win, self.app.root, maximize=False)
        self.win.columnconfigure(0, weight=1)
        self.win.rowconfigure(0, weight=1)

        # O corpo rola (ROADMAP 28.7 trouxe a quinta secao, e as cinco nao
        # cabem numa tela de notebook); os botoes ficam fora dele, sempre a vista.
        self.body = ctk.CTkScrollableFrame(
            self.win, height=self.BODY_HEIGHT, fg_color="transparent"
        )
        self.body.grid(row=0, column=0, sticky="nsew", padx=(6, 0))
        self.body.columnconfigure(0, weight=1)

        self.build_output_section()
        self.build_appearance_section()
        self.build_board_section()
        self.build_llm_section()
        self.build_libre_section()
        self.build_google_cloud_section()
        self.build_data_dir_section()
        self.build_google_quota_section()
        self.build_actions()
        self.win.bind("<Control-k>", self.open_command_palette)
        self.win.bind("<Control-K>", self.open_command_palette)

    def open_command_palette(self, event=None):
        from .command_palette import open_settings_command_palette
        return open_settings_command_palette(self, event)

    def section(self, row, title):
        frame = ctk.CTkFrame(self.body, corner_radius=8)
        self.sections[row] = frame
        frame.grid(row=row, column=0, sticky="ew", padx=6, pady=(12 if row == 0 else 0, 10))
        frame.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            frame, text=title, anchor="w", font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 4))
        return frame

    def show_section(self, row):
        """Rola a seção para a área visível sem alterar valores do formulário."""
        self.win.update_idletasks()
        canvas = self.body._parent_canvas
        total_height = self.body.winfo_reqheight()
        if total_height > 0:
            canvas.yview_moveto(self.sections[row].winfo_y() / total_height)

    def hint(self, parent, row, text, columnspan=2):
        ctk.CTkLabel(
            parent,
            text=text,
            anchor="w",
            justify=tk.LEFT,
            wraplength=self.HINT_WRAP,
            text_color=MUTED_TEXT_COLOR,
        ).grid(row=row, column=0, columnspan=columnspan, sticky="w", padx=10, pady=(0, 6))

    def build_google_quota_section(self):
        frame = self.section(6, "Limites dos motores Google não oficiais")
        self.google_quota = GoogleCooldown(app_paths.data_path("google-cooldown.db"))
        try:
            limits = self.google_quota.get_limits()
        except (OSError, sqlite3.Error, ValueError):
            limits = None
        self.google_minute_var = tk.StringVar(master=self.win, value=str(limits[0]) if limits else "")
        self.google_day_var = tk.StringVar(master=self.win, value=str(limits[1]) if limits else "")
        for row, label, variable in (
            (1, "Requisições por minuto", self.google_minute_var),
            (2, "Requisições em 24 horas", self.google_day_var),
        ):
            ctk.CTkLabel(frame, text=label, anchor="w").grid(row=row, column=0, sticky="w", padx=10, pady=3)
            ctk.CTkEntry(frame, width=100, textvariable=variable, justify="right").grid(
                row=row, column=1, sticky="w", padx=10, pady=3
            )
        self.google_quota_save_button = ctk.CTkButton(
            frame, text="Salvar limites Google", command=self.save_google_limits,
            state="normal" if limits else "disabled",
        )
        self.google_quota_save_button.grid(row=3, column=0, sticky="w", padx=10, pady=5)
        self.google_quota_status = ctk.CTkLabel(
            frame, text="" if limits else "Não foi possível consultar os limites.",
            anchor="w", text_color=MUTED_TEXT_COLOR,
        )
        self.google_quota_status.grid(row=4, column=0, columnspan=2, sticky="w", padx=10)
        self.hint(
            frame, 5,
            "Compartilhados entre instâncias com a mesma pasta de dados. Cada tentativa conta, "
            "inclusive após falha. Limites menores podem reduzir a velocidade; não garantem "
            "que o serviço deixe de limitar o acesso.",
        )

    def save_google_limits(self):
        try:
            minute = int(self.google_minute_var.get().strip())
            day = int(self.google_day_var.get().strip())
            if not 1 <= minute <= MAX_REQUESTS_PER_MINUTE or not 1 <= day <= MAX_REQUESTS_PER_DAY:
                raise ValueError("fora dos limites")
            self.google_quota.configure_limits(minute, day)
        except ValueError:
            self.google_quota_status.configure(
                text=f"Use 1–{MAX_REQUESTS_PER_MINUTE} por minuto e 1–{MAX_REQUESTS_PER_DAY} por dia."
            )
            return False
        except (OSError, sqlite3.Error):
            self.google_quota_status.configure(text="Não foi possível salvar os limites.")
            return False
        self.google_quota_status.configure(text="Limites Google salvos.")
        return True

    def build_output_section(self):
        frame = self.section(0, "Gravação dos PGN traduzidos")

        self.bom_var = tk.BooleanVar(value=self.output["utf8_bom"])
        bom = ctk.CTkCheckBox(
            frame, text="UTF-8 com BOM", variable=self.bom_var, onvalue=True, offvalue=False
        )
        bom.grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(4, 0))
        self.controls[(OUTPUT_KEY, "utf8_bom")] = bom
        self.hint(
            frame,
            2,
            "Marca o arquivo com a assinatura UTF-8. Alguns programas do Windows "
            "leem UTF-8 sem ela como ANSI e mostram os acentos trocados; outros "
            "(git, leitores estritos) estranham a assinatura. Desligado por padrão.",
        )

        ctk.CTkLabel(frame, text="Requebra dos comentários (colunas)", anchor="w").grid(
            row=3, column=0, sticky="w", padx=10, pady=(6, 0)
        )
        self.wrap_var = tk.StringVar(
            value=str(self.output["wrap_columns"]) if self.output["wrap_columns"] else "0"
        )
        wrap = ctk.CTkEntry(frame, width=90, textvariable=self.wrap_var, justify="right")
        wrap.grid(row=3, column=1, sticky="w", padx=10, pady=(6, 0))
        self.controls[(OUTPUT_KEY, "wrap_columns")] = wrap
        self.hint(
            frame,
            4,
            f"0 desliga (comentário em linha única, o comportamento de sempre). "
            f"{PGN_EXPORT_LINE_WIDTH} é o export format do padrão PGN, o que "
            f"editora espera receber. Mínimo {MIN_WRAP_COLUMNS}. Só o espaço em "
            f"branco muda; vale a partir da próxima tradução.",
        )

    def build_appearance_section(self):
        frame = self.section(1, "Aparência")

        ctk.CTkLabel(frame, text="Tema", anchor="w").grid(
            row=1, column=0, sticky="w", padx=10, pady=(4, 0)
        )
        self.theme_var = tk.StringVar(value=THEME_BY_VALUE[self.appearance["theme"]])
        theme = ctk.CTkSegmentedButton(
            frame, values=list(THEME_LABELS), variable=self.theme_var
        )
        theme.grid(row=1, column=1, sticky="w", padx=10, pady=(4, 0))
        self.controls[(APPEARANCE_KEY, "theme")] = theme
        self.hint(
            frame,
            2,
            "\"Sistema\" segue o tema do Windows. A troca vale ao salvar, para "
            "esta e para as outras janelas abertas.",
        )

    def build_board_section(self):
        frame = self.section(2, "Tabuleiro")
        self.fen_var = tk.BooleanVar(value=self.board["fen"])
        fen = ctk.CTkCheckBox(
            frame,
            text="Calcular a posição (FEN) de cada comentário ao traduzir",
            variable=self.fen_var,
            onvalue=True,
            offvalue=False,
        )
        fen.grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(4, 0))
        self.controls[(BOARD_KEY, "fen")] = fen
        if chess_available():
            aviso = "O pacote python-chess está instalado."
        else:
            aviso = (
                "O pacote python-chess NÃO está instalado nesta máquina, então "
                "nada é calculado e o quadro não aparece; desligar aqui só cala "
                "o aviso do log."
            )
        self.hint(
            frame,
            2,
            f"O editor mostra o tabuleiro da linha aberta. Custa cerca de 2 s "
            f"por 800 KB de PGN, na vez de cada arquivo. {aviso}",
        )

    def build_libre_section(self):
        frame = self.section(7, "LibreTranslate")
        frame.columnconfigure(1, weight=1)
        ctk.CTkLabel(frame, text="Endereço da instância", anchor="w").grid(row=1, column=0, padx=10, pady=4, sticky="w")
        self.libre_url_var = tk.StringVar(value=self.libre_url)
        ctk.CTkEntry(frame, textvariable=self.libre_url_var).grid(row=1, column=1, padx=10, pady=4, sticky="ew")
        ctk.CTkLabel(frame, text="Chave de API (opcional)", anchor="w").grid(row=2, column=0, padx=10, pady=4, sticky="w")
        self.key_entries["libretranslate"] = ctk.CTkEntry(frame, show="*", placeholder_text="Deixe vazio para manter")
        self.key_entries["libretranslate"].grid(row=2, column=1, padx=10, pady=4, sticky="ew")
        self.clear_key_vars["libretranslate"] = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(frame, text="Apagar chave salva", variable=self.clear_key_vars["libretranslate"]).grid(row=3, column=1, padx=10, sticky="w")
        self.hint(frame, 4, "A instância deve estar em execução e ter os idiomas instalados. Um endereço remoto recebe os comentários. " + key_storage_description())

        self.libre_test_button = ctk.CTkButton(frame, text="Testar conexão e idiomas", command=self.test_libre_instance)
        self.libre_test_button.grid(row=5, column=0, padx=10, pady=(6, 4), sticky="w")
        self.libre_test_label = ctk.CTkLabel(frame, text="", anchor="w", justify=tk.LEFT, wraplength=self.HINT_WRAP)
        self.libre_test_label.grid(row=6, column=0, columnspan=2, padx=10, sticky="ew")
        self.forget_consents_button = ctk.CTkButton(
            frame, text="Esquecer consentimentos de provedores", command=self.forget_provider_consents,
        )
        self.forget_consents_button.grid(row=7, column=0, columnspan=2, padx=10, pady=(8, 4), sticky="w")
        self.hint(frame, 8, "Ao esquecer, os avisos de todos os provedores serão apresentados novamente. As chaves não são apagadas e uma execução já iniciada não é interrompida.")

    def forget_provider_consents(self):
        if not messagebox.askyesno(
            "Consentimento dos provedores",
            "Esquecer todas as escolhas lembradas? Os avisos serão apresentados novamente. As chaves não serão alteradas e uma execução já iniciada não será interrompida.",
            parent=self.win,
        ):
            return
        try:
            ConsentStore(app_paths.data_path("provider-consent.db")).revoke_all()
        except (OSError, sqlite3.Error, ValueError):
            messagebox.showerror("Consentimento dos provedores", "Não foi possível esquecer as escolhas. Nenhuma confirmação foi presumida.", parent=self.win)
            return
        messagebox.showinfo("Consentimento dos provedores", "As escolhas lembradas foram esquecidas.", parent=self.win)

    def build_google_cloud_section(self):
        """RG-001: a chave da API oficial do Google Cloud Translation."""
        pid = google_cloud_translation.KEY_ID
        frame = self.section(8, "Google Cloud Translation (oficial)")
        frame.columnconfigure(1, weight=1)
        ctk.CTkLabel(frame, text="Chave de API", anchor="w").grid(row=1, column=0, padx=10, pady=4, sticky="w")
        estado = api_keys.stored_key_state(pid)
        do_ambiente = os.environ.get(google_cloud_translation.ENV_VAR, "").strip()
        if do_ambiente:
            marcador = f"do ambiente ({google_cloud_translation.ENV_VAR}) {api_keys.mask_api_key(do_ambiente)}"
        elif estado == "ok":
            marcador = f"gravada {api_keys.mask_api_key(api_keys.load_api_key(pid))}"
        elif estado == "ilegivel":
            marcador = "gravada, ilegível nesta conta — digite de novo"
        else:
            marcador = "sem chave"
        self.key_entries[pid] = ctk.CTkEntry(frame, show="•", placeholder_text=marcador)
        self.key_entries[pid].grid(row=1, column=1, padx=10, pady=4, sticky="ew")
        self.clear_key_vars[pid] = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(frame, text="Apagar chave salva", variable=self.clear_key_vars[pid]).grid(
            row=2, column=1, padx=10, sticky="w")
        self.hint(frame, 3, (
            "Serviço oficial e cobrado por caractere na sua conta do Google Cloud (edição Basic). "
            "Crie uma chave de API restrita à Cloud Translation API no console do projeto. "
            f"A variável de ambiente {google_cloud_translation.ENV_VAR} tem precedência. "
            + key_storage_description()))
        self.google_cloud_test_button = ctk.CTkButton(
            frame, text="Testar chave e idiomas", command=self.test_google_cloud_key)
        self.google_cloud_test_button.grid(row=4, column=0, padx=10, pady=(6, 4), sticky="w")
        self.google_cloud_test_label = ctk.CTkLabel(
            frame, text="", anchor="w", justify=tk.LEFT, wraplength=self.HINT_WRAP)
        self.google_cloud_test_label.grid(row=5, column=0, columnspan=2, padx=10, pady=(0, 6), sticky="ew")

    def test_google_cloud_key(self):
        """Consulta só a lista de idiomas, fora da thread da interface; o que
        está digitado vale para o teste, sem gravar."""
        pid = google_cloud_translation.KEY_ID
        chave = self.key_entries[pid].get().strip() or api_keys.load_api_key(
            pid, google_cloud_translation.ENV_VAR)
        source = self.app.source_language.get()
        target = self.app.target_language.get()
        self._google_cloud_results = queue.Queue()
        results = self._google_cloud_results
        self.google_cloud_test_button.configure(state="disabled")
        self.google_cloud_test_label.configure(text="Testando a chave…", text_color=MUTED_TEXT_COLOR)

        def run():
            try:
                results.put(google_cloud_translation.check_credentials(chave, source, target))
            except Exception:
                results.put((False, "Não foi possível testar a chave do Google Cloud Translation."))

        threading.Thread(target=run, daemon=True).start()
        self.win.after(100, self._poll_google_cloud_test)

    def _poll_google_cloud_test(self):
        try:
            ok, message = self._google_cloud_results.get_nowait()
        except queue.Empty:
            try:
                self.win.after(100, self._poll_google_cloud_test)
            except tk.TclError:
                pass
            return
        try:
            self.google_cloud_test_button.configure(state="normal")
            self.google_cloud_test_label.configure(text=message, text_color=OK_TEXT_COLOR if ok else ERROR_TEXT_COLOR)
        except tk.TclError:
            pass

    def test_libre_instance(self):
        """Executa a consulta de idiomas fora da thread da interface."""
        url = self.libre_url_var.get().strip()
        source = self.app.source_language.get()
        target = self.app.target_language.get()
        self._libre_test_results = queue.Queue()
        results = self._libre_test_results
        self.libre_test_button.configure(state="disabled")
        self.libre_test_label.configure(text="Testando conexão e idiomas…")

        def run():
            try:
                results.put(check_instance(url, source, target))
            except Exception:
                results.put((False, "Não foi possível testar a instância LibreTranslate."))

        threading.Thread(target=run, daemon=True).start()
        self.win.after(100, self._poll_libre_test)

    def _poll_libre_test(self):
        try:
            ok, message = self._libre_test_results.get_nowait()
        except queue.Empty:
            try:
                self.win.after(100, self._poll_libre_test)
            except tk.TclError:
                pass
            return
        try:
            self.libre_test_button.configure(state="normal")
            self.libre_test_label.configure(text=message, text_color=OK_TEXT_COLOR if ok else ERROR_TEXT_COLOR)
        except tk.TclError:
            pass

    def build_llm_section(self):
        frame = self.section(3, "Modelos de linguagem (Claude, ChatGPT, DeepSeek)")
        frame.columnconfigure(1, weight=1)
        for coluna, titulo in ((1, "Chave de API"), (2, "Modelo")):
            ctk.CTkLabel(frame, text=titulo, anchor="w", text_color=MUTED_TEXT_COLOR).grid(
                row=1, column=coluna, sticky="w", padx=(10 if coluna == 1 else 4, 4)
            )
        linha = 1
        for spec in PROVIDERS.values():
            linha += 1
            ctk.CTkLabel(frame, text=spec.label, anchor="w").grid(
                row=linha, column=0, sticky="w", padx=10, pady=(2, 0)
            )
            # Sem `textvariable`, de proposito: o CTkEntry so mostra o
            # placeholder (o estado da chave) quando nao ha variavel ligada.
            entrada = ctk.CTkEntry(
                frame,
                width=200,
                show="\u2022",
                placeholder_text=self.describe_key_state(spec),
            )
            entrada.grid(row=linha, column=1, sticky="ew", padx=(10, 4), pady=(2, 0))
            self.key_entries[spec.id] = entrada
            chave_modelo = model_setting_key(spec.id)
            self.model_vars[spec.id] = tk.StringVar(value=self.llm[chave_modelo])
            modelo = ctk.CTkEntry(frame, width=150, textvariable=self.model_vars[spec.id])
            modelo.grid(row=linha, column=2, sticky="w", padx=4, pady=(2, 0))
            self.controls[(LLM_KEY, chave_modelo)] = modelo
            self.clear_key_vars[spec.id] = tk.BooleanVar(value=False)
            if api_keys.stored_key_state(spec.id) != "ausente":
                ctk.CTkCheckBox(
                    frame,
                    text="apagar",
                    width=70,
                    variable=self.clear_key_vars[spec.id],
                    onvalue=True,
                    offvalue=False,
                ).grid(row=linha, column=3, sticky="w", padx=(4, 10), pady=(2, 0))
        # "Testar": uma requisicao gratuita por provedor com chave (a API de
        # modelos), na thread de fundo, com o resultado voltando pela fila e um
        # `after` agendado daqui — a thread nunca toca em widget (C1), e um
        # `after` chamado de dentro dela nao funciona fora do `mainloop`.
        linha += 1
        self.btn_test_keys = ctk.CTkButton(
            frame, text="Testar chaves e modelos", width=190, command=self.test_credentials
        )
        self.btn_test_keys.grid(row=linha, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 0))
        linha += 1
        self.test_result_label = ctk.CTkLabel(
            frame, text="", anchor="w", justify=tk.LEFT, wraplength=self.HINT_WRAP
        )
        self.test_result_label.grid(row=linha, column=0, columnspan=4, sticky="w", padx=10, pady=(2, 0))
        self._test_queue = queue.Queue()
        self._test_results = {}
        if anthropic_sdk_available():
            sdk = "O pacote anthropic (para o Claude) está instalado."
        else:
            sdk = (
                "O pacote anthropic NÃO está instalado: sem ele o Claude não pode "
                "ser usado (uv sync --extra llm); ChatGPT e DeepSeek não precisam dele."
            )
        self.hint(
            frame,
            linha + 1,
            "Com pelo menos uma chave gravada, \"Iniciar tradução\" pergunta qual "
            "motor usar. " + key_storage_description() + " Uma variável "
            "de ambiente (ANTHROPIC_API_KEY, OPENAI_API_KEY, DEEPSEEK_API_KEY) tem "
            "precedência. O campo da chave nasce vazio de propósito: digite para "
            "trocar, marque \"apagar\" para remover. O nome do modelo é o que a "
            f"API do provedor aceita; confira no console dele. {sdk}",
            columnspan=4,
        )

    def test_credentials(self):
        """Confere chave e modelo de cada provedor que tem chave (digitada ou
        gravada), sem gravar nada: o que esta no campo vale para o teste."""
        alvos = []
        for spec in PROVIDERS.values():
            digitada = self.key_entries[spec.id].get().strip()
            chave = digitada or api_keys.load_api_key(spec.id, spec.env_var)
            modelo = self.model_vars[spec.id].get().strip() or spec.default_model
            alvos.append((spec, chave, modelo))
        self._test_results = {
            spec.id: (None, "sem chave") for spec, chave, _m in alvos if not chave
        }
        pendentes = [(spec, chave, modelo) for spec, chave, modelo in alvos if chave]
        self.show_test_results(pendentes)
        if not pendentes:
            return
        self.btn_test_keys.configure(state="disabled")

        def conferir():
            for spec, chave, modelo in pendentes:
                try:
                    resultado = check_credentials(spec.id, modelo, api_key=chave)
                except Exception as exc:  # a rede e de quem a chama
                    resultado = (False, f"erro: {exc}")
                self._test_queue.put((spec.id, resultado))

        threading.Thread(target=conferir, daemon=True).start()
        self.win.after(100, self.poll_test_results)

    def poll_test_results(self):
        """Drena a fila na thread do Tk; para quando todos responderam."""
        try:
            while True:
                provider_id, resultado = self._test_queue.get_nowait()
                self._test_results[provider_id] = resultado
        except queue.Empty:
            pass
        faltam = [spec for spec in PROVIDERS.values() if spec.id not in self._test_results]
        self.show_test_results([(spec, None, None) for spec in faltam])
        if faltam:
            try:
                self.win.after(100, self.poll_test_results)
            except tk.TclError:  # a janela fechou no meio
                pass
            return
        try:
            self.btn_test_keys.configure(state="normal")
        except tk.TclError:
            pass

    def show_test_results(self, pendentes):
        """Uma linha por provedor: o resultado, ou "testando…" enquanto nao ha."""
        ainda = {spec.id for spec, _c, _m in pendentes}
        linhas = []
        for spec in PROVIDERS.values():
            if spec.id in self._test_results:
                ok, texto = self._test_results[spec.id]
                marca = "✓ " if ok else ("✗ " if ok is False else "")
                linhas.append(f"{marca}{spec.label}: {texto}")
            elif spec.id in ainda:
                linhas.append(f"{spec.label}: testando…")
        try:
            self.test_result_label.configure(text="\n".join(linhas))
        except tk.TclError:
            pass

    def describe_key_state(self, spec):
        """O que o campo vazio diz da chave, sem mostra-la (K1)."""
        do_ambiente = os.environ.get(spec.env_var, "").strip()
        estado = api_keys.stored_key_state(spec.id)
        if do_ambiente:
            return f"do ambiente ({spec.env_var}) {api_keys.mask_api_key(do_ambiente)}"
        if estado == "ok":
            gravada = api_keys.load_api_key(spec.id)
            return f"gravada {api_keys.mask_api_key(gravada)}"
        if estado == "ilegivel":
            return "chave ou arquivo ilegível — confira a pasta de dados"
        return "não configurada"

    def build_data_dir_section(self):
        frame = self.section(4, "Pasta de dados")
        self.data_dir_label = ctk.CTkLabel(
            frame,
            text=first_run.describe_data_dir(),
            anchor="w",
            justify=tk.LEFT,
            wraplength=440,
        )
        self.data_dir_label.grid(row=1, column=0, sticky="w", padx=10, pady=(4, 0))
        self.btn_open_data_dir = ctk.CTkButton(
            frame, text="Abrir pasta", width=110, command=self.open_data_dir
        )
        self.btn_open_data_dir.grid(row=1, column=1, sticky="e", padx=10, pady=(4, 0))
        self.hint(
            frame,
            2,
            f"Glossário, banco de traduções, backups, logs e este arquivo de "
            f"configurações vivem aqui. Para usar outra pasta, defina a variável "
            f"de ambiente {app_paths.DATA_DIR_ENV} antes de abrir o programa.",
        )

    def build_actions(self):
        actions = ctk.CTkFrame(self.win, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        self.status_label = ctk.CTkLabel(actions, text="", anchor="w")
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_commands = ctk.CTkButton(
            actions, text="Comandos (Ctrl+K)", width=145, command=self.open_command_palette
        )
        self.btn_commands.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_cancel = ctk.CTkButton(
            actions, text="Cancelar", width=100, command=self.win.destroy
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(6, 0))
        self.btn_save = ctk.CTkButton(actions, text="Salvar", width=100, command=self.save)
        self.btn_save.pack(side=tk.RIGHT)

    # ------------------------------------------------------------------ acoes

    def values(self):
        """O que a tela gravaria agora: `(secoes, erro)`.

        Separado do `save` para o teste conferir a validacao sem disco — e para
        a razao de uma recusa ser UMA string, escrita na tela e nao num dialogo:
        o campo errado esta a dois centimetros, e um `messagebox` o taparia.
        """
        colunas, erro = parse_wrap_columns(self.wrap_var.get())
        if erro:
            return None, erro
        try:
            libre_url = validate_url(self.libre_url_var.get())
        except (ValueError, TypeError):
            return None, "Informe um endereço LibreTranslate HTTP(S) válido, sem credenciais."
        return {
            "libretranslate": {"url": libre_url},
            OUTPUT_KEY: {
                "utf8_bom": bool(self.bom_var.get()),
                "wrap_columns": colunas,
            },
            APPEARANCE_KEY: {"theme": THEME_LABELS[self.theme_var.get()]},
            BOARD_KEY: {"fen": bool(self.fen_var.get())},
            LLM_KEY: {
                model_setting_key(pid): (var.get().strip() or PROVIDERS[pid].default_model)
                for pid, var in self.model_vars.items()
            },
        }, None

    def key_changes(self):
        """`{provedor: chave_nova_ou_vazia}` do que a tela pede para gravar.

        So os campos tocados entram: chave digitada grava, "apagar" marcado
        apaga, e o resto fica como esta — nunca se regrava o que nao se leu."""
        mudancas = {}
        for pid, entrada in self.key_entries.items():
            digitada = entrada.get().strip()
            if digitada:
                mudancas[pid] = digitada
            elif self.clear_key_vars[pid].get():
                mudancas[pid] = ""
        return mudancas

    def save(self):
        secoes, erro = self.values()
        if erro:
            flash_message(
                self.status_label, self.win, erro, 6000, text_color=ERROR_TEXT_COLOR
            )
            return False
        mudancas_de_chave = self.key_changes()
        try:
            write_settings_sections(secoes)
            for pid, chave in mudancas_de_chave.items():
                api_keys.save_api_key(pid, chave)
        except OSError:
            # A gravacao das preferencias pode ter terminado antes da chave.
            flash_message(
                self.status_label,
                self.win,
                "Não foi possível salvar tudo; pode haver gravação parcial. Confira configurações e chaves.",
                6000,
                text_color=ERROR_TEXT_COLOR,
            )
            return False
        # O tema so depois de gravado: aplicar antes e falhar na gravacao
        # deixaria a tela num tema que o arquivo nao tem, e a proxima abertura
        # voltaria atras sem explicar.
        tema = secoes[APPEARANCE_KEY]["theme"]
        if tema != self.appearance["theme"]:
            apply_appearance(tema)
            self.appearance["theme"] = tema
        self.output = dict(secoes[OUTPUT_KEY])
        self.llm = dict(secoes[LLM_KEY])
        # A chave digitada sai do campo depois de gravada: o campo volta a
        # dizer o estado, e a chave nao fica na tela.
        for pid in mudancas_de_chave:
            self.key_entries[pid].delete(0, tk.END)
            self.clear_key_vars[pid].set(False)
            self.key_entries[pid].configure(
                placeholder_text=self.describe_key_state(PROVIDERS[pid])
            )
        flash_message(
            self.status_label, self.win, "Configurações salvas.", 2500, text_color=OK_TEXT_COLOR
        )
        return True

    def open_data_dir(self):
        # Importado aqui para a janela nao depender de `app_actions`, que
        # importa metade do programa; e a mesma funcao do "Abrir pasta" da
        # janela principal, e o teste a substitui la e aqui.
        from . import app_actions

        pasta = app_paths.data_dir()
        try:
            app_actions.open_path_in_explorer(pasta)
        except OSError as exc:
            messagebox.showerror(
                "Abrir pasta", f"Não foi possível abrir a pasta:\n{pasta}\n\n{exc}"
            )
            return None
        return pasta


def open_settings_window(app):
    """Abre a tela. Devolve a instancia, como as outras janelas."""
    return SettingsWindow(app)
