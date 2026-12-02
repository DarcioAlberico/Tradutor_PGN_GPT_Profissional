# Inspeção independente de backup do glossário

- Reutilizar cópia consistente e validação de backups SQLite para extrair revisão, escopo, contagens por fase e impressão digital lógica.
- Disponibilizar inspeção separada da restauração por comando na paleta, em segundo plano, com cancelamento entre etapas e relatório copiável sem textos de regras ou caminhos.
- Não afirmar autenticidade, comparação com valor anterior ou integridade de backups legados. Não criar manifesto lateral nem alterar o backup.
- Testar preservação dos dados, rejeição de backups inválidos, mudanças de conteúdo e interação; atualizar RG-026.
