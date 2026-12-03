# Inventário do lock junto das entregas

**Objetivo:** avançar RG-052 gerando o inventário CycloneDX do lock na criação completa das entregas.

**Abordagem:** usar a exportação validada existente depois da geração do instalador e portátil e antes da publicação dos hashes e metadados. Incluir o hash do inventário na proveniência. A geração somente do executável continua independente. O inventário continua identificado como dependências do lock, não como inspeção integral do artefato.

1. Testar integração, falha da exportação e vínculo por hash em sandbox.
2. Integrar ao roteiro e manter arquivo anterior quando a exportação falhar.
3. Atualizar a documentação e executar os testes de build e inventário.
