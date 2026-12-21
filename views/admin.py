"""Administração: acessos, permissões e mapeamento de clusters."""
from __future__ import annotations

import streamlit as st

from core import reports, auth, db, presenca
from ui import components as ui


def _status_html(u: dict) -> str:
    r = presenca.resumo(u)
    online = ("<span class='ps-status on'><i></i>Online agora</span>" if r["online"]
              else "<span class='ps-status'><i></i>Offline</span>")
    acessos = f"{r['acessos_hoje']} acesso{'s' if r['acessos_hoje'] != 1 else ''} hoje"
    return (f"<div class='ps-user-meta'>{online}<span>{acessos}</span><span>Último acesso: {ui.esc(r['ultimo'])}</span></div>")


def _linha_usuario(u: dict) -> None:
    eu = u["usuario"] == st.session_state.get("usuario_login")
    with st.container(border=True, key=f"psc_user_{u['usuario']}"):
        c1, c2, c3, c4 = st.columns([1.7, 2.1, 0.95, 0.7], vertical_alignment="center")
        cargo = f", {ui.esc(u['cargo'])}" if u.get("cargo") else ""
        c1.html(f"<b>{ui.esc(u.get('nome') or u['usuario'])}</b>"
                f"<div style='color:var(--ps-faint);font-size:.8rem'>{ui.esc(u['usuario'])}{cargo}</div>{_status_html(u)}")
        admin_u = bool(u.get("is_admin"))
        if admin_u:
            c2.html("<span class='ps-chip promo'>Administrador: acesso total</span>")
        else:
            atuais = auth.normalizar_permissoes(u.get("permissoes"))
            novas = c2.multiselect("Permissões", auth.TODAS_PERMISSOES, default=atuais, key=f"perm_{u['usuario']}", format_func=auth.nome_exibido,
                                   label_visibility="collapsed", placeholder="Somente relatórios")
            if novas != atuais:
                try:
                    db.atualizar_usuario(u["usuario"], {"permissoes": novas})
                    st.toast(f"Permissões de {u.get('nome') or u['usuario']} atualizadas.", icon=":material/check_circle:")
                except Exception as exc:
                    st.error(f"Não foi possível salvar: {exc}")
        novo_admin = c3.toggle("Administrador", value=admin_u, key=f"adm_{u['usuario']}", disabled=eu,
                               help="Você não pode remover o seu próprio acesso de administrador." if eu else
                               "Acesso total: vê todas as ferramentas, publica relatórios e aprova usuários.")
        if novo_admin != admin_u and not eu:
            db.atualizar_usuario(u["usuario"], {"is_admin": novo_admin})
            st.toast(f"{u.get('nome') or u['usuario']} {'agora é administrador' if novo_admin else 'deixou de ser administrador'}.",
                     icon=":material/admin_panel_settings:")
            st.rerun()
        s1, s2, _ = st.columns([1.3, 1.6, 1.6], vertical_alignment="center")
        setores = st.session_state.get("_setores_lista", [])
        setor_atual = u.get("setor") or None
        setor = s1.selectbox("Setor", sorted(set(setores) | ({setor_atual} if setor_atual else set())), index=None if not setor_atual else
                             sorted(set(setores) | {setor_atual}).index(setor_atual), accept_new_options=True, placeholder="Setor (digite para criar)",
                             key=f"set_{u['usuario']}", label_visibility="collapsed")
        from views.regular import estados_atuacao
        opcoes = ["TODOS"] + estados_atuacao()
        atuais = [x for x in reports.estados_do_usuario(u.get("estado")) if x in opcoes]
        escolha = s2.multiselect("Estados", opcoes, default=atuais, placeholder="Estados", format_func=lambda x: "Todos (Brasil)" if x == "TODOS" else x,
                                 key=f"uf_{u['usuario']}", label_visibility="collapsed")
        if "TODOS" in escolha and len(escolha) > 1:
            escolha = ["TODOS"]                         # Todos (Brasil) já inclui qualquer estado
        estado = ";".join(escolha) or None
        if (setor or None) != setor_atual or estado != (";".join(atuais) or None):
            try:
                db.atualizar_usuario(u["usuario"], {"setor": setor or None, "estado": estado})
                rot = "Todos (Brasil)" if escolha == ["TODOS"] else (", ".join(escolha) or "-")
                st.toast(f"{u.get('nome') or u['usuario']}: setor {setor or '-'}, estados {rot}.", icon=":material/badge:")
            except Exception as exc:
                st.error(f"Não foi possível salvar: {exc}. Crie as colunas setor e estado em usuarios (supabase/migrations.sql).")
        with c4.popover("Ações", width="stretch"):
            if st.button("Redefinir senha", key=f"rst_{u['usuario']}", width="stretch"):
                temp = auth.senha_temporaria()
                db.atualizar_usuario(u["usuario"], {"senha": auth.gerar_hash(temp)})
                st.session_state._senha_temp = (u.get("nome") or u["usuario"], temp)
                st.rerun()
            if not eu and st.button("Bloquear acesso", key=f"bloq_{u['usuario']}", width="stretch"):
                db.atualizar_usuario(u["usuario"], {"status": "Rejeitado", "is_admin": False})
                st.rerun()


_SERVICOS = {"storage": "Arquivos baixados (Storage)", "database": "Consultas ao banco", "db": "Consultas ao banco",
             "auth": "Login", "realtime": "Ao vivo (Realtime)", "functions": "Funções", "cached": "Arquivos em cache (CDN)"}


def _nome_origem(k: str) -> str:
    if k.startswith("arquivo: "):
        return f"Arquivo baixado: {k[9:] or 'raiz'}"
    if k.startswith("função "):
        return f"Função do banco: {k[7:]}"
    return f"Tabela: {k}"


def _br(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def _grafico_dias(dias_mb: dict, ini, ate, limite_mb: float) -> None:
    """Barras por dia (dd/mm) com a linha do limite diário que cabe no grátis: verde abaixo, vermelho acima."""
    import datetime as _dt
    import altair as alt
    import pandas as pd
    linhas, d = [], ini
    while d <= ate:
        mb = float(dias_mb.get(d.isoformat(), 0))
        linhas.append({"Dia": d.strftime("%d/%m"), "MB": round(mb, 1),
                       "Situação": "Acima da média ideal" if mb > limite_mb else "Dentro da média ideal"})
        d += _dt.timedelta(days=1)
    df = pd.DataFrame(linhas)
    cores = alt.Scale(domain=["Dentro da média ideal", "Acima da média ideal"], range=["#2E9E6A", "#D64545"])
    barras = alt.Chart(df).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=22).encode(
        x=alt.X("Dia:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("MB:Q", title="MB no dia"),
        color=alt.Color("Situação:N", scale=cores, legend=alt.Legend(orient="top", title=None)),
        tooltip=["Dia", alt.Tooltip("MB:Q", format=",.1f"), "Situação"])
    linha = alt.Chart(pd.DataFrame({"y": [limite_mb]})).mark_rule(strokeDash=[6, 4], color="#8A8F98").encode(y="y:Q")
    rotulo = alt.Chart(pd.DataFrame({"y": [limite_mb], "t": [f"média ideal: {limite_mb:.0f} MB por dia"]})).mark_text(
        align="left", dx=4, dy=-7, color="#8A8F98", fontSize=11).encode(y="y:Q", x=alt.value(0), text="t:N")
    st.altair_chart((barras + linha + rotulo).properties(height=220), width="stretch")


def _painel_trafego(aberto: bool = False) -> None:
    """Consumo do Supabase: o REAL do ciclo (API do Supabase) e, abaixo, de onde vem o gasto (medido pelo site)."""
    import datetime as _dt
    from core import db, trafego, uso_supabase as us
    if db.modo_local():
        return
    COTA_MB = us.COTA_GB * 1000
    ini, fim = us.ciclo()
    dias_ciclo = (fim - ini).days
    limite_dia = COTA_MB / dias_ciclo           # para caber nos 5 GB, gastando igual todo dia
    hoje = _dt.datetime.now(trafego.FUSO).date()
    e = us.egress()
    from core import limite_consumo as lc
    st.markdown("##### Consumo do Supabase neste ciclo")
    g, lim = lc.gasto_hoje_mb(), lc.limite_mb()
    if g > lim:
        st.error(f"**Trava de consumo ligada.** Hoje já foram {g:.0f} MB, acima do limite de segurança de {lim:.0f} MB "
                 "(10% acima da média ideal). Até a meia-noite, quem não é administrador não baixa Excel e os envios dele vão para a sua aprovação.",
                 icon=":material/lock:")
    else:
        st.caption(f"Trava de consumo: hoje {g:.0f} MB de {lim:.0f} MB. Passando disso, até a meia-noite só administradores baixam Excel "
                   "e os envios dos demais vão para aprovação.")
    st.caption(f"O plano grátis permite **5 GB** de saída por ciclo. O ciclo atual vai de **{ini:%d/%m} a {fim:%d/%m}**. "
               f"Para não estourar, o site precisa gastar em média até **{limite_dia:.0f} MB por dia**. "
               "Se passar de 5 GB, o Supabase pode deixar o site fora do ar até virar o ciclo.")
    if not e.get("configurado"):
        st.warning("Falta ligar a leitura do consumo real. Nos segredos do site (Streamlit › Settings › Secrets), coloque "
                   "`SUPABASE_PAT = \"sbp_...\"` e `SUPABASE_ORG = \"slug-da-organizacao\"`. O token é criado em "
                   "supabase.com/dashboard/account/tokens e começa com **sbp_** (não é a chave do projeto, que começa com eyJ). "
                   "O slug é o que aparece em supabase.com/dashboard/org/<slug>.", icon=":material/key:")
    elif "erro" in e:
        st.error(f"Não consegui ler o consumo real no Supabase. {e['erro']}", icon=":material/key:")
    else:
        usado_mb, resta_mb = e["gb"] * 1000, max(COTA_MB - e["gb"] * 1000, 0)
        ideal, atual = e["media_ideal"] * 1000, e["media_atual"] * 1000
        nivel = us.alerta()
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Já usado no ciclo", f"{_br(usado_mb)} MB" if usado_mb < 1000 else f"{usado_mb / 1000:.2f} GB".replace(".", ","),
                  f"{e['pct'] * 100:.0f}% dos 5 GB", delta_color="off", delta_arrow="off")
        k2.metric("Média ideal por dia", f"{ideal:.0f} MB", "para caber nos 5 GB", delta_color="off", delta_arrow="off")
        k3.metric("Média atual por dia", f"{atual:.0f} MB", "acima da ideal" if atual > ideal else "dentro da ideal",
                  delta_color="inverse" if atual > ideal else "off", delta_arrow="off")
        if e["esgota"]:
            k4.metric("Cota acaba em", f"{e['esgota']:%d/%m}",
                      f"~{e['dias_fora']} dias fora do ar", delta_color="inverse", delta_arrow="off")
        else:
            k4.metric("Cota acaba em", "Não acaba", f"ciclo vira em {fim:%d/%m}", delta_color="off", delta_arrow="off")
        st.progress(min(e["pct"], 1.0), text=f"{e['pct'] * 100:.0f}% dos 5 GB usados · faltam {max((fim - hoje).days, 0)} dias para virar o ciclo")
        if e["esgota"]:
            frase = (f"Gastando {atual:.0f} MB por dia (a média ideal é {ideal:.0f} MB), os 5 GB acabam por volta de "
                     f"**{e['esgota']:%d/%m}** e o site pode ficar **fora do ar por cerca de {e['dias_fora']} dias**, até {fim:%d/%m}. "
                     f"Para chegar até lá, o gasto precisa cair para até **{e['por_dia_restante'] * 1000:.0f} MB por dia**.")
        else:
            frase = (f"Gastando {atual:.0f} MB por dia (a média ideal é {ideal:.0f} MB), o ciclo fecha com cerca de "
                     f"**{_br(e['projecao'])} GB** e o site não fica fora do ar. Ainda dá para gastar até "
                     f"**{e['por_dia_restante'] * 1000:.0f} MB por dia** até {fim:%d/%m}.")
        (st.error if e["esgota"] else st.warning if nivel else st.success)(
            frase + (" O modo econômico está ligado." if nivel else ""))
        if e["dias"]:
            st.markdown("**Gasto por dia** · a linha tracejada é a média ideal por dia")
            _grafico_dias({k: v * 1000 for k, v in e["dias"].items()}, e.get("desde", ini).date() if e.get("desde") else ini,
                          min(hoje, fim), limite_dia)
        partes = {k: v for k, v in e["partes"].items() if v * 1000 >= 0.05}
        if partes:
            tot = sum(partes.values()) or 1
            st.markdown("**Onde foi gasto**")
            ordem = sorted(partes.items(), key=lambda x: -x[1])
            st.dataframe({"Serviço": [_SERVICOS.get(k, k) for k, _ in ordem], "MB": [round(v * 1000, 1) for _, v in ordem],
                          "% do usado": [f"{v / tot * 100:.0f}%" for _, v in ordem]}, hide_index=True, width="stretch")
        if e.get("fonte") == "logs":
            sem, n = e.get("sem_tamanho", (0, 0))
            st.caption(f"Somado dos logs do Supabase: o tamanho de cada resposta entregue (site, programa e qualquer outro acesso), "
                       f"contando desde {e['desde']:%d/%m às %Hh}. O plano grátis guarda só 1 dia de log, então o que veio antes "
                       "disso não entra, e os números da tela Usage do Supabase podem ser um pouco diferentes. Atualiza a cada hora. "
                       "A média atual divide o usado pelos dias contados (hoje conta como dia inteiro)."
                       + (f" Nas últimas 24 h, {sem} de {n} respostas vieram sem tamanho informado (contam como zero)." if n and sem else ""))
            if e.get("diag"):
                st.warning(f"Os logs não trouxeram o tamanho das respostas. Campos encontrados: {e['diag']}. Me mande esse aviso.")
        else:
            st.caption("Números do próprio Supabase, com atraso de até 1 hora. A previsão divide o usado pelos dias que passaram "
                       "e multiplica pelos dias do ciclo, então nos primeiros dias ela oscila bastante.")
    # ---------------------------------------------------------------- de onde vem: medido pelo site
    c = trafego.resumo_ciclo()
    r = trafego.resumo()
    with st.expander(f"De onde vem o gasto (medido pelo site): {c['gb'] * 1000:.0f} MB no ciclo, {r['mb']:.0f} MB hoje",
                     icon=":material/search:", expanded=aberto and "gb" not in e):
        st.caption("Conta feita pelo próprio site: soma o tamanho de cada consulta ao banco e de cada arquivo baixado. "
                   "É uma estimativa (o número oficial é o de cima), mas mostra quais partes do site mais gastam. "
                   "Começou a contar em 21/12; não zera no Reboot.")
        if c["itens"]:
            tot = sum(v for _, v in c["itens"]) or 1
            st.dataframe({"O que gastou": [_nome_origem(k) for k, _ in c["itens"]],
                          "MB no ciclo": [round(v, 1) for _, v in c["itens"]],
                          "% do medido": [f"{v / tot * 100:.0f}%" for _, v in c["itens"]]}, hide_index=True, width="stretch")
        if c["dias"]:
            st.markdown("**Gasto por dia, medido pelo site**")
            _grafico_dias(c["dias"], ini, min(hoje, fim), limite_dia)


def _aba_concorrentes() -> None:
    """Configuração da pesquisa: que lojas concorrentes cada filial pesquisa, por estado (vem da base GMAT, sem Supabase)."""
    import html as _h
    from core import associacoes as asc
    from core import mercado as mc
    if not st.toggle("Mostrar as associações", key="adm_assoc_ver",
                     help="Carrega a base de pesquisa (Competitividade Pricing GMAT) já guardada no servidor."):
        st.caption("Mostra, por estado e filial, quais lojas concorrentes estão associadas, quantas coletas cada uma teve "
                   "no período e o dia da última coleta.")
        return
    fonte = mc.base_padrao()
    if fonte is None:
        ui.vazio("Base de pesquisa não encontrada", "Escolha o HTML do Competitividade Pricing GMAT na PriceMetrics: a pesquisa usa o histórico dele." if db.modo_local() else "Publique o relatório Competitividade Pricing GMAT na biblioteca.")
        return
    df, meta, rel = fonte
    versao = f"{rel.get('id')}:{rel.get('atualizado_em')}"
    t = asc.tabela(versao, df, meta)
    if t.empty:
        ui.vazio("Sem associações na base", "O relatório publicado não trouxe o bloco de concorrentes por filial.")
        return
    permitidos = auth.estados_permitidos()
    if permitidos is not None:
        t = t[t["Estado"].map(auth.sigla_estado).isin(permitidos)]
    c1, c2, c3 = st.columns([1.2, 1.6, 1])
    ests = c1.multiselect("Estado", sorted(t["Estado"].unique()), placeholder="Todos", key="adm_assoc_uf")
    busca = c2.text_input("Buscar filial, bandeira ou concorrente", key="adm_assoc_busca", placeholder="Ex.: 544, Assaí, Atakarejo").strip().lower()
    visao = c3.segmented_control("Ver", ["Por filial", "Lista completa"], default="Por filial", required=True, key="adm_assoc_visao")
    v = t[t["Estado"].isin(ests)] if ests else t
    if busca:
        v = v[v["Filial"].str.lower().str.contains(busca, regex=False) | v["Bandeira"].str.lower().str.contains(busca, regex=False)
              | v["Concorrente"].str.lower().str.contains(busca, regex=False)]
    sem = asc.filiais_sem_concorrente(versao, df, t)
    if ests:
        sem = sem[sem["Estado"].isin(ests)]
    if permitidos is not None:
        sem = sem[sem["Estado"].map(auth.sigla_estado).isin(permitidos)]
    parados = v[v["Coletas no período"] == 0]["Concorrente"].nunique()
    ui.indicadores([
        ("Filiais com concorrentes", v["Filial"].nunique(), "loja" if "loja" in ui._ICONES else "mapa", "primary"),
        ("Lojas concorrentes", v["Concorrente"].nunique(), "pessoas", "primary"),
        ("Bandeiras", v.loc[v["Bandeira"] != "-", "Bandeira"].nunique(), "escudo", "neutro"),
        ("Filiais sem concorrente", len(sem), "alerta" if "alerta" in ui._ICONES else "relogio", "alerta" if len(sem) else "neutro"),
        ("Concorrentes sem coleta no período", parados, "relogio", "aviso" if parados else "neutro"),
    ])
    if visao == "Lista completa":
        st.dataframe(v, hide_index=True, width="stretch", height=520,
                     column_config={"Coletas no período": st.column_config.NumberColumn(format="%d")})
        st.download_button("Baixar a lista (CSV)", v.to_csv(index=False, sep=";").encode("utf-8-sig"),
                           file_name="concorrentes_por_filial.csv", mime="text/csv", icon=":material/download:")
    else:
        blocos = []
        for (uf, fil), g in list(v.groupby(["Estado", "Filial"], sort=True))[:300]:
            chips = []
            for (band,), gb in g.groupby(["Bandeira"], sort=True):
                lojas = "".join(
                    f"<span class='ps-as-loja{' off' if n == 0 else ''}' title='{_h.escape(str(n))} coletas · última: {_h.escape(u)}'>"
                    f"{_h.escape(c)}<small>{n} · {_h.escape(u)}</small></span>"
                    for c, n, u in zip(gb["Concorrente"], gb["Coletas no período"], gb["Última coleta"]))
                chips.append(f"<div class='ps-as-band'><b>{_h.escape(band)}</b><div>{lojas}</div></div>")
            blocos.append(f"<div class='ps-as-fil'><div class='ps-as-cab'><span>{_h.escape(fil)}</span><em>{_h.escape(uf)}</em>"
                          f"<i>{g['Concorrente'].nunique()} concorrentes</i></div>{''.join(chips)}</div>")
        st.html("<style>.ps-as-grade{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:12px}"
                ".ps-as-fil{border:1px solid var(--ps-line);border-radius:14px;padding:12px 14px;background:var(--ps-surface-solid)}"
                ".ps-as-cab{display:flex;align-items:baseline;gap:8px;margin-bottom:8px}.ps-as-cab span{font-weight:600;color:var(--ps-ink)}"
                ".ps-as-cab em{font-style:normal;font-size:.75rem;color:var(--ps-muted)}.ps-as-cab i{margin-left:auto;font-style:normal;font-size:.75rem;color:var(--ps-primary)}"
                ".ps-as-band{margin-top:6px}.ps-as-band b{display:block;font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;color:var(--ps-muted);margin-bottom:4px}"
                ".ps-as-band div{display:flex;flex-wrap:wrap;gap:6px}.ps-as-loja{display:inline-flex;flex-direction:column;padding:5px 9px;border-radius:9px;"
                "border:1px solid var(--ps-line);background:var(--ps-raised);font-size:.82rem;color:var(--ps-ink);line-height:1.25}"
                ".ps-as-loja small{font-size:.7rem;color:var(--ps-muted)}.ps-as-loja.off{border-color:var(--ps-down);color:var(--ps-down)}</style>"
                f"<div class='ps-as-grade'>{''.join(blocos)}</div>")
        if v["Filial"].nunique() > 300:
            st.caption("Mostrando as 300 primeiras filiais. Use o filtro de estado ou a busca para ver as demais.")
    if len(sem):
        with st.expander(f"Filiais sem concorrente associado ({len(sem)})", icon=":material/warning:"):
            st.dataframe(sem, hide_index=True, width="stretch")


def _aba_dimensao() -> None:
    """Importação da dimensão de produtos: cruza com a dim_produto do Supabase sem apagar nada."""
    from core import dim_produto as dp
    st.caption("Envie a dimensão de produtos (CSV com ponto e vírgula ou Excel) com as colunas da dim_produto: id_produto, id_fornecedor, "
               "produto, departamento, id_categoria_comercial, categoria_comercial, id_marca, marca, id_pai, proporcao, linha, "
               "unidade_medida, SECAOPRICE e ESTRATEGIA (1 TRÁFEGO, 2 MARGEM, 3 VOLUME, 4 IMAGEM). Só id_produto é obrigatória. Produto que já existe é atualizado com o que vier preenchido (célula vazia "
               "mantém o valor atual), produto novo é incluído e quem não estiver no arquivo continua como está.")
    arq = st.file_uploader("Arquivo da dimensão de produtos", type=["csv", "txt", "xlsx", "xls"], key="adm_dim_arq", label_visibility="collapsed")
    if not arq:
        return
    try:
        with st.spinner("Lendo o arquivo"):
            df = dp.ler(arq)
    except dp.ErroDimensao as exc:
        st.error(str(exc), icon=":material/error:")
        return
    r = dp.resumo(df)
    ui.indicadores([("Produtos no arquivo", r["produtos"], "lista" if "lista" in ui._ICONES else "pessoas", "primary"),
                    ("Com linha", r["com_linha"], "mapa", "neutro"), ("Com unidade de medida", r["com_unidade"], "relogio", "neutro"),
                    ("Com SECAOPRICE", r.get("com_secao", 0), "mapa", "neutro"), ("Com estratégia", r.get("com_estrategia", 0), "mapa", "neutro")])
    st.caption("Colunas reconhecidas: " + ", ".join(r["colunas"]))
    if st.button(f"Importar {ui.numero(r['produtos'])} produtos para a dim_produto", type="primary", icon=":material/upload:", key="adm_dim_ok"):
        barra = st.progress(0.0, text="Enviando")
        try:
            res = dp.importar(df, progresso=lambda f, t: barra.progress(f / t, text=f"Enviando {ui.numero(f)} de {ui.numero(t)}"))
        except Exception as exc:
            st.error(f"Não foi possível importar: {exc}. Confira se os blocos 20 e 21 do banco foram rodados no SQL Editor do Supabase.", icon=":material/error:")
            return
        barra.empty()
        st.success(f"Dimensão atualizada: {ui.numero(res['atualizados'])} produtos atualizados e {ui.numero(res['inseridos'])} incluídos. "
                   + (f"{ui.numero(res.get('ignorados', 0))} produtos novos ficaram de fora por falta de campo obrigatório (ex.: marca). "
                      if res.get('ignorados') else "") + "Nada foi apagado.", icon=":material/check_circle:")


def pode_ver() -> bool:
    """Administração: administrador vê tudo; analista do Pricing (setor PRICE com a PriceMetrics) vê a configuração do
    Pricing e envia para aprovação (02/12/2026)."""
    if auth.eh_admin():
        return True
    setor = str(st.session_state.get("usuario_setor") or "").strip().upper()
    return (setor.startswith("PRICE") or setor == "PRICING") and auth.pode("Pricing Regular")


CONFIG = ("concorrencia", "regra", "arredondamento", "universo_pp", "uploads")


def render() -> None:
    admin = auth.eh_admin()
    if not pode_ver():
        ui.cabecalho("Administração")
        ui.vazio("Área restrita", "Só administradores e o time de Pricing acessam esta página.")
        return
    if not admin:
        ui.cabecalho("Administração", "Configuração do Pricing: consulte e envie mudanças para aprovação do administrador.")
        topico = st.session_state.get("adm_topico")
        if topico not in CONFIG:
            _topicos_config(admin)
            return
        _cabeca_topico(topico)
        _abrir_config(topico, admin)
        return
    ui.cabecalho("Administração", "Acessos, aprovações, configuração do Pricing, cadastro de produtos e sistema, cada um no seu tópico.")
    try:
        usuarios = db.listar_usuarios()
    except Exception as exc:
        st.error(f"Não foi possível carregar os usuários: {exc}")
        return

    pendentes = [u for u in usuarios if u.get("status") == "Pendente"]
    st.session_state._setores_lista = sorted({str(u.get("setor")).strip() for u in usuarios if u.get("setor")})
    ativos = sorted([u for u in usuarios if u.get("status") == "Aprovado"],
                    key=lambda u: (not presenca.resumo(u)["online"], not u.get("is_admin"), (u.get("nome") or "").lower()))
    online = sum(1 for u in ativos if presenca.resumo(u)["online"])
    bloqueados = [u for u in usuarios if u.get("status") not in ("Pendente", "Aprovado")]
    pedidos_cluster = db.listar_solicitacoes_cluster()
    from core import aprovacoes as ap
    uploads = ap.pendentes()

    topico = st.session_state.get("adm_topico")
    if topico not in TOPICOS:
        _topicos(pendentes, ativos, online, bloqueados, pedidos_cluster, uploads)
        return
    _cabeca_topico(topico)
    if topico == "pessoas":
        a1, a2, a3 = st.tabs([f"Solicitações ({len(pendentes)})", f"Usuários ({len(ativos)})", f"Bloqueados ({len(bloqueados)})"])
        with a1:
            _sec_solicitacoes(pendentes)
        with a2:
            _sec_usuarios(ativos)
        with a3:
            _sec_bloqueados(bloqueados)
    elif topico == "aprovacoes":
        a1, a2 = st.tabs([f"Uploads e regras ({len(uploads)})", f"Clusters ({len(pedidos_cluster)})"])
        with a1:
            _sec_uploads(uploads)
        with a2:
            _sec_clusters(pedidos_cluster)
    elif topico == "pesquisa":
        _aba_concorrentes()
    elif topico == "cadastro":
        _aba_dimensao()
    elif topico == "sistema":
        if db.modo_local():
            from views import configurar_pc
            configurar_pc.painel_dados()
        else:
            _painel_trafego(aberto=True)
    elif topico in CONFIG:
        _abrir_config(topico, admin)


def _abrir_config(topico: str, admin: bool) -> None:
    from views import admin_config as cf
    if topico == "concorrencia":
        if admin:
            a1, a2, a3 = st.tabs(["Por filial", "Todas as associações", "Cronograma de pesquisa"])
        else:
            (a1, a3), a2 = st.tabs(["Por filial", "Cronograma de pesquisa"]), None
        with a1:
            cf.concorrencia(admin)
        if a2 is not None:
            with a2:
                _aba_concorrentes()
        with a3:
            from views import cronograma
            cronograma.render(admin)
    elif topico == "regra":
        cf.regra()
    elif topico == "arredondamento":
        cf.arredondamento(admin)
    elif topico == "universo_pp":
        cf.universo_pp()
    elif topico == "uploads":
        cf.uploads()
        if not admin:
            st.caption("Seus envios entram na base depois da aprovação do administrador.")


def _topicos_config(admin: bool) -> None:
    st.html(_CSS_TOPICOS)
    st.html("<div class='ps-grupo'>Configuração do Pricing</div>")
    c1, c2 = st.columns(2, gap="medium")
    with c1:
        _cartao_topico("concorrencia")
        _cartao_topico("arredondamento")
        _cartao_topico("uploads")
    with c2:
        _cartao_topico("regra")
        _cartao_topico("universo_pp")


# ------------------------------------------------------------------ tópicos (como o Painel Admin do PriceGo)
TOPICOS = {
    "pessoas": ("Pessoas", "Aprovar acessos, permissões e bloqueios", "pessoas", "#6C5CE7"),
    "aprovacoes": ("Aprovações", "Uploads, Regra de Negócio, Universo PP, target, PROP% e clusters", "lista", "#2F6BFF"),
    "pesquisa": ("Pesquisa", "Concorrentes associados a cada filial e última coleta", "loja", "#0E9F6E"),
    "concorrencia": ("Concorrência", "Lojas que cada filial acompanha, indexação por curva e cronograma dos pesquisadores", "radar", "#0E9F6E"),
    "regra": ("Regra de Negócio", "Mercado − 0,01 ou curva de venda e delta seguro, por estado ou filial", "regra", "#7C3AED"),
    "arredondamento": ("Arredondamento e piso", "Regra de centavos e piso de margem do time", "moeda", "#0891B2"),
    "universo_pp": ("Universo PP", "Primeiro Preço: Low Price por categoria, linha e unidade", "etiqueta", "#DB2777"),
    "uploads": ("Uploads de regras", "Profimetrics, proporções, trava mínima e preço target", "enviar", "#2F6BFF"),
    "cadastro": ("Cadastro de produtos", "Importar a dimensão de produtos: linha e unidade de medida", "caixa", "#D97706"),
    "sistema": ("Sistema", "Dados deste computador e tabelas do site" if db.modo_local() else "Consumo real do Supabase no ciclo e modo econômico", "engrenagem", "#64748B"),
}

_CSS_TOPICOS = """<style>
[class*='st-key-adm_top_']{position:relative}
[class*='st-key-adm_ir_']{position:absolute !important;inset:0;z-index:3;margin:0 !important}
[class*='st-key-adm_ir_'] [data-testid='stButton'],[class*='st-key-adm_ir_'] button{width:100% !important;height:100% !important;min-height:0 !important}
[class*='st-key-adm_ir_'] button{opacity:0;cursor:pointer}
.ps-top{display:grid;grid-template-columns:46px minmax(0,1fr) auto 16px;gap:14px;align-items:center;padding:16px 18px;min-height:92px;
  border:1px solid var(--ps-line);border-radius:16px;background:var(--ps-surface);transition:border-color .18s,transform .18s,box-shadow .18s}
[class*='st-key-adm_top_']:hover .ps-top{border-color:color-mix(in srgb,var(--c) 55%,var(--ps-line));transform:translateY(-1px);
  box-shadow:0 14px 30px -22px var(--c)}
[class*='st-key-adm_top_']:focus-within .ps-top{outline:2px solid var(--ps-primary);outline-offset:2px}
.ps-top-ic{width:46px;height:46px;border-radius:13px;display:grid;place-items:center;color:var(--c);background:color-mix(in srgb,var(--c) 14%,transparent)}
.ps-top-ic .ps-ic{width:22px;height:22px}
.ps-top h3{margin:0;font-size:1.02rem;font-weight:620;letter-spacing:-.01em;color:var(--ps-ink)}
.ps-top p{margin:3px 0 0;font-size:.85rem;line-height:1.4;color:var(--ps-muted)}
.ps-top-n{min-width:26px;height:26px;padding:0 9px;border-radius:13px;display:grid;place-items:center;font-size:.8rem;font-weight:650;
  font-variant-numeric:tabular-nums;background:var(--ps-raised, color-mix(in srgb,var(--ps-ink) 6%,transparent));color:var(--ps-muted)}
.ps-top-n.alerta{background:color-mix(in srgb,#F59E0B 18%,transparent);color:#B45309}
.ps-top-seta{color:var(--ps-faint)}
.ps-top-seta .ps-ic{width:16px;height:16px}
.ps-top-barra{grid-column:2 / 4;height:5px;border-radius:3px;background:color-mix(in srgb,var(--ps-ink) 8%,transparent);overflow:hidden;margin-top:-4px}
.ps-top-barra i{display:block;height:100%;border-radius:3px;background:var(--c)}
.ps-trilha{display:flex;align-items:center;gap:12px;margin:0}
.ps-trilha h2{margin:0;font-size:1.15rem;font-weight:640;letter-spacing:-.015em}
.ps-trilha p{margin:2px 0 0;color:var(--ps-muted);font-size:.86rem}
.ps-trilha .ps-top-ic{width:40px;height:40px;border-radius:12px}
.st-key-adm_voltar button{border-radius:11px;height:38px}
.ps-grupo{display:flex;align-items:center;gap:10px;margin:22px 2px 2px;font-size:.78rem;font-weight:650;letter-spacing:.04em;color:var(--ps-faint)}
.ps-grupo::after{content:'';flex:1;height:1px;background:var(--ps-line)}
</style>"""


def _cartao_topico(chave: str, nota: str = "", contagem: int | None = None, alerta: bool = False, barra: float | None = None) -> None:
    titulo, desc, icone, cor = TOPICOS[chave]
    n = f"<span class='ps-top-n{' alerta' if alerta else ''}'>{ui.numero(contagem)}</span>" if contagem is not None else "<span></span>"
    linha = f"<div class='ps-top-barra'><i style='width:{max(2, min(100, barra * 100)):.0f}%'></i></div>" if barra is not None else ""
    with st.container(key=f"adm_top_{chave}"):
        st.html(f"<div class='ps-top' style='--c:{cor}'><span class='ps-top-ic'>{ui._icone(icone)}</span>"
                f"<div><h3>{ui.esc(titulo)}</h3><p>{ui.esc(nota or desc)}</p></div>{n}<span class='ps-top-seta'>{ui._icone('seta')}</span>{linha}</div>")
        if st.button(f"Abrir {titulo}", key=f"adm_ir_{chave}"):
            st.session_state.adm_topico = chave
            st.rerun()


def _topicos(pendentes, ativos, online, bloqueados, pedidos_cluster, uploads) -> None:
    """Início da Administração: os números do dia e os tópicos, cada um abre a sua área."""
    from core import trafego
    st.html(_CSS_TOPICOS)
    ui.indicadores([
        ("Aguardando aprovação", len(pendentes), "relogio", "aviso" if pendentes else "neutro"),
        ("Usuários ativos", len(ativos), "pessoas", "primary"),
        ("Online agora", online, "sinal", "ok"),
        ("Uploads para aprovar", len(uploads), "enviar", "aviso" if uploads else "neutro"),
    ])
    r = trafego.resumo()
    aprov = len(uploads) + len(pedidos_cluster)
    c1, c2 = st.columns(2, gap="medium")
    with c1:
        _cartao_topico("pessoas", contagem=len(pendentes) or len(ativos), alerta=bool(pendentes),
                       nota=(f"{len(pendentes)} pedido{'s' if len(pendentes) != 1 else ''} de acesso esperando você" if pendentes
                             else f"{len(ativos)} ativos, {len(bloqueados)} bloqueado{'s' if len(bloqueados) != 1 else ''}"))
        if db.modo_local():
            _cartao_topico("sistema", nota="Dados deste computador e tabelas trazidas do site")
        else:
            from core import uso_supabase as _us
            _e = _us.egress()
            if _e.get("gb") is not None and "erro" not in _e:
                _cartao_topico("sistema", nota=f"Supabase no ciclo: {_e['gb']:.2f} GB de 5 GB · fecha com {_e['projecao']:.1f} GB".replace('.', ',')
                               + (", modo econômico ligado" if trafego.economia() else ""), barra=min(_e["pct"], 1.0), alerta=_e["projecao"] > _us.COTA_GB)
            else:
                _cartao_topico("sistema", nota=f"Tráfego do banco hoje: {r['mb']:.1f} MB de {r['limite']} MB".replace('.', ',') + (", modo econômico ligado" if trafego.economia() else ""),
                               barra=(r["mb"] / r["limite"]) if r["limite"] else 0)
    with c2:
        _cartao_topico("aprovacoes", contagem=aprov, alerta=bool(aprov),
                       nota=(f"{aprov} pedido{'s' if aprov != 1 else ''} para revisar" if aprov else None) or TOPICOS["aprovacoes"][1])
        _cartao_topico("cadastro")
    _topicos_config(True)


def _cabeca_topico(chave: str) -> None:
    titulo, desc, icone, cor = TOPICOS[chave]
    st.html(_CSS_TOPICOS)
    c1, c2 = st.columns([0.16, 1], vertical_alignment="center", gap="small")
    if c1.button("Tópicos", icon=":material/arrow_back:", key="adm_voltar", width="stretch"):
        st.session_state.adm_topico = None
        st.rerun()
    c2.html(f"<div class='ps-trilha' style='--c:{cor}'><span class='ps-top-ic'>{ui._icone(icone)}</span>"
            f"<div><h2>{ui.esc(titulo)}</h2><p>{ui.esc(desc)}</p></div></div>")


def _sec_uploads(uploads) -> None:
    from core import aprovacoes as ap
    from core import limite_consumo as lc
    if uploads and lc.ativa():
        st.warning(f"A trava de consumo está ligada: o Supabase já gastou {lc.gasto_hoje_mb():.0f} MB hoje (limite {lc.limite_mb():.0f} MB). "
                   "Cada aprovação baixa o arquivo do pedido (o tamanho aparece em \"MB a baixar na aprovação\") e, depois, o site baixa "
                   "a base atualizada. Aprove só o que não pode esperar até amanhã.", icon=":material/data_usage:")
    if not uploads:
        ui.vazio("Nenhum upload aguardando", "Regras do Profimetrics e bases PROP% enviadas por usuários aparecem aqui antes de ir para o Supabase.")
    for u in uploads:
        with st.container(border=True, key=f"psc_up_{u['id']}"):
            c1, c2, c3 = st.columns([3, 0.8, 0.8], vertical_alignment="center")
            res = ", ".join(f"{ui.numero(v)} {k}" if isinstance(v, (int, float)) else f"{k}: {v}" for k, v in (u.get("resumo") or {}).items())
            c1.html(f"<b>{ui.esc(ap.TIPOS.get(u['tipo'], u['tipo']))}</b><br><span style='color:var(--ps-muted);font-size:.86rem'>"
                    f"{ui.esc(u.get('usuario'))} enviou {ui.esc(u.get('nome_arquivo') or '')}"
                    f"{' em ' + ui.esc(str(u.get('criado_em'))[:16].replace('T', ' ')) if u.get('criado_em') else ''}"
                    f"{': ' + ui.esc(res) if res else ''}</span>")
            editados = None
            if u.get("tipo") == "margens":                      # o administrador pode editar as margens antes de aprovar
                import json as _json
                import pandas as _pd
                try:
                    ped = _json.loads(ap.conteudo(u))
                    st.caption(f"Escopo: {ped.get('escopo')} · origem: {ped.get('origem')}" + (f" · observação: {ped.get('obs')}" if ped.get("obs") else "")
                               + ". Edite as margens antes de aprovar, se precisar; o solicitante recebe o aviso com as modificações.")
                    tab = _pd.DataFrame([{"Produto": i["produto"], "Objetiva atual": i.get("obj_atual"), "Mínima atual": i.get("min_atual"),
                                          "Máxima atual": i.get("max_atual"), "Nova objetiva": i["obj"], "Nova mínima": i["min"], "Nova máxima": i["max"]}
                                         for i in ped["itens"]])
                    ed = st.data_editor(tab, key=f"up_ed_{u['id']}", hide_index=True, width="stretch",
                                        disabled=["Produto", "Objetiva atual", "Mínima atual", "Máxima atual"],
                                        column_config={c: st.column_config.NumberColumn(c, format="%.1f%%") for c in tab.columns if c != "Produto"})
                    editados = [{"produto": r["Produto"], "codigo": (ped["itens"][k].get("codigo") if k < len(ped["itens"]) else None),
                                 "obj": float(r["Nova objetiva"]), "min": float(r["Nova mínima"]), "max": float(r["Nova máxima"])}
                                for k, (_, r) in enumerate(ed.iterrows())]
                except Exception as exc:
                    st.error(f"Não foi possível abrir o pedido: {exc}", icon=":material/error:")
            if c2.button("Aprovar", type="primary", key=f"up_ok_{u['id']}", width="stretch"):
                try:
                    barra = st.progress(0.0, text="Gravando no Supabase")
                    msg = ap.aprovar(u, st.session_state.get("usuario_login", ""), progresso=lambda x: barra.progress(x, text="Gravando no Supabase"),
                                     itens_editados=editados)
                    st.toast(f"Aprovado e gravado: {msg}.", icon=":material/check_circle:")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Não foi possível gravar: {exc}", icon=":material/error:")
            if c3.button("Recusar", key=f"up_no_{u['id']}", width="stretch"):
                ap.recusar(u, st.session_state.get("usuario_login", ""))
                st.rerun()


def _sec_solicitacoes(pendentes) -> None:
    if not pendentes:
        ui.vazio("Nenhuma solicitação pendente", "Novos pedidos de acesso aparecem aqui.")
    for u in pendentes:
        with st.container(border=True, key=f"psc_pend_{u['usuario']}"):
            c1, c2, c3, c4 = st.columns([1.6, 1.8, 0.8, 0.8], vertical_alignment="center")
            c1.html(f"<b>{ui.esc(u.get('nome') or '')}</b><br><span style='color:var(--ps-muted);font-size:.86rem'>"
                    f"{ui.esc(u['usuario'])}, matrícula {ui.esc(u.get('matricula') or '-')}, {ui.esc(u.get('cargo') or 'sem cargo')}</span>")
            perms = c2.multiselect("Liberar", auth.TODAS_PERMISSOES, default=["Preço Bot"], key=f"apr_perm_{u['usuario']}", format_func=auth.nome_exibido,
                                   label_visibility="collapsed")
            if c3.button("Aprovar", type="primary", key=f"apr_{u['usuario']}", width="stretch"):
                db.atualizar_usuario(u["usuario"], {"status": "Aprovado", "permissoes": perms})
                st.rerun()
            if c4.button("Recusar", key=f"rej_{u['usuario']}", width="stretch"):
                db.atualizar_usuario(u["usuario"], {"status": "Rejeitado"})
                st.rerun()


def _sec_usuarios(ativos) -> None:
    aviso = st.session_state.pop("_senha_temp", None)
    if aviso:
        st.success(f"Senha temporária de {aviso[0]}: `{aviso[1]}`. Envie à pessoa e peça para trocar em Meu perfil. "
                   "Ela não será mostrada de novo.", icon=":material/key:")
    busca = st.text_input("Buscar usuário", placeholder="Nome ou login", key="adm_busca", icon=":material/search:")
    termo = busca.strip().lower()
    for u in ativos:
        if termo and termo not in f"{u.get('nome', '')} {u['usuario']}".lower():
            continue
        _linha_usuario(u)


def _sec_clusters(pedidos_cluster) -> None:
    if not pedidos_cluster:
        ui.vazio("Nenhum pedido de cluster", "Quando alguém pedir o mapeamento de um cluster no Pricing Promo, o pedido aparece aqui.")
    for p in pedidos_cluster:
        with st.container(border=True, key=f"psc_cl_{p.get('id')}"):
            c1, c2, c3 = st.columns([3, 0.8, 0.8], vertical_alignment="center")
            c1.html(f"<b>{ui.esc(str(p.get('cluster')))}</b> para a filial <b>{ui.esc(str(p.get('id_filial')))}</b><br>"
                    f"<span style='color:var(--ps-muted);font-size:.86rem'>Pedido de {ui.esc(str(p.get('solicitante') or '-'))}</span>")
            if c2.button("Mapear", type="primary", key=f"cl_ok_{p.get('id')}", width="stretch"):
                try:
                    db.aprovar_cluster(p)
                    st.rerun()
                except Exception as exc:
                    st.error(f"Não foi possível gravar em filial-cluster: {exc}")
            if c3.button("Recusar", key=f"cl_no_{p.get('id')}", width="stretch"):
                db.recusar_cluster(p)
                st.rerun()


def _sec_bloqueados(bloqueados) -> None:
    if not bloqueados:
        ui.vazio("Ninguém bloqueado", "Acessos recusados ou bloqueados aparecem aqui e podem ser reativados.")
    for u in bloqueados:
        with st.container(border=True, key=f"psc_bloq_{u['usuario']}"):
            c1, c2 = st.columns([4, 1], vertical_alignment="center")
            c1.html(f"<b>{ui.esc(u.get('nome') or u['usuario'])}</b><br><span style='color:var(--ps-muted);font-size:.86rem'>{ui.esc(u['usuario'])}</span>")
            if c2.button("Reativar", key=f"reat_{u['usuario']}", width="stretch"):
                db.atualizar_usuario(u["usuario"], {"status": "Aprovado"})
                st.rerun()
