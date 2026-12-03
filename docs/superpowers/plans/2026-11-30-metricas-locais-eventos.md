# Exportação de métricas locais

- Agregar eventos existentes em memória, com bloqueio entre thread de trabalho e interface, sem armazenar caminhos, texto ou identificadores de pacote.
- Iniciar coletor independente para tradução e reprocessamento, vinculado à execução aprovada; não coletar quando o usuário cancelar antes de iniciar.
- Oferecer exportação manual JSON em arquivo novo pela paleta, marcando fotografia em andamento e descrevendo cobertura parcial.
- Testar contagens por evento, concorrência, privacidade, preservação de arquivos existentes e os dois caminhos de inicialização.
- Não inferir estado final, tentativas HTTP totais, sucesso ou dados não observados; documentar limites e ausência de envio automático.
