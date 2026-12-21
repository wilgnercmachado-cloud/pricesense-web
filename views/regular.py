"""Pricing Regular: mesa de precificação sobre a base do relatório Competitividade Pricing GMAT."""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from core import auth, db
from core import gmat_reader as gr
from core import precificacao as pr
from core import profimetrics as pf
from core import proporcoes as pp
from core import reports
from ui import components as ui
from ui import theme

from ui.components import pasta_telas as _pasta_telas
RAIZ = Path(__file__).resolve().parent.parent
# Componente bidirecional: a mesa roda no navegador e devolve ao Python só a visão que o usuário salvar.
from ui.components import componente as _componente  # noqa: E402
_MESA = _componente("mesa_precificacao", path=_pasta_telas())
TELA = "pricing_regular"
FILTROS = ["Estado", "Diretor regional", "Filial", "Departamento", "Comprador", "Categoria"]
PADRAO = {"cesta": True, "pesquisa": "Com pesquisa", **{f: [] for f in FILTROS}}   # padrão: com pesquisa e só cesta, todos os estados
LIMITE = 400_000


@st.cache_resource(show_spinner=False, max_entries=1)
def _base_publicada(caminho: str, partes: int, versao: str, leitor: str = "") -> tuple[pd.DataFrame, dict]:
    """Base do relatório. Na primeira leitura de cada HTML o resultado fica salvo pronto no Storage:
    depois de um reinício do servidor, a base volta em ~1 s e com pouca memória, sem reler o HTML (que pesa)."""
    import gc
    import pickle
    import re as _re
    pronto = f"cache_base/{_re.sub(r'[^A-Za-z0-9_.-]', '_', caminho)}_{_re.sub(r'[^0-9]', '', versao)}_{_re.sub(r'[^0-9A-Za-z]', '', leitor)}.pkl.gz"
    try:
        df, meta = pickle.loads(gzip.decompress(db.baixar_storage("relatorios", pronto, versao="fixo")))   # nome já tem a versão
        return df, meta
    except Exception:
        pass
    # com a versão, a leitura aproveita a cópia que o servidor guardou ao publicar/substituir (não baixa de volta)
    df, meta = gr.ler_de_gzip_ou_html(reports.baixar_conteudo({"arquivo_path": caminho, "partes": partes, "atualizado_em": versao}))
    gc.collect()
    try:
        gz = gzip.compress(pickle.dumps((df, meta), protocol=5), 3)
        if len(gz) < 45 * 1024 * 1024:
            db.sb().storage.from_("relatorios").upload(pronto, gz, {"content-type": "application/gzip", "upsert": "true"})
            db.guardar_storage_cache("relatorios", pronto, "fixo", gz)         # reinício do processo sem baixar de novo
            antigos = [f"cache_base/{x['name']}" for x in (db.sb().storage.from_("relatorios").list("cache_base") or [])
                       if f"cache_base/{x.get('name')}" != pronto]
            if antigos:
                db.sb().storage.from_("relatorios").remove(antigos)          # só a base atual fica guardada
        del gz
    except Exception:
        pass
    gc.collect()
    return df, meta


def _relatorio_padrao() -> dict | None:
    """Sempre o Competitividade Pricing GMAT mais recente da biblioteca."""
    todos = sorted(reports.listar(), key=lambda r: r.get("atualizado_em") or "", reverse=True)
    titulo = lambda r: (r.get("titulo") or "").lower()
    return (next((r for r in todos if "competitividade pricing gmat" in titulo(r)), None)
            or next((r for r in todos if "gmat" in titulo(r)), None))


@st.cache_resource(show_spinner=False, max_entries=1)
def _ajustada(base_id: str, em_1067: str, versao_conc: str, versao: str, _df: pd.DataFrame, _meta: dict, _pacote: dict | None,
              _cfg: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Base do HTML somada à 1067 e com a configuração da aba Concorrência (lojas desligadas e indexadas), sem mexer na
    cópia em cache do HTML. Refeita quando muda a 1067, a configuração ou a regra do vencedor (gmat_reader.VERSAO)."""
    from core import concorrencia as cc
    ext = None
    hist = _meta.get("hist")
    if _pacote:
        from core import pesquisa_1067 as p67
        ext = p67.para_indices(_pacote, _df, _meta["coletas"]["K"])
        hist = _hist_com_1067(hist, ext, _df, _meta.get("atualizado"))
    meta = dict(_meta, hist=hist)
    if _pacote:
        meta["p1067"] = {**_pacote["meta"], "na_base": int(len(ext["p"])), "fora_da_base": ext["fora_da_base"]}
    assoc = proprios = curva = None
    if hist and {"fil_conc_f", "fil_conc_k"}.issubset(hist):
        meta["pares_historico"] = (np.asarray(hist["fil_conc_f"]), np.asarray(hist["fil_conc_k"]))   # lista da aba Concorrência
        if not _cfg.empty:
            fmap = {cc.codigo(n): int(f) for n, f in zip(_df["Filial"].astype(str), _df["_f"].to_numpy())}
            assoc, proprios = cc.pares(hist, _cfg, fmap)
            if (assoc[["pa", "pb", "pc"]].to_numpy() != 0).any():
                curva = cc.curva_itens(_df)
    df = _df.assign()                                     # cópia rasa: só as colunas do vencedor e da moda são trocadas
    meta["recorte"] = gr.aplicar_vencedor(df, _meta["coletas"], ext, assoc=assoc, curva=curva)
    if proprios is not None:                              # gráfico e cenário crítico: só as lojas ligadas da filial
        hist = dict(hist, fil_conc_f=proprios["f"].to_numpy(np.int32), fil_conc_k=proprios["k"].to_numpy(np.int32))
        meta["hist"] = hist
    gr.aplicar_moda(df, hist, assoc=assoc, curva=curva)
    return df, meta


def _versao_time() -> str:
    from core import config_time as ct
    return ct.versao()


def _versao_conc() -> str:
    from core import concorrencia as cc
    return cc.versao(cc.configuracao())


def _hist_com_1067(h: dict | None, ext: dict, df: pd.DataFrame, upd) -> dict | None:
    """Histórico do gráfico de concorrência com as coletas da 1067 somadas (mesma regra: na mesma data e concorrente, vale a 1067)."""
    import datetime as _dt
    if not h or not len(ext["p"]) or "dP" not in h:
        return h
    h = dict(h)
    K = list(h["K"]) + list(ext.get("K_novos", []))
    KE = list(h.get("KE", [])) + [""] * len(ext.get("K_novos", []))
    # dia: rótulo dd/mm do histórico; datas novas entram no fim
    T = list(h["T"])
    ords = gr._ordinais(T, upd)
    pos = {int(o): n for n, o in enumerate(ords)}
    ultimo = int(ords.max()) if len(ords) else 0
    novos = sorted(int(o) for o in set(ext["dia"].tolist()) if int(o) not in pos and int(o) > ultimo)
    for o in novos:
        pos[o] = len(T); T.append(_dt.date.fromordinal(o).strftime("%d/%m"))
    t_idx = np.array([pos.get(int(o), -1) for o in ext["dia"]])
    # estado de cada coleta pela filial
    uf_f = pd.Series(df["Estado"].astype(str).to_numpy(), index=df["_f"].to_numpy()).groupby(level=0).first()
    u_pos = {u: n for n, u in enumerate(h["U"])}
    u_idx = np.array([u_pos.get(uf_f.get(int(f), ""), -1) for f in ext["f"]])
    ok = (t_idx >= 0) & (u_idx >= 0)
    nP, nK, nT = ext["p"][ok].astype(h["dP"].dtype), ext["k"][ok].astype(np.int64), t_idx[ok]
    chave = lambda p, k, t: (p.astype(np.int64) * 100000 + k) * 1000 + t
    fica = ~np.isin(chave(h["dP"], h["dK"].astype(np.int64), h["dT"].astype(np.int64)), chave(nP, nK, nT))
    junta = lambda velho, novo: np.concatenate([np.asarray(velho)[fica], novo.astype(np.asarray(velho).dtype)])
    h.update({"dP": junta(h["dP"], nP), "dU": junta(h["dU"], u_idx[ok]), "dK": junta(h["dK"], nK), "dT": junta(h["dT"], nT),
              "dV": junta(h["dV"], ext["v"][ok]), "dA": junta(h["dA"], ext["a"][ok])})
    if "dTp" in h:
        h["dTp"] = np.concatenate([np.asarray(h["dTp"])[fica], ext["t"][ok].astype(np.asarray(h["dTp"]).dtype)])
    pares = set(zip(np.asarray(h["fil_conc_f"]).tolist(), np.asarray(h["fil_conc_k"]).tolist()))
    pares |= set(zip(ext["f"].tolist(), ext["k"].tolist()))
    pf_, pk_ = zip(*sorted(pares)) if pares else ((), ())
    h.update({"fil_conc_f": np.asarray(pf_, dtype=np.int32), "fil_conc_k": np.asarray(pk_, dtype=np.int32), "K": K, "KE": KE, "T": T})
    return h


def base_atual() -> tuple[pd.DataFrame, dict, dict] | None:
    """Base do Competitividade Pricing GMAT + a 1067 enviada para este mesmo HTML (se houver). Sem interface."""
    from core import pesquisa_1067 as p67
    rel = _relatorio_padrao()
    if rel is None:
        return None
    df, meta = _base_publicada(rel["arquivo_path"], int(rel.get("partes") or 1), str(rel.get("atualizado_em")), gr.VERSAO)
    base_id = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    pacote = p67.carregar(base_id)
    from core import concorrencia as cc, pdv_1082 as p82
    pdv = p82.carregar(base_id)                           # preço, custo, tipo e data fim do PDV atualizados (1082)
    em82 = str(pdv["meta"]["em"]) if pdv else ""
    if pdv:
        df, trocadas = _com_1082(base_id, em82, df, pdv)
    cfg = cc.configuracao()
    if meta.get("coletas") and (pacote or pdv or not cfg.empty):
        df, meta = _ajustada(base_id, str(pacote["meta"]["em"]) if pacote else "", cc.versao(cfg), f"{gr.VERSAO}|{em82}", df, meta, pacote, cfg)
    elif meta.get("hist"):
        h = meta["hist"]
        meta = dict(meta, pares_historico=(np.asarray(h.get("fil_conc_f", [])), np.asarray(h.get("fil_conc_k", []))))
    if pdv:
        meta = dict(meta, p1082={**pdv["meta"], "na_base": trocadas})
    return df, meta, rel


def _dia_1082(meta: dict) -> str:
    """dd/mm (horário da Bahia) do último envio da 1082: o PDV dela entra como mais um dia no histórico da mesa."""
    em = (meta.get("p1082") or {}).get("em")
    if not em:
        return ""
    try:
        return (pd.Timestamp(em).tz_convert("America/Bahia") if pd.Timestamp(em).tzinfo else pd.Timestamp(em)).strftime("%d/%m")
    except Exception:
        return ""


@st.cache_resource(show_spinner=False, max_entries=1)
def _com_1082(base_id: str, em_1082: str, _df: pd.DataFrame, _pacote: dict) -> tuple[pd.DataFrame, int]:
    """Base do HTML com o PDV da 1082 nas lojas enviadas (cópia; o HTML em cache não muda)."""
    from core import pdv_1082 as p82
    return p82.aplicar(_df, _pacote, gr._BLOQUEIO)


@st.cache_data(ttl=900, show_spinner=False)
def estados_atuacao() -> list[str]:
    """Siglas dos estados em que atuamos: os mesmos da base da PriceMetrics."""
    try:
        fonte = base_atual()
        if fonte:
            return sorted({str(e).split(" - ")[0].strip() for e in fonte[0]["Estado"].astype(str).unique() if str(e).strip()})
    except Exception:
        pass
    return []


TITULO_GMAT = "Competitividade Pricing GMAT"


def _escolher_gmat(rel: dict | None, chave: str) -> None:
    """Aplicativo para PC: escolher o HTML do Competitividade Pricing GMAT que está no computador.
    O arquivo é guardado na pasta local do PriceSense e passa a ser a base da mesa (substitui o anterior)."""
    if rel:
        quando = str(rel.get("atualizado_em") or "")[:16].replace("T", " ")
        st.caption(f"Em uso: **{ui.esc(rel.get('descricao') or rel.get('titulo') or '')}**, carregado em {quando} (UTC).")
    arq = st.file_uploader("HTML do Competitividade Pricing GMAT", type=["html", "htm"], key=f"reg_gmat_{chave}",
                           help="Escolha o arquivo Pricing_GMAT3 baixado no seu computador.")
    if arq and st.button("Usar este HTML" if rel is None else "Trocar a base por este HTML", type="primary",
                         icon=":material/upload_file:", width="stretch", key=f"reg_gmat_ok_{chave}"):
        try:
            with st.spinner("Guardando o HTML no computador"):
                conteudo = arq.getvalue()
                meta = {"titulo": TITULO_GMAT, "descricao": arq.name, "categoria": "PRICE"}
                if rel is None:
                    reports.publicar(meta, conteudo, st.session_state.get("usuario_login", ""), st.session_state.get("usuario_logado", ""))
                else:
                    reports.atualizar(rel, meta, conteudo)
            reports.limpar_cache()
            st.rerun()
        except Exception as exc:
            st.error(f"Não foi possível usar o arquivo: {exc}", icon=":material/error:")


def _fonte() -> tuple[pd.DataFrame, dict, dict] | None:
    rel = _relatorio_padrao()
    if rel is None and db.modo_local():
        ui.cabecalho("PriceMetrics", "Escolha o HTML do Competitividade Pricing GMAT que está no seu computador.")
        with st.container(border=True):
            _escolher_gmat(None, "inicio")
        return None
    if rel is None:
        ui.vazio("Base não encontrada", "Publique o relatório Competitividade Pricing GMAT na biblioteca de relatórios. "
                                        "A mesa usa sempre a versão mais recente dele.")
        return None
    try:
        with st.spinner("Lendo a base do Competitividade Pricing GMAT (alguns segundos na primeira vez)"):
            return base_atual()
    except gr.ErroLeitura as exc:
        st.error(str(exc), icon=":material/error:")
    except Exception as exc:
        st.error(f"Não foi possível ler o relatório: {exc}", icon=":material/error:")
    if db.modo_local():                    # no PC: dá para trocar o HTML na hora
        with st.container(border=True):
            _escolher_gmat(rel, "erro")
    return None


def _filtros_resumo() -> tuple[int, str]:
    """Quantos filtros estão ativos e o resumo em texto (para o botão e o topo da gaveta)."""
    ss = st.session_state
    for k, v in PADRAO.items():
        ss.setdefault(f"rf_{k}", list(v) if isinstance(v, list) else v)
    # "Com pesquisa" e "Só cesta" vêm ligados ao abrir e contam como filtros ativos
    ativos = sum(bool(ss[f"rf_{c}"]) for c in FILTROS) + 1 + bool(ss.rf_cesta)
    resumo = ", ".join([ss.rf_pesquisa] + (["só cesta"] if ss.rf_cesta else []) + [f"{c.lower()} ({len(ss[f'rf_{c}'])})" for c in FILTROS if ss[f"rf_{c}"]])
    return ativos, resumo


def _filtros(df: pd.DataFrame) -> dict:
    """Filtros da análise (aba da gaveta Filtros e ajustes), aplicados na hora a cada clique."""
    ss = st.session_state
    _filtros_resumo()
    if True:                                # corpo da aba "Filtros" da gaveta única (Filtros e ajustes)
        st.segmented_control("Itens", ["Com pesquisa", "Sem pesquisa"], key="rf_pesquisa", required=True, width="stretch",
                             help="Sem pesquisa: o varejo vai para a margem objetiva e o atacado sai do objetivo com a base de redução.")
        for col in FILTROS:
            opcoes = sorted(str(v) for v in pd.unique(df[col]) if pd.notna(v) and str(v).strip())
            ss[f"rf_{col}"] = [v for v in ss[f"rf_{col}"] if v in opcoes]
            st.multiselect(col, opcoes, key=f"rf_{col}", placeholder="Todos")
        st.toggle("Só cesta", key="rf_cesta")
        if st.button("Limpar filtros", width="stretch", key="rf_limpar"):
            for k, v in PADRAO.items():
                ss[f"rf_{k}"] = list(v) if isinstance(v, list) else v
            st.rerun()
    return {k: (list(ss[f"rf_{k}"]) if isinstance(PADRAO[k], list) else ss[f"rf_{k}"]) for k in PADRAO}


def _pesquisa_1067(rel: dict, meta: dict) -> None:
    """Upload da 1067: a pesquisa mais recente somada ao HTML (que chega em D+1)."""
    from core import pesquisa_1067 as p67
    base_id = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    atual = meta.get("p1067")
    eu = st.session_state.get("usuario_login", "")
    with st.container():
        st.caption("O HTML chega no dia seguinte à pesquisa. Cada usuário envia a sua 1067: todas são somadas ao histórico deste HTML, "
                   "e na mesma filial + produto + concorrente + data vale a coleta mais recente enviada. Com HTML novo, os envios são descartados.")
        if atual:
            st.caption(f"Na base agora: {ui.numero(atual['na_base'])} coletas de {', '.join(d[:5] for d in atual['dias'])}, "
                       f"{atual['filiais']} filiais e {atual['concorrentes']} concorrentes"
                       + (f"; {ui.numero(atual['fora_da_base'])} coletas de filiais ou produtos fora do HTML ficaram de fora." if atual.get("fora_da_base") else "."))
            for e in atual.get("envios", []):
                st.caption(f"• {e['usuario']}: {ui.numero(e['linhas'])} coletas de {', '.join(d[:5] for d in e['dias'])}, "
                           f"{e['filiais']} filiais, em {str(e['em'])[:16].replace('T', ' ')}")
        st.caption("Colunas obrigatórias: " + ", ".join(p67.OBRIGATORIAS.values()) + ". Aceita CSV, XLSX ou ZIP.")
        arqs = st.file_uploader("1067", type=["csv", "txt", "xlsx", "xls", "zip"], accept_multiple_files=True, key="reg_1067", label_visibility="collapsed")
        c1, c2 = st.columns(2)
        from core import limite_consumo as lc
        if lc.bloqueado():
            st.info(lc.aviso(), icon=":material/lock:")
            if c1.button("Enviar para aprovação", type="primary", width="stretch", icon=":material/pending:", disabled=not arqs, key="reg_1067_ap"):
                _fila_envio("p1067", arqs, base_id, lambda a: p67.ler(a), lambda l: {"coletas": len(l["tab"]) if hasattr(l.get("tab"), "__len__") else 0})
        elif c1.button("Somar à base", type="primary", width="stretch", icon=":material/add_chart:", disabled=not arqs, key="reg_1067_ok"):
            try:
                with st.spinner("Lendo a 1067 e somando à base"):
                    lido = p67.ler(arqs)
                    m = p67.salvar(lido, base_id, eu)
                st.toast(f"1067 somada: {ui.numero(m['linhas'])} coletas de {', '.join(d[:5] for d in m['dias'])}.", icon=":material/check_circle:")
                st.rerun()
            except p67.Erro1067 as exc:
                st.error(str(exc), icon=":material/error:")
            except Exception as exc:
                st.error(f"Não foi possível gravar a 1067: {exc}", icon=":material/error:")
        meu = any(e.get("usuario") == eu for e in (atual or {}).get("envios", []))
        if meu and c2.button("Remover a minha 1067", width="stretch", icon=":material/delete:", key="reg_1067_rm"):
            p67.remover(eu); st.rerun()


def _pdv_1082(rel: dict, meta: dict, df: pd.DataFrame | None) -> None:
    """Upload da 1082: preço de PDV atualizado. Nas lojas enviadas substitui preço, custo, tipo de preço e data fim do HTML."""
    from core import pdv_1082 as p82
    base_id = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    atual = meta.get("p1082")
    eu = st.session_state.get("usuario_login", "")
    with st.container():
        st.caption("Nas filiais e produtos enviados, a 1082 substitui o preço de varejo e de atacado, o custo, o tipo de preço do PDV "
                   "e a data fim que vieram no HTML. Cada usuário envia a sua; na mesma filial + produto vale o envio mais recente. "
                   "Com HTML novo, os envios são descartados.")
        if atual:
            st.caption(f"Na base agora: {ui.numero(atual['na_base'])} itens com o PDV da 1082, de {atual['filiais']} filiais.")
            for e in atual.get("envios", []):
                st.caption(f"• {e['usuario']}: {ui.numero(e['linhas'])} itens de {e['filiais']} filiais, em {str(e['em'])[:16].replace('T', ' ')}")
        st.caption("Colunas obrigatórias: " + ", ".join(p82.OBRIGATORIAS.values()) + ". Aceita CSV, XLSX ou ZIP (também ZIP dentro de ZIP).")
        arqs = st.file_uploader("1082", type=["csv", "txt", "xlsx", "xls", "zip"], accept_multiple_files=True, key="reg_1082", label_visibility="collapsed")
        c1, c2 = st.columns(2)
        from core import limite_consumo as lc
        if lc.bloqueado():
            st.info(lc.aviso(), icon=":material/lock:")
            if c1.button("Enviar para aprovação", type="primary", width="stretch", icon=":material/pending:", disabled=not arqs, key="reg_1082_ap"):
                _fila_envio("p1082", arqs, base_id, lambda a: p82.ler(a, p82.pares_da_base(df) if df is not None else None), lambda l: {})
        elif c1.button("Atualizar o PDV", type="primary", width="stretch", icon=":material/price_change:", disabled=not arqs, key="reg_1082_ok"):
            try:
                with st.spinner("Lendo a 1082 e atualizando o PDV"):
                    lido = p82.ler(arqs, p82.pares_da_base(df) if df is not None else None)
                    m = p82.salvar(lido, base_id, eu)
                st.toast(f"PDV atualizado: {ui.numero(m['linhas'])} itens de {m['filiais']} filiais.", icon=":material/check_circle:")
                st.rerun()
            except p82.Erro1082 as exc:
                st.error(str(exc), icon=":material/error:")
            except Exception as exc:
                st.error(f"Não foi possível gravar a 1082: {exc}", icon=":material/error:")
        meu = any(e.get("usuario") == eu for e in (atual or {}).get("envios", []))
        if meu and c2.button("Remover a minha 1082", width="stretch", icon=":material/delete:", key="reg_1082_rm"):
            p82.remover(eu); st.rerun()


def _fila_envio(tipo: str, arqs, base_id: str, ler, resumir) -> None:
    """Trava de consumo ligada: confere os arquivos e manda para a aprovação do administrador, em vez de gravar direto."""
    from core import aprovacoes as ap
    try:
        with st.spinner("Conferindo os arquivos"):
            lido = ler(arqs)
            for a in arqs:
                a.seek(0)
            pacote = ap.empacotar([(getattr(a, "name", "arquivo"), a.getvalue()) for a in arqs], {"base": base_id})
            resumo = {"arquivos": len(arqs), **(resumir(lido) or {})}
            ap.enviar(tipo, st.session_state.get("usuario_login", ""), ", ".join(getattr(a, "name", "") for a in arqs)[:180], pacote, resumo)
        st.toast("Enviado para aprovação do administrador. Só entra na base depois de aprovado.", icon=":material/pending:")
    except Exception as exc:
        st.error(f"Não foi possível enviar para aprovação: {exc}", icon=":material/error:")


def _pedir_aprovacao(tipo: str, arquivo, validar) -> None:
    """Usuário sem perfil de administrador: confere o arquivo e manda para a fila de aprovação."""
    from core import aprovacoes as ap
    try:
        with st.spinner("Conferindo o arquivo"):
            resumo = validar(arquivo)
            arquivo.seek(0)
            ap.enviar(tipo, st.session_state.get("usuario_login", ""), getattr(arquivo, "name", tipo), arquivo.getvalue(), resumo)
        st.toast("Enviado para aprovação do administrador. Só entra na base depois de aprovado.", icon=":material/pending:")
    except (pf.ErroProfimetrics, pp.ErroProporcao) as exc:
        st.error(str(exc), icon=":material/error:")
    except Exception as exc:
        st.error(f"Não foi possível enviar para aprovação: {exc}. Confira a tabela aprovacoes_upload (supabase/migrations.sql).", icon=":material/error:")


def _meus_pedidos(tipo: str) -> None:
    from core import aprovacoes as ap
    for p in [x for x in ap.meus(st.session_state.get("usuario_login", "")) if x.get("tipo") == tipo][:2]:
        rot = {"pendente": "aguardando aprovação", "aprovado": "aprovado", "recusado": "recusado"}.get(p.get("status"), p.get("status"))
        quando = f" de {str(p.get('criado_em'))[:16].replace('T', ' ')}" if p.get("criado_em") else ""
        st.caption(f"Seu envio {p.get('nome_arquivo')}{quando}: {rot}.")


def _data_base(rel: dict, meta: dict) -> str:
    """Data e hora da base em uso: o HTML publicado e, se houver, a última 1067 somada."""
    txt = ui.data_hora(rel.get("atualizado_em")) or str(meta.get("atualizado") or "")
    p1067 = meta.get("p1067")
    if p1067:
        txt += f" + 1067 de {ui.data_hora(p1067.get('em'))[:10]}"
    p1082 = meta.get("p1082")
    if p1082:
        txt += f" + 1082 de {ui.data_hora(p1082.get('em'))[:10]}"
    return txt


def _uploads(rel: dict, meta_base: dict, df_base: pd.DataFrame | None = None, so_target: bool = False, sem_1067: bool = False) -> None:
    """Um único botão de upload: pesquisa 1067, regras de margem (Profimetrics), base PROP%, trava mínima e preço target.
    Na visão do Comercial, só o preço target."""
    if True:                                # corpo da aba "Uploads" da gaveta única (Filtros e ajustes)
        if so_target:
            _target(df_base)
            return
        abas = ["Pesquisa 1067", "Regras de margem", "Proporções", "Trava mínima (acordo)", "Preço target"]
        if sem_1067:                        # Administração: a 1067 fica na mesa
            abas = abas[1:]
        if db.modo_local():
            abas = ["Base GMAT (HTML)"] + abas
        aba = st.segmented_control("Upload", abas, default=abas[0],
                                   required=True, key="reg_up_aba", label_visibility="collapsed", width="stretch")
        if aba == "Base GMAT (HTML)":
            _escolher_gmat(rel, "troca")
        elif aba == "Preço target":
            _target(df_base)
        elif aba == "Pesquisa 1067":
            _pesquisa_1067(rel, meta_base)
        elif aba == "Trava mínima (acordo)":
            _trava()
        else:
            _profimetrics(aba)


AO_VIVO_LIGADO = False      # desligado em 25/11/2026 a pedido do time (gastava a cota do Supabase); True volta o botão


def _controle_ao_vivo(modo: str, df: pd.DataFrame, rel: dict) -> dict:
    """Botão "Ao vivo": o analista inicia/encerra a precificação online dos estados; quem assiste vê os preços chegando.
    Comercial assiste sempre aos seus estados; analistas escolhem assistir."""
    base = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    if not AO_VIVO_LIGADO or db.modo_local():   # ao vivo desligado (consumo do banco); no PC não existe
        return {"base": base, "transmitir": None, "assistir": False, "ufs_vivos": [], "chave": "N"}
    from core import ao_vivo as av
    ss = st.session_state
    usuario = ss.get("usuario_login", "")
    ufs = sorted({auth.sigla_estado(e) for e in df["Estado"].astype(str).unique() if str(e).strip()})
    vig = av.vigentes(base)
    ao_vivo = {uf: s for uf, s in vig.items() if s.get("ativo")}
    minha = av.minha_ativa(base, usuario) if modo == "pricing" else None
    outros = {uf: s for uf, s in ao_vivo.items() if s.get("analista") != usuario and uf in ufs}
    n_live = len({s["id"] for s in ao_vivo.values() if any(u in ufs for u in av.estados_de(s))})
    rotulo = "AO VIVO" if minha else (f"{n_live} ao vivo" if n_live else "")
    with st.popover(rotulo, icon=":material/sensors:", help="Precificação online (ao vivo)"):
        ui.gaveta_topo("Precificação online", "transmitindo" if minha else ("ao vivo agora" if n_live else "ninguém ao vivo"))
        if modo == "pricing":
            if minha:
                st.markdown(f"**Você está transmitindo** {', '.join(av.estados_de(minha))}.")
                st.caption("Cada ajuste de novo varejo, atacado, aceite ou Optimus chega em segundos para o Comercial e para quem estiver assistindo. "
                           "Ao encerrar, os seus preços finais ficam congelados na visão comercial até chegar uma base nova.")
                if st.button("Encerrar precificação online", type="primary", width="stretch", icon=":material/stop_circle:", key="av_fim"):
                    av.encerrar(minha["id"]); ss.pop("av_assistir", None); st.rerun()
            else:
                livres = [u for u in ufs if u not in outros]
                escolha = st.multiselect("Estados", livres, default=[], key="av_ufs", placeholder="Escolha os estados que vai precificar")
                if outros:
                    st.caption("Já ao vivo: " + "; ".join(f"{uf} com {s.get('analista_nome') or s.get('analista')}" for uf, s in sorted(outros.items())))
                if st.button("Iniciar precificação online", type="primary", width="stretch", icon=":material/sensors:", key="av_ini", disabled=not escolha):
                    try:
                        av.iniciar(base, usuario, ss.get("usuario_logado") or usuario, escolha)
                        ss.pop("av_assistir", None); st.rerun()
                    except Exception as exc:
                        st.error(str(exc), icon=":material/error:")
                if outros:
                    st.toggle("Assistir à precificação ao vivo dos colegas", key="av_assistir",
                              help="A mesa passa a mostrar os preços do colega, chegando ao vivo (só leitura). Desligue para voltar à sua precificação.")
        else:
            if vig:
                for uf, s in sorted(vig.items()):
                    if uf in ufs:
                        st.caption(f"{uf}: {'AO VIVO com' if s.get('ativo') else 'encerrada por'} {s.get('analista_nome') or s.get('analista')}"
                                   + ("" if s.get("ativo") else " (preços congelados até a próxima base)"))
            else:
                st.caption("Nenhuma precificação online nos seus estados hoje. Assim que um analista iniciar, os preços dele aparecem aqui ao vivo.")
    transmitir = {"id": minha["id"], "estados": av.estados_de(minha)} if minha else None
    assistir = modo == "comercial" or (modo == "pricing" and not minha and bool(ss.get("av_assistir")) and bool(outros))
    # assistindo com alguém ao vivo: a mesa mostra só os estados que estão sendo transmitidos (o Comercial entra direto neles)
    ufs_vivos = sorted(uf for uf, s_ in ao_vivo.items() if uf in ufs and s_.get("analista") != usuario) if assistir else []
    return {"base": base, "transmitir": transmitir, "assistir": assistir, "ufs_vivos": ufs_vivos,
            "chave": ("T" + transmitir["id"][:8]) if transmitir else ("A" if assistir else "N")}


_RELE_HTML = r"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0">
<script>
/* relé da precificação online: leva o retrato da mesa do analista para o Python e entrega as sessões ao vivo para a mesa de quem assiste */
const enviar = (type, extra) => window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type }, extra || {}), '*');
enviar('streamlit:componentReady', { apiVersion: 1 }); enviar('streamlit:setFrameHeight', { height: 0 });
let ultimo = 0;
setInterval(() => { try { const o = window.parent.__psLiveOut;
  if (o && o.versao > ultimo) { ultimo = o.versao; enviar('streamlit:setComponentValue', { value: { id: o.id, versao: o.versao, b64: o.b64 }, dataType: 'json' }); } } catch (e) {} }, 1000);
window.addEventListener('message', e => { const d = e.data; if (!d || d.type !== 'streamlit:render') return;
  const ss = (d.args || {}).sessoes || []; if (!ss.length) return;
  try { const P = window.parent; P.__psLive = P.__psLive || {}; ss.forEach(s => { P.__psLive[s.id] = s; }); P.dispatchEvent(new P.CustomEvent('ps-live')); } catch (e) {} });
</script></body></html>"""


def _rele():
    import tempfile
    from pathlib import Path as _P
    pasta = _P(tempfile.gettempdir()) / "pricesense_rele"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / "index.html"
    if not arq.exists() or arq.read_text(encoding="utf-8") != _RELE_HTML:
        arq.write_text(_RELE_HTML, encoding="utf-8")
    return components.declare_component("ao_vivo_rele", path=str(pasta))


try:
    _RELE = _rele()
except Exception:
    _RELE = None


@st.fragment(run_every="20s")
def _rele_ao_vivo(base: str, transmitir: dict | None, assistir: bool, usuario: str) -> None:
    """A cada 20 s (era 3 s; o intervalo curto gastava a cota de tráfego do Supabase): grava o que o analista transmite e entrega aos espectadores as versões novas (só o que mudou)."""
    if _RELE is None or not (transmitir or assistir):
        return
    from core import trafego
    if trafego.economia():                 # passou do limite de tráfego do dia: ao vivo pausa até a meia-noite
        st.caption(":material/pause_circle: Ao vivo pausado até amanhã para não estourar a cota do banco de dados. "
                   "Os preços na tela podem estar desatualizados.")
        return
    from core import ao_vivo as av
    ss = st.session_state
    novas = []
    if assistir:
        enviados = ss.setdefault("av_enviados", {})
        permitidos = auth.estados_permitidos()
        for uf, s in av.vigentes(base).items():
            if permitidos is not None and uf not in permitidos:
                continue
            if s.get("analista") == usuario and s.get("ativo"):
                continue
            chave = f"{s['id']}:{s.get('versao')}:{s.get('ativo')}"
            if enviados.get(s["id"]) != chave and int(s.get("versao") or 0) > 0:
                enviados[s["id"]] = chave
                novas.append({"id": s["id"], "analista": s.get("analista_nome") or s.get("analista"), "estados": av.estados_de(s),
                              "ativo": bool(s.get("ativo")), "versao": int(s.get("versao") or 0), "atualizado_em": s.get("atualizado_em"),
                              "b64": av.dados(s["id"])})
    valor = _RELE(sessoes=novas, key="av_rele", default=None)
    if transmitir and isinstance(valor, dict) and valor.get("id") == transmitir["id"] and valor.get("versao") != ss.get("_av_versao"):
        ss._av_versao = valor.get("versao")
        try:
            av.publicar(transmitir["id"], usuario, int(valor["versao"]), valor.get("b64") or "")
        except Exception:
            pass


def _modo_visao() -> str:
    """Setor PRICE: visão de Pricing. Demais setores (ou vazio): visão do Comercial. Administrador escolhe entre as duas."""
    if auth.eh_admin():
        ss = st.session_state
        ss.setdefault("reg_modo_sel", "Pricing")
        st.segmented_control("Visão", ["Pricing", "Comercial"], key="reg_modo_sel", required=True, label_visibility="collapsed")
        return "pricing" if ss.reg_modo_sel == "Pricing" else "comercial"
    setor = str(st.session_state.get("usuario_setor") or "").strip().upper()
    return "pricing" if setor.startswith("PRICE") or setor == "PRICING" else "comercial"


def _formacao(df: pd.DataFrame) -> str:
    """Regra de Negócio: uma regra para toda a equipe, por estado ou filial (a filial tem prioridade).
    Formato de acompanhamento (Mercado − 0,01 ou Curva de venda com o % de cada curva) e delta seguro.
    Administrador grava direto; os demais enviam para aprovação."""
    from core import parametros as pm
    ss = st.session_state
    usuario = ss.get("usuario_login", "")
    params = pm.carregar()
    admin = auth.eh_admin()
    with st.container(key="reg_regra"):
        if True:                            # corpo da aba "Regra" da gaveta única (Filtros e ajustes)
            st.caption("Escolha o estado (e, se quiser, filiais dele). A regra da filial tem prioridade sobre a do estado. "
                       "Sem regra cadastrada, vale Mercado − 0,01." + ("" if admin else " Sua mudança vai para aprovação do administrador."))
            ufs = sorted({str(e).split(" - ")[0].strip() for e in df["Estado"].astype(str).unique() if str(e).strip()})
            c1, c2 = st.columns([1, 2])
            uf = c1.selectbox("Estado", ufs, key="reg_par_uf")
            fils = sorted({str(x) for x in df.loc[df["Estado"].astype(str).str.startswith(str(uf) + " "), "Filial"].astype(str).unique()},
                          key=lambda x: int(x.split(" - ")[0]) if x.split(" - ")[0].isdigit() else 0)
            escolhidas = c2.multiselect("Filiais", fils, key="reg_par_fil", placeholder="Todas as filiais do estado")
            cods = [x.split(" - ")[0].strip() for x in escolhidas]
            atual = params[(params["estado"] == uf) & (params["filial"].astype(str) == (cods[0] if len(cods) == 1 else ""))]
            base = atual.iloc[0].to_dict() if len(atual) else {**pm.PADRAO, "formato": "mercado"}
            sufixo = f"{uf}_{'-'.join(cods)}"
            opcoes = list(pm.FORMATOS)
            formato = st.segmented_control("Acompanhamento", opcoes, format_func=pm.FORMATOS.get, required=True, width="stretch",
                                           default=base.get("formato") if base.get("formato") in opcoes else "mercado", key=f"reg_par_fmt_{sufixo}",
                                           help="Mercado − 0,01: o novo preço fica 1 centavo abaixo do concorrente. Curva de venda: o novo preço "
                                                "fica no % da curva (A, B ou C) do item na filial em relação ao concorrente (é o IP novo da curva).")
            if formato == "curva":
                a1, a2, a3 = st.columns(3)
                va = a1.number_input("Curva A (%)", 50.0, 150.0, float(base["curva_a"]), 0.1, key=f"reg_par_a_{sufixo}", format="%.1f")
                vb = a2.number_input("Curva B (%)", 50.0, 150.0, float(base["curva_b"]), 0.1, key=f"reg_par_b_{sufixo}", format="%.1f")
                vc = a3.number_input("Curva C (%)", 50.0, 150.0, float(base["curva_c"]), 0.1, key=f"reg_par_c_{sufixo}", format="%.1f")
                st.caption(f"IP novo: A {va:g}%, B {vb:g}%, C {vc:g}% do preço do concorrente.")
            else:
                va, vb, vc = float(base["curva_a"]), float(base["curva_b"]), float(base["curva_c"])
            st.markdown("**Delta seguro** <span style='color:var(--ps-muted);font-size:.8rem'>distância máxima entre a pesquisa e a moda; "
                        "passou disso, o novo preço sai da moda</span>", unsafe_allow_html=True)
            ajuda = ("Subindo: a pesquisa está acima da moda (seguir a pesquisa sobe o preço). "
                     "Descendo: a pesquisa está abaixo da moda (seguir a pesquisa desce o preço).")
            st.caption("Pesquisa acima do custo")
            d1, d2 = st.columns(2)
            da = d1.number_input("Subindo (+%)", 1.0, 100.0, float(base["delta_acima"]), 0.5, key=f"reg_par_da_{sufixo}", help=ajuda)
            dad = d2.number_input("Descendo (−%)", 1.0, 100.0, float(base.get("delta_acima_desce") if base.get("delta_acima_desce") == base.get("delta_acima_desce") and base.get("delta_acima_desce") is not None else base["delta_acima"]),
                                  0.5, key=f"reg_par_dad_{sufixo}", help=ajuda)
            st.caption("Pesquisa abaixo do custo (seguir a pesquisa levaria o preço para baixo do custo)")
            d3, d4 = st.columns(2)
            db_ = d3.number_input("Subindo (+%)", 1.0, 100.0, float(base["delta_abaixo"]), 0.5, key=f"reg_par_db_{sufixo}", help=ajuda)
            dbd = d4.number_input("Descendo (−%)", 1.0, 100.0, float(base.get("delta_abaixo_desce") if base.get("delta_abaixo_desce") == base.get("delta_abaixo_desce") and base.get("delta_abaixo_desce") is not None else base["delta_abaixo"]),
                                  0.5, key=f"reg_par_dbd_{sufixo}", help=ajuda)
            valores = {"formato": formato, "curva_a": va, "curva_b": vb, "curva_c": vc, "delta_acima": da, "delta_abaixo": db_,
                       "delta_acima_desce": dad, "delta_abaixo_desce": dbd}
            alvo = f"{len(cods)} filial(is) de {uf}" if cods else f"todo o estado {uf}"
            if st.button(f"Aplicar para {alvo}" if admin else f"Enviar para aprovação ({alvo})", type="primary", width="stretch",
                         icon=":material/check:" if admin else ":material/send:", key="reg_par_ok"):
                try:
                    if admin:
                        pm.salvar(usuario, uf, cods, valores, usuario)
                        st.toast(f"Regra de Negócio aplicada para {alvo}.", icon=":material/rule:")
                        st.rerun()
                    else:
                        pm.pedir(usuario, uf, cods, valores)
                        st.toast("Pedido enviado. A regra entra na mesa depois da aprovação do administrador.", icon=":material/pending:")
                except Exception as exc:
                    st.error(f"Não foi possível gravar: {exc}.", icon=":material/error:")
            if not admin:
                _meus_pedidos("parametros")
            if len(params):
                st.markdown("**Regras em uso**")
                for _, r in params.sort_values(["estado", "filial"]).iterrows():
                    q1, q2 = st.columns([5, 1], vertical_alignment="center")
                    fmt = (f"Curva A {r['curva_a']:g}%, B {r['curva_b']:g}%, C {r['curva_c']:g}%" if str(r.get("formato")) == "curva"
                           else "Mercado − 0,01")
                    q1.caption(f"{r['estado']} {('filial ' + str(r['filial'])) if str(r['filial']) else '(estado inteiro)'}: {fmt}; "
                               f"delta acima do custo +{r['delta_acima']:g}% / −{r['delta_acima_desce']:g}%, "
                               f"abaixo do custo +{r['delta_abaixo']:g}% / −{r['delta_abaixo_desce']:g}%")
                    if admin and q2.button("", icon=":material/delete:", key=f"reg_par_rm_{r['estado']}_{r['filial']}", help="Remover"):
                        pm.remover(usuario, r["estado"], str(r["filial"])); st.rerun()
            else:
                st.caption("Nenhuma regra cadastrada: Mercado − 0,01 e delta de +25% / −25% (acima do custo) e +15% / −15% (abaixo do custo).")
    return "curva"          # o % só existe nas linhas com regra de Curva de venda; nas demais vale Mercado − 0,01


@st.dialog("Universo PP · Primeiro Preço", width="large")
def _dialogo_pp(df: pd.DataFrame) -> None:
    _pp_conteudo(df)


def _pp_conteudo(df: pd.DataFrame) -> None:
    """Configuração do Universo PP por estado ou filial: categorias ligadas e o Low Price de cada grupo
    (categoria + linha + unidade de medida). Administrador grava direto; os demais enviam para aprovação."""
    from core import universo_pp as up
    usuario = st.session_state.get("usuario_login", "")
    admin = auth.eh_admin()
    st.caption("Nas categorias ligadas, o **Low Price** de cada grupo (categoria + linha + unidade) fica **0,01 abaixo do menor preço "
               "de mercado do grupo** em cada filial; os demais produtos do grupo vão para a **moda da filial**. "
               "A configuração da filial tem prioridade sobre a do estado." + ("" if admin else " Só passa a valer depois da aprovação do administrador."))
    ufs = sorted({str(e).split(" - ")[0].strip() for e in df["Estado"].astype(str).unique() if str(e).strip()})
    c1, c2 = st.columns([1, 2])
    uf = c1.selectbox("Estado", ufs, key="pp_uf")
    base_uf = df[df["Estado"].astype(str).str.startswith(uf + " ")]
    fils = sorted({str(x) for x in base_uf["Filial"].astype(str).unique()}, key=lambda x: int(x.split(" - ")[0]) if x.split(" - ")[0].isdigit() else 0)
    escolhidas = c2.multiselect("Filiais", fils, key="pp_fil", placeholder="Todas as filiais do estado")
    cods = [x.split(" - ")[0].strip() for x in escolhidas]
    cfg_tab = up.configuracoes()
    atual = cfg_tab[(cfg_tab["estado"] == uf) & (cfg_tab["filial"].astype(str) == (cods[0] if len(cods) == 1 else ""))]
    cfg = dict(atual.iloc[0]["config"]) if len(atual) else {"categorias": [], "low": {}}
    at = up.atributos(base_uf, up.ids_da_base(df))
    cats = sorted(at["Categoria"].str.upper().unique())
    ativas = st.multiselect("Categorias com o Universo PP ligado", cats, default=[c for c in cfg.get("categorias", []) if c in cats],
                            key=f"pp_cats_{uf}_{'-'.join(cods)}", placeholder="Escolha as categorias (ex.: as da cesta de alto giro)")
    low, novas_linhas, sem_dado = {}, {}, 0
    for cat in ativas:
        g0 = _produtos_categoria_pp(at, cat)
        na_mesa = int(g0["Na mesa"].sum())
        with st.expander(f"{cat} · {len(g0)} produto(s), {na_mesa} na mesa de {uf}", expanded=len(ativas) <= 2):
            st.caption("Lista com **todos os produtos da categoria** no cadastro (dim_produto), não só os da cesta. Preencha a **Linha** "
                       "de cada produto (ex.: SEMIDESNATADO, TRADICIONAL, EXTRA FORTE); a unidade vem do cadastro ou da descrição. "
                       "Produtos com a mesma linha e unidade formam um grupo; escolha o Low Price de cada grupo logo abaixo. "
                       "Só os produtos **na mesa** (presentes na base de pesquisa de " + uf + ") recebem preço na PriceMetrics.")
            ed = st.data_editor(
                g0[["id_produto", "Produto", "Na mesa", "unidade", "linha"]].rename(columns={"id_produto": "Código", "unidade": "Unidade", "linha": "Linha"}),
                hide_index=True, width="stretch", key=f"pp_lin_{uf}_{cat}", num_rows="fixed",
                disabled=["Código", "Produto", "Na mesa", "Unidade"],
                column_config={"Linha": st.column_config.TextColumn("Linha", help="Linha do produto dentro da categoria", max_chars=60),
                               "Na mesa": st.column_config.CheckboxColumn("Na mesa", help="Produto presente na base da PriceMetrics deste estado")})
            ed["Linha"] = ed["Linha"].fillna("").astype(str).str.strip().str.upper()
            antes = dict(zip(g0["id_produto"], g0["linha"]))
            for cod, lin in zip(ed["Código"], ed["Linha"]):
                if lin and lin != antes.get(int(cod), ""):
                    novas_linhas[int(cod)] = lin
            g = ed.rename(columns={"Código": "id_produto", "Unidade": "unidade", "Linha": "linha"})
            sem_dado += int(((g["linha"] == "") | (g["unidade"] == "")).sum())
            g = g[(g["linha"] != "") & (g["unidade"] != "")]
            if g.empty:
                st.caption("Nenhum grupo ainda: preencha a Linha dos produtos acima.")
                continue
            st.markdown(f"**Low Price por grupo** · {g.groupby(['linha', 'unidade']).ngroups} grupo(s)")
            for (lin, un), gg in g.groupby(["linha", "unidade"], sort=True):
                k = up.chave_grupo(cat, lin, un)
                gg = gg.sort_values(["Na mesa", "Produto"], ascending=[False, True])
                opcoes = [None] + [int(x) for x in gg["id_produto"]]
                nomes = {int(c): (str(p) if m else f"{p}  (fora da mesa)") for c, p, m in zip(gg["id_produto"], gg["Produto"], gg["Na mesa"])}
                pad = (cfg.get("low") or {}).get(k)
                escolha = st.selectbox(f"{lin} · {un}  ({len(gg)} produto{'s' if len(gg) != 1 else ''})", opcoes,
                                       index=opcoes.index(int(pad)) if pad is not None and int(pad) in opcoes else 0,
                                       format_func=lambda x, n=nomes: "Sem Low Price (todos vão para a moda)" if x is None else n.get(x, str(x)),
                                       key=f"pp_low_{uf}_{'-'.join(cods)}_{k}")
                if escolha is not None:
                    low[k] = int(escolha)
    if sem_dado:
        st.caption(f"{ui.numero(sem_dado)} produto(s) dessas categorias ainda estão sem linha ou unidade e não entram em grupo.")
    linhas_lista = [{"id_produto": c, "linha": l} for c, l in novas_linhas.items()]
    alvo = f"{len(cods)} filial(is) de {uf}" if cods else f"todo o estado {uf}"
    config = {"categorias": ativas, "low": low}
    b1, b2 = st.columns([2, 1])
    if b1.button(f"Aplicar para {alvo}" if admin else f"Enviar para aprovação ({alvo})", type="primary", width="stretch",
                 icon=":material/check:" if admin else ":material/send:", key="pp_ok", disabled=not ativas and not len(atual)):
        try:
            if admin:
                if linhas_lista:
                    up.gravar_linhas(linhas_lista)
                up.salvar(uf, cods, config, usuario)
                st.toast(f"Universo PP aplicado para {alvo}." + (f" Linha gravada em {len(linhas_lista)} produto(s)." if linhas_lista else ""),
                         icon=":material/sell:")
                st.rerun()
            else:
                up.pedir(usuario, uf, cods, config, linhas_lista)
                st.toast("Configuração enviada. Ela entra na mesa depois da aprovação do administrador.", icon=":material/pending:")
        except Exception as exc:
            st.error(f"Não foi possível gravar: {exc}. Rode o bloco 19 do banco (supabase/bloco_19_universo_pp.sql).", icon=":material/error:")
    if admin and len(atual) and b2.button("Desligar neste escopo", width="stretch", icon=":material/delete:", key="pp_rm"):
        up.remover(uf, cods[0] if len(cods) == 1 else "")
        st.rerun()
    if not admin:
        _meus_pedidos("universo_pp")
    if len(cfg_tab):
        st.markdown("**Configurações em uso**")
        for r in cfg_tab.sort_values(["estado", "filial"]).itertuples():
            c = r.config or {}
            st.caption(f"{r.estado} {('filial ' + str(r.filial)) if str(r.filial) else '(estado inteiro)'}: "
                       f"{len(c.get('categorias', []))} categoria(s), {len(c.get('low', {}))} Low Price · {r.atualizado_por or ''}")


def _produtos_categoria_pp(at: pd.DataFrame, cat: str) -> pd.DataFrame:
    """Todos os produtos da categoria: os da base (mesa) + o restante do cadastro (dim_produto), sem repetir.
    A categoria do cadastro é achada pelo id_categoria_comercial dos produtos da base com esse nome."""
    from core import universo_pp as up
    base = at[at["Categoria"].str.upper() == cat].dropna(subset=["id_produto"]).copy()
    base["id_produto"] = base["id_produto"].astype(int)
    base["Na mesa"] = True
    ids_cat = tuple(sorted({int(x) for x in pd.to_numeric(base.get("id_categoria_comercial"), errors="coerce").dropna()}))
    cad = up.catalogo(ids_cat) if ids_cat else pd.DataFrame()
    if len(cad):
        cad = cad.assign(id_produto=pd.to_numeric(cad["id_produto"], errors="coerce")).dropna(subset=["id_produto"])
        cad["id_produto"] = cad["id_produto"].astype(int)
        cad = cad[~cad["id_produto"].isin(base["id_produto"])]
        un_cad = cad["unidade_medida"].fillna("").astype(str).str.strip().str.upper()
        extra = pd.DataFrame({"id_produto": cad["id_produto"],
                              "Produto": [f"{c} - {str(p or '').strip()}" for c, p in zip(cad["id_produto"], cad["produto"])],
                              "unidade": np.where(un_cad != "", un_cad, [up.unidade_medida(str(p or "")) for p in cad["produto"]]),
                              "linha": cad["linha"].fillna("").astype(str).str.strip().str.upper(), "Na mesa": False})
        base = pd.concat([base[["id_produto", "Produto", "unidade", "linha", "Na mesa"]], extra], ignore_index=True)
    base["linha"] = base["linha"].fillna("").astype(str)
    base["unidade"] = base["unidade"].fillna("").astype(str)
    return base[["id_produto", "Produto", "unidade", "linha", "Na mesa"]].sort_values(["Na mesa", "Produto"], ascending=[False, True]).reset_index(drop=True)


_AJUSTES_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><style id="tok"></style><style>
body{margin:0;font:13px 'Geist',system-ui,sans-serif;color:var(--ink);background:transparent}
h4{margin:2px 0 4px;font-size:13.5px;font-weight:600} p{margin:0 0 10px;font-size:12px;color:var(--muted);line-height:1.45}
section{padding:12px 2px 16px;border-bottom:1px solid var(--line)} section:last-child{border-bottom:0}
.opt{display:flex;gap:6px;margin-bottom:10px} .opt label{flex:1;border:1px solid var(--line);border-radius:10px;padding:9px 10px;cursor:pointer;font-size:12.5px}
.opt label.on{border-color:var(--primary);background:var(--primary-soft);color:var(--primary)} .opt input{display:none}
table{width:100%;border-collapse:collapse;font-size:12px;margin-bottom:10px} th{text-align:left;color:var(--faint);font-weight:500;padding:5px 6px;border-bottom:1px solid var(--line)}
td{padding:6px;border-bottom:1px solid var(--line)} td:first-child{white-space:nowrap}
input[type=number]{width:100%;box-sizing:border-box;height:32px;border-radius:8px;border:1px solid var(--line);background:var(--field);color:var(--ink);padding:0 8px;font:12.5px 'Geist Mono',monospace}
input[type=number]:focus{outline:2px solid var(--primary);outline-offset:-1px}
button{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 12px;border-radius:9px;border:1px solid var(--line);background:var(--surface-solid);color:var(--ink);font:500 12.5px 'Geist',sans-serif;cursor:pointer}
button:hover{border-color:var(--primary);color:var(--primary)} svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.aviso{color:var(--muted);font-size:12px;padding:12px 2px}
</style></head><body><section id="rnd"></section><section id="piso"></section>
<script>
const mesa = () => { try { for (const f of window.parent.document.querySelectorAll('iframe')) { try { if (f.contentWindow && f.contentWindow.__psMesa) return f.contentWindow.__psMesa; } catch (e) {} } } catch (e) {} return null; };
function montar(){ const m = mesa(); if (!m) { document.getElementById('rnd').innerHTML = '<p class="aviso">Carregando a mesa…</p>'; document.getElementById('piso').innerHTML = ''; setTimeout(montar, 900); return; }
  document.getElementById('tok').textContent = m.tema(); document.getElementById('rnd').innerHTML = m.rnd(); document.getElementById('piso').innerHTML = m.piso(); }
document.addEventListener('change', e => { const m = mesa(), t = e.target; if (!m) return;
  if (t.name === 'rnd') { m.setRnd(t.value); document.getElementById('rnd').innerHTML = m.rnd(); }
  else if (t.dataset.uf != null) { const v = parseFloat(String(t.value).replace(',', '.')); if (isFinite(v)) m.setPiso(+t.dataset.uf, t.dataset.c, v); } });
document.addEventListener('click', e => { if (!e.target.closest('#pisoPad')) return; const m = mesa(); if (!m) return; m.pisoPadrao(); document.getElementById('piso').innerHTML = m.piso(); });
document.addEventListener('mouseenter', montar);
montar();
</script></body></html>"""


def _ajustes_mesa(n_estados: int) -> None:
    """Arredondamento e piso de margem por estado (antes eram botões da barra da mesa): a mesa continua sendo a dona dos
    valores; esta aba só lê e grava neles, na hora. A altura cresce com o número de estados da base do usuário."""
    components.html(_AJUSTES_HTML, height=min(1400, 470 + 46 * max(1, int(n_estados))), scrolling=True)


def _botao_pp(df: pd.DataFrame) -> None:
    with st.container(key="reg_pp_abrir"):
        if st.button("", icon=":material/sell:", help="Universo PP (Primeiro Preço): Low Price por categoria, linha e unidade", key="reg_pp_btn"):
            _dialogo_pp(df)


def _target_versao() -> str:
    """Assinatura do preço target SEM ir ao banco: os targets e as flags vêm da fotografia guardada no servidor, que só
    troca quando há aprovação, flag ou programação nova (core/fotografia.py)."""
    from core import fotografia, target as tg
    import datetime as _dt
    try:
        t, fl = tg.vigentes(), tg.flags()
        assin = f"{len(t)}:{t['importado_em'].astype(str).max() if len(t) else ''}:{sum(1 for v in fl.values() if v)}:{int(t['programado_em'].notna().sum()) if len(t) else 0}"
    except Exception:
        assin = "?"
    return f"{_dt.date.today().isoformat()}:{fotografia.versao()}:{assin}"


def _target(df: pd.DataFrame | None) -> None:
    """Preço target: envio para aprovação do administrador e a mini aba comprador → categoria → fornecedor com a flag."""
    from core import aprovacoes as ap, target as tg
    ss = st.session_state
    st.caption("Preço flat do fornecedor. Colunas: ID filial | ID Produto | Varejo. Depois da aprovação do administrador, vale 35 dias. "
               "Sem a flag, o motor indica programar o target com o tipo de oferta 11 (comercial) e, já programado, não recomenda nada até "
               "acabar a vigência. Com a flag marcada, o target vira o preço máximo de varejo e o motor e o Optimus podem seguir o mercado se for menor.")
    arq = st.file_uploader("Preço target", type=["xlsx", "xls", "csv", "txt"], key="reg_tgt_arq", label_visibility="collapsed")
    if st.button("Enviar para aprovação do administrador", type="primary", width="stretch", icon=":material/send:", disabled=arq is None, key="reg_tgt_ok"):
        try:
            lido = tg.ler_planilha(arq)
            arq.seek(0)
            ap.enviar("target", ss.get("usuario_login", ""), getattr(arq, "name", "target.xlsx"), arq.getvalue(),
                      {"preços": int(len(lido)), "filiais": int(lido["filial"].nunique()), "produtos": int(lido["produto"].nunique())})
            try:
                from core import db, notificacoes as nt
                nt.enviar([u["usuario"] for u in db.listar_usuarios() if u.get("is_admin")], "target", "Preço target para aprovar",
                          f"{ss.get('usuario_logado') or ss.get('usuario_login')} enviou {len(lido)} preços target. Revise em Administração › Uploads.")
            except Exception:
                pass
            st.toast("Preço target enviado. Só vale depois da aprovação do administrador.", icon=":material/pending:")
        except tg.ErroTarget as exc:
            st.error(str(exc), icon=":material/error:")
        except Exception as exc:
            st.error(f"Não foi possível enviar: {exc}", icon=":material/error:")
    _meus_pedidos("target")
    arv = tg.arvore(df) if df is not None else pd.DataFrame()
    if arv.empty:
        st.caption("Nenhum preço target vigente nas lojas da sua visão.")
        return
    st.markdown(f"**Preços target vigentes:** {ui.numero(len(arv))} itens (filial + produto). Marque onde o mercado pode prevalecer quando for menor:")
    fl = tg.flags()
    usuario = ss.get("usuario_login", "")

    def ao_mudar(nivel, valor, chave):
        # desmarcar um nível desmarca tudo abaixo dele: o item volta a ficar travado no target (sem seguir o mercado)
        tg.marcar(nivel, valor, bool(ss.get(chave)), usuario, descendentes=not ss.get(chave))

    def caixa(nivel, valor, rotulo, herdado):
        marcado = herdado or fl.get((nivel, valor), False)
        chave = f"tgf_{nivel}_{abs(hash(valor))}"
        if ss.get(chave) != marcado:          # a caixa sempre mostra o que está gravado (ou herdado do nível de cima)
            ss[chave] = marcado
        st.checkbox(rotulo, key=chave, disabled=herdado, on_change=ao_mudar, args=(nivel, valor, chave),
                    help="Marcado pelo nível de cima" if herdado else
                    "Marcado: pode seguir o mercado se for menor (o target vira o preço máximo). Desmarcado: preço travado no target, sem recomendação")
        return marcado

    for comp, g1 in arv.groupby("comprador", sort=True):
        with st.expander(f"{comp} · {ui.numero(len(g1))} itens", expanded=False):
            m1 = caixa("comprador", comp, f"Comprador inteiro: seguir o mercado se for menor ({ui.numero(len(g1))} itens)", False)
            for cat, g2 in g1.groupby("categoria", sort=True):
                m2 = caixa("categoria", f"{comp}|{cat}", f"↳ {cat} ({ui.numero(len(g2))})", m1)
                for forn, g3 in g2.groupby("fornecedor", sort=True):
                    caixa("fornecedor", f"{comp}|{cat}|{forn}", f"      ↳ {forn} ({ui.numero(len(g3))})", m1 or m2)


def _trava() -> None:
    """Trava mínima (acordo): margem mínima por filial e produto, acima da cesta e do Profimetrics."""
    from core import trava as tv
    atual = tv.carregar()
    st.caption("Margem mínima acordada por filial e produto. Vale acima do piso da cesta e da mínima do Profimetrics: o varejo nunca fica "
               "abaixo dela e, quando o preço bate nessa mínima, o atacado sai do varejo com a base de redução.")
    if len(atual):
        st.caption(f"Na base: {ui.numero(len(atual))} travas em {atual['filial'].nunique()} filiais e {ui.numero(atual['produto'].nunique())} produtos. "
                   f"Última atualização: {str(atual['atualizado_em'].max())[:16].replace('T', ' ')}, por {atual.sort_values('atualizado_em')['atualizado_por'].iloc[-1]}.")
    else:
        st.caption("Nenhuma trava cadastrada.")
    st.caption("Colunas: ID filial | ID Produto | Margem Mínima (em %, ex.: 10). Aceita XLSX ou CSV. Um envio substitui a trava da mesma filial e produto; as outras continuam.")
    admin = auth.eh_admin()
    if not admin:
        _meus_pedidos("trava")
    arq = st.file_uploader("Trava mínima", type=["xlsx", "xls", "csv", "txt"], key="reg_trava_arq", label_visibility="collapsed")
    if st.button("Salvar trava mínima" if admin else "Enviar trava para aprovação", type="primary", width="stretch",
                 icon=":material/lock:", disabled=arq is None, key="reg_trava_ok"):
        if not admin:
            try:
                lido = tv.ler_planilha(arq)
                arq.seek(0)
                from core import aprovacoes as ap
                ap.enviar("trava", st.session_state.get("usuario_login", ""), getattr(arq, "name", "trava"), arq.getvalue(),
                          {"travas": int(len(lido)), "filiais": int(lido["filial"].nunique())})
                st.toast("Trava enviada para aprovação do administrador. Só entra na precificação depois de aprovada.", icon=":material/pending:")
            except tv.ErroTrava as exc:
                st.error(str(exc), icon=":material/error:")
            except Exception as exc:
                st.error(f"Não foi possível enviar: {exc}", icon=":material/error:")
            return
        try:
            with st.spinner("Gravando a trava mínima"):
                r = tv.salvar(tv.ler_planilha(arq), st.session_state.get("usuario_login", ""))
            st.toast(f"{ui.numero(r['linhas'])} travas mínimas gravadas.", icon=":material/lock:")
            st.rerun()
        except tv.ErroTrava as exc:
            st.error(str(exc), icon=":material/error:")
        except Exception as exc:
            st.error(f"Não foi possível gravar: {exc}. Confira a tabela trava_minima (supabase/migrations.sql).", icon=":material/error:")
    if admin and len(atual):
        with st.popover("Apagar todas as travas", icon=":material/delete:", width="stretch"):
            st.caption("Remove todas as travas mínimas cadastradas. A precificação volta a usar a cesta e o Profimetrics.")
            if st.button("Confirmar exclusão", type="primary", key="reg_trava_rm"):
                tv.limpar(); st.rerun()


def _profimetrics(secao: str) -> None:
    regras, meta = pf.carregar()
    with st.container():
      if secao == "Regras de margem":
        if meta:
            st.caption(f"{ui.numero(meta['linhas'])} regras do Profimetrics, {meta['zonas']} zonas, {ui.numero(meta['produtos'])} produtos. "
                       f"Atualizadas em {meta['atualizado_em']}.")
        else:
            st.caption("Nenhuma regra salva: a mesa usa margem objetiva de 10% e máxima de 30%.")
        st.caption("Envie a planilha Detalhes Produtos do Profimetrics. Ela fica salva no Supabase até o próximo envio: "
                   "o arquivo novo substitui a regra do mesmo produto na mesma zona, e o resto é mantido.")
        if not auth.eh_admin():
            st.caption("Seu envio vai para aprovação do administrador e só entra na base depois de aprovado.")
            _meus_pedidos("profimetrics")
        arq = st.file_uploader("Planilha Profimetrics (XLSX)", type=["xlsx", "xls"], key="reg_pf", label_visibility="collapsed")
        admin = auth.eh_admin()
        if st.button("Salvar no Supabase" if admin else "Enviar para aprovação", type="primary", width="stretch", icon=":material/cloud_upload:",
                     disabled=arq is None, key="reg_pf_salvar"):
            if not admin:
                _pedir_aprovacao("profimetrics", arq, lambda a: {"regras": int(len(pf.ler_planilha(a)))})
                return
            try:
                with st.spinner("Lendo a planilha e mesclando com as regras salvas"):
                    r = pf.salvar(pf.ler_planilha(arq), st.session_state.get("usuario_logado", ""))
                st.toast(f"Regras salvas: {ui.numero(r['novas'])} novas, {ui.numero(r['substituidas'])} substituídas, "
                         f"{ui.numero(r['mantidas'])} mantidas.", icon=":material/check_circle:")
                st.rerun()
            except pf.ErroProfimetrics as exc:
                st.error(str(exc), icon=":material/error:")
            except Exception as exc:
                st.error(f"Não foi possível salvar no Supabase: {exc}", icon=":material/error:")
      else:
        admin = auth.eh_admin()
        props = pp.carregar()
        st.markdown("**Proporcionais (base PROP%)**")
        st.caption((f"{ui.numero(len(props))} produtos filhos na base PROP% ({ui.numero(int((props['proporcao'] == 100).sum()))} similares 100% e "
                    f"{ui.numero(int((props['proporcao'] != 100).sum()))} proporcionais). " if len(props) else "Nenhuma proporção cadastrada. ")
                   + "Envie a base com ID_PRODUTO, ID_PAI e Proporcao. Ela define o PAI de cada família (a mesa precifica só o PAI) "
                   "e os proporcionais; cada envio substitui a proporção do mesmo produto. Coluna opcional LINHA (Universo PP): "
                   "grava a linha do produto na dim_produto; a linha pode vir sozinha, sem ID_PAI e Proporcao.")
        if not auth.eh_admin():
            _meus_pedidos("proporcoes")
        arq_p = st.file_uploader("Base PROP% (XLSX)", type=["xlsx", "xls"], key="reg_prop", label_visibility="collapsed")
        if st.button("Salvar proporções" if admin else "Enviar proporções para aprovação", width="stretch", icon=":material/cloud_upload:",
                     disabled=arq_p is None, key="reg_prop_salvar"):
            if not admin:
                _pedir_aprovacao("proporcoes", arq_p, lambda a: (lambda d: {"relacoes": int(len(d)), "similares": int((d["proporcao"] == 100).sum()),
                                                                             "proporcionais": int((d["proporcao"] != 100).sum()),
                                                                             "linhas": int(len(d.attrs.get("linhas", [])))})(pp.ler_planilha(a)))
                return
            try:
                barra = st.progress(0.0, text="Cruzando com a dim_produto e gravando as proporções")
                r = pp.salvar(pp.ler_planilha(arq_p), progresso=lambda x: barra.progress(x, text="Gravando as proporções"))
                barra.empty()
                st.toast(f"Base PROP% atualizada: {ui.numero(r['enviadas'])} enviadas ({ui.numero(r['substituidas'])} substituídas), "
                         f"{ui.numero(r['mantidas'])} mantidas; {ui.numero(r['total'])} relações valem na precificação."
                         + (f" Linha gravada em {ui.numero(r['linhas'])} produtos." if r.get("linhas") else ""), icon=":material/check_circle:")
                st.rerun()
            except pp.ErroProporcao as exc:
                st.error(str(exc), icon=":material/error:")
            except Exception as exc:
                st.error(f"Não foi possível gravar: {exc}. Confira se as colunas id_pai e proporcao existem na dim_produto "
                         "(supabase/migrations.sql).", icon=":material/error:")
    return regras


def _tokens_css() -> str:
    t = theme.tokens()
    nomes = ["canvas", "surface", "surface_solid", "field", "raised", "ink", "muted", "faint", "line", "line_strong", "primary", "primary_hover",
             "primary_soft", "up", "up_soft", "down", "amber", "amber_soft"]
    return "".join(f"--{k.replace('_', '-')}:{t[k]};" for k in nomes) + f"--shadow:{t['shadow']};" + theme.extra_componente()


@st.cache_resource(show_spinner=False, max_entries=3)
def _dados_mesa(filtros: str, versao: str, _df_all, _meta, _regras, _props, _travas=None, _params=None) -> tuple[str | None, int, str]:
    """Pacote da mesa guardado por filtro + versão da base e das regras: reabrir a página não refaz o cálculo."""
    f = json.loads(filtros)
    mask = np.ones(len(_df_all), dtype=bool)
    if f.get("_ufs"):
        mask &= _df_all["Estado"].astype(str).map(auth.sigla_estado).isin(f["_ufs"]).to_numpy()
    for col in FILTROS:
        if f.get(col):
            mask &= _df_all[col].isin(f[col]).to_numpy()
    b = pr.base(_df_all[mask], so_cesta=f["cesta"], ignorar_acoes=False, regras=_regras, com_pesquisa=f["pesquisa"] == "Com pesquisa", props=_props, travas=_travas)
    if b.empty:
        return None, 0, ""
    if len(b) > LIMITE:
        return None, len(b), ""
    from core import parametros as pm
    from core import target as tg
    from core import critico as cr, universo_pp as up
    try:
        crit = cr.por_linha(b, _meta.get("hist"))
    except Exception:
        crit = {}
    dados = pr.payload(b, _meta.get("hist"), _props, extra={**pm.por_linha(b, _params), **tg.por_linha(b), **up.por_linha(b, up.ids_da_base(_df_all), up.nomes_da_base(_df_all)), **crit})
    return dados, len(b), hashlib.md5((dados[:4000] + dados[-4000:] + str(len(dados))).encode()).hexdigest()[:12]


@st.cache_resource(show_spinner=False, max_entries=1)
def _abrir_backup(caminho: str, versao: str) -> dict:
    return json.loads(gzip.decompress(db.ler_backup(caminho)))


def render() -> None:
    st.html("<style>[data-testid='stMainBlockContainer']{max-width:none !important;padding:.75rem 1rem 0 1rem !important}"
            "@media (max-width:760px){[data-testid='stMainBlockContainer']{padding-top:3.4rem !important}}"
            # o botão de verdade da gaveta só sai da tela quando a mesa avisa que tem o seu botão "Filtros" (classe no html);
            # se a mesa ainda for a versão antiga, ele continua visível no canto de cima e ninguém fica sem os filtros
            ".st-key-reg_topo{position:fixed !important;top:12px;right:20px;z-index:1000002;width:auto !important;gap:6px}"
            "html.ps-mesa-filtro .st-key-reg_topo{top:0;right:auto;left:-9999px;width:1px !important;height:1px;overflow:hidden;opacity:0;z-index:-1}"
            # modo foco: a página vai para tela cheia e a mesa cobre a janela; a gaveta e as janelas do site ficam por cima
            "html.ps-foco-mesa .st-key-mesa_regular, html.ps-foco-mesa iframe[title*='mesa_precificacao']{position:fixed !important;inset:0 !important;"
            "width:calc(100vw / var(--ps-zoom, .9)) !important;height:calc(100vh / var(--ps-zoom, .9)) !important;max-width:none !important;z-index:999995 !important;margin:0 !important}"
            "html.ps-foco-mesa .st-key-mesa_regular iframe{width:100% !important;height:100% !important}"
            "html.ps-foco-mesa .st-key-ps_sino, html.ps-foco-mesa #ps-fs, html.ps-foco-mesa .st-key-ps_tema{display:none !important}"
            ".st-key-reg_topo [data-testid='stPopover'] > div > button,.st-key-reg_topo [data-testid='stPopover'] button,"
            ".st-key-reg_pp_abrir button{height:38px;min-height:38px;"
            "border-radius:19px;padding:0 12px;background:var(--ps-surface);border:1px solid var(--ps-line)}"
            ".st-key-reg_topo{flex-wrap:nowrap !important}"
            ".st-key-reg_topo > [data-testid='stLayoutWrapper'],.st-key-reg_topo .st-key-reg_regra,.st-key-reg_topo .st-key-reg_pp_abrir"
            "{width:auto !important;min-width:0 !important;flex:0 0 auto !important}"
            "[data-testid='stMainBlockContainer'] [data-testid='stVerticalBlock']{gap:.4rem}</style>")
    fonte = _fonte()
    if fonte is None:
        return
    df_all, meta, rel = fonte
    df_total = df_all                                     # base inteira (a 1082 guarda as lojas de todos os estados do HTML)
    df_base = df_all                                       # base inteira (para encerrar os blocks pela regra)
    permitidos = auth.estados_permitidos()
    if permitidos is not None:
        if not permitidos:
            ui.vazio("Nenhum estado atribuído ao seu usuário", "Peça ao administrador para definir seus estados na Administração.")
            return
        cats = pd.Series(df_all["Estado"].cat.categories.astype(str)) if hasattr(df_all["Estado"], "cat") else None
        if cats is not None:
            ok = cats.map(auth.sigla_estado).isin(permitidos).to_numpy()
            df_all = df_all[ok[df_all["Estado"].cat.codes.to_numpy()]]
        else:
            df_all = df_all[df_all["Estado"].map(auth.sigla_estado).isin(permitidos)]
        if df_all.empty:
            ui.vazio("Sem lojas nos seus estados", f"A base não tem lojas de {', '.join(permitidos)}.")
            return

    # Um botão só, "Filtros e ajustes", abre a gaveta com tudo o que ficava no topo: visão, filtros, Regra de Negócio,
    # uploads e Universo PP. O botão de verdade fica escondido; quem abre é o botão "Filtros" da barra da própria mesa.
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="reg_topo"):
        ativos, resumo = _filtros_resumo()
        with st.container(key="reg_menu"):
            with st.popover(f"Filtros · {ativos}" if ativos else "Filtros", icon=":material/tune:", help="Filtros e ajustes da mesa"):
                ui.gaveta_topo("Filtros e ajustes", resumo)
                modo = _modo_visao()
                # Regra de Negócio, arredondamento e piso, Concorrência, Universo PP e os uploads de regras foram para a
                # Administração (02/12/2026); na mesa ficam só os filtros e a pesquisa 1067 do dia
                a_html = None
                if modo == "pricing" and db.modo_local():      # programa para PC: o HTML do GMAT também sobe por aqui
                    a_fil, a_html, a_up, a_pdv = st.tabs(["Filtros", "Base GMAT (HTML)", "Pesquisa 1067", "PDV 1082"])
                elif modo == "pricing":
                    a_fil, a_up, a_pdv = st.tabs(["Filtros", "Pesquisa 1067", "PDV 1082"])
                else:
                    a_fil, a_up = st.tabs(["Filtros", "Preço target"])
                with a_fil:
                    f = _filtros(df_all)
                if modo == "pricing":
                    formato = "curva"            # o % só existe nas linhas com regra de Curva de venda; nas demais vale Mercado − 0,01
                    if a_html is not None:
                        with a_html:
                            _escolher_gmat(rel, "gaveta")
                    with a_up:
                        _pesquisa_1067(rel, meta)
                        st.caption("Regra de Negócio, arredondamento, piso, concorrência, Universo PP e os demais uploads ficam na Administração.")
                    with a_pdv:
                        _pdv_1082(rel, meta, df_total)
                else:
                    formato = "mercado"
                    with a_up:
                        _uploads(rel, meta, df_all, so_target=True)
        ao_vivo = _controle_ao_vivo(modo, df_all, rel)
    regras, _ = pf.carregar()
    dtfim = meta.get("com_data_fim", 0)
    info = (f"{rel.get('titulo')}: base de {meta.get('atualizado')}, pesquisa de {' a '.join(meta.get('periodo') or [])}. "
            + (f"Data fim (DTFIM) em {ui.numero(dtfim)} itens." if dtfim else "DTFIM vazia nesta base.")
            + (f" Preço vencedor: nos últimos 3 dias de pesquisa do arquivo (coletas de {meta['recorte'][0]} a {meta['recorte'][-1]}), a coleta mais recente de cada concorrente associado; "
               "se nesse dia ela for encarte, mídia, validade ou outro tipo fora de regular, promoção e ponto extra, o concorrente sai. Lojas ligadas e indexadas: Administração > Concorrência." if meta.get("recorte") else "")
            + (f" Pesquisa 1067 somada: {', '.join(d[:5] for d in meta['p1067']['dias'])}." if meta.get("p1067") else "")
            + (f" PDV da 1082 em {ui.numero(meta['p1082']['na_base'])} itens." if meta.get("p1082") else ""))

    props = pp.carregar()
    from core import trava as tv, parametros as pm
    travas = tv.carregar()
    params = pm.carregar()
    from core import universo_pp as up
    try:                                     # unidade de medida lida da descrição vai para a dim_produto (uma vez por base)
        up.sincronizar_unidades(f"{rel.get('id')}:{rel.get('atualizado_em')}", df_all)
    except Exception:
        pass
    pp_cfg = up.configuracoes()
    _, pf_meta = pf.carregar()
    versao = "|".join([str(rel.get("id")), str(rel.get("atualizado_em")), gr.VERSAO, str((meta.get("p1067") or {}).get("em")), str((meta.get("p1082") or {}).get("em")), _versao_conc(), str(pf_meta.get("atualizado_em")), str(pf_meta.get("linhas")),
                       str(len(props)), str(float(props["proporcao"].sum()) if len(props) else 0),
                       str(len(travas)), str(float(travas["margem_min"].sum()) if len(travas) else 0), str(travas["atualizado_em"].max() if len(travas) else ""),
                       st.session_state.get("usuario_login", ""), str(params.drop(columns=["atualizado_em", "atualizado_por"]).to_dict("records")) if len(params) else "",
                       str(pp_cfg[["estado", "filial", "config"]].to_dict("records")) if len(pp_cfg) else "", str(len(up.dimensao(up.ids_da_base(df_all)))),
                       _target_versao(), _versao_time()])
    ufs_mesa = permitidos or []
    if ao_vivo.get("ufs_vivos"):                                        # assistindo: só os estados ao vivo
        ufs_mesa = sorted(set(ao_vivo["ufs_vivos"]) & set(permitidos)) if permitidos else list(ao_vivo["ufs_vivos"])
    filtros = json.dumps({**{k: (sorted(v) if isinstance(v, list) else v) for k, v in f.items()}, "_ufs": ufs_mesa},
                         sort_keys=True, ensure_ascii=False)          # os estados do usuário entram na chave do pacote guardado
    dados, n, chave = _dados_mesa(filtros, versao, df_all, meta, regras, props, travas, params)
    if n == 0:
        ui.vazio("Nada para precificar com esses filtros", "Abra os filtros e amplie a seleção.")
        return
    if dados is None:
        st.warning(f"A seleção tem {ui.numero(n)} itens. Abra os filtros e escolha estado, diretor ou filiais "
                   f"para ficar abaixo de {ui.numero(LIMITE)} e a mesa responder na hora.", icon=":material/filter_alt:")
        return
    usuario = st.session_state.get("usuario_login", "")
    if "reg_visao" not in st.session_state:
        st.session_state.reg_visao = db.carregar_visao(usuario, TELA)
    base_id = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    backups = db.listar_backups(usuario)
    historico, estado = None, None
    aberto = st.session_state.get("reg_backup")
    if aberto:
        try:
            with st.spinner(f"Abrindo o backup de {aberto['dia']}"):
                pacote = _abrir_backup(aberto["caminho"], aberto.get("criado_em", ""))
            dados, chave, estado = pacote["dados"], "bkp-" + aberto["dia"] + "-" + pacote.get("chave", ""), pacote.get("estado") or {}
            historico = {"dia": aberto["dia"], "criado_em": aberto.get("criado_em", ""), "resumo": aberto.get("resumo") or {},
                         "info": pacote.get("info", ""), "filtros": pacote.get("filtros") or {}}
            info = pacote.get("info", info)
        except Exception as exc:
            st.session_state.pop("reg_backup", None)
            st.error(f"Não foi possível abrir o backup: {exc}", icon=":material/error:")
    from core import blocks as bk, sugestoes as sg
    lista_blocks = bk.expirar(bk.ativos(), df_base)
    if st.session_state.get("_sug_expira") != sg.hoje():          # pendentes de ontem expiram (uma vez por dia por sessão)
        st.session_state._sug_expira = sg.hoje()
        try:
            sg.expirar_antigas()
        except Exception:
            pass
    lista_sug = [x for x in sg.do_dia() if x.get("status") in ("pendente", "aceita", "rejeitada")]
    # preço target pendente de programação: vai para o pop-up da mesa (só no Pricing, fora do backup e do ao vivo);
    # vale só o filtro de estados (cesta ou não) e os estados do usuário
    tg_pend = []
    if modo == "pricing" and not aberto and not ao_vivo["assistir"]:
        try:
            from core import target as tg
            ufs_f = f.get("Estado") or None
            tg_pend = tg.pendentes(df_all, ufs_f, regras)
        except Exception:
            tg_pend = []
    from core import config_time as ct
    retorno = _MESA(app="price", dados=dados, tgt_pend=tg_pend, time=ct.carregar(), chave=f"{chave}-{formato}-{modo}-{ao_vivo['chave']}", formato=formato, modo_visao=modo, admin=auth.eh_admin(),
                    transmitir=ao_vivo["transmitir"], assistir=ao_vivo["assistir"],
                    blocks=[{k: b.get(k) for k in ("id", "filial", "produto", "motivo", "observacao", "usuario", "preco_vencedor", "concorrente",
                                                    "data_pesquisa", "criado_em")} for b in lista_blocks], motivos_block=bk.MOTIVOS,
                    sugestoes=[{k: x.get(k) for k in ("id", "filial", "produto", "varejo", "atacado", "motivo", "observacao", "usuario", "criado_em",
                                                      "status", "motivo_rejeicao", "decidido_por", "fora_parametros")} for x in lista_sug],
                    motivos_sugestao=sg.MOTIVOS, tokens=_tokens_css(), fonte=theme.FONTE_URL, visao=st.session_state.reg_visao,
                    altura=900, info=info, usuario=usuario, base=base_id, atualizado=_data_base(rel, meta), backups=backups, historico=historico, estado=estado,
                    p1082_dia=_dia_1082(meta),
                    key="mesa_regular", default=None)
    _rele_ao_vivo(ao_vivo["base"], ao_vivo["transmitir"], ao_vivo["assistir"], usuario)
    if isinstance(retorno, dict) and retorno.get("ts") != st.session_state.get("_reg_ts") and retorno.get("acao") == "target_programado":
        st.session_state._reg_ts = retorno.get("ts")
        from core import target as tg
        try:
            n_ = tg.marcar_programados(retorno.get("itens") or [], usuario)
            st.toast(f"{ui.numero(n_)} preço(s) target saíram da pendência de programação.", icon=":material/check_circle:")
            st.rerun()
        except Exception as exc:
            st.toast(f"Não foi possível tirar da pendência: {exc}. Rode o bloco 22 do banco.", icon=":material/error:")
    if isinstance(retorno, dict) and retorno.get("ts") != st.session_state.get("_reg_ts") and retorno.get("acao") == "sugerir_margem":
        st.session_state._reg_ts = retorno.get("ts")
        from core import revisao as rv
        uf_ = str(retorno.get("estado") or "")
        if retorno.get("escopo") == "estado":
            fil_ = sorted({int(x.split(" - ")[0]) for x in df_base.loc[df_base["Estado"].astype(str).str.startswith(uf_ + " "), "Filial"].astype(str).unique()
                           if x.split(" - ")[0].isdigit()})
            txt_ = f"estado {uf_} inteiro"
        else:
            fil_, txt_ = [int(retorno.get("filial"))], f"zona da filial {retorno.get('filial')}"
        item_ = {k: retorno.get(k) for k in ("produto", "codigo", "obj", "min", "max", "obj_atual", "min_atual", "max_atual")}
        try:
            rv.pedir(usuario, st.session_state.get("usuario_logado") or usuario, [item_], fil_, txt_, "PriceMetrics", retorno.get("obs") or "")
            st.toast(f"Pedido de nova margem enviado ({txt_}). Só entra depois da aprovação do administrador.", icon=":material/send:")
        except Exception as exc:
            st.toast(f"Não foi possível enviar: {exc}", icon=":material/error:")
    if isinstance(retorno, dict) and retorno.get("ts") != st.session_state.get("_reg_ts") and retorno.get("acao") in ("sugerir", "sugerir_lote", "aceitar_sug", "rejeitar_sug", "aplicados"):
        st.session_state._reg_ts = retorno.get("ts")
        try:
            a_ = retorno["acao"]
            if a_ == "sugerir_lote":
                n_ = sg.criar_lote(retorno.get("itens") or [], usuario)
                st.toast(f"Sugestão enviada ao Pricing para {n_} filial(is).", icon=":material/send:")
            elif a_ == "sugerir":
                sg.criar(retorno, usuario)
                st.toast("Sugestão enviada ao Pricing do estado.", icon=":material/send:")
            elif a_ == "aceitar_sug":
                n_ = sg.aceitar(retorno.get("ids") or [], usuario)
                st.toast(f"{n_} sugestão(ões) do comprador aceita(s); o comprador foi avisado.", icon=":material/check_circle:")
            elif a_ == "rejeitar_sug":
                sg.rejeitar(retorno.get("id"), usuario, retorno.get("motivo", ""))
                st.toast("Sugestão rejeitada; o comprador recebeu o motivo.", icon=":material/block:")
            else:
                sg.registrar_aplicados(retorno.get("itens") or [])
        except Exception as exc:
            st.toast(f"Não foi possível gravar a sugestão: {exc}", icon=":material/error:")
    if isinstance(retorno, dict) and retorno.get("ts") != st.session_state.get("_reg_ts") and retorno.get("acao") in ("block", "desbloquear"):
        st.session_state._reg_ts = retorno.get("ts")
        try:
            if retorno["acao"] == "block":
                bk.criar(retorno["filial"], retorno["produto"], retorno.get("estado", ""), retorno.get("motivo", ""), retorno.get("observacao", ""),
                         usuario, retorno.get("preco_vencedor") or 0, retorno.get("concorrente", ""), retorno.get("data_pesquisa", ""))
                st.toast("BLOCK registrado: o item fica travado para o Pricing.", icon=":material/block:")
            else:
                alvo = next((b for b in bk.ativos() if b["id"] == retorno.get("id")
                             or (int(b["filial"]) == int(retorno.get("filial") or -1) and int(b["produto"]) == int(retorno.get("produto") or -1))), None)
                if alvo and (auth.eh_admin() or alvo.get("usuario") == usuario):
                    bk.remover(alvo["id"], usuario)
                    st.toast("BLOCK retirado.", icon=":material/lock_open:")
        except Exception as exc:
            st.toast(f"Não foi possível gravar o BLOCK: {exc}", icon=":material/error:")
    if isinstance(retorno, dict) and retorno.get("ts") != st.session_state.get("_reg_ts") and retorno.get("acao") in ("backup", "abrir_backup", "sair_backup"):
        st.session_state._reg_ts = retorno.get("ts")
        acao = retorno["acao"]
        if acao == "backup" and retorno.get("aplicados"):
            try:
                from core import sugestoes as sg_
                sg_.registrar_aplicados(retorno["aplicados"])      # preço aplicado e regra dos itens com sugestão do comprador
            except Exception:
                pass
        if acao == "backup" and not historico:
            try:
                dia = retorno.get("dia") or str(pd.Timestamp.now(tz="America/Bahia").date())
                pacote = {"dados": dados, "chave": chave, "estado": retorno.get("estado") or {}, "info": info, "filtros": f, "base": base_id}
                conteudo = gzip.compress(json.dumps(pacote, ensure_ascii=False, separators=(",", ":")).encode(), 6)
                db.salvar_backup(usuario, dia, conteudo, retorno.get("resumo") or {})
                if not retorno.get("silencioso"):
                    st.toast(f"Backup de {dia} salvo. Ficam guardados os últimos 3 dias.", icon=":material/history:")
            except Exception:
                st.toast("Não foi possível salvar o backup: crie a tabela backups_precificacao (supabase/migrations.sql).", icon=":material/error:")
        elif acao == "abrir_backup":
            alvo = next((b for b in backups if str(b.get("dia")) == str(retorno.get("dia"))), None)
            if alvo:
                st.session_state.reg_backup = alvo
                st.rerun()
        elif acao == "sair_backup":
            st.session_state.pop("reg_backup", None)
            st.rerun()
    if isinstance(retorno, dict) and retorno.get("acao") == "salvar_visao" and retorno.get("ts") != st.session_state.get("_reg_ts"):
        st.session_state._reg_ts = retorno.get("ts")
        try:
            db.salvar_visao(usuario, TELA, retorno.get("visao") or {})
            st.session_state.reg_visao = retorno.get("visao")
            st.toast("Visão salva no seu perfil. Ela abre assim sempre que você entrar.", icon=":material/bookmark_added:")
        except Exception:
            st.toast("Não foi possível salvar a visão: crie a tabela visoes_usuario no Supabase (supabase/migrations.sql).", icon=":material/error:")
