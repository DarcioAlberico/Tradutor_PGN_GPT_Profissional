"""Roda um comando numa AREA DE TRABALHO OCULTA do Windows.

Os testes de janela (`gui_harness`) abrem Tk de verdade: centenas de janelas
piscando na tela de quem esta usando o computador, roubando o foco e o teclado
no meio da digitacao. Este lancador cria uma area de trabalho separada
(`CreateDesktopW`) na mesma estacao de janelas e inicia o comando NELA
(`STARTUPINFO.lpDesktop`). Toda janela que o processo — e os filhos dele, que
herdam a area de trabalho — abrir existe de verdade para o Tk (tem tamanho,
posicao, eventos, `winfo_*`), so nao aparece na tela do usuario.

Uso:
    python ferramentas/rodar_oculto.py -- .venv\\Scripts\\python.exe -m pytest tests -q
    python ferramentas/rodar_oculto.py --area MinhaArea -- comando args...

A saida do comando e repassada ao vivo (por um arquivo temporario, porque um
processo em outra area de trabalho nao tem console visivel), e o codigo de
saida e o do comando. Ctrl+C encerra o comando.

So existe no Windows. Em outro sistema, o equivalente e um servidor X virtual
(`xvfb-run`), e o lancador avisa isso em vez de rodar o comando na tela.
"""

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time

AREA_PADRAO = "PGNTradutorTestesOcultos"


def _windows_api():
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
    ]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32, user32, STARTUPINFOW, PROCESS_INFORMATION, wintypes


def _startupinfo(STARTUPINFOW, area, handle_log):
    """Inicio na area `area`, com a entrada fechada e as duas saidas no log."""
    STARTF_USESTDHANDLES = 0x00000100
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = f"WinSta0\\{area}"
    si.dwFlags = STARTF_USESTDHANDLES
    si.hStdInput = None
    si.hStdOutput = handle_log
    si.hStdError = handle_log
    return si


def _bloco_de_ambiente():
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    bloco = "".join(f"{k}={v}\0" for k, v in env.items()) + "\0"
    return ctypes.create_unicode_buffer(bloco, len(bloco))


def _linha_de_comando(comando):
    # O CreateProcessW nao acha `.venv/Scripts/python.exe` (relativo, com
    # barras normais, como o Git Bash escreve): resolve antes, como o
    # `subprocess` faria pelo PATH.
    programa = shutil.which(comando[0]) or comando[0]
    comando = [os.path.abspath(programa) if os.path.exists(programa) else programa, *comando[1:]]
    return ctypes.create_unicode_buffer(subprocess.list2cmdline(comando))


def _repassar(leitor, saida):
    pedaco = leitor.read()
    if pedaco:
        saida.write(pedaco)
        saida.flush()


def _acompanhar(kernel32, processo, log_path, saida):
    """Repassa o log ate o processo terminar; Ctrl+C encerra o processo."""
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as leitor:
            while True:
                terminou = kernel32.WaitForSingleObject(processo, 200) == 0
                _repassar(leitor, saida)
                if terminou:
                    _repassar(leitor, saida)
                    break
    except KeyboardInterrupt:
        kernel32.TerminateProcess(processo, 130)
        kernel32.WaitForSingleObject(processo, 5000)


def _remover_log(log_path):
    for _ in range(10):
        try:
            os.remove(log_path)
            break
        except OSError:
            time.sleep(0.2)


def rodar_oculto(comando, area=AREA_PADRAO, saida=sys.stdout):
    """Roda `comando` (lista) na area de trabalho `area`. Devolve o codigo de saida."""
    import msvcrt

    kernel32, user32, STARTUPINFOW, PROCESS_INFORMATION, wintypes = _windows_api()

    GENERIC_ALL = 0x10000000
    desktop = user32.CreateDesktopW(area, None, None, 0, GENERIC_ALL, None)
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())

    log = tempfile.NamedTemporaryFile(prefix="rodar-oculto-", suffix=".log", delete=False)
    log_path = log.name
    try:
        handle_log = msvcrt.get_osfhandle(log.fileno())
        os.set_handle_inheritable(handle_log, True)
        si = _startupinfo(STARTUPINFOW, area, handle_log)
        pi = PROCESS_INFORMATION()

        # Sem console proprio: o filho escreve no arquivo, que e repassado aqui.
        CREATE_NO_WINDOW = 0x08000000
        CREATE_UNICODE_ENVIRONMENT = 0x00000400
        env_buffer = _bloco_de_ambiente()
        linha = _linha_de_comando(comando)

        ok = kernel32.CreateProcessW(
            None, linha, None, None, True,
            CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
            env_buffer, os.getcwd(), ctypes.byref(si), ctypes.byref(pi),
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

        codigo = wintypes.DWORD()
        _acompanhar(kernel32, pi.hProcess, log_path, saida)
        kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(codigo))
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)
        return int(codigo.value)
    finally:
        log.close()
        user32.CloseDesktop(desktop)
        _remover_log(log_path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--area", default=AREA_PADRAO, help="nome da area de trabalho oculta")
    parser.add_argument("comando", nargs=argparse.REMAINDER, help="-- comando e argumentos")
    args = parser.parse_args(argv)
    comando = args.comando[1:] if args.comando[:1] == ["--"] else args.comando
    if not comando:
        parser.error("informe o comando depois de --")
    if not sys.platform.startswith("win"):
        print("rodar_oculto: so no Windows; no Linux use `xvfb-run -a <comando>`.", file=sys.stderr)
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return rodar_oculto(comando, area=args.area)


if __name__ == "__main__":
    sys.exit(main())
