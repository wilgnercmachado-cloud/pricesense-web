"""PriceSense como aplicativo do Windows: janela própria, com tela de carregamento, sem navegador.

Como funciona: o PriceSense (Streamlit) roda escondido neste computador, e uma janela do Windows com o motor do Edge
(WebView2, que já vem no Windows 10 e 11) mostra a tela. Fechar a janela encerra tudo.
Abrir com:  python\\pythonw.exe app\\desktop.py   (o atalho "PriceSense" da Área de trabalho faz isso).
Se essa janela não puder abrir neste PC, usa a janela de aplicativo do Edge (sem abas nem barra de endereço).
"""
from __future__ import annotations

import datetime as dt
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request

APP = os.path.dirname(os.path.abspath(__file__))
DADOS = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "PriceSense")
LOG = os.path.join(DADOS, "aplicativo.log")
PORTA = 8765
TITULO = "PriceSense"

ICONE = os.path.join(APP, "assets", "pricesense.ico")

os.makedirs(DADOS, exist_ok=True)


def _preparar_windows() -> None:
    """Identidade própria na barra de tarefas (ícone do PriceSense, não o do Python) e desbloqueio das DLLs.

    Arquivos tirados de um zip baixado da internet ficam marcados pelo Windows ("Mark of the Web"), e o .NET se recusa
    a carregar DLLs marcadas: é isso que impede a janela própria de abrir. Apagar a marca resolve (o instalador já evita).
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GrupoMateus.PriceSense")
    except Exception:
        pass
    raiz = os.path.dirname(os.path.dirname(sys.executable))       # pasta do pacote (python\..)
    for base in (os.path.join(os.path.dirname(sys.executable), "Lib", "site-packages"), APP):
        for pasta, _, arquivos in os.walk(base):
            for n in arquivos:
                if n.lower().endswith((".dll", ".pyd", ".exe")):
                    try:
                        os.remove(os.path.join(pasta, n) + ":Zone.Identifier")
                    except OSError:
                        pass
    del raiz


def registrar(msg: str) -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n")
    except OSError:
        pass


def _porta_ocupada(porta: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def _pronto(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/_stcore/health", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def _python_console() -> str:
    """python.exe ao lado do pythonw.exe (o servidor roda sem janela, mas precisa do executável de console)."""
    pasta = os.path.dirname(sys.executable)
    p = os.path.join(pasta, "python.exe")
    return p if os.path.exists(p) else sys.executable


def iniciar_servidor() -> tuple[subprocess.Popen | None, str]:
    url = f"http://127.0.0.1:{PORTA}"
    if _porta_ocupada(PORTA) and _pronto(url):
        registrar("PriceSense já estava rodando; reaproveitando.")
        return None, url
    porta = PORTA
    while _porta_ocupada(porta):
        porta += 1
    url = f"http://127.0.0.1:{porta}"
    env = dict(os.environ, PRICESENSE_LOCAL="1", PYTHONIOENCODING="utf-8")
    cmd = [_python_console(), "-m", "streamlit", "run", os.path.join(APP, "portal.py"),
           "--server.port", str(porta), "--server.address", "127.0.0.1", "--server.headless", "true",
           "--browser.gatherUsageStats", "false", "--server.fileWatcherType", "none",
           "--server.maxUploadSize", "1000", "--server.maxMessageSize", "1000"]
    saida = open(os.path.join(DADOS, "servidor.log"), "w", encoding="utf-8")
    sem_janela = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(cmd, cwd=APP, env=env, stdout=saida, stderr=subprocess.STDOUT, creationflags=sem_janela)
    registrar(f"Servidor iniciado na porta {porta} (pid {proc.pid}).")
    return proc, url


SPLASH_BASE = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;font-family:'Segoe UI',Arial,sans-serif;background:#0B1020;color:#E8ECF7;overflow:hidden}
.c{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:22px}
.logo{display:flex;flex-direction:column;align-items:center;gap:14px;font-size:34px;font-weight:600;letter-spacing:-.5px}
.fox{width:96px;height:96px;display:grid;place-items:center;border-radius:28px;background:radial-gradient(circle at 50% 45%,rgba(79,99,255,.22),rgba(79,99,255,0) 70%);animation:resp 2.8s ease-in-out infinite}
.fox svg{width:76px;height:76px;animation:pisca 5.6s ease-in-out infinite}
@keyframes resp{0%,100%{transform:scale(1);filter:drop-shadow(0 0 0 rgba(79,99,255,0))}50%{transform:scale(1.07);filter:drop-shadow(0 0 18px rgba(79,99,255,.45))}}
@keyframes pisca{0%,46%,54%,100%{opacity:1}50%{opacity:.85}}
.barra{width:280px;height:4px;border-radius:4px;background:rgba(255,255,255,.08);overflow:hidden}
.barra i{display:block;width:40%;height:100%;border-radius:4px;background:linear-gradient(90deg,#2D4BFF,#2BD99F);
animation:vai 1.2s ease-in-out infinite}
@keyframes vai{0%{transform:translateX(-110%)}100%{transform:translateX(280%)}}
.msg{font-size:14px;color:#9AA4BF}
.erro{color:#FF8A8A;font-size:14px;max-width:560px;text-align:center;display:none}
</style></head><body><div class="c">
<div class="logo"><div class="fox">__MARCA__</div>PriceSense</div>
<div class="barra"><i></i></div>
<div class="msg" id="msg">Abrindo o PriceSense…</div>
<div class="erro" id="erro"></div>
</div></body></html>"""


MARCA_SVG = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40' width='40' height='40'><title>PriceSense</title><g transform='translate(-2.88 -1.86) scale(0.714)'><path d='M12 22 L12 4 L28 19 Z' fill='#4F63FF'/><path d='M52 22 L52 4 L36 19 Z' fill='#4F63FF'/><path d='M15 17 L15 10 L22 17 Z M49 17 L49 10 L42 17 Z' fill='#0B1A4A'/><path d='M9 22 a4 4 0 0 1 4 -4 H51 a4 4 0 0 1 4 4 V35 L34.7 57.2 a3.7 3.7 0 0 1 -5.4 0 L9 35 Z' fill='#4F63FF'/><path d='M14 35 C21 35 27 38.5 32 45 C37 38.5 43 35 50 35 L34.7 52 a3.7 3.7 0 0 1 -5.4 0 Z' fill='#fff'/><path d='M18.5 30.5 L27 28 L25.5 32.6 Z' fill='#0B1A4A'/><path d='M45.5 30.5 L37 28 L38.5 32.6 Z' fill='#0B1A4A'/><circle cx='32' cy='50' r='3.8' fill='#0B1A4A'/><circle cx='32' cy='50' r='1.5' fill='#fff'/></g></svg>"""


def _marca() -> str:
    """Raposa do PriceSense (a mesma de assets/marca_dark.svg) respirando em cima do nome na tela de carregamento."""
    return MARCA_SVG


SPLASH = SPLASH_BASE.replace("__MARCA__", _marca())


def _achar_edge() -> str | None:
    """msedge.exe (vem em todo Windows 10/11). PRICESENSE_EDGE permite apontar outro executável (testes)."""
    candidatos = [os.environ.get("PRICESENSE_EDGE", "")]
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidatos.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    return next((c for c in candidatos if c and os.path.exists(c)), None)


def _tela_carregando(url: str, proc) -> str:
    """Servidorzinho só da tela de carregamento: ela pergunta a cada meio segundo se o PriceSense já abriu e,
    quando abre, troca para ele (mesma janela)."""
    import http.server
    import json

    pagina = SPLASH.replace("</body>", """<script>
const passos=[[8,'Preparando as ferramentas…'],[25,'Quase lá… (na primeira vez demora um pouco mais)'],[60,'Ainda carregando… aguarde mais um pouco']];
const t0=Date.now();
async function ver(){
  try{const r=await (await fetch('/pronto',{cache:'no-store'})).json();
    if(r.ok){location.replace(r.url);return}
    if(r.erro){document.getElementById('msg').textContent='';const e=document.getElementById('erro');e.style.display='block';e.textContent=r.erro;return}
  }catch(_){}
  const s=(Date.now()-t0)/1000;for(const [q,txt] of passos){if(s>=q)document.getElementById('msg').textContent=txt}
  setTimeout(ver,500)}
ver();
</script></body>""").encode("utf-8")

    class Tela(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            if self.path.startswith("/pronto"):
                erro = ""
                if proc and proc.poll() is not None:
                    erro = ("O PriceSense não conseguiu abrir. Envie ao suporte os arquivos aplicativo.log e servidor.log "
                            "da pasta " + DADOS)
                corpo = json.dumps({"ok": _pronto(url), "url": url, "erro": erro}).encode()
                tipo = "application/json"
            else:
                corpo, tipo = pagina, "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corpo)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tela)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/"


def janela_edge(url: str, proc) -> bool:
    """Janela de aplicativo do Edge (modo --app): sem abas, sem barra de endereço, com perfil próprio do PriceSense.
    Fica aberta até a pessoa fechar; aí o PriceSense encerra."""
    edge = _achar_edge()
    if not edge:
        registrar("Edge não encontrado.")
        return False
    inicio = _tela_carregando(url, proc)
    perfil = os.path.join(DADOS, "janela_edge")
    cmd = [edge, f"--app={inicio}", f"--user-data-dir={perfil}", "--no-first-run", "--no-default-browser-check",
           "--start-maximized", "--disable-features=Translate", "--lang=pt-BR"]
    registrar("Abrindo na janela de aplicativo do Edge.")
    janela = subprocess.Popen(cmd)
    janela.wait()
    registrar("Janela do Edge fechada.")
    return True


def _aviso(texto: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, texto, TITULO, 0x10)
    except Exception:
        print(texto)


def main() -> None:
    registrar("Abrindo o aplicativo.")
    _preparar_windows()
    proc, url = iniciar_servidor()

    def encerrar() -> None:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            registrar("Servidor encerrado.")

    def plano_b(motivo: str) -> None:
        registrar(motivo + "\n" + traceback.format_exc())
        if not janela_edge(url, proc):
            _aviso("Não foi possível abrir a janela do PriceSense neste computador.\n\n"
                   f"Envie ao suporte os arquivos aplicativo.log e servidor.log da pasta:\n{DADOS}")
        encerrar()

    if os.environ.get("PRICESENSE_JANELA") == "edge":
        plano_b("Janela do Edge escolhida por PRICESENSE_JANELA.")
        return
    try:
        import webview
    except Exception:
        plano_b("Janela própria (pywebview) indisponível; usando a janela de aplicativo do Edge.")
        return

    webview.settings["ALLOW_DOWNLOADS"] = True
    janela = webview.create_window(TITULO, html=SPLASH, width=1440, height=900, min_size=(1024, 640),
                                   maximized=True, text_select=True, zoomable=True, background_color="#0B1020")

    def carregar() -> None:
        etapas = [(8, "Preparando as ferramentas…"), (25, "Quase lá… (na primeira vez demora um pouco mais)"),
                  (60, "Ainda carregando… aguarde mais um pouco")]
        inicio = time.time()
        while not _pronto(url):
            if proc and proc.poll() is not None:
                registrar("O servidor parou ao abrir. Veja servidor.log.")
                janela.evaluate_js("document.getElementById('msg').textContent='';"
                                   "var e=document.getElementById('erro');e.style.display='block';"
                                   "e.textContent='O PriceSense não conseguiu abrir. Envie ao suporte o arquivo "
                                   + LOG.replace("\\", "\\\\").replace("'", "") + " e o servidor.log da mesma pasta.';")
                return
            passou = time.time() - inicio
            for seg, txt in etapas:
                if passou >= seg:
                    msg = txt
            if passou >= 8:
                janela.evaluate_js(f"document.getElementById('msg').textContent={msg!r};")
            if passou > 300:
                registrar("Tempo esgotado esperando o servidor.")
                return
            time.sleep(0.5)
        janela.load_url(url)
        registrar("Tela do PriceSense carregada.")

    janela.events.closed += encerrar
    try:
        webview.start(carregar, private_mode=False, storage_path=os.path.join(DADOS, "janela"),
                      icon=ICONE if os.path.exists(ICONE) else None)
    except Exception:
        plano_b("Falha na janela própria (pywebview); usando a janela de aplicativo do Edge.")
        return
    encerrar()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        registrar("Erro inesperado:\n" + traceback.format_exc())
        raise
