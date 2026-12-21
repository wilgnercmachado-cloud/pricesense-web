"""Relatórios: publicar e gerenciar relatórios HTML."""
from __future__ import annotations

import streamlit as st

from core import auth, db, reports, state
from ui import components as ui

NOVA = "Nova categoria"


UFS = ["AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"]


def _setores() -> list[str]:
    try:
        return sorted({str(u.get("setor")).strip() for u in db.listar_usuarios() if u.get("setor")})
    except Exception:
        return []


def _usuarios_aprovados() -> dict[str, str]:
    """{login: nome}, em ordem alfabética de nome."""
    try:
        aprovados = [u for u in db.listar_usuarios() if u.get("status") == "Aprovado"]
    except Exception:
        return {}
    return {u["usuario"]: (u.get("nome") or u["usuario"]) for u in sorted(aprovados, key=lambda u: (u.get("nome") or u["usuario"]).lower())}


def _formulario(rel: dict | None) -> None:
    editando = rel is not None
    sufixo = rel["id"] if editando else "novo"
    login, admin = st.session_state.usuario_login, auth.eh_admin()

    with st.container(border=True, key=f"psc_pub_form_{sufixo[:8]}"):
        esq, dir_ = st.columns([1.15, 1], gap="large")
        with esq:
            ui.secao("Sobre o relatório")
            titulo = st.text_input("Título", value=rel.get("titulo", "") if editando else "", max_chars=120, key=f"pub_tit_{sufixo}")
            descricao = st.text_area("Descrição", value=(rel.get("descricao") or "") if editando else "", height=96, max_chars=600,
                                     placeholder="O que o relatório mostra e para quem ele é útil.", key=f"pub_desc_{sufixo}")
            existentes = reports.categorias()
            atual = (rel.get("categoria") or "Geral") if editando else None
            opcoes = sorted(set(existentes + ([atual] if atual else []) + ["Geral"])) + [NOVA]
            c1, c2 = st.columns(2)
            escolha = c1.selectbox("Categoria", opcoes, index=opcoes.index(atual) if atual in opcoes else opcoes.index("Geral"),
                                   key=f"pub_cat_{sufixo}")
            categoria = c2.text_input("Nome da nova categoria", key=f"pub_catnova_{sufixo}") if escolha == NOVA else escolha
            tags_txt = st.text_input("Tags", value=", ".join(rel.get("tags") or []) if editando else "",
                                     placeholder="Separe por vírgula: hortifruti, Bahia, semanal", key=f"pub_tags_{sufixo}")

        with dir_:
            ui.secao("Quem pode ver")
            vis_atual = (rel.get("visibilidade") or "Todos") if editando else "Todos"
            visibilidade = st.radio("Visibilidade", reports.VISIBILIDADES, index=reports.VISIBILIDADES.index(vis_atual),
                                    format_func=reports.ROTULO_VISIBILIDADE.get, label_visibility="collapsed", key=f"pub_vis_{sufixo}")
            permitidos: list[str] = []
            setores: list[str] = []
            estados: list[str] = []
            combinar = "e"
            if visibilidade == "Selecionados":
                pessoas = _usuarios_aprovados()
                permitidos = st.multiselect("Pessoas com acesso", list(pessoas), format_func=lambda u: pessoas.get(u, u),
                                            default=[u for u in (rel.get("usuarios_permitidos") or []) if u in pessoas] if editando else [],
                                            placeholder="Busque pelo nome", key=f"pub_users_{sufixo}")
                setores = st.multiselect("Setores", _setores(), default=[x for x in (rel.get("setores_permitidos") or []) if x in _setores()] if editando else [],
                                         placeholder="Todos os usuários destes setores", key=f"pub_set_{sufixo}")
                from views.regular import estados_atuacao
                ufs = estados_atuacao() or UFS
                estados = st.multiselect("Estados", ufs, default=[x for x in (rel.get("estados_permitidos") or []) if x in ufs] if editando else [],
                                         placeholder="Todos os usuários destes estados", key=f"pub_uf_{sufixo}")
                combinar = "e"
                if setores and estados:
                    combinar = st.radio("Quem vê", ["e", "ou"], horizontal=True, key=f"pub_comb_{sufixo}",
                                        index=0 if (rel.get("combinar_publico") or "e") == "e" or not editando else 1,
                                        format_func=lambda x: "Setor E estado (ex.: Comercial da BA)" if x == "e" else "Setor OU estado")
            destaque = False
            if admin:
                destaque = st.toggle("Destacar no topo da biblioteca", value=bool(rel.get("destaque")) if editando else False,
                                     key=f"pub_dest_{sufixo}")

            ui.secao("Arquivo" if not editando else "Substituir arquivo",
                     None if not editando else f"Atualizado em {ui.data_hora(rel.get('atualizado_em'))}. Envie um novo HTML só se quiser trocar o conteúdo.")
            fonte = st.segmented_control("Origem", ["Enviar arquivo", "Colar código"], default="Enviar arquivo", required=True,
                                         key=f"pub_fonte_{sufixo}", label_visibility="collapsed")
            conteudo: bytes | None = None
            if fonte == "Enviar arquivo":
                arq = st.file_uploader(f"Arquivo HTML (até {reports.TAMANHO_MAXIMO_MB} MB)", type=["html", "htm"], key=f"pub_arq_{sufixo}")
                if arq:
                    conteudo = arq.getvalue()
            else:
                codigo = st.text_area("Código HTML", height=150, placeholder="<!doctype html>…", key=f"pub_cod_{sufixo}")
                if codigo.strip():
                    conteudo = codigo.encode("utf-8")

    if conteudo:
        mb = len(conteudo) / 1024 / 1024
        if mb > 40:
            st.caption(f"Arquivo de {f'{mb:.0f}'} MB: a pré-visualização fica disponível depois de publicar.")
        elif st.toggle(f"Pré-visualizar ({f'{mb:.1f}'.replace('.', ',')} MB)", key=f"pub_prev_{sufixo}"):
            with st.spinner("Compactando para a pré-visualização"):
                gz = reports.compactar(conteudo)
            ui.relatorio_html(gz, 560, barra=False)

    erros = []
    if not titulo.strip():
        erros.append("o título")
    if not (categoria or "").strip():
        erros.append("a categoria")
    if not editando and not conteudo:
        erros.append("o arquivo HTML")
    if visibilidade == "Selecionados" and not (permitidos or setores or estados):
        erros.append("ao menos uma pessoa, setor ou estado com acesso")

    from core import limite_consumo as _lc
    if _lc.bloqueado():
        st.info(_lc.aviso() + " Ao publicar com arquivo, o relatório vai para a aprovação do administrador.", icon=":material/lock:")
    c1, c2, _ = st.columns([1, 1, 2])
    rotulo = "Salvar alterações" if editando else "Publicar relatório"
    clicou = c1.button(rotulo, type="primary", width="stretch", icon=":material/publish:", key=f"pub_ok_{sufixo}")
    if editando and c2.button("Cancelar edição", width="stretch", key="pub_cancelar"):
        st.query_params.clear()
        st.rerun()
    if clicou and erros:
        st.error("Para publicar, falta " + ", ".join(erros) + ".", icon=":material/error:")
    elif clicou:
        meta = {
            "titulo": titulo.strip(), "descricao": descricao.strip(), "categoria": categoria.strip(),
            "tags": [t.strip() for t in tags_txt.split(",") if t.strip()][:12],
            "visibilidade": visibilidade, "usuarios_permitidos": permitidos,
            "setores_permitidos": setores if visibilidade == "Selecionados" else [],
            "estados_permitidos": estados if visibilidade == "Selecionados" else [],
            "combinar_publico": combinar,
            "destaque": destaque if admin else bool(rel.get("destaque")) if editando else False,
        }
        from core import limite_consumo as lc
        if conteudo and lc.bloqueado():            # trava de consumo: vai para a aprovação do administrador
            from core import aprovacoes as ap
            try:
                with st.spinner("Enviando para a aprovação do administrador"):
                    pacote = ap.empacotar([("relatorio.html", conteudo)],
                                          {"meta": meta, "nome": st.session_state.get("usuario_logado") or login, "rel_id": rel["id"] if editando else None})
                    ap.enviar("relatorio", login, meta["titulo"], pacote, {"MB do HTML": round(len(conteudo) / 1024 / 1024, 1)})
            except Exception as exc:
                st.error(f"Não foi possível enviar para aprovação: {exc}.", icon=":material/error:")
                return
            st.success("O consumo do Supabase hoje passou do limite de segurança, então o relatório foi para a aprovação do administrador. "
                       "Você recebe uma notificação quando ele aprovar.", icon=":material/pending:")
            return
        try:
            barra = st.progress(0, text="Compactando o arquivo")

            def _progresso(i: int, total: int) -> None:
                barra.progress(int(100 * i / total), text=f"Enviando parte {i + 1} de {total}" if total > 1 else "Enviando o arquivo")

            if editando:
                reports.atualizar(rel, meta, conteudo, progresso=_progresso)
                rid = rel["id"]
            else:
                rid = reports.publicar(meta, conteudo, login, st.session_state.usuario_logado, progresso=_progresso)
            barra.progress(100, text="Pronto")
        except reports.ErroRelatorio as exc:
            st.error(str(exc), icon=":material/error:")
            return
        st.toast("Alterações salvas." if editando else "Relatório publicado.", icon=":material/check_circle:")
        st.switch_page(state.paginas()["biblioteca"], query_params={"r": rid})


@st.dialog("Excluir relatório")
def _confirmar_exclusao(rel: dict) -> None:
    st.write(f"**{rel.get('titulo')}** será removido da biblioteca e o arquivo será apagado. Isso não pode ser desfeito.")
    c1, c2 = st.columns(2)
    if c1.button("Excluir", type="primary", width="stretch"):
        try:
            reports.excluir(rel)
            st.toast("Relatório excluído.", icon=":material/delete:")
        except Exception as exc:
            st.error(f"Não foi possível excluir: {exc}")
            return
        st.rerun()
    if c2.button("Cancelar", width="stretch"):
        st.rerun()


def _gerenciar() -> None:
    login, admin = st.session_state.usuario_login, auth.eh_admin()
    meus = [r for r in reports.listar() if reports.pode_editar(r, login, admin)]
    if not meus:
        ui.vazio("Você ainda não publicou relatórios", "Use a aba Novo relatório para enviar o primeiro.")
        return
    st.caption("Administradores veem todos os relatórios." if admin else "Relatórios publicados por você.")
    with st.container(border=True, key="psc_pub_lista"):
        for rel in meus:
            c1, c2, c3, c4 = st.columns([3, 1.1, 0.8, 0.8], vertical_alignment="center")
            c1.markdown(f"**{rel.get('titulo')}**  \n<span style='color:var(--ps-muted);font-size:.85rem'>"
                        f"{ui.esc(rel.get('categoria') or 'Geral')}, atualizado em {ui.data_hora(rel.get('atualizado_em'))}</span>", unsafe_allow_html=True)
            c2.caption(f"{ui.numero(rel.get('visualizacoes'))} visualizações")
            if c3.button("Editar", key=f"ger_ed_{rel['id']}", width="stretch"):
                st.query_params["editar"] = rel["id"]
                st.rerun()
            if c4.button("Excluir", key=f"ger_ex_{rel['id']}", width="stretch"):
                _confirmar_exclusao(rel)


def render() -> None:
    if not auth.pode_publicar():
        ui.cabecalho("Publicar relatório")
        ui.vazio("Sem permissão para publicar", "Peça a um administrador a permissão Publicar Relatórios.")
        return

    editar_id = st.query_params.get("editar")
    rel = reports.buscar(editar_id) if editar_id else None
    if rel and not reports.pode_editar(rel, st.session_state.usuario_login, auth.eh_admin()):
        rel = None

    if rel:
        ui.cabecalho("Editar relatório", rel.get("titulo"))
        _formulario(rel)
        return

    ui.cabecalho("Publicar relatório", "Envie um arquivo HTML para a biblioteca: gerado em Python ou Plotly, Excel salvo como página da web ou feito à mão.")
    aba_novo, aba_gerenciar = st.tabs(["Novo relatório", "Gerenciar publicados"])
    with aba_novo:
        _formulario(None)
    with aba_gerenciar:
        _gerenciar()
