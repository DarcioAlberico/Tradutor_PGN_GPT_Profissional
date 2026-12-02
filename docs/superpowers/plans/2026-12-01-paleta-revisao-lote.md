# Sete comandos de revisão em lote

Objetivo: avançar RG-035 e RG-063 tornando ações de seleção e sugestões acessíveis pela paleta do editor.

Implementar comandos para marcar a página, marcar resultados filtrados, limpar marcação, verificar e exportar marcadas, aplicar sugestão selecionada e pré-visualizar todas. Usar os fluxos existentes e reavaliar a disponibilidade no momento da execução. Os testes cobrirão seleção vazia, sugestão indisponível, troca de estado, e uma janela real; os fluxos existentes continuam responsáveis por salvar, confirmar e apresentar prévia.

1. Escrever testes de despacho e disponibilidade e observá-los falhar.
2. Adicionar comandos e condições à paleta existente sem duplicar os fluxos de edição.
3. Verificar a janela e os testes de lote, executar lint e registrar o avanço e limites no roadmap.
