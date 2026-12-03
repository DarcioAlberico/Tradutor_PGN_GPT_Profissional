# Proveniência local das entregas

**Objetivo:** avançar RG-052 registrando commit, estado limpo/sujo, versão e hash do lock junto das entregas.

**Abordagem:** registrar somente metadados do repositório e hashes, sem caminhos ou nomes de arquivos alterados. Ausência de Git é declarada; o registro não prova autoria nem substitui assinatura. Publicação atômica após geração dos hashes.

1. Testar repositório limpo/sujo e ausência de Git usando diretórios temporários.
2. Gerar JSON junto das entregas após hashes válidos e registrar suas limitações.
