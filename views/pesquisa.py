"""Market Metrics: o comprador analisa o histórico de preço do mercado por filial e produto e extrai moda e menor recente.

Filtros como os da PriceMetrics (vários estados, comprador, departamento, categoria, cesta). Tudo sai da base que o
servidor já tem carregada (Competitividade Pricing GMAT + 1067 do dia): consultar e extrair não consome o Supabase.
"""
from __future__ import annotations

import hashlib

import streamlit as st
import streamlit.components.v1 as components

from core import auth, db
from core import mercado as mc
from ui import components as ui
from ui import theme

from ui.components import componente as _componente  # noqa: E402
_MERCADO = _componente("market_metrics_v2", path=ui.pasta_mercado())


def _tokens() -> str:
    t = theme.tokens()
    nomes = ["canvas", "surface", "surface_solid", "field", "raised", "ink", "muted", "faint", "line", "line_strong", "primary", "primary_hover",
             "primary_soft", "up", "up_soft", "down", "amber", "amber_soft"]
    return "".join(f"--{k.replace('_', '-')}:{t[k]};" for k in nomes) + f"--shadow:{t['shadow']};"


def _opcoes(df, coluna: str) -> list[str]:
    if coluna not in df:
        return []
    return sorted(x for x in df[coluna].astype(str).unique() if x and x.lower() not in ("nan", "none", "-"))


def render() -> None:
    st.html("<style>[data-testid='stMainBlockContainer']{max-width:none !important;padding:.75rem 1rem 0 1rem !important}@media (max-width:760px){[data-testid='stMainBlockContainer']{padding-top:3.4rem !important}}"
            ".st-key-mk_topo{position:fixed !important;top:11px;right:20px;z-index:1000002;width:auto !important;gap:6px}"
            ".st-key-mk_topo [data-testid='stPopover'] button{height:38px;min-height:38px;border-radius:19px;padding:0 12px;"
            "background:var(--ps-surface);border:1px solid var(--ps-line)}</style>")
    try:
        with st.spinner("Lendo a base de pesquisa"):
            fonte = mc.base_padrao()
    except Exception as exc:
        st.error(f"Não foi possível ler a base de pesquisa: {exc}", icon=":material/error:")
        return
    if fonte is None:
        ui.vazio("Base de pesquisa não encontrada", "Escolha o HTML do Competitividade Pricing GMAT na PriceMetrics: a pesquisa usa o histórico dele." if db.modo_local() else "Publique o relatório Competitividade Pricing GMAT na biblioteca: a pesquisa usa o histórico dele.")
        return
    df, meta, rel = fonte
    h = meta.get("hist") or {}
    ufs = [u for u in h.get("U", []) if u in set(df["Estado"].astype(str).unique())]
    permitidos = auth.estados_permitidos()
    if permitidos is not None:
        ufs = [u for u in ufs if auth.sigla_estado(u) in permitidos]
    if not ufs:
        ui.vazio("Sem pesquisa nos seus estados", "A base não trouxe coletas dos estados em que você atua.")
        return
    f = st.session_state.setdefault("mk2_filtros", {"ufs": [ufs[0]], "comp": [], "deps": [], "cats": [], "fils": [], "cesta": True})
    f.setdefault("fils", [])
    f["ufs"] = [u for u in f["ufs"] if u in ufs] or [ufs[0]]
    base_uf = df[df["Estado"].astype(str).isin(ufs)]
    resumo = ", ".join(u.split(" - ")[0] for u in f["ufs"][:4]) + ("…" if len(f["ufs"]) > 4 else "")
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="mk_topo"):
        with st.popover(f"Filtros · {resumo}", icon=":material/filter_list:", help="Estados, comprador, departamento, categoria e cesta"):
            ui.gaveta_topo("Filtros", "Os mesmos recortes da PriceMetrics")
            with st.form("mk2_form", border=False):
                sel_ufs = st.multiselect("Estados", ufs, default=f["ufs"], placeholder="Escolha um ou mais estados")
                comp = st.multiselect("Comprador", _opcoes(base_uf, "Comprador"), default=[c for c in f["comp"] if c in _opcoes(base_uf, "Comprador")], placeholder="Todos")
                deps = st.multiselect("Departamento", _opcoes(base_uf, "Departamento"), default=[d for d in f["deps"] if d in _opcoes(base_uf, "Departamento")], placeholder="Todos")
                cats = st.multiselect("Categoria", _opcoes(base_uf, "Categoria"), default=[c for c in f["cats"] if c in _opcoes(base_uf, "Categoria")], placeholder="Todas")
                fils_op = _opcoes(base_uf[base_uf["Estado"].astype(str).isin(f["ufs"])], "Filial")
                fils = st.multiselect("Filial", fils_op, default=[x for x in f["fils"] if x in fils_op], placeholder="Todas as filiais dos estados")
                cesta = st.toggle("Só cesta", value=f["cesta"])
                a, b = st.columns(2)
                limpar = a.form_submit_button("Limpar", width="stretch", icon=":material/filter_alt_off:")
                if b.form_submit_button("Aplicar", type="primary", width="stretch", icon=":material/check:") or limpar:
                    st.session_state.mk2_filtros = ({"ufs": [ufs[0]], "comp": [], "deps": [], "cats": [], "fils": [], "cesta": True} if limpar else
                                                    {"ufs": sel_ufs or [ufs[0]], "comp": comp, "deps": deps, "cats": cats, "fils": fils, "cesta": cesta})
                    st.session_state._fechar_mk = True
                    st.rerun()
    if st.session_state.pop("_fechar_mk", False):
        components.html("<script>const d=window.parent.document;setTimeout(()=>{d.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));"
                        "d.body.click();},150)</script>", height=0, width=0)
    versao = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    from core import concorrencia as cc
    versao = f"{versao}|{cc.versao(cc.configuracao())}|{str((meta.get('p1067') or {}).get('em'))}|{str((meta.get('p1082') or {}).get('em'))}"     # lojas ligadas e 1067 mudam a grade
    with st.spinner("Montando a grade de mercado"):
        dados, info = mc.pacote_mercado_v3(versao, tuple(f["ufs"]), tuple(sorted(f["comp"])), tuple(sorted(f["deps"])),
                                           tuple(sorted(f["cats"])), tuple(sorted(f["fils"])), bool(f["cesta"]), df, meta)
    diag = ""
    if dados:
        try:                                   # entradas da regra da PriceMetrics para o diagnóstico (botão direito)
            from core import config_time as ct, parametros as pm, profimetrics as pf, trava as tv
            tm = ct.carregar()
            diag = mc.diagnostico_v3(f"{versao}|{ct.versao(tm)}", tuple(f["ufs"]), tuple(sorted(f["comp"])), tuple(sorted(f["deps"])),
                                     tuple(sorted(f["cats"])), tuple(sorted(f["fils"])), bool(f["cesta"]), df,
                                     pf.carregar()[0], tv.carregar(), pm.carregar(), tm)
        except Exception:
            diag = ""
    vazio = "Nenhum item com pesquisa para os filtros escolhidos."
    if info.get("excesso"):
        vazio = (f"O recorte tem {ui.numero(info['linhas'])} itens (filial × produto), acima de {ui.numero(mc.LIMITE_LINHAS_V3)}. "
                 "Abra os Filtros e escolha menos estados, filiais, compradores ou categorias, ou ligue Só cesta.")
    chave = hashlib.md5(f"{versao}|{sorted((k, str(v)) for k, v in f.items())}".encode()).hexdigest()[:12]
    _MERCADO(dados=dados or None, diag=diag or None, vazio=vazio, chave=chave, tokens=_tokens(),
             fonte=theme.FONTE_URL, key="market_metrics_v2", default=None)
