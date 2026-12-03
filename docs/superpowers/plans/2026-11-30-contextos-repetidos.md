# Diagnóstico de contextos repetidos

- Ler FENs das ocorrências registradas de um comentário em blocos, em uma consulta somente leitura e cancelável.
- Comparar os quatro primeiros campos da FEN, contando dados ausentes ou estruturalmente inválidos sem presumir equivalência semântica.
- Expor resultado agregado pela paleta do editor; não incluir textos ou caminhos e rejeitar resultado se a linha atual mudar.
- Testar posições distintas e repetidas, campos de relógio, dados ausentes, limite e cancelamento; documentar que o diagnóstico não muda a memória de tradução.
