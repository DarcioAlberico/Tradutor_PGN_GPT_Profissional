"""O motor "IA local (linha de comando)": `local_cli` e o caminho `kind="cli"`.

Os programas de verdade (LM Studio, Ollama) nao estao no CI e carregam
modelos de gigabytes. Aqui o "programa" e um script Python que le o prompt na
entrada padrao e responde na saida — um processo de verdade, com pipe, codigo
de saida, prazo e cancelamento de verdade. So o modelo e falso.
"""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tradutor_pgn import llm_providers, local_cli, provider_privacy, settings
from tradutor_pgn.llm_providers import build_translator

# Um modelo falso. O comportamento vem do NOME do modelo (o `{modelo}` do
# comando), para cada teste escolher o seu sem escrever outro script.
FALSO = textwrap.dedent(
    r'''
    import json, re, sys, time
    modo = sys.argv[1] if len(sys.argv) > 1 else "ok"
    prompt = sys.stdin.buffer.read().decode("utf-8")
    # O lote vem depois de "Traduza os itens abaixo." — o bloco de sistema
    # tambem tem um `{"itens": ...}`, o exemplo do formato da resposta.
    marca = prompt.find("Traduza os itens abaixo.")
    lote = prompt[marca:] if marca != -1 else prompt
    inicio = lote.find("{")
    itens = json.JSONDecoder().raw_decode(lote, inicio)[0]["itens"] if inicio != -1 else []
    if modo == "dorme":
        time.sleep(60)
    if modo == "falha":
        sys.stderr.write("modelo nao carregou: memoria insuficiente\n")
        sys.exit(3)
    if modo == "lixo-em-lote" and len(itens) > 1:
        print("Desculpe, nao consegui.")
        sys.exit(0)
    resposta = {"itens": [{"id": i["id"], "traducao": "PT:" + i["texto"]} for i in itens]}
    saida = json.dumps(resposta, ensure_ascii=False)
    if modo == "eco":
        saida = prompt + "\n" + saida
    if modo == "ruido":
        saida = ("\x1b[KLoading 100%\r\x1b[K<think>hmm {\"itens\": 1}</think>```json\n"
                 + saida + "\r\n```\r")
    sys.stdout.buffer.write(saida.encode("utf-8"))
    '''
)


def _comando_falso(pasta):
    script = Path(pasta) / "modelo_falso.py"
    script.write_text(FALSO, encoding="utf-8")
    return f'"{sys.executable}" "{script}" {{modelo}}'


class SplitCommandTests(unittest.TestCase):
    def test_the_model_replaces_the_placeholder(self):
        self.assertEqual(
            local_cli.split_command("lms chat {modelo} -y --ttl 900", "google/gemma-3-4b"),
            ["lms", "chat", "google/gemma-3-4b", "-y", "--ttl", "900"],
        )
        self.assertEqual(local_cli.split_command("ollama run {model}", "qwen"), ["ollama", "run", "qwen"])

    def test_quoted_paths_keep_spaces_and_lose_the_quotes(self):
        argv = local_cli.split_command(r'"C:\Program Files\LM Studio\lms.exe" chat {modelo}', "m")
        self.assertEqual(argv[0], r"C:\Program Files\LM Studio\lms.exe")
        self.assertEqual(argv[1:], ["chat", "m"])

    def test_empty_command_and_missing_model_are_named(self):
        with self.assertRaisesRegex(local_cli.CommandError, "nenhum comando"):
            local_cli.split_command("  ", "m")
        with self.assertRaisesRegex(local_cli.CommandError, "nenhum modelo"):
            local_cli.split_command("ollama run {modelo}", "")
        # Sem `{modelo}`, o modelo e opcional (o comando ja diz qual).
        self.assertEqual(local_cli.split_command("meu-llm --json", ""), ["meu-llm", "--json"])

    def test_presets_are_recognized_back_from_the_command(self):
        for preset in local_cli.PRESETS:
            self.assertEqual(local_cli.preset_for_command("  " + preset.command + " "), preset.label)
        self.assertEqual(local_cli.preset_for_command("outro {modelo}"), local_cli.CUSTOM_PRESET_LABEL)


class OutputTests(unittest.TestCase):
    RESPOSTA = {"itens": [{"id": 1, "traducao": "O cavalo é forte."}]}

    def test_ansi_progress_think_and_fences_are_dropped(self):
        saida = (
            "\x1b[KLoading google/gemma-3-4b 86% \u280b\r\x1b[KLoading 100%\n"
            "<think>talvez {\"itens\": 2}</think>\n```json\n"
            + json.dumps(self.RESPOSTA, ensure_ascii=False) + "\n```\n"
        )
        self.assertEqual(json.loads(local_cli.extract_batch_json(saida)), self.RESPOSTA)

    def test_the_echoed_input_batch_is_not_taken_for_the_answer(self):
        entrada = {"itens": [{"id": 1, "antes": "", "texto": "The knight", "depois": ""}]}
        saida = json.dumps(entrada) + "\n...\n" + json.dumps(self.RESPOSTA, ensure_ascii=False)
        self.assertEqual(json.loads(local_cli.extract_batch_json(saida)), self.RESPOSTA)

    def test_the_last_answer_wins(self):
        primeira = {"itens": [{"id": 1, "traducao": "rascunho"}]}
        saida = json.dumps(primeira) + " corrigindo: " + json.dumps(self.RESPOSTA, ensure_ascii=False)
        self.assertEqual(json.loads(local_cli.extract_batch_json(saida)), self.RESPOSTA)

    def test_no_answer_is_none(self):
        for saida in ("", "Desculpe.", '{"itens": [{"id": 1, "texto": "x"}]}', "{quebrado"):
            with self.subTest(saida=saida):
                self.assertIsNone(local_cli.extract_batch_json(saida))

    def test_error_tail_is_short_and_one_line(self):
        cauda = local_cli.error_tail("linha\n" * 200 + "\x1b[31mfim do erro\x1b[0m")
        self.assertLessEqual(len(cauda), local_cli.ERROR_TAIL_CHARS + 1)
        self.assertTrue(cauda.endswith("fim do erro"))
        self.assertNotIn("\n", cauda)


class RunCliTests(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        self.comando = _comando_falso(self.pasta.name)

    def _prompt(self, *textos):
        itens = [{"id": n, "texto": t} for n, t in enumerate(textos, start=1)]
        return "Traduza.\n\n" + json.dumps({"itens": itens}, ensure_ascii=False, indent=0)

    def test_the_prompt_goes_by_stdin_and_utf8_survives(self):
        resultado = local_cli.run_cli(local_cli.split_command(self.comando, "ok"), self._prompt("Ação é rápida"))
        self.assertEqual(resultado.returncode, 0)
        self.assertEqual(
            json.loads(local_cli.extract_batch_json(resultado.stdout))["itens"][0]["traducao"],
            "PT:Ação é rápida",
        )

    def test_a_prompt_bigger_than_the_windows_command_line_is_fine(self):
        grande = "x" * 40_000
        resultado = local_cli.run_cli(local_cli.split_command(self.comando, "ok"), self._prompt(grande))
        self.assertIn(grande, resultado.stdout)

    def test_the_timeout_kills_the_program(self):
        inicio = time.monotonic()
        resultado = local_cli.run_cli(local_cli.split_command(self.comando, "dorme"), self._prompt("a"), timeout=1)
        self.assertTrue(resultado.timed_out)
        self.assertLess(time.monotonic() - inicio, 20)

    def test_cancel_kills_the_program(self):
        cancelar = threading.Event()
        threading.Timer(0.5, cancelar.set).start()
        inicio = time.monotonic()
        resultado = local_cli.run_cli(
            local_cli.split_command(self.comando, "dorme"), self._prompt("a"),
            should_cancel=cancelar.is_set,
        )
        self.assertTrue(resultado.canceled)
        self.assertLess(time.monotonic() - inicio, 20)

    def test_a_missing_program_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            local_cli.run_cli(["programa-que-nao-existe-xyz"], "")
        self.assertFalse(local_cli.command_available("programa-que-nao-existe-xyz {modelo}", "m"))
        self.assertTrue(local_cli.command_available(self.comando, "m"))

    @unittest.skipUnless(sys.platform.startswith("win"), "CREATE_NO_WINDOW so existe no Windows")
    def test_no_console_window_is_opened(self):
        chamadas = []

        def popen(*args, **kwargs):
            chamadas.append(kwargs.get("creationflags"))
            return subprocess.Popen(*args, **kwargs)

        local_cli.run_cli(local_cli.split_command(self.comando, "ok"), self._prompt("a"), popen=popen)
        self.assertEqual(chamadas, [subprocess.CREATE_NO_WINDOW])


class TranslatorTests(unittest.TestCase):
    """O `LLMTranslator` com `kind="cli"`, de ponta a ponta pelo programa falso."""

    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        self.comando = _comando_falso(self.pasta.name)
        self.log = []

    def tradutor(self, modelo):
        return build_translator("local_cli", modelo, "en", "pt", [], [], command=self.comando)

    def test_a_batch_comes_back_in_order(self):
        t = self.tradutor("ok")
        self.assertEqual(
            t.translate_batch(["one", "two", "three"], "pt", self.log.append),
            ["PT:one", "PT:two", "PT:three"],
        )
        self.assertEqual(t.usage.requests, 1)
        self.assertEqual(t.run_label, "local_cli:ok")
        self.assertIn("comando:", t.describe())
        self.assertNotIn("chave", t.describe())

    def test_noise_and_echo_around_the_json_are_tolerated(self):
        for modo in ("ruido", "eco"):
            with self.subTest(modo=modo):
                self.assertEqual(self.tradutor(modo).translate_batch(["a", "b"], "pt"), ["PT:a", "PT:b"])

    def test_a_batch_without_json_is_split_until_it_works(self):
        """B1 pela IA local: o modelo que se perde no lote acerta o item sozinho."""
        t = self.tradutor("lixo-em-lote")
        self.assertEqual(t.translate_batch(["a", "b", "c", "d"], "pt", self.log.append), ["PT:a", "PT:b", "PT:c", "PT:d"])
        self.assertTrue(any("dividido" in linha for linha in self.log), self.log)
        self.assertEqual(t.fatal_error, None)

    def test_a_failing_program_is_a_failure_with_its_stderr(self):
        t = self.tradutor("falha")
        self.assertIsNone(t.translate_batch(["a"], "pt", self.log.append))
        self.assertTrue(any("código 3" in linha and "memoria insuficiente" in linha for linha in self.log), self.log)
        self.assertEqual(t.usage.failures, 1)

    def test_cancel_returns_none_without_a_failure(self):
        cancelar = threading.Event()
        threading.Timer(0.5, cancelar.set).start()
        t = self.tradutor("dorme")
        self.assertIsNone(t.translate_batch(["a"], "pt", self.log.append, cancelar))
        self.assertEqual(t.usage.failures, 0)

    def test_building_without_a_usable_command_says_what_is_missing(self):
        with self.assertRaisesRegex(LookupError, "nenhum comando"):
            build_translator("local_cli", "m", "en", "pt", command="")
        with self.assertRaisesRegex(LookupError, "não encontrado"):
            build_translator("local_cli", "m", "en", "pt", command="programa-que-nao-existe-xyz {modelo}")
        with self.assertRaisesRegex(LookupError, "nenhum modelo"):
            build_translator("local_cli", "", "en", "pt", command=self.comando)

    def test_the_command_comes_from_the_settings(self):
        gravadas = {"llm": {"local_cli_command": self.comando, "local_cli_model": "ok"}}
        with mock.patch.object(llm_providers, "load_settings", return_value=gravadas):
            t = build_translator("local_cli", "ok", "en", "pt")
            self.assertEqual(t.command, self.comando)
            self.assertIn("local_cli", llm_providers.configured_providers())
        sem = {"llm": {"local_cli_command": "programa-que-nao-existe-xyz {modelo}", "local_cli_model": "m"}}
        with mock.patch.object(llm_providers, "load_settings", return_value=sem):
            self.assertNotIn("local_cli", llm_providers.configured_providers())


class CheckCommandTests(unittest.TestCase):
    """O botao "Testar": programa no PATH e, para `lms`/`ollama`, o modelo baixado."""

    LS = textwrap.dedent(
        """\
        import sys
        if sys.argv[1:] == ["ls"]:
            print()
            print("You have 2 models, taking up 9 GB of disk space.")
            print()
            print("LLM                         PARAMS    ARCH      SIZE")
            print("google/gemma-3-4b (1 variant)  4B    gemma3    3.34 GB")
            print("hy-mt2-7b                    7.5B    hunyuan   4.62 GB")
            print()
            print("EMBEDDING                   PARAMS    ARCH")
            print("text-embedding-nomic        -         Nomic")
        """
    )

    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)

    @unittest.skipUnless(sys.platform.startswith("win"), "o lms falso e um .bat")
    def test_lms_models_are_checked_against_lms_ls(self):
        pasta = Path(self.pasta.name)
        (pasta / "lms_falso.py").write_text(self.LS, encoding="utf-8")
        (pasta / "lms.bat").write_text(
            f'@"{sys.executable}" "{pasta / "lms_falso.py"}" %*\r\n', encoding="ascii"
        )
        caminho = str(pasta) + os.pathsep + os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, {"PATH": caminho}):
            ok, texto = local_cli.check_command("lms chat {modelo} -y", "google/gemma-3-4b")
            self.assertTrue(ok, texto)
            self.assertIn("baixado", texto)
            ok, texto = local_cli.check_command("lms chat {modelo} -y", "modelo-inexistente")
            self.assertFalse(ok)
            self.assertIn("google/gemma-3-4b", texto)
            self.assertNotIn("You", texto)

    def test_any_other_program_only_needs_to_exist(self):
        comando = _comando_falso(self.pasta.name)
        ok, texto = local_cli.check_command(comando, "ok")
        self.assertTrue(ok, texto)
        self.assertIn("programa encontrado", texto)
        ok, texto = llm_providers.check_credentials("local_cli", "ok", command=comando)
        self.assertTrue(ok, texto)
        ok, texto = local_cli.check_command("programa-que-nao-existe-xyz {modelo}", "m")
        self.assertFalse(ok)
        self.assertIn("não encontrado", texto)


class WiringTests(unittest.TestCase):
    def test_local_cli_is_a_provider_without_a_key(self):
        spec = llm_providers.PROVIDERS["local_cli"]
        self.assertEqual(spec.kind, "cli")
        self.assertNotIn("local_cli", llm_providers.API_PROVIDERS)
        self.assertIn("local_cli", settings.TRANSLATION_PROVIDER_IDS)
        self.assertEqual(settings.LLM_DEFAULTS["local_cli_command"], "", "nasce nao configurada")

    def test_the_privacy_notice_names_the_program_and_survives_a_model_change(self):
        aviso = provider_privacy.notice_for("local_cli", "lms chat {modelo} -y")
        self.assertIn("'lms'", aviso.message)
        self.assertIn("nada sai da máquina", aviso.message)
        self.assertEqual(aviso.key, provider_privacy.notice_for("local_cli", "lms chat {modelo} --ttl 5").key)
        self.assertNotEqual(aviso.key, provider_privacy.notice_for("local_cli", "ollama run {modelo}").key)
        with self.assertRaises(ValueError):
            provider_privacy.notice_for("local_cli", "")


if __name__ == "__main__":
    unittest.main()


class SplitCommandEdgeTests(unittest.TestCase):
    def test_an_unclosed_quote_is_named(self):
        with self.assertRaisesRegex(local_cli.CommandError, "^comando mal formado: "):
            local_cli.split_command('"C:\\sem fim\\lms.exe chat {modelo}', "m")

    def test_every_placeholder_is_replaced_and_the_model_is_trimmed(self):
        self.assertEqual(
            local_cli.split_command("prog --a={modelo} --b={model}{modelo} x", "  qwen  "),
            ["prog", "--a=qwen", "--b=qwenqwen", "x"],
        )

    @unittest.skipUnless(os.name == "nt", "as aspas so ficam no argumento no modo nao-POSIX")
    def test_only_matching_outer_quotes_are_removed(self):
        self.assertEqual(
            local_cli.split_command("prog 'a b' \"c\" {modelo}", "m"),
            ["prog", "a b", "c", "m"],
        )


class ListModelsTests(unittest.TestCase):
    """`_list_models`/`check_command` com o `run_cli` trocado: so o que ele faz com a saida."""

    SAIDA = "\n".join([
        "NAME            ID        SIZE",
        "qwen3:8b        abc       5 GB",
        "-----------------------------",
        "",
        "llama3@q4       def       4 GB",
        "You have 2 models",
        "EMBEDDING x",
    ])

    def confere(self, modelo, resultado=None, erro=None, programa="ollama"):
        resultado = resultado or local_cli.CliResult(self.SAIDA, "", 0)
        with mock.patch.object(local_cli, "resolve_executable", return_value=f"C:/bin/{programa}.exe"), \
                mock.patch.object(local_cli, "run_cli", return_value=resultado, side_effect=erro) as rodou:
            resposta = local_cli.check_command(f"{programa} run {{modelo}}", modelo)
        return resposta, rodou

    def test_ollama_lists_with_list_and_lms_with_ls(self):
        for programa, sub in (("ollama", "list"), ("lms", "ls")):
            with self.subTest(programa=programa):
                _resposta, rodou = self.confere("qwen3", programa=programa)
                self.assertEqual(rodou.call_args.args, ([f"C:/bin/{programa}.exe", sub], ""))
                self.assertEqual(rodou.call_args.kwargs, {"timeout": local_cli.CHECK_TIMEOUT})

    def test_a_model_matches_by_name_tag_or_variant(self):
        for modelo in ("qwen3:8b", "qwen3", "llama3"):
            with self.subTest(modelo=modelo):
                self.assertEqual(self.confere(modelo)[0], (True, f"programa encontrado e modelo {modelo} baixado"))

    def test_a_missing_model_lists_what_is_there_without_the_headers(self):
        self.assertEqual(
            self.confere("mistral")[0],
            (False, "modelo 'mistral' não está entre os baixados (qwen3:8b, llama3@q4)"),
        )
        vazio = local_cli.CliResult("NAME ID\n", "", 0)
        self.assertEqual(self.confere("mistral", vazio)[0],
                         (False, "modelo 'mistral' não está entre os baixados (nenhum)"))
        muitos = local_cli.CliResult("\n".join(f"m{n}" for n in range(9)), "", 0)
        self.assertEqual(self.confere("mistral", muitos)[0],
                         (False, "modelo 'mistral' não está entre os baixados (m0, m1, m2, m3, m4, m5, m6, m7, …)"))

    def test_a_list_that_cannot_be_had_only_checks_the_program(self):
        encontrado = (True, "programa encontrado: C:/bin/ollama.exe")
        self.assertEqual(self.confere("mistral", local_cli.CliResult(self.SAIDA, "", 1))[0], encontrado)
        self.assertEqual(self.confere("mistral", local_cli.CliResult(self.SAIDA, "", 0, timed_out=True))[0], encontrado)
        self.assertEqual(self.confere("mistral", erro=OSError("x"))[0], encontrado)
        self.assertEqual(self.confere("  ")[0][0], False)

    def test_other_programs_and_bad_commands_are_not_listed(self):
        with mock.patch.object(local_cli, "resolve_executable", return_value="C:/bin/meu.exe"), \
                mock.patch.object(local_cli, "run_cli") as rodou:
            self.assertEqual(local_cli.check_command("meu {modelo}", "m"), (True, "programa encontrado: C:/bin/meu.exe"))
            self.assertEqual(local_cli.check_command("", "m"), (False, "nenhum comando configurado"))
        rodou.assert_not_called()
        with mock.patch.object(local_cli, "resolve_executable", return_value="C:/bin/lms.exe"), \
                mock.patch.object(local_cli, "run_cli") as rodou:
            self.assertEqual(local_cli.check_command("lms chat x", ""), (True, "programa encontrado: C:/bin/lms.exe"))
        rodou.assert_called_once()


class RunCliKillTests(unittest.TestCase):
    def test_a_kill_that_fails_does_not_stop_the_cancel(self):
        terminou = threading.Event()
        mortes = []

        class Processo:
            def communicate(self, _entrada):
                terminou.wait(5)
                return b"parcial", b""

            def kill(self):
                mortes.append(True)
                terminou.set()
                raise OSError("ja morreu")

            def poll(self):
                return None

        resultado = local_cli.run_cli([sys.executable], "x", should_cancel=lambda: True,
                                      popen=lambda *a, **k: Processo())
        self.assertEqual(mortes, [True])
        self.assertEqual(resultado, local_cli.CliResult("parcial", "", None, timed_out=False, canceled=True))

    def test_the_deadline_kills_when_nobody_cancels(self):
        terminou = threading.Event()

        class Processo:
            def communicate(self, _entrada):
                terminou.wait(5)
                return None, b"erro"

            def kill(self):
                terminou.set()

            def poll(self):
                return -9

        resultado = local_cli.run_cli([sys.executable], "x", timeout=0, should_cancel=lambda: False,
                                      popen=lambda *a, **k: Processo())
        self.assertEqual(resultado, local_cli.CliResult("", "erro", -9, timed_out=True, canceled=False))
