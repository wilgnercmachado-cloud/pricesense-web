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
    try:
        d = _meter("egress", f"{ini.isoformat()}T00:00:00Z", fim_consulta.strftime("%Y-%m-%dT%H:%M:%SZ"))
    except Exception as exc:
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
    proj = total / passados * total_dias
    return {"configurado": True, "ini": ini, "fim": fim, "gb": total, "pct": total / COTA_GB, "partes": partes,
            "dias": dias, "projecao": proj, "dias_passados": passados, "dias_ciclo": total_dias,
            "por_dia_restante": max(COTA_GB - total, 0) / max(total_dias - passados, 1)}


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
