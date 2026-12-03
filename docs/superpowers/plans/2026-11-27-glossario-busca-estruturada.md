# Busca estruturada no glossário

RG-023: acrescentar busca por original, substituição, tipo, escopo e prioridade,
valores entre aspas e exclusão de campos. Termos comuns continuam pesquisando
todos os campos. Os filtros atuais continuam combináveis. Prioridade aceita
inteiros e comparações =, <, <=, > e >=; operadores inválidos não casam.

1. Testar cada campo, frases, exclusão, comparação, acentos, composição com
   facetas, consulta parcial e ausência de diagnósticos desnecessários.
2. Implementar interpretação restrita aos prefixos reconhecidos e integração
   à filtragem, com interpretação única por consulta.
3. Documentar exemplos no tooltip e no roadmap; validar testes e lint.
