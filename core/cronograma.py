"""Cronograma de pesquisa: rotas dos pesquisadores (FILIAL, PESQUISADOR, FILIALCONCORRENTE, EMPRESACONCORRENTE, ROTA).

Regra da semana (segunda a sexta, 07h–11h e 13h–17h24):
- FIXO: todos os dias na mesma loja.
- Alternância (diária ou semanal): um concorrente por dia, dividindo a semana; na semana seguinte começa pelo outro
  (semana A/B pela paridade da semana do ano). Pesquisadores da mesma filial com as mesmas lojas começam cada um numa
  loja. Quem tem uma loja só e rota alternada reveza as lojas com os outros da filial na mesma situação.
Ajustes manuais (troca de loja ou folga num dia) valem só para a semana em que foram feitos.
"""
from __future__ import annotations

import datetime as dt
import io
import re
from collections import Counter

import pandas as pd
import streamlit as st

from core import db

TABELA = "cronograma_pesquisa"
AJUSTES = "cronograma_ajustes"
COLUNAS = ["FILIAL", "PESQUISADOR", "FILIALCONCORRENTE", "EMPRESACONCORRENTE", "ROTA"]
DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta"]
HORARIO = "07h às 11h e 13h às 17h24, de segunda a sexta (42 horas semanais)"
FOLGA = "FOLGA / AUSÊNCIA"


class ErroCronograma(Exception):
    pass


# ---------------------------------------------------------------- leitura e gravação
@st.cache_data(ttl=12 * 3600, show_spinner=False)
def carregar() -> pd.DataFrame:
    try:
        d = db.sb().table(TABELA).select("*").execute().data or []
    except Exception:
        d = []
    cols = ["uf", "filial", "pesquisador", "filialconcorrente", "empresaconcorrente", "rota", "atualizado_em", "atualizado_por"]
    df = pd.DataFrame(d)
    for c in cols:
        if c not in df.columns:
            df[c] = None
    return df[cols]


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def ajustes(semana: str) -> dict:
    try:
        d = db.sb().table(AJUSTES).select("*").eq("semana", semana).execute().data or []
    except Exception:
        d = []
    return {(r["pesquisador"], int(r["dia"])): r for r in d if r.get("loja")}


def _limpar() -> None:
    carregar.clear()
    ajustes.clear()


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _uf_por_filial(df: pd.DataFrame) -> dict:
    """UF de cada filial: coluna UF do arquivo; senão o sufixo '- BA' / '- SE' das lojas concorrentes; senão o cadastro de filiais."""
    out = {}
    for fil, g in df.groupby("filial"):
        if "uf" in g and g["uf"].astype(str).str.len().gt(0).any():
            out[fil] = g["uf"].astype(str).str.strip().str.upper().mode().iloc[0]
            continue
        suf = [m.group(1) for m in (re.search(r"-\s*([A-Z]{2})\s*$", str(x)) for x in g["filialconcorrente"]) if m]
        if suf:
            out[fil] = Counter(suf).most_common(1)[0][0]
    falta = [f for f in df["filial"].unique() if f not in out]
    if falta:
        try:
            cods = {int(m.group(1)) for m in (re.match(r"\s*(\d+)", str(f)) for f in falta) if m}
            lin = db.sb().table("filiais").select("*").in_("codigo", sorted(cods)).execute().data or []
            for r in lin:
                uf = str(r.get("estado") or r.get("uf") or "").strip().upper()[:2]
                for f in falta:
                    if re.match(rf"\s*{r.get('codigo')}\b", str(f)) and uf:
                        out[f] = uf
        except Exception:
            pass
    return out


def ler_arquivo(arq) -> pd.DataFrame:
    nome = str(getattr(arq, "name", "")).lower()
    bruto = arq.getvalue() if hasattr(arq, "getvalue") else arq.read()
    if nome.endswith(".csv"):
        df = pd.read_csv(io.BytesIO(bruto), dtype=str, sep=None, engine="python")
    else:
        xl = pd.ExcelFile(io.BytesIO(bruto))
        aba = next((a for a in xl.sheet_names if a.strip().lower() in ("rotas", "cronograma")), xl.sheet_names[0])
        df = xl.parse(aba, dtype=str)
    df.columns = [re.sub(r"[^A-Z]", "", str(c).upper()) for c in df.columns]
    falta = [c for c in COLUNAS if c not in df.columns]
    if falta:
        raise ErroCronograma("Faltam as colunas: " + ", ".join(falta) + ". O arquivo precisa ter " + ", ".join(COLUNAS) + " (UF é opcional).")
    out = pd.DataFrame({"filial": df["FILIAL"].map(_norm), "pesquisador": df["PESQUISADOR"].map(_norm),
                        "filialconcorrente": df["FILIALCONCORRENTE"].map(_norm), "empresaconcorrente": df["EMPRESACONCORRENTE"].map(_norm),
                        "rota": df["ROTA"].map(_norm).str.upper(), "uf": df["UF"].map(_norm).str.upper() if "UF" in df.columns else ""})
    out = out[(out["filial"] != "") & (out["pesquisador"] != "") & (out["filialconcorrente"] != "")].drop_duplicates(
        ["filial", "pesquisador", "filialconcorrente"])
    if out.empty:
        raise ErroCronograma("Nenhuma linha preenchida no arquivo.")
    ufs = _uf_por_filial(out)
    out["uf"] = out["filial"].map(ufs).fillna("")
    sem = sorted(out.loc[out["uf"] == "", "filial"].unique())
    if sem:
        raise ErroCronograma("Não consegui saber o estado destas filiais: " + "; ".join(sem) + ". Inclua a coluna UF no arquivo.")
    return out.reset_index(drop=True)


def importar(df: pd.DataFrame, usuario: str) -> list[str]:
    """Troca o cronograma dos estados que vieram no arquivo; os outros estados ficam como estão."""
    ufs = sorted(df["uf"].unique())
    agora = dt.datetime.now(dt.timezone.utc).isoformat()
    db.sb().table(TABELA).delete().in_("uf", ufs).execute()
    regs = [{**r, "atualizado_em": agora, "atualizado_por": usuario} for r in df.to_dict("records")]
    for i in range(0, len(regs), 500):
        db.sb().table(TABELA).insert(regs[i:i + 500]).execute()
    _limpar()
    return ufs


def ajustar(semana: str, pesquisador: str, dia: int, loja: str, usuario: str) -> None:
    db.sb().table(AJUSTES).delete().eq("semana", semana).eq("pesquisador", pesquisador).eq("dia", int(dia)).execute()
    if loja:
        db.sb().table(AJUSTES).insert({"semana": semana, "pesquisador": pesquisador, "dia": int(dia), "loja": loja,
                                       "atualizado_por": usuario, "atualizado_em": dt.datetime.now(dt.timezone.utc).isoformat()}).execute()
    _limpar()


# ---------------------------------------------------------------- semana
def segunda(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def chave_semana(seg: dt.date) -> str:
    a, s, _ = seg.isocalendar()
    return f"{a}-S{s:02d}"


def letra(seg: dt.date) -> str:
    return "B" if seg.isocalendar()[1] % 2 else "A"


def _sem_codigo(s: str) -> str:
    return re.sub(r"^\s*\d+\s*-\s*", "", str(s)).strip()


def nome_filial(s: str) -> str:
    return re.sub(r"^MATEUS SUPERMERCADOS( S\.?A\.?| SA)?\s*", "", _sem_codigo(s)).strip()


def montar(seg: dt.date, base: pd.DataFrame | None = None) -> list[dict]:
    """Uma entrada por pesquisador com a loja de cada dia da semana que começa em `seg`."""
    base = carregar() if base is None else base
    if base.empty:
        return []
    w = 1 if letra(seg) == "B" else 0
    aj = ajustes(chave_semana(seg))
    ps: dict[str, dict] = {}
    for r in base.to_dict("records"):
        x = ps.setdefault(r["pesquisador"], {"pesquisador": r["pesquisador"], "filial": r["filial"], "uf": r["uf"],
                                              "rota": "fixo" if "FIX" in str(r["rota"]) else "alterna", "rota_txt": r["rota"], "lojas": []})
        if all(o["loja"] != r["filialconcorrente"] for o in x["lojas"]):
            x["lojas"].append({"loja": r["filialconcorrente"], "empresa": _sem_codigo(r["empresaconcorrente"])})
    lista = sorted(ps.values(), key=lambda x: (x["uf"], x["filial"], x["pesquisador"]))
    pool: dict[str, list] = {}
    for x in lista:
        if x["rota"] != "fixo" and len(x["lojas"]) == 1:
            pool.setdefault(x["filial"], []).append(x)
    empresa_de = {o["loja"]: o["empresa"] for x in lista for o in x["lojas"]}
    for x in lista:
        n = len(x["lojas"])
        if x["rota"] != "fixo" and n == 1 and len(pool.get(x["filial"], [])) > 1:
            g = pool[x["filial"]]
            cob = [y["lojas"][0] for y in g]
            dias = [g[(g.index(x) + w * 5 + d) % len(g)]["lojas"][0] for d in range(5)]
        elif x["rota"] == "fixo" or n == 1:
            cob = x["lojas"]
            dias = [x["lojas"][d % n] for d in range(5)] if x["rota"] == "fixo" else [x["lojas"][0]] * 5
        else:
            cob = x["lojas"]
            chave = sorted(o["loja"] for o in x["lojas"])
            iguais = [y for y in lista if y["filial"] == x["filial"] and sorted(o["loja"] for o in y["lojas"]) == chave]
            o = iguais.index(x)
            dias = [x["lojas"][(o + w * 5 + d) % n] for d in range(5)]
        saida = []
        for d, o in enumerate(dias):
            a = aj.get((x["pesquisador"], d))
            if a:
                lj = a["loja"]
                saida.append({"loja": lj, "empresa": "" if lj == FOLGA else empresa_de.get(lj, _sem_codigo(lj).split(" - ")[0]), "ajustado": True})
            else:
                saida.append({**o, "ajustado": False})
        x["cobertas"] = cob
        x["dias"] = saida
        if x["rota"] == "fixo":
            x["rotulo"] = "Fixo"
        elif len(cob) < 2:
            x["rotulo"] = "Alterna, mas só tem 1 loja: fica nela"
        else:
            x["rotulo"] = f"Alterna {len(cob)} concorrentes: um por dia"
    return lista


def filtrar(lista: list[dict], busca: str = "", ufs: list[str] | None = None) -> list[dict]:
    q = busca.strip().upper()
    out = []
    for x in lista:
        if ufs and x["uf"] not in ufs:
            continue
        if q and q not in (x["pesquisador"] + " " + x["filial"] + " " + " ".join(o["loja"] + " " + o["empresa"] for o in x["cobertas"])).upper():
            continue
        out.append(x)
    return out


def excel(lista: list[dict], seg: dt.date) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Cronograma"
    fim = seg + dt.timedelta(days=4)
    ws.append([f"Cronograma de pesquisa · {seg:%d/%m} a {fim:%d/%m/%Y} · Semana {letra(seg)}"])
    ws.append([f"Horário: {HORARIO}"])
    ws.append([])
    cab = ["UF", "Filial", "Pesquisador", "Rota", "Revezamento"] + [f"{DIAS[d]} {seg + dt.timedelta(days=d):%d/%m}" for d in range(5)]
    ws.append(cab)
    for c in ws[4]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0F172A")
    for x in lista:
        ws.append([x["uf"], x["filial"], x["pesquisador"], x["rota_txt"], " ⇄ ".join(o["empresa"] for o in x["cobertas"]) if len(x["cobertas"]) > 1 else ""]
                  + [o["loja"] + (" (ajustado)" if o["ajustado"] else "") for o in x["dias"]])
    ws["A1"].font = Font(bold=True, size=13)
    for col, larg in zip("ABCDEFGHIJ", (6, 46, 40, 24, 34, 40, 40, 40, 40, 40)):
        ws.column_dimensions[col].width = larg
    for row in ws.iter_rows(min_row=5):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "D5"
    # base de rotas, no mesmo padrão do upload
    b = wb.create_sheet("Rotas")
    b.append(COLUNAS + ["UF"])
    for r in carregar().sort_values(["uf", "filial", "pesquisador"]).to_dict("records"):
        b.append([r["filial"], r["pesquisador"], r["filialconcorrente"], r["empresaconcorrente"], r["rota"], r["uf"]])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def modelo() -> bytes:
    """Planilha modelo do upload."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Rotas"
    ws.append(COLUNAS + ["UF"])
    ws.append(["278 - MATEUS SUPERMERCADOS S.A. MIX JUAZEIRO", "139491 - NOME DO PESQUISADOR", "1753 - ASSAI - JUAZEIRO - BA", "81 - ASSAI", "ALTERNAR DIARIAMENTE", "BA"])
    ws.append(["278 - MATEUS SUPERMERCADOS S.A. MIX JUAZEIRO", "139491 - NOME DO PESQUISADOR", "3088 - ECONOMART - JUAZEIRO - BA", "1579 - ECONOMART ATACADISTA", "ALTERNAR DIARIAMENTE", "BA"])
    for col, larg in zip("ABCDEF", (46, 40, 48, 30, 24, 6)):
        ws.column_dimensions[col].width = larg
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
