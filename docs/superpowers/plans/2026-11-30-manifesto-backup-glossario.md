# Manifesto opcional de backup do glossário

- Produzir JSON versionado apenas com impressão lógica, revisão, escopo e contagens agregadas da fotografia validada.
- Salvar exclusivamente em novo arquivo escolhido pelo usuário; não substituir backup, manifesto ou outros dados.
- Ler manifesto escolhido com tamanho limitado, rejeitar campos e valores inválidos e comparar com a fotografia já inspecionada.
- Mostrar que o resultado não autentica origem, não verifica alterações após a inspeção e não prova restauração; não incluir nomes nem textos de regras.
- Testar serialização, divergências, entradas inválidas, preservação de arquivos existentes e integração com o relatório.
