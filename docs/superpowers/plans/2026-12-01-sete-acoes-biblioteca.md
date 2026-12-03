# Sete ações da biblioteca Implementation Plan

**Goal:** Ampliar RG-035 com sete comandos úteis da biblioteca.

**Architecture:** A paleta delega à janela, mantém cada filtro independente e reavalia o estado antes de executar. Cancelamentos usam os mecanismos existentes, sem afetar operações distintas.

**Tech Stack:** Python, CustomTkinter, pytest.

**Spec:** `REVISAO_GERAL.md`, RG-031 e RG-035.

## Global Constraints

- Preservar os dados e alterações atuais; não usar rede nem modificar pacotes.
- Cancelar somente operação ativa e ainda não cancelada; não prometer cancelamento imediato de adaptador externo.
- Limpar cada faceta para seu valor de todos sem alterar outras escolhas.

## Review Focus

- Operação encerra entre exibição e execução: recusar pelo estado atualizado.
- Cancelamento já solicitado: recusar repetição.
- Filtro já está em todos: explicar indisponibilidade.
- Filtros alterados preservam as outras facetas e a busca.
- Operação em lote tem cancelamento próprio e não é confundida com verificação individual.

## Tarefas

- [x] Escrever e executar testes falhos de comandos, facetas, cancelamentos e estados de corrida.
- [x] Implementar três limpezas individuais, três cancelamentos e inspeção de temporários antigos.
- [x] Verificar janela real, testes afetados e estilo; atualizar roadmap com limites.
