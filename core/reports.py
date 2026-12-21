"""Biblioteca de relatórios HTML (tabela `relatorios` + bucket `relatorios` no Supabase Storage)."""
from __future__ import annotations

import codecs
import gzip
import posixpath
import uuid
from datetime import datetime, timezone

import streamlit as st

from core import db

BUCKET = "relatorios"
TAMANHO_MAXIMO_MB = 300        # HTML original (limite do upload no Streamlit)
PARTE_MB = 45                  # o Supabase gratuito aceita até 50 MB por arquivo: arquivos maiores viram partes
GZIP = b"\x1f\x8b"
VISIBILIDADES = ["Todos", "Selecionados", "Admins"]
ROTULO_VISIBILIDADE = {
    "Todos": "Toda a equipe",
    "Selecionados": "Pessoas, setores ou estados",
    "Admins": "Só administradores",
}


class ErroRelatorio(RuntimeError):
    pass


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat()


@st.cache_data(ttl=600, show_spinner=False)            # publicar/editar/remover limpam o cache na hora
def listar() -> list[dict]:
    try:
        return db.sb().table("relatorios").select("*").order("criado_em", desc=True).execute().data or []
    except Exception:
        return []


def limpar_cache() -> None:
    listar.clear()
    from core import fotografia; fotografia.mudou()


def buscar(rid: str) -> dict | None:
    return next((r for r in listar() if str(r.get("id")) == str(rid)), None)


def _eh_utf8(conteudo: bytes) -> bool:
    decodificador = codecs.getincrementaldecoder("utf-8")()
    passo = 1 << 20
    try:
        for i in range(0, len(conteudo), passo):
            decodificador.decode(conteudo[i:i + passo])
        decodificador.decode(b"", final=True)
        return True
    except UnicodeDecodeError:
        return False


@st.cache_data(show_spinner=False, max_entries=2)
def compactar(conteudo: bytes) -> bytes:
    """Normaliza para UTF-8 e compacta com gzip (HTML costuma encolher de 5 a 15 vezes)."""
    if conteudo[:2] == GZIP:
        return conteudo
    if not _eh_utf8(conteudo):
        conteudo = conteudo.decode("cp1252", errors="replace").encode("utf-8")
    return gzip.compress(conteudo, compresslevel=6)


@st.cache_data(ttl=900, show_spinner=False, max_entries=6)
def baixar_compactado(caminho: str, versao: str) -> bytes:
    """Arquivo do relatório já compactado. `versao` entra só na chave do cache."""
    conteudo = db.sb().storage.from_(BUCKET).download(caminho)
    return compactar(conteudo)


def _validar_tamanho(conteudo: bytes) -> bytes:
    if len(conteudo) > TAMANHO_MAXIMO_MB * 1024 * 1024:
        raise ErroRelatorio(f"O arquivo passa de {TAMANHO_MAXIMO_MB} MB.")
    return compactar(conteudo)


def _caminhos(base: str, partes: int) -> list[str]:
    """Parte 0 usa o caminho base; as seguintes recebem o sufixo .1, .2..."""
    return [base] + [f"{base}.{i}" for i in range(1, partes)]


def _dividir(gz: bytes) -> list[bytes]:
    passo = PARTE_MB * 1024 * 1024
    return [gz[i:i + passo] for i in range(0, len(gz), passo)] or [b""]


def _assinar(base: str, partes: int, segundos: int) -> list[str]:
    links = []
    for caminho in _caminhos(base, partes):
        resp = db.sb().storage.from_(BUCKET).create_signed_url(caminho, segundos)
        url = resp.get("signedURL") or resp.get("signedUrl") or resp.get("signed_url")
        if url.startswith("/"):
            url = st.secrets["SUPABASE_URL"].rstrip("/") + "/storage/v1" + url
        links.append(url)
    return links


@st.cache_data(ttl=1800, show_spinner=False, max_entries=64)
def links_assinados(base: str, partes: int, versao: str) -> list[str]:
    """Links temporários (1 h) para o navegador baixar o arquivo direto do Supabase."""
    return _assinar(base, partes, 3600)


LINK_VALIDADE_S = 24 * 3600      # o link assinado vale 24 h
LINK_RENOVAR_S = 20 * 3600       # e só é trocado depois de 20 h na mesma sessão


def links_sessao(rel: dict) -> list[str]:
    """Links do relatório que NÃO mudam enquanto a pessoa está com ele aberto.

    Se o link mudasse a cada execução da página, o Streamlit redesenharia o quadro e o relatório
    recarregaria sozinho, perdendo os níveis e colunas abertos. Guarda até 4 relatórios por sessão.
    """
    import time
    versao = str(rel.get("atualizado_em") or rel.get("versao"))
    chave = f"{rel['id']}|{versao}"
    guarda = st.session_state.setdefault("_rel_links", {})
    item = guarda.get(chave)
    if item and time.time() - item[0] < LINK_RENOVAR_S:
        return item[1]
    links = _assinar(rel["arquivo_path"], int(rel.get("partes") or 1), LINK_VALIDADE_S)
    for antiga in [k for k in guarda if k.split("|")[0] == str(rel["id"])] + list(guarda)[:max(0, len(guarda) - 3)]:
        guarda.pop(antiga, None)
    guarda[chave] = (time.time(), links)
    return links


# ---------------------------------------------------------------- relatório entregue pelo próprio site
# O navegador baixa o relatório do servidor do site (pasta static, servida pelo Streamlit), e não do Supabase:
# o Supabase entrega cada versão no máximo uma vez ao servidor (nenhuma, se ela foi publicada por este servidor).
# Nomes com parte aleatória por processo: só quem recebeu a página do relatório conhece o endereço.
import hashlib as _hl
import os as _os
import secrets as _segredo

PASTA_STATIC = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "static", "relatorios")
_SAL = _segredo.token_hex(16)
LIMITE_STATIC = 1024 * 1024 * 1024          # a pasta não passa de 1 GB (saem os mais antigos)


def _limpar_static() -> None:
    try:
        arqs = sorted((_os.path.join(PASTA_STATIC, n) for n in _os.listdir(PASTA_STATIC)), key=_os.path.getatime)
        total = sum(_os.path.getsize(a) for a in arqs)
        for a in arqs:
            if total <= LIMITE_STATIC:
                break
            total -= _os.path.getsize(a)
            _os.remove(a)
    except OSError:
        pass


def links_servidor(rel: dict) -> list[str]:
    """Endereços /app/static/... das partes do relatório, servidos pelo site. Erro aqui: o visualizador usa o link do Supabase."""
    if not st.get_option("server.enableStaticServing"):
        raise RuntimeError("entrega pela pasta static desligada (.streamlit/config.toml)")
    v = versao_chave(rel.get("atualizado_em") or rel.get("versao"))
    _os.makedirs(PASTA_STATIC, exist_ok=True)
    links = []
    for caminho in _caminhos(rel["arquivo_path"], int(rel.get("partes") or 1)):
        nome = _nome_static(caminho, v)
        if not _os.path.exists(_os.path.join(PASTA_STATIC, nome)):
            with _trava_static(caminho):                            # duas pessoas abrindo juntas: baixa uma vez só
                if not _os.path.exists(_os.path.join(PASTA_STATIC, nome)):
                    _gravar_static(caminho, v, db.baixar_storage(BUCKET, caminho, versao=v or None))
        links.append(f"app/static/relatorios/{nome}")
    return links


_TRAVAS_STATIC: dict = {}
_TRAVA_GERAL = __import__("threading").Lock()


def _trava_static(caminho: str):
    with _TRAVA_GERAL:
        return _TRAVAS_STATIC.setdefault(caminho, __import__("threading").Lock())


def _nome_static(caminho: str, v: str) -> str:
    prefixo = _hl.sha1(caminho.encode()).hexdigest()[:16]
    return f"{prefixo}_{_hl.sha256(f'{_SAL}|{caminho}|{v}'.encode()).hexdigest()[:32]}.bin"


def _gravar_static(caminho: str, v: str, conteudo: bytes) -> None:
    _os.makedirs(PASTA_STATIC, exist_ok=True)
    nome = _nome_static(caminho, v)
    prefixo = nome.split("_")[0]
    for velho in _os.listdir(PASTA_STATIC):                         # versão anterior da mesma parte sai
        if velho.startswith(prefixo + "_") and velho != nome:
            try:
                _os.remove(_os.path.join(PASTA_STATIC, velho))
            except OSError:
                pass
    alvo = _os.path.join(PASTA_STATIC, nome)
    tmp = alvo + ".tmp"
    with open(tmp, "wb") as f:
        f.write(conteudo)
    _os.replace(tmp, alvo)
    _limpar_static()


def _semear_static(base: str, gz: bytes, versao: str) -> None:
    """Publicado por este servidor: já guarda as partes para entregar aos navegadores, sem baixar do Supabase."""
    try:
        if not st.get_option("server.enableStaticServing"):
            return
        v = versao_chave(versao)
        pedacos = _dividir(gz)
        for caminho, pedaco in zip(_caminhos(base, len(pedacos)), pedacos):
            _gravar_static(caminho, v, pedaco)
    except Exception as exc:
        print("[PriceSense] não guardou o relatório na pasta static:", repr(exc), flush=True)


# ---------------------------------------------------------------- permissões
def estados_do_usuario(valor) -> list[str]:
    """Estados gravados no usuário: 'TODOS' ou siglas separadas por ponto e vírgula (ex.: 'BA;SE')."""
    if isinstance(valor, (list, tuple)):
        return [str(x) for x in valor if x]
    return [x.strip() for x in str(valor or "").replace(",", ";").split(";") if x.strip()]


def pode_ver(rel: dict, login: str, admin: bool, setor: str | None = None, estado: str | None = None) -> bool:
    if admin or rel.get("autor_usuario") == login:
        return True
    vis = rel.get("visibilidade") or "Todos"
    if vis == "Todos":
        return True
    if vis == "Selecionados":
        if login in (rel.get("usuarios_permitidos") or []):
            return True
        setores, estados = rel.get("setores_permitidos") or [], rel.get("estados_permitidos") or []
        meus = estados_do_usuario(estado)
        no_setor = bool(setor) and setor in setores
        no_estado = bool(estados) and ("TODOS" in meus or bool(set(meus) & set(estados)))
        if setores and estados and (rel.get("combinar_publico") or "e") == "e":
            return no_setor and no_estado          # ex.: só o Comercial da BA
        return no_setor or no_estado
    return False


def pode_editar(rel: dict, login: str, admin: bool) -> bool:
    return admin or rel.get("autor_usuario") == login


def visiveis(login: str, admin: bool) -> list[dict]:
    import streamlit as _st
    setor, estado = _st.session_state.get("usuario_setor") or None, _st.session_state.get("usuario_estado") or None
    return [r for r in listar() if pode_ver(r, login, admin, setor, estado)]


# ---------------------------------------------------------------- escrita
def _enviar(caminho: str, gz: bytes) -> None:
    db.sb().storage.from_(BUCKET).upload(
        caminho, gz, {"content-type": "application/gzip", "upsert": "true", "cache-control": "60"},
    )


def versao_chave(versao) -> str:
    """Versão do arquivo como só dígitos até os segundos (o banco devolve a data com outro formato de frações)."""
    import re
    return re.sub(r"[^0-9]", "", str(versao or ""))[:14]


def _enviar_partes(base: str, gz: bytes, progresso=None, versao: str | None = None) -> int:
    pedacos = _dividir(gz)
    for i, (caminho, pedaco) in enumerate(zip(_caminhos(base, len(pedacos)), pedacos)):
        if progresso:
            progresso(i, len(pedacos))
        _enviar(caminho, pedaco)
        if versao:                         # o servidor já tem o arquivo: guarda a cópia para não baixar de volta
            db.guardar_storage_cache(BUCKET, caminho, versao_chave(versao), pedaco)
    return len(pedacos)


def _remover(caminhos: list[str]) -> None:
    if not caminhos:
        return
    try:
        db.sb().storage.from_(BUCKET).remove(caminhos)
    except Exception:
        pass


def publicar(meta: dict, conteudo: bytes, autor_login: str, autor_nome: str, progresso=None) -> str:
    gz = _validar_tamanho(conteudo)
    rid = str(uuid.uuid4())
    caminho = f"{datetime.now():%Y/%m}/{rid}.html.gz"
    agora = _agora()
    try:
        partes = _enviar_partes(caminho, gz, progresso, versao=agora)
        _semear_static(caminho, gz, agora)
    except Exception as exc:
        _remover(_caminhos(caminho, len(_dividir(gz))))
        raise ErroRelatorio(f"Não foi possível enviar o arquivo para o Storage: {exc}") from exc
    registro = {
        "id": rid, **meta, "arquivo_path": caminho, "partes": partes, "tamanho_bytes": len(conteudo),
        "autor_usuario": autor_login, "autor_nome": autor_nome, "versao": 1,
        "criado_em": agora, "atualizado_em": agora,
    }
    try:
        db.sb().table("relatorios").insert(registro).execute()
    except Exception as exc:
        _remover(_caminhos(caminho, partes))
        raise ErroRelatorio(f"Não foi possível registrar o relatório: {exc}") from exc
    limpar_cache()
    return rid


def atualizar(rel: dict, meta: dict, conteudo: bytes | None = None, progresso=None) -> None:
    campos = {**meta, "atualizado_em": _agora()}
    sobras: list[str] = []
    if conteudo is not None:
        gz = _validar_tamanho(conteudo)
        antigo, partes_antigas = rel["arquivo_path"], int(rel.get("partes") or 1)
        caminho = antigo if antigo.endswith(".gz") else posixpath.join(posixpath.dirname(antigo), f"{rel['id']}.html.gz")
        try:
            partes = _enviar_partes(caminho, gz, progresso, versao=campos["atualizado_em"])
            _semear_static(caminho, gz, campos["atualizado_em"])
        except Exception as exc:
            raise ErroRelatorio(f"Não foi possível enviar o novo arquivo: {exc}") from exc
        novos = set(_caminhos(caminho, partes))
        sobras = [c for c in _caminhos(antigo, partes_antigas) if c not in novos]
        campos["arquivo_path"] = caminho
        campos["partes"] = partes
        campos["tamanho_bytes"] = len(conteudo)
    try:
        db.sb().table("relatorios").update(campos).eq("id", rel["id"]).execute()
    except Exception as exc:
        raise ErroRelatorio(f"Não foi possível salvar as alterações: {exc}") from exc
    _remover(sobras)
    links_assinados.clear()
    limpar_cache()


def excluir(rel: dict) -> None:
    _remover(_caminhos(rel["arquivo_path"], int(rel.get("partes") or 1)))
    db.sb().table("relatorios").delete().eq("id", rel["id"]).execute()
    limpar_cache()


def registrar_visualizacao(rel: dict) -> None:
    chave = f"_visto_{rel['id']}"
    if st.session_state.get(chave):
        return
    st.session_state[chave] = True
    try:
        db.sb().rpc("incrementar_visualizacao", {"rid": rel["id"]}).execute()
    except Exception:
        pass


def categorias() -> list[str]:
    return sorted({(r.get("categoria") or "Geral") for r in listar()})


# ---------------------------------------------------------------- favoritos e recentes (por usuário)
def preferencias(login: str) -> dict[str, dict]:
    """{id do relatório: {"favorito": bool, "ultimo_acesso": iso}} do usuário. Vazio se a tabela não existir."""
    try:
        dados = db.sb().table("relatorios_usuario").select("*").eq("usuario", login).execute().data or []
    except Exception:
        return {}
    return {str(r["relatorio_id"]): r for r in dados}


def _gravar_preferencia(login: str, rid: str, campos: dict) -> None:
    db.sb().table("relatorios_usuario").upsert(
        {"usuario": login, "relatorio_id": rid, **campos}, on_conflict="usuario,relatorio_id").execute()


def marcar_acesso(login: str, rid: str) -> None:
    if st.session_state.get("_ultimo_relatorio_aberto") == rid:
        return
    st.session_state._ultimo_relatorio_aberto = rid
    try:
        _gravar_preferencia(login, rid, {"ultimo_acesso": _agora()})
    except Exception:
        pass


def definir_favorito(login: str, rid: str, favorito: bool) -> None:
    try:
        _gravar_preferencia(login, rid, {"favorito": favorito})
    except Exception as exc:
        raise ErroRelatorio("Não foi possível salvar o favorito. Confira se a tabela relatorios_usuario "
                            "existe no Supabase (supabase/migrations.sql).") from exc


def baixar_conteudo(rel: dict) -> bytes:
    """Arquivo inteiro do relatório (partes juntadas), ainda compactado se foi publicado assim."""
    v = versao_chave(rel.get("atualizado_em") or rel.get("versao")) or None
    partes = [db.baixar_storage(BUCKET, c, versao=v) for c in _caminhos(rel["arquivo_path"], int(rel.get("partes") or 1))]
    return b"".join(partes)
