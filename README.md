# PGN Tradutor Pro

Aplicacao CustomTkinter para traduzir comentarios de arquivos PGN, com cache em
SQLite e glossario de substituicoes.

O comportamento esperado do sistema e as garantias que os testes protegem estao
em [SPEC.md](SPEC.md). O [ROADMAP.md](ROADMAP.md) registra as melhorias, feitas e
pendentes, com o motivo de cada decisao e as medicoes que a sustentam.
A [Revisão Geral](REVISAO_GERAL.md) consolida esse historico num roadmap
executivo atual, com prioridades de produto, engenharia, glossario, interface,
desempenho, rede e seguranca.
A especificacao normativa do estado-alvo esta em
[REVISAO_GERAL_SPEC.md](REVISAO_GERAL_SPEC.md), incluindo o corretor de
portugues com sugestoes ortograficas e de concordancia.

## Regerar um PGN após corrigir traduções

Salve as correções no editor, abra **Biblioteca** e escolha **Regerar PGN** no
pacote desejado. O programa usa as traduções salvas no banco e cria uma nova
pasta em **Minhas Traduções**, preservando a versão anterior e sem chamar o
tradutor. Se algum comentário não tiver tradução salva, a geração é interrompida
e a quantidade de comentários distintos ausentes é informada. Em pacotes antigos,
uma correspondência compatível precisa ser confirmada antes da geração.
Comentários no formato `;` ainda não são traduzidos pelo programa; se o original
os contiver, a regeneração é interrompida e o motivo é informado.

## Revisão linguística em português (experimental)

No editor, o painel **Revisão linguística** lista as ocorrências na ordem do
texto, mostra explicação e até cinco sugestões. Clique numa ocorrência para
revelar o trecho; use **F7** para avançar e **Shift+F7** para voltar. Sem ocorrência
linguística ativa, F7 mantém a navegação dos avisos QA; **Ctrl+F7** vai ao
outro aviso QA pendente mais frequente. O cabeçalho recolhe o
painel, que também se recolhe em telas estreitas.

**Aplicar** altera a ocorrência selecionada; **Ctrl+Z** desfaz. A tradução é
salva pelo fluxo normal do editor. **Aplicar todas iguais neste livro** exige
prévia/confirmação, alcança as traduções do livro aberto e cria uma operação
agrupada de desfazer. Não cria regra de glossário. SAN, tags PGN, nomes da
origem e termos do glossário são protegidos; resultados de texto antigo são
descartados. Nenhuma sugestão é aplicada automaticamente.

Em **Configurações**, ortografia vem ligada e **Verificar concordância
(experimental, local)** vem desligada, inclusive ao abrir configurações antigas.
Você pode escolher categorias, testar a revisão local, listar/remover palavras
do vocabulário pessoal e reativar regras. **Ignorar uma vez** vale para aquela
ocorrência/versão; **Ignorar na sessão** dura até fechar o programa. Adicionar ao
vocabulário pessoal vale para todos os livros. Desativar uma regra persiste seu
ID e pode ser revertido nas configurações.

| Modo | Significado e recuperação |
|---|---|
| Completo | Ortografia e gramática locais disponíveis; sugestões continuam experimentais. |
| Iniciando / Reiniciando | Aguarde o motor local; ortografia continua utilizável. |
| Somente ortografia | Concordância desligada ou indisponível. Confira a preferência e o diagnóstico. Após falha há no máximo um reinício; nova falha mantém fallback na sessão. |
| Indisponível | Não há análise utilizável; confira idioma pt-BR, dicionário local e permissão de leitura. Salvar e editar continuam disponíveis. |

Não interprete fallback como ausência de erros. Feche normalmente o programa
para encerrar o processo Java que ele iniciou; após corrigir recursos ausentes,
reabra e use **Testar revisão local**. Não é necessário instalar Java do sistema:
o candidato usa o runtime reduzido preparado em `build/vendor` no desenvolvimento
e recursos internos no executável. Não há download automático durante o uso.
Se os recursos opcionais faltarem, a abertura e as configurações permanecem
disponíveis e a revisão informa a capacidade restante.

### Dados, privacidade e diagnóstico

O assistente de escrita funciona offline: Spylls/VERO local e LanguageTool 6.6
via HTTP somente em `127.0.0.1`, em porta dinâmica cujo listener é verificado
como pertencente ao filho. Não existe fallback remoto, telemetria ou envio de
comentários para LanguageTool na internet. Os motores de **tradução** continuam
seguindo as configurações de API escolhidas para tradução.

Na [pasta de dados](#onde-ficam-os-seus-dados), ficam
`pgn_tradutor_pro_settings.json`, `vocabulario-pessoal.json` (e seu lock estável)
e `writing-metrics.db`. O vocabulário contém as palavras adicionadas explicitamente;
o banco de métricas contém somente contagens por dia/categoria/ID de regra/ação,
sem texto, sugestões ou livro. As métricas são locais e best-effort. Não exclua
o lock enquanto houver instâncias abertas. Antes de atualizar ou voltar versão,
feche o app e faça cópia da pasta de dados, incluindo rascunhos, glossário e
bancos. Leituras antigas recebem defaults sem regravar o arquivo; gravações
mesclam seções e preservam chaves desconhecidas. Uma versão antiga que sobrescreva
o JSON inteiro não oferece essa garantia; preserve o backup para downgrade.

Logs da revisão registram apenas metadados validados, nunca comentário ou
sugestões. O temporário do sidecar contém configurações e é removido no fechamento;
stdout/stderr Java são descartados. Para reportar problema, informe modo,
diagnóstico fixo, versão do app/motor, IDs de regras e medidas agregadas. Não
anexe banco, rascunho, vocabulário ou texto privado. Para desenvolvedores, o comando
abaixo usa apenas frases sintéticas, testa o motor real sem Java no PATH e
registra medidas em `build/vendor/measurements.json`:

```powershell
uv run python ferramentas/preparar_languagetool.py smoke
uv run python ferramentas/preparar_languagetool.py validate
```

`validate` atualmente recusa o candidato: a auditoria de redistribuição de
licenças/fontes/notices está pendente. Não edite a aprovação para contornar o gate.
O runtime medido tem **47.838.546 B** e os recursos LanguageTool **405.072.337 B**
(soma **452.910.883 B**, antes dos metadados). O tamanho real do novo instalador
e portátil ainda não foi medido, pois sua geração está bloqueada.

No replay real mais recente do corpus sintético de 18 casos, a precisão foi
**90%** e o recall **81,82%**: a meta de 95% de precisão ainda não foi atingida.
Um protótipo que alcançou 100% nesse corpus foi rejeitado após outros testes
encontrarem sugestões incorretas. As medições anteriores de desempenho também
não aprovaram o modo completo; a publicação progressiva foi otimizada depois e
precisa de validação final. A concordância continua experimental. Veja as
[melhorias de qualidade](docs/superpowers/reports/task-9-quality-improvements.md)
e o [protótipo rejeitado](docs/superpowers/reports/task-9-prefix-orthography-2026-11-05.md).

## Requisitos

Python 3.13 (fixado em `.python-version`; o `uv` cria o ambiente na versao certa
automaticamente).

## Usando uv

Instale as dependencias e crie o ambiente virtual:

```powershell
uv sync
```

O `pyproject.toml` e a fonte das dependencias (o `uv.lock` deriva dele); o
`requirements.txt` existe para quem usa `pip` e tem de dizer o mesmo. Ate
2026-09-14 ele dizia mais — o `spylls` do corretor de prosa so estava la —, e
`uv sync` abria o programa sem corretor, em silencio (ROADMAP 28.1).

Execute a aplicacao:

```powershell
uv run python .\PGN_Tradutor_Pro.py
```

Verifique sintaxe dos modulos principais:

```powershell
uv run python -m compileall .\PGN_Tradutor_Pro.py .\tradutor_pgn
```

Execute a suíte completa (inclui os contratos pytest do assistente):

```powershell
uv run python -m pytest -q
```

Parte da suite abre as janelas de verdade e clica nos widgets (o editor de
traducoes, o de glossario e a janela principal). Onde nao houver display, essas
classes sao puladas e o restante roda normalmente.

Sete testes que medem pixels pulam em telas menores que 1100 x 740 (a maior
janela nao cabe) — e o caso do runner do GitHub, de 1024 x 768; a mensagem do
skip diz a tela.

Os testes sem janela estao divididos por dominio — `tests/test_banco.py`,
`test_ocorrencias.py`, `test_glossario.py`, `test_worker.py`, `test_api.py`,
`test_ferramentas.py`, `test_pgn.py`, `test_notacao.py`, `test_editor.py`,
`test_settings.py`, `test_qa.py`, `test_corretor.py`, `test_llm.py`,
`test_piloto_llm.py` —, entao "mudei uma funcao,
rodo os testes dela" e um modulo de poucos segundos:

```powershell
uv run python -m pytest tests\test_glossario.py -q
```

O que os modulos dividem entre si (os `Fake*`, o harness do worker, os PGN de
amostra, o sandbox por modulo) esta em `tests/helpers.py`. Ha um CI em
`.github/workflows/testes.yml` (Windows, porque os testes de janela precisam de
uma sessao de desktop) que roda os testes ordinários em push/PR. A preparação
autocontida exige workflow manual e aprovação de redistribuição; atualmente
está bloqueada. O lint e o `ruff` com as regras escritas no `pyproject.toml` (o
conjunto padrao dele muda entre versoes); `uv run mypy` confere os modulos ja
anotados inteiros (incluindo `translation_api.py`, `database.py`, `word_count.py`) e
exige tipos em toda funcao nova deles e nos módulos tipados de escrita,
proteção, vocabulário, lifecycle, controller, métricas e ferramentas de avaliação.

> Se `uv run` reclamar de um Python inexistente (`No Python at ...`), o `.venv`
> ficou apontando para uma instalacao removida. Apague a pasta `.venv` e rode
> `uv sync` de novo.

## Executavel (rodar sem Python instalado)

Gera o `.exe` para Windows que roda em maquinas sem Python — e, com ele, o
instalador e o zip portatil — num comando so:

**Estado deste candidato:** release bloqueado pela auditoria de licenças,
fontes e notices do sidecar. Os comandos abaixo descrevem o fluxo após aprovação;
o validador recusa executável/ZIP/instalador enquanto o gate estiver bloqueado.

```powershell
python .\instalador\gerar-entregas.py
```

O roteiro ([instalador/gerar-entregas.py](instalador/gerar-entregas.py)) roda o
PyInstaller num ambiente **so de execucao**, `build\venv-exe`, montado do
`uv.lock` com `--no-dev --extra llm`: o executavel leva o SDK do Claude e nada
das ferramentas de desenvolvimento. Nao rode o PyInstaller direto de um Python
qualquer — ele leva tudo o que o interpretador tiver e a analise alcancar, e o
`.venv` de desenvolvimento punha o mypy e o pytest dentro do pacote (ROADMAP
29.2). Precisa do `uv` no PATH e, para o instalador, do Inno Setup 6; com
`--so-exe` ele para depois do executavel. A receita do PyInstaller esta em
[PGN_Tradutor_Pro.spec](PGN_Tradutor_Pro.spec), com o motivo de cada decisao.

Para gerar a distribuição com os dois motores Google não oficiais desabilitados,
adicione `--sem-google-experimental` ao comando de geração. A opção vale para o
executável produzido; outras opções de provedor continuam disponíveis conforme
suas próprias configurações.

O build completo também grava, em `instalador\saida`, um arquivo
`*-sbom-lock.json` com o inventário do lock, um arquivo `*-SHA256SUMS.txt`
com os hashes do instalador, do portátil e do inventário e um arquivo
`*-proveniencia.json` com o commit, estado do repositório antes do build e hash
do `uv.lock`. Para conferir cópias colocadas na mesma pasta do manifesto:

```powershell
python .\instalador\verificar-entregas.py 'C:\pasta\PGN-Tradutor-Pro-0.4.0-SHA256SUMS.txt'
```

Para conferir também o vínculo do manifesto e do inventário com a proveniência,
acrescente `--proveniencia 'C:\pasta\PGN-Tradutor-Pro-0.4.0-proveniencia.json'`
e `--sbom 'C:\pasta\PGN-Tradutor-Pro-0.4.0-sbom-lock.json'`. Isso detecta
inconsistências entre os arquivos, mas não impede alterações coordenadas em
todos eles.

Obtenha o manifesto por um canal confiável: hashes detectam alterações, mas não
autenticam a origem. A proveniência não substitui assinatura e não comprova que
os arquivos de código permaneceram iguais durante o build. O comando abaixo
gera um inventário CycloneDX do lock de execução, incluindo o extra LLM:

```powershell
python .\instalador\gerar-sbom.py 'C:\pasta\dependencias-lock.json'
```

Esse inventário não é inspeção do executável: inclui dependências condicionais
de outras plataformas e não cobre todos os binários nativos ou recursos.

Sai em `dist\PGN_Tradutor_Pro\`, e **a pasta esta completa** — nao copie
nada para dentro dela. O glossario, o dicionario de grafias, a semente e a lista
de termos suspeitos ja vao embutidos em `_internal\`.

O valor histórico de ~79 MB antecede o sidecar e não estima esta entrega.
Runtime reduzido, JARs/dados, licenças, SBOM e manifesto são obrigatórios no
candidato autocontido; recursos ausentes ou auditoria incompleta barram o build.

> Ate a versao anterior estas instrucoes mandavam copiar o `Substituicoes.txt`
> para dentro de `dist\`. Era uma armadilha: um instalador construido sobre
> aquela pasta levaria o glossario junto e o **sobrescreveria** a cada
> atualizacao — em silencio, e justamente o arquivo que representa meses de
> curadoria. Hoje o glossario vai no pacote com outro nome
> (`Substituicoes-inicial.txt`) e quem o instala e a primeira execucao, so quando
> ainda nao ha nenhum na pasta de dados.

Se o `spelling_ssp\spelling.ssp` nao existir na hora do build, o PyInstaller
avisa e segue: o executavel sai sem o dicionario e so o "Normalizar PGN" fica
sem funcionar. Estar embutido nao o congela — o build e onedir, entao da para
troca-lo por uma edicao mais nova das classificacoes sem reconstruir.

O mesmo vale para `dicionarios\`, que leva os dicionarios hunspell do corretor
ortografico de prosa: o `.spec` empacota o diretorio por varredura, e sem ele o
executavel sai sem corretor — a janela de edicao avisa, e nada mais deixa de
funcionar. Ver `dicionarios/LEIAME.md` para a procedencia, a licenca e como
acrescentar um idioma.

O icone sai de `recursos\PGN_Tradutor_Pro.ico`, que e **gerado por codigo**
(`python recursos\gerar_icone.py`). Sem ele o build avisa e segue, com o icone
padrao do PyInstaller.

### As duas entregas

O mesmo executavel vira duas coisas. **A diferenca entre elas e um arquivo
vazio** — o `portatil.txt` ao lado do `.exe`. O `gerar-entregas.py` gera as
duas; os passos, separados, sao:

```powershell
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" .\instalador\PGN_Tradutor_Pro.iss
python .\instalador\empacotar-portatil.py
```

| entrega | onde grava os dados | para quem |
|---|---|---|
| `PGN-Tradutor-Pro-<versao>-instalador.exe` | `%APPDATA%\PGN Tradutor Pro\` | quem instala na propria maquina |
| `PGN-Tradutor-Pro-<versao>-portatil.zip` | `dados\`, na propria pasta | pendrive, disco externo, maquina de terceiro |

As duas saem em `instalador\saida\`. O zip leva um `LEIA-ME-PORTATIL.txt` que
explica onde os dados ficam e como atualizar sem perder o acervo.

> **Nunca ponha um `portatil.txt` dentro de `dist\`.** O instalador empacota
> aquela pasta inteira, e o marcador faria a versao instalada gravar dentro de
> `Program Files`. O `empacotar-portatil.py` escreve o marcador direto no zip e
> se recusa a rodar se achar na pasta do programa qualquer coisa alem do `.exe`
> e do `_internal` — marcador, chave de API, banco, pasta `dados\` (I11). Como o
> `gerar-entregas.py` faz o zip antes do instalador, a recusa barra os dois.

### Onde ficam os seus dados

Para verificar o acervo, use **Ferramentas → Verificar meus dados**. O [guia de
backup e recuperação](docs/RECUPERACAO_DADOS.md) explica como copiar e testar
uma restauração, incluindo arquivos SQLite WAL e chaves de API.

**Nao e mais ao lado do `.exe`.** Quem decide e como o programa foi iniciado:

| inicio | pasta de dados |
|---|---|
| com `PGN_TRADUTOR_DATA=<pasta>` | a pasta que voce disser — vence todas |
| o `.exe` **portatil** (com `portatil.txt` ao lado) | `dados\`, dentro da propria pasta |
| o `.exe` instalado | `%APPDATA%\PGN Tradutor Pro\` |
| `python PGN_Tradutor_Pro.py` | ao lado do script |

Glossario, banco, configuracoes, `backups\` e `logs\` seguem essa pasta. E o que
faz uma atualizacao poder trocar o programa inteiro sem tocar no seu trabalho — e
o que permite ter o app instalado e o repositorio na mesma maquina sem que um
enxergue os dados do outro. O programa diz no log da abertura qual pasta esta
usando.

Quem ja usava a versao distribuida como pasta nao precisa fazer nada: na primeira
execucao o programa **copia** o que encontrar ao lado do `.exe` para a pasta de
dados. Copia, e nao move — voltar para a versao antiga continua funcionando.
`backups\` e `logs\` ficam onde estao (podem ter centenas de MB) e o log diz onde.

O Google não oficial e o `deep-translator` compartilham uma pausa após sinais
de limite quando usam a mesma pasta de dados. Por padrão, o programa permite
até 60 tentativas por minuto e 3.000 em 24 horas; ajuste esses valores em
**Configurações → Limites dos motores Google não oficiais** e clique em
**Salvar limites Google**. Cada reserva conta, mesmo se a tentativa falhar ou
for cancelada logo antes do envio.
O arquivo `google-cooldown.db` guarda limites, prazos e registros de tentativas
usados na contagem, sem comentários ou chaves. A espera pode ser cancelada;
outras pastas de dados têm controles próprios. A proteção reduz tentativas, mas
não garante que o serviço deixe de limitar o acesso.
Após reinício ou ajuste significativo do relógio, o programa pode prolongar a
espera por segurança. Instâncias de versões antigas não respeitam esses limites.
As tentativas são reservadas antes do envio; uma suspensão do computador nesse
intervalo pode deslocar o horário em que o serviço recebe a requisição.
Antes do primeiro uso de cada um desses motores não oficiais, o programa pede
consentimento para enviar os comentários e idiomas ao Google. Recusar impede
o início da tradução; a escolha aceita é registrada para aquele motor.

Para Anthropic, OpenAI, DeepSeek e LibreTranslate, o programa mostra o destino
e os dados enviados antes da tradução. Você pode recusar, permitir uma execução
ou lembrar a autorização para a versão do aviso. No LibreTranslate, uma URL
diferente exige nova autorização, e HTTP é indicado como não criptografado. Em
**Configurações**, a opção **Esquecer consentimentos de provedores** faz os
avisos voltarem a aparecer, sem apagar chaves nem interromper uma execução já
iniciada. Versões antigas abertas ao mesmo tempo não participam da proteção
contra uma confirmação concorrente após a revogação.

### Instalador

A receita esta em [instalador\PGN_Tradutor_Pro.iss](instalador/PGN_Tradutor_Pro.iss)
(Inno Setup 6). Depois de gerar o `dist\`:

```powershell
ISCC.exe .\instalador\PGN_Tradutor_Pro.iss
```

Sai em `instalador\saida\` (~26 MB). Ele instala por usuario (sem pedir
administrador), cria os atalhos, **nao distribui nenhum arquivo de dados** e, ao
desinstalar, pergunta antes de apagar a pasta de dados — com "Nao" como resposta
padrao. Numa desinstalacao silenciosa nao ha pergunta, e os dados ficam.

O ciclo completo — instalar, usar, atualizar por cima, desinstalar — tem um
roteiro que qualquer um pode repetir:

```powershell
powershell -ExecutionPolicy Bypass -File .\instalador\verificar-ciclo.ps1
```

Ele instala a versao do projeto, deixa o programa criar a pasta de dados, **edita
o glossario**, instala uma versao mais nova por cima e confere que o glossario
continua byte a byte o mesmo; tenta instalar a anterior por cima e confere que
foi recusada; depois desinstala e confere que os dados sobreviveram. E o que
protege as garantias I1, I4 e I5 da SPEC, que a suite de testes nao alcanca. Ele
se recusa a rodar se ja houver dados em `%APPDATA%\PGN Tradutor Pro` — nao usa o
seu acervo como cobaia.

### A versao

Ela vive num lugar so, `tradutor_pgn/__init__.py`:

```python
__version__ = "0.4.0"
```

Dela saem o titulo da janela, o cabecalho do TMX exportado, o recurso de versao
do `.exe` e a versao do instalador — que **le do proprio executavel** em vez de
declarar a sua. Para lancar uma versao nova, troque essa linha (e a mesma no
`pyproject.toml`, que um teste compara) e reconstrua; o resto acompanha sozinho.

Instalar uma versao mais velha por cima de uma mais nova nao acontece em
silencio: o instalador pergunta, e numa instalacao silenciosa recusa.

### O que saber antes de distribuir

- **O executavel nao e assinado.** O SmartScreen do Windows vai avisar na
  primeira execucao ("Windows protegeu o computador" -> "Mais informacoes" ->
  "Executar assim mesmo"), e alguns antivirus marcam executaveis do PyInstaller
  por heuristica. Assinar exige um certificado de codigo pago.
- **Roda em Windows 10 ou 11 de 64 bits sem instalar mais nada**: o Python, o
  runtime do Visual C++ e o Tcl/Tk vao dentro da pasta (conferido binario a
  binario, ROADMAP 29.3). Nao roda no Windows 7 nem em Windows de 32 bits; em
  processador ARM, so no Windows 11, que emula x64. O PyInstaller empacota para
  a plataforma em que roda: para outra, o build tem de acontecer nela.
- **Prefira um caminho curto para a pasta do programa.** Com mais de 188
  caracteres o Windows recusa as fontes do customtkinter, e o programa abre com
  os cantos dos botoes um pouco serrilhados (ROADMAP 29.1). O instalador poe o
  programa em `%LOCALAPPDATA%\Programs` (ou em `Program Files`), longe disso; o
  zip portatil depende de onde for descompactado.
- **O tabuleiro do editor nao vem no executavel**: o python-chess e GPL e fica de
  fora de proposito (ver "O tabuleiro do editor (opcional)").
- **Nenhuma chave de API vai junto.** Sem chave o programa traduz pelo Google;
  para usar Claude, ChatGPT ou DeepSeek, cada usuario grava a propria chave em
  Configuracoes, e ela fica cifrada para a conta do Windows dele. As entregas
  0.4.0 foram varridas por formato de chave e pelo valor das chaves da maquina
  que as construiu (ROADMAP 29.5).

## Normalizacao de metadados PGN

O botao `Normalizar PGN` corrige apenas metadados PGN (`White`, `Black`, `Site`,
`Event` e `Round`) usando o dicionario em `spelling_ssp/spelling.ssp`.
Comentarios, lances e variantes nao sao alterados.

Os arquivos corrigidos sao gravados ao lado do original com o sufixo `-NORM.pgn`.
Um arquivo que falhar (permissao negada, arquivo aberto em outro programa) e
contado e informado; os demais do lote continuam sendo normalizados.

Para acrescentar nomes ao dicionario, basta abrir um segundo bloco `@PLAYER ""`
no fim do arquivo: blocos repetidos da mesma secao se somam, e o primeiro a
definir uma grafia vence.

**A primeira normalizacao cria um `spelling.db` na pasta de dados** e leva uns
2 segundos a mais para isso — sao 513 mil grafias indexadas. (Rodando do fonte, a
pasta de dados e a do projeto, entao ele cai ao lado do dicionario; instalado,
ele vai para o `%APPDATA%` junto com o resto — indice e escrita, e escrita nao
mora na pasta do programa.) Dali em diante o
botao abre o indice em milissegundos, em vez de reler os 30 MB do arquivo a cada
uso. Trocar o `spelling.ssp` por uma versao nova reconstroi o indice sozinho (ele
guarda o hash do arquivo de onde veio); apagar o `spelling.db` tambem e seguro, e
ele volta na normalizacao seguinte. Esse indice e derivado; o catalogo
autoritativo do glossario, `glossario-v2.db`, precisa de backup proprio.

O `spelling.ssp` **vem com o projeto** (29 MB, ~513 mil nomes de jogadores, mais
sedes, eventos e rodadas), e por isso o botao funciona sem preparo — inclusive no
executavel, onde ele vai embutido. E um arquivo de terceiros: o spellcheck do
Scid, com as classificacoes FIDE de abril de 2024. Trocar por uma edicao mais
nova e substituir o arquivo; carrega-lo custa ~1,1 s, uma vez por uso do botao.

## Glossario

Se aparecer aviso de arquivo legado divergente, abra **Glossario > Importar
CSV**, escolha `Substituicoes.txt`, revise a previa e confirme as novas entradas.
Em seguida, confirme a sincronizacao para preservar uma copia `.revisao-*.bak`
do arquivo externo e publicar o catalogo atualizado. Entradas conflitantes ou
invalidas continuam na copia de seguranca para revisao manual.

`glossario-v2.db` e a fonte autoritativa do glossario. `Substituicoes.txt` e
um espelho legivel, exportado apos cada transacao confirmada, e um formato de
importacao explicita. O antigo `glossario.db` pertence ao fluxo legado; nunca
substitui o catalogo V2. Cada regra tem um tipo:

- `cleanup`: aplicada ao comentario **antes** de enviar para a API.
- `automatic`: aplicada a resposta da API, sem revisao humana.
- `suggestion`: oferecida no editor de traducoes, aplicada a pedido.

Regras escritas inteiramente em minusculas casam sem diferenciar maiusculas;
qualquer maiuscula torna a regra sensivel a caixa. Na aplicacao em cascata, a
regra de padrao mais longo tem precedencia, para que uma regra generica nao
encubra uma especifica (garantia S3 na [SPEC.md](SPEC.md)).

Cada regra pode ainda declarar uma **prioridade** inteira, zero por padrao: a
maior e aplicada primeiro, e so entre prioridades iguais o comprimento volta a
decidir (garantia S10). Ela existe porque a especificidade e derivada do texto —
sem prioridade, adiantar uma regra exige alongar o padrao, isto e, mudar o que
ela casa para mudar quando ela roda.

No espelho cada regra e uma tupla de dois a cinco campos, e cada campo so
aparece quando tem algo a dizer:

```python
escopo = 'pt'                              # padrao do arquivo (opcional)

substituicoes = [
    ('rook', 'torre'),                     # sugestao, prioridade 0, escopo 'pt'
    ('== EndSquare ==', '', 'cleanup'),    # outro tipo
    ('torre', 'castle', 'suggestion', 1),  # com prioridade
    ('×', 'x', 'automatic', 0, '*'),       # excecao: vale para todo idioma
    ('@casa@-torre', 'torre de @casa@'),   # vale pelas 64 casas
]
```

Um `Substituicoes.txt` de uma versao anterior pode ser migrado ou importado:
campos ausentes assumem os padroes legados. O CSV tambem aceita `priority`
opcional. Na migracao V2, fase ou escopo desconhecidos interrompem a operacao
com erro; na previa de importacao, a linha e marcada como invalida.

### Identidade, migracao e concorrencia V2

A identidade canonica e `(original, substituicao, fase, escopo)`, com textos
normalizados nas pontas e comparacao sensivel a caixa. Prioridade e posicao
nao fazem parte dela. Regras iguais em fases ou escopos diferentes continuam
distintas. Cada entrada guarda `stable_id` (UUID imutavel) e `revision`;
`catalog_revision` identifica a versao global usada por operacoes em lote.
Salvar/excluir exige a revisao da entrada exibida; se outra janela a alterou,
a interface mostra conflito e permite recarregar ou cancelar. Nao ha
sobrescrita forcada. Entradas diferentes podem ser editadas independentemente.

Na primeira inicializacao, a migracao cria backups timestampados do texto e,
se existir, do banco legado, antes de publicar o V2. O texto legado valido
vence um cache divergente; fonte ausente/invalida ou falha de backup aborta a
migracao. Ordem, fase, prioridade e escopo sao preservados; duplicatas da
identidade completa conservam a primeira e aparecem no relatorio. Reabrir nao
troca IDs nem importa o texto novamente. `default_scope` fica nos metadados
do catalogo: preserva o `escopo` do arquivo migrado e orienta novas entradas
e exportacoes, mesmo se o espelho estiver indisponivel.

### Importacao e recuperacao do glossario

No editor, **Importar CSV** aceita CSV e texto e abre previa por linha: nova,
duplicada, conflitante ou invalida. A unica modalidade e `append`: apos
confirmacao, acrescenta somente novas identidades; as demais sao informadas
e nao gravadas. Conflito significa mesmo original/fase/escopo com substituicao
diferente. Se `catalog_revision` mudou desde a previa, nada e importado e a
previa precisa ser refeita. CSV nao substitui integralmente o catalogo.

**Backup** cria uma copia consistente SQLite V2 pela API de backup do
SQLite, incluindo IDs, revisoes e `default_scope`. **Restaurar backup** aceita
somente SQLite V2 com schema e integridade validados para substituicao integral;
exige a revisao global atual e cria backup de seguranca antes da troca.
Restaurar invalida snapshots anteriores, recarrega as janelas do glossario e
descarta seus rascunhos apos confirmacao. Escolher `.txt`/CSV nesse fluxo abre
importacao com previa. Backups pre-migracao servem para retorno manual a uma
versao antiga; nao sao backups SQLite V2 restauraveis por esse comando.

Se a transacao SQLite confirmou mas a exportacao falhou, a alteracao esta
salva: `mirror_pending=1` e um aviso registram o espelho pendente. Corrija a
permissao, bloqueio ou indisponibilidade do caminho e reabra o aplicativo;
a inicializacao e mutacoes posteriores tentam exportar o snapshot mais recente.
A API `GlossaryCatalog.retry_pending_mirror()` tambem permite nova tentativa.

Se o motivo for edicao externa de `Substituicoes.txt`, inclusive por versao
antiga, essa edicao e preservada e nao e importada automaticamente. Guarde uma
copia dela fora do caminho do espelho e, se quiser incorporar suas regras,
importe a copia com previa. Para retomar a exportacao no caminho original,
reponha ali a ultima copia do espelho sincronizado cujo hash o V2 reconhece;
depois reabra ou tente novamente. Se nao tiver essa copia, exporte o catalogo
para outro arquivo pela API `export_legacy(path=...)` e mantenha o aviso ate
reconciliar o espelho. Apagar o espelho divergente nao resolve o hash pendente.
Nunca apague o V2 para forcar uma reconstrucao a partir do texto.

**Deduplicar** usa identidade completa e revisao global em uma transacao.
**Manter esta** (barra de conflito) e **Excluir regras marcadas** (paleta,
`Ctrl+K`) apagam varias regras numa unica transacao, com backup criado antes da
confirmacao; se o catalogo mudou em outra janela, nada e excluido. **Excluir
duplicadas exibidas** nao aparece no V2: o indice unico da identidade completa
impede duplicatas exatas.

O `@casa@` no padrao vale pelas **64 casas do tabuleiro**: a linha acima e uma
no arquivo e 64 regras na aplicacao (`a1-torre`, ... `h8-torre`). As regras que
saem dela sao literais, exatamente as que voce escreveria a mao — nao ha
expressao regular envolvida. Quem manda e o padrao: sem `@casa@` nele, a regra
vale como esta. O editor de glossario mostra e edita a linha com o placeholder.

## Escopo de idioma

Uma regra que corrige portugues nao deve alcancar uma traducao para o italiano —
`('movimento', 'lance')` transformava `il movimento` em `il lance`. O **escopo**
resolve isso: ele nomeia o idioma de **destino** para o qual a regra vale
(`'pt'`), ou o par inteiro quando o erro e daquela traducao especifica
(`'en>pt'`).

Como o acervo inteiro costuma ter o mesmo escopo, ele e declarado **uma vez** no
alto do arquivo (`escopo = 'pt'`), e o quinto campo de cada regra existe apenas
para discordar: `'*'` quando a excecao e valer para todo idioma, um codigo
quando e outro. Um `Substituicoes.txt` sem a declaracao continua valendo como
sempre — sem escopo, toda regra vale para todo par.

O escopo aparece no editor de glossario, no campo `Idioma:`, e no rotulo de cada
regra que o declara. No CSV e a coluna `lang`, opcional na leitura.

## Dicionario-semente

O programa **vem com** terminologia enxadristica propria, em
`tradutor_pgn/Substituicoes-semente.txt`: 232 regras cobrindo 41 termos do
nucleo (pecas, xeque, mate, roque, cravada, garfo, coluna, fileira, fases,
estrutura de peoes) para os sete idiomas de destino.

Todas vao de **ingles para o destino**, porque essa e a direcao que nao pode
causar dano: um padrao em ingles nao casa texto portugues ou italiano. Elas
cobrem o caso mais comum de todos — o tradutor automatico simplesmente nao
traduziu o termo. E todas sao `suggestion`, oferecidas no editor e aplicadas a
pedido.

**O seu glossario sempre vence.** Uma regra sua com o mesmo texto encontrado, no
mesmo escopo (ou sem escopo nenhum), descarta a regra correspondente da semente.
Os dois arquivos tambem nao se misturam no disco: o seu fica ao lado do
executavel, a semente fica dentro do pacote do programa e e substituida quando
ele e atualizado — nunca o contrario.

Quando duas regras disputam o mesmo padrao, o editor diz qual delas o programa
aplica e oferece duas saidas: **Priorizar esta**, que a poe na frente sem apagar
nada, e **Manter esta**, que remove as concorrentes do arquivo.

## O editor como ferramenta de trabalho

O que o revisor ganhou para aguentar um livro inteiro:

- **lado a lado opcional** — um botao troca entre original acima da traducao e os
  dois em colunas, sem perder o que esta sendo digitado. A orientacao e a proporcao
  ficam lembradas, cada uma com a sua posicao de divisor;
- **`Ctrl+F` busca no texto aberto** e `Ctrl+L` na lista. Era o contrario, e o gesto
  universal caia no campo que troca a pagina — perdendo o lugar em que se estava;
- **`Alt+Backspace` volta** de onde a busca levou, com os filtros que estavam
  ativos e nao so a linha. E o que permite usar a busca como concordancia ("como
  traduzi *outpost* ate aqui?") e voltar ao trabalho;
- **a linha da lista diz o status, o aviso QA e o idioma de origem**, sem precisar
  abri-la;
- **"Rejeitada" e "Em dúvida", com nota do revisor** — "voltar aqui com o autor" nao
  cabia em pendente/verificada. Os dois sao filtros da lista, e verificar a linha
  limpa o status;
- **selecao em lote**: marcar a pagina, marcar TUDO o que o filtro mostra (ou
  linhas de paginas diferentes), verificar so o que esta marcado ou exportar so
  isso. A confirmacao diz quantas das marcadas estao fora dos filtros atuais;
- **previa com diff pintado** em "Aplicar todas": as faixas trocadas aparecem
  destacadas nos dois lados, com a contagem de trechos alterados. O historico da
  linha usa a mesma pintura, e diz em quantos trechos cada versao mexeu;
- **`Alt+1` a `Alt+9` aplicam a sugestao daquele numero** — o numero esta no
  proprio botao da sugestao, ate a nona. Clicar numa sugestao agora tambem
  **realca no texto o trecho que ela vai trocar**, que ate aqui so o "Aplicar
  todas" mostrava;
- **`Ctrl+M` marca a linha aberta para o lote**, sem tirar a mao do teclado; a
  caixa da lista acompanha;
- **`F1` (ou o "?" do rodape) lista os atalhos e os gestos de mouse.** Sao 22
  atalhos (30 teclas) e tres gestos, e nenhum deles aparece no rotulo de um
  botao: `Ctrl+Shift+Enter` verifica e ja vai para a proxima,
  `Ctrl+PageUp/PageDown` viram pagina, `Ctrl+roda` e `Ctrl+±` mudam o tamanho
  da fonte, duplo clique numa sugestao a aplica, e o rodape "Lido em:" abre a
  lista de todas as posicoes em que aquele comentario aparece.

## Da traducao para a revisao, sem procurar nada

Durante a execucao, o texto sob a barra de progresso diz onde ela esta:
`Arquivo 2/5 · Lote 37/125 · 2.410/6.500 · ~3 min`. A estimativa e uma regra de
tres sobre o que ja passou — o `~` esta la por isso.

Terminada, dois botoes na fileira dos controles: **"Revisar pendentes"** abre o editor
ja no arquivo que acabou de ser traduzido, no filtro "Pendentes" e no idioma
daquela execucao (e nao no que o radio marca agora); **"Abrir pasta"** abre a
pasta do PGN gerado. Com varios arquivos, o editor abre no primeiro — os outros
estao no seletor "Arquivo".

## Contagem de palavras, estatisticas e TMX

**"Estatísticas do BD" passou a abrir numa janela propria**, copiavel e salvavel em
`.txt`, calculada em segundo plano com barra de progresso e cancelamento. Ela traz a
**contagem de palavras** — a metrica com que tradutor orca e cobra — do acervo
inteiro e por par de idiomas, separando original de traducao e verificada de
pendente, alem do progresso por obra e da atividade de revisao por dia.

**"Exportar TMX"** escreve o acervo como memoria de traducao TMX 1.4, que abre em
OmegaT, Trados e memoQ. Linhas sem traducao ficam fora (uma memoria com o destino
vazio nao serve para concordancia) e o `id` do banco vai como `tuid`. O CSV de
traducoes tambem passou a levar o `id` na primeira coluna, mais o status de revisao
e a nota.

## Requebra em 80 colunas (opcional)

O padrao PGN tem um *export format* de 80 colunas, que e o que editora espera
receber. Ligue em **Configurações** (botao na grade de Ferramentas), campo
"Requebra dos comentarios"; zero, o padrao, mantem cada comentario em linha
unica como sempre. A mesma tela tem o UTF-8 com BOM, o tema (Sistema, Claro,
Escuro) e mostra a pasta de dados. Tudo continua gravado no
`pgn_tradutor_pro_settings.json`, mas nao e mais preciso edita-lo a mao. A requebra muda **so o espaco em branco** — as palavras saem
identicas, as anotacoes `[%...]` nunca sao partidas e o fim de linha do arquivo e
respeitado.

## Atalhos que andam

`Ctrl+Shift+R` rejeita a linha aberta e vai para a proxima; `Ctrl+Shift+D` a
poe em duvida e vai para a proxima. Os botoes "Rejeitar"/"Em dúvida" continuam
parados na linha. Os controles curtos da barra (`▤/▥`, `A-`, `A+`, `B`, `Aa`,
`?`) mostram uma dica ao passar o mouse. No editor de glossario, com o filtro
"Duplicadas", um botao vermelho exclui as copias a mais das entradas exibidas
(a primeira de cada par fica), com backup antes de perguntar; `Ctrl+roda` e
`Ctrl+±` mudam a letra dos dois textos, como no editor de traducoes.

## Traducoes semelhantes

Sob o quadro do tabuleiro, "Semelhantes · N" lista ate cinco linhas do mesmo
par cujo original mais se parece com o aberto, com a traducao delas: um clique
mostra de onde veio, o duplo clique a poe na linha aberta (Ctrl+Z desfaz). E o
que substitui a "memoria de traducao" que a medicao derrubou — a maioria das
frases parecidas de um livro difere so por nome, casa ou pontuacao, e o
vizinho ja revisado e o melhor ponto de partida. Precisa do FTS5 do SQLite
(o do Python tem).

## O tabuleiro do editor (opcional)

O editor mostra a posicao em que o comentario aberto aparece: uma linha
"Posicao · Brancas jogam" sob os botoes de sugestoes, que abre num quadro de
8 x 8 ao clicar (a escolha fica lembrada). A posicao e calculada ao traduzir,
na vez de cada arquivo, e gravada com as ocorrencias — entao so as linhas
traduzidas a partir desta versao a tem.

Precisa do pacote `python-chess`, que e **opcional e nao vem no executavel**:
ele e GPL, e o programa nao muda de licenca por um quadro. Rodando do fonte:

```bash
python -m pip install chess
```

(ou `uv sync --extra tabuleiro`). Sem o pacote nada quebra: o log avisa uma
vez por execucao e a opcao "Tabuleiro" em Configuracoes cala o aviso.

## Revisar um livro na ordem em que ele se le

O banco guarda uma traducao por (comentario, origem, destino) — o mesmo
comentario em doze livros e uma linha, uma traducao e uma revisao. Ao lado dela, a
tabela `occurrences` guarda **onde cada comentario foi lido**: arquivo, partida,
indice e numero do lance, gravados pelo worker durante a traducao.

Com isso o editor ganhou um seletor **Arquivo**. Escolher uma obra filtra a lista
e a poe na ordem do livro, cada comentario aparecendo uma vez (um livro repete
"Diagram" dezenas de vezes); "Todos os arquivos" volta a ordem de insercao no
cache, que e a de sempre. O rodape do original diz de onde ele veio — e, quando a
traducao serve a varias posicoes, quantas sao: editar ali muda todas.

"Estatisticas do BD" passou a mostrar **progresso por obra**: posicoes,
comentarios distintos, verificadas com porcentagem, pendentes e avisos QA por
arquivo.

Sob o seletor ha duas ferramentas que falam da obra escolhida. **Trocas
repetidas** lista o que a revisao mais trocou nas linhas daquele arquivo e
oferece criar a regra automatica (ver "Glossario"). **Descartar nao revisadas**
apaga as traducoes daquele arquivo que ninguem tocou — nao verificadas, sem
status, sem nota, sem historico e sem uso em outro arquivo — para o livro poder
ser traduzido de novo, por outro motor ou depois de uma correcao no glossario.
Como "Zerar Traducoes", faz o backup antes de perguntar e exige a palavra
digitada; o dialogo diz quantas linhas vao e onde esta o backup.

Na janela principal, ao lado de "Revisar pendentes", **Reverter execucao**
faz o mesmo para a ULTIMA execucao inteira, em todos os arquivos dela: apaga
o que ela inseriu e ninguem tocou, e poupa o que outro arquivo tambem usa. E
o jeito de experimentar um motor ou um glossario num livro e voltar atras num
clique. Cada execucao fica registrada no banco (data, desfecho, par, arquivos,
quantas linhas inseriu, quantas falharam); as ultimas 30 aparecem em
"Estatisticas do BD". So as execucoes feitas a partir desta versao sao
reversiveis — as traducoes antigas nao sabem de que execucao vieram.

As traducoes gravadas antes desta versao nao tem procedencia — ela nao esta em
lugar nenhum do banco, e nada e inventado para elas. Elas aparecem em "Todos os
arquivos" e ganham a primeira ocorrencia quando o PGN delas for processado de
novo.

## O que o pipeline conserta na prosa

Depois das regras automaticas e antes de gravar, o programa repoe o que a
traducao automatica perde de forma mecanica e o original prova (ROADMAP 28.2
e 28.4). Quatro consertos, todos guiados pelo comentario original:

- o espaco entre o numero ou a reticencia e o lance (`10...d5` -> `10... d5`,
  `12h5` -> `12 h5`), so quando o original tem o mesmo lance com espaco;
- `cavalo-d5` -> `cavalo de d5`, so quando o original tem `d5-knight`, e so
  para o portugues;
- o espaco de largura zero (`U+200B`) que a API insere, quando o original nao
  tem nenhum;
- o fragmento que termina em `after` sai em "depois de", e nao em "depois" —
  nunca quando a traducao ja termina em "depois de" ou "apos", e respeitando
  o `after` adverbial ("immediately after").

Medido no banco de desenvolvimento, sao 731 linhas de 6.500 na saida da
maquina. O resumo da execucao conta os consertos. E o par de nomes de uma
citacao de partida (`G. Sax-G. Mohr, Maribor 2000`) atravessa a API mascarado,
como as anotacoes `[%...]`: a maquina traduzia o nome em 19 de 821 citacoes
("E. Can" -> "E. Pode"). A sede continua sendo traduzida. Um sentinela de nome
que a maquina engula custa uma segunda requisicao sem a mascara, e o resumo
conta quantas foram (ROADMAP 28.3). **"Consertar Prosa"**, em
Ferramentas, aplica os mesmos consertos as traducoes **pendentes** ja gravadas
do par selecionado — com backup, previa e historico; uma traducao verificada
nunca e tocada por ele.

## Avisos de qualidade

O editor de traducoes marca linhas suspeitas e o filtro **Avisos QA** as isola.
Cinco avisos sao genericos de traducao (vazia, igual ao original, chaves perdidas,
curta demais, longa demais) e os demais sabem que o texto e xadrez:

- **lance perdido ou inventado** — os lances do original e da traducao sao
  comparados pela parte que nao muda de idioma (`f1`, `xe4+`), entao `Nf3` -> `Cf3`
  passa limpo e um lance que sumiu aparece;
- **anotacao `[%...]` rompida**, **NAG `$n`** e **simbolo de avaliacao** ausentes
  ou alterados;
- **`U+FFFD`** no texto (bytes perdidos na leitura) e **`|||`** vazado de um lote;
- **traducao quase identica** ao original;
- **terminologia suspeita**, pelo `Termos-suspeitos.txt`: "check" no original com
  "cheque" na traducao, "file" com "arquivo", "square" com "quadrado" — 57
  entradas, cada uma com o numero medido no proprio arquivo;
- **tres avisos de prosa** para o portugues (ROADMAP 28.2): o fragmento
  terminado em `after` que saiu "depois" sem "de", "Brancas"/"Pretas" com
  maiuscula no meio da frase, e "as brancas sao melhores" (a convencao e
  "estao"). Medido nas 6.500 traducoes do banco de desenvolvimento, a versao 2
  das heuristicas marca 1.254 linhas da saida da maquina, com 96% de precisao
  contra o que o revisor humano de fato editou.

**"Avisos QA" lista so as pendentes.** O aviso e sobre o texto e nao sabe quem
o revisou; sem esse recorte, cada versao nova das heuristicas devolveria a fila
as linhas ja aprovadas. As verificadas com aviso continuam alcancaveis pelo
filtro "Verificadas" com "Proximo aviso QA", e "Exportar QA" leva todas.

O aviso e **cache**: fica materializado numa coluna para que contar e paginar por
"com aviso" seja uma consulta indexada. As heuristicas tem versao, e quando ela
muda o programa reavalia o banco na abertura, com barra de progresso e
cancelamento (~25 s em 200 mil traducoes, uma vez). O botao **Reavaliar QA** faz o
mesmo na hora — para quem cancelou, ou para quem editou o `Termos-suspeitos.txt` a
mao.

## Traduzir com um modelo de linguagem (Claude, ChatGPT, DeepSeek)

O motor de sempre e o Google, sem chave e sem custo. Desde o ROADMAP 28.7 da
para traduzir com um modelo de linguagem, que sabe xadrez e recebe o seu
glossario e o lance anterior e o seguinte de cada comentario antes de
traduzir: no piloto de 200 comentarios, o Claude deixou 1
aviso de qualidade contra 30 do Google, sem perder um lance nem uma anotacao.
Custa dinheiro — da ordem de US$ 25 por livro de 7.500 comentarios com o
`claude-opus-5` — e por isso nunca e ligado sozinho.

1. Em **Configurações**, secao "Modelos de linguagem", cole a chave de API do
   provedor (Claude/Anthropic, ChatGPT/OpenAI ou DeepSeek) e, se quiser, troque
   o nome do modelo pelo que o console do provedor oferece. A chave vai para
   `chaves-api.json` na pasta de dados, cifrada com o DPAPI do Windows (so esta
   conta, nesta maquina); nunca aparece inteira em tela ou log. Uma variavel
   de ambiente (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`) tem
   precedencia sobre o arquivo. **Testar chaves e modelos** confere, com uma
   requisicao gratuita, se a chave e o nome do modelo valem — antes de gastar
   uma execucao para descobrir.
2. Para o Claude e preciso o SDK: `uv sync --extra llm`. ChatGPT e DeepSeek
   nao precisam de nada.
3. **Iniciar traducao** e **Reprocessar falhas** perguntam qual motor usar.
   Estao disponiveis Google direto, Google via `deep-translator` e os modelos
   com chave configurada; a escolha anterior fica pre-selecionada. Os dois
   modos Google usam lotes, intervalos adaptativos e interrupcao apos falhas.
   Limites de requisicao ainda podem ocorrer e nao ha garantia contra bloqueios.
4. Com um modelo, o programa carrega o cache, conta o que vai mesmo para a
   API e mostra a **estimativa** — comentarios, tokens e dolares, pela tabela
   de precos datada de `tradutor_pgn/llm_costs.py` — antes da primeira
   requisicao; "Não" nao envia nada. Um modelo fora da tabela mostra so os
   tokens. No fim, o log diz "estimado -> real".

Tudo o mais e igual: o lote, a mascara das anotacoes, o glossario, a
correcao de lances, o aviso de qualidade e o **Reverter execução** — que e a
rede de seguranca para experimentar um motor novo e jogar fora o que ele
deixou. Uma diferenca a mais, a favor: um lance que o modelo REESCREVA em
vez de traduzir (`Nf3` que volta `Cf6`) e reenviado sozinho uma vez e, se
insistir, recusado — o comentario fica no idioma original, contado como
falha, em vez de gravado com cara de certo. A execucao fica registrada com
`provedor:modelo`, e o fim do log diz quantas requisicoes e tokens o modelo
gastou.

## Piloto do modelo de linguagem

O piloto e o que mede se um modelo vale, antes de gastar um livro nele
(ROADMAP 28.7). E um script fora do programa,
`ferramentas/piloto_llm.py`, que roda da raiz do projeto e escreve tudo em
`piloto/` (fora do repositorio — a amostra e texto do livro):

```bash
python ferramentas/piloto_llm.py amostrar
```

sorteia 200 comentarios do banco de dev (100 fragmentos terminados em
preposicao, 50 longos, 50 com citacao de partida), de preferencia entre os que
um humano ja julgou. Depois, com `pip install anthropic` e `ANTHROPIC_API_KEY`
no ambiente:

```bash
python ferramentas/piloto_llm.py traduzir --modelo claude-opus-5
```

```bash
python ferramentas/piloto_llm.py avaliar
```

```bash
python ferramentas/piloto_llm.py folha --modelo claude-opus-5
```

`avaliar` compara Google e modelo pelos detectores de qualidade, pelas ancoras
de lance e pelo texto que o revisor deixou; `folha` gera a planilha de leitura
cega (A e B sorteados, sem dizer quem e quem) e `apurar` le a planilha
preenchida e diz a taxa de "aceito sem editar" de cada motor. A barra e 80 %.

## Arquivos principais

- `PGN_Tradutor_Pro.py`: ponto de entrada da aplicacao.
- `SPEC.md`: especificacao do comportamento e das garantias do sistema.
- `tradutor_pgn/`: pacote Python com os modulos da aplicacao.
- `tradutor_pgn/app.py`: classe principal e estado da aplicacao.
- `tradutor_pgn/app_actions.py`: acoes da interface, controle da traducao e atalhos para ferramentas.
- `tradutor_pgn/app_log.py`: o log pelo `logging` — a porta `log_message`, o nivel pelo prefixo, a fila do widget, o arquivo da execucao e os avisos das bibliotecas.
- `tradutor_pgn/app_config.py`: constantes compartilhadas do projeto.
- `tradutor_pgn/background_task.py`: executa operacoes longas fora da thread da interface, com progresso e cancelamento.
- `tradutor_pgn/backup_retention.py`: politica de retencao de `backups/` e `logs/`, com a decisao separada da remocao.
- `tradutor_pgn/chess_notation.py`: letras das pecas por idioma, correcao dos lances da traducao contra o comentario original e as ancoras que o aviso de qualidade e o portao dos modelos (T6) comparam.
- `tradutor_pgn/llm_costs.py`: a estimativa de custo de uma execucao com modelo (calibrada no piloto), a tabela de precos datada e o custo real ao fim.
- `tradutor_pgn/chess_terms.py`: leitura da lista de termos cuja traducao errada da para reconhecer pelo texto, escopada por idioma.
- `tradutor_pgn/confirm_dialog.py`: confirmacao que exige digitar `delete`, usada pelas duas ferramentas que apagam trabalho do usuario.
- `tradutor_pgn/database.py`: inicializacao, conexao e cache do SQLite, indexado pelo par de idiomas (origem, destino).
- `tradutor_pgn/db_tools.py`: a orquestracao das ferramentas de banco (dialogos, confirmacao, progresso em segundo plano): regras automaticas, correcao dos lances e da prosa do banco ja gravado, zerar, descartar, reverter execucao. As partes puras moram ao lado e ele as re-exporta: `db_backup.py` (copia e restauracao pela API de backup do SQLite), `db_export.py` (CSV e TMX, leitura e gravacao) e `db_stats.py` (estatisticas e o relatorio).
- `tradutor_pgn/edit_window.py`: janela de revisao e edicao de traducoes, com filtro por par de idiomas e por arquivo de origem (que traz a obra em ordem de leitura).
- `tradutor_pgn/editor_common.py`: logica pura compartilhada pelas duas janelas de edicao (geometria, paginacao, preview).
- `tradutor_pgn/editor_text.py`: busca, substituicao e diff por palavra do texto no editor.
- `tradutor_pgn/settings_window.py`: a tela de Configuracoes (gravacao, aparencia, tabuleiro, modelos de linguagem, pasta de dados).
- `tradutor_pgn/stats_window.py`: janela copiavel das estatisticas do banco.
- `tradutor_pgn/word_count.py`: a definicao de "palavra" do programa, num lugar so.
- `tradutor_pgn/editor_widgets.py`: pecas de interface compartilhadas pelas duas janelas (mensagens, linhas da lista, divisor, gravacao das configuracoes).
- `tradutor_pgn/failed_runs.py`: registro dos arquivos que ficaram devendo, para reprocessar so eles.
- `tradutor_pgn/glossario.py`: leitura e aplicacao do glossario.
- `tradutor_pgn/glossary_editor.py`: janela dedicada para manter o glossario persistente.
- `tradutor_pgn/history_window.py`: subjanela com o historico de alteracoes de uma traducao.
- `tradutor_pgn/llm_prompt.py`: o prompt, o lote JSON numerado e a validacao por id dos modelos de linguagem — o mesmo texto do piloto e do programa.
- `tradutor_pgn/llm_providers.py`: os tres provedores de modelo (Claude pelo SDK da Anthropic; ChatGPT e DeepSeek pelo `chat/completions`) na costura de lote do worker.
- `tradutor_pgn/api_keys.py`: as chaves de API, num arquivo proprio cifrado com o DPAPI, com a mascara `****wxyz` que log e tela mostram.
- `tradutor_pgn/provider_dialog.py`: o dialogo "Motor de tradução" do Iniciar tradução.
- `tradutor_pgn/main_window.py`: montagem da janela principal.
- `tradutor_pgn/pgn_spellcheck.py`: normalizacao opcional de metadados PGN com `spelling.ssp`.
- `tradutor_pgn/prose_spellcheck.py`: corretor ortografico da PROSA traduzida, com o filtro que separa erro de digitacao de notacao, nome proprio e terminologia do glossario.
- `tradutor_pgn/pgn_utils.py`: leitura, escrita, encoding e manipulacao de arquivos PGN.
- `ferramentas/piloto_llm.py`: o piloto do modelo de linguagem (ROADMAP 28.7, passo 0) — amostra estratificada, traducao em lotes JSON pela API da Anthropic (com o prompt de `llm_prompt`), avaliacao automatica e folha de leitura cega.
- `tradutor_pgn/repeated_edits.py`: o ranking puro das trocas `antes -> depois` que a revisao mais fez num arquivo, e se ja ha regra do glossario para cada uma.
- `tradutor_pgn/repeated_edits_window.py`: a subjanela "Trocas repetidas nesta obra" do editor, que cria a regra automatica e a aplica as pendentes do arquivo.
- `tradutor_pgn/review_quality.py`: avisos de qualidade das traducoes, genericos e de xadrez (lance perdido, anotacao rompida, NAG, terminologia), com a versao das heuristicas que decide quando reavaliar o banco.
- `tradutor_pgn/settings.py`: preferencias da interface e rascunhos de edicao.
- `tradutor_pgn/translation_api.py`: chamadas de traducao e divisao de comentarios longos.
- `tradutor_pgn/translation_worker.py`: orquestracao do processamento em segundo plano.
- `tradutor_pgn/window_utils.py`: utilitarios de janela.
- `tests/`: suite automatizada, por dominio (`test_banco.py`, `test_worker.py`, `test_glossario.py`, ...); `tests/helpers.py` traz os dubles e o sandbox por modulo dos testes sem janela, e `tests/gui_harness.py` o sandbox de caminhos e o silenciamento de dialogos dos testes de janela.
- `.claude/skills/run-tradutor-pgn/`: ferramenta para abrir e dirigir o app sem interacao manual (inclusive o worker de traducao, sem abrir janela) e capturar telas.
- `dicionarios/`: dicionarios hunspell do idioma de destino, para o corretor de prosa. So `pt_BR` por enquanto, e a janela diz isso nos outros idiomas.
- `glossario-v2.db`: catalogo autoritativo do glossario, com IDs estaveis, revisoes e metadados; dado de usuario, nao versionado.
- `Substituicoes.txt`: espelho legivel do catalogo e formato explicito de importacao (original, substituicao, tipo, prioridade e escopo).
- `tradutor_pgn/Substituicoes-semente.txt`: a terminologia que vem com o programa, escopada por idioma de destino. Nunca sobrepoe o `Substituicoes.txt`.
- `tradutor_pgn/Termos-suspeitos.txt`: os pares "termo no original / forma errada na traducao" que geram aviso de qualidade. Vem com o programa, medido no banco de desenvolvimento, e nao corrige nada — leva o revisor ate a linha.
- `glossario.db`: indice SQLite legado, conservado para compatibilidade e backup pre-migracao; o V2 nao o usa como autoridade.
- `traducoes.db`: cache local de traducoes, uma linha por (comentario, idioma de origem, idioma de destino). Ao lado dela, a tabela `occurrences` guarda onde cada comentario foi lido — arquivo, partida, indice e numero do lance —, que e o que da ordem de leitura da obra ao editor e progresso por livro as estatisticas. As traducoes gravadas antes desta versao nao tem essa procedencia e a ganham ao reprocessar o PGN.
- `backups/`, `logs/`: gerados em tempo de execucao, nao versionados.

### LibreTranslate

Em Configurações, **Testar conexão e idiomas** consulta a disponibilidade
da instância e do par selecionado sem enviar comentários nem a chave. O teste
não valida a chave e não garante que uma tradução posterior funcionará.


O LibreTranslate é uma opção independente dos motores Google. Instale e execute
uma instância separadamente, com os modelos dos idiomas de origem e destino.
Em **Configurações → LibreTranslate**, informe o endereço da instância (por
padrão `http://127.0.0.1:5000`) e, se necessário, a chave de API. Salve e
escolha **LibreTranslate** ao iniciar a tradução. A variável de ambiente
`LIBRETRANSLATE_API_KEY` também é aceita e tem precedência sobre a chave salva.

O programa não instala nem inicia o servidor ou seus modelos. Uma instância
local mantém as requisições na própria máquina; ao configurar um servidor
remoto, os comentários são enviados a esse servidor. Servidores hospedados
podem exigir chave e cobrar pelo uso; confira as condições do seu provedor.
A configuração e instalação do servidor são explicadas na
[documentação oficial do LibreTranslate](https://docs.libretranslate.com/).
