"""PriceSense: plataforma de inteligência de preços para o varejo.

Execute com:  streamlit run portal.py
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st


def _rerun_fragmento() -> None:
    """Rerun só do fragmento; se o clique chegou numa execução completa da página, faz o rerun normal (sem erro)."""
    try:
        st.rerun(scope="fragment")
    except st.errors.StreamlitAPIException:
        st.rerun()

_FAVICON = Path(__file__).resolve().parent / "assets" / "favicon.png"
st.set_page_config(page_title="PriceSense", page_icon=str(_FAVICON) if _FAVICON.exists() else ":material/sell:",
                   layout="wide", initial_sidebar_state="expanded")

from core import trafego
from core import auth, db, presenca, state  # noqa: E402
from ui import components as ui  # noqa: E402
from ui import theme  # noqa: E402
from views import admin, biblioteca, home, login, margem, perfil, pesquisa, preco_bot, promo, publicar, regular  # noqa: E402

# As telas HTML são copiadas para uma pasta temporária quando o módulo da tela é importado. Se o HTML chegava ao GitHub
# depois do .py (envios separados), a cópia ficava velha até reiniciar o app (foi o que escondeu o botão Filtros em
# 02/12/2026). Conferir a cada execução custa só uma consulta à data do arquivo.
for _copia in (ui.pasta_telas, ui.pasta_inicio, ui.pasta_mercado):
    try:
        _copia()
    except Exception:
        pass

ASSETS = Path(__file__).resolve().parent / "assets"

state.init_state()
theme.aplicar()

# Link direto para relatório aberto antes do login: guarda para depois.
if not st.session_state.logado and st.query_params.get("r"):
    st.session_state.pending_report = st.query_params.get("r")

if db.modo_local():                      # aplicativo para PC: dados numa pasta deste computador
    from views import configurar_pc
    if not configurar_pc.pasta_ok():
        configurar_pc.escolher_pasta()
        st.stop()
    if not st.session_state.logado and configurar_pc.sem_usuarios():
        configurar_pc.primeiro_admin()
        st.stop()

try:
    db.get_client()
except db.ConfigError:
    ui.cabecalho("Configuração pendente", "O PriceSense não encontrou as credenciais do banco de dados.")
    st.code('# .streamlit/secrets.toml\nSUPABASE_URL = "https://SEU-PROJETO.supabase.co"\nSUPABASE_KEY = "sua-chave"', language="toml")
    st.caption("No Streamlit Community Cloud: Settings > Secrets. Localmente: crie o arquivo .streamlit/secrets.toml.")
    st.stop()


def _sair() -> None:
    presenca.registrar_saida(st.session_state.get("usuario_login", ""))
    state.encerrar_sessao()
    st.query_params.clear()
    st.rerun()


pagina_login = st.Page(login.render, title="Entrar", icon=":material/login:", url_path="entrar", default=not st.session_state.logado)

# Antes do login, os endereços das telas (ex.: /admin depois de um F5) também abrem a entrada,
# em vez do aviso "Page not found" do Streamlit.
ROTAS_INTERNAS = ("inicio", "preco-bot", "pricing-promo", "pesquisa-de-mercado", "pricing-regular", "revisao-de-margem",
                  "relatorios", "publicar", "perfil", "admin", "sair")

def _depois_de_sair() -> None:
    """Endereço /sair sem ninguém logado: troca para /entrar. Antes o endereço ficava /sair e, ao entrar de novo,
    a página Sair rodava e desconectava na hora."""
    st.switch_page(pagina_login)


if not st.session_state.logado:
    st.navigation([pagina_login] + [st.Page(_depois_de_sair if r == "sair" else login.render, title="Entrar", url_path=r) for r in ROTAS_INTERNAS],
                  position="hidden").run()
    st.stop()

modo_logo = "dark" if theme.escuro() else "light"
st.logo(str(ASSETS / f"logo_{modo_logo}.svg"), size="large")

admin_on = auth.eh_admin()
p: dict[str, st.Page] = {"inicio": st.Page(home.render, title="Início", icon=":material/storefront:", url_path="inicio", default=True)}

ferramentas = []
# (chave, permissão gravada no banco, nome exibido, ...): os nomes novos não mexem nas permissões já dadas
for chave, permissao, titulo, render, icone, url in [
    ("preco_bot", "Preço Bot", "PriceBot", preco_bot.render, ":material/sell:", "preco-bot"),
    ("promo", "Pricing Promo", "Metrics Promo", promo.render, ":material/campaign:", "pricing-promo"),
    ("pesquisa", "Pesquisa de Mercado", "Market Metrics", pesquisa.render, ":material/query_stats:", "pesquisa-de-mercado"),
    ("regular", "Pricing Regular", "PriceMetrics", regular.render, ":material/price_change:", "pricing-regular"),
    # Revisão de margem: para o Comercial e o Pricing (mesma permissão da PriceMetrics)
    ("margem", "Pricing Regular", "Revisão de margem", margem.render, ":material/percent:", "revisao-de-margem"),
]:
    if db.modo_local() and chave not in ("preco_bot", "promo", "regular"):
        continue                         # aplicativo para PC: só PriceBot, Metrics Promo e PriceMetrics
    if auth.pode(permissao):
        p[chave] = st.Page(render, title=titulo, icon=icone, url_path=url)
        ferramentas.append(p[chave])

secao_relatorios = []
if not db.modo_local():                  # no PC não há Biblioteca: a base GMAT é escolhida na própria PriceMetrics
    p["biblioteca"] = st.Page(biblioteca.render, title="Relatórios", icon=":material/library_books:", url_path="relatorios")
    secao_relatorios.append(p["biblioteca"])
if auth.pode_publicar() and not db.modo_local():
    p["publicar"] = st.Page(publicar.render, title="Publicar", icon=":material/upload_file:", url_path="publicar")
    secao_relatorios.append(p["publicar"])

p["perfil"] = st.Page(perfil.render, title="Meu perfil", icon=":material/person:", url_path="perfil")
conta = [p["perfil"]]
if admin_on or admin.pode_ver():           # analista do Pricing também entra (configuração do Pricing, com aprovação)
    p["admin"] = st.Page(admin.render, title="Administração", icon=":material/admin_panel_settings:", url_path="admin")
    conta.append(p["admin"])
p["sair"] = st.Page(_sair, title="Sair", icon=":material/logout:", url_path="sair")
conta.append(p["sair"])

st.session_state._pages = p

navegacao = {"": [p["inicio"]]}
if ferramentas:
    navegacao["Ferramentas"] = ferramentas
if secao_relatorios:
    navegacao["Relatórios"] = secao_relatorios
# O menu da conta leva o nome da pessoa: perfil, tema e saída ficam num lugar só.
navegacao[state.primeiro_nome()] = conta
# A página de login continua registrada (oculta) para que /entrar redirecione após o login.
conta.append(st.Page(login.render, title="Entrar", url_path="entrar", visibility="hidden"))

pagina = st.navigation(navegacao, position="sidebar", expanded=True)

# Botão de tema fixo no canto superior direito + menus que abrem ao passar o mouse.
with st.container(key="ps_tema"):
    # sol (claro) → lua (escuro) → estrela (Optimus): o ícone mostra o modo atual; o clique passa para o próximo
    _icones = {"Light": ":material/light_mode:", "Dark": ":material/dark_mode:", "Optimus": ":material/star:"}
    _nomes = {"Light": "claro", "Dark": "escuro", "Optimus": "Optimus"}
    _prox = theme.proximo_modo()
    if st.button("", icon=_icones[theme.modo()], type="tertiary", key="ps_tema_btn",
                 help=f"Modo {_nomes[theme.modo()]}. Clique para o modo {_nomes[_prox]}"):
        st.session_state.tema = _prox
        theme.aplicar()  # grava as cores antes do rerun, para a troca ser imediata
        st.rerun()
    ui.menu_ao_passar_mouse()
    ui.avatar_no_menu(state.primeiro_nome(), st.session_state.get("usuario_logado") or "", st.session_state.get("foto_perfil") or "")
    login.gravar_lembranca(st.session_state.get("usuario_login", ""))

LOCAL = db.modo_local()                  # no PC não há colegas conectados: sem presença, avisos, sininho e chat
if not LOCAL:
    presenca.pulso()

if admin_on and pagina.url_path != "admin" and not LOCAL:
    @st.fragment
    def _aviso_solicitacoes() -> None:
        """Pop-up para administradores com pedidos de acesso e uploads aguardando aprovação. Não confere sozinho de tempos
        em tempos: os pedidos ficam guardados no servidor e são relidos quando alguém pede/envia ou no botão Atualizar."""
        try:
            from core import aprovacoes as ap
            fila = db.pendentes() + [{"nome": f"{x.get('usuario')} enviou {ap.TIPOS.get(x.get('tipo'), 'um arquivo')}", "usuario": x.get("usuario"), "_up": 1}
                                     for x in ap.pendentes()]
        except Exception:
            return
        if not fila or st.session_state.get("_aviso_dispensado") == len(fila):
            return
        with st.container(key="ps_aviso"):
            nomes = ", ".join(ui.esc(u.get("nome") or u["usuario"]) for u in fila[:2]) + (f" e mais {len(fila) - 2}" if len(fila) > 2 else "")
            ups = sum(1 for u in fila if u.get("_up"))
            titulo = ("Upload aguardando aprovação" if ups == len(fila) == 1 else "Nova solicitação de acesso" if len(fila) == 1
                      else f"{len(fila)} pedidos aguardando você")
            st.html(f"<div class='ps-aviso'><i class='ps-live'></i><div><b>{titulo}</b><span>{nomes}</span></div></div>")
            c1, c2 = st.columns(2)
            if c1.button("Revisar", type="primary", width="stretch", key="aviso_ir"):
                st.session_state.adm_topico = "aprovacoes" if ups == len(fila) else "pessoas"     # abre direto o tópico do pedido
                st.switch_page(p["admin"])
            if c2.button("Depois", width="stretch", key="aviso_depois"):
                st.session_state._aviso_dispensado = len(fila)
                _rerun_fragmento()

    _aviso_solicitacoes()


@st.fragment
def _notificacoes() -> None:
    """Notificações: pop-up que some sozinho em ~7 s e sininho no topo com o histórico (sugestões, respostas do Pricing, chat)."""
    import datetime as _dt
    from core import notificacoes as nt
    login = st.session_state.get("usuario_login", "")
    lista = nt.recentes(login)
    import time as _time
    vistas = st.session_state.get("notif_vistas")
    if not isinstance(vistas, dict):
        vistas = st.session_state["notif_vistas"] = {}
    agora_ = _time.time()
    # mostra as não lidas que ainda não apareceram, ou que apareceram há menos de 7 s (a página pode ter sido redesenhada nesse meio tempo)
    novas = [n for n in lista if not n.get("lida") and (n["id"] not in vistas or agora_ - vistas[n["id"]] < 7)]
    nao_lidas = sum(1 for n in lista if not n.get("lida"))
    fuso = _dt.timezone(_dt.timedelta(hours=-3))

    def quando(n):
        try:
            t = _dt.datetime.fromisoformat(str(n["criado_em"]).replace("Z", "+00:00")).astimezone(fuso)
        except Exception:
            return ""
        return t.strftime("%d/%m %H:%M")

    # pop-up: aparece, fica ~6 s e some gradualmente; continua guardado no sininho
    if novas:
        atraso = lambda n, k: k * .12 - (agora_ - vistas[n["id"]] if n["id"] in vistas else 0)     # continua a animação de onde parou
        cards = "".join(f"<div class='ps-pop' style='animation-delay:{atraso(n, k):.2f}s'><i class='ps-live'></i><div><b>{ui.esc(n.get('titulo') or 'Notificação')}</b>"
                        f"<span>{ui.esc(n.get('texto') or '')}</span></div></div>" for k, n in enumerate(novas[:3]))
        extra = f"<div class='ps-pop ps-pop-mais' style='animation-delay:.36s'>+{len(novas) - 3} no sininho</div>" if len(novas) > 3 else ""
        st.html(f"<div class='ps-pops'>{cards}{extra}</div>")
        for n in novas:
            vistas.setdefault(n["id"], agora_)
    # sininho no topo, com contador de não lidas
    with st.container(key="ps_sino"):
        with st.popover(f"{nao_lidas}" if nao_lidas else "", icon=":material/notifications:", help="Notificações"):
            st.html("<div class='ps-sino-top'><b>Notificações</b><span>Sugestões do comprador e respostas do Pricing.</span></div>")
            if not lista:
                st.caption("Nenhuma notificação ainda.")
            else:
                st.html("<div class='ps-sino-lista'>" + "".join(
                    f"<div class='ps-sino-it{'' if n.get('lida') else ' nova'}'><b>{ui.esc(n.get('titulo') or '')}</b><span>{ui.esc(n.get('texto') or '')}</span>"
                    f"<small>{quando(n)}</small></div>" for n in lista) + "</div>")
                if nao_lidas and st.button(f"Marcar {nao_lidas} como lida(s)", key="sino_lidas", width="stretch", icon=":material/done_all:"):
                    nt.marcar_lidas([n["id"] for n in lista if not n.get("lida")])
                    _rerun_fragmento()

if not LOCAL:
    _notificacoes()


# Atualizar (só administradores, canto superior direito): busca pedidos e notificações novos na hora.
if admin_on and not LOCAL:
    with st.container(key="ps_atualizar"):
        if st.button("", icon=":material/refresh:", type="tertiary", key="ps_atualizar_btn",
                     help="Atualizar: buscar pedidos de acesso, uploads aguardando aprovação e notificações novos"):
            from core import aprovacoes as _ap, notificacoes as _nt, reports as _rp
            db.pendentes.clear(); _ap.pendentes.clear(); _nt.recentes.clear(); _rp.listar.clear()
            st.session_state.pop("_aviso_dispensado", None)
            st.rerun()


# Fotografia dos dados: o site não consulta o banco de tempos em tempos. Esta conferência olha só um número guardado na
# memória do servidor (sem ir ao banco): quando alguém sobe uma base nova, todas as telas abertas refazem sozinhas.
from core import fotografia as _foto
st.session_state._foto_v = _foto.versao()          # a execução completa já usa a fotografia atual


@st.fragment(run_every="60s")
def _vigia_fotografia() -> None:
    v = _foto.versao()
    vista = st.session_state.get("_foto_v", v)
    if v != vista:
        st.session_state._foto_v = v
        st.rerun(scope="app")


if not LOCAL:
    _vigia_fotografia()

pagina.run()
