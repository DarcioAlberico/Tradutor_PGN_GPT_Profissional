"""`guard_ctk_toplevel_titlebar`: janela fechada no meio do recolor do CTk.

O defeito apareceu no programa instalado, na primeira abertura: dois dialogos
"Erro inesperado" com `bad window path name ".!ctktoplevel"`. A janela de
progresso da reavaliacao de qualidade fechava DENTRO do `update()` que o
`_windows_set_titlebar_color` do CustomTkinter roda, e os `after` que ele
agenda em seguida (`deiconify` e `focus`) apontavam para a janela morta.

Cada teste usa uma SUBCLASSE nova de `CTkToplevel`, para a guarda nao vazar
para os outros modulos da suite — e para o teste de controle poder mostrar a
corrida acontecendo sem ela.

A subclasse recebe o metodo ORIGINAL do CustomTkinter (`__wrapped__`), e nao o
herdado: qualquer teste que construa o `PGNTranslatorApp` instala a guarda na
`CTkToplevel` global, e na suite completa o controle herdava a protecao e
deixava de reproduzir a corrida.
"""


import contextlib
import io
import sys
import time
import unittest

import customtkinter as ctk

from gui_harness import GuiTestCase
from tradutor_pgn.window_utils import guard_ctk_toplevel_titlebar


def _toplevel_sem_guarda():
    """Subclasse nova de `CTkToplevel` com o recolor original, sem guarda."""
    herdado = ctk.CTkToplevel._windows_set_titlebar_color
    original = getattr(herdado, "__wrapped__", herdado)

    class Janela(ctk.CTkToplevel):
        _windows_set_titlebar_color = original

    return Janela


@unittest.skipUnless(sys.platform.startswith("win"), "o recolor da barra so existe no Windows")
class CtkToplevelGuardTests(GuiTestCase):
    def setUp(self):
        super().setUp()
        self.erros = []
        self.root.report_callback_exception = (
            lambda tipo, valor, _tb: self.erros.append(f"{tipo.__name__}: {valor}")
        )

    def _pump_until(self, condicao, timeout=10.0):
        """Roda o `mainloop()` de verdade ate a condicao valer (ou o prazo).

        Prazo, e nao um tempo fixo: numa area de trabalho oculta
        (`ferramentas/rodar_oculto.py`) cada esconder/mostrar de janela leva ~2 s,
        e um `after(300, quit)` encerrava o laco antes de o CTk sequer agendar o
        `deiconify` — o controle "nao reproduzia" e a janela viva ficava
        `withdrawn`. Na tela visivel tudo acaba em poucos milissegundos.
        """
        limite = time.monotonic() + timeout
        alcancada = {"ok": False}

        def checar():
            if condicao():
                alcancada["ok"] = True
                self.root.quit()
            elif time.monotonic() > limite:
                self.root.quit()
            else:
                self.root.after(10, checar)

        self.root.after(0, checar)
        self.root.mainloop()
        return alcancada["ok"]

    def _pump_for(self, segundos):
        fim = time.monotonic() + segundos
        self._pump_until(lambda: time.monotonic() >= fim, timeout=segundos + 1)

    def _fechar_durante_o_recolor(self, classe):
        """Abre a janela e a fecha no mesmo tique do recolor agendado.

        `resizable` agenda o recolor a +10 ms; o fechamento, registrado depois e
        para o mesmo instante, e processado pelo `update()` de dentro dele — a
        mesma ordem de eventos da tarefa instantanea na abertura do programa.
        """
        janela = classe(self.root)
        janela.resizable(False, False)
        janela.after(10, janela.destroy)
        return janela

    def test_without_the_guard_the_race_is_real(self):
        """Controle: prova que o cenario abaixo reproduz o defeito."""

        SemGuarda = _toplevel_sem_guarda()

        self._fechar_durante_o_recolor(SemGuarda)
        self._pump_until(lambda: self.erros)

        self.assertTrue(
            any("bad window path name" in erro for erro in self.erros),
            f"o cenario nao reproduziu a corrida; erros: {self.erros}",
        )

    def test_with_the_guard_closing_mid_recolor_is_silent(self):
        ComGuarda = _toplevel_sem_guarda()

        self.assertTrue(guard_ctk_toplevel_titlebar(ComGuarda))
        console = io.StringIO()
        with contextlib.redirect_stdout(console):
            janela = self._fechar_durante_o_recolor(ComGuarda)
            self.assertTrue(self._pump_until(lambda: not janela.winfo_exists()))
            # O `update()` do recolor ja voltou; os `after` de +5/+10 ms que ele
            # agendou precisam de tempo para disparar (e, com a guarda, nao fazer nada).
            self._pump_for(1.0)

        self.assertFalse(janela.winfo_exists())
        self.assertEqual(self.erros, [])
        # O original pede o `winfo_id` da janela morta e faz `print(TclError)`;
        # a importacao dos 106 CSV do usuario imprimiu 7 desses no console.
        self.assertNotIn("bad window path name", console.getvalue())

    def test_a_recolor_inside_another_keeps_the_outer_one_guarded(self):
        """Dois `resizable` seguidos: o `update()` do primeiro recolor roda o
        segundo, e e este que ve o fechamento. Ao terminar, ele nao pode levar
        embora a guarda do primeiro, que ainda vai agendar o `deiconify`."""
        ComGuarda = _toplevel_sem_guarda()

        self.assertTrue(guard_ctk_toplevel_titlebar(ComGuarda))
        with contextlib.redirect_stdout(io.StringIO()):
            janela = ComGuarda(self.root)
            janela.resizable(False, False)
            janela.resizable(False, False)
            janela.after(10, janela.destroy)
            self.assertTrue(self._pump_until(lambda: not janela.winfo_exists()))
            self._pump_for(1.0)

        self.assertEqual(self.erros, [])

    def test_a_live_window_still_comes_back_from_the_recolor(self):
        """A guarda so suprime: com a janela viva, o CTk a mostra de novo."""

        ComGuarda = _toplevel_sem_guarda()

        guard_ctk_toplevel_titlebar(ComGuarda)
        # Conta os "mostrar de volta": um do recolor do construtor, outro do
        # recolor que o `resizable` agenda — e e esse segundo que interessa.
        voltas = []
        revert_original = ComGuarda._revert_withdraw_after_windows_set_titlebar_color

        def contar(janela_):
            revert_original(janela_)
            voltas.append(janela_.state())

        ComGuarda._revert_withdraw_after_windows_set_titlebar_color = contar
        janela = ComGuarda(self.root)
        janela.resizable(False, False)

        self.assertTrue(
            self._pump_until(lambda: len(voltas) >= 2),
            f"o CTk nao mostrou a janela de volta depois do recolor: {voltas}",
        )
        self.assertEqual(voltas[-1], "normal")

        self.assertEqual(self.erros, [])
        self.assertEqual(janela.state(), "normal")
        self.assertNotIn("after", janela.__dict__, "o `after` sombreado vazou")
        janela.destroy()

    def test_installing_twice_wraps_once(self):
        ComGuarda = _toplevel_sem_guarda()

        guard_ctk_toplevel_titlebar(ComGuarda)
        primeira = ComGuarda._windows_set_titlebar_color
        self.assertTrue(guard_ctk_toplevel_titlebar(ComGuarda))
        self.assertIs(ComGuarda._windows_set_titlebar_color, primeira)

    def test_a_ctk_without_the_method_is_left_alone(self):
        class Outra:
            pass

        self.assertFalse(guard_ctk_toplevel_titlebar(Outra))


if __name__ == "__main__":
    unittest.main()
