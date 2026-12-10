"""Banco do aplicativo para PC: imita o pedaço do cliente do Supabase que o site usa, gravando numa pasta do notebook.

- Tabelas: <pasta>/banco/<tabela>.json (lista de linhas). Ficam na memória e são gravadas no disco logo depois de cada
  mudança (em segundo plano, juntando várias gravações seguidas) e ao fechar o programa.
- Arquivos (Storage): <pasta>/arquivos/<bucket>/<caminho>.
- Funções do banco (rpc): as mesmas do Supabase usadas pelo site (cadastro de produtos, proporções, linhas, unidades).

Só um programa por pasta: cada notebook tem a sua pasta (C:\\Users\\<usuário>\\PriceSense).
"""
from __future__ import annotations

import atexit
import datetime as _dt
import json
import os
import re
import threading
import uuid
from types import SimpleNamespace

# padrões das colunas que o banco do site preenchia sozinho
_PADRAO = {
    "notificacoes": {"lida": False},
    "relatorios": {"visualizacoes": 0},
    "usuarios": {"status": "Pendente"},
}


def _agora() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _chave_ordem(v):
    if v is None:
        return (1, 0, "")
    if isinstance(v, bool):
        return (0, 0, int(v))
    if isinstance(v, (int, float)):
        return (0, 0, float(v))
    return (0, 1, str(v))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _cmp(a, b) -> int | None:
    """Compara como o Postgres compararia: números como número, o resto como texto (datas ISO comparam bem como texto)."""
    if a is None or b is None:
        return None
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None and not isinstance(a, str) and not isinstance(b, str):
        return (na > nb) - (na < nb)
    if na is not None and nb is not None and (isinstance(a, (int, float)) or isinstance(b, (int, float))):
        return (na > nb) - (na < nb)
    sa, sb = str(a), str(b)
    return (sa > sb) - (sa < sb)


def _igual(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).lower() == str(b).lower()
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return na == nb
    return str(a) == str(b)


def _like(v, padrao: str, sem_caixa: bool) -> bool:
    if v is None:
        return False
    rx = "^" + re.escape(padrao).replace("%", ".*").replace("_", ".").replace(r"\%", ".*").replace(r"\_", ".") + "$"
    return re.match(rx, str(v), re.I if sem_caixa else 0) is not None


class _Erro(Exception):
    pass


class _Consulta:
    def __init__(self, banco: "Cliente", tabela: str):
        self.b, self.t = banco, tabela
        self.op, self.cols, self.contar = "select", None, None
        self.filtros: list = []
        self.ordem: list = []
        self.ini, self.fim = 0, None
        self.valores = None
        self.conflito = None
        self.ignorar = False

    # ---------------------------------------------------------------- operações
    def select(self, cols: str = "*", count=None, **_):
        self.op, self.cols, self.contar = "select", cols, count
        return self

    def insert(self, linhas, **_):
        self.op, self.valores = "insert", linhas
        return self

    def upsert(self, linhas, on_conflict: str = "", ignore_duplicates: bool = False, **_):
        self.op, self.valores, self.conflito, self.ignorar = "upsert", linhas, on_conflict, ignore_duplicates
        return self

    def update(self, campos: dict, **_):
        self.op, self.valores = "update", campos
        return self

    def delete(self, **_):
        self.op = "delete"
        return self

    # ---------------------------------------------------------------- filtros
    def _f(self, fn):
        self.filtros.append(fn)
        return self

    def eq(self, c, v):
        return self._f(lambda r: _igual(r.get(c), v))

    def neq(self, c, v):
        return self._f(lambda r: r.get(c) is not None and not _igual(r.get(c), v))

    def in_(self, c, vs):
        vs = list(vs)
        return self._f(lambda r: any(_igual(r.get(c), v) for v in vs))

    def is_(self, c, v):
        if v is None or str(v).lower() == "null":
            return self._f(lambda r: r.get(c) is None)
        return self._f(lambda r: _igual(r.get(c), v))

    def gt(self, c, v):
        return self._f(lambda r: (_cmp(r.get(c), v) or 0) > 0)

    def gte(self, c, v):
        return self._f(lambda r: _cmp(r.get(c), v) is not None and _cmp(r.get(c), v) >= 0)

    def lt(self, c, v):
        return self._f(lambda r: (_cmp(r.get(c), v) or 0) < 0)

    def lte(self, c, v):
        return self._f(lambda r: _cmp(r.get(c), v) is not None and _cmp(r.get(c), v) <= 0)

    def like(self, c, p):
        return self._f(lambda r: _like(r.get(c), p, False))

    def ilike(self, c, p):
        return self._f(lambda r: _like(r.get(c), p, True))

    def match(self, d: dict):
        for c, v in d.items():
            self.eq(c, v)
        return self

    def contains(self, c, v):
        def f(r):
            x = r.get(c)
            if isinstance(x, list):
                return all(i in x for i in (v if isinstance(v, list) else [v]))
            if isinstance(x, dict) and isinstance(v, dict):
                return all(x.get(k) == w for k, w in v.items())
            return False
        return self._f(f)

    def filter(self, c, op, v):
        return getattr(self, {"in": "in_", "is": "is_"}.get(op, op))(c, v)

    # ---------------------------------------------------------------- ordem e páginas
    def order(self, c, desc: bool = False, **_):
        self.ordem.append((c, desc))
        return self

    def limit(self, n):
        self.fim = self.ini + int(n) - 1
        return self

    def range(self, a, b):
        self.ini, self.fim = int(a), int(b)
        return self

    def single(self):
        self.fim = self.ini
        return self

    maybe_single = single

    # ---------------------------------------------------------------- execução
    def _filtrar(self, linhas):
        return [r for r in linhas if all(f(r) for f in self.filtros)]

    def _projetar(self, r: dict) -> dict:
        if not self.cols or self.cols.strip() == "*":
            return dict(r)
        return {c: r.get(c) for c in (x.strip() for x in self.cols.split(",")) if c}

    def execute(self):
        with self.b.trava:
            linhas = self.b._tabela(self.t)
            if self.op == "select":
                achadas = self._filtrar(linhas)
                for c, desc in reversed(self.ordem):
                    achadas.sort(key=lambda r: _chave_ordem(r.get(c)), reverse=desc)
                total = len(achadas)
                achadas = achadas[self.ini: None if self.fim is None else self.fim + 1]
                return SimpleNamespace(data=[self._projetar(r) for r in achadas], count=total if self.contar else None)
            if self.op == "insert":
                novas = [self.b._completar(self.t, dict(r)) for r in (self.valores if isinstance(self.valores, list) else [self.valores])]
                linhas.extend(novas)
                self.b._mudou(self.t)
                return SimpleNamespace(data=[dict(r) for r in novas], count=None)
            if self.op == "upsert":
                chaves = [c.strip() for c in (self.conflito or "id").split(",") if c.strip()]
                idx = {tuple(str(r.get(c)) for c in chaves): r for r in linhas}
                saida = []
                for r in (self.valores if isinstance(self.valores, list) else [self.valores]):
                    k = tuple(str(r.get(c)) for c in chaves)
                    atual = idx.get(k)
                    if atual is not None:
                        if not self.ignorar:
                            atual.update(r)
                        saida.append(dict(atual))
                    else:
                        nova = self.b._completar(self.t, dict(r))
                        linhas.append(nova)
                        idx[k] = nova
                        saida.append(dict(nova))
                self.b._mudou(self.t)
                return SimpleNamespace(data=saida, count=None)
            if self.op == "update":
                achadas = self._filtrar(linhas)
                for r in achadas:
                    r.update(self.valores)
                if achadas:
                    self.b._mudou(self.t)
                return SimpleNamespace(data=[dict(r) for r in achadas], count=None)
            if self.op == "delete":
                fora = self._filtrar(linhas)
                if fora:
                    ids = {id(r) for r in fora}
                    linhas[:] = [r for r in linhas if id(r) not in ids]
                    self.b._mudou(self.t)
                return SimpleNamespace(data=[dict(r) for r in fora], count=None)
        raise _Erro(f"operação desconhecida: {self.op}")


class _Balde:
    """Storage: arquivos em <pasta>/arquivos/<bucket>/<caminho>."""

    def __init__(self, raiz: str):
        self.raiz = raiz

    def _arq(self, caminho: str) -> str:
        partes = [p for p in str(caminho).replace("\\", "/").split("/") if p not in ("", ".", "..")]
        return os.path.join(self.raiz, *partes)

    def upload(self, caminho, conteudo, opcoes=None, file_options=None, **_):
        alvo = self._arq(caminho)
        os.makedirs(os.path.dirname(alvo), exist_ok=True)
        if hasattr(conteudo, "read"):
            conteudo = conteudo.read()
        if isinstance(conteudo, str):
            if os.path.isfile(conteudo):
                with open(conteudo, "rb") as f:
                    conteudo = f.read()
            else:
                conteudo = conteudo.encode()
        tmp = alvo + ".tmp"
        with open(tmp, "wb") as f:
            f.write(conteudo)
        os.replace(tmp, alvo)
        return SimpleNamespace(path=caminho)

    update = upload

    def download(self, caminho, **_):
        try:
            with open(self._arq(caminho), "rb") as f:
                return f.read()
        except OSError as exc:
            raise _Erro(f"Arquivo não encontrado: {caminho}") from exc

    def list(self, pasta: str = "", opcoes=None, **_):
        opcoes = opcoes or {}
        base = self._arq(pasta)
        if not os.path.isdir(base):
            return []
        busca = str(opcoes.get("search") or "")
        saida = []
        for nome in sorted(os.listdir(base)):
            if busca and busca not in nome:
                continue
            p = os.path.join(base, nome)
            if nome.endswith(".tmp"):
                continue
            if os.path.isdir(p):
                saida.append({"name": nome, "id": None, "metadata": None})
                continue
            st = os.stat(p)
            quando = _dt.datetime.fromtimestamp(st.st_mtime, _dt.timezone.utc).isoformat()
            saida.append({"name": nome, "id": nome, "updated_at": quando, "created_at": quando,
                          "metadata": {"size": st.st_size, "eTag": f"{int(st.st_mtime_ns)}-{st.st_size}"}})
        return saida[: int(opcoes.get("limit") or 1000)]

    def remove(self, caminhos, **_):
        for c in caminhos or []:
            try:
                os.remove(self._arq(c))
            except OSError:
                pass
        return []

    def create_signed_url(self, caminho, segundos=3600, **_):
        return {"signedURL": "", "signedUrl": ""}

    def get_public_url(self, caminho, **_):
        return ""


class _Storage:
    def __init__(self, raiz: str):
        self.raiz = raiz

    def from_(self, bucket: str) -> _Balde:
        return _Balde(os.path.join(self.raiz, bucket))


class _Rpc:
    def __init__(self, banco: "Cliente", nome: str, params: dict):
        self.b, self.nome, self.p = banco, nome, params or {}

    def execute(self):
        fn = getattr(self.b, "_rpc_" + self.nome, None)
        if fn is None:
            raise _Erro(f"função {self.nome} não existe no aplicativo para PC")
        with self.b.trava:
            return SimpleNamespace(data=fn(self.p), count=None)


class Cliente:
    def __init__(self, pasta: str):
        self.pasta = pasta
        self.dir_banco = os.path.join(pasta, "banco")
        os.makedirs(self.dir_banco, exist_ok=True)
        os.makedirs(os.path.join(pasta, "arquivos"), exist_ok=True)
        self.trava = threading.RLock()
        self._tabs: dict[str, list] = {}
        self._sujas: set[str] = set()
        self._timer = None
        self.storage = _Storage(os.path.join(pasta, "arquivos"))
        atexit.register(self.gravar)

    # ---------------------------------------------------------------- tabelas em disco
    def _arquivo(self, tabela: str) -> str:
        return os.path.join(self.dir_banco, re.sub(r"[^\w.-]", "_", tabela) + ".json")

    def _tabela(self, tabela: str) -> list:
        t = self._tabs.get(tabela)
        if t is None:
            try:
                with open(self._arquivo(tabela), encoding="utf-8") as f:
                    t = json.load(f)
            except (OSError, ValueError):
                t = []
            self._tabs[tabela] = t
        return t

    def _completar(self, tabela: str, r: dict) -> dict:
        for c, v in _PADRAO.get(tabela, {}).items():
            r.setdefault(c, v)
        if "id" not in r or r["id"] is None:
            r["id"] = str(uuid.uuid4())
        r.setdefault("criado_em", _agora())
        return r

    def _mudou(self, tabela: str) -> None:
        self._sujas.add(tabela)
        if self._timer is None:
            self._timer = threading.Timer(1.0, self.gravar)
            self._timer.daemon = True
            self._timer.start()

    def gravar(self) -> None:
        with self.trava:
            self._timer = None
            for t in list(self._sujas):
                alvo = self._arquivo(t)
                tmp = alvo + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._tabs.get(t, []), f, ensure_ascii=False, default=str)
                os.replace(tmp, alvo)
            self._sujas.clear()

    def tabelas(self) -> dict[str, int]:
        """Tabelas gravadas e quantas linhas cada uma tem (tela de dados do PC)."""
        with self.trava:
            nomes = {n[:-5] for n in os.listdir(self.dir_banco) if n.endswith(".json")} | set(self._tabs)
            return {n: len(self._tabela(n)) for n in sorted(nomes)}

    def substituir(self, tabela: str, linhas: list[dict]) -> int:
        """Troca o conteúdo inteiro de uma tabela (importação dos CSV exportados do Supabase)."""
        with self.trava:
            self._tabs[tabela] = linhas
            self._mudou(tabela)
        self.gravar()
        return len(linhas)

    # ---------------------------------------------------------------- interface do cliente do Supabase
    def table(self, nome: str) -> _Consulta:
        return _Consulta(self, nome)

    from_ = table

    def rpc(self, nome: str, params: dict | None = None) -> _Rpc:
        return _Rpc(self, nome, params or {})

    # ---------------------------------------------------------------- funções do banco (as mesmas do Supabase)
    def _dim(self) -> tuple[list, dict]:
        t = self._tabela("dim_produto")
        return t, {str(r.get("id_produto")): r for r in t}

    def _rpc_importar_dim_produto(self, p):
        campos = ("id_fornecedor", "produto", "departamento", "id_categoria_comercial", "categoria_comercial", "id_marca",
                  "marca", "id_pai", "proporcao", "linha", "unidade_medida", "secaoprice", "estrategia")
        t, idx = self._dim()
        ins = upd = 0
        for r in p.get("dados") or []:
            if r.get("id_produto") is None:
                continue
            atual = idx.get(str(r["id_produto"]))
            if atual is not None:
                for c in campos:
                    if r.get(c) is not None:
                        atual[c] = r[c]
                upd += 1
            else:
                nova = {"id_produto": r["id_produto"], **{c: r.get(c) for c in campos}}
                t.append(nova)
                idx[str(r["id_produto"])] = nova
                ins += 1
        self._mudou("dim_produto")
        return {"inseridos": ins, "atualizados": upd, "ignorados": 0}

    def _rpc_atualizar_proporcoes(self, p):
        _, idx = self._dim()
        n = 0
        for d in p.get("dados") or []:
            r = idx.get(str(d.get("id_produto")))
            if r is not None:
                r["id_pai"], r["proporcao"] = d.get("id_pai"), d.get("proporcao")
                n += 1
        self._mudou("dim_produto")
        return n

    def _rpc_atualizar_linhas(self, p):
        _, idx = self._dim()
        n = 0
        for d in p.get("dados") or []:
            r, ln = idx.get(str(d.get("id_produto"))), str(d.get("linha") or "").strip().upper()
            if r is not None and ln:
                r["linha"] = ln
                n += 1
        self._mudou("dim_produto")
        return n

    def _rpc_preencher_unidades(self, p):
        _, idx = self._dim()
        n = 0
        for d in p.get("dados") or []:
            r, un = idx.get(str(d.get("id_produto"))), str(d.get("unidade_medida") or "").strip().upper()
            if r is not None and un and not (r.get("unidade_medida") or ""):
                r["unidade_medida"] = un
                n += 1
        self._mudou("dim_produto")
        return n

    def _rpc_incrementar_visualizacao(self, p):
        for r in self._tabela("relatorios"):
            if str(r.get("id")) == str(p.get("rid")):
                r["visualizacoes"] = int(r.get("visualizacoes") or 0) + 1
                self._mudou("relatorios")
        return None
