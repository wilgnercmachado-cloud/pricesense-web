"""PriceSense para Windows: abre o PriceSense numa janela própria (sem navegador), com os dados neste computador.

Sobe o servidor do PriceSense escondido (porta livre a partir de 8765) e mostra a janela do programa (WebView2, que já vem
no Windows 10/11). Fechar a janela encerra o servidor. Sem WebView2, abre a janela de aplicativo do Edge.
Registro de erros: %LOCALAPPDATA%\\PriceSense\\pricesense.log
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent                 # ...\PriceSense\app
LOGS = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PriceSense"
LOGS.mkdir(parents=True, exist_ok=True)
LOG = LOGS / "pricesense.log"
SEM_JANELA = 0x08000000 if os.name == "nt" else 0       # CREATE_NO_WINDOW


def _porta_livre(inicio: int = 8765) -> int:
    for p in range(inicio, inicio + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return inicio


def _subir_servidor(porta: int) -> subprocess.Popen:
    env = dict(os.environ, PRICESENSE_LOCAL="1", STREAMLIT_BROWSER_GATHER_USAGE_STATS="false", PYTHONUTF8="1")
    cmd = [sys.executable.replace("pythonw.exe", "python.exe"), "-m", "streamlit", "run", str(RAIZ / "portal.py"),
           "--server.port", str(porta), "--server.address", "127.0.0.1", "--server.headless", "true",
           "--server.maxUploadSize", "1024", "--browser.gatherUsageStats", "false", "--global.developmentMode", "false",
           "--server.fileWatcherType", "none"]
    log = open(LOG, "a", encoding="utf-8")
    log.write(f"\n===== {time.strftime('%d/%m/%Y %H:%M:%S')} porta {porta}\n")
    log.flush()
    return subprocess.Popen(cmd, cwd=str(RAIZ), env=env, stdout=log, stderr=subprocess.STDOUT, creationflags=SEM_JANELA)


def _pronto(url: str, limite: float = 120) -> bool:
    fim = time.time() + limite
    while time.time() < fim:
        try:
            with urllib.request.urlopen(url + "/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


CARREGANDO = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;background:#F4F6FB;font-family:'Segoe UI',sans-serif;color:#0F172A}
body{display:grid;place-items:center}
.c{display:flex;flex-direction:column;align-items:center;gap:18px}
.m{position:relative;width:104px;height:104px;display:grid;place-items:center}
.a{position:absolute;inset:0;border-radius:50%;border:3px solid #E2E8F0;border-top-color:#2D4BFF;animation:g 1s linear infinite}
.m svg{width:58px;height:58px;animation:r 2.6s ease-in-out infinite}
@keyframes g{to{transform:rotate(360deg)}}@keyframes r{50%{transform:scale(1.06)}}
b{font-size:20px;letter-spacing:-.02em}span{font-size:13px;color:#64748B}
</style></head><body><div class="c"><div class="m"><div class="a"></div>__MARCA__</div><b>PriceSense</b><span>Abrindo o programa…</span></div></body></html>"""


def _carregando(texto: str = "Abrindo o programa…") -> str:
    try:
        marca = (RAIZ / "assets" / "marca_light.svg").read_text(encoding="utf-8")
    except OSError:
        marca = ""
    return CARREGANDO.replace("__MARCA__", marca).replace("Abrindo o programa…", texto)


def main() -> None:
    porta = _porta_livre()
    url = f"http://127.0.0.1:{porta}"
    srv = _subir_servidor(porta)
    try:
        import webview                                   # pywebview (WebView2)
    except Exception:
        webview = None

    if webview is not None:
        janela = webview.create_window("PriceSense", html=_carregando(), width=1440, height=900, min_size=(1100, 700),
                                       maximized=True, text_select=True)

        def carregar():
            if _pronto(url):
                janela.load_url(url)
            else:
                janela.load_html(_carregando(f"Não foi possível abrir. Veja o registro em {LOG}"))

        threading.Thread(target=carregar, daemon=True).start()
        try:
            webview.start(private_mode=False, storage_path=str(LOGS / "janela"))
        finally:
            srv.terminate()
        return

    # sem WebView2: janela de aplicativo do Edge, com perfil próprio
    _pronto(url)
    edge = None
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            edge = p
            break
    if edge:
        subprocess.call([edge, f"--app={url}", f"--user-data-dir={LOGS / 'edge'}", "--start-maximized"])
    else:
        import webbrowser
        webbrowser.open(url)
        while srv.poll() is None:
            time.sleep(5)
    srv.terminate()


if __name__ == "__main__":
    main()
