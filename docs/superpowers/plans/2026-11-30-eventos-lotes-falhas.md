# Eventos de lotes e falhas

- Acrescentar eventos imutáveis para início de lote lógico e falhas agregadas, com índices locais e contagem, sem textos nem caminhos.
- Emitir falhas nos mesmos pontos que incrementam o contador, distinguindo resposta rejeitada, ausência de resposta e itens não tentados após disjuntor.
- Usar emissor de melhor esforço comum ao worker e à publicação; exceções do observador não interrompem a execução.
- Testar lote em cache, falha integral e fallback, isolamento do observador e formatação. Não alegar que eventos são entrega garantida ou cobertura completa de RG-072.
