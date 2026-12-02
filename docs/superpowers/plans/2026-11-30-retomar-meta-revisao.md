# Retomada explícita da meta de revisão

- Guardar uma fotografia versionada da meta e IDs distintos no ponto de revisão existente, sem gravação automática por ação.
- Validar integralmente os dados antes de mudar a janela; preservar sessões atuais em caso de erro ou cancelamento.
- Restaurar a sessão somente após o ponto e sua identidade serem aceitos; pontos antigos não mudam a sessão.
- Confirmar substituição de uma sessão ativa diferente, mantendo restauração da navegação independente de falhas.
- Testar persistência, deduplicação, cancelamento, dados inválidos e compatibilidade; documentar riscos de reutilização de IDs.
