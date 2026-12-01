"""Universo PP (Primeiro Preço).

Nas categorias ligadas, os produtos se agrupam por categoria + linha + unidade de medida. Em cada grupo um produto é o
"Low Price": ele fica 0,01 abaixo do menor preço de mercado do grupo na filial. Os demais produtos do grupo vão para a
moda da filial. A configuração vale por estado inteiro ou por filial (a filial tem prioridade) e só entra em vigor
depois que o administrador aprova (o administrador grava direto).

- Linha do produto: coluna dim_produto.linha (preenchida pela importação de Proporções, coluna opcional LINHA).
- Unidade de medida: lida da descrição do produto (395G, 1KG, 900ML, 2L...) e gravada em dim_produto.unidade_medida
  onde estiver vazia.
"""
from __future__ import annotations

import datetime as dt
import json
import re

import numpy as np
import pandas as pd
import streamlit as st

from core import db

TABELA = "universo_pp"
COLUNA_LINHA = "linha"
COLUNA_UNIDADE = "unidade_medida"


# ---------------------------------------------------------------- unidade de medida pela descrição
_UN = r"(KG|G|GR|GRS|MG|ML|L|LT|LTS|LITRO|LITROS|M|CM|MM|UN|UND|UNID|UNIDADES|FL|FLS|ROLOS?|SACH[EÊ]S?)"
_RE_MULTI = re.compile(r"(\d+)\s*[Xx]\s*(\d+(?:[.,]\d+)?)\s*" + _UN + r"\b")
_RE_SIMPLES = re.compile(r"(?<![A-Z0-9])(\d+(?:[.,]\d+)?)\s*" + _UN + r"\b")
_NORMAL = {"GR": "G", "GRS": "G", "LT": "L", "LTS": "L", "LITRO": "L", "LITROS": "L", "UND": "UN", "UNID": "UN", "UNIDADES": "UN",
           "FLS": "FL", "ROLO": "ROLO", "ROLOS": "ROLO", "SACHE": "SACHE", "SACHES": "SACHE", "SACHÊ": "SACHE", "SACHÊS": "SACHE"}


def _num(txt: str) -> str:
    v = float(txt.replace(",", "."))
    return str(int(v)) if v.is_integer() else f"{v:g}".replace(".", ",")


def unidade_medida(descricao: str) -> str:
    """'LEITE COND SEMID ITALAC 395G' -> '395G'; 'CERVEJA LATA 12X350ML' -> '12X350ML'; 'ARROZ T1 1 KG' -> '1KG'.

    Pega a última medida da descrição (o código e o tipo do produto vêm antes). 'LT' sozinho é lata, não litro:
    só vira litro quando vem colado a um número (ex.: '2LT'). Sem medida reconhecida: vazio.
    """
    d = re.sub(r"^\s*\d+\s*-\s*", "", str(descricao or "").upper())
    m = list(_RE_MULTI.finditer(d))
    if m:
        q, v, u = m[-1].groups()
        return f"{int(q)}X{_num(v)}{_NORMAL.get(u, u)}"
    m = [x for x in _RE_SIMPLES.finditer(d)]
    if not m:
        q = re.search(r"\b(\d+)\s*X\s*1\b", d)              # ovos 30X1: 30 unidades
        if q:
            return f"{int(q.group(1))}UN"
        if re.search(r"\bKG\s*$", d):                       # vendido por quilo (granel)
            return "KG"
        return ""
    v, u = m[-1].groups()
    return f"{_num(v)}{_NORMAL.get(u, u)}"


def codigo(produto) -> int | None:
    m = re.match(r"\s*(\d+)", str(produto or ""))
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- linha e unidade na dim_produto
@st.cache_data(ttl=12 * 3600, show_spinner=False)
def dimensao() -> pd.DataFrame:
    """id_produto, linha e unidade_medida da dim_produto (só quem tem alguma das duas preenchida)."""
    linhas, ini = [], 0
    try:
        while True:
            lote = (db.sb().table("dim_produto").select(f"id_produto, {COLUNA_LINHA}, {COLUNA_UNIDADE}")
                    .or_(f"{COLUNA_LINHA}.not.is.null,{COLUNA_UNIDADE}.not.is.null").order("id_produto")
                    .range(ini, ini + 999).execute().data or [])
            linhas += lote
            if len(lote) < 1000:
                break
            ini += 1000
    except Exception:
        return pd.DataFrame(columns=["id_produto", "linha", "unidade_medida"])
    return pd.DataFrame(linhas, columns=["id_produto", COLUNA_LINHA, COLUNA_UNIDADE]).rename(
        columns={COLUNA_LINHA: "linha", COLUNA_UNIDADE: "unidade_medida"})


def gravar_linhas(registros: list[dict]) -> int:
    """[{id_produto, linha}] -> grava só nos produtos que já existem na dim_produto (não cria produto)."""
    if not registros:
        return 0
    total = 0
    for i in range(0, len(registros), 2000):
        r = db.sb().rpc("atualizar_linhas", {"dados": registros[i:i + 2000]}).execute()
        total += int(r.data or 0)
    dimensao.clear()
    return total


@st.cache_resource(show_spinner=False, max_entries=4)
def sincronizar_unidades(versao: str, _df: pd.DataFrame) -> int:
    """Uma vez por versão da base: grava a unidade lida da descrição onde a dim_produto ainda não tem."""
    prods = _df[["Produto"]].astype(str).drop_duplicates()
    prods = prods.assign(id_produto=[codigo(p) for p in prods["Produto"]], un=[unidade_medida(p) for p in prods["Produto"]])
    prods = prods[prods["id_produto"].notna() & (prods["un"] != "")]
    tem = set(dimensao().dropna(subset=["unidade_medida"])["id_produto"].astype("int64"))
    novos = [{"id_produto": int(i), "unidade_medida": u} for i, u in zip(prods["id_produto"], prods["un"]) if int(i) not in tem]
    total = 0
    try:
        for i in range(0, len(novos), 2000):
            r = db.sb().rpc("preencher_unidades", {"dados": novos[i:i + 2000]}).execute()
            total += int(r.data or 0)
    except Exception:
        return 0                                # sem a coluna/função no banco ainda: a mesa usa a leitura da descrição
    if total:
        dimensao.clear()
    return total


# ---------------------------------------------------------------- configuração (por estado ou filial)
@st.cache_data(ttl=6 * 3600, show_spinner=False)
def configuracoes() -> pd.DataFrame:
    try:
        d = db.sb().table(TABELA).select("*").execute().data or []
    except Exception:
        d = []
    return pd.DataFrame(d, columns=["estado", "filial", "config", "atualizado_em", "atualizado_por"])


def salvar(estado: str, filiais: list[str], config: dict, por: str) -> int:
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    linhas = [{"estado": estado, "filial": str(f), "config": config, "atualizado_em": agora, "atualizado_por": por} for f in (filiais or [""])]
    db.sb().table(TABELA).upsert(linhas, on_conflict="estado,filial").execute()
    configuracoes.clear()
    return len(linhas)


def remover(estado: str, filial: str) -> None:
    db.sb().table(TABELA).delete().eq("estado", estado).eq("filial", filial).execute()
    configuracoes.clear()


def pedir(usuario: str, estado: str, filiais: list[str], config: dict, linhas: list[dict] | None = None) -> None:
    from core import aprovacoes as ap
    corpo = json.dumps({"estado": estado, "filiais": filiais, "config": config, "linhas": linhas or []}).encode()
    resumo = {"estado": estado, "filiais": len(filiais) or "todas", "categorias": len(config.get("categorias", [])),
              "low_price": len(config.get("low", {})), "linhas_de_produto": len(linhas or [])}
    ap.enviar("universo_pp", usuario, f"Universo PP {estado}", corpo, resumo)


def aplicar_pedido(conteudo: bytes, admin: str) -> str:
    p = json.loads(conteudo)
    lin = gravar_linhas(p.get("linhas") or [])
    n = salvar(p["estado"], p.get("filiais") or [], p["config"], admin)
    return f"Universo PP de {p['estado']} em {n} escopo(s)" + (f"; linha gravada em {lin} produtos" if lin else "")


# ---------------------------------------------------------------- grupos e papel de cada linha da mesa
def atributos(df: pd.DataFrame) -> pd.DataFrame:
    """Um registro por produto da base: código, categoria, linha (dim_produto), unidade (dim_produto ou descrição)."""
    p = df[["Produto", "Categoria"]].astype(str).drop_duplicates("Produto")
    p = p.assign(id_produto=[codigo(x) for x in p["Produto"]], un_lida=[unidade_medida(x) for x in p["Produto"]])
    dim = dimensao()
    if len(dim):
        dim = dim.assign(id_produto=pd.to_numeric(dim["id_produto"], errors="coerce"))
        p = p.merge(dim, on="id_produto", how="left")
    else:
        p = p.assign(linha=None, unidade_medida=None)
    p["linha"] = p["linha"].fillna("").astype(str).str.strip().str.upper()
    p["unidade"] = np.where(p["unidade_medida"].fillna("").astype(str).str.strip() != "",
                            p["unidade_medida"].fillna("").astype(str).str.strip().str.upper(), p["un_lida"])
    return p[["Produto", "id_produto", "Categoria", "linha", "unidade"]]


def chave_grupo(categoria: str, linha: str, unidade: str) -> str:
    return f"{str(categoria).strip().upper()}|{str(linha).strip().upper()}|{str(unidade).strip().upper()}"


def por_linha(b: pd.DataFrame) -> dict:
    """ppg = grupo PP da linha (-1 fora) e ppr = papel (1 Low Price, 2 demais do grupo, 0 fora), pela configuração
    da filial ou, sem ela, do estado."""
    n = len(b)
    vazio = {"ppg": [-1] * n, "ppr": [0] * n}
    cfg = configuracoes()
    if not n or cfg.empty:
        return vazio
    at = atributos(b).set_index("Produto")
    prod = b["Produto"].astype(str)
    cat = prod.map(at["Categoria"]).fillna("").str.upper().to_numpy()
    lin = prod.map(at["linha"]).fillna("").to_numpy()
    un = prod.map(at["unidade"]).fillna("").to_numpy()
    cod = prod.map(at["id_produto"]).to_numpy()
    est = b["Estado"].astype(str).str.split(" - ").str[0].str.strip().to_numpy()
    fil = b["Filial"].astype(str).str.split(" - ").str[0].str.strip().to_numpy()
    por_estado = {r.estado: r.config for r in cfg.itertuples() if str(r.filial) == ""}
    por_filial = {(r.estado, str(r.filial)): r.config for r in cfg.itertuples() if str(r.filial) != ""}
    grupos, ppg, ppr = {}, np.full(n, -1), np.zeros(n, dtype=int)
    for i in range(n):
        c = por_filial.get((est[i], fil[i])) or por_estado.get(est[i])
        if not c or not lin[i] or not un[i]:
            continue
        if cat[i] not in {str(x).strip().upper() for x in c.get("categorias", [])}:
            continue
        k = chave_grupo(cat[i], lin[i], un[i])
        g = grupos.setdefault(k, len(grupos))
        ppg[i] = g
        low = (c.get("low") or {}).get(k)
        ppr[i] = 1 if low is not None and cod[i] == int(low) else 2
    return {"ppg": [int(x) for x in ppg], "ppr": [int(x) for x in ppr]}
