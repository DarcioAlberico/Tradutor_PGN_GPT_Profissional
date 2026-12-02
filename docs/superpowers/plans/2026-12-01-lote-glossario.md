# Revisão em lote do glossário

Objetivo: avançar RG-023 permitindo alterar tipo, escopo e prioridade nas regras marcadas.

O catálogo executará a alteração em uma transação condicionada à revisão global, validará cada entrada e recusará duplicatas; a interface pedirá os valores, mostrará uma prévia e só aplicará após confirmação. Rascunhos serão preservados ao cancelar, e mudanças simultâneas cancelarão o lote. Alterar para automática afeta traduções futuras e deve ser indicado na confirmação.

1. Testar e implementar a operação transacional do catálogo, incluindo colisões e revisões obsoletas.
2. Integrar seleção marcada, valores, confirmação e tratamento de erros ao editor e à paleta.
3. Executar testes focados e a suíte aplicável; registrar limites no roadmap.
