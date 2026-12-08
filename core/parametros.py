"""Regra de Negócio (formação do novo preço): formato de acompanhamento (Mercado − 0,01 ou Curva de venda, com o % de
cada curva), e delta seguro (subindo e descendo, para pesquisa acima e abaixo do custo).

Uma regra única para toda a equipe, por estado inteiro ou por filiais de um estado (a filial tem prioridade).
Administrador grava direto; os demais enviam o pedido e o administrador aprova. Sem regra: Mercado − 0,01.
"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pandas as pd
import streamlit as st

from core import db

TABELA = "parametros_preco"
EQUIPE = "EQUIPE"                      # a regra é da equipe: gravada com este "usuário"
# delta seguro (pesquisa x moda), 08/12/2026: subindo (pesquisa acima da moda) e descendo (abaixo da moda), cada um para pesquisa
# acima do custo (delta_acima / delta_acima_desce) e abaixo do custo (delta_abaixo / delta_abaixo_desce). Regra antiga sem o
# "descendo" usa o mesmo valor do "subindo" (era ± igual para os dois lados).
PADRAO = {"curva_a": 100.0, "curva_b": 100.0, "curva_c": 100.0, "delta_acima": 25.0, "delta_abaixo": 15.0,
          "delta_acima_desce": 25.0, "delta_abaixo_desce": 15.0}
DESCE = {"delta_acima_desce": "delta_acima", "delta_abaixo_desce": "delta_abaixo"}
CAMPOS = list(PADRAO)
FORMATOS = {"mercado": "Mercado − 0,01", "curva": "Curva de venda"}


@st.cache_data(ttl=6 * 3600, show_spinner=False)     # muda só pelo site, que limpa o cache ao gravar
def carregar(usuario: str = EQUIPE) -> pd.DataFrame:
    try:
        d = db.sb().table(TABELA).select("*").eq("usuario", EQUIPE).execute().data or []
    except Exception:
        d = []
    t = pd.DataFrame(d, columns=["usuario", "estado", "filial", "formato", *CAMPOS, "atualizado_em", "atualizado_por"])
    t["formato"] = t["formato"].fillna("curva").replace("", "curva")     # regras antigas (sem formato) eram de curva
    for novo, velho in DESCE.items():                                   # regra antiga: descendo = subindo
        t[novo] = pd.to_numeric(t[novo], errors="coerce").fillna(pd.to_numeric(t[velho], errors="coerce"))
    return t


def _valor(valores: dict, k: str) -> float:
    return float(valores[k] if valores.get(k) is not None else valores.get(DESCE.get(k, k), PADRAO[k]))


def salvar(usuario: str, estado: str, filiais: list[str], valores: dict, por: str) -> int:
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    alvos = filiais or [""]                                    # vazio = o estado inteiro
    linhas = [{"usuario": EQUIPE, "estado": estado, "filial": str(f), "formato": valores.get("formato", "mercado"),
               **{k: _valor(valores, k) for k in CAMPOS}, "atualizado_em": agora, "atualizado_por": por} for f in alvos]
    try:
        db.sb().table(TABELA).upsert(linhas, on_conflict="usuario,estado,filial").execute()
    except Exception as exc:
        if "desce" in str(exc):
            raise RuntimeError("o banco ainda não tem os campos do delta descendo: rode o bloco 24 (supabase/bloco_24_delta_descendo.sql)") from exc
        raise
    carregar.clear()
    return len(linhas)


def remover(usuario: str, estado: str, filial: str) -> None:
    db.sb().table(TABELA).delete().eq("usuario", EQUIPE).eq("estado", estado).eq("filial", filial).execute()
    carregar.clear()


def pedir(usuario: str, estado: str, filiais: list[str], valores: dict) -> None:
    from core import aprovacoes as ap
    corpo = json.dumps({"usuario": usuario, "estado": estado, "filiais": filiais, "valores": valores}).encode()
    resumo = {"estado": estado, "filiais": len(filiais) or "todas", "formato": FORMATOS.get(valores.get("formato"), ""),
              **{k: valores.get(k) for k in CAMPOS}}
    ap.enviar("parametros", usuario, f"Regra de Negócio {estado}", corpo, resumo)


def aplicar_pedido(conteudo: bytes, admin: str) -> str:
    p = json.loads(conteudo)
    n = salvar(p["usuario"], p["estado"], p.get("filiais") or [], p["valores"], admin)
    return f"Regra de Negócio de {p['estado']} em {n} escopo(s), pedida por {p['usuario']}"


def por_linha(b: pd.DataFrame, params: pd.DataFrame) -> dict:
    """Parâmetros de cada linha da mesa: filial > estado > padrão. Devolve o % da curva da linha (None sem parâmetro) e os deltas."""
    n = len(b)
    if not n:
        return {"cp": [], "dla": [], "dlb": [], "dlad": [], "dlbd": []}
    est = b["Estado"].astype(str).str.split(" - ").str[0].str.strip().to_numpy()
    fil = b["Filial"].astype(str).str.split(" - ").str[0].str.strip().to_numpy()
    curva = b["Curva"].astype(str).to_numpy() if "Curva" in b else np.array(["C"] * n)
    cp = np.full(n, np.nan); dla = np.full(n, PADRAO["delta_acima"]); dlb = np.full(n, PADRAO["delta_abaixo"])
    dlad = np.full(n, PADRAO["delta_acima_desce"]); dlbd = np.full(n, PADRAO["delta_abaixo_desce"])
    if params is not None and len(params):
        for nivel in ("estado", "filial"):                    # estado primeiro; a filial sobrescreve
            sub = params[(params["filial"].astype(str) == "") if nivel == "estado" else (params["filial"].astype(str) != "")]
            for _, r in sub.iterrows():
                m = (est == str(r["estado"])) if nivel == "estado" else ((est == str(r["estado"])) & (fil == str(r["filial"])))
                if not m.any():
                    continue
                pct = np.where(curva == "A", r["curva_a"], np.where(curva == "B", r["curva_b"], r["curva_c"]))
                cp[m] = pct[m] if str(r.get("formato") or "curva") == "curva" else np.nan     # Mercado − 0,01: sem %
                dla[m] = float(r["delta_acima"]); dlb[m] = float(r["delta_abaixo"])
                dlad[m] = float(r["delta_acima_desce"]); dlbd[m] = float(r["delta_abaixo_desce"])
    r2 = lambda a: [round(float(x), 2) if x == x else None for x in a]
    return {"cp": r2(cp), "dla": r2(dla), "dlb": r2(dlb), "dlad": r2(dlad), "dlbd": r2(dlbd)}
