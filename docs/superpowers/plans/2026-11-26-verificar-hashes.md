# Verificação local das entregas

**Objetivo:** permitir verificar os arquivos a partir do manifesto SHA-256 criado pelo build (RG-052).

**Abordagem:** comando local lê o manifesto e confere os arquivos ao lado dele, sem executar nada. Recusa caminhos absolutos, subpastas, duplicatas e formato inválido; não autentica a origem do manifesto. Retorna erro em falhas ou divergências.

1. Testar os casos íntegro, modificado, ausente e manifesto adulterado.
2. Expor o verificador via CLI e documentar as limitações.
