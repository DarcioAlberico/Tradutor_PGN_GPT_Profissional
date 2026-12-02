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


def select_stratified_samples(samples, stratum, count, *, seed=None):
    """Sorteia uma cota por combinação observada de valores dos estratos."""
    names = [stratum] if isinstance(stratum, str) else stratum
    if (not isinstance(samples, list) or not samples or not isinstance(names, list)
            or not names or any(not isinstance(name, str) or not name.strip() for name in names)
            or len(set(names)) != len(names) or type(count) is not int or count < 1):
        raise ValueError("Informe amostras, um estrato e uma quantidade positiva.")
    groups = defaultdict(list)
    for index, sample in enumerate(samples):
        strata = sample.get("estratos") if isinstance(sample, dict) else None
        values = tuple(strata.get(name) for name in names) if isinstance(strata, dict) else ()
        if len(values) != len(names) or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Todas as amostras precisam do estrato informado.")
        groups[values].append(index)
    if any(len(indices) < count for indices in groups.values()):
        raise ValueError("Há estrato com menos exemplos do que a quantidade solicitada.")
    rng = random.SystemRandom() if seed is None else random.Random(seed)
    selected = sorted(index for value in sorted(groups) for index in rng.sample(groups[value], count))
    return [samples[index] for index in selected]


def inspect_sample_strata(samples, *, intersection=None):
    """Conta rótulos e ausências sem incluir originais ou traduções."""
    if not isinstance(samples, list) or not samples:
        raise ValueError("Forneça uma lista não vazia de amostras.")
    counts = defaultdict(lambda: defaultdict(int))
    originals = Counter()
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("Cada amostra deve ser um objeto.")
        original = sample.get("original")
        if not isinstance(original, str) or not original.strip():
            raise ValueError("Cada amostra exige original não vazio.")
        originals[original] += 1
        strata = sample.get("estratos", {})
        if (not isinstance(strata, dict) or
                any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip()
                    for k, v in strata.items())):
            raise ValueError("Estratos devem associar nomes a valores textuais não vazios.")
        for name, value in strata.items():
            counts[name][value] += 1
    report = {"total": len(samples), "originais_distintos": len(originals),
              "amostras_com_original_repetido": sum(n for n in originals.values() if n > 1),
              "ocorrencias_adicionais": sum(n - 1 for n in originals.values()),
              "estratos": {name: dict(values) for name, values in counts.items()},
              "ausentes": {name: len(samples) - sum(values.values()) for name, values in counts.items()}}
    if intersection is not None:
        if (not isinstance(intersection, list) or not intersection or
                any(not isinstance(name, str) or not name.strip() for name in intersection) or
                len(set(intersection)) != len(intersection) or
                any(name not in counts or report["ausentes"][name] for name in intersection)):
            raise ValueError("Cada estrato do cruzamento deve existir em todas as amostras e não se repetir.")
        combinations = Counter(tuple(sample["estratos"][name] for name in intersection) for sample in samples)
        report["cruzamento"] = {
            "estratos": intersection,
            "observadas": [{"valores": list(values), "total": count}
                           for values, count in sorted(combinations.items())],
            "combinacoes_ausentes": math.prod(len(counts[name]) for name in intersection) - len(combinations),
        }
    return report


def blind_progress(blind):
    """Conta decisões sem acesso à chave; não autentica as fichas."""
    if (not isinstance(blind, dict) or blind.get("versao") != 1 or
            not isinstance(blind.get("experimento"), str) or not blind["experimento"] or
            not isinstance(blind.get("fichas"), list) or not blind["fichas"]):
        raise ValueError("Fichas inválidas.")
    seen = set()
    completed = 0
    for card in blind["fichas"]:
        if (not isinstance(card, dict) or not isinstance(card.get("id"), str) or
                not card["id"] or card["id"] in seen or "aceita" not in card or
                (card["aceita"] is not None and type(card["aceita"]) is not bool)):
            raise ValueError("Ficha repetida ou decisão inválida.")
        seen.add(card["id"])
        completed += card["aceita"] is not None
    return {"total": len(seen), "avaliadas": completed, "pendentes": len(seen) - completed}


def prepare_evaluation(samples, *, seed=None):
    if not isinstance(samples, list) or not samples:
        raise ValueError("Forneça uma lista não vazia de amostras.")
    cards, mapping = [], {}
    experiment = secrets.token_hex(16)
    rng = random.SystemRandom() if seed is None else random.Random(seed)
    for pair, sample in enumerate(samples):
        if not isinstance(sample, dict):
            raise ValueError("Cada amostra deve ser um objeto.")
        if any(not isinstance(sample.get(name), str) or not sample[name].strip()
               for name in ("original", "a", "b")):
            raise ValueError("Cada amostra exige original, a e b não vazios.")
        strata = sample.get("estratos", {})
        if (not isinstance(strata, dict) or
                any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip()
                    for k, v in strata.items())):
            raise ValueError("Estratos devem associar nomes a valores textuais não vazios.")
        for engine in ("a", "b"):
            card_id = secrets.token_hex(16)
            while card_id in mapping:
                card_id = secrets.token_hex(16)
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


def _summarize(pairs):
    complete = [(pair["a"], pair["b"]) for pair in pairs
                if pair["a"] is not None and pair["b"] is not None]
    n = len(complete)
    accepted_a = sum(a for a, _ in complete)
    accepted_b = sum(b for _, b in complete)
    difference = (accepted_a - accepted_b) / n if n else None
    # Cada diferença pareada está em [-1, 1]; Hoeffding dá cobertura
    # conservadora sem supor distribuição normal ou pares discordantes.
    margin = math.sqrt(2 * math.log(40) / n) if n else None

    def metrics(accepted):
        return {"aceitas": accepted, "total": n, "taxa": accepted / n if n else None,
                "intervalo_wilson_95": wilson_interval(accepted, n)}

    return {"pares_completos": n, "pares_pendentes": len(pairs) - n,
            "a": metrics(accepted_a), "b": metrics(accepted_b),
            "ambos_aceitos": sum(a and b for a, b in complete),
            "ambos_rejeitados": sum(not a and not b for a, b in complete),
            "fichas_avaliadas": sum(pair[engine] is not None for pair in pairs for engine in ("a", "b")),
            "fichas_pendentes": sum(pair[engine] is None for pair in pairs for engine in ("a", "b")),
            "so_a": sum(a and not b for a, b in complete),
            "so_b": sum(b and not a for a, b in complete),
            "diferenca_a_menos_b": difference,
            "intervalo_diferenca_pareada_95":
                [max(-1.0, difference - margin), min(1.0, difference + margin)] if n else None}


def evaluate(blind, key):
    if (not isinstance(blind, dict) or not isinstance(key, dict) or
            blind.get("versao") != 1 or key.get("versao") != 1 or
            not isinstance(blind.get("experimento"), str) or not blind["experimento"] or
            blind["experimento"] != key.get("experimento") or
            not isinstance(blind.get("fichas"), list) or not isinstance(key.get("fichas"), dict)):
        raise ValueError("Fichas ou chave incompatíveis.")
    mapping, seen, pairs = key["fichas"], set(), {}
    for card in blind["fichas"]:
        if not isinstance(card, dict) or not isinstance(card.get("id"), str):
            raise ValueError("Ficha inválida.")
        card_id = card["id"]
        if card_id in seen or card_id not in mapping:
            raise ValueError("Ficha repetida ou desconhecida.")
        seen.add(card_id)
        meta = mapping[card_id]
        if not isinstance(meta, dict):
            raise ValueError("Chave inválida.")
        original, translation, rating = card.get("original"), card.get("traducao"), card.get("aceita")
        if ("aceita" not in card or not isinstance(original, str) or not isinstance(translation, str) or
                _fingerprint(original, translation) != meta.get("hash") or
                (rating is not None and type(rating) is not bool)):
            raise ValueError("Texto alterado ou decisão inválida na ficha.")
        pair, engine, strata = meta.get("par"), meta.get("motor"), meta.get("estratos")
        if (type(pair) is not int or pair < 0 or engine not in ("a", "b") or
                not isinstance(strata, dict) or
                any(not isinstance(k, str) or not k or not isinstance(v, str) or not v for k, v in strata.items())):
            raise ValueError("Metadados inválidos na chave.")
        entry = pairs.setdefault(pair, {"estratos": strata})
        if entry["estratos"] != strata or engine in entry:
            raise ValueError("Par ou estratos inconsistentes na chave.")
        entry[engine] = rating
    if seen != set(mapping) or not pairs or any("a" not in p or "b" not in p for p in pairs.values()):
        raise ValueError("Fichas incompletas ou chave inconsistente.")
    groups = defaultdict(lambda: defaultdict(list))
    for pair in pairs.values():
        for name, value in pair["estratos"].items():
            groups[name][value].append(pair)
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


def main(argv=None):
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
    args = parser.parse_args(argv)
    try:
        if args.command == "preparar":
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
        elif args.command == "inspecionar":
            print(json.dumps(inspect_sample_strata(_read_json(args.amostras), intersection=args.estrato), ensure_ascii=True, indent=2))
        elif args.command == "progresso":
            print(json.dumps(blind_progress(_read_json(args.cego)), ensure_ascii=True, indent=2))
        else:
            print(json.dumps(evaluate(_read_json(args.cego), _read_json(args.chave)), ensure_ascii=True, indent=2))
    except (OSError, ValueError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
