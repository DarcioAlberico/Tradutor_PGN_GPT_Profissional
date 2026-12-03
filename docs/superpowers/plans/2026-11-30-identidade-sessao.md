# Conferência das identidades da sessão

- Na gravação explícita, calcular hashes canônicos de original e par de idiomas dos IDs contados, em uma fotografia de leitura, recusando itens ausentes.
- Na retomada, validar dados e comparar todos os hashes antes de mudar navegação ou sessão. Pontos anteriores sem hashes exigem ciência do limite antes de restaurar contagens.
- Preservar o ponto anterior se a coleta falhar; tratar alterações concorrentes como risco residual após a consulta.
- Testar IDs ausentes/reutilizados, ambiguidades com NUL, pontos antigos e sessão preservada em falhas. Atualizar RG-063.
