"""Inteligência de mercado a partir da base do Competitividade Pricing GMAT (sem upload).

Usado pela tela inicial (painel por estado) e pela Pesquisa de Mercado (MarketMetrics).
"""
from __future__ import annotations

import base64
import gzip
import json

import numpy as np
import pandas as pd
import streamlit as st


PAINEIS: dict = {}          # painel da tela inicial já calculado, por versão (abre o início sem esperar)


def base_padrao():
    """(df, meta, relatório) do Competitividade Pricing GMAT mais recente, ou None."""
    from views import regular
    return regular.base_atual()          # HTML + 1067 do dia, quando houver


def _gz(obj) -> str:
    return base64.b64encode(gzip.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(), 6)).decode()


@st.cache_resource(show_spinner=False, max_entries=4)
def painel_estados(versao: str, _df: pd.DataFrame, _meta: dict, _regras: pd.DataFrame | None) -> dict:
    """Indicadores por estado: IP, oportunidade de captura de margem, investimento abaixo do custo e margens fora das regras."""
    from core import profimetrics as pf
    df = _df[(_df["cu"] > 0.09) & (_df["vm"] > 0)]
    def cod(s):                                   # código pela categoria (rápido em 478 mil linhas)
        if hasattr(s, "cat"):
            cats = pd.Series(s.cat.categories.astype(str)).str.split(" - ").str[0].str.strip().to_numpy()
            return pd.Series(cats[s.cat.codes.to_numpy()], index=s.index)
        return s.astype(str).str.split(" - ").str[0].str.strip()
    r = pf.regras_por_item(cod(df["Filial"]), cod(df["Produto"]), _regras) if _regras is not None and len(_regras) else None
    cu, vm, mk = df["cu"].to_numpy(float), df["vm"].to_numpy(float), df["mk"].to_numpy(float)
    venda = df["venda"].to_numpy(float)
    un = np.where(vm > 0, venda / np.where(vm > 0, vm, 1), 0)
    cesta = (df["Cesta"].astype(str) == "CESTA").to_numpy() if "Cesta" in df else np.zeros(len(df), bool)
    mmax = np.where(np.isnan(r["mrg_max"].to_numpy()), 30.0, r["mrg_max"].to_numpy()) if r is not None else np.full(len(df), 30.0)
    mmin_pf = r["mrg_min"].to_numpy() if r is not None else np.full(len(df), np.nan)
    mmin = np.where(cesta, -15.0, np.where(np.isnan(mmin_pf), 0.0, mmin_pf))
    marg = (vm - cu) / vm * 100
    tem_mk = mk > 0
    ip = np.where(tem_mk, vm / np.where(tem_mk, mk, 1), np.nan)
    opor = np.where(tem_mk & (vm < mk - 0.01), (mk - 0.01 - vm) * un, 0)          # margem que dá para capturar sem passar do mercado
    inv = np.where(vm < cu, (cu - vm) * un, 0)                                    # investimento: venda abaixo do custo
    est = df["Estado"].astype(str).to_numpy()
    linhas = []
    for e in sorted(set(est)):
        m = est == e
        w = np.where(un[m] > 0, un[m], 1)
        ipm = np.nansum(vm[m][tem_mk[m]] * w[tem_mk[m]]) / max(1e-9, np.nansum(mk[m][tem_mk[m]] * w[tem_mk[m]]))
        mg = np.nansum((vm[m] - cu[m]) * un[m]) / max(1e-9, np.nansum(vm[m] * un[m]))
        linhas.append({"uf": e, "itens": int(m.sum()), "ip": round(float(ipm), 4), "margem": round(float(mg), 4), "venda": round(float(venda[m].sum())),
                       "acima_mercado": int(np.nansum((ip[m] > 1.009))), "abaixo_mercado": int(np.nansum(ip[m] < 0.99)),
                       "opor_cesta": round(float(opor[m & cesta].sum())), "opor_nao": round(float(opor[m & ~cesta].sum())),
                       "inv_cesta": round(float(inv[m & cesta].sum())), "inv_nao": round(float(inv[m & ~cesta].sum())),
                       "acima_max": int((marg[m] > mmax[m]).sum()), "abaixo_min": int((marg[m] < mmin[m]).sum()),
                       "sem_pesquisa": int((~tem_mk[m]).sum())})
    # série diária do IP por estado (nosso preço médio ÷ menor preço do mercado, no histórico de 30 dias)
    serie = {}
    h = _meta.get("hist")
    if h and {"dP", "dU", "dT", "dV", "oP", "oU", "oT", "oV"}.issubset(h):
        d = pd.DataFrame({"p": h["dP"], "u": h["dU"], "t": h["dT"], "v": h["dV"]})
        d = d[d["v"] > 0].groupby(["u", "t", "p"], as_index=False)["v"].min()
        o = pd.DataFrame({"p": h["oP"], "u": h["oU"], "t": h["oT"], "v": h["oV"]})
        o = o[o["v"] > 0].groupby(["u", "t", "p"], as_index=False)["v"].mean()
        j = d.merge(o, on=["u", "t", "p"], suffixes=("_m", "_n"))
        g = j.groupby(["u", "t"]).agg(n=("v_n", "sum"), m=("v_m", "sum"), q=("p", "size")).reset_index()
        for u, sub in g.groupby("u"):
            nome = h["U"][int(u)] if int(u) < len(h["U"]) else str(u)
            serie[nome] = [[int(t), round(float(n / m), 4), int(q)] for t, n, m, q in zip(sub["t"], sub["n"], sub["m"], sub["q"])]
    return {"estados": linhas, "serie": serie, "dias": list(h.get("T", [])) if h else []}


@st.cache_resource(show_spinner=False, max_entries=6)
def pacote_mercado(versao: str, uf: str, so_cesta: bool, deps: tuple[str, ...], _df: pd.DataFrame, _meta: dict) -> tuple[str, int]:
    """Histórico de 30 dias do estado (coletas por concorrente e nosso preço) com os dados atuais de cada produto."""
    h = _meta.get("hist")
    if not h:
        return "", 0
    b = _df[_df["Estado"].astype(str) == uf]
    if so_cesta and "Cesta" in b:
        b = b[b["Cesta"].astype(str) == "CESTA"]
    if deps:
        b = b[b["Departamento"].astype(str).isin(deps)]
    if b.empty or uf not in h["U"]:
        return "", 0
    ui = h["U"].index(uf)
    w = np.where(b["vm"] > 0, b["venda"] / b["vm"].where(b["vm"] > 0, 1), 0)
    prod = (b.assign(_w=w).groupby("_p", observed=True)
              .agg(nome=("Produto", "first"), dep=("Departamento", "first"), cat=("Categoria", "first"), vm=("vm", "median"), cu=("cu", "median"),
                   venda=("venda", "sum"), un=("_w", "sum"), filiais=("Filial", "nunique"), cesta=("Cesta", "first")).reset_index())
    pos = {int(p): k for k, p in enumerate(prod["_p"])}
    m = (h["dU"] == ui) & np.isin(h["dP"], prod["_p"].to_numpy())
    mo = (h["oU"] == ui) & np.isin(h["oP"], prod["_p"].to_numpy()) & (h["oT"] != 255)
    ks, kinv = np.unique(h["dK"][m], return_inverse=True)
    mapa = np.vectorize(lambda x: pos[int(x)], otypes=[np.int32])
    dados = {
        "uf": uf, "T": list(h["T"]), "K": [str(h["K"][x]) for x in ks], "KE": [str(h["KE"][x]) if x < len(h.get("KE", [])) else "" for x in ks],
        "prod": [str(x) for x in prod["nome"]], "dep": [str(x) for x in prod["dep"]], "cat": [str(x) for x in prod["cat"]],
        "vm": [round(float(x), 2) for x in prod["vm"]], "cu": [round(float(x), 2) for x in prod["cu"]], "venda": [round(float(x)) for x in prod["venda"]],
        "un": [round(float(x), 1) for x in prod["un"]], "fil": [int(x) for x in prod["filiais"]], "cesta": [1 if str(x) == "CESTA" else 0 for x in prod["cesta"]],
        "dp": mapa(h["dP"][m]).tolist() if m.any() else [], "dk": kinv.astype(int).tolist(), "dt": h["dT"][m].astype(int).tolist(),
        "dv": h["dV"][m].astype(int).tolist(), "da": h["dA"][m].astype(int).tolist(), "dtp": h["dTp"][m].astype(int).tolist() if "dTp" in h else [],
        "op": mapa(h["oP"][mo]).tolist() if mo.any() else [], "ot": h["oT"][mo].astype(int).tolist(), "ov": h["oV"][mo].astype(int).tolist(), "oa": h["oA"][mo].astype(int).tolist(),
    }
    return _gz(dados), int(m.sum())


# ================================================================ Market Metrics (tela nova)
TIPO_ENCARTE = 2                 # tipo de preço da coleta: 0 regular, 1 promoção, 2 encarte, 3 mídia, 4 ponto extra...
LIMITE_LINHAS_FILIAL = 150_000   # acima disso, as linhas por filial não vão para a tela (peça menos estados)


def _metricas(D: pd.DataFrame, chaves: list[str]) -> pd.DataFrame:
    """Para cada grupo (produto, ou produto x estado): coletas, concorrentes, menor recente, menor histórico, moda,
    frequência da moda e preço de encarte. Preços em centavos; k = índice do concorrente; t = índice do dia."""
    g = D.groupby(chaves, sort=False)
    out = pd.DataFrame({"col": g.size(), "nk": g["k"].nunique()})
    # menor recente: entre as coletas mais recentes de cada concorrente, a mais barata
    tl = D.groupby(chaves + ["k"], sort=False)["t"].transform("max")
    R = D[D["t"] == tl]
    i = R.groupby(chaves, sort=False)["v"].idxmin()
    r = R.loc[i.values, chaves + ["v", "k", "t"]].set_index(chaves)
    out[["rv", "rk", "rt"]] = r[["v", "k", "t"]]
    ra = R[R["a"] > 0].groupby(chaves, sort=False)["a"].min()
    out["ra"] = ra
    # menor histórico do período
    i = D.groupby(chaves, sort=False)["v"].idxmin()
    h = D.loc[i.values, chaves + ["v", "k", "t"]].set_index(chaves)
    out[["hv", "hk", "ht"]] = h[["v", "k", "t"]]
    out["ha"] = D[D["a"] > 0].groupby(chaves, sort=False)["a"].min()
    # moda do varejo (empate: o menor preço) e frequência = dias distintos (por concorrente) com o preço moda
    c = D.groupby(chaves + ["v"], sort=False).size().rename("n").reset_index().sort_values(chaves + ["n", "v"], ascending=[True] * len(chaves) + [False, True])
    mv = c.drop_duplicates(chaves).set_index(chaves)["v"]
    out["mv"] = mv
    j = D.merge(mv.rename("_m").reset_index(), on=chaves)
    out["fq"] = j[j["v"] == j["_m"]].drop_duplicates(chaves + ["k", "t"]).groupby(chaves, sort=False).size()
    A = D[D["a"] > 0]
    if len(A):
        c = A.groupby(chaves + ["a"], sort=False).size().rename("n").reset_index().sort_values(chaves + ["n", "a"], ascending=[True] * len(chaves) + [False, True])
        out["ma"] = c.drop_duplicates(chaves).set_index(chaves)["a"]
    else:
        out["ma"] = np.nan
    # encarte: o menor preço de encarte do período
    E = D[D["tp"] == TIPO_ENCARTE]
    if len(E):
        i = E.groupby(chaves, sort=False)["v"].idxmin()
        e = E.loc[i.values, chaves + ["v", "k", "t"]].set_index(chaves)
        out[["ev", "ek", "et"]] = e[["v", "k", "t"]]
    else:
        out[["ev", "ek", "et"]] = np.nan
    return out


def _lista(s, inteiro=True):
    """Série -> lista JSON (vazio = -1)."""
    a = pd.to_numeric(s, errors="coerce").to_numpy(dtype=float)
    return [int(x) if x == x else -1 for x in a] if inteiro else [round(float(x), 2) if x == x else -1 for x in a]


@st.cache_resource(show_spinner=False, max_entries=6)
def pacote_mercado_v2(versao: str, ufs: tuple[str, ...], compradores: tuple[str, ...], deps: tuple[str, ...], cats: tuple[str, ...],
                      so_cesta: bool, _df: pd.DataFrame, _meta: dict) -> tuple[str, dict]:
    """Dados da Market Metrics: produtos -> estados -> filiais, cartões e séries por bandeira. Tudo da base já carregada
    no servidor (nada do Supabase). Menor preço, moda e encarte usam o mesmo corte de erro do preço vencedor (margem de
    mercado entre -40% e +60%; atacado maior que o varejo sai); o gráfico mostra a pesquisa como veio."""
    h = _meta.get("hist")
    if not h or not ufs:
        return "", {"produtos": 0}
    b = _df[_df["Estado"].astype(str).isin(ufs)]
    if compradores and "Comprador" in b:
        b = b[b["Comprador"].astype(str).isin(compradores)]
    if deps:
        b = b[b["Departamento"].astype(str).isin(deps)]
    if cats and "Categoria" in b:
        b = b[b["Categoria"].astype(str).isin(cats)]
    if so_cesta and "Cesta" in b:
        b = b[b["Cesta"].astype(str) == "CESTA"]
    U = list(h["U"])
    uis = [U.index(u) for u in ufs if u in U]
    if b.empty or not uis:
        return "", {"produtos": 0}
    col = lambda c: b[c].astype(str) if c in b else pd.Series([""] * len(b), index=b.index)
    w = np.where(b["vm"] > 0, b["venda"] / b["vm"].where(b["vm"] > 0, 1), 0)
    prod = (b.assign(_w=w, _comp=col("Comprador"), _cat=col("Categoria"), _ces=col("Cesta"))
              .groupby("_p", observed=True)
              .agg(nome=("Produto", "first"), dep=("Departamento", "first"), cat=("_cat", "first"), comp=("_comp", "first"),
                   cesta=("_ces", "first"), vm=("vm", "median"), cu=("cu", "median"), venda=("venda", "sum"), fil=("Filial", "nunique"))
              .reset_index())
    P = prod["_p"].to_numpy()
    # coletas do período nos estados escolhidos
    m = np.isin(np.asarray(h["dU"]), uis) & np.isin(np.asarray(h["dP"]), P)
    D = pd.DataFrame({"p": np.asarray(h["dP"])[m].astype(np.int64), "u": np.asarray(h["dU"])[m].astype(np.int64),
                      "k": np.asarray(h["dK"])[m].astype(np.int64), "t": np.asarray(h["dT"])[m].astype(np.int64),
                      "v": np.asarray(h["dV"])[m].astype(np.int64), "a": np.asarray(h["dA"])[m].astype(np.int64),
                      "tp": np.asarray(h["dTp"])[m].astype(np.int64) if "dTp" in h else 0})
    D = D[D["v"] > 0]
    bruto = D
    # corte de erro (igual ao preço vencedor), com o custo do produto no estado
    cu = (b.groupby(["_p", "Estado"], observed=True)["cu"].median().reset_index())
    cu["u"] = [U.index(x) if x in U else -1 for x in cu["Estado"].astype(str)]
    D = D.merge(cu.rename(columns={"_p": "p"})[["p", "u", "cu"]], on=["p", "u"], how="left")
    v, cuv, a = D["v"].to_numpy(float) / 100, D["cu"].fillna(0).to_numpy(float), D["a"].to_numpy(float) / 100
    margem = np.where(v > 0, (v - cuv) / np.where(v > 0, v, 1), 0)
    ok = ((cuv <= 0.09) | ((margem >= -0.40 - 1e-9) & (margem <= 0.60 + 1e-9))) & ~((a > 0) & (a > v + 1e-9))
    D = D[ok].drop(columns=["cu"])
    if D.empty:
        return "", {"produtos": len(prod)}
    mp = _metricas(D, ["p"]).reindex(P)
    me = _metricas(D, ["p", "u"]).reset_index()
    pos = {int(p): i for i, p in enumerate(P)}
    K = [str(x) for x in h.get("K", [])]
    KE = [str(x) if str(x).strip() else K[i] for i, x in enumerate(h.get("KE", []))] if h.get("KE") else K
    # bandeiras (gráficos) e nosso preço por dia
    bruto = bruto.assign(bd=[KE[k] if 0 <= k < len(KE) else "?" for k in bruto["k"]])
    bands = list(bruto.groupby("bd").size().sort_values(ascending=False).index)
    bpos = {x: i for i, x in enumerate(bands)}
    s = bruto.groupby(["p", "bd", "t"], sort=False)["v"].min().reset_index()
    o = pd.DataFrame()
    if {"oP", "oU", "oT", "oV"}.issubset(h) and len(h["oP"]):
        mo = np.isin(np.asarray(h["oU"]), uis) & np.isin(np.asarray(h["oP"]), P) & (np.asarray(h["oT"]) != 255)
        o = pd.DataFrame({"p": np.asarray(h["oP"])[mo], "t": np.asarray(h["oT"])[mo], "v": np.asarray(h["oV"])[mo]})
        o = o[o["v"] > 0].groupby(["p", "t"])["v"].mean().round().reset_index()
    # filiais
    fil_cols = {"Filial": "Filial", "Estado": "Estado", "mk": "mk", "amk": "amk", "mo": "mo", "ma": "ma", "vm": "vm",
                "Concorrente menor": "conc", "Data pesquisa": "data"}
    linhas_fil = len(b)
    F = None
    if linhas_fil <= LIMITE_LINHAS_FILIAL:
        F = b[["_p"] + [c for c in fil_cols if c in b]].copy()
    dados = {
        "ufs": list(ufs), "T": [str(x) for x in h.get("T", [])], "K": K, "B": bands,
        "p": {"nome": [str(x) for x in prod["nome"]], "dep": [str(x) for x in prod["dep"]], "cat": [str(x) for x in prod["cat"]],
              "comp": [str(x) for x in prod["comp"]], "cesta": [1 if str(x) == "CESTA" else 0 for x in prod["cesta"]],
              "vm": _lista(prod["vm"], False), "cu": _lista(prod["cu"], False), "venda": _lista(prod["venda"]), "fil": _lista(prod["fil"])},
        "m": {c: _lista(mp[c]) for c in ["col", "nk", "rv", "ra", "rk", "rt", "hv", "ha", "hk", "ht", "mv", "ma", "fq", "ev", "ek", "et"]},
        "e": {"p": [pos[int(x)] for x in me["p"]], "u": [U[int(x)] for x in me["u"]],
              **{c: _lista(me[c]) for c in ["col", "nk", "rv", "ra", "rk", "rt", "hv", "ha", "hk", "ht", "mv", "ma", "fq", "ev", "ek", "et"]}},
        "s": {"p": [pos[int(x)] for x in s["p"]], "b": [bpos[x] for x in s["bd"]], "t": _lista(s["t"]), "v": _lista(s["v"])},
        "o": {"p": [pos[int(x)] for x in o["p"]] if len(o) else [], "t": _lista(o["t"]) if len(o) else [], "v": _lista(o["v"]) if len(o) else []},
        "f": None if F is None else {
            "p": [pos.get(int(x), -1) for x in F["_p"]], "fil": [str(x) for x in F["Filial"]], "uf": [str(x) for x in F["Estado"]],
            "mk": _lista(F["mk"], False) if "mk" in F else [], "amk": _lista(F["amk"], False) if "amk" in F else [],
            "mo": _lista(F["mo"], False) if "mo" in F else [], "ma": _lista(F["ma"], False) if "ma" in F else [],
            "vm": _lista(F["vm"], False) if "vm" in F else [],
            "conc": [str(x) for x in F["Concorrente menor"]] if "Concorrente menor" in F else [],
            "data": [str(x) for x in F["Data pesquisa"]] if "Data pesquisa" in F else []},
        "f_excesso": F is None,
    }
    return _gz(dados), {"produtos": len(prod), "coletas": int(len(bruto)), "filiais": int(b["Filial"].nunique()), "linhas_fil": linhas_fil}


# ==================================================================================================== Market Metrics v3
LIMITE_LINHAS_V3 = 45_000          # filial x produto na grade (acima disso, a tela pede um recorte menor)
TIPOS_OK_V3 = (0, 1, 4)           # regular, promoção e ponto extra (os mesmos do preço vencedor)


def _recorte_v3(ufs, compradores, deps, cats, filiais, so_cesta, df: pd.DataFrame) -> pd.DataFrame:
    """Linhas filial x produto da grade do Market Metrics para os filtros (a mesma conta no pacote e no diagnóstico)."""
    b = df[df["Estado"].astype(str).isin(ufs)]
    if compradores and "Comprador" in b:
        b = b[b["Comprador"].astype(str).isin(compradores)]
    if deps and "Departamento" in b:
        b = b[b["Departamento"].astype(str).isin(deps)]
    if cats and "Categoria" in b:
        b = b[b["Categoria"].astype(str).isin(cats)]
    if filiais:
        b = b[b["Filial"].astype(str).isin(filiais)]
    if so_cesta and "Cesta" in b:
        b = b[b["Cesta"].astype(str) == "CESTA"]
    return b[b["cu"] > 0.09]


@st.cache_resource(show_spinner=False, max_entries=4)
def pacote_mercado_v3(versao: str, ufs: tuple[str, ...], compradores: tuple[str, ...], deps: tuple[str, ...], cats: tuple[str, ...],
                      filiais: tuple[str, ...], so_cesta: bool, _df: pd.DataFrame, _meta: dict) -> tuple[str, dict]:
    """Market Metrics (02/12/2026): grade filial x produto com o histórico de preço do mercado dia a dia.

    Cada dia da grade = menor preço daquele dia entre as lojas concorrentes LIGADAS da filial (Administração >
    Concorrência), no estado da filial, só regular, promoção e ponto extra e com o mesmo corte de erro do preço
    vencedor (margem de mercado entre -40% e +60% com o custo da filial; atacado maior que o varejo sai).
    Junto vão as coletas brutas dessas lojas (para o gráfico do item) e o nosso PDV do estado por dia.
    Tudo sai da base já carregada no servidor: nada do Supabase."""
    from core import concorrencia as cc
    h = _meta.get("hist")
    if not h or not ufs:
        return "", {"linhas": 0}
    b = _recorte_v3(ufs, compradores, deps, cats, filiais, so_cesta, _df)
    U = list(h["U"])
    if b.empty:
        return "", {"linhas": 0}
    if len(b) > LIMITE_LINHAS_V3:
        return "", {"linhas": int(len(b)), "excesso": True}
    b = b.reset_index(drop=True)
    curva = cc.curva_itens(b)
    sv = lambda c: b[c].astype(str).tolist() if c in b else [""] * len(b)
    num = lambda c, nd=2: [round(float(x), nd) if x == x else -1 for x in pd.to_numeric(b[c], errors="coerce").to_numpy(float)] if c in b else [-1] * len(b)
    # dicionários
    fil_l = sorted(b["Filial"].astype(str).unique())
    fpos = {x: i for i, x in enumerate(fil_l)}
    prod_l = sorted(b["Produto"].astype(str).unique())
    ppos = {x: i for i, x in enumerate(prod_l)}
    rows_p = b["_p"].to_numpy(np.int64)
    rows_f = b["_f"].to_numpy(np.int64)
    rows_u = np.array([U.index(e) if e in U else -1 for e in b["Estado"].astype(str)], dtype=np.int64)
    # lojas ligadas de cada filial (já com a configuração da Concorrência)
    pares = pd.DataFrame({"f": np.asarray(h["fil_conc_f"]).astype(np.int64), "k": np.asarray(h["fil_conc_k"]).astype(np.int64)}).drop_duplicates()
    pares = pares[pares["f"].isin(np.unique(rows_f))]
    fu = pd.DataFrame({"f": rows_f, "u": rows_u}).drop_duplicates("f")
    pares = pares.merge(fu, on="f")
    # coletas dos produtos da grade nos estados das filiais, só das lojas ligadas a alguma filial da grade
    P = np.unique(rows_p)
    m = np.isin(np.asarray(h["dP"]), P) & np.isin(np.asarray(h["dU"]), np.unique(rows_u)) & np.isin(np.asarray(h["dK"]), pares["k"].unique())
    D = pd.DataFrame({"p": np.asarray(h["dP"])[m].astype(np.int64), "u": np.asarray(h["dU"])[m].astype(np.int64),
                      "k": np.asarray(h["dK"])[m].astype(np.int64), "t": np.asarray(h["dT"])[m].astype(np.int64),
                      "v": np.asarray(h["dV"])[m].astype(np.int64), "a": np.asarray(h["dA"])[m].astype(np.int64),
                      "tp": (np.asarray(h["dTp"])[m] if "dTp" in h else np.zeros(int(m.sum()))).astype(np.int64)})
    D = D[D["v"] > 0]
    # grade: menor preço do dia entre as lojas ligadas da filial (tipos válidos e corte de erro)
    linhas = pd.DataFrame({"r": np.arange(len(b)), "p": rows_p, "f": rows_f, "cu": b["cu"].to_numpy(float)})
    V = D[D["tp"].isin(TIPOS_OK_V3)].merge(pares, on=["k", "u"]).merge(linhas, on=["p", "f"])
    vv, cuv, av = V["v"].to_numpy(float) / 100, V["cu"].to_numpy(float), V["a"].to_numpy(float) / 100
    with np.errstate(divide="ignore", invalid="ignore"):
        mg = np.where(vv > 0, (vv - cuv) / vv, np.nan)
    ok = (mg >= -0.40 - 1e-9) & (mg <= 0.60 + 1e-9) & ~((av > 0) & (av > vv + 1e-9))
    V = V[ok].sort_values(["r", "t", "v"]).drop_duplicates(["r", "t"])
    # coletas brutas das lojas para o gráfico do item: produto x estado x loja x dia (todas as coletas)
    pp = pd.Series(range(len(prod_l)), index=prod_l)
    cod_p = b.drop_duplicates("_p").set_index("_p")["Produto"].astype(str)
    D["pi"] = [ppos[cod_p[x]] for x in D["p"]]
    ks = sorted(set(D["k"].tolist()) | set(V["k"].tolist()))
    kpos = {k: i for i, k in enumerate(ks)}
    K = [str(h["K"][k]) if k < len(h["K"]) else str(k) for k in ks]
    KE = [str(h["KE"][k]) if "KE" in h and k < len(h["KE"]) and str(h["KE"][k]).strip() else K[i] for i, k in enumerate(ks)]
    ufs_l = [U[u] for u in sorted(set(rows_u.tolist())) if u >= 0]
    upos = {U.index(x): i for i, x in enumerate(ufs_l)}
    fk = pares.assign(fi=[fpos.get(x, -1) for x in pd.Series(b["Filial"].astype(str).to_numpy(), index=rows_f).groupby(level=0).first().reindex(pares["f"]).fillna("").astype(str)])
    fk = fk[fk["fi"] >= 0]
    # nosso PDV do estado por dia
    o = {"p": [], "u": [], "t": [], "v": []}
    if {"oP", "oU", "oT", "oV"}.issubset(h) and len(h["oP"]):
        mo = np.isin(np.asarray(h["oP"]), P) & np.isin(np.asarray(h["oU"]), list(upos)) & (np.asarray(h["oT"]) != 255)
        od = pd.DataFrame({"p": np.asarray(h["oP"])[mo].astype(np.int64), "u": np.asarray(h["oU"])[mo].astype(np.int64),
                           "t": np.asarray(h["oT"])[mo].astype(np.int64), "v": np.asarray(h["oV"])[mo].astype(np.int64)})
        od = od[od["v"] > 0].groupby(["p", "u", "t"])["v"].mean().round().reset_index()
        o = {"p": [ppos[cod_p[x]] for x in od["p"]], "u": [upos[int(x)] for x in od["u"]], "t": od["t"].astype(int).tolist(), "v": od["v"].astype(int).tolist()}
    kv = b["_kv"].to_numpy(np.int64) if "_kv" in b else np.full(len(b), -1)
    dados = {
        "T": [str(x) for x in h.get("T", [])], "ufs": ufs_l, "fil": fil_l, "prod": prod_l, "K": K, "KE": KE,
        "r": {"f": [fpos[x] for x in b["Filial"].astype(str)], "p": [ppos[x] for x in b["Produto"].astype(str)],
              "u": [upos.get(int(x), -1) for x in rows_u], "cat": sv("Categoria"), "dep": sv("Departamento"), "comp": sv("Comprador"),
              "cesta": [1 if x == "CESTA" else 0 for x in sv("Cesta")], "curva": curva.astype(int).tolist(),
              "cu": num("cu"), "vm": num("vm"), "am": num("am"), "tpdv": sv("Tipo de preço PDV"),
              "mk": num("mk"), "amk": num("amk"), "kv": [kpos.get(int(x), -1) for x in kv], "dpq": sv("Data pesquisa"), "tpq": sv("Tipo de preço"),
              "mo": num("mo"), "ma": num("ma"), "mf": [int(x) if x == x else 0 for x in (b["moda_venc"] if "moda_venc" in b else [0] * len(b))], "mconc": sv("moda_conc"), "venda": num("venda", 0), "est": num("estoque", 0), "dde": num("dde", 0),
              "dir": sv("Diretor regional"), "classif": sv("Classificação"), "idade": num("idade", 0), "mcob": num("meta_cobertura", 0),
              "bred": num("base_red_atacado", 1), "acao": [1 if bool(x) else 0 for x in (b["em_acao"] if "em_acao" in b else [False] * len(b))]},
        "g": {"r": V["r"].astype(int).tolist(), "t": V["t"].astype(int).tolist(), "v": V["v"].astype(int).tolist(),
              "a": V["a"].astype(int).tolist(), "k": [kpos[int(x)] for x in V["k"]], "tp": V["tp"].astype(int).tolist()},
        "c": {"p": D["pi"].astype(int).tolist(), "u": [upos[int(x)] for x in D["u"]], "k": [kpos[int(x)] for x in D["k"]],
              "t": D["t"].astype(int).tolist(), "v": D["v"].astype(int).tolist(), "a": D["a"].astype(int).tolist(), "tp": D["tp"].astype(int).tolist()},
        "fk": {"f": fk["fi"].astype(int).tolist(), "k": [kpos.get(int(x), -1) for x in fk["k"]]},
        "o": o,
        "OG": [str(x) for x in h.get("OG", [])],
    }
    return _gz(dados), {"linhas": int(len(b)), "celulas": int(len(V)), "coletas": int(len(D)), "filiais": len(fil_l), "produtos": len(prod_l)}


# ---------------------------------------------------------------- diagnóstico do preço PDV (Market Metrics)
TIPO_DIAG = "ACOMPANHAMENTO PRICE"


@st.cache_data(ttl=600, show_spinner=False, max_entries=8)
def diagnostico_v3(versao: str, ufs: tuple[str, ...], compradores: tuple[str, ...], deps: tuple[str, ...], cats: tuple[str, ...],
                   filiais: tuple[str, ...], so_cesta: bool, _df: pd.DataFrame, _regras, _travas, _params, _time: dict) -> str:
    """Entradas da regra de negócio da PriceMetrics, com a configuração de hoje, para as linhas da grade que são da
    cesta, têm pesquisa e estão com PDV em ACOMPANHAMENTO PRICE (tipo 21). O navegador refaz a regra com elas e diz o
    que levou ao preço atual. Tudo sai do que o servidor já tem em cache (regras, travas, parâmetros, target, Universo PP)."""
    from core import concorrencia as cc, parametros as pm, profimetrics as pf, target as tg, universo_pp as up
    from core.precificacao import _codigo
    if not ufs:
        return ""
    b = _recorte_v3(ufs, compradores, deps, cats, filiais, so_cesta, _df)
    if b.empty or len(b) > LIMITE_LINHAS_V3:
        return ""
    b = b.reset_index(drop=True)
    curva = cc.curva_itens(b)
    b = b.assign(Curva=np.array(list("ABC"))[curva])
    tp = b["Tipo de preço PDV"].astype(str).str.upper() if "Tipo de preço PDV" in b else pd.Series("", index=b.index)
    ces = b["Cesta"].astype(str) == "CESTA" if "Cesta" in b else pd.Series(False, index=b.index)
    com = (b["mk"] > 0).to_numpy()
    eleg = (ces & tp.str.contains(TIPO_DIAG, regex=False)).to_numpy() & com & (b["vm"] > 0).to_numpy()
    if not eleg.any():
        return ""
    e = b[eleg]
    r2 = lambda a: [round(float(x), 2) if x == x and x is not None else None for x in a]
    # máxima do Profimetrics (sem regra: 30% da mesa)
    if _regras is not None and len(_regras):
        rg = pf.regras_por_item(_codigo(e["Filial"]), _codigo(e["Produto"]), _regras)
        pmax = rg["mrg_max"].to_numpy(dtype=float)
    else:
        pmax = np.full(len(e), np.nan)
    # trava mínima (acordo) por filial + produto
    trava = np.full(len(e), np.nan)
    if _travas is not None and len(_travas):
        t = pd.Series(_travas["margem_min"].to_numpy(dtype=float),
                      index=pd.MultiIndex.from_arrays([_travas["filial"].astype("int64").to_numpy(), _travas["produto"].astype("int64").to_numpy()]))
        t = t[~t.index.duplicated(keep="last")]
        fc = pd.to_numeric(_codigo(e["Filial"]), errors="coerce").fillna(-1).astype("int64").to_numpy()
        pc = pd.to_numeric(_codigo(e["Produto"]), errors="coerce").fillna(-1).astype("int64").to_numpy()
        trava = t.reindex(pd.MultiIndex.from_arrays([fc, pc])).to_numpy(dtype=float)
    par = pm.por_linha(e, _params)
    try:
        tgl = tg.por_linha(e)
    except Exception:
        tgl = {"tgt": [None] * len(e), "tgf": [0] * len(e), "tga": [None] * len(e), "tgp": [0] * len(e)}
    # Universo PP: papel da linha e menor preço de mercado do grupo na filial (entre as linhas com pesquisa da grade)
    ppr, ppm = [0] * len(e), [None] * len(e)
    try:
        bp = b[com]
        ppd = up.por_linha(bp, up.ids_da_base(_df), up.nomes_da_base(_df))
        g = pd.DataFrame({"f": bp["Filial"].astype(str).to_numpy(), "g": np.asarray(ppd["ppg"]), "mk": bp["mk"].to_numpy(float),
                          "r": bp.index.to_numpy(), "ppr": np.asarray(ppd["ppr"])})
        menor = g[g["g"] >= 0].groupby(["f", "g"])["mk"].min()
        g = g.set_index("r")
        for n, r in enumerate(e.index):
            if r in g.index and int(g.at[r, "ppr"]) > 0:
                ppr[n] = int(g.at[r, "ppr"])
                ppm[n] = round(float(menor.get((g.at[r, "f"], g.at[r, "g"]), np.nan)), 2) if g.at[r, "g"] >= 0 else None
    except Exception:
        pass
    piso = (_time or {}).get("piso") or {}
    pc_ = [float((piso.get(str(x)) or {}).get("cesta", -15)) for x in e["Estado"].astype(str)]
    dados = {"rnd": str((_time or {}).get("rnd") or "8"), "i": e.index.astype(int).tolist(),
             "pmax": r2(pmax), "trava": r2(trava), "pc": pc_, "cp": par["cp"], "dla": par["dla"], "dlb": par["dlb"], "dlad": par["dlad"], "dlbd": par["dlbd"],
             "tgt": tgl["tgt"], "tgf": tgl["tgf"], "tgp": tgl.get("tgp", [0] * len(e)), "tga": tgl.get("tga", [None] * len(e)),
             "ppr": ppr, "ppm": ppm, "amk": r2(e["amk"]) if "amk" in e else [None] * len(e)}
    return _gz(dados)
