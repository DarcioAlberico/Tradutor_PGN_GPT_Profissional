# Auditoria do lock em três sistemas

**Objetivo:** ampliar RG-052 para que dependências condicionais de Windows, Linux e macOS possam ser incluídas pela auditoria.

**Abordagem:** executar o workflow existente em matriz de sistemas GitHub, usando PowerShell e `Join-Path` de forma portátil. Cada runner avalia os marcadores do seu próprio Python; não se afirma cobertura de todas as versões ou arquiteturas. Uma falha não cancela as outras plataformas.

1. Adicionar a matriz e caminhos portáveis.
2. Verificar sintaxe YAML, comandos locais e documentar os limites.
