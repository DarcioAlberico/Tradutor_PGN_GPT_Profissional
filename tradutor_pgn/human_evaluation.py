"""Preparação e análise local de uma avaliação humana pareada e cega."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import random
import secrets
import sys


def _fingerprint(original, translation):
    data = json.dumps([original, translation], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _filled(value):
    """Texto com algo além de espaços."""
    return isinstance(value, str) and bool(value.strip())


def _valid_strata(strata):
    """Estratos das amostras: nomes e valores textuais não vazios."""
    return isinstance(strata, dict) and all(_filled(k) and _filled(v) for k, v in strata.items())


def _distinct_names(names):
    """Lista não vazia de nomes preenchidos, sem repetição."""
    return (isinstance(names, list) and bool(names) and all(_filled(name) for name in names)
            and len(set(names)) == len(names))


def _valid_rating(rating):
    return rating is None or type(rating) is bool


def _strata_values(sample, names):
    strata = sample.get("estratos") if isinstance(sample, dict) else None
    return tuple(strata.get(name) for name in names) if isinstance(strata, dict) else ()


def _group_by_strata(samples, names):
    """Índices das amostras por combinação de valores dos estratos `names`."""
    groups = defaultdict(list)
    for index, sample in enumerate(samples):
        values = _strata_values(sample, names)
        if len(values) != len(names) or not all(_filled(value) for value in values):
            raise ValueError("Todas as amostras precisam do estrato informado.")
        groups[values].append(index)
    return groups


def select_stratified_samples(samples, stratum, count, *, seed=None):
    """Sorteia uma cota por combinação observada de valores dos estratos."""
    names = [stratum] if isinstance(stratum, str) else stratum
    if not _valid_selection(samples, names, count):
        raise ValueError("Informe amostras, um estrato e uma quantidade positiva.")
    groups = _group_by_strata(samples, names)
    if any(len(indices) < count for indices in groups.values()):
        raise ValueError("Há estrato com menos exemplos do que a quantidade solicitada.")
    return [samples[index] for index in _draw(groups, count, seed)]


def _valid_selection(samples, names, count):
    return (isinstance(samples, list) and bool(samples) and _distinct_names(names)
            and type(count) is int and count >= 1)


def _draw(groups, count, seed):
    """`count` índices de cada grupo, sorteados em ordem fixa de grupo e devolvidos em ordem."""
    rng = random.SystemRandom() if seed is None else random.Random(seed)
    return sorted(index for value in sorted(groups) for index in rng.sample(groups[value], count))


def inspect_sample_strata(samples, *, intersection=None):
    """Conta rótulos e ausências sem incluir originais ou traduções."""
    if not isinstance(samples, list) or not samples:
        raise ValueError("Forneça uma lista não vazia de amostras.")
    counts, originals = _count_strata(samples)
    report = _strata_report(len(samples), counts, originals)
    if intersection is not None:
        report["cruzamento"] = _intersection_report(samples, intersection, counts, report["ausentes"])
    return report


def _count_strata(samples):
    """Contagem de cada valor de cada estrato, e de cada original."""
    counts = defaultdict(lambda: defaultdict(int))
    originals = Counter()
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("Cada amostra deve ser um objeto.")
        original = sample.get("original")
        if not _filled(original):
            raise ValueError("Cada amostra exige original não vazio.")
        originals[original] += 1
        strata = sample.get("estratos", {})
        if not _valid_strata(strata):
            raise ValueError("Estratos devem associar nomes a valores textuais não vazios.")
        for name, value in strata.items():
            counts[name][value] += 1
    return counts, originals


def _strata_report(total, counts, originals):
    return {"total": total, "originais_distintos": len(originals),
            "amostras_com_original_repetido": sum(n for n in originals.values() if n > 1),
            "ocorrencias_adicionais": sum(n - 1 for n in originals.values()),
            "estratos": {name: dict(values) for name, values in counts.items()},
            "ausentes": {name: total - sum(values.values()) for name, values in counts.items()}}


def _intersection_report(samples, intersection, counts, absent):
    if not (_distinct_names(intersection)
            and all(name in counts and not absent[name] for name in intersection)):
        raise ValueError("Cada estrato do cruzamento deve existir em todas as amostras e não se repetir.")
    combinations = Counter(tuple(sample["estratos"][name] for name in intersection) for sample in samples)
    return {
        "estratos": intersection,
        "observadas": [{"valores": list(values), "total": count}
                       for values, count in sorted(combinations.items())],
        "combinacoes_ausentes": math.prod(len(counts[name]) for name in intersection) - len(combinations),
    }


def blind_progress(blind):
    """Conta decisões sem acesso à chave; não autentica as fichas."""
    if not (isinstance(blind, dict) and blind.get("versao") == 1 and
            isinstance(blind.get("experimento"), str) and blind["experimento"] and
            isinstance(blind.get("fichas"), list) and blind["fichas"]):
        raise ValueError("Fichas inválidas.")
    seen = set()
    completed = 0
    for card in blind["fichas"]:
        if not _new_decision(card, seen):
            raise ValueError("Ficha repetida ou decisão inválida.")
        seen.add(card["id"])
        completed += card["aceita"] is not None
    return {"total": len(seen), "avaliadas": completed, "pendentes": len(seen) - completed}


def _new_decision(card, seen):
    """Ficha com id ainda não visto e decisão vazia, aceita ou recusada."""
    return (isinstance(card, dict) and isinstance(card.get("id"), str) and bool(card["id"])
            and card["id"] not in seen and "aceita" in card and _valid_rating(card["aceita"]))


def _checked_pair_strata(sample):
    """Os estratos de uma amostra de par, depois de conferir os três textos."""
    if not isinstance(sample, dict):
        raise ValueError("Cada amostra deve ser um objeto.")
    if not all(_filled(sample.get(name)) for name in ("original", "a", "b")):
        raise ValueError("Cada amostra exige original, a e b não vazios.")
    strata = sample.get("estratos", {})
    if not _valid_strata(strata):
        raise ValueError("Estratos devem associar nomes a valores textuais não vazios.")
    return strata


def _new_card_id(mapping):
    card_id = secrets.token_hex(16)
    while card_id in mapping:
        card_id = secrets.token_hex(16)
    return card_id


def prepare_evaluation(samples, *, seed=None):
    if not isinstance(samples, list) or not samples:
        raise ValueError("Forneça uma lista não vazia de amostras.")
    cards, mapping = [], {}
    experiment = secrets.token_hex(16)
    rng = random.SystemRandom() if seed is None else random.Random(seed)
    for pair, sample in enumerate(samples):
        strata = _checked_pair_strata(sample)
        for engine in ("a", "b"):
            card_id = _new_card_id(mapping)
            original, translation = sample["original"], sample[engine]
            cards.append({"id": card_id, "original": original, "traducao": translation, "aceita": None})
            mapping[card_id] = {"par": pair, "motor": engine, "estratos": dict(strata),
                                "hash": _fingerprint(original, translation)}
    rng.shuffle(cards)
    return ({"versao": 1, "experimento": experiment, "fichas": cards},
            {"versao": 1, "experimento": experiment, "fichas": mapping})


def wilson_interval(successes, total):
    if not 0 <= successes <= total:
        raise ValueError("Contagem inválida.")
    if total == 0:
        return None
    z = 1.959963984540054
    fraction = successes / total
    denominator = 1 + z * z / total
    center = (fraction + z * z / (2 * total)) / denominator
    margin = z * math.sqrt((fraction * (1 - fraction) + z * z / (4 * total)) / total) / denominator
    return [max(0.0, center - margin), min(1.0, center + margin)]


def _acceptance(accepted, n):
    return {"aceitas": accepted, "total": n, "taxa": accepted / n if n else None,
            "intervalo_wilson_95": wilson_interval(accepted, n)}


def _paired_difference(accepted_a, accepted_b, n):
    """`(diferença A - B, intervalo de 95%)`, ou `(None, None)` sem pares completos."""
    if not n:
        return None, None
    difference = (accepted_a - accepted_b) / n
    # Cada diferença pareada está em [-1, 1]; Hoeffding dá cobertura
    # conservadora sem supor distribuição normal ou pares discordantes.
    margin = math.sqrt(2 * math.log(40) / n)
    return difference, [max(-1.0, difference - margin), min(1.0, difference + margin)]


def _agreement(complete):
    """`(ambos aceitos, ambos rejeitados, só A, só B)` entre os pares completos."""
    return (sum(a and b for a, b in complete), sum(not a and not b for a, b in complete),
            sum(a and not b for a, b in complete), sum(b and not a for a, b in complete))


def _card_counts(pairs):
    """`(fichas avaliadas, fichas pendentes)`, contando as duas de cada par."""
    ratings = [pair[engine] for pair in pairs for engine in ("a", "b")]
    return sum(rating is not None for rating in ratings), sum(rating is None for rating in ratings)


def _summarize(pairs):
    complete = [(pair["a"], pair["b"]) for pair in pairs
                if pair["a"] is not None and pair["b"] is not None]
    n = len(complete)
    accepted_a = sum(a for a, _ in complete)
    accepted_b = sum(b for _, b in complete)
    difference, interval = _paired_difference(accepted_a, accepted_b, n)
    both_accepted, both_rejected, only_a, only_b = _agreement(complete)
    evaluated, pending = _card_counts(pairs)
    return {"pares_completos": n, "pares_pendentes": len(pairs) - n,
            "a": _acceptance(accepted_a, n), "b": _acceptance(accepted_b, n),
            "ambos_aceitos": both_accepted, "ambos_rejeitados": both_rejected,
            "fichas_avaliadas": evaluated, "fichas_pendentes": pending,
            "so_a": only_a, "so_b": only_b,
            "diferenca_a_menos_b": difference,
            "intervalo_diferenca_pareada_95": interval}


def _compatible(blind, key):
    """Fichas e chave da mesma versão e do mesmo experimento."""
    return (isinstance(blind, dict) and isinstance(key, dict) and
            blind.get("versao") == 1 and key.get("versao") == 1 and
            isinstance(blind.get("experimento"), str) and bool(blind["experimento"]) and
            blind["experimento"] == key.get("experimento") and
            isinstance(blind.get("fichas"), list) and isinstance(key.get("fichas"), dict))


def _known_card_id(card, mapping, seen):
    if not isinstance(card, dict) or not isinstance(card.get("id"), str):
        raise ValueError("Ficha inválida.")
    card_id = card["id"]
    if card_id in seen or card_id not in mapping:
        raise ValueError("Ficha repetida ou desconhecida.")
    return card_id


def _checked_rating(card, meta):
    """A decisão da ficha, depois de conferir que o texto é o que a chave registrou."""
    original, translation, rating = card.get("original"), card.get("traducao"), card.get("aceita")
    if not ("aceita" in card and isinstance(original, str) and isinstance(translation, str) and
            _fingerprint(original, translation) == meta.get("hash") and _valid_rating(rating)):
        raise ValueError("Texto alterado ou decisão inválida na ficha.")
    return rating


def _checked_meta(meta):
    """`(par, motor, estratos)` da chave. Aqui basta o texto não ser vazio: espaço vale."""
    pair, engine, strata = meta.get("par"), meta.get("motor"), meta.get("estratos")
    if not (type(pair) is int and pair >= 0 and engine in ("a", "b") and _key_strata(strata)):
        raise ValueError("Metadados inválidos na chave.")
    return pair, engine, strata


def _key_strata(strata):
    return isinstance(strata, dict) and all(
        isinstance(k, str) and k and isinstance(v, str) and v for k, v in strata.items())


def _complete_pairs(seen, mapping, pairs):
    return seen == set(mapping) and bool(pairs) and all("a" in p and "b" in p for p in pairs.values())


def _pairs_from_cards(cards, mapping):
    """Par -> estratos e decisão de cada motor, conferindo cada ficha contra a chave."""
    seen, pairs = set(), {}
    for card in cards:
        card_id = _known_card_id(card, mapping, seen)
        seen.add(card_id)
        meta = mapping[card_id]
        if not isinstance(meta, dict):
            raise ValueError("Chave inválida.")
        rating = _checked_rating(card, meta)
        pair, engine, strata = _checked_meta(meta)
        entry = pairs.setdefault(pair, {"estratos": strata})
        if entry["estratos"] != strata or engine in entry:
            raise ValueError("Par ou estratos inconsistentes na chave.")
        entry[engine] = rating
    if not _complete_pairs(seen, mapping, pairs):
        raise ValueError("Fichas incompletas ou chave inconsistente.")
    return pairs


def _group_pairs(pairs):
    groups = defaultdict(lambda: defaultdict(list))
    for pair in pairs.values():
        for name, value in pair["estratos"].items():
            groups[name][value].append(pair)
    return groups


def evaluate(blind, key):
    if not _compatible(blind, key):
        raise ValueError("Fichas ou chave incompatíveis.")
    pairs = _pairs_from_cards(blind["fichas"], key["fichas"])
    groups = _group_pairs(pairs)
    warnings = []
    if "selecao" in key:
        warnings.append("O resultado global é não ponderado; o sorteio por estratos não garante representatividade.")
    return {"avisos": warnings, "global": _summarize(pairs.values()),
            "estratos": {name: {value: _summarize(items) for value, items in values.items()}
                         for name, values in groups.items()}}


def _read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _write_new_pair(blind_path, key_path, blind, key):
    if os.path.normcase(os.path.abspath(blind_path)) == os.path.normcase(os.path.abspath(key_path)):
        raise ValueError("Os arquivos de fichas e chave devem ser diferentes.")
    created = []
    try:
        for path, data in ((blind_path, blind), (key_path, key)):
            with open(path, "x", encoding="utf-8", newline="\n") as stream:
                identity = os.fstat(stream.fileno())
                created.append((path, identity.st_dev, identity.st_ino))
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
    except (OSError, ValueError):
        for path, dev, ino in created:
            try:
                current = os.stat(path, follow_symlinks=False)
                if (current.st_dev, current.st_ino) == (dev, ino):
                    os.unlink(path)
            except OSError:
                pass
        raise


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("preparar", help="cria fichas cegas e chave separada")
    prepare.add_argument("amostras", type=Path)
    prepare.add_argument("cego", type=Path)
    prepare.add_argument("chave", type=Path)
    prepare.add_argument("--estrato", action="append", help="estrato para o sorteio; pode ser repetido")
    prepare.add_argument("--por-estrato", type=int, help="quantidade por valor do estrato")
    prepare.add_argument("--semente", type=int, help="semente reproduzível para a seleção")
    report = commands.add_parser("relatorio", help="analisa decisões das fichas")
    report.add_argument("cego", type=Path)
    report.add_argument("chave", type=Path)
    inspect = commands.add_parser("inspecionar", help="conta os estratos sem exibir os textos")
    inspect.add_argument("amostras", type=Path)
    inspect.add_argument("--estrato", action="append", help="inclui cruzamento dos estratos informados")
    progress = commands.add_parser("progresso", help="conta decisões sem precisar da chave")
    progress.add_argument("cego", type=Path)
    return parser


def _prepare_command(args):
    samples = _read_json(args.amostras)
    if (args.estrato is None) != (args.por_estrato is None):
        raise ValueError("Use --estrato e --por-estrato juntos.")
    if args.estrato is None and args.semente is not None:
        raise ValueError("--semente exige seleção por estrato.")
    population = len(samples) if isinstance(samples, list) else None
    if args.estrato is not None:
        samples = select_stratified_samples(samples, args.estrato, args.por_estrato, seed=args.semente)
    blind, key = prepare_evaluation(samples)
    if args.estrato is not None:
        key["selecao"] = {"estratos": args.estrato, "por_estrato": args.por_estrato,
                          "semente": args.semente, "populacao": population,
                          "selecionadas": len(samples)}
    _write_new_pair(args.cego, args.chave, blind, key)
    print(f"Criadas {len(blind['fichas'])} fichas. Guarde a chave separada do revisor.")


def _inspect_command(args):
    print(json.dumps(inspect_sample_strata(_read_json(args.amostras), intersection=args.estrato), ensure_ascii=True, indent=2))


def _progress_command(args):
    print(json.dumps(blind_progress(_read_json(args.cego)), ensure_ascii=True, indent=2))


def _report_command(args):
    print(json.dumps(evaluate(_read_json(args.cego), _read_json(args.chave)), ensure_ascii=True, indent=2))


_COMMANDS = {"preparar": _prepare_command, "inspecionar": _inspect_command,
             "progresso": _progress_command, "relatorio": _report_command}


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        _COMMANDS[args.command](args)
    except (OSError, ValueError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
