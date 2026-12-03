"""Confere os arquivos vizinhos a um manifesto SHA-256 de entregas."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tradutor_pgn.delivery_hashes import verify_checksums, verify_provenance  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifesto", help="Arquivo SHA256SUMS gerado pelo build")
    parser.add_argument("--proveniencia", help="Registro JSON gerado pelo build")
    parser.add_argument("--sbom", help="Inventário CycloneDX gerado pelo build")
    args = parser.parse_args()
    if bool(args.proveniencia) != bool(args.sbom):
        parser.error("--proveniencia e --sbom devem ser informados juntos")
    try:
        failures = verify_checksums(args.manifesto)
        if args.proveniencia:
            failures.extend(verify_provenance(args.proveniencia, args.manifesto, args.sbom))
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Não foi possível verificar: {exc}")
        return 2
    if failures:
        for name in failures:
            print(f"Divergente ou indisponível: {name}")
        return 1
    print("Hashes conferem. Isso não comprova a origem do manifesto.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
