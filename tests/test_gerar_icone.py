"""O icone do programa, desenhado de verdade pelo Pillow e gravado em `tmp_path`.

O Pillow so serve para refazer o icone e nao esta entre as dependencias do
projeto: sem ele estes testes sao pulados. Para roda-los:
`uv run --with pillow python -m pytest tests/test_gerar_icone.py`.
"""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("PIL", reason="o Pillow so e usado para refazer o icone")

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

ROTEIRO = Path(__file__).resolve().parents[1] / "recursos" / "gerar_icone.py"
FUNDO = (0, 0, 0, 0)


@pytest.fixture(scope="module")
def icone():
    spec = importlib.util.spec_from_file_location("gerar_icone_sob_teste", ROTEIRO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tela(lado):
    img = Image.new("RGBA", (lado, lado), FUNDO)
    return img, ImageDraw.Draw(img)


@pytest.mark.parametrize("lado, altura", [(16, 2), (48, 6), (256, 33)])
def test_the_board_strip_is_four_alternating_squares_without_gaps(icone, lado, altura):
    img, d = _tela(lado)
    icone._casas(d, lado)
    quarto = lado // 4
    faixa = [(*(icone.ESCURO if x // quarto % 2 == 0 else icone.DESTAQUE), 255) for x in range(lado)]
    for y in range(lado):
        esperado = faixa if y >= lado - altura else [FUNDO] * lado
        assert [img.getpixel((x, y)) for x in range(lado)] == esperado


def test_letters_stay_out_of_the_sizes_where_they_would_be_blurs(icone):
    img, d = _tela(32)
    icone._letras(d, 32)
    assert img.getbbox() is None


@pytest.mark.parametrize("sem_arial", [False, True])
@pytest.mark.parametrize("lado", [48, 256])
def test_each_letter_sits_on_its_half_of_the_pawn_body(icone, monkeypatch, lado, sem_arial):
    if sem_arial:
        do_pillow = ImageFont.truetype

        def truetype(fonte, *args, **kwargs):
            if fonte == "arialbd.ttf":
                raise OSError("cannot open resource")
            return do_pillow(fonte, *args, **kwargs)
        monkeypatch.setattr(ImageFont, "truetype", truetype)
    # Sobre cinza medio, a suavizacao tambem conta: o `N` so escurece, o `C` so clareia.
    img = Image.new("L", (lado, lado), 128).convert("RGB")
    icone._letras(ImageDraw.Draw(img), lado)
    verdes = {(x, y): img.getpixel((x, y))[1] for x in range(lado) for y in range(lado)}
    escuros = [ponto for ponto, verde in verdes.items() if verde < 128]
    claros = [ponto for ponto, verde in verdes.items() if verde > 128]
    for pontos, centro in ((escuros, 0.375), (claros, 0.625)):
        assert pontos
        xs, ys = [x for x, _ in pontos], [y for _, y in pontos]
        assert (min(xs) + max(xs) + 1) / 2 == pytest.approx(centro * lado, abs=1.5)
        assert (min(ys) + max(ys) + 1) / 2 == pytest.approx(0.585 * lado, abs=1.5)
        # O corpo do peao vai de 0,40 a 0,66; fora dele a letra flutuaria.
        assert min(ys) >= 0.40 * lado and max(ys) <= 0.68 * lado


def test_the_ico_keeps_every_size_as_it_was_drawn(icone, tmp_path, monkeypatch, capsys):
    destino = tmp_path / "PGN_Tradutor_Pro.ico"
    monkeypatch.setattr(icone, "AQUI", str(tmp_path))
    monkeypatch.setattr(icone, "DESTINO", str(destino))
    icone.main()
    with Image.open(destino) as ico:
        assert ico.info["sizes"] == {(s, s) for s in (16, 24, 32, 48, 64, 256)}
        for lado in (16, 24, 32, 48, 64, 256):
            quadro = ico.ico.getimage((lado, lado)).convert("RGBA")
            assert quadro.tobytes() == icone.desenhar(lado).tobytes(), lado
    with Image.open(tmp_path / "PGN_Tradutor_Pro.png") as png:
        assert png.size == (256, 256)
        assert png.convert("RGBA").tobytes() == icone.desenhar(256).tobytes()
    assert f"gravado: {destino} ({destino.stat().st_size} bytes)" in capsys.readouterr().out
