"""Aplicativo para PC: pasta dos dados, primeiro administrador e importação das tabelas exportadas do Supabase."""
from __future__ import annotations

import io
import json
import os
import re

import pandas as pd
import streamlit as st

from core import auth, db
from ui import components as ui


def pasta_ok() -> bool:
    try:
        return os.path.isdir(db.pasta_local())
    except Exception:
        return False


def escolher_pasta() -> None:
    ui.cabecalho("Pasta dos dados", "Escolha onde o PriceSense guarda as bases deste computador.")
    pasta = st.text_input("Pasta", value=db.PASTA_PADRAO)
    if st.button("Usar esta pasta", type="primary"):
        try:
            os.makedirs(os.path.join(pasta, "banco"), exist_ok=True)
            os.makedirs(os.path.join(pasta, "arquivos"), exist_ok=True)
            db.salvar_pasta_local(pasta)
            st.rerun()
        except OSError as exc:
            st.error(f"Não foi possível usar essa pasta: {exc}")


def sem_usuarios() -> bool:
    try:
        return not (db.sb().table("usuarios").select("usuario").limit(1).execute().data or [])
    except Exception:
        return True


def primeiro_admin() -> None:
    """Primeiro uso do programa: cria o administrador deste computador (ou traz os usuários do site por CSV)."""
    _, meio, _ = st.columns([1, 1.3, 1])
    with meio:
        st.markdown("### Bem-vindo ao PriceSense")
        st.caption("Primeiro uso neste computador: crie o administrador. Os dados ficam só neste notebook, em "
                   f"{db.pasta_local()}.")
        with st.form("pc_admin"):
            nome = st.text_input("Seu nome")
            login = st.text_input("Usuário (para entrar)")
            s1 = st.text_input("Senha", type="password")
            s2 = st.text_input("Confirme a senha", type="password")
            ok = st.form_submit_button("Criar administrador", type="primary", width="stretch")
        if ok:
            if not nome.strip() or not login.strip() or len(s1) < 6:
                st.error("Preencha nome e usuário, e use uma senha com pelo menos 6 caracteres.")
            elif s1 != s2:
                st.error("As senhas não conferem.")
            else:
                db.inserir_usuario({"usuario": login.strip(), "senha": auth.gerar_hash(s1), "nome": nome.strip(), "cargo": "",
                                    "matricula": "", "status": "Aprovado", "is_admin": True, "permissoes": auth.TODAS_PERMISSOES})
                db.sb().gravar()
                st.success("Administrador criado. Entre com o usuário e a senha.")
                st.rerun()
        with st.expander("Já tenho os dados do site (CSV exportados do Supabase)", icon=":material/upload:"):
            importar_csv()


# ---------------------------------------------------------------- tabelas do site (CSV exportados do Supabase)



def _tabela_do_arquivo(nome: str) -> str:
    """lojas_rows.csv (exportação do Supabase) → lojas."""
    base = os.path.splitext(os.path.basename(nome))[0].lower()
    base = re.sub(r"(_rows)?(\s*\(\d+\))?$", "", base).strip()
    return re.sub(r"[^\w]", "_", base)


def _valor(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v)
    if s == "":
        return None
    if s in ("true", "false"):
        return s == "true"
    if s[:1] in "[{":
        try:
            return json.loads(s)
        except ValueError:
            return s
    if re.fullmatch(r"-?(0|[1-9]\d{0,17})", s):
        return int(s)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", s):
        return float(s)
    return s


def importar_csv() -> None:
    st.caption("No Supabase, abra cada tabela no Table Editor e use Export > Export table as CSV. Envie aqui os arquivos: "
               "o nome do arquivo diz a tabela (ex.: lojas_rows.csv vai para lojas). A tabela enviada substitui a deste "
               "computador. Com a tabela usuarios, a equipe entra com as mesmas senhas do site.")
    arqs = st.file_uploader("Arquivos CSV", type=["csv"], accept_multiple_files=True, key="pc_csv")
    if arqs and st.button("Importar", type="primary", key="pc_csv_ok"):
        feitos = []
        for a in arqs:
            tabela = _tabela_do_arquivo(a.name)
            try:
                df = pd.read_csv(io.BytesIO(a.getvalue()), dtype=str, keep_default_na=False)
                linhas = [{c: _valor(v) for c, v in r.items()} for r in df.to_dict("records")]
                n = db.sb().substituir(tabela, linhas)
                feitos.append(f"{tabela}: {n:,} linhas".replace(",", "."))
            except Exception as exc:
                st.error(f"{a.name}: não foi possível importar ({exc}).")
        if feitos:
            st.cache_data.clear()
            from core import fotografia
            fotografia.mudou()
            st.success("Importado: " + "; ".join(feitos))


def painel_dados() -> None:
    """Administração > Sistema no programa: onde estão os dados e importação das tabelas do site."""
    st.markdown("##### Dados deste computador")
    st.caption(f"Pasta: {db.pasta_local()}")
    try:
        tabs = db.sb().tabelas()
    except Exception:
        tabs = {}
    if tabs:
        st.dataframe({"Tabela": list(tabs), "Linhas": list(tabs.values())}, hide_index=True, width="stretch")
    else:
        st.caption("Nenhuma tabela gravada ainda.")
    st.markdown("##### Trazer tabelas do site")
    importar_csv()
