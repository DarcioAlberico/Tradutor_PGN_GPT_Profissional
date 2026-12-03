# Navegação por aviso QA frequente

- Consultar apenas traduções não verificadas com aviso QA nos filtros ativos; classificar pela contagem de ocorrências registradas no arquivo filtrado ou em todos os arquivos e desempatar por ID.
- Excluir a linha atual e informar ausência de outro aviso. Não interpretar ocorrências ausentes como frequência conhecida de zero.
- Executar a consulta em segundo plano, observando cancelamento SQLite; antes de navegar conferir filtros, linha atual e elegibilidade novamente.
- Reutilizar navegação existente e permitir retorno; expor pela paleta com nome que descreve o critério, sem afirmar que há avaliação de gravidade.
- Testar filtros, empates, ausências, cancelamento, interface e concorrência. Registrar que RG-062 continua parcial.
