"""Administração › Concorrência › Cronograma de pesquisa: semana de cada pesquisador, busca, ajustes, Excel, print e upload."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from core import auth, cronograma as cr

_HTML = (Path(__file__).resolve().parent.parent / "ui" / "metrics_comp" / "cronograma.html").read_text(encoding="utf-8")


def _hoje() -> dt.date:
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/Bahia")).date()
    except Exception:
        return dt.date.today()


def render(admin: bool) -> None:
    ss = st.session_state
    hoje = _hoje()
    seg = ss.get("cron_seg") or cr.segunda(hoje)
    base = cr.carregar()
    usuario = st.session_state.get("usuario_login", "")

    if base.empty:
        st.info("Nenhum cronograma enviado ainda. Envie a planilha de rotas no botão **Enviar cronograma** abaixo.")
    # ------------------------------------------------------------ filtros e semana
    c1, c2, c3, c4, c5, c6 = st.columns([3.2, 1.4, .35, 1.5, .35, .7], vertical_alignment="bottom")
    busca = c1.text_input("Buscar", placeholder="Filial, empresa ou loja concorrente, ou pesquisador", key="cron_q", label_visibility="collapsed")
    ufs_base = sorted(u for u in base["uf"].dropna().unique() if u)
    ufs = c2.multiselect("Estado", ufs_base, key="cron_uf", placeholder="Todos os estados", label_visibility="collapsed")
    if c3.button("", icon=":material/chevron_left:", key="cron_ant", help="Semana anterior"):
        ss.cron_seg = seg - dt.timedelta(days=7)
        st.rerun()
    fim = seg + dt.timedelta(days=4)
    c4.markdown(f"<div style='text-align:center;font-weight:600;padding:0 0 9px;white-space:nowrap'>{seg:%d/%m} a {fim:%d/%m} · Semana {cr.letra(seg)}</div>",
                unsafe_allow_html=True)
    if c5.button("", icon=":material/chevron_right:", key="cron_prox", help="Próxima semana"):
        ss.cron_seg = seg + dt.timedelta(days=7)
        st.rerun()
    if c6.button("Hoje", key="cron_hoje", disabled=seg == cr.segunda(hoje)):
        ss.cron_seg = cr.segunda(hoje)
        st.rerun()

    lista = cr.filtrar(cr.montar(seg, base), busca, ufs)
    dados = {"seg": seg.isoformat(), "letra": cr.letra(seg), "hoje": (hoje - seg).days if 0 <= (hoje - seg).days <= 4 else -1,
             "q": busca, "horario": cr.HORARIO, "itens": lista,
             "titulo": _titulo(lista, ufs, busca), "sem_estados": ufs_base}
    altura = min(1400, 230 + 86 * max(len(lista), 1) + 40 * len({x["filial"] for x in lista}))
    components.html(_HTML.replace("__DADOS__", json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")), height=altura, scrolling=True)

    # ------------------------------------------------------------ Excel, ajustes e upload
    e1, e2, e3 = st.columns(3)
    with e1:
        from core import limite_consumo as lc
        lc.download_button("Extrair Excel", data=cr.excel(lista, seg) if lista else b"", file_name=f"Cronograma_Pesquisa_{seg:%d-%m-%Y}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", icon=":material/download:",
                           disabled=not lista, width="stretch", help="A semana na tela (com os filtros) e a base de rotas")
    if admin and lista:
        with e2.popover("Ajustar um dia", icon=":material/edit_calendar:", width="stretch"):
            st.caption(f"Vale só para a semana de {seg:%d/%m} a {fim:%d/%m}. Para mudar a rota de vez, envie o cronograma de novo.")
            p = st.selectbox("Pesquisador", [x["pesquisador"] for x in lista], format_func=lambda s: f"{cr._sem_codigo(s)} ({s.split(' - ')[0]})", key="cron_aj_p")
            x = next(i for i in lista if i["pesquisador"] == p)
            d = st.radio("Dia", range(5), format_func=lambda i: f"{cr.DIAS[i][:3]} {seg + dt.timedelta(days=i):%d/%m}", horizontal=True, key="cron_aj_d")
            lojas = sorted({r["filialconcorrente"] for r in base.to_dict("records") if r["filial"] == x["filial"]})
            atual = x["dias"][d]["loja"]
            opcoes = lojas + [cr.FOLGA]
            nova = st.selectbox("Loja do dia", opcoes, index=opcoes.index(atual) if atual in opcoes else 0, key=f"cron_aj_l_{p}_{d}")
            b1, b2 = st.columns(2)
            if b1.button("Salvar", type="primary", width="stretch", key="cron_aj_ok"):
                cr.ajustar(cr.chave_semana(seg), p, d, nova, usuario)
                st.toast("Ajuste salvo para esta semana")
                st.rerun()
            if x["dias"][d]["ajustado"] and b2.button("Voltar à rota", width="stretch", key="cron_aj_rm"):
                cr.ajustar(cr.chave_semana(seg), p, d, "", usuario)
                st.rerun()
    if admin:
        with e3.popover("Enviar cronograma", icon=":material/upload:", width="stretch"):
            st.caption("Planilha com as colunas " + ", ".join(cr.COLUNAS) + " (UF opcional). O cronograma dos estados do arquivo é "
                       "trocado; os outros estados ficam como estão.")
            st.download_button("Baixar modelo", data=cr.modelo(), file_name="Modelo_Cronograma_Pesquisa.xlsx", icon=":material/table:",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="cron_modelo")
            arq = st.file_uploader("Arquivo", type=["xlsx", "xls", "csv"], key="cron_arq", label_visibility="collapsed")
            if arq is not None and st.button("Enviar", type="primary", key="cron_env"):
                try:
                    df = cr.ler_arquivo(arq)
                    ufs_ok = cr.importar(df, usuario)
                    st.toast(f"Cronograma atualizado: {df['pesquisador'].nunique()} pesquisadores, {df['filial'].nunique()} filiais ({', '.join(ufs_ok)}).")
                    st.rerun()
                except cr.ErroCronograma as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(f"Não foi possível gravar o cronograma: {exc}. Se for no site, confira se o bloco 26 do banco foi executado.")
    faltam = sorted(set(auth.estados_permitidos() or ["BA", "SE", "PA", "CE", "PI", "MA"]) - set(ufs_base))
    if faltam:
        st.caption("Sem cronograma: " + ", ".join(faltam) + ".")


def _titulo(lista: list[dict], ufs: list[str], busca: str) -> str:
    fils = sorted({cr.nome_filial(x["filial"]) for x in lista})
    if len(fils) == 1:
        return fils[0]
    if busca.strip():
        return busca.strip().upper()
    if ufs:
        return " e ".join(ufs)
    return "Todas as filiais"
