# Revisão Geral — PGN Tradutor Pro

Data da revisão: 23 de outubro de 2026  
Estado: proposta consolidada; nenhuma ação abaixo deve ser considerada implementada sem teste e medição.  
Escopo: aplicação, pipeline, Google e LLMs, glossário, banco, interface, ícones, produtividade, empacotamento, testes e operação.

## 1. Resumo executivo

O PGN Tradutor Pro já não é um protótipo. Ele tem um domínio rico, cuidados incomuns com integridade de PGN, cache por par de idiomas, revisão profissional, histórico, rollback de execução, glossário com escopo, instalador e uma suíte de 1.809 testes coletados. O ROADMAP original registra medições e decisões com qualidade acima da média.

O risco agora mudou de natureza: não é falta de funcionalidades básicas, e sim crescimento sem uma arquitetura proporcional. Quatro arquivos concentram 15.797 linhas (`edit_window.py`, `database.py`, `glossario.py` e `glossary_editor.py`), e `run_translation` concentra quase todo o pipeline em uma função iniciada em `translation_worker.py:230`. Isso aumenta o custo de cada mudança, dificulta testes na interface correta e torna o conhecimento dependente de comentários extensos.

### Veredito

| Área | Estado | Principal decisão |
|---|---|---|
| Correção do PGN | forte | preservar as garantias existentes e adicionar corpus dourado |
| Qualidade de tradução | forte com LLM; desigual no Google | medir aceitação humana por motor e par de idiomas |
| Google gratuito | risco alto | retirar `google-gtx` da posição de padrão seguro |
| Glossário | poderoso, porém difícil de operar | transformar em módulo profundo e fluxo de curadoria |
| Desempenho | bom nos caminhos já medidos | criar benchmarks permanentes e orçamento de regressão |
| Interface | funcional, densa e textual | redesenhar por tarefas, com navegação e comandos consistentes |
| Acessibilidade | parcial e pouco verificada | auditoria de teclado, foco, escala e leitor de tela |
| Engenharia | muitos testes, módulos grandes | modularizar por interfaces de domínio, não por helpers |
| CI/release | boa base, guardas vencidas | tornar GUI e tipos bloqueantes; testar o artefato instalado |
| Segurança/privacidade | razoável no Windows | consentimento de envio, política de dados e segredos fora do Windows |

### Prioridades imediatas

**Revisão em 06/11/2026:** a lista abaixo preserva a ordem do diagnóstico
original. A cópia integrada já possui a publicação transacional e o CI do PR #7
passou com verificações bloqueantes; esses resultados não comprovam o instalador
nem a recuperação integral dos dados. O próximo trabalho operacional é RG-003:
verificação somente de leitura e ensaio de restauração em diretório temporário.
Para RG-036, permanecem a precisão mínima, a estabilidade e a auditoria de
distribuição do LanguageTool.

1. **P0 — glossário:** corrigir a deduplicação que pode apagar entradas legítimas de outra fase ou escopo e a identidade ambígua usada para atualizar/excluir.
2. **P0 — saída:** tornar a publicação do PGN e do pacote traduzido atômica; hoje um crash pode deixar um PGN parcial com aparência de saída válida.
3. **P0 — Google:** não tratar `google-gtx` como serviço estável ou autorizado; oferecer API oficial e modo experimental explicitamente identificado.
4. **P0 — CI:** remover os `continue-on-error` cuja validade terminou em 30/09/2026 e investigar qualquer flake antes de bloquear merge.
5. **P0 — dados:** testar restauração real e consistência de `traducoes.db`, glossário, configurações e nova pasta `Minhas Traduções`.
6. **P1 — arquitetura:** extrair um módulo profundo `TranslationJob` do worker e um módulo profundo `GlossaryCatalog` da dupla arquivo/SQLite/editor.
7. **P1 — produto:** reconstruir a janela principal como centro de trabalho, com foco em “selecionar → estimar → traduzir → revisar → exportar”.
8. **P1 — português:** ampliar o Hunspell existente para um assistente local que ofereça correções ortográficas e concordâncias explicáveis, sem alteração automática.

## 2. Método e evidências

Esta revisão combinou:

- leitura de `README.md`, `SPEC.md`, `ROADMAP.md`, código de produção, testes, build e instalador;
- inventário de módulos e tamanho dos arquivos;
- coleta da suíte: **1.809 testes**;
- execução do `mypy`: sucesso nos oito módulos atualmente incluídos;
- leitura e medição do glossário real: **6.071 entradas**, sendo 5.622 sugestões, 399 automáticas e 50 de limpeza; carga do texto em ~0,085 s e análise de conflitos em ~0,015 s nesta máquina;
- pesquisa do Google em fontes primárias, registrada em [docs/PESQUISA_RISCO_GOOGLE.md](docs/PESQUISA_RISCO_GOOGLE.md);
- revisão crítica adversarial independente. Não foi usado Claude nesta sessão; nenhuma conclusão é atribuída a ele;
- princípios de módulos profundos: interface pequena, complexidade encapsulada, testes na mesma interface usada pelos chamadores.

As medições de tempo acima são fotografia desta máquina, não orçamento universal. Devem virar benchmarks repetíveis antes de orientar otimizações adicionais.

## 3. Consolidação do roadmap anterior

O `ROADMAP.md` atual é valioso como diário técnico, mas já passou de 9.500 linhas e mistura história, diagnóstico, solução, medição e estado. Esta revisão passa a ser o índice executivo. O documento antigo permanece como registro de decisões.

### O que já está consolidado e deve ser preservado

- higiene, backup, conflitos, escopo e cache SQLite do glossário;
- paginação, índices, WAL, menor uso de memória e escrita linear do PGN;
- isolamento de testes e ampla cobertura de janelas reais;
- retry, jitter, ritmo adaptativo, disjuntor e reprocessamento de falhas;
- origem e destino na chave do cache;
- preservação de lances, NAGs, anotações `[%...]`, nomes e codificação;
- contexto de ocorrência, FEN opcional, QA, histórico e estados de revisão;
- fluxo profissional com atalhos, busca, fila de avisos, rascunho e propagação;
- Google, Claude, OpenAI e DeepSeek como motores selecionáveis;
- portão de âncoras, custo estimado, saída estruturada e contexto de lances para LLMs;
- dados fora do executável instalado, versão portátil e instalador com proteção contra downgrade;
- builds reproduzíveis a partir do `uv.lock` e artefato `onedir`.

### Pendências antigas que continuam válidas

- a leitura cega do piloto de LLM ainda é a métrica humana que decide qualidade real;
- assinatura de código do executável continua pendente;
- cobertura do `mypy` alcança somente oito módulos;
- testes de janela e tipos continuam não bloqueantes no CI, apesar do prazo documentado ter expirado;
- os limites conhecidos da SPEC precisam virar backlog com dono, critério e data, em vez de permanecerem como narrativa;
- a nova organização de `Minhas Traduções` ainda não tem retenção, busca, índice, limpeza nem migração documentada.

## 4. Riscos P0

### RG-000 — deduplicação do glossário pode apagar entradas válidas

**Atualização V2 (24/10/2026):** RG-000, GL-001 e GL-002 implementados nos
commits de `6cbc5c7` a `e296589`, com identidade canônica completa,
`stable_id`/`revision` por entrada e `catalog_revision` nas operações em lote.
O editor salva/exclui por ID e revisão e apresenta comparação em conflito.
Deduplicação preserva variantes de fase/escopo; ações bulk sem transação
atômica continuam desabilitadas. O diagnóstico abaixo registra a situação
anterior à migração; os resultados da validação integrada estão no ROADMAP,
seção 30. Esta entrega não conclui o corretor de português nem os demais marcos.

**Aceitação integrada pendente:** o gate focado passou (938 testes, 1 skip,
6.467 subtestes), assim como Ruff e mypy. A suíte integral teve 2 falhas GUI
(log e alocação de menus Tk); as duas classes passaram juntas em processo
novo (17 testes). O ROADMAP, seção 30.1, registra comandos e resultados.
Não considerar a suíte verde nem concluir a aceitação global por esse recorte.

**Confirmado por execução:** três entradas com o mesmo original/substituição — `suggestion/pt`, `suggestion/it` e `cleanup/pt` — são reduzidas somente à primeira por `deduplicate_glossary_entries` (`glossario.py:1453`). A inserção, corretamente, considera `(original, substituição, fase, escopo)` e ignora apenas prioridade (`glossario.py:1498`), mas a deduplicação e os diagnósticos da UI usam apenas o par textual. O botão de exclusão em massa pode, portanto, destruir decisões semanticamente diferentes.

Há uma segunda inconsistência: a linha-base do formulário e `find_glossary_entry_index` omitem escopo. Após alteração externa que desloque o índice, atualizar ou excluir pode atingir a variante de outro escopo.

**Correção imediata:**

1. definir a identidade canônica da **entrada de glossário** como `(original normalizado, substituição normalizada, fase, escopo)`;
2. fazer deduplicação, diagnóstico, localização, update, delete, importação e UI usarem a mesma identidade;
3. recusar operação ambígua, nunca “escolher a primeira”;
4. adicionar `id` e `revision` estáveis no modelo persistente; até a migração, usar hash/revisão do arquivo e identidade completa;
5. desabilitar temporariamente “Deduplicar/Excluir duplicadas” se a correção não puder entrar imediatamente;
6. criar regressões cruzando fase × escopo × prioridade e concorrência externa.

**Aceite:** nenhuma combinação legítima de fase/escopo é removida; alteração externa causa conflito explícito; undo/backup identifica exatamente o que mudou.

### RG-000B — publicação do PGN não é atômica

**Recuperação e quarentena (02/12/2026):** a paleta da Biblioteca oferece
**Recuperar temporários antigos verificados** e **Mover temporários antigos
para quarentena** (`staging_maintenance.py`), ambos com confirmação. A
recuperação publica, com nome livre e sob o mesmo bloqueio da publicação
normal, somente pastas com pelo menos 24 horas cujos hashes conferem com o
manifesto; se o nome final já existir, pasta e PGN traduzido recebem o sufixo
numérico e o manifesto é regravado. As demais pastas ficam no lugar. A
quarentena move as pastas antigas para `.temporarios-descartados/<data UTC>/`
dentro da biblioteca, nunca as apaga e não aparece como pacote. A idade não
prova abandono: uma instância que ainda escreva numa pasta antiga pode perder
a publicação (no Windows, pasta com arquivo aberto não é movida). Hashes
coincidentes não autenticam o manifesto. Limpeza automática na inicialização e
durabilidade após queda de energia continuam fora do escopo.

**Progresso (13/11/2026):** a geração escreve em temporário exclusivo no
mesmo diretório e só substitui o PGN de destino após concluir a gravação;
falhas preservam o arquivo anterior e removem o temporário da tentativa. A
publicação de pacotes já prepara original, tradução e manifesto em diretório
temporário antes de publicá-los. Recuperação de temporários após encerramento
abrupto e garantias de durabilidade após queda de energia continuam pendentes.
Ao cancelar durante a publicação, a cópia do original e a verificação de hash
do traduzido são interrompidas entre blocos; o pacote parcial é descartado.
Uma leitura ou gravação de sistema já iniciada pode precisar terminar primeiro.
A escrita do PGN e as verificações do hash de origem antes e depois da tradução
também observam o cancelamento. O destino anterior é preservado quando a escrita
é interrompida antes da troca atômica.

**Inspeção de temporários:** a Biblioteca lista, sem acessar o conteúdo ou
remover arquivos, pastas de preparação com pelo menos 24 horas. A idade não
prova que uma tradução foi abandonada; o relatório alerta sobre trabalhos ainda
ativos e limita os exemplos. Recuperação ou limpeza automática permanecem
pendentes.
O relatório também informa quantas pastas reconhecidas são recentes e quantas
possuem data futura; essas contagens não provam se estão em uso.

**Detalhes por metadados (28/11/2026):** pela paleta da Biblioteca, a ação
**Inspecionar detalhes dos temporários** conta PGNs, presença de manifesto e
outras entradas em até 20 pastas antigas. Ela não abre os arquivos, não segue
links de arquivos e não altera o acervo; detecta algumas mudanças da pasta
durante a consulta e informa quando não consegue inspecioná-la. A presença dos
arquivos não demonstra integridade, abandono ou possibilidade de recuperação.
Recuperação e limpeza seguras continuam pendentes.
Uma segunda ação explícita na paleta, **Verificar integridade dos temporários**,
compara os hashes dos arquivos com o manifesto em até 20 pastas antigas,
em segundo plano e com cancelamento. Pastas sem manifesto válido são indicadas
como não verificáveis. Mesmo hashes coincidentes não autenticam a procedência
nem provam que o trabalho foi abandonado; nada é publicado ou removido.
Os relatórios detalhados e de integridade são exibidos em janela rolável e
copiável. A paleta também permite listar temporários de qualquer idade,
inclusive recentes; a lista limita os exemplos e alerta que podem estar ativos.
A inspeção detalhada e a verificação de hashes também oferecem opções explícitas
para pastas de qualquer idade, com até 20 exemplos mais antigos. Os relatórios
podem ser salvos como texto UTF-8 em arquivo novo, sem substituir um existente;
podem conter nomes de pastas e devem ser compartilhados com cuidado. Em caso de
falha de escrita, um relatório incompleto pode permanecer no destino escolhido.
A ação **Abrir pasta da biblioteca** abre a pasta existente no gerenciador de
arquivos, sem criá-la se estiver ausente; arquivos ocultos dependem das
configurações do gerenciador do sistema.

`write_pgn_pieces` abre e trunca diretamente o caminho final (`pgn_utils.py:912-937`). Crash, disco cheio ou erro pode deixar um arquivo parcial; a execução seguinte vê o nome ocupado e cria `-2`. No pacote novo, a pasta nasce antes, enquanto a cópia do original ocorre apenas após a geração.

**Plano:** escrever no mesmo volume como `.tmp`, concluir/fechar, opcionalmente `flush` + `fsync`, validar tamanho/estrutura mínima e publicar com `os.replace`. Copiar o original por temporário, gravar manifesto por último e remover pacote incompleto ou marcá-lo explicitamente como incompleto.

**Aceite:** falha injetada em cada etapa nunca deixa um arquivo final parcial; reinício limpa/recupera temporários com segurança.

### RG-001 — `google-gtx` é um endpoint não documentado

**API oficial (02/12/2026):** o motor **Google Cloud Translation (oficial,
cobrado)** usa a edição Basic (v2) com a chave de API do usuário, enviada no
cabeçalho `x-goog-api-key` e nunca na URL. A v2 foi escolhida porque o preço
por caractere é o mesmo da v3 para texto, e a v3 exige OAuth de conta de
serviço (pacote `google-auth` e uma chave privada para guardar). A chave fica
em Configurações (DPAPI/chaveiro, ou `GOOGLE_TRANSLATE_API_KEY`), com teste
que só consulta a lista de idiomas. Sem chave, o motor aparece desligado e o
worker recusa a execução sem cair no gtx. O consentimento é próprio
(`privacy-v1:google-cloud`); comentários vão como lista estruturada, sem
contexto de lances nem glossário, em grupos de até 128 textos e ~5 mil
caracteres. O log mostra uma estimativa indicativa (US$ 20/milhão de
caracteres, sem descontar a cota gratuita) e o total enviado. Ainda não há
cota local nem retry com espera para este motor: um 429 falha o lote e cai no
reprocessamento normal. Não foi exercitado contra a API real nesta sessão.
**Novas tentativas (02/12/2026):** HTTP 429/5xx e erros de rede repetem o
grupo até quatro vezes, com o recuo exponencial do gtx; um `Retry-After` do
servidor manda, e uma espera pedida acima de cinco minutos interrompe o lote
em vez de bloquear. A espera pode ser cancelada. 400/403 falham na hora. Não
há cota compartilhada entre instâncias para este motor: a cota é a do projeto
no Google Cloud.

**Opção de build (30/11/2026):** `instalador/gerar-entregas.py
--sem-google-experimental` gera uma política que desabilita tanto `google`
quanto `deep-translator` no pacote PyInstaller. O seletor mostra ambos como
indisponíveis e não escolhe outro automaticamente; a escolha e o worker
revalidam a política antes de iniciar. No executável, política ausente ou
inválida desabilita esses motores; a execução pelo código-fonte mantém o
comportamento anterior. A política é um arquivo de dados do pacote onedir e
pode ser alterada por quem modifica a instalação: não é uma fronteira contra
adulteração nem impede chamadas diretas às bibliotecas fora do worker. O fluxo
da receita foi testado com PyInstaller simulado; o executável real ainda
precisa ser reconstruído e inspecionado antes da distribuição.

**Avanço em 07/11/2026:** o adaptador `google-gtx` respeita `Retry-After`
em segundos ou data HTTP nas respostas de erro temporário e mantém a espera
entre comentários da mesma execução. A espera pode ser cancelada. Se o servidor
pedir mais de uma hora, novas chamadas com o mesmo controlador são interrompidas,
sem tentar antes do prazo. A regra do cabeçalho segue a [RFC 9110, seção
10.2.3](https://www.rfc-editor.org/rfc/rfc9110#section-10.2.3).
O adaptador
`deep-translator` também passou a observar `Retry-After` nas respostas 429 e
503, sem alterar o parser da biblioteca; a espera vale para chamadas seguintes
do mesmo adaptador ou controlador e pode ser cancelada. O worker usa esses
objetos sequencialmente; eles não são seguros para chamadas simultâneas.

**Cooldown compartilhado:** processos que usam a mesma pasta de dados consultam
`google-cooldown.db` antes de chamar os dois adaptadores Google. HTTP 429 impõe
pelo menos 30 segundos, HTTP 403 pelo menos cinco minutos e HTTP 503 segue
`Retry-After` quando presente. O prazo maior prevalece e continua após reinício;
a espera pode ser cancelada. Dados do comentário, caminhos e chaves não entram
nesse arquivo. Falha ao consultar ou gravar bloqueia chamadas na execução que a
encontrou. Se uma gravação falhar, outra instância ainda pode ler o prazo antigo;
requisições já em voo não são interrompidas. Pastas de dados diferentes não
compartilham a proteção.

**Cotas compartilhadas:** o mesmo banco reserva cada tentativa atomicamente em
janelas móveis de um minuto e 24 horas. Os padrões são 60 e 3.000 tentativas;
os limites podem ser alterados em Configurações. Testes usam processos
independentes, inclusive chamadas internas do `deep-translator`. Mudanças
relevantes no relógio ou reinícios preservam as reservas de forma conservadora
e podem prolongar a espera. Cada reserva ocorre antes do envio; se o processo
for suspenso depois da reserva, o horário efetivo da requisição pode diferir.
Instâncias antigas não respeitam essas cotas.
**Estimativa inicial:** após consultar o cache e antes do envio, o registro mostra
comentários distintos, caracteres de comentários sem separadores, lotes iniciais
e limites configurados. A estimativa supõe sucesso e reutilização entre arquivos;
divisões, falhas e novas tentativas podem aumentar as requisições. Não estima
tempo, cotas já consumidas nem custos.
**Métricas locais:** ao terminar uma execução Google, inclusive quando
interrompida, o registro apresenta tentativas HTTP, caracteres nas tentativas,
respostas 403 e 429 e tempo total da consulta/espera compartilhada. Tentativas
incluem erros de rede e reenvios. As pausas são separadas em cota, cooldown e
ambos simultaneamente, conforme o motivo observado antes de cada pausa de até
um segundo; a consulta à base permanece apenas no total. Os contadores são
apenas dessa execução, sem armazenar os textos ou enviar telemetria.
Ainda falta a API oficial.

**Consentimento dos motores não oficiais:** o seletor identifica `gtx` e
`deep-translator` como experimentais. Antes do primeiro uso de cada motor, o
programa explica o envio dos comentários e idiomas e solicita aceitação. A
aceitação é versionada e guardada separadamente para cada motor em
`provider-consent.db`; recusa ou falha de leitura/gravação impede a tradução.
Se um motor lembrado não estiver disponível, o diálogo pede uma escolha em vez
de trocar para o Google. Políticas e consentimentos dos demais provedores ainda
fazem parte do RG-050.

**Evidência local:** `translation_api.py:192` chama `https://translate.googleapis.com/translate_a/single` com `client=gtx`, sem chave, projeto ou contrato. O código já o descreve como público e não oficial.

**Risco:** bloqueio temporário por IP, 403/429, mudança de formato ou retirada sem aviso. Como não há autenticação de conta Google, “ban da conta” não é a descrição tecnicamente sustentada; o risco imediato é IP/endpoint. Pelos termos oficiais pesquisados, o uso de APIs não documentadas sem permissão é incompatível com uma base de produto confiável. Ver a análise e as fontes em [PESQUISA_RISCO_GOOGLE.md](docs/PESQUISA_RISCO_GOOGLE.md).

**Diagnóstico original:** antes das alterações acima, o intervalo base permitia,
teoricamente, 500–1.500 requisições por minuto, sem cota compartilhada,
tratamento de `Retry-After`, cooldown persistente ou limite diário.

**Plano:** 

1. adicionar adaptador oficial Google Cloud Translation v3 (v2 apenas se houver razão de custo/implantação documentada);
2. renomear o motor atual para “Google experimental (não oficial)” e nunca escolhê-lo silenciosamente;
3. exigir confirmação informada na primeira utilização;
4. respeitar `Retry-After`, tratar 403/429 como sinal de cooldown, persistir o cooldown e compartilhar ritmo entre instâncias;
5. incluir limite configurável por minuto/dia e estimativa antes da execução;
6. permitir desabilitar completamente o motor no build distribuído;
7. medir `requisições`, `caracteres`, `429`, `403`, tentativas e tempo em cooldown, sem registrar conteúdo.

**Aceite:** uma simulação com duas instâncias não ultrapassa a cota configurada; `Retry-After` é honrado; o motor experimental nunca é selecionado sem consentimento; falha do endpoint não perde dados nem gera tempestade de rede.

### RG-002 — CI tem guardas vencidas e não bloqueantes

**Progresso local (26/11/2026):** o workflow usa `uv sync --locked` e torna
mypy e testes de janela bloqueantes. Os testes Tk são marcados `gui` e as duas
etapas selecionam categorias complementares, incluindo janelas fora dos dois
arquivos originalmente listados. Antes da etapa gráfica, o CI confirma que Tk
consegue criar uma janela, evitando uma aprovação composta apenas de skips.
A coleta local encontrou 716 testes GUI e 2.091 demais. Ainda é necessário
validar a mudança no runner remoto; no acervo local, duas verificações do
glossário continuam falhando e seus dados não foram alterados.

**Atualização de 06/11/2026:** na branch do PR #7, Ruff, mypy e testes de janela
são bloqueantes. A execução 42128412406 passou: 1.982 testes sem interface e
666 testes de janela, além dos subtestes. A branch ainda está em revisão e a
publicação autocontida não foi validada; o diagnóstico abaixo é histórico.

**Evidência:** `.github/workflows/testes.yml` ainda mantém `mypy` e a suíte de janelas com `continue-on-error: true`, acompanhado de comentário “até 2026-09-30”. A revisão ocorre em 23/10/2026.

**Risco:** uma regressão real de UI ou tipos pode entrar em `main` com pipeline verde.

**Plano:** remover a exceção após uma janela curta de estabilização; publicar JUnit e screenshots em falhas; repetir somente testes declaradamente flaky e registrar taxa de flake; impedir build se a suíte obrigatória falhar.

**Aceite:** nenhuma etapa funcional crítica é não bloqueante; flake conhecido tem issue, telemetria de frequência e prazo.

### RG-003 — recuperação é testada por peças, não como desastre completo

**Inventário (17/11/2026):** a verificação separa backups de traduções e de
glossário, limita a 20 os nomes candidatos exibidos e informa os omitidos. O
relatório distingue pastas ausentes, vazias e listagens incompletas; resume os
estados dos pacotes pela leitura de metadados da Biblioteca sem mostrar nomes e
descarta a contagem se a pasta mudar durante a varredura. Essa leitura não
compara os hashes dos PGNs nem garante que backups possam ser restaurados.

**Avanço (13/11/2026):** a verificação aceita configurações UTF-8 com BOM e
relata JSON excessivamente aninhado como inválido; a leitura tolerante e a
recuperação das configurações também lidam com esse caso. Backups de arquivos
corrompidos preservam versões anteriores quando ocorrem no mesmo segundo.

**Risco identificado na revisão de 07/11/2026:** a gravação geral das
configurações usa bloqueio limitado ao processo e um temporário com nome fixo.
Duas instâncias podem disputar a gravação; o novo banco de consentimento usa
transações próprias, mas não corrige as demais configurações. Investigar com
reprodução entre processos e proteger o ciclo de leitura e gravação completo.

**Correção:** a disputa foi reproduzida com dois processos e arquivos temporários.
As atualizações pela interface `update_settings` agora usam bloqueio entre
processos durante toda a leitura, alteração e publicação. Há testes para
concorrência, timeout, falha de acesso e encerramento inesperado. O arquivo
lateral `.lock` deve permanecer no lugar enquanto houver instâncias abertas.
Versões antigas do programa e gravações diretas de snapshots por `save_settings`
não participam desse protocolo e não devem gravar simultaneamente o mesmo acervo.

**Implementação em 06/11/2026:** o botão **Verificar meus dados** examina
cópias temporárias dos bancos, valida o catálogo V2, verifica configurações e
apresenta candidatos de backup e contagem de PGNs sem expor seu conteúdo. Um
WAL não vazio impede classificar o banco como verificado. O [roteiro de
recuperação](docs/RECUPERACAO_DADOS.md) explica como copiar e testar o acervo,
incluindo chaves protegidas em outra conta. Um ensaio automatizado usa uma pasta
temporária e exercita banco, glossário, configurações e pacote de tradução.
Ainda falta ensaiar o instalador em ambiente isolado; não se deve interpretar
os candidatos listados como garantia de restauração completa.
Validação focada: 219 testes e 44 subtestes passaram, com um teste pulado;
Ruff passou. O roteiro existente de instalação não foi executado porque esta
máquina já possui instalação e dados, e ele poderia afetá-los.
**Segurança do ensaio (07/11/2026):** o roteiro agora recusa instalação ou
registro existentes e a variável `PGN_TRADUTOR_DATA`, encerra apenas o processo
que iniciou e preserva os dados de teste. Quatro testes verificam essas guardas;
isso não substitui o ciclo real em uma máquina isolada nem a aprovação do pacote.

Backups e restaurações têm bons testes, mas o cenário que importa é operacional: máquina nova, banco grande, glossário curado, configurações, chaves ilegíveis por DPAPI e pacotes em `Minhas Traduções`.

**Plano:** criar comando/roteiro “Verificar meus dados” que faça `PRAGMA integrity_check`, valide o glossário, liste backups restauráveis e gere um relatório sem conteúdo sensível. Criar teste de recuperação em diretório temporário e ensaio do instalador.

**Aceite:** restauração documentada e testada a partir de uma cópia da pasta de dados; nenhuma ação de verificação modifica o acervo.

## 5. Arquitetura e manutenção

### RG-010 — extrair o módulo profundo `TranslationJob`

`run_translation` começa em `translation_worker.py:230` e coordena descoberta de arquivos, estimativa, banco, glossário, rede, retries, QA, geração, cópia, UI, logs e encerramento. A interface real inclui dezenas de atributos implícitos de `app`.

Interface proposta:

```python
result = TranslationJob(plan, repository, provider, output_store).run(events, cancel)
```

- `TranslationPlan`: origem, par de idiomas, motor/modelo, arquivos, opções e política de saída;
- `TranslationResult`: estado, contagens, arquivos, custo e falhas tipadas;
- `events`: progresso estruturado, convertido em texto somente pela UI;
- `provider`: seam externa real, com adaptadores Google oficial, Google experimental, Anthropic e OpenAI-compatible;
- `repository`: transações e cache;
- `output_store`: cria o pacote original/traduzido e seu manifesto.

O módulo deve esconder batching, máscara, âncoras, retry, fallback e commits. A UI aprende uma interface pequena. Testes novos atravessam essa interface; testes internos redundantes são removidos gradualmente.

### RG-011 — parar de usar `app` como contêiner implícito

`app_actions.py`, worker e janelas dependem de atributos dinâmicos de `PGNTranslatorApp`. Isso é uma interface larga e não declarada. Introduzir dataclasses para estado de sessão e protocolos somente onde já existem dois adaptadores reais.

**Aceite:** o worker não importa Tk nem recebe `app`; progresso e confirmações cruzam interfaces explícitas.

### RG-012 — dividir por domínio, não por tamanho

Não extrair helpers arbitrários para “reduzir linhas”. Os cortes recomendados são:

- `translation_job`: orquestração e estados;
- `translation_pipeline`: transformação pura de cada comentário;
- `translation_providers`: seam externa e políticas de retry/cota;
- `output_packages`: nomes, manifestos, cópia atômica e retenção;
- `glossary_catalog`: consulta e mutação transacional;
- `glossary_engine`: casamento, precedência, simulação e aplicação;
- `review_queue`: consulta e navegação do trabalho humano;
- `ui_presenters`: estado de tela e comandos, sem SQL.

Cada módulo precisa passar no teste de deleção: removê-lo deve fazer a complexidade reaparecer em vários chamadores.

### RG-013 — tipos e lint como prevenção, não decoração

O `mypy` passa, mas só cobre oito módulos. Expandir primeiro para `translation_worker`, `glossario`, `pgn_utils`, `app_actions` e estados dos editores. Ativar regras Ruff de bugs e segurança de modo incremental (`B`, `SIM`, `UP`, `S` com justificativas), sem despejar centenas de avisos sem triagem.

### RG-014 — dependências coerentes nos dois modos de instalação

**Atualização de 07/11/2026:** os dois arquivos de dependências usam
`requests>=2.33.1` e `chardet>=5.2,<8`, faixa compatível com a [verificação
de compatibilidade do Requests 2.33.1](https://github.com/psf/requests/blob/v2.33.1/src/requests/__init__.py).
O lock existente foi validado sem atualizar as versões já resolvidas. Em um
ambiente `pip` novo, a instalação, `pip check` e os imports passaram com
Requests 2.34.2/Chardet 7.7.0 e também com a versão mínima de Requests
2.33.1/Chardet 7.4.3. O CI recebeu a etapa de instalação limpa; sua execução
remota ainda precisa ser confirmada depois da integração ao repositório.

O ambiente global desta auditoria emitiu `RequestsDependencyWarning`: `requests 2.32.5` com `chardet 7.4.3`. O ambiente do `uv.lock` resolve outra versão de `requests`, mas `requirements.txt` e os limites abertos permitem combinações não suportadas.

**Plano:** gerar `requirements.txt` do lock ou eliminá-lo como fonte manual; adicionar smoke test via `pip` em ambiente limpo; fixar/faixar `chardet` conforme compatibilidade documentada; executar `pip check` e import do app.

## 6. Glossário — foco principal

### Diagnóstico

O glossário é um diferencial do produto, não uma preferência. Ele combina três semânticas distintas:

- **limpeza:** altera o original antes da rede;
- **sugestão:** auxilia a decisão humana e o prompt;
- **automática:** impõe uma decisão após a tradução.

Hoje essas regras vivem em `Substituicoes.txt`, são materializadas em `glossario.db` e mantidas como listas/dicionários em vários fluxos. O desenho protege portabilidade e edição manual, mas expõe duas fontes de verdade aparentes e obriga o usuário a compreender tipo, prioridade, escopo e conflito sem uma visão de impacto completa.

### RG-020 — criar `GlossaryCatalog`

**Recorte entregue em V2 (24/10/2026):** persistência, identidade, migração,
concorrência otimista, importação append com prévia e backup/restauração
validada estão encapsulados em `GlossaryCatalog`. `glossario-v2.db` é a
autoridade; `Substituicoes.txt` é espelho/importação explícita e
`default_scope` é metadado persistente. Falhas de espelho ficam visíveis como
`mirror_pending`, sem desfazer a transação confirmada; divergência externa
exige reconciliação explícita. Recuperação está documentada no README.
Busca/simulação/explicação completas e `GlossaryEngine` seguem no backlog;
a interface proposta abaixo não deve ser tomada como toda implementada.

Interface proposta:

```python
catalog.search(query)
catalog.validate(draft)
catalog.simulate(draft, corpus)
catalog.commit(change, expected_version)
catalog.export(format)
```

O catálogo encapsula arquivo, cache SQLite, versionamento otimista, backup e eventos de mudança. O editor deixa de recarregar e remontar listas por conhecimento próprio. `Substituicoes.txt` pode continuar como formato portátil/exportável, mas uma única camada decide sincronização e conflito.

O vocabulário canônico foi registrado em `CONTEXT.md`: entrada persistida, fase, escopo, regra compilada e ocorrência são conceitos diferentes. Isso evita continuar usando “tupla/regra/substituição” para objetos com identidades distintas.

### RG-021 — criar `GlossaryEngine`

**Progresso (13/11/2026):** a aplicação existente pode registrar as
substituições efetivas; `glossary_engine` retorna resultado e ocorrências
estruturadas, com padrão, prioridade, trecho casado e substituição. A prévia
de todas as regras mostra contagem e permite consultar as regras aplicadas. A
análise detalhada identifica candidatas no texto original bloqueadas por
sobreposição, mostra alternativas e trechos aplicados e aponta prioridade,
especificidade ou ordem como critério; a
lista é limitada e não explica outras causas de ausência. Seguem pendentes uma
explicação completa de todas as decisões e medições em corpus reais.

**Simulação comparativa:** o motor compara conjuntos de regras automáticas com
prioridade e escopo por par de idiomas. No editor, **Comparar edição** usa o
texto de teste e **Comparar pendentes** lê o banco sem escrita, em segundo
plano, limitando exemplos e permitindo cancelar. A comparação reaplica as
regras do catálogo aos textos existentes; não inclui a semente nem a fase de
limpeza e não prevê a tradução de textos futuros.

**Detalhes do impacto (17/11/2026):** a comparação de pendências informa a
proporção afetada, os totais por par de idiomas e quantos exemplos ficaram fora
do limite de exibição. A mensagem distingue ausência de pendências de resultado
sem alterações. Para regras não automáticas, explica que uma mudança pode
retirar uma regra do conjunto automático. Os totais descrevem apenas a amostra
consultada; a comparação completa do painel de impacto permanece pendente.

O cancelamento também é conferido periodicamente durante a aplicação das
regras a cada comentário. Uma busca de padrão já iniciada pode precisar terminar
antes da interrupção; resultados parciais continuam descartados.

Casamento, fronteira de palavra, `@casa@`, caixa, especificidade, prioridade, escopo e ordem formam um único domínio. A interface deve responder:

- quais regras casaram;
- qual venceu e por quê;
- quais foram ocultadas;
- qual texto resulta;
- quanto custa aplicar ao corpus.

Isso permite que worker, preview, QA, importação e editor usem exatamente a mesma decisão. A explicação deve ser um objeto estruturado, não uma string montada para uma tela.

### RG-022 — caixa de entrada de curadoria

**Produtividade da curadoria (28/11/2026):** a busca aceita `antes:`,
`depois:`, `regra:`, `situação:ativa|ignorada|adiada`, `frequência:`,
`comentários:` e `cobertura:sim|não`, combinados com termos livres, negação
e filtros existentes. Contagens aceitam `=`, `<`, `<=`, `>` e `>=` seguidos
de até 18 dígitos; valores inválidos não correspondem. Para localizar uma
troca ignorada ou adiada, é necessário habilitar sua exibição. Prefixos não
reconhecidos continuam literais.

A opção **Mostrar adiadas** inclui as adiadas junto às ativas sem alterar
decisões. A paleta permite copiar um resumo agregado das trocas filtradas,
sem textos ou caminhos; os comentários somados podem se sobrepor. Outra ação
copia até 200 pares na ordenação selecionada, com no máximo 200 caracteres por
texto e indicação dos cortes. Essa segunda ação inclui os textos das trocas e
deve ser usada com cuidado ao compartilhar; ela mostra a fotografia carregada.
A ordenação e a frequência mínima são lembradas entre aberturas; a busca e os
textos não são salvos. Limpar filtros também limpa a frequência lembrada. A
ordenação **Depois A–Z** ordena pelo texto resultante, sem diferenciar acentos.

A restauração em lote de ignoradas agora confere a revisão de decisões sob
bloqueio, como já ocorria com adiadas. Se qualquer decisão mudar em outra
instância, a operação é recusada e a lista atualizada. Versões antigas que não
participam desse protocolo continuam fora dessa garantia. A caixa agregada
entre obras e demais fontes de candidatos permanece pendente.

**Adiar trocas (27/11/2026):** em **Trocas repetidas**, uma troca pode ser
adiada por obra e par de idiomas e retomada individualmente ou em lote para a
busca, regra e frequência filtradas, inclusive em outras páginas. O filtro
**Somente adiadas** e a paleta permitem localizar e gerir essas decisões; o
resumo copiado identifica a situação. Adiar não altera traduções nem regras.

As decisões de adiar e ignorar são distintas e mutuamente exclusivas. Uma
janela atualizada não sobrescreve uma decisão individual modificada em outra;
a retomada em lote recusa uma fotografia desatualizada. A criação de regra
confere a decisão sob bloqueio, inclusive após a prévia. As decisões persistem
como identificadores derivados, sem armazenar textos ou caminhos em claro;
mover a obra altera sua identidade. Versões antigas não reconhecem a nova
decisão ou a revisão e não participam dessas garantias. Esta entrega não cria
ainda uma caixa de entrada agregada entre obras ou outras fontes de candidatos.

**Comandos e resumo (26/11/2026):** a janela de trocas repetidas oferece
paleta contextual com `Ctrl+K`, incluindo busca, filtros, exemplos e criação
de sugestões pelo fluxo existente. A opção **Copiar resumo da troca** inclui
os textos da troca, frequências e estado da regra, sem caminhos ou comentários
completos. A fila continua limitada à obra aberta.

**Exemplos de curadoria (17/11/2026):** a contagem de comentários distintos
agora deduplica o identificador ao longo de todas as edições, preservando a
contagem de ocorrências. Cada troca oferece até cinco comentários distintos;
é possível escolher um, abrir a linha atual no editor ou consultar e copiar o
antes/depois da primeira edição histórica registrada para aquela troca e
comentário. O relatório indica truncamento e esclarece que a tradução atual
pode ter mudado. A consulta não altera histórico, traduções ou regras.

**Progresso (13/11/2026):** a janela de trocas repetidas permite criar uma
sugestão no catálogo para o par de idiomas, sem alterar traduções; conflitos
concorrentes e duplicatas são informados. A lista tem busca sem acento e
filtro para trocas sem regra correspondente e ordenação por frequência,
quantidade de comentários ou texto. A paginação permite acessar
todos os candidatos mantendo até 40 linhas renderizadas por página. Continua sendo uma visão das
edições de uma obra, não uma caixa de entrada persistente para todas as fontes.

A curadoria oferece ordenação pelas trocas menos frequentes ou presentes em
menos comentários, além das ordens anteriores. É possível limpar os filtros
sem alterar a ordenação e navegar por páginas com `Alt+←`, `Alt+→`,
`Alt+Home` e `Alt+End`; `Ctrl+L` limpa a busca e os filtros da lista.
`Alt+↑` e `Alt+↓` selecionam a troca anterior ou seguinte, inclusive entre páginas.
`Ctrl+Shift+C` copia a troca selecionada.
O filtro **Somente ignoradas** restringe a lista às decisões ignoradas e pode
ser combinado com a busca e com o filtro de regras ainda não correspondentes.
A busca também reconhece o tipo de regra exibido. A faceta de frequência
oferece limites mínimos de 5, 10 ou 20 ocorrências.

**Ignorar e restaurar:** uma troca pode ser ignorada por obra e par de idiomas,
ocultada da lista e restaurada individualmente ou para os candidatos da lista.
A restauração em lote respeita busca, filtro de regra e frequência em todas as
páginas; a opção de exibição de ignoradas não altera esse conjunto.
A criação de regra confere novamente a decisão antes de gravar. A decisão é persistida como identificador
derivado, sem gravar os textos ou caminhos em claro; não altera regras nem
traduções. Mover a obra altera sua identificação e não transfere a decisão.
A conferência final e a gravação da regra compartilham o bloqueio usado para
ignorar ou restaurar candidatos, evitando uma corrida entre essas ações.
A lista completa de fontes e as demais ações de curadoria seguem
pendentes.

Adicionar uma fila “Sugestões para o glossário” produzida por:

- edições humanas repetidas;
- diferenças recorrentes entre motor e versão aceita;
- termos desconhecidos pelo corretor;
- sugestões do modelo, sempre marcadas como não confiáveis;
- importações pendentes.

Cada candidato mostra frequência, arquivos/pares afetados, exemplos antes/depois e colisões. Ações: aceitar como sugestão, promover para automática após simulação, ignorar, mesclar ou adiar.

### RG-023 — revisão em lote e facetas

**Exclusão em lote e “Manter esta” (02/12/2026):** `GlossaryCatalog.delete_many`
remove as regras pedidas numa única transação condicionada à revisão global:
seleção vazia, IDs repetidos, regra inexistente ou catálogo alterado em outra
janela recusam tudo, sem exclusão parcial. A paleta oferece **Excluir regras
marcadas**; a confirmação informa quantas serão excluídas, quantas estão fora do
filtro e quantas são automáticas (afetam traduções futuras). **Manter esta**, na
barra de conflito, voltou a funcionar e remove as concorrentes pela mesma
operação. Nos dois casos o backup SQLite é criado antes da pergunta e o caminho
aparece nela (S22). O botão “Excluir cópias repetidas exibidas” continua sem
uso: o índice único da identidade completa no V2 impede duplicatas exatas, e
**Deduplicar** cobre o que restar de dados antigos. Desfazer da sessão e
histórico de alterações continuam pendentes.

**Alteração de metadados em lote (01/12/2026):** a paleta permite alterar
prioridade, escopo ou tipo das regras marcadas. A confirmação informa quantas
serão alteradas e quantas estão fora do filtro. A operação valida as entradas,
recusa duplicatas e revisão desatualizada e grava tudo em uma transação. Regras
automáticas e promoção para automática continuam exigindo revisão individual de
impacto; outras operações em lote e o histórico continuam pendentes.

**Seleção múltipla (30/11/2026):** o editor do glossário permite marcar ou
desmarcar a regra aberta com `Ctrl+M` ou pela paleta, marcar todas as regras do
filtro em todas as páginas, limpar a marcação e copiar um resumo agregado sem
textos das regras. As marcas usam IDs estáveis e permanecem ao trocar página,
ordem ou filtro; a contagem informa quantas ficaram fora do filtro. A regra
aberta para edição e as regras marcadas são estados distintos, e marcar não
descarta rascunhos nem altera o catálogo. Ao carregar outra revisão do catálogo
ou se a leitura falhar, as marcas são limpas. Mudanças externas fora do
protocolo de revisão podem não ser detectadas. Alterações de escopo, tipo e
prioridade em lote estão disponíveis pela paleta, conforme descrito acima.

**Prévia de importação (28/11/2026):** a janela oferece filtro por situação,
busca sem acentos, paginação de 50 linhas, navegação por `Alt+←`/`Alt+→`,
limpeza de filtros e cópia da página atual. Duplicatas e conflitos mostram a
entrada importada e referências ao catálogo ou a entradas anteriores da
própria prévia, com fase, escopo e prioridade. São exibidas até dez referências
por linha e textos de até 500 caracteres, com indicação de cortes; a busca
considera somente as referências exibíveis. Os filtros alteram apenas a visão:
a confirmação continua importando todas as linhas novas da fotografia, e uma
mudança concorrente do catálogo ainda cancela a operação. A comparação da
importação também pode ser examinada lado a lado, uma linha por vez.

**Comparação de importação (28/11/2026):** o botão da prévia abre a linha
importada e as referências capturadas em painéis separados. A janela começa
na primeira linha da página atual e percorre todas as linhas do filtro que
estava ativo ao abrir, inclusive outras páginas; a posição é indicada e
`Alt+←`/`Alt+→` também navegam. É possível copiar a comparação exibida.
Entradas inválidas mostram os dados e a mensagem; referências indicam se vêm
do catálogo ou de linha anterior e avisam quando há referências omitidas.
Os textos continuam limitados e os painéis são somente leitura. A janela
mantém a fotografia do filtro inicial mesmo se ele mudar na prévia; fechá-la
e abri-la novamente aplica o novo filtro. Filtrar ou comparar não restringe
as linhas importadas na confirmação.

**Prévia de restauração SQLite (28/11/2026):** antes de restaurar, uma cópia
temporária do backup é validada em segundo plano e comparada ao catálogo atual
por ID. A janela apresenta os dois lados, adições, remoções, alterações e escopo
padrão; permite buscar, filtrar, paginar e copiar o resumo agregado. Texto longo
é marcado como truncado. As colunas representam a fotografia mostrada e os
filtros não restringem a restauração: ela substitui o catálogo inteiro.
Revisões e outros metadados não são comparados visualmente. A operação exige
confirmação final, recusa mudança da revisão do catálogo e confere uma impressão
digital do conteúdo lógico validado do backup antes de publicar. Essa impressão
digital detecta mudanças, mas não autentica a procedência do arquivo; chamadas
antigas da API que não passam a impressão digital não recebem essa proteção.
O cancelamento é observado antes e depois da cópia/validação; uma operação SQLite
já iniciada pode demorar. A prévia usa uma cópia temporária de dados sensíveis,
que pode permanecer após encerramento abrupto. O backup de segurança criado na
confirmação não executa a retenção automática nessa etapa. As demais operações
em lote continuam pendentes.

**Diagnósticos combináveis (28/11/2026):** a busca estruturada aceita
`diagnóstico:duplicada`, `diagnóstico:conflito`, `diagnóstico:aviso` e
`diagnóstico:sem-aviso`, com negação e combinação com outros campos.
`diagnóstico:validação` seleciona avisos distintos das duas mensagens de
duplicidade e conflito; uma regra pode ter ambas as categorias. Valores
desconhecidos não encontram regras. As contagens continuam mostrando o total
do catálogo e, quando o filtro reduz a lista, acrescentam os totais de
duplicatas, conflitos e avisos no resultado completo, inclusive outras páginas.
Avisos incluem validação e conflitos; não são uma classificação de risco.
Pela paleta, **Copiar resumo do filtro** copia contagens de tipos, escopos,
prioridades e diagnósticos da lista filtrada inteira, sem os textos das regras
ou o texto buscado. As categorias de aviso podem se sobrepor.
As demais facetas e operações em lote seguem pendentes.

**Busca estruturada (27/11/2026):** o editor aceita `original:`,
`substituição:`, `tipo:`, `escopo:` e `prioridade:` em combinação com os
filtros existentes. Exemplos: `original:"rei bispo" tipo:automática`,
`prioridade:>=2 -escopo:en>pt` e `escopo:*` para regras globais. Os valores
textuais são procurados por trecho, sem exigir acentos; o sinal `-` antes de
um campo exclui correspondências. A prioridade admite inteiro de até 18
dígitos e comparações `=`, `<`, `<=`, `>` e `>=`; valor inválido não encontra
regras. Prefixos desconhecidos permanecem termos literais. As demais facetas
e operações em lote deste item continuam pendentes.

**Progresso (13/11/2026):** o editor oferece filtros persistentes por tipo e
escopo global, específico ou compatível com o par atual,
combinado com busca e filtros de diagnóstico. A busca aceita acentos opcionais,
palavras em qualquer ordem e termos em original, substituição, tipo e escopo.
A lista também pode ser ordenada por prioridade crescente ou decrescente,
preservando a ordem do catálogo em empates. É possível limpar os filtros sem
descartar o rascunho; quando a entrada selecionada deixa de aparecer, a tela
indica que ela está fora do filtro. As demais facetas e operações em lote
continuam pendentes.

O filtro de prioridade distingue valores positivos, zero e negativos e pode
ser combinado com tipo e escopo. A escolha é lembrada pelo editor e pode ser
limpa sem descartar o rascunho.
A busca sem filtro de diagnóstico evita calcular avisos por entrada; os filtros
de duplicatas, conflitos e entradas inválidas continuam consultando os avisos.

O editor atual tem busca, filtros, ordenação, paginação e diagnóstico, mas a lista de 6.071 regras pede facetas persistentes:

- tipo, idioma/par, origem da regra, alterada recentemente, nunca acionada, frequência, conflito, cobertura e risco;
- seleção múltipla com mudança de escopo/tipo/prioridade;
- comparação lado a lado antes de importar/restaurar;
- desfazer da sessão e histórico de alterações do glossário;
- “regras mortas” com último uso e contagem de uso, não somente análise sintática.

### RG-024 — UX do formulário

**Entender esta regra (17/11/2026):** uma análise rolável e copiável explica a
fase, o escopo e a prioridade do rascunho; aplica a regra isolada ao texto de
teste e compara o catálogo carregado antes e depois da edição, incluindo
concorrência e sobreposições na fase escolhida. A análise roda em segundo plano,
pode ser cancelada e não grava dados. Sugestões são identificadas como não
automáticas; regras de semente, outras fases e textos futuros não entram nessa
comparação. Quando o tipo muda, a fase anterior ainda requer análise separada.

**Avanço:** o editor explica a fase selecionada com exemplos e oferece atalhos
de prioridade baixa/normal/alta sem remover o campo numérico. Os atalhos de
escopo usam todos os idiomas, o destino atual ou o par declarado; se faltar um
idioma necessário, não alteram o campo. A prévia é atualizada ao editar e a
limpeza selecionada usa a mesma transformação de espaços do pipeline. Alterar
o escopo também marca a entrada como modificada.

**Escopo e prévia:** seletores de origem e destino incluem a opção global e
sincronizam com o campo avançado; códigos personalizados são preservados. A
janela descreve o escopo, sinaliza regra fora do par atual ou prioridade
inválida e realça diferenças no resultado de prévias curtas. O realce não
indica posições removidas e é omitido para textos longos ou com caracteres
fora do plano básico Unicode. Há comandos para limpar e copiar a prévia e
atalhos `Ctrl+T` e `Ctrl+Shift+T`. O painel de impacto e a reorganização das
ações continuam pendentes.

**Alterações automáticas:** mudanças de escopo e prioridade, inclusive pelo
comando de priorização de conflito, também pedem simulação antes de salvar.
O diálogo mostra ambos os valores e informa que a regra é simulada
isoladamente, sem calcular concorrência com outras regras.

- trocar `Idioma:` livre por controles de origem/destino com opção “todos”, mantendo modo avançado textual;
- explicar tipo com exemplos diretamente na tela;
- substituir prioridade numérica crua por “normal/alta/baixa” com valor avançado opcional;
- mostrar um painel “Esta regra fará…” com escopo, precedência, exemplos e impacto;
- realçar no preview o trecho casado e o texto produzido;
- tornar “Salvar” a ação primária e agrupar importar/exportar/restaurar num menu secundário;
- exibir atalho no tooltip e no próprio menu de comandos.

### RG-025 — produtividade do glossário

Meta de fluxo: criar ou corrigir uma regra em até 20 segundos sem conhecer o formato interno. Medir:

- cliques/teclas por regra criada;
- tempo busca → edição → validação → próxima regra;
- taxa de promoção desfeita;
- regras nunca acionadas;
- redução de edições humanas após promoção.

### RG-026 — integridade e migração

**Propriedades do glossário (02/12/2026):** `tests/test_glossary_properties.py`
sorteia glossários com semente fixa (40 sementes × 25 casos, sem dependência
nova) e confere: o vencedor anunciado por `glossary_conflicts` é o que a
aplicação produz em cada contexto (S9); a ordem do arquivo só desempata
prioridade e comprimento (S3/S10); `scope_matches`, o carregamento por par e
`scopes_overlap` batem com uma definição de S11 escrita no teste e com força
bruta sobre os pares; texto em maiúsculas dá o resultado em maiúsculas e a
inicial maiúscula passa para a substituição; reaplicar regras cujas
substituições não contêm padrões não muda nada; validar um rascunho já validado
e deduplicar duas vezes também não. Cinco mutações plantadas em memória (ordem
sem prioridade, caixa não ajustada, escopo sem origem, subsunção sempre
verdadeira, sobreposição sempre verdadeira) foram todas detectadas. Como as duas
pontas do S9 usam o mesmo critério de ordenação, uma mutação nele só é pega pelo
teste de ordem, não pelo de vencedor.

**Achado da bateria:** o detector só agrupa padrões iguais por `casefold`. Uma
regra curta com prioridade maior consome o trecho de uma longa que a contém, e
a longa nunca dispara sem aviso. No glossário real, `Black` (prioridade 1, a
única regra priorizada entre 6.169) anula assim seis regras, entre elas
`de Black` e `E Black renuncia.`.

**Corrigido no mesmo dia (garantia S23 da SPEC):** o detector ganhou uma passada
para padrões contidos. A regra longa é anunciada como perdedora, com o padrão da
vencedora na mensagem, só quando aplicar as candidatas ao padrão dela produz
outra coisa; a redundância continua sem aviso. “Manter esta” não apaga a regra
curta e orienta a usar “Priorizar esta”, que resolve sem apagar. No glossário
real os conflitos passaram de 12 para 18, exatamente as seis regras acima (três
delas perdem só nas sugestões do editor e continuam valendo nas automáticas).
Custo: 19 ms contra 16 ms; 0,79 s num pior caso sintético de 6.000 regras com
metade priorizada. A bateria confere o anúncio contra a aplicação para toda
regra, e duas mutações (sem a passada; acusar sem consultar a aplicação) foram
detectadas. O teste do glossário real que exige zero conflitos não decididos
passa a listar também estas seis regras: é decisão de dados, não de código.

**Inspeção de backup SQLite (30/11/2026):** a paleta do glossário permite
inspecionar um backup sem iniciar uma restauração. Uma cópia temporária é
validada em segundo plano e o relatório copiável mostra revisão, escopo padrão,
contagens por fase e impressão digital lógica SHA-256 v1. O relatório não inclui
textos das regras nem caminhos. Para detectar mudanças é preciso compará-lo a
um registro anterior confiável; o hash não autentica a origem e não é um hash
dos bytes do arquivo. A operação não gera manifesto lateral nem garante que o
backup continue restaurável no futuro. O cancelamento é observado antes e após
a cópia e validação; uma operação SQLite iniciada pode demorar. A cópia temporária
contém dados do glossário e pode permanecer após encerramento abrupto.

**Manifesto opcional da inspeção (30/11/2026):** o relatório permite salvar um
JSON versionado com a impressão lógica, revisão, escopo e contagens por fase,
e comparar a fotografia inspecionada com um manifesto escolhido. A gravação
exige arquivo novo e não substitui arquivos existentes; uma falha de escrita
pode deixar um arquivo incompleto. A leitura limita o tamanho e rejeita formato,
contagens ou chaves duplicadas inválidos. A comparação aponta campos divergentes,
mas não autentica o manifesto e não relê o backup após a inspeção: para conferir
alterações posteriores é preciso inspecioná-lo de novo. O manifesto não contém
textos das regras nem caminhos, mas expõe metadados agregados. Sua criação não é
automática; manifestos persistentes para todos os backups continuam pendentes.

**Relatório da prévia (30/11/2026):** a prévia de importação permite copiar
um JSON versionado com todas as entradas da fotografia, classificações,
revisão do catálogo, contagens, referências capturadas e omissões, sem depender
dos filtros visuais. Um SHA-256 identifica o conteúdo canônico do relatório;
IDs temporários de entradas ainda não gravadas não interferem no identificador.
O relatório contém textos completos e pode incluir dados sensíveis. Os índices
são posições das entradas lidas, não necessariamente números físicos de linhas
do CSV. Ele registra a **prévia**, não comprova que a importação foi executada;
até dez referências são capturadas por entrada e o restante é contabilizado.
O hash identifica o conteúdo canônico da prévia, mas não autentica origem nem é
o hash do arquivo. Para recalculá-lo, remova `id_previa_sha256` e serialize o
objeto em JSON ASCII com chaves ordenadas, sem espaços entre elementos, antes
de aplicar SHA-256.

**Relatório da importação concluída (30/11/2026):** após a operação retornar
com sucesso, a paleta do glossário oferece copiar um segundo JSON com um UUID
da operação, quantidade inserida, revisão resultante, aviso e estado do espelho
na conclusão da importação, além da prévia analisada na transação. O comando
é desabilitado antes de uma importação concluída. O relatório mais recente
fica na memória da janela até ser exportado, pode conter textos sensíveis e não é
salvo automaticamente; outra importação concluída o substitui. Uma revisão
posterior do espelho legado não é registrada nele. O UUID e o hash não provam
autenticidade nem persistência; auditoria durável continua pendente.

**Exportação dos relatórios (30/11/2026):** a prévia permite salvar seu JSON
integral, e a paleta do glossário permite salvar o relatório da última importação
concluída. Os dois exigem escolha explícita de um arquivo novo e não substituem
arquivos existentes. Os filtros da prévia são apenas visuais; o relatório
continua contendo todas as linhas da fotografia. Os arquivos incluem textos do
glossário e podem conter dados sensíveis. A gravação não é automática e uma
falha de escrita pode deixar um arquivo incompleto. O UUID e o hash não
autenticam o relatório; auditoria automática e autenticada segue pendente.

- schema versionado para o arquivo, não apenas para o cache SQLite;
- importação com relatório reproduzível e identificador da operação;
- hashes e contagens no backup;
- teste baseado em propriedades para precedência, escopo, caixa e idempotência;
- corpus mínimo por idioma com regressões de xadrez reais;
- edição concorrente detectada por versão/hash antes de gravar.

### RG-027 — contexto faz parte da decisão de tradução

**Diagnóstico das ocorrências (30/11/2026):** a paleta do editor oferece
**Comparar contextos registrados** para a linha selecionada. Em segundo plano,
com cancelamento, ela conta ocorrências registradas, posições com FEN
estruturalmente reconhecível, dados ausentes ou inválidos e posições distintas
pelos quatro primeiros campos da FEN, ignorando os relógios. O total de posições
distintas é limitado a 10.000; se houver mais, o relatório informa um mínimo.
A consulta é agregada, não mostra textos ou caminhos e não grava dados. Um
resultado cuja linha selecionada mudou é descartado. A presença de FEN depende
do registro anterior de ocorrências e da opção de cálculo de posições. A
verificação não comprova legalidade, não examina lances vizinhos e não infere
se os sentidos são diferentes. A chave da memória e a política de tradução
continuam inalteradas; corpus semântico e política de contexto seguem pendentes.

Hoje comentários textualmente iguais são traduzidos uma vez e o contexto de leitura vem apenas da primeira ocorrência (`pgn_utils.py:500-512`). Uma frase curta como “Better is…” pode precisar de traduções diferentes conforme o lance. Para LLMs, definir explicitamente uma destas políticas:

- chave de trabalho inclui um contexto canônico;
- contexto serve apenas para desambiguação e a resposta precisa ser válida em todas as ocorrências;
- comentários repetidos com contextos materialmente diferentes são separados.

Não alterar a chave da memória de tradução sem migração e medição de custo. Criar corpus com texto idêntico em posições semanticamente diferentes.

### RG-028 — eliminar o delimitador `|||` da interface interna

Um comentário legítimo contendo `|||` é repartido como se fossem vários itens antes da saída JSON. O provider deve receber uma lista estruturada de itens com IDs e contextos. O adaptador Google experimental pode fazer chamadas separadas ou usar escaping inequívoco; o domínio nunca deve depender de um separador presente no texto do usuário.

**Interface legada (02/12/2026):** `LLMTranslator.translate` passou a tratar o
texto como um único comentário; um `|||` legítimo não o reparte mais. Lotes vão
somente por `translate_batch`, como lista. O separador continua existindo no
adaptador gtx, onde o worker já isola comentários que o contêm, e na QA de
marcador literal.

**Progresso (13/11/2026):** o worker envia listas estruturadas aos modelos de linguagem, incluindo na tentativa individual, e isola comentários com `|||` nos provedores Google. A estimativa Google considera esses envios. A interface textual legada de `LLMTranslator.translate` permanece por compatibilidade; a remoção completa do delimitador das interfaces legadas e dos adaptadores textuais continua pendente.

**QA de marcador literal:** a revisão compara as quantidades no original e na
tradução: ocorrência preservada não recebe aviso, mas acréscimo ou perda recebe.
A versão do cache de QA foi elevada; pela política existente, o aplicativo
reavalia os avisos na próxima abertura, com possibilidade de cancelar. Contagens
iguais não provam, por si só, que o conteúdo esteja alinhado.

## 7. Interface, beleza e produtividade

### Princípio de redesign

A tela deve refletir o trabalho, não a lista de funções internas. A orientação oficial do Windows recomenda navegação consistente, simples e clara, comandos agrupados e hierarquia por espaçamento/tipografia ([Microsoft Design Basics](https://learn.microsoft.com/en-us/windows/apps/design/basics/), [Navigation basics](https://learn.microsoft.com/windows/apps/design/basics/navigation-basics)).

### RG-030 — nova estrutura da janela principal

```text
┌ Biblioteca ─ Traduzir ─ Revisar ─ Glossário ─ Relatórios ─ Configurações ┐
│                                                                          │
│  TRADUZIR                                                               │
│  Origem [ arquivo/pasta ................................ ] [Escolher]    │
│  Inglês → Português      Motor: Claude Opus ▾      [Estimar]             │
│                                                                          │
│  12 arquivos · 7.438 comentários · 63% já em cache                       │
│  Custo estimado: US$ … · Tempo estimado: … · Risco/privacidade: …        │
│                                                                          │
│  [Iniciar tradução]       [Pausar] [Cancelar]                            │
│  ███████████░░  Arquivo 8/12 · lote 31/44 · ~6 min                       │
│                                                                          │
│  Próximos passos: [Revisar 214 pendentes] [Abrir traduzidos] [Relatório] │
└──────────────────────────────────────────────────────────────────────────┘
```

Mudanças:

- navegação de primeiro nível por destino de trabalho;
- ação primária única por página;
- ferramentas raras saem da grade permanente e entram em “Relatórios/Manutenção”;
- resumo antes da execução mostra volume, cache, custo, privacidade e destino;
- conclusão oferece próximos passos, sem depender do log;
- log vira painel recolhível “Detalhes técnicos”, não o principal feedback.

### RG-031 — biblioteca de traduções

**Detalhes e cancelamento (17/11/2026):** a consulta também mostra quantos
pendentes estão em dúvida ou rejeitados e quantos possuem ou não alerta QA.
Esses números são subconjuntos dos pendentes e podem se sobrepor. É possível
cancelar a consulta; resultados que chegam depois do cancelamento são
descartados. A leitura em blocos observa o cancelamento; uma consulta SQLite ou
operação de sistema já iniciada pode precisar terminar antes.

**Publicação concorrente:** instâncias que usam o novo protocolo escolhem o nome
final sob bloqueio curto e preservam ambos os pacotes em caso de colisão. O
arquivo lateral `.publicacao.lock` deve permanecer enquanto houver instâncias
ativas. A coordenação não cobre alterações feitas por programas externos.

**Busca:** aceita termos em qualquer ordem entre nome, idiomas e motor, sem
exigir acentos nem diferenciar maiúsculas de minúsculas.
Os idiomas podem ser pesquisados pelo código ou pelo nome exibido no programa;
idiomas ausentes não são presumidos. A busca também reconhece a situação e a
data do pacote; datas podem ser digitadas como `AAAA-MM-DD` ou `DD/MM/AAAA`.
Quando disponíveis, os nomes dos arquivos original e traduzido também são
pesquisáveis; caminhos completos não entram na busca. A contagem de falhas da
geração pode ser pesquisada quando informada, sem presumir zero nos pacotes antigos.
Para exigir contagem exata, use `falhas:N` (por exemplo, `falhas:3`); esse
termo pode ser combinado com a busca textual e os demais filtros.
`falhas:?` encontra pacotes sem informação de contagem, sem confundi-los com zero.
Também são aceitos limites como `falhas:>=2 falhas:<10`; valores desconhecidos
não satisfazem comparações numéricas.

**Avanço:** novos pacotes incluem `manifesto.json` versão 1, publicado junto
com os PGNs. Ele contém nomes relativos, SHA-256, data UTC, versão do programa,
idiomas e motor selecionado para a execução. O motor registrado não garante a
origem de comentários reutilizados do cache. Pacotes antigos não são alterados;
o manifesto não registra progresso de revisão.

**Falhas por pacote:** novos manifestos registram quantos comentários distintos
falharam durante a geração daquele arquivo; a Biblioteca mostra essa fotografia
no cartão. Pacotes anteriores não recebem um zero presumido. A contagem não
inclui comentários `;` não suportados, não é uma contagem de ocorrências e não
é atualizada quando outra execução reprocessa a obra.

**Leitura local:** `translation_library.py` lista manifestos válidos e
identifica pacotes antigos inequívocos, incompletos e metadados inválidos, sem
alterar o acervo. O filtro permite buscar por nome, idioma ou motor. A listagem
valida a estrutura e os caminhos, mas não recalcula hashes nem verifica a
integridade do conteúdo. Um índice persistente e a migração continuam pendentes.
Ao fechar a janela, a varredura da Biblioteca solicita cancelamento; a operação
não retorna uma listagem parcial. Leituras de sistema já iniciadas podem demorar.
Durante uma atualização, o botão **Cancelar** interrompe a leitura e mantém a
última lista concluída; na primeira abertura, não há lista anterior a preservar.
Se a atualização falhar, a última lista continua visível com aviso de que pode
estar desatualizada; os filtros continuam funcionando sobre essa fotografia.

**Cancelamento da integridade:** a Biblioteca permite interromper a leitura dos
arquivos em blocos e informa que a verificação foi cancelada, sem afirmar que
o pacote foi conferido. Fechar a janela também solicita o cancelamento; uma
leitura do sistema operacional já em andamento pode precisar terminar antes.

**Integridade em lote (17/11/2026):** **Verificar filtrados** examina todos os
pacotes da lista filtrada, inclusive outras páginas, em segundo plano. Mostra
progresso, permite cancelar sem apresentar resultados parciais e resume
correspondências, divergências, alterações durante a leitura e pacotes não
verificáveis, com até dez exemplos. A operação usa a verificação individual e
não altera os pacotes. Ela não autentica a procedência do manifesto; pacotes
sem manifesto compatível não podem ser conferidos.

**Janela inicial:** o botão **Biblioteca** abre uma lista pesquisável com
estados dos pacotes e ações para abrir pasta, original e tradução. A leitura
acontece em segundo plano, e os arquivos são conferidos novamente antes da
abertura. A ação **Verificar integridade** compara os dois arquivos com os
hashes do manifesto em segundo plano e informa divergências ou mudanças
detectadas durante a leitura. Isso não autentica a procedência do manifesto.
Pacotes antigos sem manifesto não podem ser conferidos dessa forma. A janela
exibe até 20 cartões por página, combina filtros por situação, origem, destino
e motor e ordena por nome ou data;
pacotes sem data ficam no fim da ordenação cronológica.

**Vínculo com revisão:** pacotes produzidos a partir desta alteração recebem
um identificador aleatório e vínculo no banco local para a origem e o par de
idiomas. **Revisar pendentes** verifica os arquivos e o vínculo antes de abrir
o editor no arquivo e par corretos. Para pacotes anteriores ou copiados sem
vínculo, a biblioteca procura uma obra compatível pelo conteúdo original e par
de idiomas; se houver mais de uma possibilidade, não escolhe. Uma única
correspondência exige confirmação e não comprova que seja a mesma execução.
O original registrado precisa estar acessível e ter o mesmo nome e conteúdo.
O manifesto não contém o caminho absoluto. Se o vínculo não puder ser gravado,
o pacote continua publicado e o registro informa a limitação. Índice
persistente e migração permanente de pacotes anteriores seguem pendentes.

**Progresso sob demanda:** em pacotes com vínculo confiável, **Consultar
progresso** verifica o pacote e lê o banco em segundo plano para mostrar quantos
comentários distintos estão verificados e pendentes. As contagens representam o
estado atual do banco, podem abranger traduções compartilhadas com outras obras
e não representam falhas de tradução nem o número de ocorrências no PGN.
Pacotes sem vínculo confiável não recebem um progresso presumido.

**Regerar PGN:** a Biblioteca cria um novo pacote usando as traduções salvas
no banco, sem consultar o motor de tradução e sem substituir o pacote anterior.
Se faltar alguma tradução para o par de idiomas, a geração é interrompida e a
quantidade de comentários distintos ausentes é informada. Para pacotes antigos
com uma única obra compatível, o usuário confirma a correspondência antes da
geração. Os dados são consultados em uma fotografia do banco; edições ainda não
salvas não entram na nova versão. A operação verifica integridade e usa as
configurações atuais de BOM e requebra.
A regeneração também é interrompida se o original contiver comentários `;`, que
o programa ainda não traduz, ou traduções salvas apenas com espaços.
O aviso de traduções ausentes mostra até cinco exemplos curtos. A busca do vínculo,
a verificação dos arquivos e a leitura do original observam o cancelamento entre
etapas ou blocos; uma operação de sistema já iniciada pode precisar terminar.

**Busca estruturada (17/11/2026):** a Biblioteca aceita `origem:en`, `destino:pt`, `motor:google`, `situação:com-manifesto` e `data:2026-11-17`, inclusive comparações de data completa. Também aceita `nome:`, `original:`, `traduzido:`, `idioma:` e datas por ano ou mês. Os termos podem ser combinados com a busca e os filtros existentes; `?` seleciona dados não informados nos campos compatíveis. Datas inválidas não produzem correspondências.

**Produtividade e teclado:** a Biblioteca filtra e ordena pela contagem de
falhas da geração, mantendo pacotes sem essa informação como desconhecidos.
A consulta de progresso mostra percentual sem arredondar uma revisão incompleta
para 100%. `Ctrl+F` foca a busca e `Alt+←`/`Alt+→` navegam entre páginas. A ação
**Copiar resumo** copia somente metadados exibíveis, sem o conteúdo dos PGNs,
hashes ou caminhos absolutos. A acessibilidade completa do RG-034 ainda exige
validação com tecnologias assistivas, escalas e alto contraste.

A biblioteca também indica quantos filtros estão ativos e oferece **Limpar
filtros** (`Ctrl+L`), `F5` para atualizar e `Alt+Home`/`Alt+End` para acessar
a primeira ou última página. Limpar preserva a ordenação escolhida. A ordenação
e os filtros são lembrados ao fechar, exceto a busca textual; opções de idiomas
ou motor que não existirem mais voltam a “Todos”. Se a leitura da biblioteca
falhar ou estiver em curso, as preferências anteriores não são sobrescritas.
Ao fechar, a gravação também preserva um arquivo de configurações ilegível ou
corrompido, sem tentar recuperá-lo automaticamente, e informa que as
preferências não puderam ser salvas.

Transformar `Minhas Traduções` em uma página do produto, não apenas uma pasta:

- cartões/linhas com título, idioma, motor, data, progresso de revisão e falhas;
- abrir original, traduzido, pasta ou editor;
- busca, ordenação e filtro;
- manifesto JSON por pacote com caminhos relativos, hashes, versão, motor/modelo, idiomas e estado;
- política de colisão, retenção e limpeza;
- “revelar no Explorer” continua disponível.

### RG-032 — sistema visual

- escala tipográfica consistente: título, seção, corpo, metadado;
- grade de espaçamento de 4/8 px;
- tokens únicos para cor, raio, estados, foco e tipografia;
- largura responsiva: a janela mínima atual de 900 px não deve esconder comandos;
- cor comunica junto com ícone e texto, nunca sozinha;
- estados vazios com orientação concreta;
- skeleton/progresso indeterminado em operações cujo total ainda não existe;
- mensagens persistentes para falhas; toasts curtos somente para sucesso reversível.

### RG-033 — ícones

O ícone do aplicativo tem conceito coerente e versões desenhadas por tamanho. Preservá-lo. O problema está na ausência de iconografia funcional: quase todos os comandos são botões textuais.

Plano:

- adotar uma família única de ícones vetoriais alinhada ao Fluent, empacotada localmente;
- ícone + texto para comandos principais; apenas ícone onde a convenção é inequívoca e há tooltip;
- símbolos distintos para abrir, pasta, iniciar, pausar, cancelar, revisar, glossário, conflito, automático, sugestão e limpeza;
- nunca usar emoji como ícone de produção;
- validar em 100%, 150% e 200% de escala e nos temas claro, escuro e alto contraste;
- manter o gerador do ícone de marca e criar folha de contato automatizada para os ícones de comando.

### RG-034 — acessibilidade

**Tabuleiro no tamanho mínimo corrigido (02/12/2026):** o quadro aberto passa
a medir o espaço que sobra no painel de sugestões (com a lista reduzida a
40 px) e encolhe até 12 px por casa; com espaço, volta aos 24 px. O teste
`test_open_at_the_minimum_size_no_button_leaves_the_pane` falhava sem a
correção e passa com ela, numa tela de 1366×768. As duas seções continuam
visíveis. Escalas de 125–200% e Narrator não foram verificados.

**Investigação adicional (01/12/2026):** na configuração de teste, o painel
dispunha de 357 px; o cabeçalho e os botões ocupavam 152 px, o tabuleiro
aberto 230 px e a seção de semelhantes mais 32 px. Aumentar a altura mínima
declarada não alterou a altura medida nessa configuração e a tentativa foi
revertida. Uma solução precisa manter acessíveis as duas seções e ser
verificada em tamanhos e escalas diferentes; a falha continua pendente.

**Falha reproduzida no tamanho mínimo (01/12/2026):** o teste
`EditorBoardTests.test_open_at_the_minimum_size_no_button_leaves_the_pane`
falha nesta máquina: com o tabuleiro aberto, o fim da linha fica em 382 px
num painel de 357 px. A correção e sua validação em diferentes tamanhos e
escalas continuam pendentes; a reprodução não estabelece a causa completa.

**Posição textual (17/11/2026):** no editor, **Descrição (F8)** abre texto
selecionável e copiável com peças e casas, vez, direitos de roque, casa en
passant e contadores informados pela FEN. Campos ausentes ou inválidos são
indicados; a descrição não verifica a legalidade da posição. Ela é uma
alternativa textual, mas a validação com Narrator e tecnologias assistivas,
contraste e escalas continua pendente.

A referência de release deve incluir teclado completo, nome/papel/estado para tecnologia assistiva, foco visível, alto contraste e escala de texto. A Microsoft recomenda expor nomes e estados via UI Automation, tornar toda interação acessível por teclado e testar 200% de escala ([Windows accessibility best practices](https://learn.microsoft.com/en-us/windows/apps/get-started/best-practices)). Como referência mensurável, WCAG 2.2 usa 4,5:1 para texto normal, alvo mínimo de 24×24 e foco com mudança de contraste de 3:1 ([WCAG 2.2](https://www.w3.org/TR/wcag/), [Target Size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum), [Focus Appearance](https://www.w3.org/WAI/WCAG22/Understanding/focus-appearance)).

Backlog:

- mapa de tabulação e teste automatizado de foco;
- indicador de foco próprio e consistente;
- acessibilidade de `CTkButton`, campos, listas virtuais e canvas do tabuleiro verificada com Narrator;
- atalhos visíveis numa command palette (`Ctrl+K`);
- não exigir mouse para divisor, seleção múltipla ou menus contextuais;
- escalas 100/125/150/200%, 1366×768 e múltiplos monitores;
- alternativa textual completa ao tabuleiro.

### RG-035 — command palette e ações contextuais

**Estados de revisão pela paleta (01/12/2026):** sete comandos permitem
rejeitar, marcar em dúvida, limpar o estado, rejeitar e avançar, marcar dúvida
e avançar, salvar a nota ou localizar a próxima ocorrência no texto. As
ações exigem linha aberta, reavaliada ao executar, e usam os métodos existentes
de gravação, avanço e busca. Os comandos com avanço mostram seus atalhos. A
validação com tecnologias assistivas continua pendente.

**Sete comandos de revisão (01/12/2026):** a paleta do editor oferece marcar
as traduções da página ou de todo o filtro, limpar a seleção, verificar ou
exportar as marcadas, aplicar a sugestão selecionada e abrir a prévia de todas
as sugestões. Os comandos reavaliam as condições ao executar e reutilizam os
fluxos existentes, inclusive a confirmação da verificação e a prévia das
substituições. A seleção pode incluir linhas fora do filtro; o fluxo de
verificação informa esse caso. A validação com tecnologias assistivas continua
pendente.

**Sete ações da biblioteca (01/12/2026):** a paleta permite limpar
individualmente os filtros de origem, destino e motor, preservando a busca e
as demais facetas; inspecionar temporários antigos; e solicitar o cancelamento
da leitura da biblioteca, da verificação individual de integridade ou da
consulta de progresso. A disponibilidade é conferida de novo ao executar;
uma solicitação anterior não é repetida. A verificação de pacotes em lote usa
o cancelamento do seu próprio diálogo. O cancelamento é cooperativo: um
adaptador externo pode demorar a retornar. A inspeção não remove temporários.
A validação com tecnologias assistivas continua pendente.

**Mais quatro comandos do glossário (01/12/2026):** a paleta dá acesso à
comparação da edição no texto de teste, à comparação nas traduções pendentes,
à explicação da prévia e à restauração de backup. São atalhos para os fluxos
existentes, incluindo validações, prévia e confirmação da restauração; a
validação com tecnologias assistivas continua pendente.

**Navegação em configurações (28/11/2026):** sete comandos da paleta rolam
até gravação, aparência, tabuleiro, modelos, pasta de dados, limites Google
e LibreTranslate. A ação não modifica os campos. A paleta também respeita a
indisponibilidade do botão de limites quando a consulta inicial falha.
A exposição de nomes e estados a tecnologias assistivas ainda requer validação.

**Configurações (28/11/2026):** a paleta acessível pelo botão ou `Ctrl+K`
oferece salvar configurações, salvar limites Google, testar LibreTranslate,
testar credenciais, abrir a pasta de dados, esquecer consentimentos e fechar.
Os testes em andamento ficam indisponíveis e o estado é conferido novamente
ao executar; os diálogos e verificações originais continuam responsáveis por
cada ação. Outras janelas e a validação com tecnologias assistivas seguem
pendentes.

**Mais comandos no glossário (28/11/2026):** a paleta permite aplicar o
catálogo à prévia, entender a regra, copiar a prévia, limpar filtros, criar
backup, exportar CSV e importar CSV. As ações seguem os fluxos existentes,
inclusive a prévia de importação. A validação com tecnologias assistivas e a
expansão para outras janelas continuam pendentes.

**Mais comandos no editor (28/11/2026):** a paleta oferece marcar pendente,
copiar original, restaurar texto salvo, marcar linha para lote, limpar busca,
abrir glossário e exportar relatório de qualidade. Ações sobre a linha exigem
seleção e são verificadas novamente antes da execução; os métodos existentes
mantêm suas próprias confirmações e regras. A expansão a outras janelas e a
validação com tecnologias assistivas continuam pendentes.

**Editor de traduções (28/11/2026):** a paleta acrescenta sete comandos:
linha anterior, próxima linha, voltar ao ponto anterior, verificar e avançar,
descrição textual da posição, posições do comentário e trocas repetidas da
obra. A disponibilidade é conferida novamente na execução; as ações usam os
fluxos existentes de navegação, gravação e abertura de janelas. A navegação
por linha mantém a mensagem do editor ao atingir o limite da lista. A validação
com tecnologias assistivas e a expansão a outras janelas continuam pendentes.

**Curadoria (27/11/2026):** a paleta de Trocas repetidas oferece também
navegação para a página anterior, próxima, primeira e última; restauração das
ignoradas e retomada das adiadas que correspondem aos filtros; e criação de
regra automática. A disponibilidade é conferida ao executar e as ações usam
os fluxos existentes, inclusive as prévias e confirmações da regra automática.
Esses sete comandos ampliam RG-035; outras janelas e a validação com
tecnologias assistivas permanecem pendentes.

**Biblioteca (26/11/2026):** a paleta contextual é acessível pelo botão ou
`Ctrl+K`. Ela reúne busca, limpeza de filtros, atualização, navegação por
páginas e verificação dos pacotes filtrados; indica indisponibilidade durante
operações e nas bordas da paginação. As condições são conferidas novamente ao
executar, mantendo os mecanismos de leitura e verificação existentes.

**Editor de traduções (26/11/2026):** a paleta contextual abre pelo botão ou
`Ctrl+K` e permite localizar busca na lista e no texto, salvar, verificar,
histórico, próximo aviso e lista de atalhos. Os atalhos existentes são
pesquisáveis; ações que precisam de uma linha selecionada são verificadas ao
executar. Os métodos de revisão originais continuam responsáveis pela gravação.

**Glossário (26/11/2026):** o botão **Comandos (Ctrl+K)** abre uma paleta
contextual com sete ações: nova regra, salvar, buscar, focar e limpar o teste,
ir à regra anterior e ir à próxima. Os atalhos existentes aparecem na lista e
também podem ser pesquisados. As ações passam pelos métodos do editor, com as
mesmas confirmações e navegação pela lista filtrada. É um avanço de RG-035;
outras janelas e a validação com tecnologias assistivas seguem pendentes.
Salvar respeita o estado do botão do editor; navegação explica quando o filtro
está vazio ou a seleção já está no limite. As condições são verificadas de
novo ao executar o comando.

**Primeiro recorte (17/11/2026):** na janela principal, **Comandos (Ctrl+K)**
oferece busca sem acentos, navegação por setas, Enter e Escape e cinco ações:
selecionar arquivo, iniciar tradução, abrir Biblioteca, glossário e configurações.
A tradução informa quando não há caminho válido ou já existe execução e
confere essas condições novamente ao executar. Ações adicionais, atalhos nas
janelas secundárias e validação com tecnologias assistivas permanecem pendentes.

**Cinco ações adicionais (17/11/2026):** a paleta também permite selecionar uma
pasta, revisar pendências da última execução, iniciar uma nova regra no
glossário, exportar TMX e verificar dados. A revisão exige arquivos registrados;
a verificação não pode ser iniciada duas vezes. A criação de regra usa a ação
existente do editor e suas confirmações, e a lista possui barra de rolagem.

**Controle da tradução (17/11/2026):** a paleta acrescenta abrir o editor de
traduções, reprocessar falhas, pausar, continuar e cancelar. As ações usam os
mecanismos existentes e indicam quando o estado atual não permite executá-las;
o estado é conferido novamente na execução. Reprocessar mantém o diálogo e a
seleção de idiomas do fluxo existente. A paleta continua restrita à janela
principal.

Uma command palette pesquisável reduz a densidade sem esconder capacidade. Deve oferecer “Abrir arquivo”, “Iniciar”, “Ir para pendentes”, “Nova regra”, “Exportar TMX”, “Verificar dados” e configurações, mostrando atalhos e recusando ações inválidas com motivo.

### RG-036 — corretor de português com ortografia e concordância

**Validação de 05/11/2026:** a cópia integrada passou na suíte completa com
2.662 testes e 6.785 subtestes; 55 testes foram pulados, inclusive os testes
opcionais do LanguageTool real. Em execução separada com o motor local preparado,
os 43 testes opcionais do LanguageTool passaram. O CI do PR #7 passou com testes de janela e
verificação de tipos obrigatórios. Isso confirma a integração testada, mas não
aprova a distribuição autocontida nem substitui a avaliação de qualidade real.

**Andamento em 05/11/2026:** o assistente, o painel de sugestões, o vocabulário
global, a aplicação individual ou em lote e a integração local com LanguageTool
já foram implementados. A concordância permanece experimental e desligada por
padrão. Uma tentativa que atingiu 100% de precisão e 90,91% de recall no corpus
de 18 casos foi rejeitada porque outros testes detectaram sugestões incorretas;
após sua retirada, o replay confirmou 90% de precisão e 81,82% de recall. Uma cópia
local integrada preserva as alterações de saída e
permite testar a função. A distribuição autocontida permanece bloqueada pela
revisão de fontes, licenças e avisos, e pela validação final dos artefatos.

O corretor anterior já sublinhava palavras pt-BR desconhecidas com `spylls` e
excluía notação, nomes do original e termos do glossário. O assistente amplia esse
fluxo com sugestões e análise gramatical; a validação de alta confiança continua pendente.

Implementação planejada:

- preservar o corretor ortográfico local e expor até cinco sugestões por menu/teclado;
- criar o módulo profundo `PortugueseWritingAssistant`, independente de Tk;
- usar LanguageTool local como candidato gramatical, isolado em processo auxiliar HTTP restrito a loopback, mantendo `spylls` como fallback ortográfico;
- detectar concordância nominal, artigo–substantivo e sujeito–verbo, repetição acidental e espaçamento de pontuação;
- mascarar lances, casas, NAGs e `[%...]` antes da análise;
- apresentar ortografia e gramática com estilos visuais diferentes, texto explicativo e navegação por `F7`;
- aplicar uma sugestão por gesto, com undo; nunca corrigir concordância silenciosamente;
- analisar fora da thread da UI, com debounce, geração e descarte de resultado obsoleto;
- usar modo local por padrão; qualquer adaptador remoto exige consentimento próprio;
- medir precisão, falsos positivos, memória, latência e tamanho do executável antes de ativar concordância por padrão.

Os contratos, classes de ocorrência, interface, corpus e critérios de aceite estão em [REVISAO_GERAL_SPEC.md](REVISAO_GERAL_SPEC.md), seção 8. A pesquisa e a comparação de LanguageTool, Lightproof, spaCy e Stanza estão em [PESQUISA_CORRETOR_PORTUGUES.md](docs/PESQUISA_CORRETOR_PORTUGUES.md). A adoção final do LanguageTool continua condicionada à qualidade real em fragmentos de xadrez, licença, Java, memória e custo de empacotamento — não apenas a uma demonstração em frases completas.

## 8. Desempenho

### RG-040 — benchmarks como contrato

**Gate no CI (02/12/2026):** `python -m benchmarks.gate` roda extração e
geração de 1 MiB, banco de 10 mil linhas (cache completo, parcial e busca) e
6 mil regras de glossário, com cinco amostras, e compara cada mediana com os
tetos de `benchmarks/orcamento-ci.json` — cerca de 15× a medição local, com
piso de 50 ms. Roda em ~2 s e é uma etapa bloqueante do job de testes. Só
pega regressão de ordem de grandeza; microvariações e os cenários grandes
(10/100 MiB, 1 milhão de linhas, 50 mil regras) continuam manuais, e ainda não
foi visto rodando no runner remoto.

**Avanço:** `benchmarks/pgn_extraction.py` mede a leitura e extração de
comentários com PGNs sintéticos temporários. O relatório registra amostras,
mediana, p95, pico de alocações Python e ambiente. A primeira medição local,
com cinco amostras para 1 e 10 MiB, está em
[`benchmarks/baseline-local.json`](benchmarks/baseline-local.json). O p95 com
cinco amostras é apenas o maior valor observado; o corpus repete a mesma partida
e não representa todos os acervos. Na [medição local de 100 MiB](benchmarks/baseline-100mib-local.json),
a mediana de cinco amostras foi 2,41 s e o pico rastreado pelo Python foi cerca
de 421 MiB, medido em execução separada. Esse pico não inclui necessariamente
toda a memória do processo. Os outros cenários e o gate do CI continuam pendentes.

O benchmark [`glossary_matching.py`](benchmarks/glossary_matching.py) mede a
aplicação de regras automáticas sintéticas, com primeira aplicação e chamadas
seguintes. Na [medição local](benchmarks/baseline-glossario-local.json), a
mediana das chamadas seguintes foi cerca de 9,6 ms com 6 mil regras e 1,42 s
com 50 mil. Nesse cenário de 50 mil regras houve 250 mil faltas no cache de
regex em cinco aplicações, contra zero com 6 mil; isso justifica investigar
o RG-041, mas um comentário curto e regras sintéticas não representam todos os
usos. O pico de alocações Python é medido separadamente com caches limpos.

O benchmark [`translation_database.py`](benchmarks/translation_database.py)
mede cache completo, cache de até 100 comentários e busca paginada por trecho em
banco temporário sintético. Na [medição local](benchmarks/baseline-banco-local.json)
de 100 mil linhas, as medianas foram cerca de 162 ms, 0,2 ms e 43 ms,
respectivamente, com cinco amostras e possível cache do sistema aquecido. Na
[medição de 1 milhão de linhas](benchmarks/baseline-banco-1milhao-local.json),
as medianas foram 1,26 s, 0,23 ms e 398 ms, respectivamente; o cache completo
atingiu cerca de 268 MiB de alocações Python rastreadas em execução separada.
Havia outros processos ativos e o cache do sistema pode estar aquecido. Outros
cenários e um gate de CI permanecem pendentes; os números não representam
automaticamente bancos reais nem toda a memória do processo.

O benchmark [`pgn_generation.py`](benchmarks/pgn_generation.py) mede a geração
com posições já extraídas e compara a saída completa com os bytes esperados para
um corpus sintético UTF-8/CRLF. Na [medição local](benchmarks/baseline-geracao-pgn-local.json),
as medianas foram 11,7 ms para 1 MiB e 116,2 ms para 10 MiB, em cinco amostras.
A preparação, a validação e a memória previamente ocupada pelo texto e pelas
posições ficam fora da medição. Isso não comprova preservação para todos os PGNs.

Criar `benchmarks/` com corpus sintético e corpus anonimizado/permitido para:

- extrair 1 MB, 10 MB e 100 MB de PGN;
- carregar e pesquisar 10 mil/100 mil/1 milhão de traduções;
- casar 6 mil e 50 mil regras de glossário;
- abrir primeira tela dos editores;
- renderizar página, buscar e salvar regra;
- gerar PGN preservando bytes fora dos comentários;
- uso de memória por livro e por pasta.

Registrar mediana, p95, pico de memória e máquina. O CI detecta regressão grande; microvariações não quebram build.

### RG-041 — compilador de glossário

**Avanço:** a busca descarta padrões seguramente ausentes antes de compilar a
regex, preservando a busca original para casos Unicode que exigem comparação
insensível a caixa. No mesmo cenário sintético de 50 mil regras do RG-040, a
mediana das chamadas seguintes passou de 1,42 s para 61 ms e as faltas no cache
passaram de 250 mil para zero em cinco aplicações. A medição posterior está em
[`depois-filtragem-glossario-local.json`](benchmarks/depois-filtragem-glossario-local.json).
Esses números descrevem um comentário ASCII curto; textos Unicode e glossários
reais podem ter resultados diferentes. O plano compilado e o índice continuam
pendentes de medição e justificativa para os demais cenários.

**Ampliação Unicode:** padrões ASCII insensíveis a caixa também podem ser
descartados com segurança em comentários acentuados; candidatos seguem para a
regex original. A normalização para essa triagem considera as equivalências
especiais de `re.IGNORECASE`, e um teste percorre os caracteres Unicode que
casam com letras ASCII. No comentário sintético acentuado de 50 mil regras, a
mediana passou de 1,69 s para 70 ms. Resultados detalhados estão em
[`antes`](benchmarks/antes-unicode-glossario-local.json) e
[`depois`](benchmarks/depois-unicode-glossario-local.json). Regras não ASCII
continuam usando a busca anterior, portanto o ganho depende do acervo.

O glossário atual ordena e aplica regras com caches bem pensados, suficiente para 6.071 entradas. Para crescer 10×, criar um plano compilado por tipo/escopo e um índice por primeiro token/trigrama. Não introduzir Aho-Corasick ou outra estrutura complexa sem benchmark demonstrando necessidade e preservação exata da precedência.

### RG-042 — virtualização da interface

Os editores ainda constroem botões por página e mantêm estado considerável em memória. Avaliar uma lista virtualizada/canvas com acessibilidade, mas só trocar se medir ganho e preservar teclado, foco e testes. CustomTkinter pode virar o limite técnico; registrar critérios para permanecer ou migrar para Qt/WinUI, sem reescrita estética sem business case.

### RG-043 — operações incrementais

**Avanço (14/11/2026):** a inspeção de temporários conta todas as pastas
e mantém apenas os exemplos mais antigos solicitados em memória. A listagem
principal da Biblioteca ainda não possui índice persistente.

- salvar uma regra não deve exigir reconstruir todo o catálogo se um delta validado basta;
- contagens e facetas devem ser mantidas/consultadas por índice;
- estatísticas pesadas devem ser canceláveis e cacheadas por versão do banco;
- `Minhas Traduções` precisa de índice/manifesto para não varrer todo o disco a cada abertura.

## 9. Rede, privacidade e segurança

### RG-050 — consentimento e política por provedor

**Consentimento adicional (26/11/2026):** Anthropic, OpenAI e DeepSeek exibem
aviso com destino, dados enviados, custos dependentes do provedor e referência
às políticas. O aviso informa que regras automáticas do glossário do par e
sugestões aplicáveis ao lote podem acompanhar os comentários e o contexto de
lances. LibreTranslate informa o endereço da instância e que o operador define
sua política; o consentimento lembrado é vinculado ao endereço validado por um
hash. O endereço aceito é fixado para a execução, inclusive reprocessamento.

O diálogo permite aceitar somente a execução, lembrar a versão do aviso ou
cancelar. Em Configurações é possível esquecer todas as escolhas lembradas,
inclusive as dos motores Google, sem apagar chaves nem interromper uma execução
já iniciada. Avisos lembrados não acompanham automaticamente mudanças nas
políticas externas; é necessário atualizar a versão do aviso no aplicativo.
Continua pendente a validação integral de todos os caminhos que possam iniciar
chamadas fora da interface e a revisão das políticas e estimativas por versão.

**Revisão adicional (27/11/2026):** a autorização e a opção de lembrar são
perguntas separadas: recusar o envio impede a tradução. Em LibreTranslate, HTTP
é identificado como transporte sem criptografia. O banco de consentimentos usa
uma geração transacional para não recriar, após revogação, uma escolha que
estava sendo confirmada em outra instância atualizada; versões antigas que não
usam essa proteção ficam fora da garantia. As APIs de tradução e as verificações
de credenciais não seguem redirecionamentos, e o SDK da Anthropic usa o endereço
declarado no aviso mesmo se houver `ANTHROPIC_BASE_URL`. Falhas HTTP e de rede
dos adaptadores envolvidos deixam de incluir o corpo ou a exceção no registro.

**Progresso (17/11/2026):** o LibreTranslate diferencia falhas de conexão,
tempo esgotado, certificado, acesso recusado e limite do servidor, sem registrar
o conteúdo das exceções. Em Configurações, **Testar conexão e idiomas** consulta
a lista de idiomas em segundo plano e confere o par selecionado sem enviar
comentários ou chave. A consulta não valida a chave nem garante que uma
tradução posterior funcionará. Os demais requisitos de consentimento seguem
pendentes.

Antes da primeira chamada de cada motor, mostrar:

- qual texto sai da máquina;
- provedor e endpoint;
- se há contrato/cota oficial;
- estimativa de custo;
- link para política aplicável;
- opção de não usar e de não perguntar novamente para aquela versão da política.

Não enviar nomes de arquivos, caminhos locais, FEN ou metadados que não sejam necessários. Logs guardam métricas e IDs locais, não payloads.

### RG-051 — segredos fora do Windows

**Chaveiro do sistema (02/12/2026):** fora do Windows, se o pacote opcional
`keyring` estiver instalado com um chaveiro real (Keychain, Secret Service), a
chave vai para ele e `chaves-api.json` guarda só a marca `"cifra": "keyring"`
e a conta (provedor + resumo do caminho da pasta de dados). Os chaveiros
"fail"/"null" não contam. Apagar a chave remove também a entrada do chaveiro;
chaveiro trancado recusa a gravação sem alterar o arquivo. Sem chaveiro, o
arquivo continua em base64 com `"cifra": "nenhuma"`, criado com permissão
0600 em sistemas POSIX, e Configurações avisa. Os testes usam um chaveiro
falso; nenhum chaveiro real foi exercitado (a máquina de desenvolvimento é
Windows). Permissões específicas de ACL no Windows continuam pendentes.

**Progresso (13/11/2026):** as configurações informam quando a gravação ocorre
sem criptografia, indicam corretamente a chave de ambiente ativa e ocultam
inteiramente chaves com até quatro caracteres. Alterações de chaves são
sincronizadas entre instâncias; arquivos ilegíveis são preservados, e a
publicação usa temporário exclusivo. Armazenamento seguro fora do Windows e
permissões de acesso específicas no Windows ainda estão pendentes.

`api_keys.py:13-14` documenta que, sem DPAPI, a chave é apenas base64 com `cifra: nenhuma`. Isso é aceitável como fallback explícito de desenvolvimento, não como armazenamento silencioso de produção.

Plano: usar keyring do sistema quando houver; caso contrário, exigir variável de ambiente ou avisar claramente que não haverá armazenamento seguro. Restringir permissões do arquivo onde o sistema permitir.

### RG-052 — cadeia de suprimentos

**Actions fixadas por SHA (02/12/2026):** os dois workflows usam
`actions/checkout`, `astral-sh/setup-uv` e `actions/upload-artifact` pelo SHA
do commit, com a versão em comentário; o Dependabot atualiza os dois juntos. Um
teste recusa qualquer `uses:` que não termine num SHA de 40 dígitos.

**Ampliação (26/11/2026):** a auditoria agendada também possui runners de Linux
e macOS; cada um considera os marcadores do Python instalado nele, sem cobrir
todas as versões e arquiteturas. O build completo gera o inventário CycloneDX
do lock e inclui seu hash no manifesto de entregas e na proveniência. O
verificador pode conferir também o vínculo entre proveniência, manifesto e
inventário. Isso não autentica a origem de nenhum dos arquivos; a execução
remota da matriz e a inspeção do executável distribuído seguem pendentes.

**Avanço (26/11/2026):** Dependabot está configurado para propor atualizações
agrupadas do lock do uv e de ações do GitHub semanalmente; o lock usa a opção
`lockfile-only`, portanto mudanças que exigem editar requisitos diretos seguem
manuais. A configuração depende de publicação no repositório para operar.
Um workflow separado audita semanalmente ou sob demanda as versões aplicáveis
ao sistema de cada runner no lock exportado com todos os extras e grupos. O relatório usa
`pip-audit`; marcadores que não correspondem ao runner ficam fora. Na execução
local, a ferramenta apontou `PYSEC-2022-252` para `deep-translator 1.11.4` sem
versão corrigida indicada. O aviso descreve um comprometimento de publicação
em 2022 e seu intervalo cadastrado também alcança 1.11.4; isso não demonstra
que essa versão específica contenha o código malicioso. O caso requer análise.

O roteiro de entregas produz SHA-256 do instalador e do portátil recém-gerados
e um JSON de proveniência com commit, estado sujo/limpo antes do build e hash
do lock. Se Git estiver indisponível, commit e estado são nulos. Esses dados
não comprovam autoria nem garantem que o código não mudou durante o build;
assinatura e procedência verificável continuam pendentes. O comando
`python instalador/verificar-entregas.py <manifesto-SHA256>` confere as cópias
vizinhas, sem autenticar a origem do manifesto. `python instalador/gerar-sbom.py
<arquivo.json>` exporta um CycloneDX 1.5 do lock de execução com o extra LLM:
é um inventário do lock, não do executável, e não inclui os ativos ou binários
nativos. A validação de um SBOM completo do artefato permanece pendente.

- Dependabot/Renovate com PRs agrupados e teste completo;
- auditoria de vulnerabilidades no lock;
- SBOM do artefato;
- hashes e procedência do instalador;
- assinatura de código quando distribuição justificar o custo;
- versões de GitHub Actions fixadas por SHA para maior rigor;
- licença de cada dicionário/asset incluída no pacote e relatório de terceiros.

## 10. Qualidade de tradução e produtividade

### RG-060 — métrica humana como norte

**Seleção estratificada (28/11/2026):** a preparação permite sortear uma
quantidade igual por valor de um estrato declarado, com semente opcional.
Recusa dados sem o estrato ou grupos menores que a cota. O resultado global
não é ponderado e a seleção não garante representatividade; plano amostral e
leitura humana continuam pendentes. Detalhes em `docs/AVALIACAO_HUMANA.md`.
O comando `inspecionar` mostra contagens por estrato e ausências antes do
sorteio, sem imprimir os textos das amostras. A preparação também aceita
estratos repetidos para balancear as combinações observadas; a inspeção pode
contar as combinações possíveis que estão ausentes. A inspeção informa ainda
quantos originais se repetem, com comparação textual exata. A chave registra
os parâmetros e totais da seleção, sem incluí-los nas fichas cegas.
O relatório mostra acordos de aceitação e rejeição e progresso por ficha,
além das contagens de pares completos e incompletos.
O revisor pode consultar o progresso das fichas sem receber a chave; essa
consulta não autentica textos, que são conferidos no relatório final.
Quando a chave registra seleção por estratos, o relatório avisa que o
resultado global não é ponderado e pode não representar a população.

**Ferramenta local (27/11/2026):** `python -m tradutor_pgn.human_evaluation`
prepara fichas cegas embaralhadas e uma chave separada para duas traduções por
original. Após julgamento humano de aceitação sem edição, produz taxas por
motor, intervalos marginais de Wilson, contagens e diferença pareadas, totais
e por estratos informados. A diferença pareada inclui intervalo conservador
de 95% pela desigualdade de Hoeffding. Pares incompletos ficam fora das taxas e são
contados separadamente. Identificadores e hashes detectam fichas trocadas ou
textos modificados; não autenticam alterações coordenadas na chave. O formato,
uso e limites estão em `docs/AVALIACAO_HUMANA.md`. Seleção representativa,
leitura humana e estudo realizado continuam
pendentes; não há envio automático de dados.

A taxa “aceita sem editar” é a métrica principal. Executar leitura cega por par de idiomas, estratificada por comprimento, fragmento, citação, notação e presença de glossário. Reportar intervalo de confiança e comparação pareada entre motores.

### RG-061 — roteamento por risco

Não usar o mesmo motor para tudo. Classificar antes de enviar:

- cache/verificada: não envia;
- simples e baixo risco: motor barato/oficial;
- fragmento, ambiguidade, nome ou notação densa: LLM de maior qualidade;
- alta confiança de regra automática: aplicar deterministicamente;
- risco alto: destacar para revisão humana.

O usuário escolhe política (“econômica”, “equilibrada”, “qualidade”), sempre com estimativa.

### RG-062 — fila de revisão por valor

**Aviso pendente mais frequente (30/11/2026):** na paleta do editor, o comando
**Outro aviso QA pendente mais frequente** procura em segundo plano outra linha
não verificada com aviso QA dentro dos filtros atuais. Também pode ser acionado
por `Shift+F7`. A busca prioriza a quantidade de
ocorrências registradas no arquivo escolhido ou, sem arquivo, em todos os
arquivos; empates usam ID crescente. Linhas sem ocorrências registradas ficam
depois das demais e têm frequência desconhecida, pois o banco pode estar
incompleto. A busca permite cancelamento, preserva rascunhos e verifica a
elegibilidade da linha antes de navegar. A frequência reflete a consulta e pode
mudar em concorrência; ela não mede gravidade nem impacto real. Uma fila que
combine gravidade, frequência e outros sinais continua pendente.

Ordenar pendências por risco × frequência × impacto. Uma frase repetida em 200 posições deve vir antes de uma frase única; divergência de âncora, QA grave e regra automática recém-promovida vêm primeiro.

### RG-063 — reduzir gestos

**Meta da sessão (30/11/2026):** a paleta do editor permite definir ou alterar
uma meta de 1 a 10.000 itens, consultar e copiar o progresso e reiniciar a
contagem mediante confirmação. Após definir a meta, cada ID distinto verificado
individualmente nesta janela conta uma vez depois da gravação bem-sucedida;
reverificações contam, mas verificações em lote e propagadas não entram.
Alterar a meta preserva a contagem. Retornar um item a pendente ou alterá-lo
em outra janela não reduz a contagem: ela registra ações da sessão, não o
estado atual dos itens.

**Retomada de meta e progresso (30/11/2026):** **Guardar ponto de revisão**
salva também a meta e os IDs já contados; **Retomar ponto de revisão** restaura
essa fotografia após validar o ponto. Uma sessão ativa diferente exige
confirmação antes de ser substituída. Pontos antigos sem sessão preservam a
sessão atual; dados de sessão inválidos impedem a retomada. O salvamento é
manual: alterações posteriores só entram ao guardar novamente. A fotografia
fica nas configurações locais; fechar a janela sem guardá-la perde o progresso
posterior.

**Conferência dos itens contados (30/11/2026):** ao guardar, o editor lê uma
fotografia do banco e armazena hashes do original e dos idiomas de cada ID
contado. Se um item não existir, o ponto anterior é preservado. Ao retomar,
os hashes são conferidos antes de alterar a sessão; item removido ou com
identidade diferente impede a retomada. Pontos antigos com contagem sem hashes
exigem confirmação específica. Mudanças na tradução não invalidam a identidade.
Os hashes refletem o momento em que o ponto foi guardado, não comprovam a
identidade no instante de cada verificação, não autenticam o banco e podem ser
reproduzidos por conteúdo igual. Alterações concorrentes após a consulta não
são impedidas. Isso não garante retomada exata de rascunhos, rolagem ou estado
do banco.

**Atalhos existentes:** `Alt+1` a `Alt+9` aplicam sugestões numeradas no editor,
quando disponíveis; o comando existente ainda respeita o contexto da linha.

**Ponto de revisão (28/11/2026):** a paleta permite guardar, retomar e apagar
um ponto manual de revisão. Ele inclui linha, filtros e busca; a retomada é
explícita, confere banco, texto original e par de idiomas e recusa linha ou
obra indisponível. A gravação usa as configurações locais e mantém um único
ponto, substituído ao guardar outro; caminhos e texto de busca ficam nessas
configurações. A posição não é autenticada contra alterações coordenadas e a
consulta não impede alterações concorrentes no banco após a conferência.

**Painel de sugestões recolhível (28/11/2026):** o botão do editor oculta ou
mostra o painel lateral inteiro, preservando seu conteúdo e a posição do
divisor. A escolha é lembrada entre sessões; as outras ações do editor
continuam disponíveis. O mesmo comando pode ser encontrado pela paleta. A
validação com tecnologias assistivas permanece devida.

**Salvar e avançar (28/11/2026):** a opção do editor mantém o comportamento
anterior desligada por padrão e é lembrada entre sessões. Quando ligada, o
botão Salvar e `Ctrl+S` gravam a tradução sem verificá-la e avançam para a
próxima linha, inclusive entre páginas. Se a gravação remover a linha do filtro
QA, a seleção continua na linha que ocupou seu lugar. A opção não altera
Salvar e verificar; as demais melhorias desta seção permanecem pendentes.

- salvar e avançar configurável;
- aceitar sugestão por atalho;
- aplicar correção às ocorrências selecionadas;
- próxima linha de maior risco;
- comparação com memória e histórico no mesmo foco visual;
- painel lateral recolhível, sem abrir diálogos para ações frequentes;
- sessão de trabalho com meta, progresso e retomada exata.

## 11. Testes e observabilidade

### RG-070 — pirâmide por interfaces reais

Preservar os testes GUI valiosos, mas migrar lógica para presenters/módulos profundos testáveis sem Tk. A divisão recomendada:

- propriedades e corpus dourado para parser/glossário;
- contrato único aplicado a todos os provedores;
- integração `TranslationJob` com SQLite e filesystem temporários;
- poucos testes GUI por jornada crítica;
- smoke test no `.exe` gerado e no instalador;
- ensaio de upgrade/downgrade/restauração.

### RG-071 — testes que faltam

**Falhas de publicação e manifesto (28/11/2026):** sete cenários adicionais
exercitam três interrupções abruptas reais de processo (após gerar o PGN,
após copiar o original e após escrever o manifesto), dois casos de manifesto
parcial e falhas de cópia simuladas por permissão negada e disco cheio. Os
testes verificam que o original e pacotes anteriores são preservados e que a
biblioteca não apresenta pacote parcial como pronto. Nas interrupções abruptas,
os temporários permanecem disponíveis à inspeção; não são limpos pelo processo
encerrado. As falhas de sistema de arquivos foram injetadas, e a interrupção
de processo não comprova durabilidade após queda de energia. Os demais cenários
de RG-071 continuam pendentes.

**Preservação em PGNs gerados (28/11/2026):** um teste com semente fixa gera
150 arquivos sintéticos com múltiplos comentários, lances, variantes e fins
de linha, e compara os bytes completos com a saída esperada construída junto
ao corpus. Ele cobre traduções não vazias em UTF-8 sem BOM e sem requebra;
não é fuzzing exaustivo nem cobre todas as codificações ou remoção de comentários.
Os demais cenários abaixo continuam pendentes.

- concorrência de duas instâncias traduzindo e editando glossário;
- disco cheio, permissão negada e caminho longo durante saída/cópia;
- crash entre PGN gerado e cópia do original;
- corrupção parcial de manifesto/pacote;
- relógio alterado e suspensão do Windows;
- proxies, TLS interception, DNS e modo offline;
- escalas e idiomas de UI com textos mais longos;
- Narrator/teclado e alto contraste;
- propriedade “bytes fora dos spans traduzidos permanecem iguais” sobre PGNs gerados aleatoriamente;
- fuzzing do parser de comentários e do importador de glossário.

### RG-072 — eventos estruturados

**Publicação do relatório de métricas (01/12/2026):** a exportação grava
primeiro um arquivo temporário na pasta de destino e publica o relatório por
link físico, sem substituir um arquivo existente. Falhas de escrita não deixam
um relatório parcial no destino; a limpeza do temporário é feita em melhor
esforço e ele pode permanecer após falha ou encerramento abrupto. A operação
depende de suporte a links físicos no sistema de arquivos e não garante
durabilidade após queda de energia.

**Exportação local de métricas (30/11/2026):** a janela principal agrega os
eventos disponíveis da execução iniciada ou reprocessada e oferece, na
paleta, **Exportar métricas locais da execução**. O JSON é criado somente por
ação do usuário e em arquivo novo, sem substituir outro arquivo. Ele contém contagens agregadas, sem textos,
caminhos ou identificadores dos pacotes, e indica se a execução estava em
andamento ao consultar a fotografia. Os dados ficam em memória até outra
execução substituí-los ou a janela fechar; nada é enviado automaticamente.
As contagens de comentários incluem cache e podem repetir textos entre
arquivos; falhas por motivo refletem eventos do worker e não incluem falhas de
entrega nem tentativas HTTP. Os sinais de limite cobrem apenas os motores
Google experimentais. Ausência de eventos não comprova ausência de falhas.
Cobertura completa de eventos e métricas continua pendente.

**Desfecho observado (30/11/2026):** quando a execução chega a criar seu
registro, o worker pode emitir `RunFinished` com o desfecho calculado, novas
traduções inseridas, comentários com falha e falhas de entrega separadas. O
evento também informa se o registro final foi atualizado e confirmado no banco.
O relatório local incorpora essa fotografia; desfecho nulo significa que o
evento não foi observado, inclusive quando o processamento terminou antes de
criar o registro. Os eventos são entregues em melhor esforço, não autenticam
o relatório e não comprovam que o estado do banco permaneceu inalterado depois.

**Sinal de limite Google experimental (30/11/2026):** o observador opcional do
worker pode receber `RateLimited` para cada HTTP 429 observado nos motores gtx
e deep-translator. Uma exceção genérica de limite da biblioteca é identificada
separadamente, sem afirmar que houve HTTP 429. O evento não contém texto,
endereço ou espera presumida e é emitido após a tentativa de registrar o
cooldown compartilhado, inclusive quando essa gravação falha e bloqueia a
execução. HTTP 403 e outros provedores não geram esse evento. A entrega é
síncrona e de melhor esforço, não persiste dados nem confirma que o prazo de
espera foi cumprido. A integração geral e os demais provedores permanecem
pendentes.

**Lotes e falhas (30/11/2026):** um observador opcional do worker também pode
receber `BatchStarted` para cada lote lógico, inclusive itens recuperados do
cache, e `CommentsFailed` com contagem e motivo agregado: resposta recusada,
provedor sem resposta ou itens não tentados após o disjuntor. Os eventos usam
índices de arquivo e lote, sem textos ou caminhos; contagens de falha seguem os
mesmos incrementos do worker e não equivalem a tentativas HTTP. Um formatador
produz mensagens humanas. A entrega é síncrona e de melhor esforço: exceções do
observador são ignoradas, mas um observador lento pode atrasar o worker. Não há
persistência nem envio automático; a integração geral ainda está pendente.

**Publicação (30/11/2026):** a publicação de pacotes pode entregar a um
observador opcional o evento imutável `OutputWritten`, com identificador do
pacote, idioma de destino e quantidade de comentários que falharam na geração,
quando informada. O evento é emitido somente depois da publicação concluída e
fora do bloqueio de publicação; falha ou cancelamento não o emitem. Exceções do
observador são ignoradas para não desfazer ou classificar como falha um pacote
já publicado. O worker aceita encaminhar um observador, e há um formatador para
texto humano. O evento não inclui caminhos nem comentários; não é persistido,
enviado automaticamente nem garante entrega ao observador. As demais etapas,
tipos de evento e integração geral continuam pendentes.

Substituir strings como contrato de observabilidade por eventos tipados: `BatchStarted`, `RateLimited`, `CommentFailed`, `OutputWritten`. Um formatador produz log humano. Métricas locais agregadas podem ser exportadas pelo usuário; nada deve ser enviado automaticamente sem consentimento.

## 12. Plano de execução

### Marco 0 — segurança operacional (1–2 semanas)

**Em andamento (23/10/2026):** publicação transacional do pacote, detecção de alteração do arquivo-fonte, estados de falha/cancelamento fiéis e atualização de `certifi`/`urllib3` implementados e cobertos por testes. Os artefatos existentes em `dist/` ainda precisam ser reconstruídos para incorporar a nova resolução.

- RG-000 identidade/deduplicação do glossário;
- RG-000B escrita atômica do pacote;
- RG-001 modo seguro do Google e limites;
- RG-002 CI bloqueante;
- RG-003 verificação/restauração;
- RG-014 dependências coerentes;
- testes da nova pasta de traduções e escrita atômica do pacote.

**Saída:** versão patch segura, sem redesign.

### Marco 1 — medir e estabilizar (2–3 semanas)

- benchmarks RG-040;
- eventos RG-072;
- leitura cega RG-060;
- métricas de gestos do glossário;
- auditoria de acessibilidade das jornadas atuais.

**Saída:** baseline publicada neste documento, com números e limites.

### Marco 2 — módulos profundos (4–8 semanas)

- `TranslationJob` e contratos de provider;
- `GlossaryCatalog` e `GlossaryEngine`;
- pacotes de saída com manifesto;
- expansão progressiva do mypy;
- testes novos nas interfaces e remoção dos redundantes.

**Saída:** comportamento byte a byte preservado, interface interna menor.

### Marco 3 — interface produtiva (4–6 semanas)

- protótipo navegável da nova janela;
- teste de tarefas com usuário real antes da implementação completa;
- centro Traduzir, Biblioteca e Glossário;
- sistema visual, ícones e command palette;
- teclado, foco, escala e alto contraste.
- sugestões ortográficas acionáveis e painel de revisão linguística;

**Saída:** redução medida de gestos e tempo nas três jornadas principais.

### Marco 4 — inteligência de curadoria (3–6 semanas)

- caixa de entrada do glossário;
- impacto, explicação e revisão em lote;
- roteamento por risco;
- priorização da fila humana;
- painel de qualidade por motor/par.
- concordância pt-BR local, ativada após cumprir a precisão mínima da spec;

**Saída:** aumento demonstrado de aceitação sem editar e menor tempo por mil palavras.

## 13. Critérios de sucesso

| Objetivo | Métrica |
|---|---|
| estabilidade | zero perda/corrupção em testes de crash e recuperação |
| Google seguro | zero seleção silenciosa do endpoint não oficial; cota global respeitada |
| qualidade | taxa de aceitação sem editar por motor/par, medida cegamente |
| produtividade | tempo e gestos por 100 comentários e por regra de glossário |
| performance | orçamento p95 e memória para corpus pequeno/médio/grande |
| arquitetura | worker sem dependência de Tk; interfaces explícitas e tipadas |
| acessibilidade | jornadas críticas completas por teclado em 200% e alto contraste |
| release | CI crítico bloqueante e smoke test do artefato instalado |
| glossário | cada decisão explica casamento, vencedor, escopo e impacto |

## 14. Decisões que não devem ser tomadas ainda

- reescrever tudo em outra toolkit de UI sem provar que CustomTkinter impede os requisitos;
- adicionar estruturas algorítmicas complexas ao glossário sem benchmark acima de 6 mil regras;
- transformar toda função em classe ou criar portas com um único adaptador;
- enviar telemetria remota por padrão;
- substituir o ROADMAP histórico: ele continua sendo a memória das decisões;
- tornar um LLM padrão apenas por QA automática; a leitura cega humana decide;
- prometer ausência de “ban” ou segurança do `gtx`: não há contrato que sustente essa promessa.

## 15. Próxima ação recomendada

**Atualização de 06/11/2026:** implementar RG-003 em etapas verificáveis:
primeiro uma inspeção que não altere o acervo e não exponha conteúdo sensível;
depois um ensaio de restauração em diretório temporário, incluindo banco,
glossário, configurações e pacotes de tradução. A inspeção precisa informar
limitações de bases em uso e arquivos SQLite WAL, sem prometer consistência de
uma cópia feita enquanto o programa grava. Validar também o fluxo do instalador.
Em paralelo, manter RG-036 aberto até atingir a meta de qualidade e concluir as
fontes, licenças e avisos do pacote autocontido.

Abrir cinco issues a partir do Marco 0, cada uma com responsável, teste de aceite e medição. A primeira deve ser **“Tornar Google não oficial explicitamente experimental e adicionar política global de cota/cooldown”**. Em paralelo, produzir um protótipo descartável da janela principal proposta e medir três tarefas: iniciar uma tradução, retomar pendentes e criar uma regra automática com segurança.
