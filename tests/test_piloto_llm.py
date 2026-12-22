"""O piloto do modelo de linguagem (ROADMAP 28.7, passo 0): as partes puras.

O script decide se o provedor e construido, entao o que ele conta tem de
contar certo. Aqui ficam as pecas que nao precisam de chave nem de rede: a
estratificacao, o contexto de leitura, a validacao do lote (B5), o
pos-processamento e a folha cega com o seu gabarito.
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("piloto_llm", RAIZ / "ferramentas" / "piloto_llm.py")
piloto = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(piloto)


def linha(cid, original, julgada=True):
    return {"id": cid, "original": original, "julgada": julgada, "google": "g", "humano": "h"}


class EstratosTests(unittest.TestCase):
    def test_the_three_strata_are_recognised(self):
        self.assertEqual(piloto.classificar("and Black is fine after"), {"preposicao"})
        self.assertEqual(piloto.classificar(", A. Karpov-B. Kasparov, Linares 1993."), {"citacao"})
        self.assertEqual(piloto.classificar("x" * 300), {"longo"})
        self.assertEqual(piloto.classificar("Nothing special here."), set())

    def test_a_line_belongs_to_one_stratum_only_and_the_judged_come_first(self):
        linhas = [linha(n, f"comment {n} after") for n in range(6)]
        linhas += [linha(10 + n, f"comment {n} after", julgada=False) for n in range(6)]
        amostra = piloto.sortear_estratificado(linhas, estratos=(("preposicao", 8),), semente=1)
        ids = [a["id"] for a in amostra]
        self.assertEqual(len(ids), len(set(ids)), "linha repetida")
        self.assertEqual(len(ids), 8)
        self.assertEqual(sorted(i for i in ids if i < 10), [0, 1, 2, 3, 4, 5], "as seis julgadas entram")
        self.assertEqual(sum(1 for a in amostra if not a["julgada"]), 2, "duas nao julgadas completam")

    def test_a_line_in_two_strata_is_not_drawn_twice(self):
        # Citacao E preposicao: cai no primeiro estrato sorteado, e so nele.
        dupla = linha(1, ", A. Karpov-B. Kasparov, Linares 1993, and White wins after")
        amostra = piloto.sortear_estratificado(
            [dupla, linha(2, "a fine move after")], estratos=(("preposicao", 5), ("citacao", 5))
        )
        self.assertEqual(sorted(a["id"] for a in amostra), [1, 2])
        self.assertEqual({a["estrato"] for a in amostra}, {"preposicao"}, "a citacao ficou sem ela")

    def test_the_judgement_flag_excludes_the_ai_day(self):
        self.assertFalse(piloto.julgada_por_humano(None))
        self.assertFalse(piloto.julgada_por_humano("2026-08-01 10:00:00"))
        self.assertTrue(piloto.julgada_por_humano("2026-07-29 10:00:00"))


class ContextoDeLeituraTests(unittest.TestCase):
    PGN = "1. e4 c5 2.Nf3 d6 {A solid choice, see X.Wemmers-K.Shiven,\rAmsterdam 2010.} 3.d4 cxd4 4.Nxd4"

    def test_the_moves_around_the_comment_are_found_across_cr_and_glued_names(self):
        antes, depois = piloto.contexto_de_leitura(
            self.PGN, "A solid choice, see X. Wemmers-K. Shiven, Amsterdam 2010."
        )
        self.assertEqual(antes, "d6")
        self.assertEqual(depois, "3.d4")

    def test_a_comment_that_is_not_in_the_file_gets_no_context(self):
        self.assertEqual(piloto.contexto_de_leitura(self.PGN, "never written"), ("", ""))
        self.assertEqual(piloto.contexto_de_leitura("", "anything"), ("", ""))


class ValidarLoteTests(unittest.TestCase):
    def test_each_id_exactly_once_is_a_clean_batch(self):
        por_id, problemas = piloto.validar_lote(
            json.dumps({"itens": [{"id": 1, "traducao": "a"}, {"id": 2, "traducao": "b"}]}), [1, 2]
        )
        self.assertEqual(por_id, {1: "a", 2: "b"})
        self.assertEqual(problemas, [])

    def test_a_missing_id_is_reported_and_the_rest_kept(self):
        por_id, problemas = piloto.validar_lote(json.dumps({"itens": [{"id": 1, "traducao": "a"}]}), [1, 2])
        self.assertEqual(por_id, {1: "a"})
        self.assertEqual(problemas, ["id 2 faltou"])

    def test_a_duplicated_id_and_a_foreign_id_are_reported(self):
        por_id, problemas = piloto.validar_lote(
            json.dumps({"itens": [{"id": 1, "traducao": "a"}, {"id": 1, "traducao": "b"}, {"id": 9, "traducao": "z"}]}),
            [1],
        )
        self.assertNotIn(9, por_id, "o id do vizinho nao entra")
        self.assertIn("id 1 veio 2 vezes", problemas)
        self.assertIn("id 9 nao era deste lote", problemas)

    def test_invalid_json_is_a_problem_and_not_an_exception(self):
        por_id, problemas = piloto.validar_lote("{not json", [1])
        self.assertEqual(por_id, {})
        self.assertTrue(problemas and problemas[0].startswith("json invalido"))


class PosProcessarTests(unittest.TestCase):
    def test_sentinels_come_back_and_the_automatic_rule_is_applied_after(self):
        original = "White plays [%cal Ra1h8] and wins."
        mascarado, tokens = piloto.mask_annotations(original)
        self.assertIn("⟦0⟧", mascarado)
        saida = piloto.pos_processar(original, "As brancas jogam ⟦0⟧ e vencem.", tokens, [("vencem", "ganham")])
        self.assertTrue(saida["sentinela_ok"])
        self.assertEqual(saida["final"], "As brancas jogam [%cal Ra1h8] e ganham.")

    def test_a_swallowed_sentinel_fails_instead_of_being_kept(self):
        original = "White plays [%cal Ra1h8] and wins."
        _m, tokens = piloto.mask_annotations(original)
        saida = piloto.pos_processar(original, "As brancas jogam e vencem.", tokens, [])
        self.assertFalse(saida["sentinela_ok"])
        self.assertEqual(saida["final"], "")

    def test_the_piece_letter_is_still_fixed_when_the_model_forgets(self):
        saida = piloto.pos_processar("After 12.Nf3 Black is fine.", "Depois de 12.Nf3 as pretas estão bem.", [], [])
        self.assertEqual(saida["lances_corrigidos"], 1)
        self.assertIn("12.Cf3", saida["final"])


class PromptTests(unittest.TestCase):
    def test_the_system_prompt_is_stable_and_names_the_pair_letters(self):
        a = piloto.prompt_de_sistema()
        b = piloto.prompt_de_sistema()
        self.assertEqual(a, b, "um prefixo que muda nao cacheia")
        self.assertIn("K -> R, Q -> D, R -> T, B -> B, N -> C", a)
        self.assertIn("⟦n⟧", a)

    def test_the_batch_message_carries_the_context_and_the_masked_text(self):
        itens = [{"id": 7, "mascarado": "Black is fine ⟦0⟧", "lance_anterior": "12.Nf3", "lance_seguinte": "12...Bg7"}]
        texto = piloto.mensagem_do_lote(itens, ["fine -> bem"])
        corpo = json.loads(texto.split("\n\n")[1])
        self.assertEqual(corpo["itens"][0], {"id": 7, "antes": "12.Nf3", "texto": "Black is fine ⟦0⟧", "depois": "12...Bg7"})
        self.assertIn("fine -> bem", texto)

    def test_only_matching_suggestions_travel_and_the_cap_holds(self):
        itens = [{"mascarado": "the rook and the bishop"}]
        regras = [("rook", "torre", "suggestion"), ("queen", "dama", "suggestion"), ("bishop", "bispo", "suggestion")]
        self.assertEqual(piloto.sugestoes_para_o_lote(itens, regras), ["rook -> torre", "bishop -> bispo"])
        self.assertEqual(piloto.sugestoes_para_o_lote(itens, regras, limite=1), ["rook -> torre"])

    def test_cost_follows_the_price_table(self):
        uso = {"input_tokens": 1_000_000, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        self.assertEqual(piloto.custo_em_dolares("claude-opus-5", uso), 5.0)
        self.assertIsNone(piloto.custo_em_dolares("modelo-inventado", uso))


class FolhaCegaTests(unittest.TestCase):
    def amostra(self):
        return [{"id": n, "original": f"o{n}", "google": f"g{n}", "humano": "", "julgada": True,
                 "primeira_acao": "verify", "estrato": "preposicao"} for n in range(1, 21)]

    def test_the_sheet_mixes_sides_and_the_key_names_them(self):
        amostra = self.amostra()
        google = {i["id"]: i["google"] for i in amostra}
        modelo = {i["id"]: f"m{i['id']}" for i in amostra}
        linhas, gabarito = piloto.montar_folha(amostra, ("google", google), ("modelo", modelo))
        self.assertEqual(len(linhas), 20)
        lados_a = {gabarito[str(l["n"])]["A"] for l in linhas}
        self.assertEqual(lados_a, {"google", "modelo"}, "A tem de ser ora um, ora outro")
        for l in linhas:
            chave = gabarito[str(l["n"])]
            esperado_a = google[l["id"]] if chave["A"] == "google" else modelo[l["id"]]
            self.assertEqual(l["traducao_A"], esperado_a)
            self.assertNotIn("google", l.values(), "a folha nao pode dizer quem e quem")

    def test_the_tally_credits_each_vote_to_the_right_engine(self):
        amostra = self.amostra()[:4]
        google = {i["id"]: i["google"] for i in amostra}
        modelo = {i["id"]: f"m{i['id']}" for i in amostra}
        linhas, gabarito = piloto.montar_folha(amostra, ("google", google), ("modelo", modelo))
        # Aceita sempre o lado em que o MODELO caiu; recusa o Google; prefere o modelo.
        for l in linhas:
            lado_modelo = "A" if gabarito[str(l["n"])]["A"] == "modelo" else "B"
            lado_google = "B" if lado_modelo == "A" else "A"
            l[f"aceito_{lado_modelo}"] = "s"
            l[f"aceito_{lado_google}"] = "N"
            l["melhor"] = lado_modelo
        resultado = piloto.apurar_folha(linhas, gabarito)
        self.assertEqual(resultado["modelo"], {"aceitas": 4, "julgadas": 4, "melhor": 4})
        self.assertEqual(resultado["google"], {"aceitas": 0, "julgadas": 4, "melhor": 0})

    def test_blank_cells_are_not_votes(self):
        amostra = self.amostra()[:2]
        linhas, gabarito = piloto.montar_folha(amostra, ("google", {1: "g", 2: "g"}), ("modelo", {1: "m", 2: "m"}))
        resultado = piloto.apurar_folha(linhas, gabarito)
        self.assertEqual(resultado["modelo"]["julgadas"], 0)
        self.assertEqual(resultado["google"]["julgadas"], 0)


class TraduzirComClienteFalsoTests(unittest.TestCase):
    """O fluxo inteiro de `traduzir`, com um cliente que responde sem rede.

    O que se confere e a costura: mascara antes, JSON numerado, validacao por
    id, reenvio do que faltou, pos-processamento e o `usage` somado no resumo.
    A unica coisa que fica de fora e a chamada de rede em si.
    """

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta_original = piloto.PASTA
        piloto.PASTA = Path(self.tmp.name)
        self.addCleanup(setattr, piloto, "PASTA", self.pasta_original)
        self.pedidos = []

    class Uso:
        def __init__(self):
            self.input_tokens, self.output_tokens = 100, 40
            self.cache_read_input_tokens, self.cache_creation_input_tokens = 30, 0

    class Bloco:
        type = "text"

        def __init__(self, texto):
            self.text = texto

    def cliente(self, responder):
        teste = self

        class Mensagens:
            def create(self, **kwargs):
                teste.pedidos.append(kwargs)
                pedido = json.loads(kwargs["messages"][0]["content"].split("\n\n")[1])
                itens = responder(pedido["itens"])
                resposta = type("R", (), {})()
                resposta.content = [teste.Bloco(json.dumps({"itens": itens}))]
                resposta.stop_reason = getattr(teste, "stop_reason", "end_turn")
                resposta.usage = teste.Uso()
                return resposta

        return type("C", (), {"messages": Mensagens()})()

    def amostra(self):
        return [
            {"id": 1, "original": "White plays [%cal Ra1h8] and wins.", "google": "g", "humano": "", "julgada": False,
             "primeira_acao": None, "verificada": False, "estrato": "longo", "lance_anterior": "1.e4", "lance_seguinte": ""},
            {"id": 2, "original": "and Black is fine after", "google": "g", "humano": "", "julgada": False,
             "primeira_acao": None, "verificada": False, "estrato": "preposicao", "lance_anterior": "", "lance_seguinte": "12...Bg7"},
        ]

    def test_a_clean_batch_is_translated_masked_and_post_processed(self):
        def responder(itens):
            return [{"id": i["id"], "traducao": "T " + i["texto"]} for i in itens]

        piloto.traduzir(type("A", (), {"modelo": "claude-opus-5", "lote": 20, "max_lotes": 0})(),
                        client=self.cliente(responder), amostra=self.amostra())

        dados = json.loads((piloto.PASTA / "traducoes-claude-opus-5.json").read_text(encoding="utf-8"))
        self.assertEqual(dados["resumo"]["requisicoes"], 1)
        self.assertEqual(dados["resumo"]["uso_total"]["cache_read_input_tokens"], 30)
        self.assertAlmostEqual(dados["resumo"]["custo_usd"], (100 * 5 + 40 * 25 + 30 * 0.5) / 1e6)
        por_id = {r["id"]: r for r in dados["resultados"]}
        self.assertIn("⟦0⟧", self.pedidos[0]["messages"][0]["content"], "a mascara foi antes")
        self.assertEqual(por_id[1]["final"], "T White plays [%cal Ra1h8] and wins.", "e a restauracao depois")
        self.assertTrue(por_id[1]["sentinela_ok"])
        self.assertEqual(self.pedidos[0]["output_config"]["format"]["type"], "json_schema")
        self.assertTrue(all("cache_control" in bloco for bloco in self.pedidos[0]["system"]))

    def test_a_missing_id_is_resent_alone_and_counted(self):
        chamadas = []

        def responder(itens):
            chamadas.append([i["id"] for i in itens])
            # No lote, o item 2 e engolido; sozinho, volta.
            return [{"id": i["id"], "traducao": "ok"} for i in itens if i["id"] != 2 or len(itens) == 1]

        piloto.traduzir(type("A", (), {"modelo": "claude-opus-5", "lote": 20, "max_lotes": 0})(),
                        client=self.cliente(responder), amostra=self.amostra())

        dados = json.loads((piloto.PASTA / "traducoes-claude-opus-5.json").read_text(encoding="utf-8"))
        self.assertEqual(chamadas, [[1, 2], [2]])
        self.assertEqual(dados["resumo"]["reenvios"], 1)
        self.assertEqual(dados["requisicoes"][0]["problemas"], ["id 2 faltou"])
        self.assertEqual({r["id"] for r in dados["resultados"] if not r.get("falhou")}, {1, 2})

    def test_a_swallowed_sentinel_is_a_failed_item_not_a_kept_text(self):
        def responder(itens):
            return [{"id": i["id"], "traducao": "sem marcador"} for i in itens]

        piloto.traduzir(type("A", (), {"modelo": "claude-opus-5", "lote": 20, "max_lotes": 0})(),
                        client=self.cliente(responder), amostra=self.amostra())
        dados = json.loads((piloto.PASTA / "traducoes-claude-opus-5.json").read_text(encoding="utf-8"))
        por_id = {r["id"]: r for r in dados["resultados"]}
        self.assertFalse(por_id[1]["sentinela_ok"])
        self.assertEqual(por_id[1]["final"], "")
        self.assertEqual(por_id[2]["final"], "sem marcador")

    def rodar(self, responder, modelo="claude-opus-5", lote=20, max_lotes=0, amostra=None):
        import contextlib
        import io
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            piloto.traduzir(type("A", (), {"modelo": modelo, "lote": lote, "max_lotes": max_lotes})(),
                            client=self.cliente(responder), amostra=self.amostra() if amostra is None else amostra)
        dados = json.loads((piloto.PASTA / f"traducoes-{modelo}.json").read_text(encoding="utf-8"))
        return dados, saida.getvalue()

    def test_an_item_that_never_comes_back_is_recorded_as_failed(self):
        dados, saida = self.rodar(lambda itens: [])
        self.assertEqual([r["ids"] for r in dados["requisicoes"]], [[1, 2], [1], [2]])
        self.assertEqual([r.get("reenvio", False) for r in dados["requisicoes"]], [False, True, True])
        self.assertEqual(dados["resultados"], [
            {"id": 1, "cru": None, "final": "", "sentinela_ok": False, "falhou": True},
            {"id": 2, "cru": None, "final": "", "sentinela_ok": False, "falhou": True}])
        self.assertEqual(dados["resumo"]["reenvios"], 2)
        self.assertEqual(dados["resumo"]["itens"], 2)
        self.assertEqual(dados["resumo"]["uso_total"],
                         {"input_tokens": 300, "output_tokens": 120, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 0})
        self.assertIn("lote 1/1: end_turn, 100 in / 40 out, cache lido 30, ", saida)
        self.assertIn(" s, 2 problema(s)\n", saida)
        self.assertTrue(saida.rstrip().endswith("gravado em piloto/traducoes-claude-opus-5.json"))

    def test_max_lotes_translates_only_the_first_batches_and_skips_the_rest(self):
        chamadas = []

        def responder(itens):
            chamadas.append([i["id"] for i in itens])
            return [{"id": i["id"], "traducao": "ok"} for i in itens]

        dados, saida = self.rodar(responder, lote=1, max_lotes=1)
        self.assertEqual(chamadas, [[1]])
        self.assertEqual([r["id"] for r in dados["resultados"]], [1])
        self.assertNotIn("falhou", dados["resultados"][0])
        self.assertIn("lote 1/1:", saida)

    def test_batches_are_cut_by_the_batch_size_and_truncation_is_counted(self):
        self.stop_reason = "max_tokens"
        chamadas = []

        def responder(itens):
            chamadas.append([i["id"] for i in itens])
            return [{"id": i["id"], "traducao": "ok"} for i in itens]

        dados, saida = self.rodar(responder, modelo="modelo-sem-preco", lote=1)
        self.assertEqual(chamadas, [[1], [2]])
        self.assertEqual(dados["resumo"]["cortados_por_max_tokens"], 2)
        self.assertIsNone(dados["resumo"]["custo_usd"])
        self.assertEqual(dados["resumo"]["modelo"], "modelo-sem-preco")
        self.assertIn("lote 2/2: max_tokens", saida)

    def test_an_empty_sample_still_writes_a_zeroed_summary(self):
        dados, _saida = self.rodar(lambda itens: [], amostra=[])
        self.assertEqual(dados["resumo"]["uso_total"],
                         {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})
        self.assertEqual(dados["resumo"]["custo_usd"], 0.0)
        self.assertEqual((dados["resumo"]["requisicoes"], dados["resumo"]["segundos"]), (0, 0))
        self.assertEqual((dados["requisicoes"], dados["resultados"]), ([], []))


class PastaTemporaria(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for nome, valor in (("PASTA", Path(self.tmp.name) / "piloto"), ("BANCO", Path(self.tmp.name) / "banco.db")):
            self.addCleanup(setattr, piloto, nome, getattr(piloto, nome))
            setattr(piloto, nome, valor)

    def capturar(self, funcao, *args):
        import contextlib
        import io
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            funcao(*args)
        return saida.getvalue()


class AmostrarTests(PastaTemporaria):
    def banco(self, arquivos):
        import sqlite3
        conn = sqlite3.connect(piloto.BANCO)
        conn.executescript("""
            CREATE TABLE comments (id INTEGER PRIMARY KEY, original_comment TEXT, translated_comment TEXT,
                                   verified INTEGER, source_language TEXT, target_language TEXT);
            CREATE TABLE comment_history (id INTEGER PRIMARY KEY, comment_id INTEGER, created_at TEXT,
                                          previous_translation TEXT, action TEXT);
            CREATE TABLE occurrences (source_file TEXT);
        """)
        conn.executemany("INSERT INTO comments VALUES (?, ?, ?, ?, ?, ?)", [
            (1, "and Black is fine after", "humano1", 1, "en", "pt"),
            (2, "x" * 300, "atual2", 0, "en", "pt"),
            (3, ", A. Karpov-B. Kasparov, Linares 1993.", "atual3", 0, "en", "pt"),
            (4, "and fine after", "outro par", 0, "en", "es"),
            (5, "Nothing special.", None, 0, "en", "pt"),
        ])
        conn.executemany("INSERT INTO comment_history VALUES (?, ?, ?, ?, ?)", [
            (1, 1, "2026-07-01 10:00:00", "maquina1", "verify"),
            (2, 1, "2026-07-02 10:00:00", "segunda", "edit"),
            (3, 3, "2026-08-01 09:00:00", None, "edit"),
        ])
        conn.executemany("INSERT INTO occurrences VALUES (?)", [(a,) for a in arquivos])
        conn.commit()
        conn.close()

    def test_the_sample_comes_from_the_database_with_context_and_summary(self):
        pgn = Path(self.tmp.name) / "livro.pgn"
        pgn.write_text("1. e4 e5 2. Nf3 {and Black is fine after} 2... Nc6 *\n", encoding="utf-8")
        ausente = str(Path(self.tmp.name) / "sumiu.pgn")
        self.banco([str(pgn), ausente])
        saida = self.capturar(piloto.amostrar, None)
        amostra = json.loads((piloto.PASTA / "amostra.json").read_text(encoding="utf-8"))
        comum = {"verificada": False, "primeira_acao": None}
        self.assertEqual(amostra, [
            {"id": 1, "original": "and Black is fine after", "google": "maquina1", "humano": "humano1", "julgada": True,
             "primeira_acao": "verify", "verificada": True, "estrato": "preposicao",
             "lance_anterior": "2. Nf3", "lance_seguinte": "2... Nc6"},
            {"id": 3, "original": ", A. Karpov-B. Kasparov, Linares 1993.", "google": "atual3", "humano": "atual3",
             "julgada": False, **comum, "primeira_acao": "edit", "estrato": "citacao", "lance_anterior": "", "lance_seguinte": ""},
            {"id": 2, "original": "x" * 300, "google": "atual2", "humano": "atual2", "julgada": False, **comum,
             "estrato": "longo", "lance_anterior": "", "lance_seguinte": ""},
        ])
        self.assertEqual(saida, (
            f"[aviso] PGN nao encontrado, sem contexto de lances: {ausente}\n"
            f"3 comentarios em {piloto.PASTA / 'amostra.json'}\n"
            "  por estrato: {'preposicao': 1, 'citacao': 1, 'longo': 1}\n"
            "  julgadas por humano: 1 (1 aceitas sem editar = 100 % — a regua do Google nesta amostra)\n"
            "  com contexto de lances: 1\n"))


def _item(cid, original, estrato, julgada=False, acao=None, humano=""):
    return {"id": cid, "original": original, "google": "g", "humano": humano, "julgada": julgada,
            "primeira_acao": acao, "estrato": estrato}


class AvaliarMotorTests(unittest.TestCase):
    def setUp(self):
        original = piloto.evaluate_translation_quality
        self.addCleanup(setattr, piloto, "evaluate_translation_quality", original)
        piloto.evaluate_translation_quality = lambda o, t, *_: [f"aviso {t[:1]}: detalhe"] if "!" in t else []

    def test_each_count_of_an_engine(self):
        amostra = [
            _item(1, "After 12.Nf3 it is fine.", "preposicao", julgada=True, acao="edit", humano="Depois de 12.Cf3  ok."),
            _item(2, "Black is fine after", "preposicao", julgada=True, acao="edit_verify", humano="outro texto"),
            _item(3, "long", "longo", julgada=True, acao="verify", humano="igual"),
            _item(4, "cited", "citacao"),
            _item(5, "fora do motor", "longo"),
        ]
        traducoes = {1: "Depois de 12.Cf3 ok.", 2: "A! as pretas", 3: "   ", 4: "B! 13.Bb5"}
        contagem = piloto.avaliar_motor(amostra, traducoes)
        semelhanca = piloto.similaridade("A! as pretas", "outro texto")
        self.assertEqual(contagem, {
            "itens": 4, "com_aviso_qa": 2, "ancora_divergente": 1, "vazias": 1,
            "avisos_mais_comuns": [("aviso A", 1), ("aviso B", 1)],
            "julgadas_editadas": 2, "iguais_ao_texto_do_humano": 1,
            "similaridade_media_com_o_humano": round((1.0 + semelhanca) / 2, 3),
            "por_estrato": {"preposicao": {"itens": 2, "com_aviso_qa": 1, "ancora_divergente": 0},
                            "citacao": {"itens": 1, "com_aviso_qa": 1, "ancora_divergente": 1},
                            "longo": {"itens": 1, "com_aviso_qa": 0, "ancora_divergente": 0}},
        })
        self.assertEqual(list(contagem), ["itens", "com_aviso_qa", "ancora_divergente", "vazias", "avisos_mais_comuns",
                                          "julgadas_editadas", "iguais_ao_texto_do_humano",
                                          "similaridade_media_com_o_humano", "por_estrato"])

    def test_without_edited_judged_lines_there_is_no_similarity(self):
        contagem = piloto.avaliar_motor([_item(1, "x", "longo")], {1: None})
        self.assertIsNone(contagem["similaridade_media_com_o_humano"])
        self.assertEqual(contagem["vazias"], 1)


RELATORIO_ESPERADO = (
    '# Piloto do modelo de linguagem — avaliacao automatica\n'
    '\n'
    'Amostra: 2 comentarios; 2 julgados por humano, dos quais 1 editados (a referencia da similaridade).\n'
    '\n'
    '| motor | itens | com aviso QA | ancora divergente | vazias | iguais ao humano (das editadas) | similaridade media |\n'
    '|---|---|---|---|---|---|---|\n'
    '| google | 2 | 0 | 0 | 0 | 0/1 | 0.0 |\n'
    '| google-hoje | 2 | 0 | 0 | 0 | 0/1 | 0.0 |\n'
    '| claude-opus-5 | 2 | 1 | 0 | 1 | 0/1 | 0.973 |\n'
    '| modelo-x | 2 | 1 | 0 | 1 | 0/1 | 0.973 |\n'
    '\n'
    '## google\n'
    '\n'
    'Por estrato (itens / com aviso QA / ancora divergente):\n'
    '- preposicao: 1 / 0 / 0\n'
    '- citacao: 0 / 0 / 0\n'
    '- longo: 1 / 0 / 0\n'
    '\n'
    'Avisos mais comuns:\n'
    '\n'
    '## google-hoje\n'
    '\n'
    'Por estrato (itens / com aviso QA / ancora divergente):\n'
    '- preposicao: 1 / 0 / 0\n'
    '- citacao: 0 / 0 / 0\n'
    '- longo: 1 / 0 / 0\n'
    '\n'
    'Avisos mais comuns:\n'
    '\n'
    '## claude-opus-5\n'
    '\n'
    'Por estrato (itens / com aviso QA / ancora divergente):\n'
    '- preposicao: 1 / 0 / 0\n'
    '- citacao: 0 / 0 / 0\n'
    '- longo: 1 / 1 / 0\n'
    '\n'
    'Avisos mais comuns:\n'
    '- 1x aviso A\n'
    '\n'
    '## modelo-x\n'
    '\n'
    'Por estrato (itens / com aviso QA / ancora divergente):\n'
    '- preposicao: 1 / 0 / 0\n'
    '- citacao: 0 / 0 / 0\n'
    '- longo: 1 / 1 / 0\n'
    '\n'
    'Avisos mais comuns:\n'
    '- 1x aviso A\n'
    '\n'
    '## Custo e mecanica — claude-opus-5 (2026-12-01 10:00)\n'
    '\n'
    '- requisicoes: 2 (1 reenvios individuais), 3.5 s no total\n'
    '- tokens: entrada 140 (cache lido 30, cache escrito 10), saida 40\n'
    '- por linha: 140 de entrada, 40 de saida\n'
    '- cache lido / entrada total: 21 %\n'
    '- lotes cortados por max_tokens: 1\n'
    '- custo: US$ 0.0123\n'
    '- sentinela ⟦n⟧: 1 falha(s) em 1 item(ns) mascarados\n'
    '- lances que fix_move_notation ainda corrigiu: 2\n'
    '- itens em que normalize_prose mudaria algo (artefatos do gtx?): 1\n'
    '- itens sem resposta: 1\n'
    '- problemas de lote: 2x id N faltou; 1x json invalido: x\n'
    '\n'
    '## Custo e mecanica — modelo-x (2026-12-01 10:00)\n'
    '\n'
    '- requisicoes: 2 (1 reenvios individuais), 3.5 s no total\n'
    '- tokens: entrada 140 (cache lido 30, cache escrito 10), saida 40\n'
    '- cache lido / entrada total: 21 %\n'
    '- lotes cortados por max_tokens: 1\n'
    '- custo: modelo sem preco na tabela\n'
    '- sentinela ⟦n⟧: 1 falha(s) em 1 item(ns) mascarados\n'
    '- lances que fix_move_notation ainda corrigiu: 2\n'
    '- itens em que normalize_prose mudaria algo (artefatos do gtx?): 1\n'
    '- itens sem resposta: 1\n'
    '\n'
    'A regua que decide nao esta aqui: e a leitura cega (`folha` e `apurar`). Google hoje: 64 % aceitas sem editar no banco de dev; barra do piloto: >= 80 %.\n'
)


class AvaliarTests(PastaTemporaria):
    def setUp(self):
        super().setUp()
        original = piloto.evaluate_translation_quality
        self.addCleanup(setattr, piloto, "evaluate_translation_quality", original)
        piloto.evaluate_translation_quality = lambda o, t, *_: [f"aviso {t[:1]}: detalhe"] if "!" in t else []
        piloto.PASTA.mkdir()
        amostra = [
            _item(1, "White plays [%cal Ra1h8] and wins.", "longo", julgada=True, acao="edit", humano="As brancas vencem."),
            _item(2, "Black is fine after", "preposicao", julgada=True, acao="verify"),
        ]
        (piloto.PASTA / "amostra.json").write_text(json.dumps(amostra), encoding="utf-8")
        uso = {"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 10}
        for modelo, custo, itens, problemas in (("claude-opus-5", 0.0123, 1, ["id 2 faltou", "id 17 faltou", "json invalido: x"]),
                                                 ("modelo-x", None, 0, [])):
            (piloto.PASTA / f"traducoes-{modelo}.json").write_text(json.dumps({
                "resumo": {"modelo": modelo, "quando": "2026-12-01 10:00", "itens": itens, "requisicoes": 2, "reenvios": 1,
                           "cortados_por_max_tokens": 1, "uso_total": uso, "custo_usd": custo, "segundos": 3.5},
                "requisicoes": [{"problemas": problemas}],
                "resultados": [{"id": 1, "final": "As brancas! vencem.", "sentinela_ok": False, "lances_corrigidos": 2,
                                "prosa_mudaria": True},
                               {"id": 2, "final": "", "falhou": True}],
            }), encoding="utf-8")

    def test_the_report_prints_on_a_cp1252_console(self):
        """O console do Windows e cp1252, e "⟦n⟧" nao existe nele: o `print`
        do relatorio levantava `UnicodeEncodeError` depois de grava-lo."""
        import io
        console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict", newline="\n")
        original = sys.stdout
        sys.stdout = console
        try:
            piloto.main(["avaliar"])
            console.flush()
            impresso = console.buffer.getvalue().decode("cp1252")
        finally:
            sys.stdout = original
        self.assertIn("- sentinela ?n?: 1 falha(s)", impresso)
        self.assertTrue(impresso.endswith("gravado em piloto/relatorio.md\n"))

    def test_the_report_is_written_and_printed(self):
        saida = self.capturar(piloto.avaliar, None)
        relatorio = (piloto.PASTA / "relatorio.md").read_text(encoding="utf-8")
        self.assertEqual(relatorio, RELATORIO_ESPERADO)
        self.assertEqual(saida, relatorio + "\ngravado em piloto/relatorio.md\n")


class ApurarTests(PastaTemporaria):
    def test_the_filled_sheet_is_tallied_by_engine(self):
        piloto.PASTA.mkdir()
        # Como o Excel a devolve: BOM, `;`, e um original com `;` e quebra de linha dentro.
        (piloto.PASTA / "folha-cega-modelo-x.csv").write_text(
            "n;id;original;traducao_A;traducao_B;aceito_A;aceito_B;melhor\n"
            '1;10;"one; two\nthree";a;b;S;N;A\n'
            "2;11;o;a;b; s ;S;b\n"
            "3;12;o;a;b;S;N;=\n"
            "4;13;o;a;b;;;\n",
            encoding="utf-8-sig",
        )
        lados = {"1": ("modelo-x", "google-hoje"), "2": ("google-hoje", "modelo-x"),
                 "3": ("google-hoje", "modelo-x"), "4": ("modelo-x", "outro")}
        (piloto.PASTA / "gabarito-modelo-x.json").write_text(
            json.dumps({n: {"A": a, "B": b} for n, (a, b) in lados.items()}), encoding="utf-8")
        saida = self.capturar(piloto.main, ["apurar", "--modelo", "modelo-x"])
        self.assertEqual(saida, (
            "Leitura cega — 4 linhas\n"
            "  modelo-x: 2/3 aceitas sem editar = 67 %; preferido em 2 linha(s)\n"
            "  google-hoje: 2/3 aceitas sem editar = 67 %; preferido em 0 linha(s)\n"
            "  outro: 0/0 aceitas sem editar = nan %; preferido em 0 linha(s)\n"
            "Barra de 28.7: >= 80 % aceitas sem editar (Google hoje: 64 % no banco de dev).\n"
        ))

    def test_without_the_sheet_the_command_stops_and_names_it(self):
        with self.assertRaises(SystemExit) as parada:
            self.capturar(piloto.main, ["apurar", "--modelo", "modelo-x"])
        self.assertEqual(parada.exception.code, f"Falta {piloto.PASTA / 'folha-cega-modelo-x.csv'}.")


class SortearTests(unittest.TestCase):
    def test_the_draw_is_reproducible_and_each_stratum_takes_its_quota(self):
        linhas = [linha(n, f"move {n} after") for n in range(10)]
        linhas += [linha(100 + n, "y" * 300, julgada=n % 2 == 0) for n in range(6)]
        estratos = (("preposicao", 3), ("longo", 4))
        amostra = piloto.sortear_estratificado(linhas, estratos=estratos, semente=7)
        self.assertEqual(amostra, piloto.sortear_estratificado(linhas, estratos=estratos, semente=7))
        self.assertEqual([a["estrato"] for a in amostra], ["preposicao"] * 3 + ["longo"] * 4)
        self.assertEqual([a["julgada"] for a in amostra[3:]], [True, True, True, False])
        import random
        sorteio = random.Random(7)
        julgadas = list(linhas[:10])
        sorteio.shuffle(julgadas)
        sorteio.shuffle([])
        longas_julgadas, longas_outras = linhas[10::2], linhas[11::2]
        sorteio.shuffle(longas_julgadas)
        sorteio.shuffle(longas_outras)
        esperado = julgadas[:3] + longas_julgadas + longas_outras[:1]
        self.assertEqual([a["id"] for a in amostra], [l["id"] for l in esperado])


if __name__ == "__main__":
    unittest.main()
