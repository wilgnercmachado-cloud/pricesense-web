"""Regra do time para a mesa (02/12/2026): arredondamento e piso de margem por estado.

Antes cada usuário ajustava o seu (ficava no navegador dele). Agora é uma regra única do time, gravada no banco e
alterada só por administrador. Sem nada gravado, valem os padrões de sempre: arredondamento "Com final 8" e piso de
-15% na cesta e 0% nos itens sem Profimetrics.
"""
from __future__ import annotations

import datetime as dt

import streamlit as st

from core import db

TABELA = "config_time"
REGRAS_RND = {"8": "Com final 8", "sem8": "Sem final 8"}
PISO_PADRAO = {"cesta": -15.0, "sem": 0.0}
DELTA_PDV_PADRAO = {"sobe": 80.0, "desce": 40.0}   # mudança máxima do novo preço sobre o PDV atual (08/12/2026)


@st.cache_data(ttl=300, show_spinner=False)
def carregar() -> dict:
    """{"rnd": "8", "piso": {"BA - Bahia": {"cesta": -15, "sem": 0}, ...}, "em": ..., "por": ...}"""
    out = {"rnd": "8", "piso": {}, "dpdv": {}, "em": None, "por": None}
    try:
        d = db.sb().table(TABELA).select("chave, valor, atualizado_em, atualizado_por").execute().data or []
    except Exception:
        return out
    for r in d:
        v = r.get("valor") or {}
        if r.get("chave") == "arredondamento" and str(v.get("rnd")) in REGRAS_RND:
            out["rnd"] = str(v["rnd"])
        elif r.get("chave") == "piso" and isinstance(v, dict):
            out["piso"] = {str(uf): {"cesta": float(x.get("cesta", -15)), "sem": float(x.get("sem", 0))} for uf, x in v.items() if isinstance(x, dict)}
        elif r.get("chave") == "delta_pdv" and isinstance(v, dict):
            out["dpdv"] = {str(uf): {"sobe": float(x.get("sobe", 80)), "desce": float(x.get("desce", 40))} for uf, x in v.items() if isinstance(x, dict)}
        if r.get("atualizado_em") and (out["em"] is None or str(r["atualizado_em"]) > str(out["em"])):
            out["em"], out["por"] = r["atualizado_em"], r.get("atualizado_por")
    return out


def versao(c: dict | None = None) -> str:
    c = c or carregar()
    return (f"{c['rnd']}|{sorted((k, v['cesta'], v['sem']) for k, v in c['piso'].items())}"
            f"|{sorted((k, v['sobe'], v['desce']) for k, v in c.get('dpdv', {}).items())}")


def salvar(rnd: str, piso: dict, usuario: str) -> None:
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    db.sb().table(TABELA).upsert([
        {"chave": "arredondamento", "valor": {"rnd": rnd}, "atualizado_em": agora, "atualizado_por": usuario},
        {"chave": "piso", "valor": piso, "atualizado_em": agora, "atualizado_por": usuario},
    ], on_conflict="chave").execute()
    carregar.clear()


def salvar_delta_pdv(dados: dict, usuario: str) -> None:
    """{"BA - Bahia": {"sobe": 80, "desce": 40}, ...}: quanto o novo preço pode subir ou descer sobre o PDV atual."""
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    db.sb().table(TABELA).upsert([{"chave": "delta_pdv", "valor": dados, "atualizado_em": agora, "atualizado_por": usuario}],
                                 on_conflict="chave").execute()
    carregar.clear()
