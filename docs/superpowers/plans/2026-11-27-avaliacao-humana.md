# Avaliação humana pareada (RG-060)

Ferramenta local por linha de comando: ler amostras JSON com original, dois
resultados e estratos declarados; gerar fichas cegas embaralhadas e chave
separada; receber decisões booleanas de aceitação sem edição; conferir a
identidade das fichas; e produzir taxas, intervalos de Wilson e comparação
pareada para julgamentos completos, também por estrato. Não presumir que
resultados pendentes foram rejeitados. Não enviar dados ou sobrescrever arquivos.

1. Testar criação, cegamento, ordenação, dados incompletos e inválidos,
   detecção de fichas trocadas, intervalos e comparação por estrato.
2. Implementar funções puras e CLI local em `tradutor_pgn/human_evaluation.py`.
3. Testar a CLI em diretório temporário e documentar formato e limitações.
