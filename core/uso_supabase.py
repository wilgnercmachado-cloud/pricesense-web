"""Consumo REAL do Supabase no ciclo de cobrança, lido da API de gerenciamento do próprio Supabase.

Usa o medidor oficial de uso da organização (GET /v2/organizations/{slug}/usage/meters/{meter}, ainda em versão alfa).
Precisa, nos segredos do site (Streamlit > Settings > Secrets):
    SUPABASE_PAT = "sbp_..."        # token pessoal do Supabase com a permissão analytics_usage_read (ou billing_read)
    SUPABASE_ORG = "slug-da-org"    # o que aparece em supabase.com/dashboard/org/<slug>
    SUPABASE_CICLO_DIA = 20         # opcional: dia em que o ciclo vira (o painel mostra 20 Nov - 20 Dec)
A consulta vai para api.supabase.com (não conta como saída do banco) e fica guardada por 1 hora; o próprio Supabase
atualiza esses números com até 1 hora de atraso.
"""
from __future__ import annotations

import datetime as dt

import streamlit as st

API = "https://api.supabase.com"
COTA_GB = 5.0                      # plano gratuito: 5 GB de saída (e 5 GB de saída em cache) por ciclo


def _segredo(nome: str, padrao=None):
    try:
        return st.secrets.get(nome, padrao)
    except Exception:
        return padrao


def configurado() -> bool:
    return bool(_segredo("SUPABASE_PAT") and _segredo("SUPABASE_ORG"))



def ciclo(hoje: dt.date | None = None) -> tuple[dt.date, dt.date]:
    """Início e fim (exclusivo) do ciclo de cobrança atual."""
    hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
    dia = int(_segredo("SUPABASE_CICLO_DIA", 20) or 20)

    def no_mes(a: int, m: int) -> dt.date:
        import calendar
        return dt.date(a, m, min(dia, calendar.monthrange(a, m)[1]))

    ini = no_mes(hoje.year, hoje.month)
    if hoje < ini:
        a, m = (hoje.year - 1, 12) if hoje.month == 1 else (hoje.year, hoje.month - 1)
        ini = no_mes(a, m)
    a, m = (ini.year + 1, 1) if ini.month == 12 else (ini.year, ini.month + 1)
    return ini, no_mes(a, m)


def _gb(q) -> float:
    """O medidor devolve a quantidade em bytes; se vier um número pequeno, já está em GB."""
    try:
        q = float(q or 0)
    except (TypeError, ValueError):
        return 0.0
    return q / 1e9 if q > 1e5 else q


class ErroToken(Exception):
    pass


def token_invalido() -> str:
    """Mensagem quando o segredo SUPABASE_PAT não tem cara de token pessoal (que começa com sbp_)."""
    t = str(_segredo("SUPABASE_PAT") or "").strip()
    org = str(_segredo("SUPABASE_ORG") or "").strip()
    if "..." in t or len(t) < 20:
        return "O SUPABASE_PAT ainda está com o exemplo (sbp_...). Troque pelo token inteiro criado em supabase.com/dashboard/account/tokens."
    if org in ("slug-da-organizacao", "o-slug-da-sua-organizacao") or "<" in org:
        return "O SUPABASE_ORG ainda está com o exemplo. Troque pelo slug que aparece em supabase.com/dashboard/org/<slug>."
    if t and not t.startswith("sbp_"):
        if t.startswith("eyJ"):
            return ("O SUPABASE_PAT colocado é uma chave do projeto (começa com eyJ…), não um token pessoal. "
                    "Crie o token em supabase.com/dashboard/account/tokens; ele começa com sbp_.")
        return "O SUPABASE_PAT precisa ser um token pessoal do Supabase, que começa com sbp_."
    return ""


def _meter(meter: str, ini: str, fim: str) -> dict:
    import hashlib
    chave = hashlib.sha1(f"{_segredo('SUPABASE_PAT')}|{_segredo('SUPABASE_ORG')}".encode()).hexdigest()
    return _meter_cache(meter, ini, fim, chave)


@st.cache_data(ttl=3600, show_spinner=False)
def _meter_cache(meter: str, ini: str, fim: str, chave_segredo: str) -> dict:
    """Erros não ficam guardados (levanta exceção): corrigido o segredo, a próxima abertura já tenta de novo."""
    import httpx
    r = httpx.get(f"{API}/v2/organizations/{_segredo('SUPABASE_ORG')}/usage/meters/{meter}",
                  params={"start_at": ini, "end_at": fim},
                  headers={"Authorization": f"Bearer {_segredo('SUPABASE_PAT')}"}, timeout=20)
    if r.status_code != 200:
        raise ErroToken(f"{r.status_code}: {r.text[:200]}")
    return r.json()


# ---------------------------------------------------------------- plano B: logs do próprio Supabase
# O medidor oficial (acima) ainda não está liberado para todas as contas ("This endpoint is not available yet").
# Então somamos o tamanho de cada resposta que passou pelo gateway do Supabase (edge_logs): site, programa, qualquer acesso.
# O plano grátis guarda só 1 dia de log, por isso o total de cada hora é gravado no banco (config_time, 'egress_logs').
_SQL_LOGS = """
select formatDateTime(toStartOfHour(timestamp), '%Y-%m-%dT%H') as h,
  multiIf(log_attributes['request.path'] like '/storage/%', 'storage', log_attributes['request.path'] like '/rest/%', 'database',
          log_attributes['request.path'] like '/auth/%', 'auth', log_attributes['request.path'] like '/realtime/%', 'realtime',
          log_attributes['request.path'] like '/functions/%', 'functions', 'outros') as s,
  count() as n,
  sum(toInt64OrZero(log_attributes['response.headers.content_length'])) as b,
  countIf(toInt64OrZero(log_attributes['response.headers.content_length']) = 0) as sem
from logs
where source = 'edge_logs'
group by h, s
order by h
limit 2000
"""
_SQL_CHAVES = """
select arrayJoin(mapKeys(log_attributes)) as k, count() as n from logs
where source = 'edge_logs' and (k like '%length%' or k like '%path%') group by k order by n desc limit 30
"""


def _ref() -> str:
    url = str(_segredo("SUPABASE_URL") or "")
    return url.split("//")[-1].split(".")[0]


def _logs(sql: str, ini: dt.datetime, fim: dt.datetime) -> list:
    import httpx
    r = httpx.get(f"{API}/v1/projects/{_ref()}/analytics/endpoints/logs",
                  params={"sql": sql, "iso_timestamp_start": ini.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "iso_timestamp_end": fim.strftime("%Y-%m-%dT%H:%M:%SZ")},
                  headers={"Authorization": f"Bearer {_segredo('SUPABASE_PAT')}"}, timeout=40)
    if r.status_code != 200:
        if r.status_code in (401, 403):
            raise ErroToken(f"o token não tem permissão para ler os logs do projeto ({r.status_code}). Gere o token de novo "
                            "marcando a leitura de logs/analytics do projeto (analytics:read).")
        raise ErroToken(f"{r.status_code}: {r.text[:200]}")
    j = r.json()
    if j.get("error"):
        raise ErroToken(f"erro na consulta dos logs: {str(j['error'])[:200]}")
    return j.get("result") or []


def _cru():
    from core import db
    return db._criar_cliente(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


_GUARDADO: dict = {}
_PAUSA: dict = {}                         # medidor oficial indisponível / erro nos logs: não tenta de novo a cada clique


@st.cache_data(ttl=3600, show_spinner=False)
def _coletar_logs(hora: str, chave_segredo: str) -> dict:
    """Uma vez por hora: lê as últimas 24 h dos logs, junta com o que já está gravado e grava de volta (cerca de 10 KB)."""
    ini, fim = ciclo()
    agora = dt.datetime.now(dt.timezone.utc)
    linhas = _logs(_SQL_LOGS, agora - dt.timedelta(hours=24) + dt.timedelta(minutes=1), agora)
    global _GUARDADO
    cli = _cru()
    guardado = _GUARDADO
    if not guardado:                       # só lê do banco depois de um reinício do site
        try:
            r = cli.table("config_time").select("valor").eq("chave", "egress_logs").execute().data or []
            guardado = r[0]["valor"] if r else {}
        except Exception:
            guardado = {}
    if guardado.get("ini") != ini.isoformat():
        guardado = {"ini": ini.isoformat(), "horas": {}, "sem": 0, "n": 0}
    novas: dict = {}
    sem = n = 0
    for l in linhas:
        h = str(l.get("h", ""))
        if h[:10] < ini.isoformat():
            continue
        novas.setdefault(h, {})[str(l.get("s"))] = int(l.get("b") or 0)
        sem += int(l.get("sem") or 0)
        n += int(l.get("n") or 0)
    guardado["horas"].update(novas)        # hora já gravada é substituída pela leitura mais nova (que só cresce)
    limite = (agora - dt.timedelta(hours=48)).strftime("%Y-%m-%dT%H")
    for h in [h for h in guardado["horas"] if not h.startswith("D") and h < limite]:   # horas antigas viram um total do dia
        dia = guardado["horas"].setdefault("D" + h[:10], {})
        for k, b in guardado["horas"].pop(h).items():
            dia[k] = dia.get(k, 0) + b
    _GUARDADO = guardado
    guardado["sem"], guardado["n"] = sem, n  # últimas 24 h: respostas sem tamanho informado
    diag = ""
    total = sum(sum(v.values()) for v in guardado["horas"].values())
    if n and not total:
        try:
            diag = ", ".join(f"{c['k']}" for c in _logs(_SQL_CHAVES, agora - dt.timedelta(hours=6), agora))
        except Exception:
            diag = ""
    try:
        cli.table("config_time").upsert({"chave": "egress_logs", "valor": guardado, "atualizado_por": "medidor",
                                         "atualizado_em": agora.isoformat()}, on_conflict="chave").execute()
    except Exception:
        pass
    guardado["diag"] = diag
    return guardado


def _egress_logs(ini: dt.date, fim: dt.date) -> dict:
    import hashlib
    from collections import defaultdict
    chave = hashlib.sha1(f"{_segredo('SUPABASE_PAT')}|{_segredo('SUPABASE_URL')}".encode()).hexdigest()
    agora = dt.datetime.now(dt.timezone.utc)
    g = _coletar_logs(agora.strftime("%Y-%m-%dT%H"), chave)
    try:
        from zoneinfo import ZoneInfo
        fuso = ZoneInfo("America/Bahia")
    except Exception:
        fuso = dt.timezone(dt.timedelta(hours=-3))
    dias, partes = defaultdict(float), defaultdict(float)
    for h, svc in g["horas"].items():
        if h.startswith("D"):
            dia = h[1:]
        else:
            dia = dt.datetime.strptime(h, "%Y-%m-%dT%H").replace(tzinfo=dt.timezone.utc).astimezone(fuso).date().isoformat()
        for k, b in svc.items():
            dias[dia] += b / 1e9
            partes[k] += b / 1e9
    total = sum(partes.values())
    horas = sorted(h[1:] + "T00" if h.startswith("D") else h for h in g["horas"])
    desde = (dt.datetime.strptime(horas[0], "%Y-%m-%dT%H").replace(tzinfo=dt.timezone.utc) if horas else agora)
    total_dias = (fim - ini).days
    passados = max((agora.date() - ini).days + 1, 1)
    hoje_local = agora.astimezone(fuso).date()
    contados = max((hoje_local - desde.astimezone(fuso).date()).days + 1, 1)   # dias de calendário contados (hoje inteiro)
    return {"configurado": True, "fonte": "logs", "ini": ini, "fim": fim, "gb": total, "pct": total / COTA_GB,
            "partes": dict(partes), "dias": dict(dias), "dias_passados": passados, "dias_ciclo": total_dias,
            **_ritmo(total, contados, ini, fim, hoje_local), "desde": desde.astimezone(fuso),
            "sem_tamanho": (g.get("sem", 0), g.get("n", 0)), "diag": g.get("diag", "")}


def _ritmo(total_gb: float, dias_contados: int, ini: dt.date, fim: dt.date, hoje: dt.date) -> dict:
    """Média ideal por dia (5 GB / dias do ciclo), média atual (usado / dias contados, hoje conta como dia inteiro),
    previsão de fechamento no ritmo atual e o dia em que a cota acaba (None se não acaba antes de virar o ciclo)."""
    total_dias = (fim - ini).days
    restantes = max((fim - hoje).days, 0)                  # dias inteiros depois de hoje até virar
    media = total_gb / max(dias_contados, 1)
    sobra = max(COTA_GB - total_gb, 0)
    esgota = None
    if total_gb >= COTA_GB:
        esgota = hoje
    elif media > 0:
        dia = hoje + dt.timedelta(days=int(sobra / media))
        esgota = dia if dia < fim else None
    return {"media_ideal": COTA_GB / total_dias, "media_atual": media, "dias_contados": dias_contados,
            "projecao": total_gb + media * restantes, "esgota": esgota,
            "dias_fora": (fim - esgota).days if esgota else 0,
            "por_dia_restante": sobra / max(restantes + 1, 1)}


def egress() -> dict:
    """Saída do ciclo: total em GB, % da cota, divisão por serviço, saída por dia e projeção até o fim do ciclo."""
    if not configurado():
        return {"configurado": False}
    msg = token_invalido()
    if msg:
        return {"configurado": True, "erro": msg}
    ini, fim = ciclo()
    agora = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    fim_consulta = min(agora, dt.datetime.combine(fim, dt.time(), dt.timezone.utc))
    import time
    erro_antigo = _PAUSA.get("erro")
    if erro_antigo and time.time() - _PAUSA.get("t", 0) < 600:
        return {"configurado": True, "erro": erro_antigo}
    try:
        if time.time() - _PAUSA.get("sem_medidor", 0) < 6 * 3600:
            raise ErroToken("not available (guardado)")
        d = _meter("egress", f"{ini.isoformat()}T00:00:00Z", fim_consulta.strftime("%Y-%m-%dT%H:%M:%SZ"))
    except Exception as exc:
        if "not available" in str(exc) or str(exc)[:3] in ("403", "404"):
            if "guardado" not in str(exc):
                _PAUSA["sem_medidor"] = time.time()
            try:                       # medidor oficial ainda não liberado: usa os logs do Supabase
                _PAUSA.pop("erro", None)
                return _egress_logs(ini, fim)
            except Exception as exc2:
                _PAUSA.update(erro=str(exc2), t=time.time())
                return {"configurado": True, "erro": str(exc2)}
        _PAUSA.update(erro=str(exc), t=time.time())
        return {"configurado": True, "erro": str(exc)}
    if "erro" in d:
        return {"configurado": True, "erro": d["erro"]}
    at = (d.get("data") or {}).get("attributes") or {}
    resumo = at.get("summary") or {}
    total = _gb(resumo.get("quantity"))
    partes = {}
    for b in resumo.get("breakdown") or []:
        partes[str(b.get("key"))] = partes.get(str(b.get("key")), 0) + _gb(b.get("quantity"))
    for v in resumo.get("variants") or []:
        partes.setdefault(f"variante {v.get('variant')}", _gb(v.get("quantity")))
    dias: dict[str, float] = {}
    for b in at.get("buckets") or []:
        dia = str(b.get("start_at", ""))[:10]
        dias[dia] = dias.get(dia, 0) + _gb(b.get("quantity"))
    passados = max((fim_consulta.date() - ini).days + (fim_consulta.hour > 0), 1)
    total_dias = (fim - ini).days
    return {"configurado": True, "ini": ini, "fim": fim, "gb": total, "pct": total / COTA_GB, "partes": partes,
            "dias": dias, "dias_passados": passados, "dias_ciclo": total_dias,
            **_ritmo(total, passados, ini, fim, dt.datetime.now(dt.timezone.utc).date())}


def alerta() -> str:
    """'' (tranquilo), 'atencao' (passa da cota no ritmo atual ou já usou 70%) ou 'critico' (90% da cota)."""
    e = egress()
    if not e.get("configurado") or "erro" in e:
        return ""
    if e["pct"] >= .9:
        return "critico"
    if e["pct"] >= .7 or e["projecao"] > COTA_GB:
        return "atencao"
    return ""
