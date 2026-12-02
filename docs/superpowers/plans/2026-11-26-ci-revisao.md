# Estabilização e separação do CI

**Objetivo:** avançar RG-002 e RG-070, corrigindo testes que descrevem contratos antigos e tornando explícita a separação entre testes de interface e demais testes.

**Abordagem:** preservar as verificações sobre o glossário distribuído, inclusive quando o arquivo do usuário divergir. Corrigir a expectativa de provedores para incluir LibreTranslate e limitar a verificação de geometria ao método que cria a janela principal, sem permitir chamadas contraditórias nele. Marcar testes que usam Tk e executar as duas categorias no CI com mypy e interface obrigatórios e dependências travadas.

1. Reproduzir as duas falhas de contrato obsoleto e corrigir asserções para o comportamento atual sem eliminar a garantia.
2. Marcar as classes de interface, incluindo fixtures especiais, e verificar a seleção por coleta do pytest.
3. Tornar bloqueantes mypy e testes de janela; usar o lock na sincronização.
4. Executar testes focados, coleção por marcadores e lint. Manter reportadas as divergências reais do glossário local.
