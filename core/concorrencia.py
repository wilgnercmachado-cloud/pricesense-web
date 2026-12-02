"""Concorrência: quais lojas concorrentes cada filial acompanha (aba Concorrência de Filtros e ajustes) — 02/12/2026.

- A lista de cada filial vem do histórico inteiro de pesquisa (HTML + 1067): toda loja que a filial já coletou.
- Tudo começa LIGADO. O administrador desliga as lojas que não são mais da filial (ex.: loja de outra cidade que a filial
  pesquisou semanas atrás). Desligada, a loja sai do preço vencedor, da moda, do gráfico e do cenário crítico da filial.
- Indexação: o administrador associa à filial uma loja de OUTRA filial, com um percentual por curva do item (A, B, C).
  O preço dessa loja x (1 + %) entra na disputa do menor preço como os outros (mesmo recorte de 3 dias e tipos de preço).
- Vale para todos os usuários; só administrador altera. No banco fica só o que foge do padrão (loja desligada ou indexada).
"""
from __future__ import annotations

import datetime as dt
import re

import numpy as np
import pandas as pd
import streamlit as st

from core import db

TABELA = "concorrencia_filial"
COLUNAS = ["filial", "concorrente", "ativo", "indexado", "pct_a", "pct_b", "pct_c", "atualizado_em", "atualizado_por"]


def codigo(nome) -> int | None:
    m = re.match(r"\s*(\d+)", str(nome))
    return int(m.group(1)) if m else None


@st.cache_data(ttl=300, show_spinner=False)
def configuracao() -> pd.DataFrame:
    """Lojas desligadas e indexadas (o resto é o padrão: ligado). Sem a tabela (bloco 23), volta vazio."""
    linhas, pagina = [], 0
    try:
        while True:
            r = db.sb().table(TABELA).select(", ".join(COLUNAS)).order("filial").order("concorrente").range(pagina * 1000, pagina * 1000 + 999).execute()
            d = r.data or []
            linhas += d
            if len(d) < 1000:
                break
            pagina += 1
    except Exception:
        return pd.DataFrame(columns=COLUNAS)
    t = pd.DataFrame(linhas, columns=COLUNAS)
    for c in ("pct_a", "pct_b", "pct_c"):
        t[c] = pd.to_numeric(t[c], errors="coerce").fillna(0.0)
    t["ativo"] = t["ativo"].fillna(True).astype(bool)
    t["indexado"] = t["indexado"].fillna(False).astype(bool)
    return t


def versao(cfg: pd.DataFrame) -> str:
    if cfg is None or cfg.empty:
        return "padrao"
    return str(cfg[["filial", "concorrente", "ativo", "indexado", "pct_a", "pct_b", "pct_c"]].to_records(index=False).tolist())


def pares(h: dict, cfg: pd.DataFrame, fmap: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(pares da conta, pares próprios ligados) em índices da base (filial = _f, concorrente = índice em K).

    No banco ficam os CÓDIGOS (filial e loja concorrente), que não mudam de uma base para outra; fmap: código -> _f.

    pares da conta: associados do histórico menos os desligados + indexados, com pa/pb/pc (%).
    pares próprios ligados: só os associados do histórico que continuam ligados (gráfico e cenário crítico).
    """
    hist = pd.DataFrame({"f": np.asarray(h["fil_conc_f"]).astype(np.int64), "k": np.asarray(h["fil_conc_k"]).astype(np.int64)}).drop_duplicates()
    nomes = list(h.get("K") or [])
    cod_k = pd.Series([codigo(n) for n in nomes], dtype="float")
    hist["cod"] = cod_k.reindex(hist["k"].to_numpy()).to_numpy()
    if cfg is None or cfg.empty:
        conta = hist[["f", "k"]].assign(pa=0.0, pb=0.0, pc=0.0)
        return conta, hist[["f", "k"]]
    cfg = cfg.assign(f=[fmap.get(int(x), -1) for x in cfg["filial"]])
    cfg = cfg[cfg["f"] >= 0]
    off = cfg.loc[~cfg["ativo"], ["f", "concorrente"]].rename(columns={"concorrente": "cod"})
    off = off.astype({"f": "int64", "cod": "float"}).assign(_off=1)
    proprios = hist.merge(off, on=["f", "cod"], how="left")
    proprios = proprios[proprios["_off"].isna()][["f", "k"]]
    idx = cfg[cfg["ativo"] & cfg["indexado"]]
    k_do_cod = {int(c): k for k, c in enumerate(cod_k) if np.isfinite(c)}
    ind = pd.DataFrame({"f": idx["f"].astype("int64").to_numpy(),
                        "k": [k_do_cod.get(int(c), -1) for c in idx["concorrente"]],
                        "pa": idx["pct_a"].to_numpy(dtype=float), "pb": idx["pct_b"].to_numpy(dtype=float), "pc": idx["pct_c"].to_numpy(dtype=float)})
    ind = ind[ind["k"] >= 0]
    conta = pd.concat([proprios.merge(ind[["f", "k"]].assign(_i=1), on=["f", "k"], how="left").query("_i != _i")[["f", "k"]].assign(pa=0.0, pb=0.0, pc=0.0),
                       ind], ignore_index=True)
    return conta, proprios


def salvar(filial: int, desligados: list[int], indexados: list[dict], usuario: str) -> int:
    """Grava a configuração de uma filial (substitui a anterior dela). indexados: [{concorrente, pct_a, pct_b, pct_c}]."""
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    regs = {}
    for c in desligados:
        regs[int(c)] = {"filial": int(filial), "concorrente": int(c), "ativo": False, "indexado": False, "pct_a": 0, "pct_b": 0, "pct_c": 0}
    for x in indexados:
        c = int(x["concorrente"])
        regs[c] = {"filial": int(filial), "concorrente": c, "ativo": True, "indexado": True,
                   "pct_a": float(x.get("pct_a") or 0), "pct_b": float(x.get("pct_b") or 0), "pct_c": float(x.get("pct_c") or 0)}
    for r in regs.values():
        r.update({"atualizado_em": agora, "atualizado_por": usuario})
    db.sb().table(TABELA).delete().eq("filial", int(filial)).execute()
    if regs:
        db.sb().table(TABELA).insert(list(regs.values())).execute()
    configuracao.clear()
    return len(regs)


def curva_itens(df: pd.DataFrame) -> np.ndarray:
    """Curva de cada linha (0 = A, 1 = B, 2 = C), a mesma conta da mesa: por filial, pela venda. Itens da cesta são
    classificados entre os itens da cesta (visão padrão "Só cesta"); os outros, entre todos os itens da filial."""
    from core.precificacao import curva_abc
    out = np.full(len(df), 2, dtype=np.int8)
    d = df.reset_index(drop=True)
    com_custo = d["cu"].to_numpy(dtype=float) > 0.09
    mapa = {"A": 0, "B": 1, "C": 2}
    todos = curva_abc(d[com_custo]).map(mapa)
    out[todos.index.to_numpy()] = todos.to_numpy(dtype=np.int8)
    if "Cesta" in d:
        ces = com_custo & (d["Cesta"].astype(str).to_numpy() == "CESTA")
        if ces.any():
            c = curva_abc(d[ces]).map(mapa)
            out[c.index.to_numpy()] = c.to_numpy(dtype=np.int8)
    return out
