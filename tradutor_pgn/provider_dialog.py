"""O dialogo do "Iniciar tradução": Google ou um modelo de linguagem? (ROADMAP 28.7)

Oferece os dois modos Google e, quando configurados, modelos de linguagem.
O motor anterior vem pre-selecionado sem troca silenciosa.

Um provedor sem chave aparece desligado, com "sem chave — Configurações" ao
lado, em vez de sumir: a lista inteira e o que diz ao usuario que os outros
existem. A chave em si nunca aparece aqui (K1); o que aparece e o modelo.
"""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from .editor_common import MUTED_TEXT_COLOR
from .build_provider_policy import provider_enabled
from .llm_providers import COMMAND_SETTING_KEY, GOOGLE_PROVIDER, PROVIDERS, SERVER_URL_SETTING_KEY, model_setting_key
from .local_cli import CommandError, executable_name, split_command
from .settings import TRANSLATION_PROVIDER_DEEP, TRANSLATION_PROVIDER_GOOGLE_CLOUD, TRANSLATION_PROVIDER_LIBRE
from .window_utils import bring_window_to_front


class ProviderChoiceDialog:
    """A janela. `result` e o id escolhido, ou `None` se cancelou."""

    def __init__(
        self,
        app: Any,
        configured: list[str],
        models: dict[str, str],
        preselected: str = GOOGLE_PROVIDER,
    ) -> None:
        self.app = app
        self.configured = set(configured)
        self.models = models
        self.result: str | None = None
        if (not provider_enabled(preselected) or
                preselected not in self.configured and preselected not in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP, TRANSLATION_PROVIDER_LIBRE)):
            preselected = ""
        self.choice_var = tk.StringVar(value=preselected)
        self.radios: dict[str, ctk.CTkRadioButton] = {}
        self.build()

    def build(self) -> None:
        self.win = ctk.CTkToplevel(self.app.root)
        self.win.title("Motor de tradução")
        self.win.resizable(False, False)
        self.win.transient(self.app.root)
        bring_window_to_front(self.win, self.app.root, maximize=False)
        self.win.protocol("WM_DELETE_WINDOW", self.cancel)

        self.prompt_label = ctk.CTkLabel(
            self.win,
            text="Qual motor usar nesta tradução?",
            font=ctk.CTkFont(weight="bold"),
            anchor="w",
        )
        self.prompt_label.grid(row=0, column=0, sticky="w", padx=16, pady=(14, 6))

        opcoes = ctk.CTkFrame(self.win, fg_color="transparent")
        opcoes.grid(row=1, column=0, sticky="ew", padx=16)
        linha = 0
        self.radios[GOOGLE_PROVIDER] = ctk.CTkRadioButton(
            opcoes,
            text="Google gtx (não oficial, experimental)",
            variable=self.choice_var,
            value=GOOGLE_PROVIDER,
        )
        self.radios[GOOGLE_PROVIDER].grid(row=linha, column=0, sticky="w", pady=3)
        linha += 1
        self.radios[TRANSLATION_PROVIDER_DEEP] = ctk.CTkRadioButton(
            opcoes, text="Google via deep-translator (não oficial, experimental)",
            variable=self.choice_var, value=TRANSLATION_PROVIDER_DEEP,
        )
        self.radios[TRANSLATION_PROVIDER_DEEP].grid(row=linha, column=0, sticky="w", pady=3)
        for provider in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP):
            if not provider_enabled(provider):
                radio = self.radios[provider]
                radio.configure(state="disabled", text=radio.cget("text") + " — desabilitado nesta distribuição")
        linha += 1
        self.radios[TRANSLATION_PROVIDER_LIBRE] = ctk.CTkRadioButton(
            opcoes, text="LibreTranslate (instância configurável)",
            variable=self.choice_var, value=TRANSLATION_PROVIDER_LIBRE,
        )
        self.radios[TRANSLATION_PROVIDER_LIBRE].grid(row=linha, column=0, sticky="w", pady=3)
        linha += 1
        self.radios[TRANSLATION_PROVIDER_GOOGLE_CLOUD] = ctk.CTkRadioButton(
            opcoes, text="Google Cloud Translation (oficial, cobrado)",
            variable=self.choice_var, value=TRANSLATION_PROVIDER_GOOGLE_CLOUD,
        )
        self.radios[TRANSLATION_PROVIDER_GOOGLE_CLOUD].grid(row=linha, column=0, sticky="w", pady=3)
        if TRANSLATION_PROVIDER_GOOGLE_CLOUD not in self.configured:
            self.radios[TRANSLATION_PROVIDER_GOOGLE_CLOUD].configure(state="disabled")
            ctk.CTkLabel(
                opcoes, text="sem chave — Configurações", text_color=MUTED_TEXT_COLOR,
            ).grid(row=linha, column=1, sticky="w", padx=(10, 0))
        for spec in PROVIDERS.values():
            linha += 1
            modelo = self.models.get(model_setting_key(spec.id), spec.default_model)
            if spec.kind == "cli":
                try:
                    programa = executable_name(split_command(self.models.get(COMMAND_SETTING_KEY, ""), "modelo"))
                except CommandError:
                    programa = ""
                detalhe = f" — {programa}, modelo {modelo}" if programa and modelo else (
                    f" — {programa}" if programa else "")
                texto = f"{spec.label}{detalhe}"
                falta = "sem comando — Configurações" if not programa else "programa não encontrado"
            elif spec.kind == "local_http":
                endereco = self.models.get(SERVER_URL_SETTING_KEY, "")
                detalhe = f" — modelo {modelo}" if modelo else ""
                texto = f"{spec.label}{detalhe}"
                falta = ("sem servidor — Configurações" if not endereco
                         else "sem modelo — Configurações")
            else:
                texto = f"{spec.label} — modelo {modelo}"
                falta = "sem chave — Configurações"
            radio = ctk.CTkRadioButton(
                opcoes,
                text=texto,
                variable=self.choice_var,
                value=spec.id,
            )
            radio.grid(row=linha, column=0, sticky="w", pady=3)
            self.radios[spec.id] = radio
            if spec.id not in self.configured:
                radio.configure(state="disabled")
                ctk.CTkLabel(
                    opcoes,
                    text=falta,
                    text_color=MUTED_TEXT_COLOR,
                ).grid(row=linha, column=1, sticky="w", padx=(10, 0))

        ctk.CTkLabel(
            self.win,
            text=(
                "Um modelo de linguagem na nuvem custa dinheiro por livro (centavos "
                "por centena de comentários); a IA local roda no seu computador, "
                "sem custo por token. A execução fica registrada para "
                "\"Reverter execução\" desfazer o que o modelo gravou."
            ),
            anchor="w",
            justify=tk.LEFT,
            wraplength=420,
            text_color=MUTED_TEXT_COLOR,
        ).grid(row=2, column=0, sticky="w", padx=16, pady=(8, 4))

        botoes = ctk.CTkFrame(self.win, fg_color="transparent")
        botoes.grid(row=3, column=0, sticky="e", padx=16, pady=(4, 14))
        self.btn_cancel = ctk.CTkButton(botoes, text="Cancelar", width=100, command=self.cancel)
        self.btn_cancel.pack(side=tk.RIGHT, padx=(6, 0))
        self.btn_start = ctk.CTkButton(
            botoes, text="Iniciar tradução", width=140, command=self.confirm
        )
        self.btn_start.pack(side=tk.RIGHT)
        self.win.bind("<Return>", lambda _e: self.confirm())
        self.win.bind("<Escape>", lambda _e: self.cancel())

    def confirm(self) -> None:
        escolhido = self.choice_var.get()
        if not provider_enabled(escolhido):
            self.prompt_label.configure(text="Selecione um motor disponível para continuar.")
            return
        if escolhido not in (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP, TRANSLATION_PROVIDER_LIBRE) and escolhido not in self.configured:
            # Nao deveria acontecer (o radio esta desligado), mas a guarda e o
            # que impede um motor sem chave de sair daqui como escolha.
            self.prompt_label.configure(text="Selecione um motor disponível para continuar.")
            return
        self.result = escolhido
        self.close()

    def cancel(self) -> None:
        self.result = None
        self.close()

    def close(self) -> None:
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass


def ask_translation_provider(
    app: Any, configured: list[str], models: dict[str, str], preselected: str
) -> str | None:
    """Abre o dialogo modal e devolve a escolha (`None` = cancelou)."""
    dialogo = ProviderChoiceDialog(app, configured, models, preselected)
    try:
        dialogo.win.grab_set()
    except tk.TclError:
        pass
    app.root.wait_window(dialogo.win)
    return dialogo.result
