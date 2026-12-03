# Desfecho observado nas métricas

- Emitir evento imutável de conclusão quando uma execução possui registro, usando o mesmo desfecho e contagens já calculados pelo worker.
- Indicar se o registro final foi gravado; não incluir caminhos, comentários ou IDs e não alterar o comportamento em falha do observador.
- Adicionar o desfecho às métricas locais; manter nulo quando não houver evento e não inferi-lo a partir do estado da janela.
- Testar conclusão, falha, exceção, erro ao gravar o registro, preservação da saída e exportação agregada; atualizar o roadmap.
