# Evento de saída publicada

- Definir evento imutável e formatador humano para publicação concluída, contendo identificador e metadados agregados sem caminho ou texto do PGN.
- Emitir somente após a publicação atômica, fora do bloqueio de publicação; falhas do observador não alteram o resultado nem removem a saída.
- Propagar um observador opcional pelo worker sem mudar chamadas existentes; manter logs e comportamento anteriores.
- Testar publicação, cancelamento, erro, falha do observador e preservação dos dados; documentar que o restante de RG-072 continua pendente.
