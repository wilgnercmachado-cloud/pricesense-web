"""Acesso ao Supabase e dados de apoio (com cache)."""
from __future__ import annotations

import pandas as pd
import streamlit as st


class ConfigError(RuntimeError):
    """Credenciais ausentes em st.secrets."""


def _gravar_sem_resposta() -> None:
    """Gravações (inserir, atualizar, upsert, apagar) passam a NÃO devolver a linha gravada.

    Por padrão o Supabase devolve a linha inteira depois de cada gravação: o pulso de presença (1 por minuto por
    pessoa) trazia de volta a linha do usuário com a foto, e o ao vivo trazia de volta o retrato inteiro da mesa a
    cada publicação. Nenhum ponto do site usa essa resposta, então ela só gastava a cota de tráfego.
    Quem precisar da linha pode pedir com returning=ReturnMethod.representation.
    """
    try:
        from postgrest import ReturnMethod
        from postgrest._sync.request_builder import SyncRequestBuilder as _RB
    except Exception:
        return
    for nome in ("insert", "update", "upsert", "delete"):
        original = getattr(_RB, nome, None)
        if original is None or getattr(original, "_ps_sem_resposta", False):
            continue

        def sem_resposta(self, *a, _orig=original, **k):
            k.setdefault("returning", ReturnMethod.minimal)
            return _orig(self, *a, **k)

        sem_resposta._ps_sem_resposta = True
        setattr(_RB, nome, sem_resposta)


@st.cache_resource(show_spinner=False)
def _criar_cliente(url: str, key: str):
    _gravar_sem_resposta()
    from supabase import create_client
    try:
        from supabase import ClientOptions
        return create_client(url, key, options=ClientOptions(storage_client_timeout=300, postgrest_client_timeout=60))
    except Exception:
        return create_client(url, key)


# ---------------------------------------------------------------- aplicativo para PC (banco em pasta)
import json as _json
import os as _os_cfg

ARQ_CONFIG = _os_cfg.path.join(_os_cfg.environ.get("APPDATA") or _os_cfg.path.expanduser("~"), "PriceSense", "config.json")


class PastaNaoConfigurada(RuntimeError):
    """Aplicativo para PC sem a pasta compartilhada escolhida."""


def modo_local() -> bool:
    """True no aplicativo para PC (o atalho PriceSense.bat liga PRICESENSE_LOCAL=1)."""
    return _os_cfg.environ.get("PRICESENSE_LOCAL", "") == "1"


PASTA_PADRAO = _os_cfg.path.join(_os_cfg.path.expanduser("~"), "PriceSense")


def pasta_local() -> str:
    """Pasta dos dados no PC: a do config.json, se houver; senão C:\\Users\\<usuário>\\PriceSense (criada na hora)."""
    try:
        with open(ARQ_CONFIG, encoding="utf-8") as f:
            escolhida = str(_json.load(f).get("pasta") or "")
        if escolhida:
            return escolhida
    except (OSError, ValueError):
        pass
    for sub in ("banco", "arquivos"):
        _os_cfg.makedirs(_os_cfg.path.join(PASTA_PADRAO, sub), exist_ok=True)
    return PASTA_PADRAO


def salvar_pasta_local(pasta: str) -> None:
    _os_cfg.makedirs(_os_cfg.path.dirname(ARQ_CONFIG), exist_ok=True)
    with open(ARQ_CONFIG, "w", encoding="utf-8") as f:
        _json.dump({"pasta": pasta}, f, ensure_ascii=False, indent=2)
    _cliente_local.clear()


@st.cache_resource(show_spinner=False)
def _cliente_local(pasta: str):
    from core import local_store
    return local_store.Cliente(pasta)


def get_client():
    if modo_local():
        pasta = pasta_local()
        if not pasta or not _os_cfg.path.isdir(pasta):
            raise PastaNaoConfigurada("Escolha a pasta compartilhada do PriceSense.")
        return _cliente_local(pasta)
    try:
        url = st.secrets["SUPABASE_URL"]
        key = st.secrets["SUPABASE_KEY"]
    except Exception as exc:  # arquivo de secrets ausente ou chave faltando
        raise ConfigError("SUPABASE_URL e SUPABASE_KEY não estão configurados em st.secrets.") from exc
    from core import trafego
    return trafego.Rastreado(_criar_cliente(url, key))          # mede o tráfego de cada resposta (core/trafego.py)


def sb():
    return get_client()


# ---------------------------------------------------------------- lojas e mídia
@st.cache_data(ttl=3600, show_spinner=False)
def estados() -> list[str]:
    try:
        dados = sb().table("lojas").select("estado").execute().data
        return sorted({r["estado"] for r in dados if r.get("estado")})
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def diretores(estados_sel: tuple[str, ...]) -> list[str]:
    if not estados_sel:
        return []
    try:
        dados = sb().table("lojas").select("diretor").in_("estado", list(estados_sel)).execute().data
        return sorted({r["diretor"] for r in dados if r.get("diretor")})
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def filiais(estados_sel: tuple[str, ...], diretores_sel: tuple[str, ...]) -> list[str]:
    if not estados_sel:
        return []
    try:
        query = sb().table("lojas").select("filial").in_("estado", list(estados_sel))
        if diretores_sel:
            query = query.in_("diretor", list(diretores_sel))
        return sorted({r["filial"] for r in query.execute().data if r.get("filial")})
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def tipos_midia() -> list[str]:
    try:
        dados = sb().table("tipo_ofertas").select("tipo_preço").execute().data
        return sorted({r["tipo_preço"] for r in dados if r.get("tipo_preço")})
    except Exception:
        return []


@st.cache_data(ttl=600, show_spinner=False)
def clusters() -> pd.DataFrame:
    try:
        resp = sb().table("filial-cluster").select("*").execute()
        if resp.data:
            return pd.DataFrame(resp.data)
    except Exception:
        pass
    return pd.DataFrame(columns=["CLUSTER", "ID FILIAL"])


@st.cache_data(ttl=600, show_spinner=False)
def mapa_lojas() -> dict[str, str]:
    try:
        dados = sb().table("lojas").select("filial").execute().data
        return {str(r["filial"]).split("-")[0].strip(): str(r["filial"]) for r in dados}
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def dim_empresa_conc() -> pd.DataFrame:
    try:
        return pd.DataFrame(sb().table("dim_empresa_concorrente").select("*").execute().data)
    except Exception:
        return pd.DataFrame()


def buscar_produtos(codigos: list[int]) -> list[dict]:
    dados: list[dict] = []
    for i in range(0, len(codigos), 300):
        lote = codigos[i:i + 300]
        try:
            resp = (sb().table("dim_produto")
                    .select("id_produto, id_fornecedor, categoria_comercial")
                    .in_("id_produto", lote).execute())
            if resp.data:
                dados.extend(resp.data)
        except Exception:
            pass
    return dados


def buscar_fornecedores(ids: list[int]) -> list[dict]:
    dados: list[dict] = []
    for i in range(0, len(ids), 300):
        lote = ids[i:i + 300]
        try:
            resp = (sb().table("dim_fornecedor")
                    .select("id_fornecedor, nome_grupo_empresarial")
                    .in_("id_fornecedor", lote).execute())
            if resp.data:
                dados.extend(resp.data)
        except Exception:
            pass
    return dados


# ---------------------------------------------------------------- usuários
def buscar_usuario(login: str) -> dict | None:
    dados = sb().table("usuarios").select("*").eq("usuario", login).execute().data
    return dados[0] if dados else None


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def pendentes() -> list[dict]:
    """Pedidos de acesso: guardados no servidor, relidos quando alguém pede acesso ou o administrador decide."""
    return sb().table("usuarios").select("usuario, nome").eq("status", "Pendente").execute().data or []


COLUNAS_USUARIO_LISTA = ("usuario, nome, cargo, status, is_admin, permissoes, setor, estado, "
                         "ultimo_acesso, ultima_atividade, acessos_dia, acessos_data")


def listar_usuarios() -> list[dict]:
    """Todos os usuários SEM foto de perfil e sem senha: a foto (imagem inteira) de cada pessoa ia junto a cada
    atualização do chat e da Administração, e era um dos maiores gastos de tráfego. A foto só vem no login."""
    try:
        return sb().table("usuarios").select(COLUNAS_USUARIO_LISTA).execute().data or []
    except Exception:
        dados = sb().table("usuarios").select("*").execute().data or []
        return [{k: v for k, v in u.items() if k not in ("foto_perfil", "senha")} for u in dados]


_CAMPOS_PRESENCA = {"ultimo_acesso", "ultima_atividade", "acessos_dia", "acessos_data"}


def atualizar_usuario(login: str, campos: dict) -> None:
    sb().table("usuarios").update(campos).eq("usuario", login).execute()
    if set(campos) - _CAMPOS_PRESENCA:          # mudou cadastro/status: a lista de pedidos de acesso é refeita
        pendentes.clear()


def inserir_usuario(registro: dict) -> None:
    sb().table("usuarios").insert(registro).execute()
    pendentes.clear()


# ---------------------------------------------------------------- clusters
@st.cache_data(ttl=600, show_spinner=False)
def lojas_lista() -> list[dict]:
    """Filiais da tabela lojas: [{"id": "500", "nome": "500 - Paralela BA", "estado": "BA"}], ordenadas pelo ID."""
    try:
        dados = sb().table("lojas").select("*").execute().data or []
    except Exception:
        return []
    out, vistos = [], set()
    for r in dados:
        nome = str(r.get("filial") or "").strip()
        fid = nome.split("-")[0].strip()
        if not fid or fid in vistos:
            continue
        vistos.add(fid)
        out.append({"id": fid, "nome": nome, "estado": str(r.get("estado") or "").strip().upper()})
    return sorted(out, key=lambda x: (int(x["id"]) if x["id"].isdigit() else 10 ** 9, x["id"]))


def cadastrar_cluster(cluster: str, filiais: list[str]) -> int:
    """Soma o cluster novo à tabela filial-cluster (uma linha por filial). Não apaga nem repete o que já existe."""
    from core import promo_engine as pe
    nome = str(cluster).strip()
    existentes = {(pe.chave_cluster(r.get("CLUSTER")), pe._texto_id(r.get("ID FILIAL")))
                  for r in (sb().table("filial-cluster").select("*").execute().data or [])}
    novos = []
    for f in dict.fromkeys(str(x).strip() for x in filiais if str(x).strip()):
        if (pe.chave_cluster(nome), f) in existentes:
            continue
        novos.append({"CLUSTER": nome, "ID FILIAL": int(f) if f.isdigit() else f})
    if novos:
        sb().table("filial-cluster").insert(novos).execute()
    clusters.clear()
    return len(novos)


def solicitar_cluster(cluster: str, id_filial: str, solicitante: str) -> None:
    sb().table("solicitacoes_cluster").insert({
        "cluster": cluster, "id_filial": id_filial,
        "status": "Pendente", "solicitante": solicitante,
    }).execute()


def listar_solicitacoes_cluster() -> list[dict]:
    try:
        return sb().table("solicitacoes_cluster").select("*").eq("status", "Pendente").execute().data or []
    except Exception:
        return []


def aprovar_cluster(solicitacao: dict) -> None:
    id_filial = str(solicitacao["id_filial"]).strip()
    valor_filial = int(id_filial) if id_filial.isdigit() else id_filial
    sb().table("filial-cluster").insert({"CLUSTER": solicitacao["cluster"], "ID FILIAL": valor_filial}).execute()
    sb().table("solicitacoes_cluster").update({"status": "Aprovado"}).eq("id", solicitacao["id"]).execute()
    clusters.clear()


def recusar_cluster(solicitacao: dict) -> None:
    sb().table("solicitacoes_cluster").update({"status": "Recusado"}).eq("id", solicitacao["id"]).execute()


# ---------------------------------------------------------------- visões salvas por usuário
def carregar_visao(usuario: str, tela: str) -> dict | None:
    try:
        dados = sb().table("visoes_usuario").select("visao").eq("usuario", usuario).eq("tela", tela).execute().data
        return dados[0]["visao"] if dados else None
    except Exception:
        return None


def salvar_visao(usuario: str, tela: str, visao: dict) -> None:
    from datetime import datetime, timezone
    sb().table("visoes_usuario").upsert({"usuario": usuario, "tela": tela, "visao": visao,
                                         "atualizado_em": datetime.now(timezone.utc).isoformat()},
                                        on_conflict="usuario,tela").execute()


@st.cache_data(ttl=3600, show_spinner=False)
def lojas_completas() -> list[list[str]]:
    """[estado, diretor, filial] de todas as lojas (para o Preço Bot filtrar no navegador)."""
    try:
        dados = sb().table("lojas").select("estado, diretor, filial").execute().data or []
        return sorted({(str(r.get("estado") or ""), str(r.get("diretor") or ""), str(r.get("filial") or "")) for r in dados if r.get("filial")})
    except Exception:
        return []


# ---------------------------------------------------------------- histórico de encartes (Pricing Promo)
def campanhas_historico() -> list[dict]:
    try:
        return sb().table("encartes_campanhas").select("*").order("inicio", desc=True).execute().data or []
    except Exception:
        return []


def salvar_campanhas(campanhas: list[dict], itens: list[list], status: str, usuario: str) -> None:
    from datetime import datetime, timezone
    agora = datetime.now(timezone.utc).isoformat()
    linhas = [{"campanha": c["campanha"], "inicio": c.get("inicio") or None, "fim": c.get("fim") or None, "itens": int(c.get("itens") or 0),
               "filiais": int(c.get("filiais") or 0), "status": status, "atualizado_em": agora, "atualizado_por": usuario} for c in campanhas]
    if linhas:
        sb().table("encartes_campanhas").upsert(linhas, on_conflict="campanha").execute()
    regs = [{"campanha": c, "filial": str(f), "produto": str(p), "preco": float(pr), "inicio": ini or None, "fim": fim or None}
            for c, f, p, pr, ini, fim in itens]
    vistos, unicos = set(), []
    for r in regs:
        k = (r["campanha"], r["filial"], r["produto"], r["inicio"])
        if k not in vistos:
            vistos.add(k); unicos.append(r)
    for i in range(0, len(unicos), 1000):
        sb().table("encartes_itens").upsert(unicos[i:i + 1000], on_conflict="campanha,filial,produto,inicio").execute()


# ---------------------------------------------------------------- backup da precificação (PriceMetrics), 3 dias por usuário
def _slug(usuario: str) -> str:
    import re
    return re.sub(r"[^a-z0-9_.-]", "_", (usuario or "anon").lower())


def listar_backups(usuario: str) -> list[dict]:
    try:
        return (sb().table("backups_precificacao").select("dia, criado_em, resumo, caminho").eq("usuario", usuario)
                .order("dia", desc=True).execute().data or [])
    except Exception:
        return []


def salvar_backup(usuario: str, dia: str, conteudo: bytes, resumo: dict, manter: int = 3) -> None:
    """Grava a precificação do dia (substitui a do mesmo dia) e mantém só os últimos `manter` dias do usuário."""
    from datetime import datetime, timezone
    caminho = f"backups/{_slug(usuario)}/{dia}.json.gz"
    sb().storage.from_("relatorios").upload(caminho, conteudo, {"content-type": "application/gzip", "upsert": "true"})
    sb().table("backups_precificacao").upsert({"usuario": usuario, "dia": dia, "criado_em": datetime.now(timezone.utc).isoformat(),
                                               "resumo": resumo, "caminho": caminho}, on_conflict="usuario,dia").execute()
    antigos = listar_backups(usuario)[manter:]
    for b in antigos:
        try:
            sb().storage.from_("relatorios").remove([b["caminho"]])
        except Exception:
            pass
        sb().table("backups_precificacao").delete().eq("usuario", usuario).eq("dia", b["dia"]).execute()


def ler_backup(caminho: str) -> bytes:
    return sb().storage.from_("relatorios").download(caminho)


# ---------------------------------------------------------------- downloads do Storage com cópia em disco
# O plano gratuito do Supabase limita o tráfego de saída (egress). Arquivos baixados pelo servidor ficam numa
# cópia em disco: só são baixados de novo quando o arquivo no Storage muda (data de atualização ou tamanho).
import hashlib as _hashlib
import os as _os
import tempfile as _tempfile

PASTA_CACHE = _os.path.join(_tempfile.gettempdir(), "pricesense_storage")
LIMITE_CACHE_BYTES = 1500 * 1024 * 1024      # a pasta de cópias não passa de 1,5 GB (sai a menos usada)


@st.cache_data(ttl=120, show_spinner=False, max_entries=256)
def _info_storage(bucket: str, caminho: str) -> str:
    """Versão do arquivo no Storage (data de atualização + tamanho). Consulta só a lista da pasta, sem baixar."""
    pasta, _, nome = caminho.rpartition("/")
    try:
        itens = sb().storage.from_(bucket).list(pasta, {"search": nome, "limit": 100}) or []
    except Exception:
        return ""
    for x in itens:
        if x.get("name") == nome:
            m = x.get("metadata") or {}
            return f"{x.get('updated_at') or x.get('created_at') or ''}|{m.get('size') or ''}|{m.get('eTag') or ''}"
    return ""


def _limpar_cache_disco() -> None:
    try:
        arqs = [(_os.path.join(PASTA_CACHE, n)) for n in _os.listdir(PASTA_CACHE)]
        arqs = sorted(((p, _os.stat(p)) for p in arqs if _os.path.isfile(p)), key=lambda x: x[1].st_atime)
        total = sum(s.st_size for _, s in arqs)
        for p, s in arqs:
            if total <= LIMITE_CACHE_BYTES:
                break
            _os.remove(p)
            total -= s.st_size
    except Exception:
        pass


def baixar_storage(bucket: str, caminho: str, versao: str | None = None) -> bytes:
    """Download do Storage que reaproveita a cópia em disco enquanto o arquivo não mudar.

    `versao` (quando quem chama já sabe, ex.: data de atualização do relatório) evita até a consulta da lista.
    Sem conseguir saber a versão, baixa direto (comportamento antigo).
    """
    if modo_local():                       # no PC o arquivo já está no disco (pasta sincronizada): lê direto
        return sb().storage.from_(bucket).download(caminho)
    v = versao if versao is not None else _info_storage(bucket, caminho)
    if not v:
        return sb().storage.from_(bucket).download(caminho)
    alvo = _arquivo_cache(bucket, caminho, v)
    try:
        with open(alvo, "rb") as f:
            conteudo = f.read()
        _os.utime(alvo)
        return conteudo
    except OSError:
        pass
    conteudo = sb().storage.from_(bucket).download(caminho)
    guardar_storage_cache(bucket, caminho, v, conteudo)
    return conteudo


def _arquivo_cache(bucket: str, caminho: str, versao: str) -> str:
    return _os.path.join(PASTA_CACHE, _hashlib.sha1(f"{bucket}|{caminho}|{versao}".encode()).hexdigest())


def guardar_storage_cache(bucket: str, caminho: str, versao: str, conteudo: bytes) -> None:
    """Põe na cópia em disco um arquivo que o próprio servidor acabou de enviar ao Storage: a próxima leitura
    (mesma versão) não precisa baixar de volta o que já estava aqui."""
    if modo_local() or not versao:
        return
    alvo = _arquivo_cache(bucket, caminho, versao)
    try:
        _os.makedirs(PASTA_CACHE, exist_ok=True)
        tmp = alvo + ".tmp"
        with open(tmp, "wb") as f:
            f.write(conteudo)
        _os.replace(tmp, alvo)
        _limpar_cache_disco()
    except OSError:
        pass


def storage_mudou(bucket: str, caminho: str) -> None:
    """Chamar depois de enviar/substituir um arquivo: a próxima leitura confere a versão nova."""
    _info_storage.clear()
