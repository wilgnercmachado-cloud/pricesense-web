"""Preço target (preço flat do fornecedor) por filial e produto.

Regras combinadas com o usuário:
- arquivo com ID filial | ID Produto | Varejo; Pricing e Comercial sobem, o administrador sempre aprova antes de valer;
- vale 35 dias a partir da aprovação (importação); depois perde a vigência, a menos que chegue um novo envio;
- flag "pode seguir o mercado se for menor", marcada por hierarquia comprador → categoria → fornecedor
  (marcar um nível marca tudo abaixo; basta o item estar debaixo de um nível marcado);
- flag desmarcada: o motor recomenda programar o target (tipo de oferta 11 - comercial), atacado = varejo com a base de
  redução; quando o PDV já está no target com tipo PROMOCAO COMERCIAL (11) ou APP (10), fica sem recomendação até os 35 dias;
- flag marcada: o target vira o preço máximo de varejo para o motor e para o Optimus.

Programação (02/12/2026): cada envio aprovado deixa o filial + produto PENDENTE de programação (programado_em vazio).
Ao abrir a PriceMetrics, um pop-up oferece o arquivo pronto com todos os pendentes (só o filtro de estados vale, cesta ou
não): tipo de oferta 11, início amanhã e fim no início + 34 dias (35 dias), atacado = varejo com a base de redução
(arredondado como na mesa) ou igual ao varejo sem base. Depois o analista confirma que importou e os itens saem da pendência.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import unicodedata
import uuid

import numpy as np
import pandas as pd
import streamlit as st

from core import db


def _foto() -> None:
    from core import fotografia
    fotografia.mudou()

TABELA, FLAGS = "precos_target", "target_flags"
VIGENCIA_DIAS = 35
FUSO = dt.timezone(dt.timedelta(hours=-3))


class ErroTarget(ValueError):
    pass


def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _num(v) -> float:
    t = str(v).strip().replace("R$", "").replace(" ", "")
    if not t or t.lower() == "nan":
        return float("nan")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    elif "," in t:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return float("nan")


def ler_planilha(arquivo) -> pd.DataFrame:
    nome = str(getattr(arquivo, "name", arquivo)).lower()
    if nome.endswith((".csv", ".txt")):
        bruto = arquivo.getvalue() if hasattr(arquivo, "getvalue") else open(arquivo, "rb").read()
        try:
            texto = bruto.decode("utf-8")
        except UnicodeDecodeError:
            texto = bruto.decode("latin-1")
        sep = max((";", "|", ",", "\t"), key=texto.splitlines()[0].count)
        df = pd.read_csv(io.StringIO(texto), sep=sep, dtype=str)
    else:
        df = pd.read_excel(arquivo, sheet_name=0, dtype=str)
    mapa = {_norm(c): c for c in df.columns}
    alvo = {"filial": ("idfilial", "filial", "codfilial"), "produto": ("idproduto", "produto", "codproduto"),
            "varejo": ("varejo", "preco", "precovarejo", "precotarget", "target")}
    achadas = {}
    for k, nomes in alvo.items():
        for n in nomes:
            if n in mapa:
                achadas[k] = mapa[n]; break
    faltam = [r for r, k in (("ID filial", "filial"), ("ID Produto", "produto"), ("Varejo", "varejo")) if k not in achadas]
    if faltam:
        raise ErroTarget(f"Faltam as colunas {', '.join(faltam)}. O arquivo deve ter: ID filial | ID Produto | Varejo.")
    cod = lambda s: pd.to_numeric(s.astype(str).str.extract(r"(\d+)")[0], errors="coerce")
    out = pd.DataFrame({"filial": cod(df[achadas["filial"]]), "produto": cod(df[achadas["produto"]]), "varejo": df[achadas["varejo"]].map(_num)})
    out = out.dropna()
    out = out[out["varejo"] > 0].astype({"filial": "int64", "produto": "int64"}).drop_duplicates(["filial", "produto"], keep="last")
    if out.empty:
        raise ErroTarget("Nenhuma linha válida: confira os códigos de filial e produto e o preço de varejo.")
    return out


def salvar(df: pd.DataFrame, enviado_por: str, aprovado_por: str) -> dict:
    """Grava (substitui o target da mesma filial + produto). A vigência conta a partir de agora (aprovação)."""
    agora = dt.datetime.now(dt.timezone.utc)
    ate = (agora.astimezone(FUSO).date() + dt.timedelta(days=VIGENCIA_DIAS)).isoformat()
    lote = str(uuid.uuid4())[:8]
    regs = [{"filial": int(f), "produto": int(p), "varejo": round(float(v), 2), "importado_em": agora.isoformat(), "vigencia_ate": ate,
             "lote": lote, "enviado_por": enviado_por, "aprovado_por": aprovado_por, "programado_em": None, "programado_por": None}
            for f, p, v in zip(df["filial"], df["produto"], df["varejo"])]
    for k in range(0, len(regs), 2000):
        try:                                    # novo envio: volta a ficar pendente de programação
            db.sb().table(TABELA).upsert(regs[k:k + 2000], on_conflict="filial,produto").execute()
        except Exception:                       # bloco 22 ainda não rodado (sem a coluna programado_em)
            db.sb().table(TABELA).upsert([{c: v for c, v in r.items() if c not in ("programado_em", "programado_por")} for r in regs[k:k + 2000]],
                                         on_conflict="filial,produto").execute()
    vigentes.clear(); _foto()
    return {"linhas": len(regs), "ate": ate}


_COLUNAS = ["filial", "produto", "varejo", "importado_em", "vigencia_ate", "lote", "programado_em"]
_ULTIMA_LEITURA: dict = {}                      # última leitura completa (para uma falha de rede não zerar os targets)


def _sem_coluna(exc: Exception) -> bool:
    """O erro é de coluna inexistente (bloco 22 não rodado)? Só nesse caso lê sem programado_em."""
    t = str(exc).lower()
    return "programado_em" in t or "42703" in t


def _ler_tudo(cols: str, hoje: str) -> list[dict]:
    """Lê todas as páginas, cada uma com até 3 tentativas, e confere o total com a contagem do banco."""
    import time
    for _ in range(3):
        linhas, pagina, total = [], 0, None
        while True:
            for tent in range(3):
                try:
                    q = db.sb().table(TABELA).select(cols, count="exact" if pagina == 0 else None)
                    r = (q.gte("vigencia_ate", hoje).order("filial").order("produto")
                         .range(pagina * 1000, pagina * 1000 + 999).execute())
                    break
                except Exception as exc:
                    if _sem_coluna(exc) or tent == 2:
                        raise
                    time.sleep(0.6 * (tent + 1))
            if pagina == 0:
                total = r.count
            d = r.data or []
            linhas += d
            if len(d) < 1000:
                break
            pagina += 1
        if total is None or len(linhas) == total:
            return linhas
        time.sleep(0.5)                          # a tabela mudou no meio da leitura: lê de novo
    raise RuntimeError("leitura incompleta dos targets")


@st.cache_data(ttl=6 * 3600, show_spinner=False)          # relida quando a assinatura (versao) muda
def _vigentes_banco(hoje: str) -> pd.DataFrame:
    """Targets dentro da vigência. Uma falha de leitura levanta erro e NÃO fica guardada no cache (antes, uma falha
    trocava para a leitura sem programado_em e todos os targets voltavam a aparecer como pendentes por até 6 horas)."""
    try:
        linhas = _ler_tudo(", ".join(_COLUNAS), hoje)
    except Exception as exc:
        if not _sem_coluna(exc):
            raise
        linhas = _ler_tudo(", ".join(_COLUNAS[:-1]), hoje)                # sem o bloco 22: tudo pendente
    return pd.DataFrame(linhas, columns=_COLUNAS)


def vigentes() -> pd.DataFrame:
    """Targets dentro da vigência (até a data, inclusive)."""
    hoje = dt.datetime.now(FUSO).date().isoformat()
    try:
        t = _vigentes_banco(hoje)
        _ULTIMA_LEITURA["t"] = t
        return t
    except Exception:
        return _ULTIMA_LEITURA.get("t", pd.DataFrame(columns=_COLUNAS))


vigentes.clear = _vigentes_banco.clear


def versao() -> str:
    """Assinatura leve dos targets vigentes e das flags: quantidade + última importação, sem baixar a tabela inteira
    (a conferência roda a cada minuto para cada pessoa na PriceMetrics, e baixar tudo gastava a cota do Supabase)."""
    hoje = dt.datetime.now(FUSO).date().isoformat()
    try:
        r = (db.sb().table(TABELA).select("importado_em", count="exact").gte("vigencia_ate", hoje)
             .order("importado_em", desc=True).limit(1).execute())
        alvo = f"{r.count or 0}:{(r.data or [{}])[0].get('importado_em', '') if r.data else ''}"
    except Exception:
        alvo = "?"
    try:                                        # pendentes de programação (muda quando o analista confirma a importação)
        r = (db.sb().table(TABELA).select("filial", count="exact").gte("vigencia_ate", hoje).is_("programado_em", "null").limit(1).execute())
        alvo += f":p{r.count or 0}"
    except Exception:
        pass
    try:
        f = db.sb().table(FLAGS).select("nivel, valor").eq("marcado", True).execute().data or []
        marcadas = str(sorted((x["nivel"], x["valor"]) for x in f))
    except Exception:
        marcadas = "?"
    return f"{alvo}:{marcadas}"


# ---------------------------------------------------------------- flags (comprador → categoria → fornecedor)
@st.cache_data(ttl=6 * 3600, show_spinner=False)          # relida quando a assinatura (versao) muda
def flags() -> dict[tuple[str, str], bool]:
    try:
        d = db.sb().table(FLAGS).select("*").execute().data or []
    except Exception:
        d = []
    return {(r["nivel"], r["valor"]): bool(r.get("marcado")) for r in d}


def flags_versao() -> str:
    f = flags()
    return str(sorted(k for k, v in f.items() if v))


def marcar(nivel: str, valor: str, marcado: bool, usuario: str, descendentes: bool = False) -> None:
    """Grava a flag. Com descendentes=True (ao desmarcar), desmarca também os níveis de baixo (categorias e fornecedores
    do comprador; fornecedores da categoria) que estavam marcados por conta própria."""
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    linhas = [{"nivel": nivel, "valor": valor, "marcado": bool(marcado), "atualizado_por": usuario, "atualizado_em": agora}]
    if descendentes and nivel in ("comprador", "categoria"):
        for (nv, vl), m in flags().items():
            if m and nv in ("categoria", "fornecedor") and nv != nivel and vl.startswith(valor + "|"):
                linhas.append({"nivel": nv, "valor": vl, "marcado": False, "atualizado_por": usuario, "atualizado_em": agora})
    db.sb().table(FLAGS).upsert(linhas, on_conflict="nivel,valor").execute()
    flags.clear(); _foto()


@st.cache_data(ttl=3600, show_spinner=False)
def fornecedores(produtos: tuple[int, ...]) -> dict[int, str]:
    """Fornecedor de cada produto: dim_produto.id_fornecedor → dim_fornecedor.nome_grupo_empresarial."""
    out: dict[int, str] = {}
    if not produtos:
        return out
    dp = db.buscar_produtos(list(produtos))
    ids = sorted({int(x["id_fornecedor"]) for x in dp if str(x.get("id_fornecedor") or "").strip().lstrip("-").isdigit()})
    nomes = {int(x["id_fornecedor"]): str(x.get("nome_grupo_empresarial") or "") for x in db.buscar_fornecedores(ids)} if ids else {}
    for x in dp:
        try:
            fid = int(x.get("id_fornecedor"))
        except (TypeError, ValueError):
            continue
        out[int(x["id_produto"])] = f"{fid} - {nomes.get(fid) or 'sem nome'}"
    return out


def _cod(s: pd.Series) -> np.ndarray:
    return pd.to_numeric(s.astype(str).str.split(" - ").str[0].str.strip(), errors="coerce").fillna(-1).astype("int64").to_numpy()


def arvore(df: pd.DataFrame) -> pd.DataFrame:
    """Itens com target vigente na base (filial + produto), com comprador, categoria e fornecedor."""
    t = vigentes()
    if t.empty or df is None or not len(df):
        return pd.DataFrame(columns=["comprador", "categoria", "fornecedor", "produto", "filial"])
    chave = pd.MultiIndex.from_arrays([t["filial"].astype("int64"), t["produto"].astype("int64")])
    fc, pc = _cod(df["Filial"]), _cod(df["Produto"])
    m = pd.MultiIndex.from_arrays([fc, pc]).isin(chave)
    sub = df.loc[m]
    if sub.empty:
        return pd.DataFrame(columns=["comprador", "categoria", "fornecedor", "produto", "filial"])
    pcod = _cod(sub["Produto"])
    forn = fornecedores(tuple(sorted(set(int(x) for x in pcod))))
    reserva = sub["Grupo empresarial"].astype(str).to_numpy() if "Grupo empresarial" in sub else np.array(["(sem fornecedor)"] * len(sub))
    return pd.DataFrame({"comprador": sub["Comprador"].astype(str).to_numpy(), "categoria": sub["Categoria"].astype(str).to_numpy(),
                         "fornecedor": [forn.get(int(p)) or r for p, r in zip(pcod, reserva)],
                         "produto": sub["Produto"].astype(str).to_numpy(), "filial": sub["Filial"].astype(str).to_numpy()})


def por_linha(b: pd.DataFrame) -> dict:
    """Para cada linha da mesa: target (ou None), se pode seguir o mercado (flag) e a data fim da vigência."""
    n = len(b)
    vazio = {"tgt": [None] * n, "tgf": [0] * n, "tga": [None] * n}
    t = vigentes()
    if t.empty or not n:
        return vazio
    idx = pd.MultiIndex.from_arrays([t["filial"].astype("int64"), t["produto"].astype("int64")])
    s_v = pd.Series(t["varejo"].astype(float).to_numpy(), index=idx)
    s_a = pd.Series(t["vigencia_ate"].astype(str).to_numpy(), index=idx)
    s_v = s_v[~s_v.index.duplicated(keep="last")]; s_a = s_a[~s_a.index.duplicated(keep="last")]
    chave = pd.MultiIndex.from_arrays([_cod(b["Filial"]), _cod(b["Produto"])])
    v = s_v.reindex(chave).to_numpy(); ate = s_a.reindex(chave).to_numpy()
    tem = np.isfinite(v)
    if not tem.any():
        return vazio
    fl = {k: x for k, x in flags().items() if x}
    flag = np.zeros(n, dtype=int)
    if fl:
        comp = b["Comprador"].astype(str).to_numpy(); cat = b["Categoria"].astype(str).to_numpy()
        pc = _cod(b["Produto"])
        forn = fornecedores(tuple(sorted(set(int(x) for x in pc[tem]))))
        reserva = b["Grupo empresarial"].astype(str).to_numpy() if "Grupo empresarial" in b else None
        for i in np.where(tem)[0]:
            f_ = forn.get(int(pc[i])) or (reserva[i] if reserva is not None else "")
            if fl.get(("comprador", comp[i])) or fl.get(("categoria", f"{comp[i]}|{cat[i]}")) or fl.get(("fornecedor", f"{comp[i]}|{cat[i]}|{f_}")):
                flag[i] = 1
    fmt = lambda d: f"{d[8:10]}/{d[5:7]}" if isinstance(d, str) and len(d) >= 10 else None
    s_p = pd.Series(t["programado_em"].notna().to_numpy(), index=idx)
    s_p = s_p[~s_p.index.duplicated(keep="last")]
    prog = s_p.reindex(chave).fillna(False).to_numpy().astype(bool)
    return {"tgt": [round(float(x), 2) if np.isfinite(x) else None for x in v], "tgf": flag.tolist(),
            "tga": [fmt(a) if ok else None for a, ok in zip(ate, tem)],
            "tgp": [int(bool(p_) and ok) for p_, ok in zip(prog, tem)]}          # 1 = já programado (confirmado no pop-up)


# ---------------------------------------------------------------- programação (pop-up da PriceMetrics)
def pendentes(df: pd.DataFrame, estados: list[str] | None, regras: pd.DataFrame | None = None) -> list[dict]:
    """Targets vigentes ainda não programados, no filtro de estados (cesta ou não). Cada item: filial, produto, varejo do
    target, base de redução (Profimetrics; sem regra, a do relatório; sem nenhuma, None = atacado unitário) e nomes."""
    t = vigentes()
    if t.empty:
        return []
    t = t[t["programado_em"].isna()]
    if t.empty:
        return []
    fc, pc = _cod(df["Filial"]), _cod(df["Produto"])
    est_fil = dict(zip(fc, df["Estado"].astype(str).to_numpy()))
    nome_fil = dict(zip(fc, df["Filial"].astype(str).to_numpy()))
    nome_prod = dict(zip(pc, df["Produto"].astype(str).to_numpy()))
    red_rel = pd.Series(pd.to_numeric(df["base_red_atacado"], errors="coerce").to_numpy() if "base_red_atacado" in df else np.full(len(df), np.nan),
                        index=pd.MultiIndex.from_arrays([fc, pc]))
    red_rel = red_rel[~red_rel.index.duplicated(keep="last")]
    t = t.assign(estado=[est_fil.get(int(f)) for f in t["filial"]])
    t = t[t["estado"].notna()]                  # só filiais da base que o usuário enxerga (estados dele)
    if estados:
        t = t[t["estado"].isin(estados)]
    if t.empty:
        return []
    fil, pro = t["filial"].astype("int64"), t["produto"].astype("int64")
    from core import profimetrics as pf
    r = pf.regras_por_item(fil.astype(str).reset_index(drop=True), pro.reset_index(drop=True), regras)
    m_pf = r["merch"].to_numpy(dtype=float)
    m_rel = red_rel.reindex(pd.MultiIndex.from_arrays([fil.to_numpy(), pro.to_numpy()])).to_numpy(dtype=float)
    m = np.where(np.isfinite(m_pf), m_pf, m_rel)
    return [{"f": int(f), "p": int(p), "v": round(float(v), 2), "m": (round(float(x), 2) if np.isfinite(x) and x > 0 else None),
             "nf": nome_fil.get(int(f), str(int(f))), "np": nome_prod.get(int(p), str(int(p))), "uf": e or ""}
            for f, p, v, x, e in zip(fil, pro, t["varejo"], m, t["estado"])]


def marcar_programados(pares: list, usuario: str) -> int:
    """Tira da pendência os filial + produto confirmados pelo analista (importou o arquivo do target)."""
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    # programado: fora da recomendação por 35 dias a partir da programação (o arquivo começa amanhã e vai até início + 34)
    ate = (dt.datetime.now(FUSO).date() + dt.timedelta(days=VIGENCIA_DIAS)).isoformat()
    por_filial: dict[int, list[int]] = {}
    for f, p in pares:
        por_filial.setdefault(int(f), []).append(int(p))
    n = 0
    for f, ps in por_filial.items():
        for k in range(0, len(ps), 400):
            r = (db.sb().table(TABELA).update({"programado_em": agora, "programado_por": usuario, "vigencia_ate": ate})
                 .eq("filial", f).in_("produto", ps[k:k + 400]).is_("programado_em", "null").execute())
            n += len(r.data or [])
    vigentes.clear(); _foto()
    return n
