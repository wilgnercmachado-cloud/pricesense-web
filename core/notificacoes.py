"""Notificações por usuário (pop-up no site): sugestões do comprador, respostas do Pricing e, depois, o chat."""
from __future__ import annotations

import datetime as dt
import uuid

import streamlit as st

from core import db

TABELA = "notificacoes"


def enviar(usuarios: list[str], tipo: str, titulo: str, texto: str) -> None:
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    regs = [{"id": str(uuid.uuid4()), "usuario": u, "tipo": tipo, "titulo": titulo, "texto": texto, "lida": False, "criado_em": agora}
            for u in sorted(set(x for x in usuarios if x))]
    if regs:
        db.sb().table(TABELA).insert(regs).execute()
        recentes.clear()


def nao_lidas(usuario: str, limite: int = 6) -> list[dict]:
    try:
        return (db.sb().table(TABELA).select("*").eq("usuario", usuario).eq("lida", False).order("criado_em", desc=True)
                .limit(limite).execute().data or [])
    except Exception:
        return []


def marcar_lidas(ids: list[str]) -> None:
    for i in ids:
        db.sb().table(TABELA).update({"lida": True}).eq("id", i).execute()
    recentes.clear()


@st.cache_data(ttl=12 * 3600, show_spinner=False, max_entries=500)
def recentes(usuario: str, limite: int = 40) -> list[dict]:
    """Últimas notificações (lidas e não lidas) para o sininho. Guardadas no servidor: só são relidas quando chega
    notificação nova ou alguém marca como lida (o site não fica conferindo de tempos em tempos)."""
    try:
        return (db.sb().table(TABELA).select("*").eq("usuario", usuario).order("criado_em", desc=True).limit(limite).execute().data or [])
    except Exception:
        return []
