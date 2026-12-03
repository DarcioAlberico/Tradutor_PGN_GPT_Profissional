# Paleta contextual do editor de traduções

**Objetivo:** avançar RG-034 e RG-035 permitindo localizar ações de revisão e seus atalhos no editor de traduções.

**Abordagem:** reutilizar a paleta existente com comandos contextuais ligados aos métodos reais do editor. Respeitar as verificações já existentes, preservar rascunhos e manter a janela principal independente. Mostrar os atalhos existentes, sem criar novos atalhos para operações destrutivas.

1. Testar a lista de comandos, pesquisa por nome e atalho e delegação.
2. Testar abertura e execução na janela real, inclusive reutilização da paleta.
3. Integrar o botão visível e Ctrl+K ao editor.
4. Executar testes focados, lint e verificações pertinentes; registrar o escopo e limitações na Revisão Geral.
