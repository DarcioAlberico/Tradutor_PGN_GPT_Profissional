# Hashes das entregas

**Objetivo:** avançar RG-052 criando SHA-256 do instalador e do pacote portátil produzidos na mesma execução.

**Abordagem:** uma função separada lê os dois arquivos por blocos e só publica o arquivo de hashes após conseguir ler ambos. O roteiro chama a função depois dos dois empacotamentos; não examina arquivos antigos, dados do usuário nem a pasta do programa. Hashes detectam alterações, mas não autenticam autoria.

1. Testar hashes, arquivos ausentes e preservação de arquivo anterior em falhas.
2. Integrar ao roteiro somente depois do instalador e do portátil.
3. Verificar os testes de build existentes e documentar como conferir os hashes.
