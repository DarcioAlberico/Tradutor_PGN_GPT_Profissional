# Verificação da proveniência local

**Objetivo:** permitir conferir se o registro de proveniência corresponde ao manifesto de hashes e ao inventário do lock gerados com ele.

**Abordagem:** estender o verificador de entregas com opção explícita para o JSON de proveniência. Validar estrutura e hashes; obter o nome do inventário a partir do manifesto já validado e somente na mesma pasta. Não autenticar autoria nem afirmar que os artefatos são confiáveis.

1. Testar registro íntegro, hashes trocados e formato inválido.
2. Expor a opção na linha de comando e manter a verificação sem proveniência compatível.
3. Documentar que o controle detecta inconsistências, não falsificações coordenadas.
