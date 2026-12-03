# Adiar candidatos de curadoria

**Objetivo:** avançar RG-022 com a decisão explícita de adiar uma troca por obra e par de idiomas, sem modificar o glossário nem traduções.

**Abordagem:** guardar apenas identificadores já derivados por `candidate_key` em uma seção separada de configurações, com o mesmo bloqueio entre processos das decisões ignoradas. Adiada e ignorada são mutuamente exclusivas; alternar uma decisão remove a outra atomicamente. Uma troca adiada não pode criar regra, inclusive quando outra janela a adia durante a confirmação. A restauração remove somente a decisão de adiar. Versões antigas não conhecem a nova seção.

**Entregas:** persistência e concorrência; ação adiar/retomar; filtro de adiadas; retomada em lote dos resultados filtrados; bloqueio de criação concorrente; indicação em resumo; comandos acessíveis pela paleta.

1. Testar persistência, isolamento por chave, exclusão mútua, falhas e concorrência com os mecanismos reais.
2. Implementar a camada de estado, preservando configurações e decisões existentes.
3. Testar filtros, estado e ações na janela real; integrar controles e paleta sem mudanças no catálogo.
4. Atualizar a Revisão Geral e executar testes focados e gerais; informar limites e falhas preexistentes.
