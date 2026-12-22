"""O roteiro das entregas de macOS e Linux, em qualquer sistema e sem build.

So a borda externa e trocada: os programas chamados por `subprocess`, o `uv` no
PATH, a plataforma e o link simbolico (o Windows sem privilegio o recusa). As
pastas, o `.tar.gz` e os hashes sao de verdade, em `tmp_path`.
"""

import importlib.util
from pathlib import Path
import shutil
import tarfile
from types import SimpleNamespace

import pytest

from tradutor_pgn.delivery_hashes import verify_checksums

ROTEIRO = Path(__file__).resolve().parents[1] / "instalador" / "gerar-entregas-unix.py"
PROGRAMA = b"x" * 50_000


class Plataforma:
    """Os programas externos, com o efeito em disco que o roteiro espera deles."""

    def __init__(self, module, raiz):
        self.module, self.raiz = module, raiz
        self.comandos = []
        self.links = {}
        self.falha_em = None
        self.gera_executavel = True

    def run(self, comando, cwd=None, env=None):
        programa = Path(comando[0]).name
        self.comandos.append(list(comando))
        if programa == self.falha_em:
            return SimpleNamespace(returncode=7)
        getattr(self, "_" + programa.replace("-", "_"))(comando, env)
        return SimpleNamespace(returncode=0)

    def symlink(self, alvo, caminho):
        self.links[Path(caminho).relative_to(self.raiz).as_posix()] = alvo

    def _uv(self, comando, env):
        Path(env["UV_PROJECT_ENVIRONMENT"]).mkdir(parents=True)
        if not self.gera_executavel:
            return
        if self.module.sys.platform == "darwin":
            programa = self.raiz / "dist" / "PGN Tradutor Pro.app" / "Contents" / "MacOS" / "PGN_Tradutor_Pro"
        else:
            programa = self.raiz / "dist" / "PGN_Tradutor_Pro" / "PGN_Tradutor_Pro"
        programa.parent.mkdir(parents=True)
        programa.write_bytes(PROGRAMA)

    def _dpkg_deb(self, comando, env):
        assert Path(comando[-2], "DEBIAN", "control").is_file()
        Path(comando[-1]).write_bytes(b"deb")

    def _ditto(self, comando, env):
        shutil.copytree(comando[1], comando[2])

    def _hdiutil(self, comando, env):
        assert not Path(comando[-1]).exists()
        Path(comando[-1]).write_bytes(b"dmg")


@pytest.fixture
def preparar(tmp_path, monkeypatch):
    def montar(sistema, maquina):
        spec = importlib.util.spec_from_file_location("gerar_entregas_unix_sob_teste", ROTEIRO)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        externo = Plataforma(module, tmp_path)
        monkeypatch.setattr(module, "RAIZ", str(tmp_path))
        monkeypatch.setattr(module, "AMBIENTE", str(tmp_path / "build" / "venv-exe"))
        monkeypatch.setattr(module, "SAIDA", str(tmp_path / "saida"))
        monkeypatch.setattr(module, "DIST", str(tmp_path / "dist"))
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform=sistema))
        monkeypatch.setattr(module, "subprocess", SimpleNamespace(run=externo.run))
        monkeypatch.setattr(module.platform, "machine", lambda: maquina)
        monkeypatch.setattr(module.shutil, "which", lambda nome: f"/usr/bin/{nome}")
        monkeypatch.setattr(module.os, "symlink", externo.symlink)
        (tmp_path / "recursos").mkdir()
        (tmp_path / "recursos" / "PGN_Tradutor_Pro.png").write_bytes(b"icone")
        return module, externo
    return montar


def _prefixo(module, sistema, arq):
    return f"PGN-Tradutor-Pro-{module.__version__}-{sistema}-{arq}"


def _somadas(manifesto):
    return [linha.split("  ", 1)[1] for linha in manifesto.read_text(encoding="utf-8").splitlines()]


def test_linux_delivers_a_deb_and_a_tarball_with_their_hashes(preparar, tmp_path, capsys):
    module, _ = preparar("linux", "x86_64")
    assert module.main([]) == 0
    prefixo = _prefixo(module, "linux", "x86_64")
    manifesto = tmp_path / "saida" / f"{prefixo}-SHA256SUMS.txt"
    assert {p.name for p in (tmp_path / "saida").iterdir()} == {
        f"{prefixo}.deb", f"{prefixo}.tar.gz", manifesto.name}
    assert _somadas(manifesto) == [f"{prefixo}.deb", f"{prefixo}.tar.gz"]
    assert verify_checksums(manifesto) == []
    assert capsys.readouterr().out.split("Entregas em instalador/saida/:\n")[1].splitlines() == [
        f"  {nome}  (0.0 MB)" for nome in (f"{prefixo}.deb", f"{prefixo}.tar.gz", manifesto.name)]


def test_the_deb_tree_installs_in_opt_with_command_menu_entry_and_icon(preparar, tmp_path):
    module, externo = preparar("linux", "aarch64")
    velho = tmp_path / "build" / "deb" / "opt" / "sobra-do-build-anterior"
    velho.parent.mkdir(parents=True)
    velho.write_bytes(b"velho")
    assert module.main([]) == 0
    raiz = tmp_path / "build" / "deb"
    assert not velho.exists()
    assert (raiz / "opt/pgn-tradutor-pro/PGN_Tradutor_Pro").read_bytes() == PROGRAMA
    assert externo.links == {"build/deb/usr/bin/pgn-tradutor-pro": "/opt/pgn-tradutor-pro/PGN_Tradutor_Pro"}
    assert (raiz / "usr/share/icons/hicolor/256x256/apps/pgn-tradutor-pro.png").read_bytes() == b"icone"
    menu = (raiz / "usr/share/applications/pgn-tradutor-pro.desktop").read_text(encoding="utf-8").splitlines()
    assert menu[0] == "[Desktop Entry]"
    assert "Exec=/opt/pgn-tradutor-pro/PGN_Tradutor_Pro" in menu
    assert "Icon=pgn-tradutor-pro" in menu
    controle = (raiz / "DEBIAN/control").read_text(encoding="utf-8").splitlines()
    assert controle[:2] == ["Package: pgn-tradutor-pro", f"Version: {module.__version__}"]
    # O Debian chama de arm64/amd64 o que o nome do arquivo chama de arm64/x86_64.
    assert "Architecture: arm64" in controle
    assert "Installed-Size: 49" in controle
    assert controle[-3].startswith(" Traduz")


def test_an_intel_deb_uses_the_debian_architecture_name(preparar, tmp_path):
    module, _ = preparar("linux", "AMD64")
    assert module.main([]) == 0
    assert "Architecture: amd64\n" in (tmp_path / "build/deb/DEBIAN/control").read_text(encoding="utf-8")
    assert (tmp_path / "saida" / (_prefixo(module, "linux", "x86_64") + ".deb")).is_file()


def test_the_tarball_carries_the_program_and_a_ready_install_script(preparar, tmp_path):
    module, _ = preparar("linux", "x86_64")
    assert module.main([]) == 0
    prefixo = _prefixo(module, "linux", "x86_64")
    with tarfile.open(tmp_path / "saida" / f"{prefixo}.tar.gz") as tar:
        assert {m.name for m in tar.getmembers() if m.isfile()} == {
            f"{prefixo}/PGN_Tradutor_Pro/PGN_Tradutor_Pro", f"{prefixo}/pgn-tradutor-pro.png",
            f"{prefixo}/instalar.sh"}
        assert tar.extractfile(f"{prefixo}/PGN_Tradutor_Pro/PGN_Tradutor_Pro").read() == PROGRAMA
        assert tar.getmember(f"{prefixo}/instalar.sh").mode == 0o755
        script = tar.extractfile(f"{prefixo}/instalar.sh").read().decode("utf-8")
    assert script.startswith("#!/bin/sh\n")
    for marca in ("@PACOTE@", "@NOME@", "@DESKTOP@"):
        assert marca not in script
    # Recuado, o `FIM` nao fecharia o heredoc e o `.desktop` sairia invalido.
    entrada = script.split('cat > "$APPS/pgn-tradutor-pro.desktop" <<FIM\n')[1].split("\nFIM\n")[0].splitlines()
    assert entrada[0] == "[Desktop Entry]"
    assert "Exec=$DESTINO/PGN_Tradutor_Pro" in entrada
    assert "Icon=$DESTINO/pgn-tradutor-pro.png" in entrada


def test_mac_delivers_a_disk_image_with_the_app_and_the_applications_shortcut(preparar, tmp_path):
    module, externo = preparar("darwin", "arm64")
    prefixo = _prefixo(module, "macos", "arm64")
    dmg = tmp_path / "saida" / f"{prefixo}.dmg"
    sobra = tmp_path / "build" / "dmg" / "sobra-do-build-anterior"
    for velho in (dmg, sobra):
        velho.parent.mkdir(parents=True)
        velho.write_bytes(b"velho")
    assert module.main([]) == 0
    palco = tmp_path / "build" / "dmg"
    assert [p.name for p in palco.iterdir()] == ["PGN Tradutor Pro.app"]
    assert (palco / "PGN Tradutor Pro.app/Contents/MacOS/PGN_Tradutor_Pro").read_bytes() == PROGRAMA
    assert externo.links == {"build/dmg/Applications": "/Applications"}
    imagem = externo.comandos[-1]
    assert imagem[imagem.index("-srcfolder") + 1] == str(palco)
    assert dmg.read_bytes() == b"dmg"
    manifesto = tmp_path / "saida" / f"{prefixo}-SHA256SUMS.txt"
    assert _somadas(manifesto) == [dmg.name]
    assert verify_checksums(manifesto) == []


@pytest.mark.parametrize("sistema, com_pillow", [("darwin", True), ("linux", False)])
def test_only_the_mac_build_asks_for_pillow(preparar, sistema, com_pillow):
    module, externo = preparar(sistema, "arm64")
    assert module.main([]) == 0
    assert externo.comandos[0][:3] == ["/usr/bin/uv", "run", "--locked"]
    assert ("pillow" in externo.comandos[0]) is com_pillow


@pytest.mark.parametrize("sistema", ["darwin", "linux"])
def test_a_build_without_the_program_delivers_nothing(preparar, tmp_path, sistema):
    module, externo = preparar(sistema, "arm64")
    externo.gera_executavel = False
    with pytest.raises(SystemExit, match="FALHOU: o PyInstaller terminou sem gerar"):
        module.main([])
    assert list((tmp_path / "saida").iterdir()) == []


@pytest.mark.parametrize("sistema, programa, passo", [
    ("linux", "uv", "executavel (PyInstaller)"), ("linux", "dpkg-deb", ".deb"),
    ("darwin", "hdiutil", "imagem de disco (.dmg)")])
def test_a_failing_tool_stops_the_script_naming_the_step(preparar, tmp_path, sistema, programa, passo):
    module, externo = preparar(sistema, "arm64")
    externo.falha_em = programa
    with pytest.raises(SystemExit) as parada:
        module.main([])
    assert str(parada.value) == f"\nFALHOU em: {passo} (codigo 7)"
    assert not list((tmp_path / "saida").glob("*SHA256SUMS*"))


def test_windows_is_sent_to_its_own_script(preparar, tmp_path, capsys):
    module, externo = preparar("win32", "AMD64")
    assert module.main([]) == 1
    assert "no Windows use instalador/gerar-entregas.py" in capsys.readouterr().out
    assert externo.comandos == []
    assert not (tmp_path / "saida").exists()


def test_without_uv_nothing_is_built(preparar, tmp_path, monkeypatch, capsys):
    module, externo = preparar("linux", "x86_64")
    monkeypatch.setattr(module.shutil, "which", lambda nome: None)
    assert module.main([]) == 1
    assert "`uv` nao esta no PATH" in capsys.readouterr().out
    assert externo.comandos == []
    assert not (tmp_path / "saida").exists()
