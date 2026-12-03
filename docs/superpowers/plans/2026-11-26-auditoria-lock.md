# Auditoria periódica do lock

**Objetivo:** avançar RG-052 com auditoria repetível das versões resolvidas no Windows.

**Abordagem:** workflow independente, acionado manualmente ou semanalmente, exporta o lock com todos os extras/grupos e audita as versões aplicáveis ao runner usando pip-audit fixado. Não altera dependências, não ignora avisos e não publica dados do usuário. Marcadores excluídos pela plataforma não são auditados nessa execução.

1. Validar o export e a execução real do auditor.
2. Adicionar workflow que falha em aviso ou erro e não modifica o lock.
3. Registrar resultados e limites, sem afirmar que uma indicação prova comprometimento.
