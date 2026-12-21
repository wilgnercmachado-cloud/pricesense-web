"""Medidor do tráfego que sai do Supabase pelo servidor do site, com freio automático.

O plano gratuito do Supabase permite 5 GB de saída por mês (cerca de 160 MB por dia). Toda leitura feita pelo
servidor passa por aqui (core/db.py embrulha o cliente): o tamanho do que voltou é somado por tabela/arquivo.
Passando do limite do dia, o site entra em modo econômico até a meia-noite: o ao vivo pausa. A tela Administração mostra o consumo do dia.

Os relatórios da Biblioteca são entregues pelo próprio site (pasta static): o Supabase manda cada versão no máximo
uma vez ao servidor, e nenhuma quando ela foi publicada/substituída por este servidor. Se o site não conseguir entregar,
o navegador usa o link do Supabase (esse download não entra nesta conta). O limite diário fica abaixo dos ~160 MB.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import threading
import time

try:
    from zoneinfo import ZoneInfo
    FUSO = ZoneInfo("America/Sao_Paulo")
except Exception:
    FUSO = dt.timezone(dt.timedelta(hours=-3))

LIMITE_DIA_MB = 120                 # acima disso, modo econômico até o fim do dia
COTA_MES_GB = 5
_ARQ = os.path.join(tempfile.gettempdir(), "pricesense_trafego.json")
_TRAVA = threading.Lock()
_estado: dict = {}
_gravado = 0.0


def _hoje() -> str:
    return dt.datetime.now(FUSO).date().isoformat()


def _carregar() -> dict:
    global _estado
    if _estado.get("dia") == _hoje():
        return _estado
    try:
        with open(_ARQ, encoding="utf-8") as f:
            guardado = json.load(f)
        if guardado.get("dia") == _hoje():
            _estado = guardado
            return _estado
    except (OSError, ValueError):
        pass
    _estado = {"dia": _hoje(), "desde": dt.datetime.now(FUSO).strftime("%H:%M"), "total": 0, "itens": {}}
    return _estado


def _salvar() -> None:
    global _gravado
    if time.time() - _gravado < 20:
        return
    _gravado = time.time()
    try:
        tmp = _ARQ + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_estado, f)
        os.replace(tmp, _ARQ)
    except OSError:
        pass


# ---------------------------------------------------------------- acumulado do ciclo (não zera no Reboot)
# Gravado no próprio banco (config_time, chave 'trafego_ciclo') a cada 15 minutos: cerca de 2 KB por gravação.
_mes: dict = {}
_mes_lido = False
_mes_gravado = 0.0


def _cru():
    """Cliente sem o medidor (para o próprio medidor ler e gravar o acumulado)."""
    import streamlit as st
    from core import db
    return db._criar_cliente(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


def _ciclo_ini() -> str:
    from core import uso_supabase
    return uso_supabase.ciclo()[0].isoformat()


def _carregar_mes() -> dict:
    global _mes, _mes_lido
    ini = _ciclo_ini()
    if not _mes_lido:
        _mes_lido = True
        try:
            r = _cru().table("config_time").select("valor").eq("chave", "trafego_ciclo").execute().data or []
            if r and (r[0].get("valor") or {}).get("ini") == ini:
                _mes = r[0]["valor"]
                h = _carregar()             # o de hoje guardado no servidor pode estar à frente do que foi gravado no banco
                falta = int(h.get("total", 0)) - int(_mes.get("dias", {}).get(h["dia"], 0))
                if falta > 0:
                    _mes["total"] = int(_mes.get("total", 0)) + falta
                    _mes.setdefault("dias", {})[h["dia"]] = int(h.get("total", 0))
                    for k, v in h.get("itens", {}).items():
                        _mes.setdefault("itens", {})[k] = max(int(_mes["itens"].get(k, 0)), int(v))
        except Exception:
            pass
    if _mes.get("ini") != ini:
        # ciclo sem nada guardado no banco: começa pelo que o site já mediu hoje (senão hoje aparece maior que o ciclo)
        h = _carregar()
        _mes = {"ini": ini, "total": int(h.get("total", 0)), "itens": {k: int(v) for k, v in h.get("itens", {}).items()},
                "dias": {h["dia"]: int(h.get("total", 0))} if h.get("total") else {}}
    return _mes


def _persistir_mes(forcar: bool = False) -> None:
    global _mes_gravado
    if not forcar and time.time() - _mes_gravado < 900:
        return
    _mes_gravado = time.time()
    dados = json.loads(json.dumps(_mes))
    dados["itens"] = dict(sorted(dados.get("itens", {}).items(), key=lambda x: -x[1])[:40])

    def gravar():
        try:
            _cru().table("config_time").upsert({"chave": "trafego_ciclo", "valor": dados, "atualizado_por": "medidor",
                                                "atualizado_em": dt.datetime.now(dt.timezone.utc).isoformat()},
                                               on_conflict="chave").execute()
        except Exception:
            pass
    threading.Thread(target=gravar, daemon=True).start()


def somar(rotulo: str, n_bytes: int) -> None:
    if n_bytes <= 0:
        return
    with _TRAVA:
        e = _carregar()
        e["total"] = int(e.get("total", 0)) + int(n_bytes)
        e["itens"][rotulo] = int(e["itens"].get(rotulo, 0)) + int(n_bytes)
        _salvar()
        try:
            m = _carregar_mes()
            m["total"] = int(m.get("total", 0)) + int(n_bytes)
            m["itens"][rotulo] = int(m["itens"].get(rotulo, 0)) + int(n_bytes)
            m["dias"][_hoje()] = int(m["dias"].get(_hoje(), 0)) + int(n_bytes)
            _persistir_mes()
        except Exception:
            pass


def resumo_ciclo(top: int = 12) -> dict:
    """Acumulado do ciclo medido pelo servidor do site (não zera no Reboot)."""
    with _TRAVA:
        try:
            m = _carregar_mes()
        except Exception:
            m = {"ini": "", "total": 0, "itens": {}, "dias": {}}
        itens = sorted(m.get("itens", {}).items(), key=lambda x: -x[1])[:top]
        return {"ini": m.get("ini", ""), "gb": m.get("total", 0) / 1e9, "itens": [(k, v / 1e6) for k, v in itens],
                "dias": {k: v / 1e6 for k, v in sorted(m.get("dias", {}).items())}}


def medir_resposta(rotulo: str, resposta) -> None:
    dados = getattr(resposta, "data", None)
    if not dados:
        somar(rotulo, 200)                  # cabeçalhos da resposta
        return
    try:
        n = len(json.dumps(dados, default=str, ensure_ascii=False).encode("utf-8"))
    except Exception:
        n = 0
    somar(rotulo, n + 200)


def hoje_mb() -> float:
    with _TRAVA:
        return _carregar().get("total", 0) / 1024 / 1024


def economia() -> bool:
    """True quando o site passou do limite do dia, ou quando o consumo REAL do ciclo no Supabase passou de 70% da cota
    (ou vai passar da cota no ritmo atual): modo econômico."""
    if hoje_mb() >= LIMITE_DIA_MB:
        return True
    try:
        from core import uso_supabase
        return uso_supabase.alerta() != ""
    except Exception:
        return False


def resumo(top: int = 8) -> dict:
    with _TRAVA:
        e = _carregar()
        itens = sorted(e.get("itens", {}).items(), key=lambda x: -x[1])[:top]
        return {"dia": e["dia"], "desde": e.get("desde", ""), "mb": e.get("total", 0) / 1024 / 1024,
                "itens": [(k, v / 1024 / 1024) for k, v in itens], "limite": LIMITE_DIA_MB}


class Rastreado:
    """Embrulha o cliente do Supabase: tudo funciona igual, e o tamanho de cada resposta é somado."""

    def __init__(self, alvo, rotulo: str = ""):
        object.__setattr__(self, "_alvo", alvo)
        object.__setattr__(self, "_rotulo", rotulo)

    def __getattr__(self, nome):
        attr = getattr(self._alvo, nome)
        if nome == "storage":
            return Rastreado(attr, "arquivo")
        if not callable(attr):
            return attr
        rotulo = self._rotulo

        def chamar(*a, **k):
            r = attr(*a, **k)
            if nome == "execute":
                medir_resposta(rotulo or "banco", r)
                return r
            if nome == "download" and isinstance(r, (bytes, bytearray)):
                somar(f"arquivo: {str(a[0] if a else '').split('/')[0]}", len(r))
                return r
            if nome in ("table", "from_") and a:
                prefixo = "arquivo" if rotulo == "arquivo" else ""
                return Rastreado(r, f"{prefixo}{': ' if prefixo else ''}{a[0]}")
            if nome == "rpc" and a:
                return Rastreado(r, f"função {a[0]}")
            if hasattr(r, "execute"):
                return Rastreado(r, rotulo)
            if nome == "list":
                medir_resposta(rotulo, type("R", (), {"data": r})())
            return r

        return chamar
