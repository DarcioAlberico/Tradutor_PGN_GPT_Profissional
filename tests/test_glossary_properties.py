"""Propriedades do glossario sob entradas geradas (REVISAO_GERAL RG-026).

Os outros testes do glossario fixam exemplos escolhidos a mao. Aqui as regras
sao sorteadas — com semente fixa, para a falha ser reproduzivel — e o que se
confere sao afirmacoes que precisam valer para QUALQUER glossario:

- precedencia: o vencedor que `glossary_conflicts` anuncia e o que a aplicacao
  produz (garantia S9), e a ordem do arquivo so decide empates (S3/S10);
- escopo: `scope_matches` e `scopes_overlap` concordam com a definicao escrita
  aqui, de forma independente (S11);
- caixa: o texto todo em maiusculas sai como a versao maiuscula do resultado;
- idempotencia: reaplicar regras cujas substituicoes nao contem padroes nao
  muda nada, e normalizar uma entrada ja normalizada tambem nao.

Sem dependencia nova: `random.Random(semente)` faz o papel do gerador. Cada
falha imprime a semente e o caso, que bastam para reproduzi-la.
"""

import itertools
import random
import tempfile
import unittest
from pathlib import Path

from tradutor_pgn.glossario import (
    GLOSSARY_RULE_AUTOMATIC,
    GLOSSARY_RULE_CLEANUP,
    GLOSSARY_RULE_CONTEXTS,
    GLOSSARY_RULE_SUGGESTION,
    apply_all_substitutions,
    case_adjusted_replacement,
    describe_glossary_conflict,
    filter_glossary_entries_by_type,
    glossary_conflicts,
    interactive_rules_from_entries,
    promote_glossary_rule,
    scope_matches,
    scopes_overlap,
)
from tradutor_pgn.glossary_catalog import (
    GlossaryCatalog,
    GlossaryEntryDraft,
    validate_entry_draft,
)

SEEDS = range(40)
CASES_PER_SEED = 25
PATTERN_WORDS = ["torre", "bispo", "cavalo", "dama", "peao", "rei"]
REPLACEMENT_WORDS = ["rook", "bishop", "knight", "queen", "pawn", "king", "castle"]
LANGUAGES = ["en", "pt", "it", "ru"]
RULE_TYPES = [GLOSSARY_RULE_SUGGESTION, GLOSSARY_RULE_AUTOMATIC, GLOSSARY_RULE_CLEANUP]


def _phrase(rng, words, max_words=2):
    return " ".join(rng.choice(words) for _ in range(rng.randint(1, max_words)))


def _cased(rng, text):
    return rng.choice([text, text.capitalize(), text.upper()])


def _scope(rng):
    origin = rng.choice(["", "", *LANGUAGES])
    target = rng.choice(["", "", *LANGUAGES])
    form = rng.randrange(3)
    if form == 0 or (not origin and not target):
        return target
    return f"{origin}>{target}"


def _expected_scope_match(scope, source, target):
    """A definicao de S11 escrita de novo, sem chamar a producao."""
    if target is None:
        return True
    origin, _, destination = scope.rpartition(">")
    return (not destination or destination == target) and (not origin or origin == source)


def _context_rules(entries, context_key):
    if context_key == "interactive":
        return interactive_rules_from_entries(entries)
    return filter_glossary_entries_by_type(entries, context_key)


class GlossaryPrecedencePropertyTests(unittest.TestCase):
    def test_announced_winner_is_what_the_rules_produce(self):
        """S9: para cada regra em disputa, o texto do proprio padrao recebe a
        substituicao da vencedora anunciada, em todo contexto em que ela esta."""
        checked = 0
        for seed in SEEDS:
            rng = random.Random(seed)
            for case in range(CASES_PER_SEED):
                base = rng.choice(PATTERN_WORDS)
                entries = [
                    (_cased(rng, base), rng.choice(REPLACEMENT_WORDS), rng.choice(RULE_TYPES),
                     rng.choice([0, 0, 0, 1, 2, -1]), "")
                    for _ in range(rng.randint(2, 5))
                ]
                checked += self._check_announcements(entries, f"semente={seed} caso={case}")
        self.assertGreater(checked, 200, "o gerador quase nao produziu conflitos")

    def _check_announcements(self, entries, label):
        """O anuncio contra a aplicacao, para TODA regra do glossario.

        Regra em disputa: cada contexto diz quem vence o texto do proprio
        padrao. Com padrao igual, a vencedora troca o texto inteiro; com padrao
        contido (curta priorizada), a regra anunciada como perdedora nao produz
        o que queria. Regra fora de `conflicts`: ela produz o que queria em todo
        contexto que a carrega — o detector nao pode calar uma perda.
        """
        checked = 0
        conflicts = glossary_conflicts(entries)
        for index, (text, replacement, rule_type, _priority, _scope) in enumerate(entries):
            own = case_adjusted_replacement(text, replacement)
            for key, _label, types in GLOSSARY_RULE_CONTEXTS:
                if rule_type not in types:
                    continue
                subset = [entry for entry in entries if entry[2] in types]
                produced = apply_all_substitutions(text, _context_rules(subset, key))
                context = next((c for c in conflicts[index]["contexts"] if c["key"] == key), None) \
                    if index in conflicts else None
                winner = index if context is None else context["winner"]
                message = f"{label} indice={index} contexto={key} entradas={entries}"
                if winner == index:
                    self.assertEqual(produced, own, message)
                elif entries[winner][0].casefold() == text.casefold():
                    self.assertEqual(produced, case_adjusted_replacement(text, entries[winner][1]), message)
                else:
                    self.assertNotEqual(produced, own, message)
                checked += 1
        return checked

    def test_contained_patterns_are_announced_exactly_when_they_lose(self):
        """S9 com padrao contido: frases que contem a mesma palavra, com
        prioridades sorteadas. Toda perda aparece, e nenhuma e inventada."""
        losses = 0
        for seed in SEEDS:
            rng = random.Random(seed)
            for case in range(CASES_PER_SEED):
                base = rng.choice(PATTERN_WORDS)
                entries = []
                canonical = rng.choice(REPLACEMENT_WORDS)
                for _ in range(rng.randint(2, 5)):
                    words = [base] + [rng.choice(PATTERN_WORDS) for _ in range(rng.randint(0, 2))]
                    rng.shuffle(words)
                    # Metade das vezes a substituicao e "a frase com a palavra
                    # trocada": e o caso redundante, em que a curta ja produz o
                    # que a longa queria e nao ha perda a anunciar.
                    replacement = rng.choice([
                        rng.choice(REPLACEMENT_WORDS),
                        " ".join(canonical if word == base else word for word in words),
                    ])
                    entries.append((" ".join(words), replacement,
                                    rng.choice(RULE_TYPES[:2]), rng.choice([0, 0, 1, 2, -1]),
                                    rng.choice(["", "", "pt", "it"])))
                if len({entry[0] for entry in entries}) < len(entries):
                    continue
                losses += sum(
                    1 for info in glossary_conflicts(entries).values()
                    for context in info["contexts"]
                    if entries[context["winner"]][0].casefold() != info["pattern"].casefold()
                )
                # Escopos so entram aqui pela sobreposicao; o par fixo en>pt
                # carrega globais e 'pt', e descarta 'it'.
                in_pair = [entry for entry in entries if entry[4] in ("", "pt")]
                self._check_announcements(in_pair, f"semente={seed} caso={case}")
        self.assertGreater(losses, 50, "o gerador quase nao produziu perdas por padrao contido")

    def test_a_prioritized_short_rule_that_kills_a_longer_one_is_announced(self):
        """O achado que esta bateria fez (REVISAO_GERAL RG-026): no glossario
        real, `Black` (prioridade 1) anulava seis regras como `de Black`."""
        entries = [("da torre", "da rook", GLOSSARY_RULE_SUGGESTION, 0, ""),
                   ("torre", "castle", GLOSSARY_RULE_SUGGESTION, 5, "")]
        self.assertEqual(apply_all_substitutions("da torre", interactive_rules_from_entries(entries)), "da castle")
        conflicts = glossary_conflicts(entries)
        self.assertEqual(set(conflicts), {0})
        self.assertEqual(conflicts[0]["group"], [0], "Manter esta nao pode apagar a regra curta")
        message = describe_glossary_conflict(entries, 0, conflicts)
        self.assertIn("'torre' -> 'castle'", message)
        self.assertIn("nunca é aplicada", message)
        promoted = promote_glossary_rule(entries, 0, conflicts)
        self.assertEqual(apply_all_substitutions("da torre", interactive_rules_from_entries(promoted)), "da rook")
        self.assertEqual(glossary_conflicts(promoted), {})

        redundant = [("da torre", "da castle", GLOSSARY_RULE_SUGGESTION, 0, ""),
                     ("torre", "castle", GLOSSARY_RULE_SUGGESTION, 5, "")]
        self.assertEqual(glossary_conflicts(redundant), {}, "a curta ja produz o que a longa queria")
        other_target = [("da torre", "da rook", GLOSSARY_RULE_SUGGESTION, 0, "it"),
                        ("torre", "castle", GLOSSARY_RULE_SUGGESTION, 5, "pt")]
        self.assertEqual(glossary_conflicts(other_target), {}, "escopos que nunca se cruzam")

    def test_file_order_only_breaks_ties(self):
        """S3/S10: com (prioridade, comprimento) distintos, a ordem da lista
        recebida nao muda o resultado."""
        for seed in SEEDS:
            rng = random.Random(seed)
            for case in range(CASES_PER_SEED):
                rules, keys = [], set()
                for _ in range(rng.randint(2, 6)):
                    orig = _phrase(rng, PATTERN_WORDS, 3)
                    priority = rng.choice([0, 0, 1, 2, -1])
                    if (priority, len(orig)) in keys:
                        continue
                    keys.add((priority, len(orig)))
                    rules.append((orig, rng.choice(REPLACEMENT_WORDS), priority))
                text = " ".join(_phrase(rng, PATTERN_WORDS, 4) for _ in range(3))
                expected = apply_all_substitutions(text, rules)
                shuffled = list(rules)
                rng.shuffle(shuffled)
                self.assertEqual(
                    apply_all_substitutions(text, shuffled), expected,
                    f"semente={seed} caso={case} regras={rules} texto={text!r}",
                )


class GlossaryScopePropertyTests(unittest.TestCase):
    PAIRS = [(source, target) for source in [None, *LANGUAGES] for target in [None, *LANGUAGES]]

    def test_scope_matches_follows_the_written_definition(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            for _ in range(CASES_PER_SEED):
                scope = _scope(rng)
                for source, target in self.PAIRS:
                    self.assertEqual(
                        scope_matches(scope, source, target),
                        _expected_scope_match(scope, source, target),
                        f"semente={seed} escopo={scope!r} par={source}>{target}",
                    )

    def test_loaded_rules_are_exactly_the_entries_in_scope(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            entries = [
                (f"padrao{i}", f"troca{i}", GLOSSARY_RULE_AUTOMATIC, 0, _scope(rng))
                for i in range(CASES_PER_SEED)
            ]
            for source, target in self.PAIRS:
                loaded = {rule[0] for rule in filter_glossary_entries_by_type(
                    entries, GLOSSARY_RULE_AUTOMATIC, source, target)}
                expected = {entry[0] for entry in entries
                            if _expected_scope_match(entry[4], source, target)}
                self.assertEqual(loaded, expected, f"semente={seed} par={source}>{target}")

    def test_overlap_means_some_language_pair_loads_both(self):
        """`scopes_overlap` e a pergunta "existe execucao com as duas regras?",
        respondida aqui pela forca bruta sobre os pares declarados."""
        targets = LANGUAGES
        for seed in SEEDS:
            rng = random.Random(seed)
            for _ in range(CASES_PER_SEED):
                a, b = _scope(rng), _scope(rng)
                together = any(
                    scope_matches(a, source, target) and scope_matches(b, source, target)
                    for source, target in itertools.product(LANGUAGES, targets)
                )
                self.assertEqual(scopes_overlap(a, b), together, f"semente={seed} a={a!r} b={b!r}")


class GlossaryCasePropertyTests(unittest.TestCase):
    def test_uppercase_text_gives_the_uppercase_result(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            for case in range(CASES_PER_SEED):
                rules = [(_phrase(rng, PATTERN_WORDS), rng.choice(REPLACEMENT_WORDS),
                          rng.choice([0, 1])) for _ in range(rng.randint(1, 4))]
                text = ", ".join(_phrase(rng, PATTERN_WORDS + ["e", "na"], 4) for _ in range(3))
                self.assertEqual(
                    apply_all_substitutions(text.upper(), rules),
                    apply_all_substitutions(text, rules).upper(),
                    f"semente={seed} caso={case} regras={rules} texto={text!r}",
                )

    def test_capitalized_match_capitalizes_the_replacement(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            for _ in range(CASES_PER_SEED):
                orig = _phrase(rng, PATTERN_WORDS)
                new = _phrase(rng, REPLACEMENT_WORDS)
                result = apply_all_substitutions(orig.capitalize(), [(orig, new)])
                self.assertEqual(result, new[:1].upper() + new[1:], f"semente={seed} {orig!r}->{new!r}")


class GlossaryIdempotencePropertyTests(unittest.TestCase):
    def test_reapplying_pattern_free_replacements_changes_nothing(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            for case in range(CASES_PER_SEED):
                rules = [(_phrase(rng, PATTERN_WORDS), _phrase(rng, REPLACEMENT_WORDS),
                          rng.choice([0, 1])) for _ in range(rng.randint(1, 5))]
                text = " ".join(_cased(rng, _phrase(rng, PATTERN_WORDS, 3)) for _ in range(3))
                once = apply_all_substitutions(text, rules)
                self.assertEqual(
                    apply_all_substitutions(once, rules), once,
                    f"semente={seed} caso={case} regras={rules} texto={text!r}",
                )

    def test_validating_a_validated_draft_changes_nothing(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            for _ in range(CASES_PER_SEED):
                pad = lambda value: rng.choice(["", " ", "\t", "  "]) + value + rng.choice(["", " ", "\n"])  # noqa: E731
                draft = GlossaryEntryDraft(
                    pad(_phrase(rng, PATTERN_WORDS)), pad(_phrase(rng, REPLACEMENT_WORDS)),
                    rng.choice(RULE_TYPES), pad(rng.choice(["", "*", "pt", "en>pt", "*>it"])),
                    rng.choice([0, 3, -2]),
                )
                once = validate_entry_draft(draft)
                self.assertEqual(validate_entry_draft(once), once, f"semente={seed} {draft!r}")

    def test_deduplicating_twice_keeps_the_same_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            catalog = GlossaryCatalog(str(Path(folder) / "catalog.db"))
            catalog.initialize()
            rng = random.Random(7)
            for _ in range(60):
                try:
                    catalog.add(GlossaryEntryDraft(_phrase(rng, PATTERN_WORDS), rng.choice(REPLACEMENT_WORDS),
                                                   rng.choice(RULE_TYPES), rng.choice(["", "pt"])),
                                catalog.list_entries().catalog_revision)
                except Exception:  # identidade repetida: o indice unico recusa
                    continue
            first = catalog.deduplicate(catalog.list_entries().catalog_revision).snapshot
            second = catalog.deduplicate(first.catalog_revision).snapshot

            def content(snapshot):
                return [(e.stable_id, e.original_text, e.replacement_text, e.rule_type, e.scope,
                         e.priority, e.position, e.revision) for e in snapshot.entries]

            self.assertEqual(content(second), content(first))


if __name__ == "__main__":
    unittest.main()
