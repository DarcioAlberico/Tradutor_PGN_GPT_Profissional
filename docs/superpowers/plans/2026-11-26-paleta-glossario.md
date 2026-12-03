# Paleta contextual do glossário — plano de implementação

**Objetivo:** estender RG-035 ao editor de glossário com sete ações existentes, acessíveis por Ctrl+K e com seus atalhos visíveis.

**Abordagem:** reutilizar a janela de paleta da aplicação com provedores de comandos e execução específicos do editor. As ações delegam aos métodos existentes para conservar confirmações, validações e navegação filtrada. Não criar atalhos globais novos nem modificar o catálogo diretamente.

**Tecnologia:** Python, Tkinter, CustomTkinter, pytest.

1. Cobrir com testes as sete ações, atalhos mostrados, pesquisa e execução.
2. Generalizar a paleta existente sem mudar os comandos da janela principal.
3. Integrar Ctrl+K ao glossário e reutilizar a janela aberta; testar com a janela real.
4. Registrar o avanço parcial no RG-035 e executar os testes relevantes e a suíte completa possível.

**Limites:** o restante de RG-035 e a validação com tecnologias assistivas permanecem pendentes; nenhuma operação em dados reais.
