"""Banco em pasta (aplicativo para PC): imita o cliente do Supabase usado pelo PriceSense, gravando numa pasta
compartilhada (ex.: pasta do SharePoint sincronizada pelo OneDrive em cada PC).

Como funciona
- Tabelas: <pasta>/banco/<tabela>/<quem>.jsonl. Cada PC (usuário do Windows + nome do computador) grava SÓ no próprio
  arquivo, acrescentando uma linha por operação (inserir, atualizar, apagar, upsert). Ninguém disputa o mesmo arquivo,
  então o OneDrive nunca cria cópias em conflito. Para ler, juntam-se as linhas de todos os arquivos em ordem de horário.
  <pasta>/banco/<tabela>/_base.jsonl guarda a carga inicial (ex.: dados copiados do Supabase).
- Arquivos: <pasta>/arquivos/<bucket>/<caminho>, como arquivos comuns.
- A leitura fica guardada na memória e só é refeita quando algum arquivo da tabela muda (data ou tamanho).
"""
from __future__ import annotations

import base64
import datetime as dt
import getpass
import itertools
import json
import os
import re
import socket
import threading
import time
import uuid
from types import SimpleNamespace

_TRAVA = threading.RLock()
_SEQ = itertools.count()
_CACHE: dict[tuple, tuple] = {}          # (pasta, tabela) -> (assinatura dos arquivos, linhas)
_VER: dict[tuple, int] = {}              # versão da tabela na memória (muda a cada releitura ou gravação)
_INDICES: dict[tuple, dict] = {}         # (pasta, tabela, coluna, versão) -> valor -> [(posição, linha)]


def _agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def autor() -> str:
    """Quem grava: usuário do Windows + computador (um arquivo de registro por PC)."""
    try:
        u = getpass.getuser()
    except Exception:
        u = "usuario"
    return re.sub(r"[^A-Za-z0-9_.-]", "_", f"{u}@{socket.gethostname()}")[:80]


# ---------------------------------------------------------------- valores padrão das tabelas (como no Supabase)
_AGORA = object()
_UUID = object()
_INT = object()
PADROES: dict[str, dict] = {
    "relatorios": {"id": _UUID, "categoria": "Geral", "tags": [], "visibilidade": "Todos", "usuarios_permitidos": [],
                   "destaque": False, "visualizacoes": 0, "versao": 1, "criado_em": _AGORA, "atualizado_em": _AGORA,
                   "partes": 1, "setores_permitidos": [], "estados_permitidos": [], "combinar_publico": "e"},
    "relatorios_usuario": {"favorito": False},
    "solicitacoes_cluster": {"id": _INT, "status": "Pendente", "criado_em": _AGORA},
    "visoes_usuario": {"visao": {}, "atualizado_em": _AGORA},
    "encartes_campanhas": {"itens": 0, "filiais": 0, "status": "pendente", "atualizado_em": _AGORA},
    "backups_precificacao": {"criado_em": _AGORA, "resumo": {}},
    "aprovacoes_upload": {"resumo": {}, "status": "pendente", "criado_em": _AGORA},
    "trava_minima": {"atualizado_em": _AGORA},
    "parametros_preco": {"filial": "", "curva_a": 100, "curva_b": 100, "curva_c": 100, "delta_acima": 25,
                         "delta_abaixo": 15, "atualizado_em": _AGORA},
    "blocks_comercial": {"ativo": True, "criado_em": _AGORA},
    "sugestoes_preco": {"status": "pendente", "fora_parametros": False, "criado_em": _AGORA},
    "notificacoes": {"lida": False, "criado_em": _AGORA},
    "chat_mensagens": {"criado_em": _AGORA, "arquivos": []},
    "chat_leituras": {"lido_em": _AGORA},
    "precificacao_online": {"ativo": True, "iniciado_em": _AGORA, "versao": 0, "atualizado_em": _AGORA},
    "precos_target": {"importado_em": _AGORA},
    "target_flags": {"marcado": False, "atualizado_em": _AGORA},
    "usuarios": {"acessos_dia": 0},
}


def _com_padroes(tabela: str, rec: dict) -> dict:
    novo = dict(rec)
    for c, v in PADROES.get(tabela, {}).items():
        if novo.get(c) is None:
            if v is _AGORA:
                novo[c] = _agora()
            elif v is _UUID:
                novo[c] = str(uuid.uuid4())
            elif v is _INT:
                novo[c] = time.time_ns() // 1000 + next(_SEQ) % 1000          # único entre PCs na prática
            else:
                novo[c] = json.loads(json.dumps(v))
    return novo


# ---------------------------------------------------------------- comparação de valores (Postgres compara por tipo)
def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


def _igual(a, b) -> bool:
    if a == b:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).lower() == str(b).lower()
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None and not isinstance(a, str) and not isinstance(b, str):
        return na == nb
    return str(a) == str(b) or (na is not None and nb is not None and na == nb)


def _cmp(a, b) -> int:
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return (na > nb) - (na < nb)
    sa, sb_ = str(a), str(b)
    return (sa > sb_) - (sa < sb_)


def _chave(v):
    """Chave para comparar como _igual (número como número, texto como texto) dentro de um conjunto."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "b:" + str(v).lower()
    n = _num(v)
    return ("n", n) if n is not None else "s:" + str(v)


class _Conj(list):
    """Lista do filtro in_ com um conjunto pronto: com o cadastro inteiro (centenas de mil produtos) a comparação
    um a um levava minutos e a PriceMetrics ficava só carregando."""
    def __init__(self, itens):
        super().__init__(itens)
        self.k = {_chave(x) for x in self}


def _passa(r: dict, f: list) -> bool:
    op, c, v = f
    x = r.get(c)
    if op == "eq":
        return _igual(x, v)
    if op == "neq":
        return not _igual(x, v)
    if op == "in":
        if not isinstance(v, _Conj):
            v = f[2] = _Conj(v)
        return _chave(x) in v.k
    if op == "is":
        return x is None if (v is None or str(v).lower() == "null") else _igual(x, v)
    if x is None:
        return False
    if op == "gt":
        return _cmp(x, v) > 0
    if op == "gte":
        return _cmp(x, v) >= 0
    if op == "lt":
        return _cmp(x, v) < 0
    if op == "lte":
        return _cmp(x, v) <= 0
    return True


# ---------------------------------------------------------------- aplicar operações (mesma regra na gravação e na leitura)
def _aplicar(linhas: list[dict], op: dict) -> None:
    tipo, filtros, carga = op.get("op"), op.get("f") or [], op.get("p")
    if tipo == "insert":
        linhas.extend(dict(r) for r in carga)
    elif tipo == "upsert":
        chaves = op.get("c") or []
        indice = {tuple(str(r.get(c)) for c in chaves): i for i, r in enumerate(linhas)} if chaves else {}
        for rec in carga:
            k = tuple(str(rec.get(c)) for c in chaves)
            if chaves and k in indice:
                linhas[indice[k]].update(rec)
            else:
                indice[k] = len(linhas)
                linhas.append(dict(rec))
    elif tipo == "update":
        for r in linhas:
            if all(_passa(r, f) for f in filtros):
                r.update(carga)
    elif tipo == "delete":
        linhas[:] = [r for r in linhas if not all(_passa(r, f) for f in filtros)]
    elif tipo == "proporcoes":        # rpc atualizar_proporcoes: só produtos que já existem
        novos = {str(x["id_produto"]): x for x in carga}
        for r in linhas:
            x = novos.get(str(r.get("id_produto")))
            if x:
                r.update({"id_pai": x.get("id_pai"), "proporcao": x.get("proporcao")})
    elif tipo == "dim_import":        # rpc importar_dim_produto: atualiza quem existe (só campos preenchidos) e insere o resto
        idx = {str(r.get("id_produto")): r for r in linhas}
        for x in carga:
            r = idx.get(str(x.get("id_produto")))
            if r is not None:
                r.update({k: v for k, v in x.items() if v is not None})
            else:
                novo = dict(x)
                linhas.append(novo)
                idx[str(x.get("id_produto"))] = novo
    elif tipo == "dim_campo":         # rpc atualizar_linhas / preencher_unidades
        campo, so_vazio = op.get("campo"), bool(op.get("so_vazio"))
        novos = {str(x.get("id_produto")): str(x.get(campo) or "").strip().upper() for x in carga}
        for r in linhas:
            v = novos.get(str(r.get("id_produto")))
            if v and not (so_vazio and (r.get(campo) or "")):
                r[campo] = v
    elif tipo == "mais_um":           # rpc incrementar_visualizacao
        for r in linhas:
            if all(_passa(r, f) for f in filtros):
                r["visualizacoes"] = int(r.get("visualizacoes") or 0) + 1


class Banco:
    def __init__(self, pasta: str):
        self.pasta = os.path.abspath(pasta)
        self.quem = autor()

    def _dir(self, tabela: str) -> str:
        return os.path.join(self.pasta, "banco", re.sub(r"[^A-Za-z0-9_.-]", "_", tabela))

    def _arquivos(self, tabela: str) -> list[tuple[str, int, int]]:
        d = self._dir(tabela)
        try:
            nomes = sorted(n for n in os.listdir(d) if n.endswith(".jsonl"))
        except FileNotFoundError:
            return []
        out = []
        for n in nomes:
            try:
                s = os.stat(os.path.join(d, n))
                out.append((n, s.st_mtime_ns, s.st_size))
            except OSError:
                pass
        return out

    def linhas(self, tabela: str) -> list[dict]:
        """Estado atual da tabela (lista compartilhada; quem chama não deve alterar)."""
        assinatura = tuple(self._arquivos(tabela))
        chave = (self.pasta, tabela)
        with _TRAVA:
            guardado = _CACHE.get(chave)
            if guardado and guardado[0] == assinatura:
                return guardado[1]
            _VER[chave] = _VER.get(chave, 0) + 1
            ops = []
            for nome, _, _ in assinatura:
                try:
                    with open(os.path.join(self._dir(tabela), nome), encoding="utf-8") as fh:
                        for txt in fh:
                            txt = txt.strip()
                            if not txt:
                                continue
                            try:
                                op = json.loads(txt)
                            except ValueError:
                                continue      # linha incompleta (o OneDrive ainda está trazendo o arquivo)
                            if nome == "_base.jsonl":
                                op.setdefault("t", "0")
                            ops.append(op)
                except OSError:
                    continue
            ops.sort(key=lambda o: (str(o.get("t", "")), str(o.get("a", "")), int(o.get("s", 0))))
            linhas: list[dict] = []
            for op in ops:
                _aplicar(linhas, op)
            _CACHE[chave] = (assinatura, linhas)
            return linhas

    def indice(self, tabela: str, coluna: str) -> dict:
        """Linhas da tabela agrupadas pelo valor da coluna (busca por id sem varrer o cadastro inteiro)."""
        linhas = self.linhas(tabela)
        chave = (self.pasta, tabela, coluna, _VER.get((self.pasta, tabela), 0))
        with _TRAVA:
            ind = _INDICES.get(chave)
            if ind is None:
                ind = {}
                for pos, r in enumerate(linhas):
                    ind.setdefault(_chave(r.get(coluna)), []).append((pos, r))
                for k in [k for k in _INDICES if k[:3] == chave[:3]]:
                    _INDICES.pop(k, None)
                _INDICES[chave] = ind
            return ind

    def gravar(self, tabela: str, op: dict) -> None:
        op = {"t": f"{time.time_ns():020d}", "a": self.quem, "s": next(_SEQ), **op}
        txt = json.dumps(op, ensure_ascii=False, default=str, separators=(",", ":"))
        chave = (self.pasta, tabela)
        with _TRAVA:
            guardado = _CACHE.get(chave)
            em_dia = bool(guardado) and guardado[0] == tuple(self._arquivos(tabela))
            d = self._dir(tabela)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f"{self.quem}.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(txt + "\n")
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            # a tabela guardada na memória recebe a mesma operação: não precisa reler o arquivo inteiro a cada gravação
            if em_dia:
                _aplicar(guardado[1], json.loads(txt))
                _CACHE[chave] = (tuple(self._arquivos(tabela)), guardado[1])
                _VER[chave] = _VER.get(chave, 0) + 1

    def carga_inicial(self, tabela: str, registros: list[dict]) -> None:
        """Substitui a carga inicial (_base.jsonl) da tabela. Usado pela cópia do Supabase."""
        d = self._dir(tabela)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, "_base.jsonl.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            for i in range(0, len(registros), 5000):
                fh.write(json.dumps({"t": "0", "a": "_base", "s": i, "op": "insert", "p": registros[i:i + 5000]},
                                    ensure_ascii=False, default=str, separators=(",", ":")) + "\n")
        os.replace(tmp, os.path.join(d, "_base.jsonl"))


# ---------------------------------------------------------------- consultas no formato do cliente do Supabase
class _Resposta(SimpleNamespace):
    pass


class Consulta:
    def __init__(self, banco: Banco, tabela: str):
        self.b, self.tabela = banco, tabela
        self.filtros: list[list] = []
        self.modo, self.carga, self.conflito = "select", None, []
        self.colunas, self.contar, self.ordem, self.faixa = None, False, [], None

    # filtros
    def select(self, colunas: str = "*", count: str | None = None, **_k):
        txt = (colunas or "*").strip()
        self.colunas = None if txt == "*" else [c.strip() for c in txt.split(",") if c.strip()]
        self.contar = bool(count)
        return self

    def eq(self, c, v): self.filtros.append(["eq", c, v]); return self
    def neq(self, c, v): self.filtros.append(["neq", c, v]); return self
    def gt(self, c, v): self.filtros.append(["gt", c, v]); return self
    def gte(self, c, v): self.filtros.append(["gte", c, v]); return self
    def lt(self, c, v): self.filtros.append(["lt", c, v]); return self
    def lte(self, c, v): self.filtros.append(["lte", c, v]); return self
    def in_(self, c, vs): self.filtros.append(["in", c, _Conj(vs)]); return self
    def is_(self, c, v): self.filtros.append(["is", c, None if v is None else str(v)]); return self
    def order(self, c, desc=False, **_k): self.ordem.append((c, bool(desc))); return self
    def limit(self, n, **_k): self.faixa = (0, int(n) - 1); return self
    def range(self, a, b, **_k): self.faixa = (int(a), int(b)); return self

    # escrita
    def insert(self, rec, **_k): self.modo, self.carga = "insert", rec; return self
    def update(self, campos, **_k): self.modo, self.carga = "update", campos; return self
    def delete(self, **_k): self.modo = "delete"; return self

    def upsert(self, rec, on_conflict: str = "", **_k):
        self.modo, self.carga = "upsert", rec
        self.conflito = [c.strip() for c in (on_conflict or "").split(",") if c.strip()]
        return self

    def execute(self):
        t = self.tabela
        if self.modo in ("insert", "upsert"):
            recs = self.carga if isinstance(self.carga, list) else [self.carga]
            recs = [_com_padroes(t, json.loads(json.dumps(r, default=str))) for r in recs]
            if self.modo == "upsert" and not self.conflito:
                self.conflito = ["id"]
            self.b.gravar(t, {"op": self.modo, "p": recs, "c": self.conflito})
            return _Resposta(data=recs, count=None)
        if self.modo == "update":
            campos = json.loads(json.dumps(self.carga, default=str))
            afetadas = [dict(r, **campos) for r in self.b.linhas(t) if all(_passa(r, f) for f in self.filtros)]
            self.b.gravar(t, {"op": "update", "f": self.filtros, "p": campos})
            return _Resposta(data=afetadas, count=None)
        if self.modo == "delete":
            afetadas = [dict(r) for r in self.b.linhas(t) if all(_passa(r, f) for f in self.filtros)]
            self.b.gravar(t, {"op": "delete", "f": self.filtros})
            return _Resposta(data=afetadas, count=None)
        base = self.b.linhas(t)
        idx_f = next((f for f in self.filtros if f[0] in ("in", "eq") and f[2] is not None), None)
        if idx_f is not None and len(base) > 5000:
            ind = self.b.indice(t, idx_f[1])
            vals = idx_f[2] if idx_f[0] == "in" else [idx_f[2]]
            cand = sorted((par for k in {_chave(v) for v in vals} for par in ind.get(k, ())), key=lambda par: par[0])
            base = [r for _, r in cand]
        alvo = [r for r in base if all(_passa(r, f) for f in self.filtros)]
        total = len(alvo)
        for c, desc in reversed(self.ordem):
            vazios = [r for r in alvo if r.get(c) is None]
            cheios = [r for r in alvo if r.get(c) is not None]
            numericos = all(_num(r.get(c)) is not None and not isinstance(r.get(c), str) for r in cheios)
            cheios.sort(key=(lambda r: _num(r.get(c))) if numericos else (lambda r: str(r.get(c))), reverse=desc)
            alvo = vazios + cheios if desc else cheios + vazios          # como no Postgres: nulos no fim (crescente) ou no início (decrescente)
        if self.faixa:
            alvo = alvo[self.faixa[0]:self.faixa[1] + 1]
        if self.colunas:
            dados = [{c: r.get(c) for c in self.colunas} for r in alvo]
        else:
            dados = [dict(r) for r in alvo]
        return _Resposta(data=dados, count=total if self.contar else None)


class _Rpc:
    def __init__(self, banco: Banco, nome: str, params: dict):
        self.b, self.nome, self.params = banco, nome, params or {}

    def execute(self):
        if self.nome == "atualizar_proporcoes":
            dados = list(self.params.get("dados") or [])
            self.b.gravar("dim_produto", {"op": "proporcoes", "p": dados})
            existentes = {str(r.get("id_produto")) for r in self.b.linhas("dim_produto")}
            return _Resposta(data=sum(1 for x in dados if str(x.get("id_produto")) in existentes))
        if self.nome == "importar_dim_produto":
            dados = [{k: v for k, v in x.items()} for x in (self.params.get("dados") or []) if x.get("id_produto") is not None]
            existentes = {str(r.get("id_produto")) for r in self.b.linhas("dim_produto")}
            self.b.gravar("dim_produto", {"op": "dim_import", "p": dados})
            atual = sum(1 for x in dados if str(x["id_produto"]) in existentes)
            return _Resposta(data={"inseridos": len(dados) - atual, "atualizados": atual, "ignorados": 0})
        if self.nome in ("atualizar_linhas", "preencher_unidades"):
            campo = "linha" if self.nome == "atualizar_linhas" else "unidade_medida"
            dados = list(self.params.get("dados") or [])
            self.b.gravar("dim_produto", {"op": "dim_campo", "campo": campo, "so_vazio": self.nome == "preencher_unidades", "p": dados})
            return _Resposta(data=len(dados))
        if self.nome == "incrementar_visualizacao":
            self.b.gravar("relatorios", {"op": "mais_um", "f": [["eq", "id", self.params.get("rid")]]})
            return _Resposta(data=None)
        raise RuntimeError(f"Função {self.nome} não existe no banco em pasta.")


# ---------------------------------------------------------------- arquivos (Storage)
class Balde:
    def __init__(self, banco: Banco, nome: str):
        self.raiz = os.path.join(banco.pasta, "arquivos", re.sub(r"[^A-Za-z0-9_.-]", "_", nome))

    def _caminho(self, caminho: str) -> str:
        partes = [p for p in str(caminho).replace("\\", "/").split("/") if p not in ("", ".", "..")]
        return os.path.join(self.raiz, *partes)

    def upload(self, path, file, file_options=None, **_k):
        alvo = self._caminho(path)
        os.makedirs(os.path.dirname(alvo), exist_ok=True)
        dados = file if isinstance(file, (bytes, bytearray)) else open(file, "rb").read()
        tmp = f"{alvo}.{autor()}.tmp"
        with open(tmp, "wb") as fh:
            fh.write(bytes(dados))
        os.replace(tmp, alvo)
        return _Resposta(path=path)

    update = upload

    def download(self, path, *_a, **_k) -> bytes:
        alvo = self._caminho(path)
        if not os.path.isfile(alvo):
            raise FileNotFoundError(f"Arquivo não encontrado na pasta: {path}")
        with open(alvo, "rb") as fh:
            return fh.read()

    def remove(self, paths):
        for p in paths if isinstance(paths, (list, tuple)) else [paths]:
            try:
                os.remove(self._caminho(p))
            except OSError:
                pass
        return []

    def list(self, path: str = "", options: dict | None = None, *_a, **_k):
        d = self._caminho(path or "")
        busca = str((options or {}).get("search") or "")
        limite = int((options or {}).get("limit") or 1000)
        try:
            nomes = sorted(os.listdir(d))
        except FileNotFoundError:
            return []
        out = []
        for n in nomes:
            if n.endswith(".tmp") or (busca and busca not in n):
                continue
            p = os.path.join(d, n)
            if os.path.isdir(p):
                out.append({"name": n, "id": None, "updated_at": None, "created_at": None, "metadata": None})
                continue
            s = os.stat(p)
            quando = dt.datetime.fromtimestamp(s.st_mtime, dt.timezone.utc).isoformat()
            out.append({"name": n, "id": n, "updated_at": quando, "created_at": quando,
                        "metadata": {"size": s.st_size, "eTag": f"{s.st_mtime_ns}-{s.st_size}"}})
        return out[:limite]

    def create_signed_url(self, path, expires_in=3600, *_a, **_k):
        """No PC não há servidor de arquivos: o link carrega o próprio conteúdo (o navegador lê direto)."""
        b64 = base64.b64encode(self.download(path)).decode("ascii")
        return {"signedURL": "data:application/octet-stream;base64," + b64}


# ---------------------------------------------------------------- dados que já vêm com o programa
DADOS_INICIAIS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dados_iniciais")


def _semear(pasta: str) -> None:
    """Primeira abertura num notebook: copia para a pasta do usuário as tabelas e arquivos que vêm com o programa
    (app/dados_iniciais/banco e app/dados_iniciais/arquivos). Só copia o que ainda não existe: nada do usuário é trocado."""
    if not os.path.isdir(DADOS_INICIAIS):
        return
    import shutil
    origem = os.path.join(DADOS_INICIAIS, "banco")
    if os.path.isdir(origem):
        for t in os.listdir(origem):
            destino = os.path.join(pasta, "banco", t)
            if os.path.isdir(os.path.join(origem, t)) and not os.path.exists(destino):
                try:
                    shutil.copytree(os.path.join(origem, t), destino)
                except OSError:
                    pass
    origem = os.path.join(DADOS_INICIAIS, "arquivos")
    for raiz, _, arquivos in os.walk(origem):
        for n in arquivos:
            destino = os.path.join(pasta, "arquivos", os.path.relpath(raiz, origem), n)
            if not os.path.exists(destino):
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                try:
                    shutil.copy2(os.path.join(raiz, n), destino)
                except OSError:
                    pass


class Cliente:
    """Mesmo jeito de usar do cliente do Supabase: .table(), .storage.from_(), .rpc()."""

    def __init__(self, pasta: str):
        _semear(pasta)
        self.banco = Banco(pasta)
        self.storage = SimpleNamespace(from_=lambda nome: Balde(self.banco, nome))

    def tabelas(self) -> dict[str, int]:
        """Tabelas da pasta e quantas linhas cada uma tem (Administração > Sistema)."""
        d = os.path.join(self.banco.pasta, "banco")
        try:
            nomes = sorted(n for n in os.listdir(d) if os.path.isdir(os.path.join(d, n)))
        except FileNotFoundError:
            return {}
        return {n: len(self.banco.linhas(n)) for n in nomes}

    def substituir(self, tabela: str, linhas: list[dict]) -> int:
        """Troca a carga inicial da tabela (CSV exportado do Supabase); o que for feito no programa continua por cima."""
        self.banco.carga_inicial(tabela, linhas)
        return len(linhas)

    def gravar(self) -> None:
        """Cada operação já vai para o disco na hora (compatibilidade)."""

    def table(self, nome: str) -> Consulta:
        return Consulta(self.banco, nome)

    from_ = table

    def rpc(self, nome: str, params: dict | None = None) -> _Rpc:
        return _Rpc(self.banco, nome, params or {})
