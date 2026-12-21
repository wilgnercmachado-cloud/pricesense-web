"""Trava de consumo do Supabase.

Quando o gasto de HOJE passa de 10% acima da média ideal por dia (5 GB / dias do ciclo; 161 MB -> 177 MB num ciclo de
31 dias), quem não é administrador fica sem:
  - baixar Excel e extrações (botões de Excel das telas e downloads do site);
  - publicar ou enviar bases direto: o envio vira pedido para o administrador autorizar;
e o administrador recebe uma notificação (uma vez por dia). Volta ao normal sozinha à meia-noite.

O gasto de hoje é o maior entre o medido pelos logs do Supabase (atraso de até 1 hora) e o medido pelo próprio site.
"""
from __future__ import annotations

import datetime as dt
import threading

import streamlit as st

FOLGA = 1.10
_avisado: dict = {}
_trava_aviso = threading.Lock()


def _hoje():
    from core import trafego
    return dt.datetime.now(trafego.FUSO).date()


def limite_mb() -> float:
    from core import uso_supabase as us
    ini, fim = us.ciclo()
    return us.COTA_GB * 1000 / (fim - ini).days * FOLGA


def gasto_hoje_mb() -> float:
    from core import trafego, uso_supabase as us
    site = trafego.hoje_mb() * 1.048576                     # o medidor do site conta em MiB
    logs = 0.0
    try:
        e = us.egress()
        if "dias" in e and "erro" not in e:
            logs = float(e["dias"].get(_hoje().isoformat(), 0)) * 1000
    except Exception:
        pass
    return max(site, logs)


def ativa() -> bool:
    from core import db
    if db.modo_local():
        return False
    try:
        ligada = gasto_hoje_mb() > limite_mb()
    except Exception:
        return False
    if ligada:
        _avisar_admins()
    return ligada


def bloqueado() -> bool:
    """True para quem NÃO é administrador enquanto a trava estiver ligada."""
    from core import auth
    return not auth.eh_admin() and ativa()


def aviso() -> str:
    return (f"O consumo do Supabase hoje passou do limite de segurança ({limite_mb():.0f} MB por dia). "
            "Até a meia-noite, downloads e envios diretos ficam só com o administrador; envios vão para a aprovação dele.")


def _avisar_admins() -> None:
    """Notificação no sininho dos administradores, uma vez por dia (marcada no banco para valer depois de um reinício)."""
    hoje = _hoje().isoformat()
    if _avisado.get("dia") == hoje:
        return
    with _trava_aviso:
        if _avisado.get("dia") == hoje:
            return
        _avisado["dia"] = hoje
    def enviar():
        try:
            from core import db, notificacoes as nt, trafego
            cli = trafego._cru()
            r = cli.table("config_time").select("valor").eq("chave", "trava_consumo_aviso").execute().data or []
            if r and (r[0].get("valor") or {}).get("dia") == hoje:
                return
            cli.table("config_time").upsert({"chave": "trava_consumo_aviso", "valor": {"dia": hoje}, "atualizado_por": "medidor",
                                             "atualizado_em": dt.datetime.now(dt.timezone.utc).isoformat()}, on_conflict="chave").execute()
            admins = [u["usuario"] for u in cli.table("usuarios").select("usuario").eq("is_admin", True).execute().data or []]
            nt.enviar(admins, "trava_consumo", "Trava de consumo ligada",
                      f"O Supabase já gastou {gasto_hoje_mb():.0f} MB hoje, acima do limite de {limite_mb():.0f} MB. "
                      "Até a meia-noite, só administradores baixam Excel e publicam direto; os envios dos demais vão para a sua aprovação.")
        except Exception:
            pass
    threading.Thread(target=enviar, daemon=True).start()


def download_button(*args, **kwargs):
    """st.download_button que, com a trava ligada, vira aviso para quem não é administrador."""
    if bloqueado():
        st.button(kwargs.get("label") or (args[0] if args else "Baixar"), disabled=True, key=(kwargs.get("key") or f"dl_{kwargs.get('file_name', '')}") + "_trava",
                  icon=":material/lock:", help=aviso(), width=kwargs.get("width", "content"))
        return False
    return st.download_button(*args, **kwargs)
