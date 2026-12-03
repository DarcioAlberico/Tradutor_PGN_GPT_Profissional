# Avaliação humana pareada

Esta ferramenta local prepara uma leitura cega de duas traduções para cada
original. Ela não escolhe a amostra, não envia textos a nenhum serviço e não
decide se uma tradução é aceitável. A revisão deve ser feita por uma pessoa.

Crie um arquivo UTF-8 `amostras.json` com uma lista como esta:

```json
[
  {
    "original": "White has an advantage.",
    "a": "As brancas têm vantagem.",
    "b": "As brancas estão em vantagem.",
    "estratos": {"idioma": "en-pt", "comprimento": "curto", "forma": "frase"}
  }
]
```

`a` e `b` devem representar os mesmos motores em todas as amostras. Os
estratos são rótulos textuais definidos por quem prepara o estudo; por
exemplo, idioma, comprimento, fragmento, citação, notação ou glossário. A
ferramenta não determina nem verifica essas classificações.

Antes do sorteio, `uv run python -m tradutor_pgn.human_evaluation inspecionar amostras.json`
mostra o total, as contagens de cada valor de estrato e quantas amostras não
informam cada estrato. Mostra também o número de originais distintos e de
amostras cujo original se repete, comparando os textos exatamente, sem alterar
ou excluir exemplos. O relatório inclui os rótulos, mas não os textos das
traduções ou originais; trate também os rótulos como sensíveis se necessário.

Para sortear a mesma quantidade de exemplos por valor de um estrato já
informado, acrescente `--estrato forma --por-estrato 10 --semente 42` ao
comando de preparação abaixo. Sem semente, o sorteio usa aleatoriedade do
sistema. Todos os exemplos precisam ter o estrato e cada grupo precisa ter
ao menos a quantidade pedida; caso contrário, nenhum arquivo é criado.
A opção pode ser repetida, por exemplo `--estrato idioma --estrato forma`,
para sortear a cota em cada combinação observada. O comando `inspecionar`
também aceita `--estrato idioma --estrato forma` e mostra as combinações
observadas e quantas combinações possíveis entre os valores informados não
aparecem. Ele exige que todas as amostras tenham os estratos solicitados;
combinações ausentes não são criadas no sorteio.
A semente reproduz a seleção para a mesma lista e ordem, não os identificadores
ou a ordem das fichas cegas. Estratos equilibrados não representam a população
automaticamente: o relatório global não aplica pesos. A escolha do corpus,
dos estratos e da quantidade continua sendo responsabilidade do estudo.
A chave registra os nomes dos estratos, a cota, a semente (ou `null`) e os
totais do corpus e da seleção; esses dados não aparecem nas fichas cegas.
Quando essa informação está na chave, o relatório destaca que a taxa global
não é ponderada e pode não representar a população.

```powershell
uv run python -m tradutor_pgn.human_evaluation preparar amostras.json fichas.json chave.json
```

Os arquivos de saída não podem existir. Entregue **apenas `fichas.json`** ao
revisor e guarde a chave e os dados originais separadamente. As fichas contêm
os textos completos e, portanto, devem ser compartilhadas apenas com quem tem
autorização para lê-los. Os identificadores não mostram o motor, mas o próprio
conteúdo pode permitir que o revisor o reconheça. A chave contém identificadores,
estratos e hashes dos textos, e também deve ser tratada como dado sensível.

Em cada ficha, altere somente `"aceita": null` para `true` se a tradução for
aceitável **sem edição**, ou `false` caso contrário. Deixe `null` para uma
ficha ainda não avaliada. Não altere os textos ou identificadores. Depois:

Durante a leitura, o revisor pode executar
`uv run python -m tradutor_pgn.human_evaluation progresso fichas.json` para
contar fichas avaliadas e pendentes sem acesso à chave. Esse comando verifica
identificadores duplicados e tipos das decisões, mas não autentica os textos;
a conferência dos hashes ocorre no relatório com a chave.

```powershell
uv run python -m tradutor_pgn.human_evaluation relatorio fichas.json chave.json
```

O relatório apresenta pares completos e pendentes, aceitas e taxa por motor,
intervalos de Wilson de 95%, quantos pares só A ou só B tiveram aceitação e a
diferença entre as taxas. Os valores são calculados para os mesmos pares
completos, no conjunto total e por cada valor de estrato. Julgamentos parciais
não contam como rejeição e só entram nas taxas quando o par está completo.
O relatório também informa quantos pares completos foram aceitos ou rejeitados
em ambos os motores e quantas fichas já foram avaliadas ou estão pendentes;
essas contagens de fichas incluem decisões em pares incompletos.
Intervalos de Wilson são marginais. Para a diferença pareada, o relatório
inclui um intervalo conservador de 95% baseado na desigualdade de Hoeffding,
limitado a [-1, 1]; ele pode ser largo, principalmente em amostras pequenas.
Não é apresentado teste de significância. Os intervalos pressupõem observações
independentes e uma amostra representativa. Excluir pares incompletos pode
enviesar as taxas se a ausência de decisões não for aleatória.

A ferramenta verifica identificadores, associação ao experimento e hashes do
original e da tradução antes de analisar as decisões; não autentica os arquivos
contra alteração intencional de ambos. Os intervalos não compensam amostra
enviesada, comentários repetidos dependentes, discordância entre revisores ou
estratos pequenos. Planeje a amostragem e o protocolo de revisão antes de
interpretar os resultados.
