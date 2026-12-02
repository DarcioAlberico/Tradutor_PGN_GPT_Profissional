"""Gate de regressão grande dos benchmarks (RG-040), para o CI.

Roda os quatro benchmarks em tamanho pequeno e compara a MEDIANA de cada
cenário com o teto de `orcamento-ci.json`. Os tetos são ~15× a medição local
de referência (ou um piso fixo nos cenários de milissegundos): um runner mais
lento ou ruidoso não quebra o build; uma regressão de ordem de grandeza, sim.
Microvariações não são o alvo — para elas compare relatórios na mesma máquina.

    uv run --locked python -m benchmarks.gate [--samples 5] [--json saida.json]

Sai com 1 se algum cenário passar do teto, imprimindo a tabela.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from benchmarks import glossary_matching, pgn_extraction, pgn_generation, translation_database

BUDGET_PATH = Path(__file__).with_name("orcamento-ci.json")
MIB = 1024 * 1024


def run_scenarios(samples: int) -> dict[str, float]:
    """Mediana em segundos de cada cenário, pelo nome do orçamento."""
    medianas: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="pgn-benchmark-gate-") as directory:
        pasta = Path(directory)
        medianas["pgn_extraction_1mib"] = pgn_extraction.measure(
            pasta / "extracao.pgn", MIB, samples)["median_seconds"]
        geracao = pasta / "geracao"
        geracao.mkdir()
        medianas["pgn_generation_1mib"] = pgn_generation.measure(
            str(geracao), MIB, samples)["median_seconds"]
        banco = translation_database.measure(pasta / "banco.db", 10_000, samples)["measurements"]
        for nome in ("full_cache", "subset_cache", "search"):
            medianas[f"database_10k_{nome}"] = banco[nome]["median_seconds"]
    medianas["glossary_6000_rules"] = glossary_matching.measure(6000, samples)["median_seconds"]
    return medianas


def compare(medianas: dict[str, float], budget: dict[str, float]) -> list[tuple[str, float, float, bool]]:
    """`(cenário, mediana, teto, dentro)` para cada cenário do orçamento.

    Um cenário do orçamento que não foi medido conta como falha: o gate não
    pode passar por ter deixado de medir."""
    linhas = []
    for nome, teto in sorted(budget.items()):
        mediana = medianas.get(nome)
        dentro = mediana is not None and mediana <= teto
        linhas.append((nome, float("nan") if mediana is None else mediana, teto, dentro))
    return linhas


def load_budget(path: Path = BUDGET_PATH) -> dict[str, float]:
    dados = json.loads(path.read_text(encoding="utf-8"))
    tetos = dados.get("ceilings_seconds")
    if not isinstance(tetos, dict) or not tetos or any(
        not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0 for v in tetos.values()
    ):
        raise ValueError("orcamento-ci.json sem tetos válidos")
    return {str(k): float(v) for k, v in tetos.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=pgn_extraction.positive, default=5)
    parser.add_argument("--json", help="grava as medianas e o veredito neste arquivo")
    args = parser.parse_args(argv)
    budget = load_budget()
    medianas = run_scenarios(args.samples)
    linhas = compare(medianas, budget)
    for nome, mediana, teto, dentro in linhas:
        print(f"{'ok   ' if dentro else 'ACIMA'} {nome:32} mediana {mediana * 1000:9.2f} ms  teto {teto * 1000:9.2f} ms")
    falhou = [nome for nome, _m, _t, dentro in linhas if not dentro]
    if args.json:
        Path(args.json).write_text(json.dumps({
            "medians_seconds": medianas, "ceilings_seconds": budget, "failed": falhou,
        }, indent=2), encoding="utf-8")
    if falhou:
        print(f"Regressão grande em: {', '.join(falhou)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
