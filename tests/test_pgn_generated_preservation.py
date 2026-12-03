"""Corpus sintético reproduzível para a preservação dos trechos fora dos comentários."""
import random

from tradutor_pgn.pgn_utils import extract_comments_from_content, generate_translated_pgn


def test_generated_pgn_preserves_all_bytes_outside_replaced_comments(tmp_path):
    rng = random.Random(81423)
    output = tmp_path / "saida.pgn"
    separators = [" ", "\n", "\r\n", "  ", "\t", "\n(1... c5) "]
    moves = ["1. e4", "1... c5", "2. Nf3", "2... d6", "$1", "*"]
    for case in range(150):
        eol = rng.choice(["\n", "\r\n"])
        segments = [f'[Event "Livro {case}"]{eol}{eol}']
        expected = list(segments)
        translations = {}
        for index in range(rng.randint(1, 12)):
            outside = rng.choice(moves) + rng.choice(separators)
            original = f"comentario {case} numero {index}"
            translated = f"tradução {case} número {index}"
            segments.extend((outside, "{" + original + "}"))
            expected.extend((outside, "{" + translated + "}"))
            translations[original] = translated
        segments.append(eol + "*")
        expected.append(eol + "*")
        content = "".join(segments)
        positions = extract_comments_from_content(content)["positions"]
        assert len(positions) == len(translations)
        assert generate_translated_pgn("unused", str(output), translations, positions,
                                       content=content, encoding="utf-8")
        assert output.read_bytes() == "".join(expected).encode("utf-8")
