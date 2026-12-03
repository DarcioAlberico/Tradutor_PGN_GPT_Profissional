# Meta local de revisão

- Manter meta e conjunto de IDs verificados explicitamente durante a sessão na memória da janela.
- Registrar somente após confirmação de gravação individual no banco; contar cada ID uma vez, inclusive reverificações, e não incluir propagação ou operações em lote.
- Permitir definir ou alterar meta, consultar e copiar progresso e reiniciar mediante confirmação pela paleta.
- Não persistir dados nem alegar que IDs permanecem verificados após alterações posteriores. A retomada existente continua separada.
- Cobrir estado puro, verificação real, repetição, cancelamento e reinício; atualizar RG-063.
