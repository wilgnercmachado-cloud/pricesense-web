"""Fotografia dos dados: o site NÃO fica consultando o banco de tempos em tempos.

Tudo o que vem do Supabase fica guardado no servidor (cache compartilhado por todas as pessoas). Só um envio novo
de base troca a fotografia: HTML do GMAT, pesquisa 1067, PDV 1082, cadastro de produtos, preço target (aprovação,
flags e programação), trava mínima, regras de margem e proporções. Quem grava chama mudou(); a conferência de cada
tela compara o número guardado aqui na memória do servidor (sem ir ao banco) e, se mudou, refaz a tela sozinha.
"""
from __future__ import annotations

import threading

import streamlit as st

_TRAVA = threading.Lock()


@st.cache_resource(show_spinner=False)
def _estado() -> dict:
    return {"n": 0}


def versao() -> int:
    return _estado()["n"]


def mudou() -> None:
    """Chamado depois de gravar um envio novo de base: todas as telas abertas refazem com a fotografia nova."""
    with _TRAVA:
        _estado()["n"] += 1
