"""O motor "IA local (interface gráfica)": `local_server` e o caminho `kind="local_http"`.

O LM Studio de verdade nao esta no CI. Aqui o "programa" e um servidor HTTP de
verdade em 127.0.0.1, com `/v1/models` e `/v1/chat/completions`, que se porta
como o LM Studio onde importa: recusa `json_object` (so aceita `json_schema`
ou `text`) e responde no formato da OpenAI. So o modelo e falso — e, como no
teste da linha de comando, o comportamento vem do NOME do modelo.
"""

import json
import socket
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from helpers import WorkerFallbackHarness, setup_module_sandbox, teardown_module_sandbox

import requests

from tradutor_pgn import llm_providers, local_server, provider_privacy, settings, translation_worker
from tradutor_pgn.llm_providers import build_translator

MODELOS = ["ok", "lixo-em-lote", "dorme", "cercado", "reescreve-no-lote", "text-embedding-nomic"]


def setUpModule():
    setup_module_sandbox()


def tearDownModule():
    teardown_module_sandbox()


def _lote_do_prompt(conteudo):
    marca = conteudo.find("Traduza os itens abaixo.")
    lote = conteudo[marca:] if marca != -1 else conteudo
    inicio = lote.find("{")
    return json.JSONDecoder().raw_decode(lote, inicio)[0]["itens"] if inicio != -1 else []


class _Servidor:
    """O servidor falso, numa porta livre, numa thread."""

    def __init__(self, aceita_esquema=True):
        self.aceita_esquema = aceita_esquema
        self.pedidos = []
        servidor = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def _json(self, status, corpo):
                dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def do_GET(self):
                if self.path == "/v1/models":
                    self._json(200, {"data": [{"id": m, "object": "model"} for m in MODELOS]})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self):
                tamanho = int(self.headers.get("Content-Length", 0))
                corpo = json.loads(self.rfile.read(tamanho).decode("utf-8"))
                servidor.pedidos.append(corpo)
                formato = (corpo.get("response_format") or {}).get("type")
                if formato == "json_object":
                    return self._json(400, {"error": "'response_format.type' must be 'json_schema' or 'text'"})
                if formato == "json_schema" and not servidor.aceita_esquema:
                    return self._json(400, {"error": "unknown response_format"})
                modelo = corpo.get("model")
                if modelo not in MODELOS:
                    return self._json(404, {"error": f"model {modelo} not found"})
                itens = _lote_do_prompt(corpo["messages"][-1]["content"])
                if modelo == "dorme":
                    time.sleep(5)
                if modelo == "reescreve-no-lote":
                    # No lote, troca o lance (Nf3 -> Cf6); sozinho, acerta (Cf3).
                    troca = "Cf6" if len(itens) > 1 else "Cf3"
                    for item in itens:
                        item["texto"] = item["texto"].replace("Nf3", troca)
                if modelo == "lixo-em-lote" and len(itens) > 1:
                    texto = "Desculpe, não consegui."
                else:
                    texto = json.dumps(
                        {"itens": [{"id": i["id"], "traducao": "PT:" + i["texto"]} for i in itens]},
                        ensure_ascii=False,
                    )
                    if modelo == "cercado":
                        texto = "Aqui está:\n```json\n" + texto + "\n```"
                self._json(200, {
                    "choices": [{"message": {"role": "assistant", "content": texto}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                })

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def _porta_fechada():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}/v1"


class UrlTests(unittest.TestCase):
    def test_host_and_port_alone_get_v1_and_bad_addresses_are_refused(self):
        self.assertEqual(local_server.normalize_url(" http://localhost:1234 "), "http://localhost:1234/v1")
        self.assertEqual(local_server.normalize_url("http://localhost:1234/v1/"), "http://localhost:1234/v1")
        for ruim in ("", "localhost:1234", "ftp://x/v1", "http://u:s@localhost/v1", "http://h/v1?a=1", "http://[::1"):
            with self.subTest(ruim=ruim), self.assertRaises(local_server.ServerError):
                local_server.normalize_url(ruim)

    def test_presets_are_recognized_back_from_the_address(self):
        for preset in local_server.PRESETS:
            self.assertEqual(local_server.preset_for_url(preset.url), preset.label)
        self.assertEqual(local_server.preset_for_url("http://localhost:1234"), "LM Studio")
        self.assertEqual(local_server.preset_for_url("http://10.0.0.5:8080/v1"), local_server.CUSTOM_PRESET_LABEL)

    def test_only_this_computer_is_local(self):
        for local in ("http://localhost:1234/v1", "http://127.0.0.1:1/v1", "http://[::1]:1/v1"):
            self.assertTrue(local_server.is_local(local), local)
        for remoto in ("http://192.168.0.10:1234/v1", "https://example.com/v1"):
            self.assertFalse(local_server.is_local(remoto), remoto)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.servidor = _Servidor()
        self.addCleanup(self.servidor.close)
        self.log = []

    def tradutor(self, modelo, servidor=None):
        return build_translator("local_server", modelo, "en", "pt", [], [],
                                server_url=(servidor or self.servidor).url)

    def test_the_model_list_drops_embeddings(self):
        self.assertEqual(local_server.list_models(self.servidor.url),
                         ["ok", "lixo-em-lote", "dorme", "cercado", "reescreve-no-lote"])

    def test_check_names_the_server_and_the_missing_model(self):
        ok, texto = llm_providers.check_credentials("local_server", "ok", server_url=self.servidor.url)
        self.assertTrue(ok, texto)
        ok, texto = local_server.check_server(self.servidor.url, "nao-existe")
        self.assertFalse(ok)
        self.assertIn("lixo-em-lote", texto)
        ok, texto = local_server.check_server(self.servidor.url, "")
        self.assertFalse(ok)
        self.assertIn("Buscar modelos", texto)

    def test_a_server_that_is_off_says_to_turn_it_on(self):
        desligado = _porta_fechada()
        ok, texto = local_server.check_server(desligado, "ok")
        self.assertFalse(ok)
        self.assertIn("ligue o servidor", texto)
        with self.assertRaisesRegex(LookupError, "ligue o servidor"):
            build_translator("local_server", "ok", "en", "pt", server_url=desligado)

    def test_building_says_what_is_missing(self):
        with self.assertRaisesRegex(LookupError, "endereço"):
            build_translator("local_server", "ok", "en", "pt", server_url="")
        with self.assertRaisesRegex(LookupError, "escolha o modelo"):
            build_translator("local_server", "", "en", "pt", server_url=self.servidor.url)
        with self.assertRaisesRegex(LookupError, "não tem o modelo"):
            build_translator("local_server", "outro", "en", "pt", server_url=self.servidor.url)

    def test_a_batch_comes_back_in_order_with_the_schema_and_no_token_limit(self):
        t = self.tradutor("ok")
        self.assertEqual(
            t.translate_batch(["one", "two", "três"], "pt", self.log.append),
            ["PT:one", "PT:two", "PT:três"],
        )
        pedido = self.servidor.pedidos[-1]
        self.assertEqual(pedido["response_format"]["type"], "json_schema")
        self.assertNotIn("max_tokens", pedido)
        self.assertEqual(pedido["model"], "ok")
        self.assertEqual(t.usage.requests, 1)
        self.assertEqual(t.usage.output_tokens, 20)
        self.assertEqual(t.run_label, "local_server:ok")
        self.assertIn("servidor", t.describe())
        self.assertNotIn("chave", t.describe())

    def test_fenced_json_is_tolerated(self):
        self.assertEqual(self.tradutor("cercado").translate_batch(["a", "b"], "pt"), ["PT:a", "PT:b"])

    def test_a_server_without_json_schema_falls_back_to_plain_text(self):
        antigo = _Servidor(aceita_esquema=False)
        self.addCleanup(antigo.close)
        t = self.tradutor("ok", antigo)
        self.assertEqual(t.translate_batch(["a", "b"], "pt", self.log.append), ["PT:a", "PT:b"])
        self.assertTrue(any("seguindo sem ele" in linha for linha in self.log), self.log)
        self.assertNotIn("response_format", antigo.pedidos[-1])
        # O resto da execucao ja vai sem o formato: um pedido so.
        antes = len(antigo.pedidos)
        t.translate_batch(["c"], "pt")
        self.assertEqual(len(antigo.pedidos), antes + 1)

    def test_a_batch_without_json_is_split_until_it_works(self):
        t = self.tradutor("lixo-em-lote")
        self.assertEqual(
            t.translate_batch(["a", "b", "c", "d"], "pt", self.log.append), ["PT:a", "PT:b", "PT:c", "PT:d"]
        )
        self.assertTrue(any("dividido" in linha for linha in self.log), self.log)
        self.assertIsNone(t.fatal_error)

    def test_cancel_returns_quickly_without_a_failure(self):
        cancelar = threading.Event()
        threading.Timer(0.3, cancelar.set).start()
        t = self.tradutor("dorme")
        inicio = time.monotonic()
        self.assertIsNone(t.translate_batch(["a"], "pt", self.log.append, cancelar))
        self.assertLess(time.monotonic() - inicio, 3, "o cancelar nao espera o lote")
        self.assertEqual(t.usage.failures, 0)

    def test_the_server_going_away_mid_run_is_a_failure_not_a_crash(self):
        t = self.tradutor("ok")
        self.servidor.close()
        with mock.patch.object(llm_providers, "retry_delay_seconds", return_value=0):
            self.assertIsNone(t.translate_batch(["a"], "pt", self.log.append))
        self.assertTrue(any("ligue o servidor" in linha for linha in self.log), self.log)

    def test_each_answer_of_the_server_ends_the_batch_the_right_way(self):
        def resposta(status, corpo=None, texto=""):
            return types.SimpleNamespace(status_code=status, text=texto, json=lambda: corpo)

        def chat(conteudo):
            return resposta(200, {"choices": [{"message": {"content": conteudo}, "finish_reason": "stop"}]})

        certo = chat('{"itens": [{"id": 1, "traducao": "PT:a"}]}')
        casos = (
            # (o que o servidor faz, traducao, pedidos, frase no log, fatal)
            ([resposta(503), certo], ["PT:a"], 2, None, False),
            ([requests.ConnectionError(), certo], ["PT:a"], 2, None, False),
            ([resposta(400)] + [resposta(503)] * (llm_providers.MAX_ATTEMPTS - 1) + [certo], ["PT:a"],
             llm_providers.MAX_ATTEMPTS + 1, "seguindo sem ele", False),
            ([requests.Timeout()], None, 1, "não respondeu em", False),
            ([resposta(404)], None, 1, "não tem o modelo 'ok'", True),
            ([resposta(500, texto="sem memoria")] * llm_providers.MAX_ATTEMPTS, None,
             llm_providers.MAX_ATTEMPTS, "HTTP 500: sem memoria", False),
            ([resposta(418)], None, 1, "HTTP 418", False),
            ([chat("nao sei")], None, 1, "não devolveu o JSON do lote: nao sei", False),
        )
        for roteiro, traducao, pedidos, frase, fatal in casos:
            with self.subTest(frase=frase, pedidos=pedidos):
                log, t = [], self.tradutor("ok")
                t._client = mock.Mock(post=mock.Mock(side_effect=list(roteiro)))
                with mock.patch.object(llm_providers, "retry_delay_seconds", return_value=0):
                    self.assertEqual(t.translate_batch(["a"], "pt", log.append), traducao)
                self.assertEqual(t._client.post.call_count, pedidos)
                self.assertEqual(t.usage.requests, pedidos)
                self.assertEqual(any(frase in linha for linha in log) if frase else not log, True, log)
                self.assertEqual(t.fatal_error is not None, fatal)
                self.assertEqual(t.usage.failures, 1 if traducao is None else 0)

    def test_a_batch_that_times_out_is_split(self):
        def post(_url, json, **_k):
            itens = _lote_do_prompt(json["messages"][-1]["content"])
            if len(itens) > 1:
                raise requests.Timeout()
            conteudo = '{"itens": [{"id": 1, "traducao": "PT:%s"}]}' % itens[0]["texto"]
            corpo = {"choices": [{"message": {"content": conteudo}, "finish_reason": "stop"}]}
            return types.SimpleNamespace(status_code=200, text="", json=lambda: corpo)

        t = self.tradutor("ok")
        t._client = mock.Mock(post=post)
        self.assertEqual(t.translate_batch(["a", "b"], "pt", self.log.append), ["PT:a", "PT:b"])
        # A resposta guardada atende o reenvio do item uma vez; a segunda e um pedido novo.
        pedidos = t.usage.requests
        self.assertEqual(t.translate_batch(["a"], "pt"), ["PT:a"])
        self.assertEqual(t.usage.requests, pedidos)
        self.assertEqual(t.translate_batch(["a"], "pt"), ["PT:a"])
        self.assertEqual(t.usage.requests, pedidos + 1)

    def test_a_server_that_is_not_openai_is_named(self):
        def servidor(status, corpo):
            json = mock.Mock(side_effect=corpo) if isinstance(corpo, Exception) else lambda: corpo
            return mock.Mock(get=lambda *_a, **_k: types.SimpleNamespace(status_code=status, json=json))

        for status, corpo, frase in (
            (500, {}, "respondeu HTTP 500"), (200, ValueError(), "não é JSON"),
            (200, {"x": 1}, "sem 'data'"), (200, [], "sem 'data'"),
        ):
            with self.subTest(frase=frase), self.assertRaisesRegex(local_server.ServerError, frase):
                local_server.list_models("http://localhost:1/v1", servidor(status, corpo))

    def test_address_and_model_come_from_the_settings(self):
        gravadas = {"llm": {"local_server_url": self.servidor.url, "local_server_model": "ok"}}
        with mock.patch.object(llm_providers, "load_settings", return_value=gravadas):
            self.assertIn("local_server", llm_providers.configured_providers())
            t = build_translator("local_server", "ok", "en", "pt")
            self.assertEqual(t.server_url, self.servidor.url)
        sem_modelo = {"llm": {"local_server_url": self.servidor.url}}
        with mock.patch.object(llm_providers, "load_settings", return_value=sem_modelo):
            self.assertNotIn("local_server", llm_providers.configured_providers())


class WorkerRunTests(WorkerFallbackHarness, unittest.TestCase):
    """Uma execucao inteira (`run_translation`) pelo servidor falso."""

    PGN = '[Event "Test"]\n\n1. e4 {Best was Nf3 here} e5 {Plain comment} *\n'

    def setUp(self):
        self.servidor = _Servidor()
        self.addCleanup(self.servidor.close)

    def roda(self, modelo):
        real = build_translator

        def montar(provider, _model, *args, **kwargs):
            self.assertEqual(provider, "local_server")
            return real(provider, modelo, *args, server_url=self.servidor.url, **kwargs)

        perguntas = []
        with mock.patch.object(translation_worker, "build_translator", side_effect=montar), \
                tempfile.TemporaryDirectory() as tmp:
            app, _pgn = self.run_worker(
                Path(tmp), lambda *_a, **_k: self.fail("o Google foi chamado"),
                ask_yes_no=lambda *a, **_k: perguntas.append(a) or True,
                provider="local_server", source_language="en",
            )
            gravadas = self.stored(Path(tmp) / "cache.db")
        return app, gravadas, perguntas

    def test_a_run_translates_without_the_cost_dialog(self):
        app, gravadas, perguntas = self.roda("ok")
        self.assertEqual(perguntas, [], "IA local nao pergunta custo")
        self.assertEqual(gravadas["Plain comment"], "PT:Plain comment")
        self.assertTrue(any("IA local: sem custo por token" in linha for linha in app.logs), app.logs)
        self.assertTrue(any("requisicao(oes)" in linha and "IA local" in linha for linha in app.logs), app.logs)
        self.assertFalse(any("Custo em dolares" in linha for linha in app.logs), app.logs)

    def test_the_second_chance_for_a_rewritten_move_really_asks_the_model(self):
        """O reenvio do portao de ancoras (T6) ia a memoria do lote e voltava
        com a MESMA traducao recusada; agora vai ao modelo, que acerta sozinho."""
        app, gravadas, _ = self.roda("reescreve-no-lote")
        self.assertEqual(gravadas.get("Best was Nf3 here"), "PT:Best was Cf3 here", app.logs)
        self.assertEqual(len(self.servidor.pedidos), 2, "o lote e o reenvio de verdade")
        self.assertTrue(any("Comentarios que falharam: 0" in linha for linha in app.logs), app.logs)


class WiringTests(unittest.TestCase):
    def test_local_server_is_a_local_provider_without_a_key(self):
        spec = llm_providers.PROVIDERS["local_server"]
        self.assertEqual(spec.kind, "local_http")
        self.assertTrue(spec.is_local)
        self.assertNotIn("local_server", llm_providers.API_PROVIDERS)
        self.assertIn("local_server", settings.TRANSLATION_PROVIDER_IDS)
        self.assertEqual(settings.LLM_DEFAULTS["local_server_url"], "", "nasce nao configurada")

    def test_the_privacy_notice_follows_the_address_and_warns_when_it_is_not_local(self):
        aviso = provider_privacy.notice_for("local_server", "http://localhost:1234")
        self.assertEqual(aviso.endpoint, "http://localhost:1234/v1")
        self.assertIn("nada sai da máquina", aviso.message)
        self.assertEqual(aviso.key, provider_privacy.notice_for("local_server", "http://localhost:1234/v1/").key)
        self.assertNotEqual(aviso.key, provider_privacy.notice_for("local_server", "http://localhost:11434/v1").key)
        remoto = provider_privacy.notice_for("local_server", "http://192.168.0.10:1234/v1")
        self.assertIn("NÃO é deste computador", remoto.message)
        self.assertIn("sem criptografia", remoto.message)
        with self.assertRaises(ValueError):
            provider_privacy.notice_for("local_server", "")


if __name__ == "__main__":
    unittest.main()
