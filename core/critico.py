"""Item crítico: em quantos dias de pesquisa o nosso PDV de varejo ficou acima do menor preço do mercado.

Para cada produto em cada estado, no histórico do relatório (30 dias):
- menor preço do mercado de cada dia, só com coletas válidas: tipos de preço aceitos pela PriceMetrics (regular, promoção,
  ponto extra), margem de mercado entre -40% e +60% e atacado do concorrente não maior que o varejo (mesmo corte do
  preço vencedor);
- nosso PDV de varejo no mesmo dia (preço do dia da pesquisa).
Crítico = mais caro em 30% ou mais dos dias. Pouca referência (menos de MIN_DIAS dias com as duas pontas) não é
avaliada: a linha fica sem sinal.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LIMITE = 0.30
MIN_DIAS = 5
TIPOS_OK = (0, 1, 4)          # 1-PRECO REGULAR, 5-PROMOCAO, 6-PONTO EXTRA (mesmos tipos do preço vencedor)


def por_linha(b: pd.DataFrame, hist: dict | None) -> dict:
    n = len(b)
    vazio = {"crit": [0] * n, "cpct": [-1] * n, "cdias": [0] * n}
    need = {"dP", "dU", "dT", "dV", "dA", "oP", "oU", "oT", "oV", "U"}
    if not n or not hist or not need.issubset(hist) or "_p" not in b:
        return vazio
    U = list(hist["U"])
    upos = {u: i for i, u in enumerate(U)}
    est = b["Estado"].astype(str).map(upos).fillna(-1).astype(int).to_numpy()
    prods = np.unique(b["_p"].to_numpy())
    ufs = np.unique(est[est >= 0])
    dP, dU = np.asarray(hist["dP"]), np.asarray(hist["dU"])
    m = np.isin(dP, prods) & np.isin(dU, ufs)
    if not m.any():
        return vazio
    D = pd.DataFrame({"p": dP[m].astype(np.int64), "u": dU[m].astype(np.int64), "t": np.asarray(hist["dT"])[m].astype(np.int64),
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
    mn = D.groupby(["p", "u", "t"])["v"].min().rename("mn")
    oP, oU = np.asarray(hist["oP"]), np.asarray(hist["oU"])
    mo = np.isin(oP, prods) & np.isin(oU, ufs) & (np.asarray(hist["oT"]) != 255)
    O = pd.DataFrame({"p": oP[mo].astype(np.int64), "u": oU[mo].astype(np.int64), "t": np.asarray(hist["oT"])[mo].astype(np.int64),
                      "nv": np.asarray(hist["oV"])[mo].astype(np.float64) / 100})
    O = O[O["nv"] > 0].groupby(["p", "u", "t"])["nv"].mean()
    j = pd.concat([mn, O], axis=1, join="inner").reset_index()
    if j.empty:
        return vazio
    j["caro"] = j["nv"] > j["mn"] + 0.005
    r = j.groupby(["p", "u"]).agg(dias=("caro", "size"), caros=("caro", "sum")).reset_index()
    r["pct"] = r["caros"] / r["dias"]
    idx = pd.MultiIndex.from_frame(pd.DataFrame({"p": b["_p"].to_numpy().astype(np.int64), "u": est.astype(np.int64)}))
    r = r.set_index(["p", "u"]).reindex(idx)
    dias = r["dias"].fillna(0).to_numpy().astype(int)
    pct = r["pct"].to_numpy()
    valido = (dias >= MIN_DIAS) & np.isfinite(pct)
    crit = valido & (pct >= LIMITE - 1e-9)
    return {"crit": crit.astype(int).tolist(),
            "cpct": np.where(valido, np.round(np.nan_to_num(pct) * 100), -1).astype(int).tolist(),
            "cdias": np.where(valido, dias, 0).astype(int).tolist()}
