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
           "id_marca", "marca", "id_pai", "proporcao", "linha", "unidade_medida"]
INTEIRAS = {"id_produto", "id_fornecedor", "id_categoria_comercial", "id_marca", "id_pai"}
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
    df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]
    if "id_produto" not in df.columns:
        raise ErroDimensao("O arquivo precisa da coluna id_produto.")
    usar = [c for c in COLUNAS if c in df.columns]
    df = df[usar].copy()
    for c in usar:
        s = df[c].astype(str).str.strip().replace({"": None, "nan": None, "None": None, "NULL": None, "null": None})
        if c in INTEIRAS:
            df[c] = pd.to_numeric(s, errors="coerce").round().astype("Int64")
        elif c in DECIMAIS:
            df[c] = pd.to_numeric(s.str.replace(",", ".", regex=False), errors="coerce")
        else:
            df[c] = s.str.upper() if c in ("linha", "unidade_medida") else s
    df = df[df["id_produto"].notna()].drop_duplicates("id_produto", keep="last").reset_index(drop=True)
    if df.empty:
        raise ErroDimensao("Nenhuma linha com id_produto válido.")
    return df


def resumo(df: pd.DataFrame) -> dict:
    tem = lambda c: int(df[c].notna().sum()) if c in df else 0
    return {"produtos": len(df), "colunas": [c for c in COLUNAS if c in df], "com_linha": tem("linha"), "com_unidade": tem("unidade_medida")}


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
        r = db.sb().rpc("importar_dim_produto", {"dados": _registros(df.iloc[i:i + LOTE])}).execute()
        d = r.data or {}
        ins += int(d.get("inseridos", 0)); upd += int(d.get("atualizados", 0)); ign += int(d.get("ignorados", 0))
        if progresso:
            progresso(min(total, i + LOTE), total)
    try:
        from core import universo_pp as up
        up.dimensao.clear()
    except Exception:
        pass
    return {"inseridos": ins, "atualizados": upd, "ignorados": ign, "total": total}
