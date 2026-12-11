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


import sys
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

    def _fechar_durante_o_recolor(self, classe):
        """Abre a janela e a fecha no mesmo tique do recolor agendado.

        `resizable` agenda o recolor a +10 ms; o fechamento, registrado depois e
        para o mesmo instante, e processado pelo `update()` de dentro dele — a
        mesma ordem de eventos da tarefa instantanea na abertura do programa.
        """
        janela = classe(self.root)
        janela.resizable(False, False)
        janela.after(10, janela.destroy)

        self.root.after(300, self.root.quit)
        self.root.mainloop()
        return janela

    def test_without_the_guard_the_race_is_real(self):
        """Controle: prova que o cenario abaixo reproduz o defeito."""

        SemGuarda = _toplevel_sem_guarda()

        self._fechar_durante_o_recolor(SemGuarda)

        self.assertTrue(
            any("bad window path name" in erro for erro in self.erros),
            f"o cenario nao reproduziu a corrida; erros: {self.erros}",
        )

    def test_with_the_guard_closing_mid_recolor_is_silent(self):
        ComGuarda = _toplevel_sem_guarda()

        self.assertTrue(guard_ctk_toplevel_titlebar(ComGuarda))
        janela = self._fechar_durante_o_recolor(ComGuarda)

        self.assertFalse(janela.winfo_exists())
        self.assertEqual(self.erros, [])

    def test_a_live_window_still_comes_back_from_the_recolor(self):
        """A guarda so suprime: com a janela viva, o CTk a mostra de novo."""

        ComGuarda = _toplevel_sem_guarda()

        guard_ctk_toplevel_titlebar(ComGuarda)
        janela = ComGuarda(self.root)
        janela.resizable(False, False)

        self.root.after(300, self.root.quit)
        self.root.mainloop()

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
