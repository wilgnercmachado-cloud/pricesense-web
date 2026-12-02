"""Item crítico: em quantos dias de pesquisa o nosso PDV de varejo ficou acima do menor preço do mercado.

Para cada produto em cada FILIAL, no histórico do relatório (30 dias):
- menor preço de cada dia entre os concorrentes ASSOCIADOS À FILIAL (os mesmos do preço vencedor e da visão "Filial" do
  gráfico), só com coletas válidas: tipos de preço aceitos pela PriceMetrics (regular, promoção, ponto extra), margem de
  mercado entre -40% e +60% e atacado do concorrente não maior que o varejo (mesmo corte do preço vencedor);
- nosso PDV de varejo no mesmo dia (preço do dia da pesquisa, no estado da filial).
Antes (até 02/12/2026) a comparação era com o menor preço do ESTADO inteiro, o que marcava como caro um item que era o
mais barato da praça só porque uma loja de outra cidade estava abaixo.
Crítico = mais caro em 30% ou mais dos dias. Pouca referência (menos de MIN_DIAS dias com as duas pontas) não é
avaliada: a linha fica sem sinal.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LIMITE = 30                  # % (arredondado) acima disso é cenário crítico; de 11 a 30 atenção; até 10 aceitável (02/12/2026)
MIN_DIAS = 5
TIPOS_OK = (0, 1, 4)          # 1-PRECO REGULAR, 5-PROMOCAO, 6-PONTO EXTRA (mesmos tipos do preço vencedor)


def por_linha(b: pd.DataFrame, hist: dict | None) -> dict:
    n = len(b)
    vazio = {"crit": [0] * n, "cpct": [-1] * n, "cdias": [0] * n}
    need = {"dP", "dU", "dK", "dT", "dV", "dA", "oP", "oU", "oT", "oV", "U", "fil_conc_f", "fil_conc_k"}
    if not n or not hist or not need.issubset(hist) or "_p" not in b or "_f" not in b:
        return vazio
    U = list(hist["U"])
    upos = {u: i for i, u in enumerate(U)}
    est = b["Estado"].astype(str).map(upos).fillna(-1).astype(int).to_numpy()
    fil = b["_f"].to_numpy().astype(np.int64)
    prods = np.unique(b["_p"].to_numpy())
    ufs = np.unique(est[est >= 0])
    dP, dU = np.asarray(hist["dP"]), np.asarray(hist["dU"])
    m = np.isin(dP, prods) & np.isin(dU, ufs)
    if not m.any():
        return vazio
    D = pd.DataFrame({"p": dP[m].astype(np.int64), "u": dU[m].astype(np.int64), "k": np.asarray(hist["dK"])[m].astype(np.int64),
                      "t": np.asarray(hist["dT"])[m].astype(np.int64),
                      "v": np.asarray(hist["dV"])[m].astype(np.float64) / 100, "a": np.asarray(hist["dA"])[m].astype(np.float64) / 100})
    if "dTp" in hist:
        D["tp"] = np.asarray(hist["dTp"])[m].astype(np.int64)
        D = D[D["tp"].isin(TIPOS_OK)]
    D = D[D["v"] > 0]
    # corte de erro com o custo do produto no estado
    cu = pd.DataFrame({"p": b["_p"].to_numpy(), "u": est, "cu": pd.to_numeric(b["cu"], errors="coerce").to_numpy()})
    cu = cu[cu["u"] >= 0].groupby(["p", "u"])["cu"].median().rename("cu").reset_index()
    D = D.merge(cu, on=["p", "u"], how="left")
    c = D["cu"].fillna(0).to_numpy()
    margem = (D["v"].to_numpy() - c) / D["v"].to_numpy()
    ok = ((c <= 0.09) | ((margem >= -0.40 - 1e-9) & (margem <= 0.60 + 1e-9))) & ~((D["a"] > 0) & (D["a"] > D["v"] + 1e-9)).to_numpy()
    D = D[ok]
    if D.empty:
        return vazio
    # só os concorrentes associados a cada filial da grade (a coleta vale para cada filial que pesquisa aquela loja)
    filiais = pd.DataFrame({"f": fil, "u": est}).drop_duplicates("f")
    assoc = pd.DataFrame({"f": np.asarray(hist["fil_conc_f"]).astype(np.int64), "k": np.asarray(hist["fil_conc_k"]).astype(np.int64)})
    assoc = assoc.drop_duplicates().merge(filiais, on="f")
    D = D[["p", "u", "k", "t", "v"]].merge(assoc, on=["k", "u"])
    if D.empty:
        return vazio
    mn = D.groupby(["p", "f", "t"])["v"].min().rename("mn").reset_index()
    # nosso PDV do dia (no estado da filial)
    oP, oU = np.asarray(hist["oP"]), np.asarray(hist["oU"])
    mo = np.isin(oP, prods) & np.isin(oU, ufs) & (np.asarray(hist["oT"]) != 255)
    O = pd.DataFrame({"p": oP[mo].astype(np.int64), "u": oU[mo].astype(np.int64), "t": np.asarray(hist["oT"])[mo].astype(np.int64),
                      "nv": np.asarray(hist["oV"])[mo].astype(np.float64) / 100})
    O = O[O["nv"] > 0].groupby(["p", "u", "t"])["nv"].mean().reset_index()
    j = mn.merge(filiais, on="f").merge(O, on=["p", "u", "t"])
    if j.empty:
        return vazio
    j["caro"] = j["nv"] > j["mn"] + 0.005
    r = j.groupby(["p", "f"]).agg(dias=("caro", "size"), caros=("caro", "sum")).reset_index()
    r["pct"] = r["caros"] / r["dias"]
    idx = pd.MultiIndex.from_frame(pd.DataFrame({"p": b["_p"].to_numpy().astype(np.int64), "f": fil}))
    r = r.set_index(["p", "f"]).reindex(idx)
    dias = r["dias"].fillna(0).to_numpy().astype(int)
    pct = r["pct"].to_numpy()
    valido = (dias >= MIN_DIAS) & np.isfinite(pct)
    crit = valido & (np.round(np.nan_to_num(pct) * 100) > LIMITE)
    return {"crit": crit.astype(int).tolist(),
            "cpct": np.where(valido, np.round(np.nan_to_num(pct) * 100), -1).astype(int).tolist(),
            "cdias": np.where(valido, dias, 0).astype(int).tolist()}
