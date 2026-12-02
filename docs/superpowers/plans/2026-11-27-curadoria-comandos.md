# Paleta de curadoria: sete ações

O RG-035 pede ações contextuais pesquisáveis, com disponibilidade conferida
novamente na execução. A paleta da curadoria ganhará comandos para página
anterior, próxima, primeira e última; restauração de ignoradas filtradas;
retomada de adiadas filtradas; e criação de regra automática. Os comandos
delegam às ações e confirmações existentes, sem mudar as regras de negócio.

1. Em `tests/test_curation_command_palette.py`, testar busca, delegação,
   limites de paginação, disponibilidade sem seleção e rechecagem dos botões.
2. Em `tradutor_pgn/command_palette.py`, expor os sete comandos e usar os
   estados atuais dos botões adequados. Páginas chamam `page_shortcut`.
3. Executar os testes de paleta e curadoria e verificar lint; atualizar RG-035
   sem declarar o item integralmente concluído.
