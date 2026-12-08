"""Início: painel de inteligência de mercado (cara de bolsa) com atalhos para as ferramentas e os relatórios."""
from __future__ import annotations

import hashlib
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from core import auth, mercado as mc, profimetrics as pf, reports, state
from ui import theme

from ui.components import pasta_inicio as _pasta_inicio
RAIZ = Path(__file__).resolve().parent.parent
_HOME = components.declare_component("inicio_v2", path=_pasta_inicio())
DESCR = {"preco_bot": ("PriceBot", "sell", "Cole preços, aplique a régua e gere a importação"),
         "promo": ("Metrics Promo", "campaign", "Valide encartes, conflitos e o calendário de campanhas"),
         "pesquisa": ("Market Metrics", "query_stats", "Histórico de preço do mercado por filial, movimentos e quem puxa o preço"),
         "regular": ("PriceMetrics", "price_change", "Precificação regular com Optimus, aceite e importação"),
         "biblioteca": ("Relatórios", "library_books", "Relatórios de mercado publicados pela equipe")}


def _tokens() -> str:
    t = theme.tokens()
    nomes = ["canvas", "surface", "surface_solid", "field", "raised", "ink", "muted", "faint", "line", "line_strong", "primary", "primary_hover",
             "primary_soft", "up", "up_soft", "down", "amber", "amber_soft"]
    return "".join(f"--{k.replace('_', '-')}:{t[k]};" for k in nomes) + f"--shadow:{t['shadow']};" + theme.extra_componente()


def _versao() -> tuple[str, dict | None]:
    """Versão do painel sem ler a base: relatório + regras + envios da 1067 (consultas leves)."""
    from views import regular
    from core import pesquisa_1067 as p67, pdv_1082 as p82
    rel = regular._relatorio_padrao()
    if rel is None:
        return "", None
    _, pf_meta = pf.carregar()
    return f"{rel.get('id')}:{rel.get('atualizado_em')}:{pf_meta.get('atualizado_em')}:{pf_meta.get('linhas')}:{p67._lista()}:{p82._lista()}", rel


def render() -> None:
    st.html("<style>[data-testid='stMainBlockContainer']{max-width:1440px !important;padding:.75rem 1.25rem 1rem 1.25rem !important}@media (max-width:760px){[data-testid='stMainBlockContainer']{padding-top:3.4rem !important}}</style>")
    paginas = st.session_state.get("_pages", {})
    try:
        versao, rel = _versao()
    except Exception:
        versao, rel = "", None
    pronto = mc.PAINEIS.get(versao) if versao else None          # painel já calculado nesta versão: abre na hora
    painel, base = (pronto or (None, ""))
    ferramentas = [[k, DESCR[k][0], DESCR[k][1], DESCR[k][2]] for k in ("regular", "promo", "pesquisa", "preco_bot", "biblioteca") if k in paginas]
    try:
        rels = [] if "biblioteca" not in paginas else reports.visiveis(st.session_state.usuario_login, auth.eh_admin())[:6]
    except Exception:
        rels = []
    relatorios = [[r["id"], r.get("titulo") or "", str(r.get("categoria") or "")] for r in rels]
    carregando = bool(versao) and pronto is None
    chave = hashlib.md5(f"{versao}|{base}|{len(relatorios)}|{len(ferramentas)}|{carregando}".encode()).hexdigest()[:10]
    import datetime as _dt
    hora = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).hour
    ola = "Bom dia" if 5 <= hora < 12 else "Boa tarde" if 12 <= hora < 18 else "Boa noite"
    ret = _HOME(chave=chave, tokens=_tokens(), fonte=theme.FONTE_URL, painel=painel or {"estados": [], "serie": {}, "dias": []},
                carregando=carregando, ferramentas=ferramentas, relatorios=relatorios, base=base, saudacao=f"{ola}, {state.primeiro_nome()}",
                key="inicio_v2", default=None)
    if isinstance(ret, dict) and ret.get("ts") != st.session_state.get("_home_ts"):
        st.session_state._home_ts = ret.get("ts")
        if ret.get("acao") == "ir" and ret.get("pagina") in paginas:
            st.switch_page(paginas[ret["pagina"]])
        if ret.get("acao") == "relatorio" and "biblioteca" in paginas:
            st.switch_page(paginas["biblioteca"], query_params={"r": ret.get("id")})
    if carregando:
        # a tela já está aberta; os números de mercado são calculados agora e entram em seguida
        try:
            fonte = mc.base_padrao()
            if fonte:
                df, meta, rel = fonte
                regras, _ = pf.carregar()
                p = mc.painel_estados(versao, df, meta, regras)
                b = f"Base {rel.get('titulo')} de {meta.get('atualizado')}, pesquisa de {' a '.join(meta.get('periodo') or [])}."
                mc.PAINEIS.clear()
                mc.PAINEIS[versao] = (p, b)
                st.rerun()
        except Exception:
            pass
