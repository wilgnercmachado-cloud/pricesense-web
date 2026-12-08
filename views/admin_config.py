"""Configuração do Pricing na Administração (02/12/2026): Concorrência, Regra de Negócio, Arredondamento e piso,
Universo PP e uploads de regras. Saíram da gaveta da PriceMetrics, onde fica só a pesquisa 1067 do dia.

Administrador altera direto. Analista do Pricing vê tudo e envia para aprovação (Concorrência, Regra de Negócio,
Universo PP e uploads); arredondamento e piso são regra do time e só o administrador altera.
"""
from __future__ import annotations

import html as _h
import json

import numpy as np
import pandas as pd
import streamlit as st

from core import auth
from ui import components as ui


def _base():
    from views import regular as rg
    fonte = rg.base_atual()
    if fonte is None:
        ui.vazio("Base de pesquisa não encontrada", "Publique o relatório Competitividade Pricing GMAT na biblioteca.")
        return None
    df, meta, rel = fonte
    permitidos = auth.estados_permitidos()
    if permitidos is not None:
        df = df[df["Estado"].map(auth.sigla_estado).isin(permitidos)]
    return df, meta, rel


# ==================================================================================================== Concorrência
_CSS_CC = """<style>
.st-key-cc_lista{border:1px solid var(--ps-line);border-radius:18px;background:var(--ps-surface);padding:6px 6px 6px 6px}
[class*='st-key-cc_it_']{position:relative;margin:0 !important}
[class*='st-key-cc_ir_']{position:absolute !important;inset:0;z-index:3;margin:0 !important}
[class*='st-key-cc_ir_'] [data-testid='stButton'],[class*='st-key-cc_ir_'] button{width:100% !important;height:100% !important;min-height:0 !important}
[class*='st-key-cc_ir_'] button{opacity:0;cursor:pointer}
.cc-uf{display:flex;align-items:center;gap:8px;margin:12px 10px 4px;font-size:.72rem;font-weight:650;letter-spacing:.04em;color:var(--ps-faint)}
.cc-uf:first-child{margin-top:4px}.cc-uf::after{content:'';flex:1;height:1px;background:var(--ps-line)}
.cc-it{display:grid;grid-template-columns:4px minmax(0,1fr) auto;gap:10px;align-items:center;padding:9px 12px 9px 0;border-radius:12px;
  transition:background .15s}
[class*='st-key-cc_it_']:hover .cc-it{background:color-mix(in srgb,var(--ps-primary) 6%,transparent)}
.cc-it i{align-self:stretch;border-radius:4px;background:transparent}
.cc-it.on{background:color-mix(in srgb,var(--ps-primary) 10%,transparent)} .cc-it.on i{background:var(--ps-primary)}
.cc-it b{display:block;font-size:.88rem;font-weight:600;color:var(--ps-ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cc-it small{display:block;font-size:.74rem;color:var(--ps-muted);margin-top:1px}
.cc-it em{font-style:normal;font-variant-numeric:tabular-nums;font-size:.72rem;font-weight:650;padding:2px 8px;border-radius:10px;
  background:color-mix(in srgb,var(--ps-ink) 6%,transparent);color:var(--ps-muted)}
.cc-it em.off{background:color-mix(in srgb,#F59E0B 16%,transparent);color:#B45309}
.cc-it em.idx{background:color-mix(in srgb,var(--ps-primary) 14%,transparent);color:var(--ps-primary)}
.cc-head{display:flex;align-items:flex-end;gap:16px;padding:18px 22px;border:1px solid var(--ps-line);border-radius:18px;
  background:linear-gradient(135deg,color-mix(in srgb,var(--ps-primary) 9%,var(--ps-surface)) 0%,var(--ps-surface) 62%)}
.cc-head .cod{font:600 .78rem 'Geist Mono',monospace;color:var(--ps-primary);letter-spacing:.02em}
.cc-head h2{margin:2px 0 0;font-size:1.45rem;font-weight:660;letter-spacing:-.02em;color:var(--ps-ink)}
.cc-head p{margin:4px 0 0;font-size:.85rem;color:var(--ps-muted)}
.cc-head .nums{margin-left:auto;display:flex;gap:18px}
.cc-head .nums div{text-align:right}.cc-head .nums b{display:block;font-size:1.35rem;font-weight:650;font-variant-numeric:tabular-nums;color:var(--ps-ink);line-height:1.1}
.cc-head .nums span{font-size:.72rem;color:var(--ps-muted)}
.cc-sec{display:flex;align-items:baseline;gap:10px;margin:18px 2px 6px}
.cc-sec h4{margin:0;font-size:.98rem;font-weight:640;color:var(--ps-ink)} .cc-sec p{margin:0;font-size:.8rem;color:var(--ps-muted)}
[class*='st-key-cc_row_']{border:1px solid var(--ps-line);border-radius:14px;background:var(--ps-surface);padding:8px 14px 8px 14px;margin-bottom:-6px;
  transition:border-color .15s,opacity .15s}
[class*='st-key-cc_row_']:hover{border-color:color-mix(in srgb,var(--ps-primary) 40%,var(--ps-line))}
[class*='st-key-cc_row_'].cc-off,[class*='st-key-cc_rowoff_']{opacity:.62}
[class*='st-key-cc_rowoff_']{border:1px dashed var(--ps-line);border-radius:14px;background:transparent;padding:8px 14px;margin-bottom:-6px}
.cc-loja b{display:block;font-size:.9rem;font-weight:600;color:var(--ps-ink);line-height:1.25}
.cc-loja small{display:block;font-size:.75rem;color:var(--ps-muted);margin-top:2px}
.cc-loja .tag{display:inline-block;font:600 .68rem 'Geist Mono',monospace;padding:1px 6px;border-radius:6px;margin-right:6px;
  background:color-mix(in srgb,var(--ps-ink) 7%,transparent);color:var(--ps-muted)}
.cc-dado{text-align:right;line-height:1.2}.cc-dado b{display:block;font-size:.88rem;font-weight:600;font-variant-numeric:tabular-nums;color:var(--ps-ink)}
.cc-dado span{font-size:.7rem;color:var(--ps-muted)} .cc-dado b.velha{color:#B45309}
[class*='st-key-cc_idx_']{border:1px solid color-mix(in srgb,var(--ps-primary) 35%,var(--ps-line));border-radius:14px;padding:10px 14px;margin-bottom:-6px;
  background:color-mix(in srgb,var(--ps-primary) 5%,var(--ps-surface))}
[class*='st-key-cc_idx_'] [data-testid='stNumberInput'] input{font-family:'Geist Mono',monospace;text-align:right}
.cc-vazio{padding:16px;border:1px dashed var(--ps-line);border-radius:14px;color:var(--ps-muted);font-size:.85rem;text-align:center}
.cc-pend{display:flex;gap:8px;align-items:center;padding:10px 14px;border-radius:12px;font-size:.84rem;
  background:color-mix(in srgb,#F59E0B 12%,transparent);color:#92400E}
.cc-sujo{display:inline-flex;align-items:center;gap:6px;font-size:.8rem;color:var(--ps-primary);font-weight:600}
.cc-sujo::before{content:'';width:7px;height:7px;border-radius:50%;background:var(--ps-primary)}
</style>"""


@st.cache_resource(show_spinner=False, max_entries=1)
def _coletas_da_filial(versao: str, _col: dict) -> pd.DataFrame:
    """Dias com coleta e última coleta de cada loja concorrente FEITA PELA PRÓPRIA FILIAL (bloco data4 do HTML)."""
    import datetime as _dt
    d = pd.DataFrame({"f": np.asarray(_col["f"]).astype(np.int32), "k": np.asarray(_col["k"]).astype(np.int32),
                      "dia": np.asarray(_col["dia"]).astype(np.int32)}).drop_duplicates()
    g = d.groupby(["f", "k"])["dia"].agg(["size", "max"]).reset_index()
    g.columns = ["f", "k", "dias", "ult"]
    g["ult_txt"] = [_dt.date.fromordinal(int(x)).strftime("%d/%m") if x > 0 else "" for x in g["ult"]]
    return g


def _nome_loja(nome: str) -> tuple[str, str]:
    """'3096 - SUPERMERCADOS BH - VILA VERDE - PORTO SEGURO - BA' -> ('Supermercados Bh · Vila Verde · Porto Seguro', '3096')."""
    partes = [x.strip() for x in str(nome).split(" - ")]
    cod = partes[0] if partes and partes[0].isdigit() else ""
    resto = partes[1:] if cod else partes
    if resto and len(resto[-1]) == 2 and resto[-1].isalpha():
        resto = resto[:-1]
    return " · ".join(x.title() for x in resto) or str(nome), cod


def concorrencia(admin: bool) -> None:
    from core import aprovacoes as ap
    from core import concorrencia as cc
    b = _base()
    if b is None:
        return
    df, meta, rel = b
    h = meta.get("hist") or {}
    pf, pk = meta.get("pares_historico") or ((), ())
    if not len(pf) or not h.get("K"):
        ui.vazio("A base não traz as lojas por filial", "O relatório publicado não trouxe o bloco de concorrentes por filial.")
        return
    ss = st.session_state
    usuario = ss.get("usuario_login", "")
    K = list(h["K"])
    cod_k = [cc.codigo(n) for n in K]
    cfg = cc.configuracao()
    fil = df[["_f", "Filial", "Estado"]].drop_duplicates("_f").copy()
    fil["cod"] = [cc.codigo(x) for x in fil["Filial"].astype(str)]
    fil = fil.dropna(subset=["cod"]).sort_values(["Estado", "cod"])
    pares = pd.DataFrame({"f": np.asarray(pf).astype(int), "k": np.asarray(pk).astype(int)}).drop_duplicates()
    por_f = pares.groupby("f")["k"].apply(list).to_dict()
    col = meta.get("coletas") or {}
    stats = _coletas_da_filial(f"{rel.get('id')}:{rel.get('atualizado_em')}", col) if col else pd.DataFrame(columns=["f", "k", "dias", "ult", "ult_txt"])
    ult_base = int(np.max(col["dia"])) if col and len(col.get("dia", [])) else 0
    st.html(_CSS_CC)
    pend = [p for p in ap.pendentes() if p.get("tipo") == "concorrencia"]

    # ---- barra de busca e estado
    t1, t2 = st.columns([1.4, 2], vertical_alignment="bottom")
    busca = t1.text_input("Buscar filial", key="cc_busca", placeholder="Código ou nome da filial", label_visibility="collapsed").strip().lower()
    ufs = sorted(fil["Estado"].astype(str).unique())
    sig = {u: u.split(" - ")[0] for u in ufs}
    uf_sel = t2.segmented_control("Estado", ["Todos"] + ufs, format_func=lambda u: u if u == "Todos" else sig[u], default="Todos",
                                  key="cc_uf_sel", label_visibility="collapsed")
    v = fil if uf_sel in (None, "Todos") else fil[fil["Estado"].astype(str) == uf_sel]
    if busca:
        v = v[v["Filial"].astype(str).str.lower().str.contains(busca, regex=False)]
    if v.empty:
        ui.vazio("Nenhuma filial", "Mude a busca ou o estado.")
        return
    if ss.get("cc_fil_sel") not in set(v["cod"].astype(int)):
        ss.cc_fil_sel = int(v["cod"].iloc[0])

    desl_por = cfg.loc[~cfg["ativo"]].groupby("filial").size().to_dict() if len(cfg) else {}
    idx_por = cfg.loc[cfg["ativo"] & cfg["indexado"]].groupby("filial").size().to_dict() if len(cfg) else {}
    esq, dir_ = st.columns([1, 2.35], gap="medium")
    with esq:
        with st.container(height=690, key="cc_lista", border=False):
            uf_ant = None
            for _, r in v.iterrows():
                fcod = int(r["cod"])
                if r["Estado"] != uf_ant:
                    uf_ant = r["Estado"]
                    st.html(f"<div class='cc-uf'>{_h.escape(str(uf_ant))}</div>")
                nome = str(r["Filial"]).split(" - ", 1)[-1]
                n_l = len(por_f.get(int(r["_f"]), []))
                badges = ""
                if desl_por.get(fcod):
                    badges += f"<em class='off' title='desligadas'>{desl_por[fcod]} off</em>"
                if idx_por.get(fcod):
                    badges += f"<em class='idx' title='indexadas'>{idx_por[fcod]} idx</em>"
                badges = badges or f"<em>{n_l}</em>"
                with st.container(key=f"cc_it_{fcod}"):
                    st.html(f"<div class='cc-it{' on' if fcod == ss.cc_fil_sel else ''}'><i></i><div><b>{_h.escape(nome)}</b>"
                            f"<small>{fcod} · {n_l} loja{'s' if n_l != 1 else ''} no histórico</small></div><span>{badges}</span></div>")
                    if st.button(f"Abrir {nome}", key=f"cc_ir_{fcod}"):
                        ss.cc_fil_sel = fcod
                        st.rerun()

    with dir_:
        fcod = int(ss.cc_fil_sel)
        rf = fil[fil["cod"] == fcod].iloc[0]
        f_idx = int(rf["_f"])
        uf = str(rf["Estado"])
        cfg_f = cfg[cfg["filial"].astype("int64") == fcod] if len(cfg) else cfg
        # rascunho da filial (o que o usuário mexeu e ainda não salvou)
        rasc = ss.setdefault("cc_rasc", {})
        if fcod not in rasc:
            rasc[fcod] = {"off": sorted(int(x) for x in cfg_f.loc[~cfg_f["ativo"], "concorrente"]),
                          "idx": {int(r_["concorrente"]): [float(r_["pct_a"]), float(r_["pct_b"]), float(r_["pct_c"])]
                                  for _, r_ in cfg_f[cfg_f["ativo"] & cfg_f["indexado"]].iterrows()}}
        R = rasc[fcod]
        salvo = {"off": sorted(int(x) for x in cfg_f.loc[~cfg_f["ativo"], "concorrente"]),
                 "idx": {int(r_["concorrente"]): [float(r_["pct_a"]), float(r_["pct_b"]), float(r_["pct_c"])]
                         for _, r_ in cfg_f[cfg_f["ativo"] & cfg_f["indexado"]].iterrows()}}
        ks = sorted(por_f.get(f_idx, []), key=lambda k: str(K[k]))
        st_f = stats[stats["f"] == f_idx].set_index("k") if len(stats) else stats
        ligadas = sum(1 for k in ks if cod_k[k] not in R["off"])
        st.html(f"<div class='cc-head'><div><span class='cod'>FILIAL {fcod} · {_h.escape(uf)}</span>"
                f"<h2>{_h.escape(str(rf['Filial']).split(' - ', 1)[-1].title())}</h2>"
                f"<p>Lojas que esta filial já pesquisou. Desligada, a loja sai do preço vencedor, da moda, do gráfico e do cenário crítico desta filial.</p></div>"
                f"<div class='nums'><div><b>{ligadas}</b><span>ligadas</span></div><div><b>{len(ks) - ligadas}</b><span>desligadas</span></div>"
                f"<div><b>{len(R['idx'])}</b><span>indexadas</span></div></div></div>")
        meus_pend = [p for p in pend if str((p.get("resumo") or {}).get("filial")) == str(fcod)]
        if meus_pend:
            p0 = meus_pend[0]
            st.html(f"<div class='cc-pend'>{ui._icone('relogio')}<span>{_h.escape(str(p0.get('usuario')))} enviou uma mudança para esta filial "
                    f"em {_h.escape(str(p0.get('criado_em'))[:16].replace('T', ' '))}. Ela aguarda aprovação em Aprovações.</span></div>")

        # ---- lojas do histórico
        st.html("<div class='cc-sec'><h4>Lojas da filial</h4><p>Ligada = entra na conta. A última coleta é a feita pela própria filial.</p></div>")
        if not ks:
            st.html("<div class='cc-vazio'>Nenhuma loja no histórico desta filial.</div>")
        for k in ks:
            c = cod_k[k]
            if c is None:
                continue
            on = c not in R["off"]
            titulo, codtxt = _nome_loja(K[k])
            dias = int(st_f["dias"].get(k, 0)) if len(st_f) else 0
            ult = int(st_f["ult"].get(k, 0)) if len(st_f) else 0
            ult_txt = str(st_f["ult_txt"].get(k, "")) if len(st_f) else ""
            velha = ult_base and ult and ult_base - ult > 7
            with st.container(key=f"cc_row_{fcod}_{c}" if on else f"cc_rowoff_{fcod}_{c}"):
                a1, a2, a3, a4 = st.columns([0.55, 4.2, 1.1, 1.1], vertical_alignment="center")
                novo = a1.toggle("Acompanhar", value=on, key=f"cc_tg_{fcod}_{c}", label_visibility="collapsed", disabled=False)
                a2.html(f"<div class='cc-loja'><b>{_h.escape(titulo)}</b><small><span class='tag'>{_h.escape(codtxt)}</span>"
                        f"{'desligada: fora da conta' if not novo else 'na conta do preço vencedor'}</small></div>")
                a3.html(f"<div class='cc-dado'><b class='{'velha' if velha else ''}'>{_h.escape(ult_txt) or '—'}</b><span>última coleta</span></div>")
                a4.html(f"<div class='cc-dado'><b>{dias}</b><span>dias com coleta</span></div>")
                if novo != on:
                    R["off"] = sorted(set(R["off"]) - {c}) if novo else sorted(set(R["off"]) | {c})
                    st.rerun()

        # ---- indexação
        st.html("<div class='cc-sec'><h4>Indexação</h4><p>Loja de outra filial com um % sobre o preço dela, pela curva do item. "
                "Ex.: 3 = 3% acima; −2 = 2% abaixo.</p></div>")
        nome_cod = {c: K[k] for k, c in enumerate(cod_k) if c is not None}
        if not R["idx"]:
            st.html("<div class='cc-vazio'>Nenhuma loja indexada nesta filial.</div>")
        for c, pcts in list(R["idx"].items()):
            titulo, codtxt = _nome_loja(nome_cod.get(c, str(c)))
            with st.container(key=f"cc_idx_{fcod}_{c}"):
                b1, b2, b3, b4, b5 = st.columns([3.6, 1, 1, 1, 0.45], vertical_alignment="center")
                b1.html(f"<div class='cc-loja'><b>{_h.escape(titulo)}</b><small><span class='tag'>{_h.escape(codtxt)}</span>indexada</small></div>")
                vals = []
                for col_, rot, j in ((b2, "Curva A", 0), (b3, "Curva B", 1), (b4, "Curva C", 2)):
                    chave = f"cc_p{j}_{fcod}_{c}"
                    if chave not in ss:
                        ss[chave] = float(pcts[j])
                    vals.append(col_.number_input(f"{rot} (%)", min_value=-50.0, max_value=100.0, step=0.5, format="%.1f", key=chave))
                R["idx"][c] = [float(x) for x in vals]
                if b5.button("", icon=":material/close:", key=f"cc_rm_{fcod}_{c}", help="Tirar a indexação"):
                    R["idx"].pop(c, None)
                    for j in range(3):
                        ss.pop(f"cc_p{j}_{fcod}_{c}", None)
                    st.rerun()
        # lojas para indexar: primeiro as coletadas no estado da filial
        U = list(h.get("U") or [])
        u = U.index(uf) if uf in U else -1
        no_estado = set(np.unique(np.asarray(h["dK"])[np.asarray(h["dU"]) == u]).tolist()) if u >= 0 else set()
        ja = {cod_k[k] for k in ks} | set(R["idx"])
        cand = [(0 if k in no_estado else 1, str(K[k]), c) for k, c in enumerate(cod_k) if c is not None and c not in ja]
        cand.sort()
        mesmo_uf = {x[2] for x in cand if x[0] == 0}
        n1, n2 = st.columns([4, 1.2], vertical_alignment="bottom")
        escolha = n1.selectbox("Indexar uma loja", [x[2] for x in cand], index=None, key=f"cc_add_{fcod}",
                               format_func=lambda c: ("● " if c in mesmo_uf else "") + str(nome_cod.get(c, c)),
                               placeholder="Escolha a loja (as do mesmo estado vêm primeiro)")
        if n2.button("Indexar", icon=":material/add:", key=f"cc_addok_{fcod}", width="stretch", disabled=escolha is None):
            R["idx"][int(escolha)] = [0.0, 0.0, 0.0]
            st.rerun()

        # ---- rodapé
        sujo = sorted(R["off"]) != sorted(salvo["off"]) or R["idx"] != salvo["idx"]
        st.html("<div style='height:10px'></div>")
        r1, r2, r3 = st.columns([2.2, 1, 1.4], vertical_alignment="center")
        r1.html("<span class='cc-sujo'>Alterações não salvas nesta filial</span>" if sujo
                else "<span style='font-size:.8rem;color:var(--ps-muted)'>Sem alterações.</span>")
        if r2.button("Descartar", key=f"cc_desc_{fcod}", width="stretch", disabled=not sujo):
            rasc.pop(fcod, None)
            for k_ in [x for x in ss.keys() if str(x).startswith((f"cc_tg_{fcod}_", f"cc_p0_{fcod}_", f"cc_p1_{fcod}_", f"cc_p2_{fcod}_"))]:
                ss.pop(k_, None)
            st.rerun()
        rot = "Salvar e recalcular" if admin else "Enviar para aprovação"
        if r3.button(rot, type="primary", icon=":material/save:" if admin else ":material/send:", key=f"cc_ok_{fcod}", width="stretch", disabled=not sujo):
            indexados = [{"concorrente": c, "pct_a": p[0], "pct_b": p[1], "pct_c": p[2]} for c, p in R["idx"].items()]
            try:
                if admin:
                    cc.salvar(fcod, list(R["off"]), indexados, usuario)
                    rasc.pop(fcod, None)
                    st.toast(f"Filial {fcod} salva. O preço vencedor e a sugestão do motor estão sendo recalculados.", icon=":material/check_circle:")
                else:
                    pedido = {"filial": fcod, "nome": str(rf["Filial"]), "desligados": list(R["off"]), "indexados": indexados}
                    ap.enviar("concorrencia", usuario, f"Concorrência {rf['Filial']}", json.dumps(pedido).encode("utf-8"),
                              {"filial": str(fcod), "lojas desligadas": len(R["off"]), "lojas indexadas": len(indexados)})
                    rasc.pop(fcod, None)
                    st.toast("Enviado para aprovação do administrador.", icon=":material/pending:")
                st.rerun()
            except Exception as exc:
                st.error(f"Não foi possível gravar: {exc}. Rode o bloco 23 no SQL Editor do Supabase.", icon=":material/error:")


# ==================================================================================================== Arredondamento e piso
_CSS_RND = """<style>
.rn-card{border:1px solid var(--ps-line);border-radius:16px;padding:16px 18px;background:var(--ps-surface);height:100%}
.rn-card.on{border-color:var(--ps-primary);box-shadow:0 0 0 3px color-mix(in srgb,var(--ps-primary) 14%,transparent)}
.rn-card h4{margin:0 0 2px;font-size:1rem;font-weight:640;color:var(--ps-ink)} .rn-card p{margin:0 0 10px;font-size:.8rem;color:var(--ps-muted)}
.rn-fx{display:grid;grid-template-columns:22px 130px 1fr;gap:6px 10px;font-size:.8rem;align-items:baseline}
.rn-fx b{font:600 .78rem 'Geist Mono',monospace;color:var(--ps-primary)} .rn-fx span{color:var(--ps-muted)} .rn-fx em{font-style:normal;color:var(--ps-ink)}
.rn-sim{display:flex;gap:10px;flex-wrap:wrap;margin-top:6px}
.rn-sim div{flex:1;min-width:150px;border:1px solid var(--ps-line);border-radius:14px;padding:12px 14px;background:var(--ps-surface)}
.rn-sim span{display:block;font-size:.74rem;color:var(--ps-muted)} .rn-sim b{font:650 1.5rem 'Geist Mono',monospace;color:var(--ps-ink)}
.rn-sim div.on{border-color:var(--ps-primary)} .rn-sim div.on b{color:var(--ps-primary)}
</style>"""
_REGRAS = {"8": {"A": [5, 8, 9], "B": [5, 8, 9], "C": [0, 5, 8, 9], "D": [9]}, "sem8": {"A": [5, 9], "B": [5, 9], "C": [0, 5, 9], "D": [9]}}


def _vc(reg: dict) -> dict:
    """Mesma tabela de centavos permitidos da mesa (tabelaVC)."""
    out = {}
    for f in "ABCD":
        l = []
        for c in range(100):
            p, u = c // 10, c % 10
            if f == "A":
                ok = u in reg["A"]
            elif f == "B":
                ok = 1 <= p <= 9 and u in reg["B"]
            elif f == "C":
                ok = (3 <= p <= 9 and p in (5, 9)) if u == 0 else (3 <= p <= 9 and u in reg["C"])
            else:
                ok = (3 <= p <= 9 and p in (5, 9)) if u == 0 else (3 <= p <= 9 and u == 9)
            if ok:
                l.append(c)
        out[f] = l
    return out


def _arredonda(preco: float, regra: str) -> float:
    """roundVarejo da mesa: o centavo permitido mais próximo (empate: o menor)."""
    pc = int(round(preco * 100))
    f = "A" if pc <= 1099 else "B" if pc <= 1999 else "C" if pc <= 4000 else "D"
    vc = _vc(_REGRAS[regra])[f]
    b = pc // 100
    cands = [bb * 100 + c for bb in (b - 1, b, b + 1) for c in vc]
    if not cands or pc in cands:
        return pc / 100
    alvo, melhor, dist = pc / 100, cands[0], float("inf")
    for x in cands:                                   # mesma conta em ponto flutuante da mesa (maisPerto)
        d = abs(x / 100 - alvo)
        if d < dist:
            melhor, dist = x, d
    return melhor / 100


def arredondamento(admin: bool) -> None:
    from core import config_time as ct
    b = _base()
    ufs = sorted(b[0]["Estado"].astype(str).unique()) if b else []
    cfg = ct.carregar()
    st.html(_CSS_RND)
    st.caption("Regra única do time: vale na mesa de todos os usuários. " + ("Só administrador altera." if not admin else "")
               + (f" Última alteração: {cfg['por']} em {str(cfg['em'])[:16].replace('T', ' ')}." if cfg.get("em") else " Ainda nos padrões."))
    faixas = [("A", "até R$ 10,99"), ("B", "R$ 11,00 a 19,99"), ("C", "R$ 20,00 a 40,00"), ("D", "acima de R$ 40,00")]

    def txt(reg, f):
        r = _REGRAS[reg][f]
        if f == "A":
            return "centavos terminando em " + ", ".join(map(str, r))
        if f == "B":
            return "dezena 1 a 9, final " + ", ".join(map(str, r))
        return "dezena 3 a 9, final " + ", ".join(str(x) for x in r if x) + (" (ou ,50 e ,90)" if 0 in r or f == "D" else "")
    rnd = st.session_state.get("rn_sel", cfg["rnd"])
    c1, c2 = st.columns(2, gap="medium")
    for col_, k, nome in ((c1, "8", "Com final 8"), (c2, "sem8", "Sem final 8")):
        with col_:
            linhas = "".join(f"<b>{f}</b><span>{t}</span><em>{txt(k, f)}</em>" for f, t in faixas)
            st.html(f"<div class='rn-card{' on' if rnd == k else ''}'><h4>{nome}</h4><p>O novo varejo vai para o centavo permitido mais próximo; "
                    f"o atacado termina no mesmo dígito e nunca passa do varejo.</p><div class='rn-fx'>{linhas}</div></div>")
            if admin and st.button("Usar esta regra" if rnd != k else "Regra escolhida", key=f"rn_b_{k}", width="stretch", disabled=rnd == k,
                                   type="secondary"):
                st.session_state.rn_sel = k
                st.rerun()
    st.markdown("**Simulador**")
    s1, s2 = st.columns([1, 2.2], vertical_alignment="bottom")
    preco = s1.number_input("Preço calculado pelo motor", min_value=0.01, max_value=9999.0, value=12.47, step=0.01, format="%.2f", key="rn_sim")
    br = lambda x: f"{x:.2f}".replace(".", ",")
    s2.html("<div class='rn-sim'>" + "".join(
        f"<div class='{'on' if rnd == k else ''}'><span>{n}</span><b>{br(_arredonda(preco, k))}</b></div>"
        for k, n in (("8", "Com final 8"), ("sem8", "Sem final 8"))) + "</div>")
    st.markdown("**Piso de margem por estado**")
    st.caption("Itens da cesta usam a margem mínima do estado (padrão −15%). Os demais usam a margem mínima do Profimetrics; sem regra, o piso do estado (padrão 0%, o custo).")
    tab = pd.DataFrame([{"Estado": u, "Cesta (%)": float(cfg["piso"].get(u, {}).get("cesta", -15.0)),
                         "Sem Profimetrics (%)": float(cfg["piso"].get(u, {}).get("sem", 0.0))} for u in ufs])
    ed = st.data_editor(tab, key="rn_piso", hide_index=True, width="stretch", disabled=["Estado"] if admin else True,
                        column_config={"Cesta (%)": st.column_config.NumberColumn(format="%.1f", min_value=-60.0, max_value=60.0, step=0.5),
                                       "Sem Profimetrics (%)": st.column_config.NumberColumn(format="%.1f", min_value=-60.0, max_value=60.0, step=0.5)})
    if not admin:
        return
    d1, d2 = st.columns([1, 1])
    if d1.button("Voltar aos padrões", key="rn_pad", width="stretch", icon=":material/undo:"):
        ct.salvar("8", {}, st.session_state.get("usuario_login", ""))
        st.session_state.pop("rn_sel", None); st.session_state.pop("rn_piso", None)
        st.toast("Arredondamento e piso voltaram aos padrões.", icon=":material/undo:")
        st.rerun()
    if d2.button("Salvar para o time", type="primary", key="rn_ok", width="stretch", icon=":material/save:"):
        piso = {str(r["Estado"]): {"cesta": float(r["Cesta (%)"]), "sem": float(r["Sem Profimetrics (%)"])} for _, r in ed.iterrows()}
        ct.salvar(rnd, piso, st.session_state.get("usuario_login", ""))
        st.session_state.pop("rn_sel", None)
        st.toast("Salvo. A mesa de todos passa a usar a nova regra.", icon=":material/check_circle:")
        st.rerun()


# ==================================================================================================== Regra, Universo PP, uploads
def regra() -> None:
    from views import regular as rg
    b = _base()
    if b is None:
        return
    rg._formacao(b[0])
    _delta_pdv(b[0], auth.eh_admin())


def _delta_pdv(df: pd.DataFrame, admin: bool) -> None:
    """Delta do PDV por estado (08/12/2026): quanto o novo preço pode subir ou descer em relação ao PDV atual.
    Fora da faixa, a mesa tenta o concorrente secundário, depois a moda e, por último, o preço objetivo."""
    from core import config_time as ct
    cfg = ct.carregar()
    st.markdown("**Delta do PDV** <span style='color:var(--ps-muted);font-size:.8rem'>quanto o novo preço pode mudar sobre o PDV atual</span>",
                unsafe_allow_html=True)
    st.caption("Vale para o preço final da regra de mercado (já com máxima, mínima e arredondamento). Se a mudança passar da faixa, "
               "a mesa refaz a regra sobre o concorrente secundário; se ainda passar, sobre a moda; se ainda passar, usa o preço objetivo. "
               "Target e Universo PP não passam por essa regra." + ("" if admin else " Só administrador altera."))
    ufs = sorted(df["Estado"].astype(str).unique())
    pad = ct.DELTA_PDV_PADRAO
    tab = pd.DataFrame([{"Estado": u, "Pode subir até (+%)": float(cfg.get("dpdv", {}).get(u, {}).get("sobe", pad["sobe"])),
                         "Pode descer até (−%)": float(cfg.get("dpdv", {}).get(u, {}).get("desce", pad["desce"]))} for u in ufs])
    ed = st.data_editor(tab, key="dpdv_ed", hide_index=True, width="stretch", disabled=["Estado"] if admin else True,
                        column_config={"Pode subir até (+%)": st.column_config.NumberColumn(format="%.1f", min_value=0.5, max_value=500.0, step=0.5),
                                       "Pode descer até (−%)": st.column_config.NumberColumn(format="%.1f", min_value=0.5, max_value=95.0, step=0.5)})
    if not admin:
        return
    d1, d2 = st.columns(2)
    if d1.button("Voltar ao padrão (+80% / −40%)", key="dpdv_pad", width="stretch", icon=":material/undo:"):
        ct.salvar_delta_pdv({}, st.session_state.get("usuario_login", ""))
        st.session_state.pop("dpdv_ed", None)
        st.toast("Delta do PDV voltou ao padrão.", icon=":material/undo:")
        st.rerun()
    if d2.button("Salvar delta do PDV", type="primary", key="dpdv_ok", width="stretch", icon=":material/save:"):
        dados = {str(r["Estado"]): {"sobe": float(r["Pode subir até (+%)"]), "desce": float(r["Pode descer até (−%)"])} for _, r in ed.iterrows()}
        ct.salvar_delta_pdv(dados, st.session_state.get("usuario_login", ""))
        st.toast("Salvo. A mesa de todos passa a usar o novo delta do PDV.", icon=":material/check_circle:")
        st.rerun()


def universo_pp() -> None:
    from views import regular as rg
    b = _base()
    if b is None:
        return
    rg._pp_conteudo(b[0])


def uploads() -> None:
    from views import regular as rg
    b = _base()
    if b is None:
        return
    df, meta, rel = b
    rg._uploads(rel, meta, df, sem_1067=True)
