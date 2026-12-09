"""Importação da dimensão de produtos (Administração): o arquivo cruza com a dim_produto do Supabase.

Produto que já existe é atualizado com o que vier preenchido (célula vazia mantém o valor atual); produto novo é
incluído; quem não está no arquivo fica como está. Gravação em lotes pela função importar_dim_produto (bloco 20).
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd

from core import db

COLUNAS = ["id_produto", "id_fornecedor", "produto", "departamento", "id_categoria_comercial", "categoria_comercial",
           "id_marca", "marca", "id_pai", "proporcao", "linha", "unidade_medida", "secaoprice", "estrategia"]
INTEIRAS = {"id_produto", "id_fornecedor", "id_categoria_comercial", "id_marca", "id_pai", "estrategia"}
DECIMAIS = {"proporcao"}
LOTE = 4000


class ErroDimensao(Exception):
    pass


def ler(arquivo) -> pd.DataFrame:
    nome = getattr(arquivo, "name", "arquivo").lower()
    bruto = arquivo.getvalue() if hasattr(arquivo, "getvalue") else arquivo.read()
    if nome.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(bruto), dtype=str)
    else:
        texto = bruto.decode("utf-8-sig", errors="replace")
        sep = ";" if texto[:2000].count(";") >= texto[:2000].count(",") else ","
        df = pd.read_csv(io.StringIO(texto), sep=sep, dtype=str, keep_default_na=False)
    import unicodedata
    df.columns = [unicodedata.normalize("NFKD", str(c)).encode("ascii", "ignore").decode().strip().lower().replace(" ", "_") for c in df.columns]
    df = df.rename(columns={"secao_price": "secaoprice", "secao": "secaoprice", "estrategia_produto": "estrategia"})
    if "id_produto" not in df.columns:
        raise ErroDimensao("O arquivo precisa da coluna id_produto.")
    usar = [c for c in COLUNAS if c in df.columns]
    df = df[usar].copy()
    for c in usar:
        s = df[c].astype(str).str.strip().replace({"": None, "nan": None, "None": None, "NULL": None, "null": None})
        if c in INTEIRAS:
            if c == "estrategia":                          # aceita "3" ou "3 - VOLUME"
                s = s.str.extract(r"^\s*(\d+)", expand=False)
            df[c] = pd.to_numeric(s, errors="coerce").round().astype("Int64")
        elif c in DECIMAIS:
            df[c] = pd.to_numeric(s.str.replace(",", ".", regex=False), errors="coerce")
        else:
            df[c] = s.str.upper() if c in ("linha", "unidade_medida", "secaoprice") else s
    df = df[df["id_produto"].notna()].drop_duplicates("id_produto", keep="last").reset_index(drop=True)
    if df.empty:
        raise ErroDimensao("Nenhuma linha com id_produto válido.")
    return df


def resumo(df: pd.DataFrame) -> dict:
    tem = lambda c: int(df[c].notna().sum()) if c in df else 0
    return {"produtos": len(df), "colunas": [c for c in COLUNAS if c in df], "com_linha": tem("linha"), "com_unidade": tem("unidade_medida"),
            "com_secao": tem("secaoprice"), "com_estrategia": tem("estrategia")}


def _registros(lote: pd.DataFrame) -> list[dict]:
    out = []
    for r in lote.to_dict("records"):
        out.append({k: (None if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA else
                        int(v) if k in INTEIRAS else float(v) if k in DECIMAIS else v) for k, v in r.items()})
    return out


def importar(df: pd.DataFrame, progresso=None) -> dict:
    ins = upd = ign = 0
    total = len(df)
    for i in range(0, total, LOTE):
        try:
            r = db.sb().rpc("importar_dim_produto", {"dados": _registros(df.iloc[i:i + LOTE])}).execute()
        except Exception as exc:
            if any(c in str(exc) for c in ("secaoprice", "estrategia")):
                raise ErroDimensao("O banco ainda não tem as colunas SECAOPRICE e ESTRATEGIA: rode o bloco 25 "
                                   "(supabase/bloco_25_secaoprice_estrategia.sql).") from exc
            raise
        d = r.data or {}
        ins += int(d.get("inseridos", 0)); upd += int(d.get("atualizados", 0)); ign += int(d.get("ignorados", 0))
        if progresso:
            progresso(min(total, i + LOTE), total)
    try:
        from core import universo_pp as up
        up.dimensao.clear()
    except Exception:
        pass
    _atributos.clear()                       # SECAOPRICE e estratégia novas valem na hora
    from core import fotografia
    fotografia.mudou()
    return {"inseridos": ins, "atualizados": upd, "ignorados": ign, "total": total}


# ---------------------------------------------------------------- atributos para a extração da Revisão de margem
def _codigo_linha(txt) -> int | None:
    """LINHA "172 - 36.1293.172 - PO" -> 172 (como a macro: depois do 2º ponto, antes do " - "); "172 - PO" -> 172."""
    import re
    s = str(txt or "")
    m = re.search(r"\d+\.\d+\.(\d+)", s) or re.match(r"\s*(\d+)", s)
    return int(m.group(1)) if m else None


def _codigo_inicio(txt) -> int | None:
    import re
    m = re.match(r"\s*(\d+)", str(txt or ""))
    return int(m.group(1)) if m else None


def atributos(ids: tuple[int, ...]) -> dict:
    """{id_produto: {"sec", "sc", "ln", "lc", "est"}} lidos da dim_produto, para a extração (cache de 12 h por lista)."""
    return _atributos(tuple(sorted({int(i) for i in ids})))


import streamlit as _st  # noqa: E402


@_st.cache_data(ttl=12 * 3600, show_spinner=False, max_entries=8)
def _atributos(ids: tuple[int, ...]) -> dict:
    out, sem_colunas = {}, False
    for i in range(0, len(ids), 300):
        lote = list(ids[i:i + 300])
        try:
            d = db.sb().table("dim_produto").select("id_produto, linha, secaoprice, estrategia").in_("id_produto", lote).execute().data or []
        except Exception:
            sem_colunas = True                              # bloco 25 ainda não rodou: só a linha
            try:
                d = db.sb().table("dim_produto").select("id_produto, linha").in_("id_produto", lote).execute().data or []
            except Exception:
                d = []
        for r in d:
            est = r.get("estrategia")
            out[int(r["id_produto"])] = {"sec": r.get("secaoprice") or "", "sc": _codigo_inicio(r.get("secaoprice")),
                                         "ln": r.get("linha") or "", "lc": _codigo_linha(r.get("linha")),
                                         "est": int(est) if est not in (None, "") else None}
    return {"itens": out, "sem_colunas": sem_colunas}
