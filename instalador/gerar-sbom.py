"""Exporta um inventário CycloneDX das dependências de execução do lock."""
import argparse
import os
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
from tradutor_pgn.delivery_hashes import export_runtime_sbom  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("saida", help="Arquivo JSON para o inventário")
    args = parser.parse_args()
    try:
        export_runtime_sbom(root, os.path.abspath(args.saida))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Não foi possível gerar o inventário: {exc}")
        return 1
    print("Inventário do lock gerado; não é uma inspeção do executável.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
