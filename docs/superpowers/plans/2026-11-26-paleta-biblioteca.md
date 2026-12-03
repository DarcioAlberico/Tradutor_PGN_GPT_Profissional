# Paleta contextual da Biblioteca

**Objetivo:** avançar RG-034/035 permitindo localizar e executar comandos da Biblioteca por teclado.

**Abordagem:** reutilizar `CommandPalette`, com comandos locais que chamam métodos existentes. A disponibilidade é recalculada na execução; paginação respeita filtros e carregamento, e verificação em lote respeita as operações em curso. `Ctrl+K` e um botão visível abrem uma única paleta por janela.

1. Testar comandos, indisponibilidade e mudança de estado antes da execução.
2. Testar abertura, foco, pesquisa e delegação na janela real.
3. Integrar e documentar sem alterar filtros ou dados dos pacotes.
