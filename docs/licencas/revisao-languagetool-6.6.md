# Revisão de licenças — LanguageTool 6.6 no PGN Tradutor Pro

> **Aprovado em 2026-12-05 por Darcio Alberico.** A decisão de cada um dos 288 componentes — licença
> (expressão SPDX), código-fonte correspondente (link https e SHA-256) e avisos — está em
> `recursos/languagetool-release-approval.json`, e a evidência principal em
> `LICENSES/LanguageTool-6.6-evidence.json`. A licença provável das bibliotecas sem declaração, que esta
> lista trazia de memória, foi substituída pela do `.pom` no Maven Central (com a cadeia de pais) ou pelo
> texto oficial da licença na tag da versão. As tabelas abaixo são o levantamento que serviu de base.

Gerado em 2026-12-03 a partir de `build/vendor/license-audit.json` (o mesmo inventário que bloqueia a entrega). Serve para você decidir o que pode ir no executável distribuído e preencher `recursos/languagetool-release-approval.json`. **Nada aqui é a decisão**: a coluna *Licença provável* das bibliotecas sem declaração vem de memória e precisa ser conferida no projeto de origem.

## Resumo

| O quê | Quantos | Situação |
|---|---|---|
| Permissivas (Apache, MIT, BSD, EDL) | 69 | |
| Copyleft fraco ou licença a conferir | 23 | |
| Sem licença declarada no .jar (conferir na fonte) | 34 | |
| Dicionários (arquivos de dados dentro dos .jar) | 18 | por idioma, seção 6 |
| Binários nativos (.dll dentro dos .jar) | 37 | seção 7 |
| Avisos legais do Java (runtime/legal) | 92 | seção 8 |

## O que pesa na decisão

1. **Só o português vai no pacote** (feito em 2026-12-03). Saíram os outros 26 idiomas, com as três GPL e as Creative Commons dos dicionários: o LanguageTool caiu de 386 para 138 MB, e o executável de 522 para 269 MB. Espanhol, catalão e inglês continuam registrados, sem os dicionários de espanhol e catalão, porque o servidor os exige ao iniciar; o dicionário de inglês (`english-pos-dict`, LGPL-2.1) fica porque a desambiguação do português o lê.
2. **As bibliotecas de teste saíram** (`junit`, `hamcrest-core`, `languagetool-core-tests`).
3. **LGPL-2.1 (o próprio LanguageTool, logback, jna):** pode redistribuir, desde que o texto da licença vá junto, os .jar continuem substituíveis (continuam: ficam soltos na pasta) e o código-fonte correspondente esteja disponível — basta indicar o link da versão exata (por exemplo, a tag v6.6 do LanguageTool no GitHub).
4. **Java (Eclipse Temurin 17):** GPL-2.0 com Classpath Exception. Pode redistribuir com os avisos de `runtime/legal` (já vão) e indicando onde está o código-fonte (Adoptium/OpenJDK).
5. **Apache-2.0, MIT, BSD:** pedem só que os avisos (`NOTICE`, `LICENSE`) acompanhem o pacote.
6. **A pendência geral da auditoria:** "disponibilidade do código-fonte correspondente e termos de redistribuição específicos dos dicionários" — os itens 1 e 3 acima respondem a ela.

## 1. Permissivas (Apache, MIT, BSD, EDL)

| Biblioteca | Coordenada Maven | Licença declarada | Licença provável (conferir) | Decisão |
|---|---|---|---|---|
| `aho-corasick-double-array-trie.jar` | com.hankcs:aho-corasick-double-array-trie:1.2.2 | Apache-2.0 |  | |
| `angus-activation.jar` | org.eclipse.angus:angus-activation:2.0.2 | EDL-1.0 (BSD-3) |  | |
| `bcrypt.jar` | at.favre.lib:bcrypt:0.10.2 | Apache-2.0 |  | |
| `bytes.jar` | at.favre.lib:bytes:1.5.0 | Apache-2.0 |  | |
| `caffeine.jar` | — | Apache-2.0 |  | |
| `checker-qual.jar` | — | MIT |  | |
| `commons-cli.jar` | commons-cli:commons-cli:1.9.0 | Apache-2.0 |  | |
| `commons-codec.jar` | commons-codec:commons-codec:1.17.1 | Apache-2.0 |  | |
| `commons-collections4.jar` | org.apache.commons:commons-collections4:4.4 | Apache-2.0 |  | |
| `commons-digester.jar` | commons-digester:commons-digester:2.1 | Apache-2.0 |  | |
| `commons-io.jar` | commons-io:commons-io:2.17.0 | Apache-2.0 |  | |
| `commons-lang3.jar` | org.apache.commons:commons-lang3:3.17.0 | Apache-2.0 |  | |
| `commons-logging.jar` | commons-logging:commons-logging:1.3.4 | Apache-2.0 |  | |
| `commons-pool2.jar` | org.apache.commons:commons-pool2:2.12.0 | Apache-2.0 |  | |
| `commons-text.jar` | org.apache.commons:commons-text:1.12.0 | Apache-2.0 |  | |
| `commons-validator.jar` | commons-validator:commons-validator:1.9.0 | Apache-2.0 |  | |
| `error_prone_annotations.jar` | com.google.errorprone:error_prone_annotations:2.28.0 | Apache-2.0 |  | |
| `failureaccess.jar` | com.google.guava:failureaccess:1.0.2 | Apache-2.0 |  | |
| `gson.jar` | com.google.code.gson:gson:2.11.0 | Apache-2.0 |  | |
| `guava.jar` | com.google.guava:guava:33.3.1-jre | Apache-2.0 |  | |
| `hanlp.jar` | com.hankcs:hanlp:portable-1.8.2 | Apache-2.0 |  | |
| `hppc.jar` | com.carrotsearch:hppc:0.8.2 | Apache-2.0 |  | |
| `hunspell.jar` | com.gitlab.dumonts:hunspell:2.1.2 | Apache-2.0 |  | |
| `istack-commons-runtime.jar` | com.sun.istack:istack-commons-runtime:4.1.2 | EDL-1.0 (BSD-3) |  | |
| `j2objc-annotations.jar` | com.google.j2objc:j2objc-annotations:3.0.0 | Apache-2.0 |  | |
| `jackson-annotations.jar` | com.fasterxml.jackson.core:jackson-annotations:2.18.0 | Apache-2.0 |  | |
| `jackson-core.jar` | com.fasterxml.jackson.core:jackson-core:2.18.0 | Apache-2.0 |  | |
| `jackson-databind.jar` | com.fasterxml.jackson.core:jackson-databind:2.18.0 | Apache-2.0 |  | |
| `jakarta.activation-api.jar` | jakarta.activation:jakarta.activation-api:2.1.3 | EDL-1.0 (BSD-3) |  | |
| `jakarta.activation.jar` | com.sun.activation:jakarta.activation:1.2.2 | EDL-1.0 (BSD-3) |  | |
| `jakarta.xml.bind-api.jar` | jakarta.xml.bind:jakarta.xml.bind-api:2.3.3 | EDL-1.0 (BSD-3) |  | |
| `java-diff-utils.jar` | io.github.java-diff-utils:java-diff-utils:4.12 | Apache-2.0 |  | |
| `jaxb-impl.jar` | com.sun.istack:istack-commons-runtime:3.0.11 | EDL-1.0 (BSD-3) |  | |
| `jaxb-runtime.jar` | org.glassfish.jaxb:jaxb-runtime:4.0.5 | EDL-1.0 (BSD-3) |  | |
| `jcl-over-slf4j.jar` | org.slf4j:jcl-over-slf4j:2.0.7 | Apache-2.0 |  | |
| `jspecify.jar` | — | Apache-2.0 |  | |
| `jsr305.jar` | com.google.code.findbugs:jsr305:3.0.2 | Apache-2.0 |  | |
| `jwordsplitter.jar` | de.danielnaber:jwordsplitter:4.7 | Apache-2.0 |  | |
| `language-detector.jar` | com.optimaize.languagedetector:language-detector:0.6 | Apache-2.0 |  | |
| `lettuce-core.jar` | io.lettuce:lettuce-core:6.5.4.RELEASE | MIT |  | |
| `morfologik-fsa-builders.jar` | — | BSD |  | |
| `morfologik-fsa.jar` | — | BSD |  | |
| `morfologik-speller.jar` | — | BSD |  | |
| `morfologik-stemming.jar` | — | BSD |  | |
| `netty-buffer.jar` | io.netty:netty-buffer:4.1.118.Final | Apache-2.0 |  | |
| `netty-codec.jar` | io.netty:netty-codec:4.1.118.Final | Apache-2.0 |  | |
| `netty-common.jar` | io.netty:netty-common:4.1.118.Final | Apache-2.0 |  | |
| `netty-handler.jar` | io.netty:netty-handler:4.1.118.Final | Apache-2.0 |  | |
| `netty-resolver.jar` | io.netty:netty-resolver:4.1.118.Final | Apache-2.0 |  | |
| `netty-transport-native-unix-common.jar` | io.netty:netty-transport-native-unix-common:4.1.118.Final | Apache-2.0 |  | |
| `netty-transport.jar` | io.netty:netty-transport:4.1.118.Final | Apache-2.0 |  | |
| `opennlp-chunk-models.jar` | edu.washington.cs.knowitall:opennlp-chunk-models:1.5 | Apache-2.0 |  | |
| `opennlp-postag-models.jar` | edu.washington.cs.knowitall:opennlp-postag-models:1.5 | Apache-2.0 |  | |
| `opennlp-tokenize-models.jar` | edu.washington.cs.knowitall:opennlp-tokenize-models:1.5 | Apache-2.0 |  | |
| `opennlp-tools.jar` | org.apache.opennlp:opennlp-tools:1.9.4 | Apache-2.0 |  | |
| `proto-google-common-protos.jar` | com.google.api.grpc:proto-google-common-protos:2.41.0 | Apache-2.0 |  | |
| `protobuf-java.jar` | — | BSD |  | |
| `segment.jar` | net.loomchild:segment:2.0.3 | MIT |  | |
| `simpleclient.jar` | io.prometheus:simpleclient:0.16.0 | Apache-2.0 |  | |
| `simpleclient_common.jar` | io.prometheus:simpleclient_common:0.10.0 | Apache-2.0 |  | |
| `simpleclient_guava.jar` | io.prometheus:simpleclient_guava:0.16.0 | Apache-2.0 |  | |
| `simpleclient_hotspot.jar` | io.prometheus:simpleclient_hotspot:0.16.0 | Apache-2.0 |  | |
| `simpleclient_httpserver.jar` | io.prometheus:simpleclient_httpserver:0.16.0 | Apache-2.0 |  | |
| `simpleclient_tracer_common.jar` | io.prometheus:simpleclient_tracer_common:0.16.0 | Apache-2.0 |  | |
| `simpleclient_tracer_otel.jar` | io.prometheus:simpleclient_tracer_otel:0.16.0 | Apache-2.0 |  | |
| `simpleclient_tracer_otel_agent.jar` | io.prometheus:simpleclient_tracer_otel_agent:0.16.0 | Apache-2.0 |  | |
| `slf4j-api.jar` | org.slf4j:slf4j-api:2.0.16 | MIT |  | |
| `vavr-match.jar` | io.vavr:vavr-match:0.10.2 | Apache-2.0 |  | |
| `vavr.jar` | io.vavr:vavr:0.10.2 | Apache-2.0 |  | |

## 2. Copyleft fraco ou licença a conferir

| Biblioteca | Coordenada Maven | Licença declarada | Licença provável (conferir) | Decisão |
|---|---|---|---|---|
| `english-pos-dict.jar` | org.languagetool:english-pos-dict:0.6 | LGPL-2.1 | usado pela desambiguação do português | |
| `HdrHistogram.jar` | org.hdrhistogram:HdrHistogram:2.1.12 | BSD + Creative Commons + outra: http://creativecommons.org/publicdomain/zero/1.0/ |  | |
| `indriya.jar` | tech.units:indriya:1.3 | BSD + outra: LICENSE |  | |
| `javax.activation-api.jar` | javax.activation:javax.activation-api:1.2.0 | outra: https://github.com/javaee/activation/blob/master/LICENSE.txt | CDDL-1.1 OU GPL-2.0 com Classpath Exception | |
| `javax.annotation-api.jar` | javax.annotation:javax.annotation-api:1.3.2 | GPL-2.0 com Classpath Exception + outra: https://github.com/javaee/javax.annotation/blob/master/LICEN |  | |
| `jaxb-api.jar` | javax.xml.bind:jaxb-api:2.3.1 | CDDL-1.0/1.1 |  | |
| `jaxb-core.jar` | com.sun.istack:istack-commons-runtime:3.0.5 | CDDL-1.0/1.1 |  | |
| `json.jar` | org.json:json:20240303 | Dominio publico + outra: https://github.com/stleary/JSON-java/blob/master/LICENSE |  | |
| `languagetool-commandline.jar` | org.languagetool:languagetool-commandline:6.6 | LGPL-2.1 |  | |
| `languagetool-core.jar` | org.languagetool:languagetool-core:6.6 | LGPL-2.1 |  | |
| `languagetool-gui-commons.jar` | org.languagetool:languagetool-gui-commons:6.6 | LGPL-2.1 |  | |
| `languagetool-server.jar` | org.languagetool:languagetool-server:6.6 | LGPL-2.1 |  | |
| `languagetool-tools.jar` | org.languagetool:languagetool-tools:6.6 | LGPL-2.1 |  | |
| `languagetool.jar` | org.languagetool:languagetool-standalone:6.6 | LGPL-2.1 |  | |
| `LatencyUtils.jar` | org.latencyutils:LatencyUtils:2.0.3 | Creative Commons |  | |
| `logback-classic.jar` | ch.qos.logback:logback-classic:1.5.8 | LGPL-2.1 + outra: http://www.eclipse.org/legal/epl-v10.html |  | |
| `logback-core.jar` | ch.qos.logback:logback-core:1.5.8 | LGPL-2.1 + outra: http://www.eclipse.org/legal/epl-v10.html |  | |
| `mariadb-java-client.jar` | org.mariadb.jdbc:mariadb-java-client:3.4.1 | LGPL-2.1 |  | |
| `mybatis.jar` | ognl:ognl:3.4.2 | Apache-2.0 + LGPL-2.1 + MPL + outra: Version 2.0" |  | |
| `openregex.jar` | edu.washington.cs.knowitall:openregex:1.1.1 | LGPL-2.1 |  | |
| `portuguese-pos-dict.jar` | org.languagetool:portuguese-pos-dict:1.2.0 | LGPL-2.1 |  | |
| `unit-api.jar` | javax.measure:unit-api:1.0 | BSD + outra: LICENSE.txt |  | |
| `uom-lib-common.jar` | tech.uom.lib:uom-lib-common:1.1 | outra: LICENSE.txt | BSD-3-Clause | |

## 3. Sem licença declarada no .jar (conferir na fonte)

| Biblioteca | Coordenada Maven | Licença declarada | Licença provável (conferir) | Decisão |
|---|---|---|---|---|
| `annotations.jar` | — | — | Apache-2.0 (JetBrains annotations) | |
| `ecs-logging-core.jar` | co.elastic.logging:ecs-logging-core:1.3.2 | — | Apache-2.0 (Elastic) | |
| `fastutil-core.jar` | — | — | Apache-2.0 | |
| `grpc-api.jar` | — | — | Apache-2.0 | |
| `grpc-context.jar` | — | — | Apache-2.0 | |
| `grpc-core.jar` | — | — | Apache-2.0 | |
| `grpc-netty-shaded.jar` | — | — | Apache-2.0 (+ avisos do Netty/BoringSSL nos nativos) | |
| `grpc-protobuf-lite.jar` | — | — | Apache-2.0 | |
| `grpc-protobuf.jar` | — | — | Apache-2.0 | |
| `grpc-stub.jar` | — | — | Apache-2.0 | |
| `grpc-util.jar` | — | — | Apache-2.0 | |
| `icu4j.jar` | com.ibm.icu:collate:75.1 | — | Unicode License (ICU) | |
| `jcommander.jar` | — | — | Apache-2.0 | |
| `jna-platform.jar` | — | — | LGPL-2.1 OU Apache-2.0 (dupla, à escolha) | |
| `jna.jar` | — | — | LGPL-2.1 OU Apache-2.0 (dupla, à escolha) | |
| `jsonic.jar` | — | — | Apache-2.0 | |
| `listenablefuture.jar` | com.google.guava:listenablefuture:9999.0-empty-to-avoid-conflict-with-guava | — | Apache-2.0 (Guava; jar vazio) | |
| `logback-ecs-encoder.jar` | co.elastic.logging:logback-ecs-encoder:1.3.2 | — | Apache-2.0 (Elastic) | |
| `lucene-backward-codecs.jar` | — | — | Apache-2.0 | |
| `lucene-core.jar` | — | — | Apache-2.0 | |
| `micrometer-core.jar` | — | — | Apache-2.0 | |
| `micrometer-registry-prometheus.jar` | — | — | Apache-2.0 | |
| `morfologik-tools.jar` | — | — | BSD-3-Clause | |
| `opentelemetry-api.jar` | — | — | Apache-2.0 | |
| `opentelemetry-context.jar` | — | — | Apache-2.0 | |
| `opentelemetry-semconv.jar` | — | — | Apache-2.0 | |
| `perfmark-api.jar` | — | — | Apache-2.0 | |
| `reactive-streams.jar` | — | — | MIT-0 | |
| `reactor-core.jar` | — | — | Apache-2.0 | |
| `resilience4j-circuitbreaker.jar` | — | — | Apache-2.0 | |
| `resilience4j-core.jar` | — | — | Apache-2.0 | |
| `resilience4j-micrometer.jar` | — | — | Apache-2.0 | |
| `txw2.jar` | org.glassfish.jaxb:txw2:4.0.5 | — | EDL-1.0 (BSD-3-Clause) | |
| `waffle-jna.jar` | com.github.waffle:waffle-jna:3.3.0 | — | verificar: MIT nas versões recentes | |

## 6. Dicionários, por arquivo

Os dicionários são dados, e cada idioma tem os seus termos de redistribuição. Para português, conferir `portuguese-pos-dict.jar` (a licença do VERO/LanguageTool-pt).

| Arquivo | Itens |
|---|---|
| `english-pos-dict.jar` | 8 |
| `icu4j.jar` | 5 |
| `portuguese-pos-dict.jar` | 5 |

## 7. Binários nativos

| Biblioteca | Arquivos | Observação |
|---|---|---|
| `grpc-netty-shaded.jar` | 7 | netty-tcnative com BoringSSL/OpenSSL — avisos ISC/OpenSSL |
| `hunspell.jar` | 4 | hunspell (MPL-1.1/GPL/LGPL tripla) |
| `jna.jar` | 26 | libffi (MIT) para várias plataformas; só a de Windows x64 é usada |

## 8. Java embutido

Eclipse Temurin 17.0.20.1+1, reduzido com jlink. 92 avisos em `runtime/legal`, que já vão no pacote. Licença: GPL-2.0 com Classpath Exception; textos em `LICENSES/Eclipse-Temurin-*`.

## Como fica a aprovação

Quando as decisões estiverem tomadas, `recursos/languagetool-release-approval.json` precisa ter, para cada componente do inventário, a licença (expressão SPDX e evidência), o link https do código-fonte com hash e os arquivos de aviso — o `preparar_languagetool.py validate` confere tudo isso contra os bytes do pacote. Por projeto, nenhuma ferramenta gera essa aprovação: ela é a sua assinatura (`reviewed_by`, `reviewed_on`).
