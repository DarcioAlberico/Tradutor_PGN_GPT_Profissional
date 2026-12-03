# Evento de limite Google experimental

- Acrescentar `RateLimited` imutável com motor e origem do sinal, sem texto, endereço ou tempo presumido.
- Emitir no controlador de ritmo após registrar HTTP 429 ou exceção genérica de limite da biblioteca, sem interferir em cooldown, tentativas ou cancelamento.
- Encaminhar observador opcional do worker ao controlador apenas para os dois motores experimentais; continuar sem eventos equivalentes para outros provedores.
- Testar sinais distintos, ausência em 200/403, repetição por tentativa, falha do observador e integração do worker; documentar limites.
