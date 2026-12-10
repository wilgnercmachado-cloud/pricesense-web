"""PDV 1082 (08/12/2026): preço de PDV atualizado por loja, por cima da base do HTML.

Na filial + produto que vier na 1082, ela substitui o que o HTML trouxe: preço de varejo e de atacado, custo médio,
tipo de preço do PDV e data fim (DTFIM). As demais lojas e produtos continuam com o HTML. Mesmo funcionamento da
1067: cada usuário envia a sua, todas valem para todos enquanto o HTML for o mesmo, e na mesma filial + produto vale o
envio mais recente. Com HTML novo, os envios são descartados.

O arquivo é grande (centenas de MB de CSV dentro de ZIP), então é lido em partes, só com as colunas usadas, e só as
lojas e os produtos que existem no HTML são guardados.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import re
import unicodedata
import zipfile

import numpy as np
import pandas as pd
import streamlit as st

from core import db

PASTA = "pdv1082"               # um arquivo por usuário; a base usa a soma de todos os enviados para o mesmo HTML
BUCKET = "relatorios"
OBRIGATORIAS = {"filial": "FILIAL", "origem": "ORIGEM", "produto": "PRODUTO", "cusmedio": "CUSMEDIO", "precovarejo": "PRECO VAREJO",
                "precoatacado": "PRECO ATACADO", "dtinicio": "DTINICIO", "dtfim": "DTFIM", "tipo": "TIPO"}
USADAS = ("filial", "origem", "produto", "cusmedio", "precovarejo", "precoatacado", "dtfim", "tipo")
DIA0 = pd.Timestamp("2020-01-01")       # data fim no formato da base: dias desde 01/01/2020 + 1 (0 = sem data fim)
PARTE = 250_000                          # linhas por parte na leitura


class Erro1082(ValueError):
    pass


def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _codigos(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.extract(r"^\s*(\d+)", expand=False), errors="coerce")


def _centavos(s: pd.Series) -> np.ndarray:
    """Aceita 8.59, 8,59 e 1.234,56."""
    t = s.fillna("").astype(str).str.strip()
    dois = t.str.contains(",", regex=False) & t.str.contains(".", regex=False)
    t = t.where(~dois, t.str.replace(".", "", regex=False)).str.replace(",", ".", regex=False)
    v = pd.to_numeric(t, errors="coerce").fillna(0).to_numpy(float)
    return np.round(v * 100).astype(np.int64)


def _data_fim(s: pd.Series) -> np.ndarray:
    """dd/mm/aaaa -> dias desde 01/01/2020 + 1. Vazia ou 31/12/2500 (sem fim no sistema) -> 0, como o HTML faz."""
    d = pd.to_datetime(s.fillna("").astype(str).str.strip().str[:10], format="%d/%m/%Y", errors="coerce")
    dias = ((d - DIA0).dt.days + 1).to_numpy(float).copy()
    dias[np.isnan(dias) | (dias <= 0) | (d.dt.year.to_numpy(float) >= 2100)] = 0      # fora do calendário (31/12/2500) também vira 0
    return dias.astype(np.int32)


def _conferir(cabecalho: list[str], nome: str) -> dict:
    mapa = {_norm(c): c for c in cabecalho}
    faltam = [orig for k, orig in OBRIGATORIAS.items() if k not in mapa]
    if faltam:
        raise Erro1082(f"{nome}: faltam as colunas obrigatórias {', '.join(faltam)}. O arquivo não foi carregado.")
    return {k: mapa[k] for k in USADAS}


def _processar(parte: pd.DataFrame, ix: dict, pares: set | None, saida: list, tipos: dict) -> int:
    f, p = _codigos(parte[ix["filial"]]), _codigos(parte[ix["produto"]])
    ok = f.notna() & p.notna()
    if pares is not None:
        chave = (f.fillna(-1).astype(np.int64) * 10_000_000 + p.fillna(-1).astype(np.int64))
        ok &= chave.isin(pares)
    vm = _centavos(parte[ix["precovarejo"]])
    ok &= vm > 0                                           # linha sem preço de varejo não substitui nada
    if not ok.any():
        return 0
    parte = parte[ok.to_numpy()]
    tipo_txt = parte[ix["tipo"]].fillna("").astype(str).str.strip().str.upper()
    # o HTML chama o PRECO REGULAR pela origem: 4 - PROFIMETRICS -> REGULAR PROFIMETRICS, 5 - GMCORE -> REGULAR GMCORE
    # (conferido na base de 21/11 contra a 1082 de 28/11: todos os outros tipos têm o mesmo nome nos dois)
    origem = parte[ix["origem"]].fillna("").astype(str).str.replace(r"^\s*\d+\s*-\s*", "", regex=True).str.strip().str.upper()
    reg = (tipo_txt == "PRECO REGULAR") & (origem != "")
    tipo_txt = tipo_txt.where(~reg, "REGULAR " + origem)
    for t in tipo_txt.unique():
        if t not in tipos:
            tipos[t] = len(tipos)
    saida.append(pd.DataFrame({
        "f": f[ok].astype(np.int32).to_numpy(), "p": p[ok].astype(np.int32).to_numpy(),
        "cu": _centavos(parte[ix["cusmedio"]]).astype(np.int32), "vm": vm[ok.to_numpy()].astype(np.int32),
        "am": _centavos(parte[ix["precoatacado"]]).astype(np.int32), "dfim": _data_fim(parte[ix["dtfim"]]),
        "ti": tipo_txt.map(tipos).to_numpy(np.int16)}))
    return int(ok.sum())


def _ler_texto(fluxo, nome: str, pares, saida: list, tipos: dict) -> int:
    bruto = fluxo.read(65536)
    cab = bruto.split(b"\n", 1)[0].decode("latin-1")
    sep = max(("|", ";", ",", "\t"), key=cab.count)
    cods = "latin-1"
    try:
        bruto.decode("utf-8")
        cods = "utf-8"
    except UnicodeDecodeError:
        pass
    ix = _conferir(cab.strip("\r").split(sep), nome)
    resto = io.BufferedReader(_Junta(bruto, fluxo))
    n = 0
    for parte in pd.read_csv(io.TextIOWrapper(resto, encoding=cods, errors="replace"), sep=sep, dtype=str, usecols=list(ix.values()),
                             chunksize=PARTE, quoting=3, on_bad_lines="skip", engine="c"):
        n += _processar(parte, ix, pares, saida, tipos)
    return n


class _Junta(io.RawIOBase):
    """Devolve os bytes já lidos (para achar o cabeçalho) e continua no fluxo original, sem carregar o arquivo inteiro."""
    def __init__(self, inicio: bytes, fluxo):
        self._ini, self._fluxo = memoryview(inicio), fluxo

    def readable(self):
        return True

    def readinto(self, b):
        if len(self._ini):
            n = min(len(b), len(self._ini))
            b[:n] = self._ini[:n]; self._ini = self._ini[n:]
            return n
        dado = self._fluxo.read(len(b))
        b[:len(dado)] = dado
        return len(dado)


def _ler_planilha(bruto: bytes, nome: str, pares, saida: list, tipos: dict) -> int:
    df = None
    for motor in ("calamine", "openpyxl"):
        try:
            cab = pd.read_excel(io.BytesIO(bruto), nrows=0, engine=motor)
            ix = _conferir([str(c) for c in cab.columns], nome)
            df = pd.read_excel(io.BytesIO(bruto), usecols=list(ix.values()), dtype=str, engine=motor)
            break
        except ImportError:
            continue
    if df is None:
        raise Erro1082(f"{nome}: não foi possível ler a planilha.")
    return _processar(df, ix, pares, saida, tipos)


def _ler_zip(z: zipfile.ZipFile, nome: str, pares, saida, tipos, lidos: list) -> None:
    achou = False
    for n in z.namelist():
        b = n.lower()
        if b.endswith(".zip"):                             # ZIP dentro de ZIP (como sai da rotina)
            with z.open(n) as dentro, zipfile.ZipFile(io.BytesIO(dentro.read())) as z2:
                _ler_zip(z2, n, pares, saida, tipos, lidos)
            achou = True
        elif b.endswith((".csv", ".txt")):
            with z.open(n) as fl:
                _ler_texto(fl, n.split("/")[-1], pares, saida, tipos)
            lidos.append(n.split("/")[-1]); achou = True
        elif b.endswith((".xlsx", ".xls")):
            _ler_planilha(z.read(n), n.split("/")[-1], pares, saida, tipos)
            lidos.append(n.split("/")[-1]); achou = True
    if not achou:
        raise Erro1082(f"{nome}: o ZIP não tem CSV nem XLSX.")


def pares_da_base(df: pd.DataFrame) -> set:
    """Filial + produto que existem no HTML (só eles são guardados)."""
    f = _codigos(df["Filial"].astype(str)).fillna(-1).astype(np.int64)
    p = _codigos(df["Produto"].astype(str)).fillna(-1).astype(np.int64)
    return set((f * 10_000_000 + p).tolist())


def ler(arquivos, pares: set | None = None) -> dict:
    """Lê CSV, TXT, XLSX ou ZIP (com CSV/XLSX ou outro ZIP dentro). Recusa o arquivo se faltar coluna obrigatória."""
    saida, tipos, lidos = [], {}, []
    for arq in arquivos:
        nome = getattr(arq, "name", str(arq))
        if hasattr(arq, "seek"):
            arq.seek(0)
        if nome.lower().endswith(".zip"):
            with zipfile.ZipFile(arq if hasattr(arq, "read") else open(arq, "rb")) as z:
                _ler_zip(z, nome, pares, saida, tipos, lidos)
        elif nome.lower().endswith((".xlsx", ".xls")):
            _ler_planilha(arq.getvalue() if hasattr(arq, "getvalue") else open(arq, "rb").read(), nome, pares, saida, tipos)
            lidos.append(nome)
        else:
            fl = arq if hasattr(arq, "read") else open(arq, "rb")
            _ler_texto(fl, nome, pares, saida, tipos)
            lidos.append(nome)
    if not saida:
        raise Erro1082("Nenhuma loja do arquivo bate com as filiais e os produtos do HTML.")
    tab = pd.concat(saida, ignore_index=True)
    nomes = [t for t, _ in sorted(tipos.items(), key=lambda x: x[1])]
    # linha repetida da mesma filial + produto: vale a última que tem TIPO preenchido
    tab["_vazio"] = np.asarray(nomes, dtype=object)[tab["ti"].to_numpy()] == ""
    tab = tab.sort_values("_vazio", kind="stable", ascending=False).drop_duplicates(["f", "p"], keep="last").drop(columns="_vazio")
    return {"tab": tab.reset_index(drop=True), "tipos": nomes, "arquivos": lidos}


def _caminho(usuario: str) -> str:
    return f"{PASTA}/{re.sub(r'[^a-z0-9_.-]', '_', (usuario or 'anon').lower())}.npz"


def salvar(lido: dict, base: str, usuario: str) -> dict:
    t = lido["tab"]
    meta = {"base": base, "usuario": usuario, "em": dt.datetime.now(dt.timezone.utc).isoformat(), "linhas": int(len(t)),
            "filiais": int(t["f"].nunique()), "produtos": int(t["p"].nunique()), "arquivos": lido["arquivos"]}
    buf = io.BytesIO()
    np.savez_compressed(buf, **{c: t[c].to_numpy() for c in ("f", "p", "cu", "vm", "am", "dfim", "ti")},
                        meta=np.frombuffer(json.dumps(meta).encode(), dtype=np.uint8),
                        tipos=np.frombuffer(json.dumps(lido["tipos"]).encode(), dtype=np.uint8))
    db.sb().storage.from_(BUCKET).upload(_caminho(usuario), buf.getvalue(), {"content-type": "application/gzip", "upsert": "true"})
    _lista.clear(); _somar.clear()
    from core import fotografia; fotografia.mudou()
    return meta


def remover(usuario: str) -> None:
    try:
        db.sb().storage.from_(BUCKET).remove([_caminho(usuario)])
    finally:
        _lista.clear(); _somar.clear()
        from core import fotografia; fotografia.mudou()
    from core import fotografia; fotografia.mudou()


@st.cache_data(ttl=60, show_spinner=False)
def _lista() -> tuple:
    try:
        itens = db.sb().storage.from_(BUCKET).list(PASTA) or []
    except Exception:
        return ()
    return tuple(sorted((x["name"], str(x.get("updated_at") or x.get("created_at") or "")) for x in itens if str(x.get("name", "")).endswith(".npz")))


def carregar(base: str) -> dict | None:
    lista = _lista()
    return _somar(base, lista) if lista else None


@st.cache_resource(show_spinner=False, max_entries=1)
def _somar(base: str, lista: tuple) -> dict | None:
    """Soma as 1082 de todos os usuários enviadas para este HTML: na mesma filial + produto vale o envio mais recente."""
    pacotes = []
    for nome, quando in lista:
        try:
            z = np.load(io.BytesIO(db.baixar_storage(BUCKET, f"{PASTA}/{nome}", versao=quando or None)))
            meta = json.loads(z["meta"].tobytes())
            if meta.get("base") != base:
                continue
            pacotes.append((meta, json.loads(z["tipos"].tobytes()), {c: z[c] for c in ("f", "p", "cu", "vm", "am", "dfim", "ti")}))
        except Exception:
            continue
    if not pacotes:
        return None
    pacotes.sort(key=lambda x: x[0]["em"])
    tipos, partes = [], []
    for n, (_, nomes, arr) in enumerate(pacotes):            # tipos de cada envio na mesma lista
        pos = {t: i for i, t in enumerate(tipos)}
        for t in nomes:
            if t not in pos:
                pos[t] = len(tipos); tipos.append(t)
        conv = np.asarray([pos[t] for t in nomes], dtype=np.int16)
        partes.append(pd.DataFrame({**arr, "ti": conv[arr["ti"]] if len(conv) else arr["ti"]}).assign(_o=np.int16(n)))
    tab = pd.concat(partes, ignore_index=True)
    if len(pacotes) > 1:
        tab = tab.sort_values("_o", kind="stable").drop_duplicates(["f", "p"], keep="last")
    envios = [m for m, _, _ in pacotes]
    meta = {"base": base, "em": max(m["em"] for m in envios), "envios": envios, "linhas": int(len(tab)),
            "filiais": int(tab["f"].nunique()), "produtos": int(tab["p"].nunique())}
    return {"meta": meta, "tipos": tipos, **{c: tab[c].to_numpy() for c in ("f", "p", "cu", "vm", "am", "dfim", "ti")}}


def aplicar(df: pd.DataFrame, pacote: dict, bloqueio: re.Pattern) -> tuple[pd.DataFrame, int]:
    """Cópia da base com preço de varejo e atacado, custo, tipo de preço do PDV e data fim da 1082 nas lojas enviadas.
    TIPO vazio na 1082 mantém o tipo do HTML. O bloqueio de itens em encarte, mídia ou vencimento é refeito."""
    f = _codigos(pd.Series(df["Filial"].cat.categories)).to_numpy()
    p = _codigos(pd.Series(df["Produto"].cat.categories)).to_numpy()
    fc = f[df["Filial"].cat.codes.to_numpy()]
    pc = p[df["Produto"].cat.codes.to_numpy()]
    chave_df = np.where(np.isnan(fc) | np.isnan(pc), -1, np.nan_to_num(fc) * 10_000_000 + np.nan_to_num(pc)).astype(np.int64)
    chave_up = np.asarray(pacote["f"], np.int64) * 10_000_000 + np.asarray(pacote["p"], np.int64)
    pos = pd.Series(np.arange(len(chave_up)), index=chave_up)
    pos = pos[~pos.index.duplicated(keep="last")]
    j = pos.reindex(chave_df).to_numpy()
    ok = ~np.isnan(j)
    if not ok.any():
        return df, 0
    j = j[ok].astype(np.int64)
    out = df.assign()                                            # cópia rasa: só as colunas do PDV são trocadas
    for col, chave in (("cu", "cu"), ("vm", "vm"), ("am", "am")):
        v = out[col].to_numpy().copy()
        v[ok] = (np.asarray(pacote[chave])[j] / 100).astype(v.dtype)
        out[col] = v
    dfim = out["data_fim"].to_numpy().copy() if "data_fim" in out else np.zeros(len(out), np.int32)
    dfim[ok] = np.asarray(pacote["dfim"])[j]
    out["data_fim"] = dfim.astype(np.int32)
    tipos = np.asarray(pacote["tipos"] or [""], dtype=object)
    novo = tipos[np.asarray(pacote["ti"])[j]]
    tp = out["Tipo de preço PDV"].astype(str).to_numpy(dtype=object).copy()
    tp_ok = tp[ok]
    tp_ok = np.where(novo == "", tp_ok, novo)
    tp[ok] = tp_ok
    out["Tipo de preço PDV"] = pd.Categorical(tp)
    motivo = out["Motivo"].astype(str).str.contains(bloqueio).to_numpy() if "Motivo" in out else False
    out["em_acao"] = motivo | pd.Series(tp).str.contains(bloqueio).to_numpy()
    out["pdv_1082"] = ok.astype(np.int8)                         # linhas com o PDV da 1082 (vira ponto no histórico da mesa)
    return out, int(ok.sum())
