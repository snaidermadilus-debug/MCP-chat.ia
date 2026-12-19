"""Ferramentas avançadas de engenharia de software para o servidor MCP do TuxAssist v2.8.0."""
from __future__ import annotations

import ast
import datetime
import difflib
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import zipfile
from collections import Counter, defaultdict
from typing import Callable

from redacao import redigir_conteudo

_LOG_LOCK = threading.Lock()
_MAX_ARQUIVO_BYTES = 512 * 1024  # 512 KB para leitura/análise segura
_MAX_SAIDA_CHARS = 180_000

PASTAS_IGNORADAS_PADRAO = frozenset({
    "node_modules", ".git", "__pycache__", ".venv", "venv", "env",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache",
    "dist", "build", ".next", ".nuxt", "target", "coverage",
    ".tuxassist_backups", ".backup_original",
})
PASTAS_PROIBIDAS_BACKUP = frozenset({".git", ".tuxassist_backups", ".backup_original"})

EXTENSOES_LINGUAGEM = {
    ".py": "Python",
    ".pyw": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript (JSX)",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (TSX)",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".c": "C",
    ".h": "C/C++ Header",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++ Header",
    ".ino": "Arduino",
    ".json": "JSON",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".md": "Markdown",
    ".sh": "Shell",
    ".rs": "Rust",
    ".go": "Go",
    ".java": "Java",
    ".sql": "SQL",
    ".txt": "Texto",
}

ARQUIVOS_PRINCIPAIS = frozenset({
    "main.py", "app.py", "chat.py", "server.py", "servidor_mcp.py", "manage.py",
    "index.js", "index.ts", "server.js", "server.ts", "app.js", "app.ts", "App.tsx",
    "index.html", "package.json", "requirements.txt", "pyproject.toml", "setup.py",
    "Makefile", "CMakeLists.txt", "platformio.ini", "README.md", "tsconfig.json",
})

LINGUAGENS_SUPORTADAS_ESCRITA = {
    "python": ".py",
    "py": ".py",
    "javascript": ".js",
    "js": ".js",
    "typescript": ".ts",
    "ts": ".ts",
    "html": ".html",
    "css": ".css",
    "c": ".c",
    "cpp": ".cpp",
    "c++": ".cpp",
    "arduino": ".ino",
    "ino": ".ino",
    "json": ".json",
    "markdown": ".md",
    "md": ".md",
    "shell": ".sh",
    "sh": ".sh",
    "texto": ".txt",
    "txt": ".txt",
}


class ContextoServidorMCP:
    """Ponte entre as ferramentas de engenharia e o estado/segurança do servidor_mcp."""

    def __init__(
        self,
        obter_cwd: Callable[[], str],
        obter_project_root: Callable[[], str],
        resolver_leitura: Callable[[str, str | None], str],
        verificar_escrita: Callable[[str], None],
        eh_credencial: Callable[[str], bool],
        esta_dentro: Callable[[str, str], bool],
        obter_allowed_roots: Callable[[], list[str]],
        obter_read_only_roots: Callable[[], list[str]],
        obter_writable_roots: Callable[[], list[str]] | None = None,
    ):
        self.obter_cwd = obter_cwd
        self.obter_project_root = obter_project_root
        self.resolver_leitura = resolver_leitura
        self.verificar_escrita = verificar_escrita
        self.eh_credencial = eh_credencial
        self.esta_dentro = esta_dentro
        self.obter_allowed_roots = obter_allowed_roots
        self.obter_read_only_roots = obter_read_only_roots
        self.obter_writable_roots = obter_writable_roots

    def esta_somente_leitura(self, caminho: str) -> bool:
        somente = any(self.esta_dentro(caminho, r) for r in self.obter_read_only_roots())
        if not somente:
            return False
        if not callable(getattr(self, "obter_writable_roots", None)):
            return True
        return not any(self.esta_dentro(caminho, r) for r in self.obter_writable_roots())


def registrar_log_operacao(ferramenta: str, resumo: str, status: str = "ok") -> None:
    """Registra operação em log local sem expor segredos ou tokens."""
    caminho_log = os.environ.get("TUXASSIST_MCP_LOG") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".tuxassist_mcp.log"
    )
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linha = f"[{timestamp}] [{status.upper()}] {ferramenta}: {redigir_conteudo(resumo)[:400]}\n"
    with _LOG_LOCK:
        try:
            if os.path.exists(caminho_log) and os.path.getsize(caminho_log) > 512 * 1024:
                with open(caminho_log, "r", encoding="utf-8", errors="replace") as f:
                    linhas = f.readlines()[-500:]
                with open(caminho_log, "w", encoding="utf-8") as f:
                    f.writelines(linhas)
            with open(caminho_log, "a", encoding="utf-8") as f:
                f.write(linha)
        except OSError:
            pass


def _limitar_saida(texto: str) -> str:
    texto_limpo = redigir_conteudo(texto)
    if len(texto_limpo) > _MAX_SAIDA_CHARS:
        return texto_limpo[:_MAX_SAIDA_CHARS] + f"\n... [saída truncada: {len(texto_limpo)} chars, mostramos {_MAX_SAIDA_CHARS}]"
    return texto_limpo


def _arquivo_binario(caminho: str) -> bool:
    try:
        with open(caminho, "rb") as f:
            return b"\0" in f.read(8192)
    except OSError:
        return True


def _ler_texto_seguro(caminho: str, max_bytes: int = _MAX_ARQUIVO_BYTES) -> tuple[str | None, str | None]:
    """Lê arquivo texto respeitando limite de tamanho e detectando binários."""
    try:
        tamanho = os.path.getsize(caminho)
    except OSError as erro:
        return None, f"Erro ao obter tamanho: {erro}"
    if tamanho > max_bytes:
        return None, f"Arquivo excede o limite de leitura ({tamanho} bytes > {max_bytes} bytes)."
    if _arquivo_binario(caminho):
        return None, "Arquivo binário ignorado."
    try:
        with open(caminho, "r", encoding="utf-8", errors="replace") as f:
            return f.read(), None
    except OSError as erro:
        return None, f"Erro ao ler arquivo: {erro}"


def _coletar_arquivos(
    raiz_abs: str,
    ctx: ContextoServidorMCP,
    profundidade_maxima: int = 6,
    limite_arquivos: int = 200,
    incluir_ocultos: bool = False,
    incluir_ignorados: list[str] | None = None,
    extensoes: tuple[str, ...] | None = None,
) -> tuple[list[str], bool]:
    ignorados = set(PASTAS_IGNORADAS_PADRAO)
    if incluir_ignorados:
        ignorados.difference_update(str(p).strip() for p in incluir_ignorados if str(p).strip())

    arquivos_encontrados: list[str] = []
    truncado = False

    for atual, dirs, files in os.walk(raiz_abs):
        rel = os.path.relpath(atual, raiz_abs)
        prof = 0 if rel == "." else len(rel.split(os.sep))
        if prof >= profundidade_maxima:
            dirs.clear()
        else:
            dirs[:] = sorted(
                d for d in dirs
                if d not in ignorados and (incluir_ocultos or not d.startswith("."))
            )

        for nome in sorted(files):
            if not incluir_ocultos and nome.startswith("."):
                continue
            caminho = os.path.join(atual, nome)
            real_caminho = os.path.realpath(caminho)
            if not any(ctx.esta_dentro(real_caminho, r) for r in ctx.obter_allowed_roots()):
                continue
            if ctx.eh_credencial(caminho) or ctx.eh_credencial(real_caminho):
                continue
            if extensoes and os.path.splitext(nome)[1].lower() not in extensoes:
                continue
            arquivos_encontrados.append(caminho)
            if len(arquivos_encontrados) >= limite_arquivos:
                truncado = True
                break
        if truncado:
            break
    return arquivos_encontrados, truncado


# ---------------------------------------------------------------------------
# 1. explorar_projeto
# ---------------------------------------------------------------------------

def explorar_projeto_impl(
    ctx: ContextoServidorMCP,
    pasta: str = ".",
    profundidade_maxima: int = 5,
    limite_arquivos: int = 300,
    incluir_ocultos: bool = False,
    incluir_ignorados: list[str] | None = None,
) -> str:
    try:
        cwd = ctx.obter_cwd()
        raiz_abs = ctx.resolver_leitura(pasta, cwd)
        if not os.path.isdir(raiz_abs):
            return f"Erro: '{pasta}' não é um diretório válido ({raiz_abs})."

        prof_max = max(1, min(int(profundidade_maxima), 12))
        lim_arqs = max(10, min(int(limite_arquivos), 2000))
        ignorados = set(PASTAS_IGNORADAS_PADRAO)
        if incluir_ignorados:
            lista_inc = [incluir_ignorados] if isinstance(incluir_ignorados, str) else incluir_ignorados
            ignorados.difference_update(str(p).strip() for p in lista_inc if str(p).strip())

        extensoes = Counter()
        linguagens = Counter()
        principais: list[str] = []
        total_arquivos = 0
        total_pastas = 0
        truncado = False

        # Travessia em largura (BFS) por nível: garante que arquivos da raiz e níveis
        # superiores sejam sempre incluídos antes de descer em subpastas profundas.
        arvore_nos: dict[str, tuple[list[str], list[str]]] = {}
        fila: list[tuple[str, int]] = [(raiz_abs, 1)]
        pastas_registradas: set[str] = set()

        while fila and not truncado:
            dir_atual, prof = fila.pop(0)
            try:
                entradas = sorted(os.listdir(dir_atual), key=lambda n: n.lower())
            except OSError:
                continue

            subpastas: list[str] = []
            arquivos_dir: list[str] = []
            for nome in entradas:
                if not incluir_ocultos and nome.startswith("."):
                    continue
                caminho = os.path.join(dir_atual, nome)
                real_caminho = os.path.realpath(caminho)
                if not any(ctx.esta_dentro(real_caminho, r) for r in ctx.obter_allowed_roots()):
                    continue
                if os.path.isdir(caminho):
                    if nome not in ignorados:
                        subpastas.append(nome)
                else:
                    if not (ctx.eh_credencial(caminho) or ctx.eh_credencial(real_caminho)):
                        arquivos_dir.append(nome)

            arqs_aceitos: list[str] = []
            for nome in arquivos_dir:
                if total_arquivos >= lim_arqs:
                    truncado = True
                    break
                caminho = os.path.join(dir_atual, nome)
                total_arquivos += 1
                arqs_aceitos.append(nome)
                rel = os.path.relpath(caminho, raiz_abs)
                ext = os.path.splitext(nome)[1].lower() or "(sem extensão)"
                extensoes[ext] += 1
                lang = EXTENSOES_LINGUAGEM.get(ext)
                if lang:
                    linguagens[lang] += 1
                if nome in ARQUIVOS_PRINCIPAIS or ext == ".ino":
                    principais.append(rel)

            dirs_aceitas: list[str] = []
            if prof < prof_max and not truncado:
                for nome_d in subpastas:
                    caminho_d = os.path.join(dir_atual, nome_d)
                    if caminho_d not in pastas_registradas:
                        pastas_registradas.add(caminho_d)
                        total_pastas += 1
                        dirs_aceitas.append(nome_d)
                        fila.append((caminho_d, prof + 1))

            arvore_nos[dir_atual] = (dirs_aceitas, arqs_aceitos)

        linhas_arvore = [f"{os.path.basename(raiz_abs) or raiz_abs}/"]

        def montar_arvore(diretorio: str, prefixo: str) -> None:
            dirs_d, arqs_d = arvore_nos.get(diretorio, ([], []))
            itens = [(n, True) for n in dirs_d] + [(n, False) for n in arqs_d]
            for idx, (nome, eh_dir) in enumerate(itens):
                ultimo = idx == len(itens) - 1
                conector = "└── " if ultimo else "├── "
                if eh_dir:
                    linhas_arvore.append(f"{prefixo}{conector}{nome}/")
                    montar_arvore(os.path.join(diretorio, nome), prefixo + ("    " if ultimo else "│   "))
                else:
                    linhas_arvore.append(f"{prefixo}{conector}{nome}")

        montar_arvore(raiz_abs, "")

        langs_fmt = ", ".join(f"{k} ({v})" for k, v in linguagens.most_common()) or "Nenhuma linguagem de código identificada"
        exts_fmt = ", ".join(f"{k}: {v}" for k, v in extensoes.most_common(12)) or "Nenhum arquivo"
        princ_fmt = "\n".join(f"  - {p}" for p in principais[:25]) if principais else "  (nenhum marcador principal detectado)"
        aviso = f"\n[Aviso: limite de {lim_arqs} arquivos atingido; árvore parcial]" if truncado else ""

        registrar_log_operacao("explorar_projeto", f"{raiz_abs} ({total_arquivos} arqs, {total_pastas} pastas)")
        saida = (
            f"=== EXPLORAÇÃO DO PROJETO ===\n"
            f"Raiz analisada: {raiz_abs}\n"
            f"Resumo: {total_arquivos} arquivo(s), {total_pastas} subpasta(s)\n"
            f"Linguagens: {langs_fmt}\n"
            f"Extensões principais: {exts_fmt}\n"
            f"Arquivos principais identificados:\n{princ_fmt}\n\n"
            f"Árvore do projeto:\n" + "\n".join(linhas_arvore[:500]) + aviso
        )
        return _limitar_saida(saida)
    except Exception as erro:
        registrar_log_operacao("explorar_projeto", str(erro), "erro")
        return f"Erro ao explorar projeto: {erro}"


# ---------------------------------------------------------------------------
# 2. analisar_codigo
# ---------------------------------------------------------------------------

def _analisar_python_ast(caminho_rel: str, conteudo: str) -> dict:
    linhas = conteudo.splitlines()
    info = {
        "arquivo": caminho_rel,
        "linhas": len(linhas),
        "funcoes": [],
        "classes": [],
        "variaveis": [],
        "imports": [],
        "problemas": [],
        "blocos_hash": [],
    }
    try:
        arvore = ast.parse(conteudo, filename=caminho_rel)
    except SyntaxError as erro:
        info["problemas"].append(
            f"🔴 ERRO DE SINTAXE — {caminho_rel}:{erro.lineno or 1} — {erro.msg}"
        )
        return info

    nomes_usados: set[str] = set()
    importados: list[tuple[str, int]] = []

    for node in ast.walk(arvore):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            nomes_usados.add(node.id)
        elif isinstance(node, ast.Attribute):
            # Captura raiz de acesso a módulo
            atual = node
            while isinstance(atual, ast.Attribute):
                atual = atual.value
            if isinstance(atual, ast.Name):
                nomes_usados.add(atual.id)

    def _verificar_funcao_py(fn_node: ast.FunctionDef | ast.AsyncFunctionDef, prefixo: str = "") -> None:
        end_ln = getattr(fn_node, "end_lineno", fn_node.lineno) or fn_node.lineno
        tamanho_fn = end_ln - fn_node.lineno + 1
        nome_exibido = f"{prefixo}{fn_node.name}"
        if not prefixo:
            info["funcoes"].append(f"{fn_node.name} (L{fn_node.lineno}–L{end_ln}, {tamanho_fn} linhas)")
        if tamanho_fn > 90:
            info["problemas"].append(
                f"🟡 ARQUITETURA — {caminho_rel}:{fn_node.lineno} — Função '{nome_exibido}' muito longa ({tamanho_fn} linhas); considere modularizar."
            )
        for default in list(fn_node.args.defaults) + [d for d in fn_node.args.kw_defaults if d is not None]:
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                info["problemas"].append(
                    f"🟡 POSSÍVEL BUG — {caminho_rel}:{fn_node.lineno} — Argumento padrão mutável em '{nome_exibido}'."
                )
        corpo_real = [
            stmt for stmt in fn_node.body
            if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str))
        ]
        if len(corpo_real) == 1:
            unico = corpo_real[0]
            if isinstance(unico, ast.Pass) or (
                isinstance(unico, ast.Expr) and isinstance(unico.value, ast.Constant) and unico.value.value is Ellipsis
            ):
                info["problemas"].append(
                    f"🟡 INCOMPLETA — {caminho_rel}:{fn_node.lineno} — Função '{nome_exibido}' possui corpo vazio (pass/...)."
                )
            elif isinstance(unico, ast.Raise) and isinstance(unico.exc, ast.Call):
                if getattr(unico.exc.func, "id", "") == "NotImplementedError":
                    info["problemas"].append(
                        f"🟡 INCOMPLETA — {caminho_rel}:{fn_node.lineno} — Função '{nome_exibido}' levanta NotImplementedError."
                    )

    for node in arvore.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    nome_local = alias.asname or alias.name.split(".")[0]
                    info["imports"].append(alias.name)
                    importados.append((nome_local, node.lineno))
            else:
                mod = node.module or ""
                for alias in node.names:
                    info["imports"].append(f"{mod}.{alias.name}" if mod else alias.name)
                    if alias.name != "*":
                        importados.append((alias.asname or alias.name, node.lineno))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _verificar_funcao_py(node)
        elif isinstance(node, ast.ClassDef):
            end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
            metodos = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            info["classes"].append(f"{node.name} (L{node.lineno}–L{end_ln}, {len(metodos)} métodos)")
            for metodo in metodos:
                _verificar_funcao_py(metodo, prefixo=f"{node.name}.")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    info["variaveis"].append(f"{target.id} (L{node.lineno})")

    # Bare except e profundidade de aninhamento
    for node in ast.walk(arvore):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            info["problemas"].append(
                f"🟡 POSSÍVEL BUG — {caminho_rel}:{node.lineno} — Uso de 'except:' genérico sem tipo de exceção."
            )

    for nome_imp, ln in importados:
        if nome_imp not in nomes_usados and not nome_imp.startswith("_"):
            info["problemas"].append(
                f"🔵 IMPORT NÃO UTILIZADO — {caminho_rel}:{ln} — '{nome_imp}'."
            )

    for idx, linha in enumerate(linhas, start=1):
        if re.search(r"#\s*(TODO|FIXME|XXX|HACK)\b", linha, re.IGNORECASE):
            info["problemas"].append(
                f"🔵 PENDÊNCIA — {caminho_rel}:{idx} — {linha.strip()[:90]}"
            )

    # Janelas de 6 linhas normalizadas para detectar duplicação
    norm = [re.sub(r"\s+", " ", ln.strip()) for ln in linhas]
    for i in range(0, max(0, len(norm) - 5)):
        bloco = norm[i:i + 6]
        if all(len(x) > 8 and not x.startswith(("#", "import ", "from ")) for x in bloco):
            h = hashlib.md5("\n".join(bloco).encode("utf-8")).hexdigest()
            info["blocos_hash"].append((h, i + 1))

    return info


def _analisar_generico(caminho_rel: str, conteudo: str) -> dict:
    linhas = conteudo.splitlines()
    info = {
        "arquivo": caminho_rel,
        "linhas": len(linhas),
        "funcoes": [],
        "classes": [],
        "variaveis": [],
        "imports": [],
        "problemas": [],
        "blocos_hash": [],
    }
    padrao_fn = re.compile(
        r"^\s*(?:export\s+)?(?:async\s+)?(?:function\s+([A-Za-z_]\w*)|"
        r"(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"
    )
    padrao_fn_c = re.compile(
        r"^\s*(?:(?:static|inline|extern|virtual|constexpr|const|unsigned|signed)\s+)*"
        r"(?:void|int|long|short|char|float|double|bool|auto|size_t|uint\d+_t|int\d+_t|String|[A-Z][A-Za-z0-9_:]*(?:\s*[*&]+)?)"
        r"\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:const\s*)?(?:\{|$)"
    )
    palavras_controle_c = {"if", "for", "while", "switch", "catch", "return", "sizeof"}
    padrao_cls = re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_]\w*)")
    padrao_imp = re.compile(r"""^\s*(?:import\s+.*?\s+from\s+['"]([^'"]+)['"]|#include\s+[<"]([^>"]+)[>"])""")
    for idx, linha in enumerate(linhas, start=1):
        m_fn = padrao_fn.match(linha)
        if m_fn:
            nome = m_fn.group(1) or m_fn.group(2)
            info["funcoes"].append(f"{nome} (L{idx})")
        else:
            m_fnc = padrao_fn_c.match(linha)
            if m_fnc and m_fnc.group(1) not in palavras_controle_c:
                info["funcoes"].append(f"{m_fnc.group(1)} (L{idx})")
        m_cls = padrao_cls.match(linha)
        if m_cls:
            info["classes"].append(f"{m_cls.group(1)} (L{idx})")
        m_imp = padrao_imp.match(linha)
        if m_imp:
            info["imports"].append(m_imp.group(1) or m_imp.group(2))
        if re.search(r"(?://|/\*|#)\s*(TODO|FIXME|XXX)\b", linha, re.IGNORECASE):
            info["problemas"].append(f"🔵 PENDÊNCIA — {caminho_rel}:{idx} — {linha.strip()[:90]}")

    norm = [re.sub(r"\s+", " ", ln.strip()) for ln in linhas]
    for i in range(0, max(0, len(norm) - 5)):
        bloco = norm[i:i + 6]
        if all(len(x) > 8 and not x.startswith(("//", "/*", "*", "import ", "#include")) for x in bloco):
            h = hashlib.md5("\n".join(bloco).encode("utf-8")).hexdigest()
            info["blocos_hash"].append((h, i + 1))
    return info


def analisar_codigo_impl(
    ctx: ContextoServidorMCP,
    alvo: str = ".",
    limite_arquivos: int = 30,
    max_linhas_arquivo: int = 3000,
) -> str:
    try:
        cwd = ctx.obter_cwd()
        alvo_abs = ctx.resolver_leitura(alvo, cwd)
        if not os.path.exists(alvo_abs):
            return f"Erro: caminho '{alvo}' não existe ({alvo_abs})."

        if os.path.isfile(alvo_abs):
            if ctx.eh_credencial(alvo_abs):
                return "Leitura bloqueada: arquivo contém credenciais ou material privado."
            arquivos = [alvo_abs]
            base_rel = os.path.dirname(alvo_abs)
        else:
            lim = max(1, min(int(limite_arquivos), 100))
            exts = (".py", ".js", ".jsx", ".ts", ".tsx", ".c", ".cpp", ".h", ".hpp", ".ino")
            arquivos, _ = _coletar_arquivos(alvo_abs, ctx, profundidade_maxima=6, limite_arquivos=lim, extensoes=exts)
            base_rel = alvo_abs

        if not arquivos:
            return f"Nenhum arquivo de código-fonte suportado encontrado em '{alvo}'."

        resultados = []
        ocorrencias_hash: dict[str, list[tuple[str, int]]] = defaultdict(list)

        for caminho in arquivos:
            conteudo, erro_leitura = _ler_texto_seguro(caminho)
            rel = os.path.relpath(caminho, base_rel)
            if erro_leitura or conteudo is None:
                resultados.append({"arquivo": rel, "erro": erro_leitura})
                continue
            linhas = conteudo.splitlines()
            if len(linhas) > max_linhas_arquivo:
                conteudo = "\n".join(linhas[:max_linhas_arquivo])

            ext = os.path.splitext(caminho)[1].lower()
            eh_python = ext == ".py" or (
                not ext and bool(re.search(r"(?m)^\s*(?:async\s+)?def\s+[A-Za-z_]\w*\s*\(", conteudo))
            )
            info = _analisar_python_ast(rel, conteudo) if eh_python else _analisar_generico(rel, conteudo)
            for h, ln in info.pop("blocos_hash", []):
                ocorrencias_hash[h].append((rel, ln))
            resultados.append(info)

        duplicados = []
        vistos = set()
        for h, locs in ocorrencias_hash.items():
            if len(locs) >= 2:
                chave = tuple(locs[:4])
                if chave not in vistos:
                    vistos.add(chave)
                    loc_str = ", ".join(f"{arq}:{ln}" for arq, ln in locs[:4])
                    duplicados.append(f"🟡 CÓDIGO DUPLICADO — {loc_str} (bloco de 6+ linhas repetido)")

        linhas_saida = [f"=== ANÁLISE DE CÓDIGO ({len(resultados)} arquivo(s)) ==="]
        total_problemas = len(duplicados)
        for item in resultados:
            if "erro" in item:
                linhas_saida.append(f"\n• {item['arquivo']}: [ignorado: {item['erro']}]")
                continue
            total_problemas += len(item["problemas"])
            linhas_saida.append(f"\n• {item['arquivo']} ({item['linhas']} linhas)")
            if item["imports"]:
                linhas_saida.append(f"  Imports ({len(item['imports'])}): {', '.join(item['imports'][:12])}")
            if item["classes"]:
                linhas_saida.append(f"  Classes ({len(item['classes'])}): {', '.join(item['classes'][:10])}")
            if item["funcoes"]:
                linhas_saida.append(f"  Funções ({len(item['funcoes'])}): {', '.join(item['funcoes'][:15])}")
            if item["variaveis"]:
                linhas_saida.append(f"  Variáveis globais ({len(item['variaveis'])}): {', '.join(item['variaveis'][:10])}")
            if item["problemas"]:
                linhas_saida.append("  Achados:")
                for p in item["problemas"][:25]:
                    linhas_saida.append(f"    - {p}")

        if duplicados:
            linhas_saida.append("\nDuplicações detectadas:")
            for d in duplicados[:15]:
                linhas_saida.append(f"  - {d}")

        linhas_saida.append(f"\nResumo da análise: {len(resultados)} arquivo(s) analisado(s), {total_problemas} achado(s).")
        registrar_log_operacao("analisar_codigo", f"{alvo_abs} -> {total_problemas} achados")
        return _limitar_saida("\n".join(linhas_saida))
    except Exception as erro:
        registrar_log_operacao("analisar_codigo", str(erro), "erro")
        return f"Erro ao analisar código: {erro}"


# ---------------------------------------------------------------------------
# 3. escrever_codigo
# ---------------------------------------------------------------------------

def escrever_codigo_impl(
    ctx: ContextoServidorMCP,
    arquivo: str,
    conteudo: str,
    linguagem: str = "",
    sobrescrever: bool = False,
    criar_pastas: bool = True,
) -> str:
    try:
        cwd = ctx.obter_cwd()
        destino = ctx.resolver_leitura(arquivo, cwd)
        ctx.verificar_escrita(destino)

        if len(conteudo.encode("utf-8")) > _MAX_ARQUIVO_BYTES:
            return f"Erro: conteúdo excede o limite de {_MAX_ARQUIVO_BYTES} bytes."

        if linguagem:
            lang_norm = linguagem.strip().lower()
            if lang_norm not in LINGUAGENS_SUPORTADAS_ESCRITA:
                return f"Erro: linguagem '{linguagem}' não suportada. Suportadas: {', '.join(sorted(LINGUAGENS_SUPORTADAS_ESCRITA))}."

        ja_existe = os.path.exists(destino)
        if ja_existe and os.path.isdir(destino):
            return f"Erro: '{arquivo}' é um diretório."
        if ja_existe and not sobrescrever:
            return (
                f"Erro: o arquivo '{arquivo}' já existe. "
                "Use 'modificar_codigo' para edições localizadas ou defina sobrescrever=True se realmente desejar substituir o arquivo."
            )

        pasta_pai = os.path.dirname(destino)
        if pasta_pai and not os.path.exists(pasta_pai):
            if not criar_pastas:
                return f"Erro: diretório pai '{pasta_pai}' não existe e criar_pastas=False."
            os.makedirs(pasta_pai, exist_ok=True)

        # Validação prévia de sintaxe antes de gravar Python ou JSON
        ext = os.path.splitext(destino)[1].lower()
        lang_norm_val = (linguagem or "").strip().lower()
        aviso_sintaxe = ""
        if ext == ".py" or lang_norm_val in ("python", "py"):
            try:
                ast.parse(conteudo, filename=arquivo)
            except SyntaxError as erro_syn:
                return (
                    f"Erro de sintaxe Python antes de gravar '{arquivo}' (linha {erro_syn.lineno}): {erro_syn.msg}. "
                    "Corrija o código e tente novamente."
                )
        elif ext == ".json" or lang_norm_val == "json":
            try:
                json.loads(conteudo)
            except ValueError as erro_json:
                return f"Erro de sintaxe JSON antes de gravar '{arquivo}': {erro_json}."

        with open(destino, "w", encoding="utf-8") as f:
            f.write(conteudo)

        linhas = len(conteudo.splitlines())
        acao_txt = "sobrescrito" if ja_existe else "criado"
        registrar_log_operacao("escrever_codigo", f"{destino} ({acao_txt}, {linhas} linhas)")
        return f"Sucesso: arquivo '{arquivo}' {acao_txt} em '{destino}' ({linhas} linha(s)).{aviso_sintaxe}"
    except Exception as erro:
        registrar_log_operacao("escrever_codigo", str(erro), "erro")
        return f"Erro ao escrever código: {erro}"


# ---------------------------------------------------------------------------
# 4. modificar_codigo
# ---------------------------------------------------------------------------

def modificar_codigo_impl(
    ctx: ContextoServidorMCP,
    arquivo: str,
    operacao: str = "substituir",
    trecho_original: str = "",
    novo_trecho: str = "",
    substituir_todas: bool = False,
) -> str:
    try:
        op = (operacao or "substituir").strip().lower()
        operacoes_validas = {"substituir", "inserir_antes", "inserir_depois", "adicionar_fim", "remover"}
        if op not in operacoes_validas:
            return f"Erro: operação '{operacao}' inválida. Use: {', '.join(sorted(operacoes_validas))}."

        cwd = ctx.obter_cwd()
        destino = ctx.resolver_leitura(arquivo, cwd)
        ctx.verificar_escrita(destino)

        if not os.path.isfile(destino):
            return f"Erro: arquivo '{arquivo}' não encontrado ({destino})."

        conteudo_atual, erro_leitura = _ler_texto_seguro(destino)
        if erro_leitura or conteudo_atual is None:
            return f"Erro ao ler '{arquivo}': {erro_leitura}"

        if op == "adicionar_fim":
            if not novo_trecho:
                return "Erro: 'novo_trecho' é obrigatório para 'adicionar_fim'."
            separador = "" if (not conteudo_atual or conteudo_atual.endswith("\n")) else "\n"
            novo_conteudo = conteudo_atual + separador + novo_trecho
        else:
            if not trecho_original:
                return f"Erro: 'trecho_original' é obrigatório para a operação '{op}'."
            ocorrencias = conteudo_atual.count(trecho_original)
            if ocorrencias == 0:
                return (
                    f"Erro: o trecho original não foi encontrado em '{arquivo}'. "
                    "Leia o arquivo novamente com 'ler_arquivo' para confirmar o texto exato antes de editar."
                )
            if ocorrencias > 1 and not substituir_todas:
                return (
                    f"Erro: o trecho original aparece {ocorrencias} vezes em '{arquivo}'. "
                    "Forneça mais contexto em 'trecho_original' para torná-lo único ou use substituir_todas=True."
                )

            if op == "substituir":
                novo_conteudo = conteudo_atual.replace(trecho_original, novo_trecho) if substituir_todas else conteudo_atual.replace(trecho_original, novo_trecho, 1)
            elif op == "remover":
                novo_conteudo = conteudo_atual.replace(trecho_original, "") if substituir_todas else conteudo_atual.replace(trecho_original, "", 1)
            elif op == "inserir_antes":
                novo_conteudo = (
                    conteudo_atual.replace(trecho_original, novo_trecho + trecho_original)
                    if substituir_todas else conteudo_atual.replace(trecho_original, novo_trecho + trecho_original, 1)
                )
            else:  # inserir_depois
                novo_conteudo = (
                    conteudo_atual.replace(trecho_original, trecho_original + novo_trecho)
                    if substituir_todas else conteudo_atual.replace(trecho_original, trecho_original + novo_trecho, 1)
                )

        ext = os.path.splitext(destino)[1].lower()
        aviso = ""
        if ext == ".py":
            try:
                ast.parse(novo_conteudo, filename=arquivo)
            except SyntaxError as erro_syn:
                return (
                    f"Edição abortada: a modificação introduziria erro de sintaxe Python em '{arquivo}' "
                    f"(linha {erro_syn.lineno}: {erro_syn.msg})."
                )
        elif ext == ".json":
            try:
                json.loads(novo_conteudo)
            except ValueError as erro_json:
                return f"Edição abortada: a modificação geraria JSON inválido em '{arquivo}': {erro_json}."

        with open(destino, "w", encoding="utf-8") as f:
            f.write(novo_conteudo)

        diff = "\n".join(list(difflib.unified_diff(
            conteudo_atual.splitlines(),
            novo_conteudo.splitlines(),
            fromfile=f"a/{arquivo}",
            tofile=f"b/{arquivo}",
            lineterm="",
        ))[:60])

        registrar_log_operacao("modificar_codigo", f"{destino} ({op})")
        return _limitar_saida(f"Sucesso: '{arquivo}' modificado ({op}).{aviso}\n\nDiff:\n{diff}")
    except Exception as erro:
        registrar_log_operacao("modificar_codigo", str(erro), "erro")
        return f"Erro ao modificar código: {erro}"


# ---------------------------------------------------------------------------
# 5. corrigir_erros_codigo
# ---------------------------------------------------------------------------

def corrigir_erros_codigo_impl(
    ctx: ContextoServidorMCP,
    arquivo: str,
    mensagem_erro: str = "",
    trecho_original: str = "",
    novo_trecho: str = "",
) -> str:
    try:
        cwd = ctx.obter_cwd()
        destino = ctx.resolver_leitura(arquivo, cwd)
        if not os.path.isfile(destino):
            return f"Erro: arquivo '{arquivo}' não existe ({destino})."
        if ctx.eh_credencial(destino) or ctx.eh_credencial(os.path.realpath(destino)):
            return f"Erro: leitura bloqueada para arquivo de credenciais: '{arquivo}'."

        conteudo, erro_leitura = _ler_texto_seguro(destino)
        if erro_leitura or conteudo is None:
            return f"Erro ao ler '{arquivo}': {erro_leitura}"

        ext = os.path.splitext(destino)[1].lower()
        diagnosticos: list[str] = []

        # Extrair linha da mensagem de erro se informada
        linha_erro = None
        if mensagem_erro:
            m_ln = re.search(r"(?:line|linha|:)\s*(\d+)", mensagem_erro, re.IGNORECASE)
            if m_ln:
                linha_erro = int(m_ln.group(1))
                diagnosticos.append(f"Linha indicada no erro: {linha_erro}")

        # Se foi fornecida correção localizada, valida e aplica
        if trecho_original:
            ctx.verificar_escrita(destino)
            ocorrencias = conteudo.count(trecho_original)
            if ocorrencias == 0:
                return f"Erro: 'trecho_original' não encontrado em '{arquivo}'. Nenhuma alteração foi feita."
            if ocorrencias > 1:
                return (
                    f"Erro: 'trecho_original' aparece {ocorrencias} vezes em '{arquivo}'. "
                    "Forneça mais contexto em 'trecho_original' para garantir correção apenas no ponto exato do erro."
                )
            novo_conteudo = conteudo.replace(trecho_original, novo_trecho, 1)
            if ext == ".py":
                try:
                    ast.parse(novo_conteudo, filename=arquivo)
                except SyntaxError as e_syn:
                    return (
                        f"Correção rejeitada: o arquivo continuaria com erro de sintaxe "
                        f"na linha {e_syn.lineno}: {e_syn.msg}."
                    )
            elif ext == ".json":
                try:
                    json.loads(novo_conteudo)
                except ValueError as e_json:
                    return f"Correção rejeitada: JSON inválido ({e_json})."
            with open(destino, "w", encoding="utf-8") as f:
                f.write(novo_conteudo)

            verificacao = "Sintaxe Python validada com sucesso." if ext == ".py" else "Arquivo atualizado."
            if ext in (".js", ".mjs") and shutil.which("node"):
                proc = subprocess.run(["node", "--check", destino], capture_output=True, text=True, timeout=15)
                verificacao = "node --check: OK" if proc.returncode == 0 else f"node --check falhou: {proc.stderr.strip()}"

            registrar_log_operacao("corrigir_erros_codigo", f"{destino} corrigido")
            return _limitar_saida(f"Correção aplicada em '{arquivo}'.\nVerificação: {verificacao}")

        # Modo diagnóstico sem alteração
        if ext == ".py":
            try:
                ast.parse(conteudo, filename=arquivo)
                diagnosticos.append("Sintaxe Python (ast.parse): OK")
            except SyntaxError as e_syn:
                linha_erro = linha_erro or e_syn.lineno
                diagnosticos.append(f"SyntaxError na linha {e_syn.lineno}: {e_syn.msg}")

        linhas = conteudo.splitlines()
        contexto_txt = ""
        if linha_erro and 1 <= linha_erro <= len(linhas):
            ini = max(1, linha_erro - 4)
            fim = min(len(linhas), linha_erro + 4)
            trecho = [f"{i:>5}: {linhas[i - 1]}" for i in range(ini, fim + 1)]
            contexto_txt = "\nContexto:\n" + "\n".join(trecho)

        registrar_log_operacao("corrigir_erros_codigo", f"diagnóstico em {destino}")
        return _limitar_saida(
            f"=== DIAGNÓSTICO DE ERRO: {arquivo} ===\n"
            + ("\n".join(diagnosticos) if diagnosticos else "Nenhum erro de sintaxe estático detectado.")
            + contexto_txt
            + "\n\nPara aplicar a correção localizada, chame novamente informando 'trecho_original' e 'novo_trecho'."
        )
    except Exception as erro:
        registrar_log_operacao("corrigir_erros_codigo", str(erro), "erro")
        return f"Erro ao diagnosticar/corrigir código: {erro}"


# ---------------------------------------------------------------------------
# 6. navegar_codigo
# ---------------------------------------------------------------------------

def navegar_codigo_impl(
    ctx: ContextoServidorMCP,
    consulta: str,
    pasta: str = ".",
    tipo: str = "todos",
    limite_resultados: int = 60,
) -> str:
    try:
        termo = (consulta or "").strip()
        if not termo:
            return "Erro: informe o símbolo, função, classe, variável ou módulo em 'consulta'."
        tipo_norm = (tipo or "todos").strip().lower()
        tipos_validos = {"todos", "definicao", "referencia", "import", "classe", "funcao"}
        if tipo_norm not in tipos_validos:
            return f"Erro: tipo '{tipo}' inválido. Use: {', '.join(sorted(tipos_validos))}."

        cwd = ctx.obter_cwd()
        raiz_abs = ctx.resolver_leitura(pasta, cwd)
        if not os.path.exists(raiz_abs):
            return f"Erro: pasta '{pasta}' não existe ({raiz_abs})."
        if os.path.isfile(raiz_abs) and (ctx.eh_credencial(raiz_abs) or ctx.eh_credencial(os.path.realpath(raiz_abs))):
            return f"Erro: leitura bloqueada para arquivo de credenciais: '{pasta}'."

        lim = max(1, min(int(limite_resultados), 200))
        exts = (".py", ".js", ".jsx", ".ts", ".tsx", ".c", ".cpp", ".h", ".hpp", ".ino")
        arquivos = [raiz_abs] if os.path.isfile(raiz_abs) else _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=8, limite_arquivos=400, extensoes=exts)[0]

        definicoes: list[str] = []
        imports: list[str] = []
        referencias: list[str] = []
        padrao_termo = re.compile(rf"\b{re.escape(termo)}\b")

        for caminho in arquivos:
            conteudo, erro_leitura = _ler_texto_seguro(caminho)
            if erro_leitura or conteudo is None or termo not in conteudo:
                continue
            rel = os.path.relpath(caminho, raiz_abs if os.path.isdir(raiz_abs) else os.path.dirname(raiz_abs))
            linhas = conteudo.splitlines()
            ext = os.path.splitext(caminho)[1].lower()

            if ext == ".py":
                try:
                    arvore = ast.parse(conteudo)
                    linhas_def = set()
                    linhas_imp = set()
                    for node in ast.walk(arvore):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == termo:
                            if tipo_norm in ("todos", "definicao", "funcao"):
                                definicoes.append(f"[DEF FUNC] {rel}:{node.lineno} | {linhas[node.lineno - 1].strip()}")
                                linhas_def.add(node.lineno)
                        elif isinstance(node, ast.ClassDef) and node.name == termo:
                            if tipo_norm in ("todos", "definicao", "classe"):
                                definicoes.append(f"[DEF CLASS] {rel}:{node.lineno} | {linhas[node.lineno - 1].strip()}")
                                linhas_def.add(node.lineno)
                        elif isinstance(node, ast.Assign):
                            for tgt in node.targets:
                                if isinstance(tgt, ast.Name) and tgt.id == termo and tipo_norm in ("todos", "definicao"):
                                    definicoes.append(f"[DEF VAR]  {rel}:{node.lineno} | {linhas[node.lineno - 1].strip()}")
                                    linhas_def.add(node.lineno)
                        elif isinstance(node, (ast.Import, ast.ImportFrom)):
                            nomes_imp = [a.name for a in node.names] + ([node.module] if getattr(node, "module", None) else [])
                            if any(termo in (n or "") for n in nomes_imp):
                                if tipo_norm in ("todos", "import"):
                                    imports.append(f"[IMPORT]   {rel}:{node.lineno} | {linhas[node.lineno - 1].strip()}")
                                    linhas_imp.add(node.lineno)
                    if tipo_norm in ("todos", "referencia"):
                        for idx, ln in enumerate(linhas, start=1):
                            if idx not in linhas_def and idx not in linhas_imp and padrao_termo.search(ln):
                                referencias.append(f"[REF]      {rel}:{idx} | {ln.strip()}")
                    continue
                except SyntaxError:
                    pass

            padrao_def_c = re.compile(
                r"^\s*(?:(?:static|inline|extern|virtual|constexpr|const|unsigned|signed)\s+)*"
                r"[A-Za-z_][A-Za-z0-9_:*&<>\s]*\s+" + re.escape(termo) + r"\s*\([^;]*\)\s*(?:const\s*)?(?:\{|$)"
            )
            for idx, ln in enumerate(linhas, start=1):
                if not padrao_termo.search(ln):
                    continue
                s = ln.strip()
                eh_def_js = re.match(r"^(?:export\s+)?(?:async\s+)?function\s+" + re.escape(termo) + r"\b", s) or re.match(r"^(?:export\s+)?class\s+" + re.escape(termo) + r"\b", s)
                eh_def_c = ext in (".c", ".cpp", ".cc", ".h", ".hpp", ".ino") and bool(padrao_def_c.match(ln)) and not s.startswith(("return ", "if ", "while ", "for "))
                if eh_def_js or eh_def_c:
                    if tipo_norm in ("todos", "definicao", "funcao", "classe"):
                        definicoes.append(f"[DEF]      {rel}:{idx} | {s}")
                elif re.match(r"^(?:import\b|#include\b)", s):
                    if tipo_norm in ("todos", "import"):
                        imports.append(f"[IMPORT]   {rel}:{idx} | {s}")
                elif tipo_norm in ("todos", "referencia"):
                    referencias.append(f"[REF]      {rel}:{idx} | {s}")

        todos = (definicoes + imports + referencias)[:lim]
        if not todos:
            return f"Nenhuma ocorrência de '{termo}' encontrada em '{pasta}'."

        registrar_log_operacao("navegar_codigo", f"consulta='{termo}' -> {len(todos)} resultado(s)")
        return _limitar_saida(
            f"=== NAVEGAÇÃO DE CÓDIGO: '{termo}' ===\n"
            f"Definições: {len(definicoes)} | Imports: {len(imports)} | Referências: {len(referencias)}\n\n"
            + "\n".join(todos)
        )
    except Exception as erro:
        registrar_log_operacao("navegar_codigo", str(erro), "erro")
        return f"Erro ao navegar no código: {erro}"


# ---------------------------------------------------------------------------
# 7. executar_compilacao
# ---------------------------------------------------------------------------

def _resolver_tsc(raiz_abs: str) -> tuple[list[str] | None, str | None]:
    """Localiza e testa um compilador TypeScript realmente executável (compatível com Termux)."""
    candidatos: list[str] = []
    for p in (
        os.path.join(raiz_abs, "node_modules", "typescript", "bin", "tsc"),
        os.path.join(raiz_abs, "node_modules", ".bin", "tsc"),
    ):
        if os.path.isfile(p):
            candidatos.append(p)
    which_tsc = shutil.which("tsc")
    if which_tsc and which_tsc not in candidatos:
        candidatos.append(which_tsc)

    if not candidatos:
        return None, "Compilador TypeScript (tsc) não encontrado sem instalação."

    node_bin = shutil.which("node")
    ultimo_erro = "Nenhum executável tsc funcional encontrado."
    for cand in candidatos:
        real = os.path.realpath(cand)
        tentativas: list[list[str]] = []
        if node_bin:
            tentativas.append([node_bin, real])
        tentativas.append([cand])
        for prefixo in tentativas:
            try:
                proc = subprocess.run(
                    prefixo + ["--version"],
                    cwd=raiz_abs,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if proc.returncode == 0:
                    return prefixo, None
                ultimo_erro = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip().splitlines()[0]
            except OSError as erro_os:
                ultimo_erro = str(erro_os)
            except subprocess.TimeoutExpired:
                ultimo_erro = "timeout ao verificar tsc"
    return None, f"tsc indisponível neste ambiente ({ultimo_erro})."


def _detectar_comando_compilacao(ctx: ContextoServidorMCP, raiz_abs: str, alvo: str, tipo_projeto: str) -> tuple[str, list[str] | None, str | None, str | None]:
    tipo = (tipo_projeto or "auto").strip().lower()
    alvo_path = ctx.resolver_leitura(alvo, raiz_abs) if alvo else ""

    if tipo == "auto":
        if alvo_path and os.path.isfile(alvo_path):
            ext = os.path.splitext(alvo_path)[1].lower()
            mapa_ext = {".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript", ".c": "c", ".cpp": "cpp", ".cc": "cpp", ".ino": "arduino"}
            tipo = mapa_ext.get(ext, "auto")
        if tipo == "auto":
            if os.path.isfile(os.path.join(raiz_abs, "platformio.ini")):
                tipo = "esp32"
            elif os.path.isfile(os.path.join(raiz_abs, "Makefile")):
                tipo = "makefile"
            elif os.path.isfile(os.path.join(raiz_abs, "tsconfig.json")):
                tipo = "typescript"
            elif os.path.isfile(os.path.join(raiz_abs, "package.json")):
                # Projetos mistos (Python + package.json sem script "build")
                # continuam sendo validados como Python; um projeto Node sem
                # build não deve fingir sucesso nem esconder a parte Python.
                pkg_node = os.path.join(raiz_abs, "package.json")
                node_tem_build = True
                try:
                    with open(pkg_node, encoding="utf-8") as f:
                        dados_pkg = json.load(f)
                    if not isinstance(dados_pkg, dict):
                        raise ValueError("package.json não contém um objeto JSON")
                    scripts = dados_pkg.get("scripts", {})
                    build = scripts.get("build") if isinstance(scripts, dict) else None
                    node_tem_build = isinstance(build, str) and bool(build.strip())
                except Exception:
                    node_tem_build = True  # mantém o erro real de package.json no ramo node
                try:
                    nomes_raiz = os.listdir(raiz_abs)
                except OSError:
                    nomes_raiz = []
                tem_python = (
                    any(f.endswith(".py") for f in nomes_raiz)
                    or os.path.isfile(os.path.join(raiz_abs, "requirements.txt"))
                    or os.path.isfile(os.path.join(raiz_abs, "pyproject.toml"))
                )
                tipo = "python" if (not node_tem_build and tem_python) else "node"
            elif any(f.endswith(".ino") for f in os.listdir(raiz_abs)):
                tipo = "arduino"
            elif any(f.endswith((".js", ".mjs", ".cjs")) for f in os.listdir(raiz_abs)) and not any(f.endswith(".py") for f in os.listdir(raiz_abs)):
                tipo = "javascript"
            else:
                tipo = "python"

    if tipo == "python":
        if alvo_path and os.path.isfile(alvo_path):
            return "python", [sys.executable, "-m", "py_compile", alvo_path], None, None
        return "python", [sys.executable, "-m", "compileall", "-q", "-x", "node_modules|venv|\\.venv|\\.git|__pycache__", raiz_abs], None, None

    if tipo in ("node", "javascript"):
        if alvo_path and os.path.isfile(alvo_path):
            if not shutil.which("node"):
                return tipo, None, "Node.js não está instalado no ambiente.", None
            return tipo, ["node", "--check", alvo_path], None, None
        pkg = os.path.join(raiz_abs, "package.json")
        if os.path.isfile(pkg):
            try:
                with open(pkg, encoding="utf-8") as f:
                    dados_pkg = json.load(f)
                if not isinstance(dados_pkg, dict):
                    raise ValueError("package.json não contém um objeto JSON")
                scripts = dados_pkg.get("scripts", {})
                if not isinstance(scripts, dict):
                    scripts = {}
            except Exception as erro_pkg:
                return tipo, None, f"package.json inválido: {erro_pkg}", None
            build = scripts.get("build")
            if not isinstance(build, str) or not build.strip():
                return tipo, None, "package.json não define um script 'build'; use validar_projeto para verificar a sintaxe.", None
            if not shutil.which("npm"):
                return tipo, None, "npm não encontrado no ambiente para executar o script 'build'.", None
            return tipo, ["npm", "run", "build"], None, None
        if not shutil.which("node"):
            return tipo, None, "Node.js/npm não encontrados no ambiente.", None
        return tipo, None, "Informe um arquivo JavaScript em 'alvo' ou defina um script 'build' no package.json.", None

    if tipo == "typescript":
        cmd_tsc, erro_tsc = _resolver_tsc(raiz_abs)
        if not cmd_tsc:
            return "typescript", None, erro_tsc, None
        args_tsc = ["--noEmit"]
        if alvo_path and os.path.isfile(alvo_path) and not os.path.isfile(os.path.join(raiz_abs, "tsconfig.json")):
            args_tsc.append(alvo_path)
        return "typescript", cmd_tsc + args_tsc, None, None

    if tipo in ("c", "cpp"):
        comp = shutil.which("gcc" if tipo == "c" else "g++") or shutil.which("clang" if tipo == "c" else "clang++")
        if not comp:
            return tipo, None, f"Compilador {'C' if tipo == 'c' else 'C++'} (gcc/g++/clang) não encontrado.", None
        if not alvo_path or not os.path.isfile(alvo_path):
            return tipo, None, f"Informe o arquivo-fonte em 'alvo' para compilar {tipo.upper()}.", None
        tmp_f = tempfile.NamedTemporaryFile(prefix="tuxassist_build_", suffix=".out", delete=False)
        out_tmp = tmp_f.name
        tmp_f.close()
        return tipo, [comp, "-Wall", "-Wextra", alvo_path, "-o", out_tmp], None, out_tmp

    if tipo == "makefile":
        make = shutil.which("make")
        if not make:
            return "makefile", None, "Utilitário 'make' não encontrado no ambiente.", None
        return "makefile", [make], None, None

    if tipo in ("esp32", "arduino"):
        if shutil.which("pio"):
            return tipo, ["pio", "run"], None, None
        if shutil.which("arduino-cli"):
            return tipo, ["arduino-cli", "compile", raiz_abs], None, None
        return tipo, None, "PlatformIO ('pio') ou 'arduino-cli' não encontrados no ambiente.", None

    return tipo, None, f"Tipo de projeto '{tipo_projeto}' não reconhecido.", None


def executar_compilacao_impl(
    ctx: ContextoServidorMCP,
    pasta: str = ".",
    alvo: str = "",
    tipo_projeto: str = "auto",
    timeout_segundos: int = 45,
) -> str:
    out_tmp = None
    try:
        cwd = ctx.obter_cwd()
        raiz_abs = ctx.resolver_leitura(pasta, cwd)
        if not os.path.isdir(raiz_abs):
            return f"Erro: diretório '{pasta}' não existe ({raiz_abs})."
        if ctx.esta_somente_leitura(raiz_abs):
            return "Erro: compilação bloqueada em diretório autorizado somente para leitura."

        tipo_detectado, cmd, erro_det, out_tmp = _detectar_comando_compilacao(ctx, raiz_abs, alvo, tipo_projeto)
        if erro_det or not cmd:
            return f"Compilação não executada ({tipo_detectado}): {erro_det}"

        timeout = max(5, min(int(timeout_segundos), 120))
        proc = subprocess.run(cmd, cwd=raiz_abs, capture_output=True, text=True, timeout=timeout)
        saida = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        status_str = "SUCESSO" if proc.returncode == 0 else "FALHOU"

        registrar_log_operacao("executar_compilacao", f"{tipo_detectado} ({status_str}, rc={proc.returncode})")
        return _limitar_saida(
            f"=== RESULTADO DA COMPILAÇÃO ===\n"
            f"Tipo detectado: {tipo_detectado}\n"
            f"Comando: {' '.join(cmd)}\n"
            f"Código de saída: {proc.returncode}\n"
            f"Resultado: {status_str}\n\n"
            f"Saída:\n{saida or '(sem mensagens de saída)'}"
        )
    except subprocess.TimeoutExpired:
        return f"Erro: compilação excedeu o tempo limite de {timeout_segundos}s."
    except Exception as erro:
        registrar_log_operacao("executar_compilacao", str(erro), "erro")
        return f"Erro ao executar compilação: {erro}"
    finally:
        if out_tmp and os.path.exists(out_tmp):
            try:
                os.remove(out_tmp)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 8. gerenciar_dependencias
# ---------------------------------------------------------------------------

def _extrair_nome_pep508(spec: str) -> str:
    limpo = spec.split(";", 1)[0].strip()
    return re.split(r"[<>=!~;\[\s]", limpo, maxsplit=1)[0].strip()


def _ler_dependencias_projeto(raiz_abs: str) -> dict:
    info = {
        "python_manifest": [],
        "python_opcional": [],
        "node_manifest": [],
        "platformio": [],
        "arquivos_encontrados": [],
    }

    req = os.path.join(raiz_abs, "requirements.txt")
    if os.path.isfile(req):
        info["arquivos_encontrados"].append("requirements.txt")
        with open(req, encoding="utf-8", errors="replace") as f:
            for ln in f:
                s = ln.strip()
                if s and not s.startswith(("#", "-r", "--")):
                    nome = _extrair_nome_pep508(s)
                    if nome:
                        info["python_manifest"].append((nome, s))

    pyproj = os.path.join(raiz_abs, "pyproject.toml")
    if os.path.isfile(pyproj):
        info["arquivos_encontrados"].append("pyproject.toml")
        try:
            with open(pyproj, "rb") as f:
                dados_toml = tomllib.load(f)
            proj_sec = dados_toml.get("project") or {}
            for dep in proj_sec.get("dependencies") or []:
                if isinstance(dep, str):
                    nome = _extrair_nome_pep508(dep)
                    if nome:
                        info["python_manifest"].append((nome, dep))
            opt_deps = proj_sec.get("optional-dependencies") or {}
            if isinstance(opt_deps, dict):
                for grupo, lista_deps in opt_deps.items():
                    for dep in (lista_deps or []):
                        if isinstance(dep, str):
                            nome = _extrair_nome_pep508(dep)
                            if nome:
                                info["python_opcional"].append((nome, dep, grupo))
            poetry_deps = ((dados_toml.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
            if isinstance(poetry_deps, dict):
                for k, v in poetry_deps.items():
                    if k.lower() != "python":
                        info["python_manifest"].append((k, f"{k} {v}"))
        except Exception:
            pass

    pkg = os.path.join(raiz_abs, "package.json")
    if os.path.isfile(pkg):
        info["arquivos_encontrados"].append("package.json")
        try:
            with open(pkg, encoding="utf-8") as f:
                dados = json.load(f)
            for sec in ("dependencies", "devDependencies"):
                for k, v in (dados.get(sec) or {}).items():
                    info["node_manifest"].append((k, v, sec))
        except Exception:
            pass

    pio = os.path.join(raiz_abs, "platformio.ini")
    if os.path.isfile(pio):
        info["arquivos_encontrados"].append("platformio.ini")
        with open(pio, encoding="utf-8", errors="replace") as f:
            for ln in f:
                if "lib_deps" in ln or ln.strip().startswith(("-", "http", "bblanchon", "adafruit")):
                    info["platformio"].append(ln.strip())

    return info


def _coletar_imports_codigo(raiz_abs: str, ctx: ContextoServidorMCP) -> tuple[set[str], set[str], set[str]]:
    """Retorna (imports_python_externos, imports_node_externos, modulos_locais_py)."""
    arqs_py, _ = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=150, extensoes=(".py",))
    arqs_js, _ = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=150, extensoes=(".js", ".mjs", ".cjs", ".ts", ".tsx"))

    locais_py = {os.path.splitext(os.path.basename(p))[0] for p in arqs_py}
    for p in arqs_py:
        rel = os.path.relpath(p, raiz_abs)
        partes = rel.split(os.sep)
        if len(partes) > 1:
            locais_py.add(partes[0])

    stdlib_py = getattr(sys, "stdlib_module_names", frozenset()) | frozenset(sys.builtin_module_names)
    imports_py: set[str] = set()
    for p in arqs_py:
        conteudo, err = _ler_texto_seguro(p)
        if err or conteudo is None:
            continue
        try:
            arvore = ast.parse(conteudo)
        except SyntaxError:
            continue
        for node in ast.walk(arvore):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    raiz_mod = alias.name.split(".")[0]
                    if raiz_mod not in stdlib_py and raiz_mod not in locais_py:
                        imports_py.add(raiz_mod)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                raiz_mod = node.module.split(".")[0]
                if raiz_mod not in stdlib_py and raiz_mod not in locais_py:
                    imports_py.add(raiz_mod)

    builtins_node = {
        "assert", "assert/strict", "async_hooks", "buffer", "child_process", "cluster",
        "console", "constants", "crypto", "dgram", "diagnostics_channel", "dns",
        "dns/promises", "domain", "events", "fs", "fs/promises", "http", "http2",
        "https", "inspector", "inspector/promises", "module", "net", "os", "path",
        "path/posix", "path/win32", "perf_hooks", "process", "punycode", "querystring",
        "readline", "readline/promises", "repl", "sea", "sqlite", "stream",
        "stream/consumers", "stream/promises", "stream/web", "string_decoder", "sys",
        "test", "timers", "timers/promises", "tls", "trace_events", "tty", "url",
        "util", "util/types", "v8", "vm", "wasi", "worker_threads", "zlib",
    }
    imports_node: set[str] = set()
    padrao_js = re.compile(r"""(?:import\s+.*?\s+from\s+['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\))""")
    for p in arqs_js:
        conteudo, err = _ler_texto_seguro(p)
        if err or conteudo is None:
            continue
        for m in padrao_js.finditer(conteudo):
            mod = (m.group(1) or m.group(2) or "").strip()
            if not mod or mod.startswith((".", "/", "node:")):
                continue
            pkg_nome = "/".join(mod.split("/")[:2]) if mod.startswith("@") else mod.split("/")[0]
            if pkg_nome not in builtins_node:
                imports_node.add(pkg_nome)

    return imports_py, imports_node, locais_py


def gerenciar_dependencias_impl(
    ctx: ContextoServidorMCP,
    pasta: str = ".",
    acao: str = "analisar",
    gerenciador: str = "auto",
    pacotes: list[str] | None = None,
) -> str:
    try:
        acao_norm = (acao or "analisar").strip().lower()
        if acao_norm not in ("analisar", "verificar", "sugerir", "instalar", "atualizar"):
            return "Erro: ação inválida. Use: analisar, verificar, sugerir, instalar ou atualizar."

        cwd = ctx.obter_cwd()
        raiz_abs = ctx.resolver_leitura(pasta, cwd)
        if not os.path.isdir(raiz_abs):
            return f"Erro: diretório '{pasta}' não existe ({raiz_abs})."

        if acao_norm in ("instalar", "atualizar"):
            if ctx.esta_somente_leitura(raiz_abs):
                return "Erro: instalação/atualização bloqueada em diretório somente leitura."
            if not pacotes:
                return "Erro: informe a lista 'pacotes' para instalar ou atualizar."
            if isinstance(pacotes, str):
                lista_pacotes = [pacotes]
            elif isinstance(pacotes, (list, tuple)):
                lista_pacotes = list(pacotes)
            else:
                return "Erro: 'pacotes' deve ser uma lista de nomes de pacotes."
            padrao_pacote = re.compile(
                r"^(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*"
                r"(?:\[[A-Za-z0-9_,.-]+\])?"
                r"(?:(?:@|==|>=|<=|~=|!=|>|<|\^|~)[A-Za-z0-9_.*+-]+)?$"
            )
            validados = []
            for p in lista_pacotes:
                p_str = str(p).strip()
                if (not p_str or ".." in p_str or "\\" in p_str
                        or p_str.startswith(("/", ".", "-", "~"))
                        or not padrao_pacote.fullmatch(p_str)):
                    return f"Erro: nome de pacote inválido: '{p}'."
                validados.append(p_str)
            lista_pacotes = validados

            mgr = (gerenciador or "auto").lower()
            if mgr == "auto":
                mgr = "npm" if os.path.isfile(os.path.join(raiz_abs, "package.json")) and not os.path.isfile(os.path.join(raiz_abs, "requirements.txt")) else "pip"

            if mgr == "pip":
                cmd = [sys.executable, "-m", "pip", "install"] + (["--upgrade"] if acao_norm == "atualizar" else []) + [str(p).strip() for p in lista_pacotes]
            elif mgr == "npm":
                if not shutil.which("npm"):
                    return "Erro: 'npm' não encontrado no ambiente."
                cmd = ["npm", "update" if acao_norm == "atualizar" else "install"] + [str(p).strip() for p in lista_pacotes]
            else:
                return f"Erro: gerenciador '{mgr}' não suportado para instalação automática."

            proc = subprocess.run(cmd, cwd=raiz_abs, capture_output=True, text=True, timeout=90)
            registrar_log_operacao("gerenciar_dependencias", f"{acao_norm} {pacotes} rc={proc.returncode}")
            saida = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            return _limitar_saida(f"Comando: {' '.join(cmd)}\nCódigo de saída: {proc.returncode}\n{saida}")

        # Análise e verificação
        deps = _ler_dependencias_projeto(raiz_abs)
        imports_py, imports_node, _ = _coletar_imports_codigo(raiz_abs, ctx)
        linhas = [
            f"=== DEPENDÊNCIAS DO PROJETO ({raiz_abs}) ===",
            f"Manifestos encontrados: {', '.join(deps['arquivos_encontrados']) or 'nenhum'}",
        ]

        ausentes_py: list[str] = []
        declaradas_py_norm: set[str] = set()
        nao_utilizadas_py: list[str] = []
        imports_py_norm = {m.lower().replace("-", "_") for m in imports_py}

        if deps["python_manifest"]:
            linhas.append("\nPython (declaradas no manifesto):")
            for nome, spec in deps["python_manifest"][:40]:
                norm = nome.lower().replace("-", "_")
                declaradas_py_norm.add(norm)
                usada = norm in imports_py_norm
                if not usada and imports_py:
                    nao_utilizadas_py.append(nome)
                try:
                    ver = importlib.metadata.version(nome)
                    linhas.append(f"  ✔ {spec} -> instalada v{ver}" + (" (utilizada)" if usada else ""))
                except importlib.metadata.PackageNotFoundError:
                    linhas.append(f"  ✖ {spec} -> NÃO INSTALADA")
                    ausentes_py.append(nome)

        if deps["python_opcional"]:
            linhas.append("\nPython (dependências opcionais):")
            for nome, spec, grupo in deps["python_opcional"][:25]:
                try:
                    ver = importlib.metadata.version(nome)
                    linhas.append(f"  ✔ [{grupo}] {spec} -> instalada v{ver}")
                except importlib.metadata.PackageNotFoundError:
                    linhas.append(f"  ○ [{grupo}] {spec} -> opcional não instalada")

        nao_declaradas_py = sorted(
            m for m in imports_py if m.lower().replace("-", "_") not in declaradas_py_norm
        )
        if nao_declaradas_py:
            linhas.append("\nPython (utilizadas no código, não declaradas no manifesto):")
            for mod in nao_declaradas_py[:25]:
                if importlib.util.find_spec(mod) is not None:
                    linhas.append(f"  • {mod} -> instalada no ambiente (não declarada)")
                else:
                    linhas.append(f"  ✖ {mod} -> NÃO INSTALADA e não declarada")
                    if mod not in ausentes_py:
                        ausentes_py.append(mod)

        if nao_utilizadas_py:
            linhas.append(f"\nPython (declaradas, sem import direto detectado): {', '.join(nao_utilizadas_py[:20])}")

        ausentes_node: list[str] = []
        declaradas_node: set[str] = set()
        nao_utilizadas_node: list[str] = []
        if deps["node_manifest"]:
            linhas.append("\nNode.js (package.json):")
            for nome, ver_spec, sec in deps["node_manifest"][:50]:
                declaradas_node.add(nome)
                usada = nome in imports_node
                if not usada and imports_node and sec == "dependencies":
                    nao_utilizadas_node.append(nome)
                pkg_dir = os.path.join(raiz_abs, "node_modules", nome, "package.json")
                if os.path.isfile(pkg_dir):
                    try:
                        with open(pkg_dir, encoding="utf-8") as f:
                            v_inst = json.load(f).get("version", "?")
                    except Exception:
                        v_inst = "?"
                    linhas.append(f"  ✔ {nome} ({sec}: {ver_spec}) -> instalada v{v_inst}")
                else:
                    linhas.append(f"  ✖ {nome} ({sec}: {ver_spec}) -> NÃO INSTALADA")
                    ausentes_node.append(nome)

        nao_declaradas_node = sorted(m for m in imports_node if m not in declaradas_node)
        if nao_declaradas_node:
            linhas.append("\nNode.js (utilizadas no código, não declaradas em package.json):")
            for mod in nao_declaradas_node[:25]:
                pkg_dir = os.path.join(raiz_abs, "node_modules", mod, "package.json")
                if os.path.isdir(pkg_dir) or os.path.isfile(pkg_dir):
                    linhas.append(f"  • {mod} -> presente em node_modules (não declarada)")
                else:
                    linhas.append(f"  ✖ {mod} -> NÃO INSTALADA e não declarada")
                    ausentes_node.append(mod)

        if nao_utilizadas_node:
            linhas.append(f"\nNode.js (declaradas em dependencies, sem import detectado): {', '.join(nao_utilizadas_node[:20])}")

        if deps["platformio"]:
            linhas.append("\nPlatformIO (platformio.ini):")
            for item in deps["platformio"][:20]:
                linhas.append(f"  • {item}")

        sugestoes = []
        if ausentes_py:
            sugestoes.append(f"pip install {' '.join(dict.fromkeys(ausentes_py))}")
        if ausentes_node:
            sugestoes.append("npm install" if any(n in declaradas_node for n in ausentes_node) else f"npm install {' '.join(dict.fromkeys(ausentes_node))}")
        if sugestoes:
            linhas.append("\nComandos sugeridos:\n  " + "\n  ".join(sugestoes))

        registrar_log_operacao("gerenciar_dependencias", f"analise em {raiz_abs}")
        return _limitar_saida("\n".join(linhas))
    except Exception as erro:
        registrar_log_operacao("gerenciar_dependencias", str(erro), "erro")
        return f"Erro ao gerenciar dependências: {erro}"


# ---------------------------------------------------------------------------
# 9. criar_backup_projeto
# ---------------------------------------------------------------------------

def criar_backup_projeto_impl(
    ctx: ContextoServidorMCP,
    origem: str = ".",
    acao: str = "criar",
    arquivo_backup: str = "",
    destino_restauracao: str = "",
    incluir_caches: bool = False,
) -> str:
    caminho_zip_reservado = ""
    try:
        acao_norm = (acao or "criar").strip().lower()
        if acao_norm not in ("criar", "listar", "restaurar"):
            return "Erro: ação inválida. Use: criar, listar ou restaurar."

        cwd = ctx.obter_cwd()
        proj_root = ctx.obter_project_root()
        pasta_backups = os.path.join(proj_root, ".tuxassist_backups")

        if acao_norm == "listar":
            if not os.path.isdir(pasta_backups):
                return f"Nenhum backup encontrado em '{pasta_backups}'."
            zips = sorted(f for f in os.listdir(pasta_backups) if f.endswith(".zip"))
            if not zips:
                return f"Nenhum arquivo .zip de backup encontrado em '{pasta_backups}'."
            itens = []
            for z in zips:
                p = os.path.join(pasta_backups, z)
                tam = os.path.getsize(p)
                dt = datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M:%S")
                itens.append(f"  - {z} ({tam / 1024:.1f} KB, {dt})")
            return f"Backups disponíveis em '{pasta_backups}':\n" + "\n".join(itens)

        if acao_norm == "restaurar":
            if not arquivo_backup:
                return "Erro: informe 'arquivo_backup' para restaurar."
            zip_abs = ctx.resolver_leitura(arquivo_backup, pasta_backups if not os.path.isabs(arquivo_backup) and os.path.exists(os.path.join(pasta_backups, arquivo_backup)) else cwd)
            if not os.path.isfile(zip_abs):
                return f"Erro: arquivo de backup '{arquivo_backup}' não encontrado ({zip_abs})."
            dest_abs = ctx.resolver_leitura(destino_restauracao or origem, cwd)
            ctx.verificar_escrita(dest_abs)
            os.makedirs(dest_abs, exist_ok=True)

            restaurados = 0
            with zipfile.ZipFile(zip_abs, "r") as zf:
                for membro in zf.infolist():
                    alvo_membro = os.path.realpath(os.path.join(dest_abs, membro.filename))
                    if not ctx.esta_dentro(alvo_membro, dest_abs):
                        return f"Erro de segurança: caminho inválido dentro do ZIP ({membro.filename})."
                    if membro.is_dir():
                        os.makedirs(alvo_membro, exist_ok=True)
                        continue
                    if ctx.eh_credencial(alvo_membro):
                        continue
                    os.makedirs(os.path.dirname(alvo_membro), exist_ok=True)
                    with zf.open(membro, "r") as src, open(alvo_membro, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    restaurados += 1

            registrar_log_operacao("criar_backup_projeto", f"restaurado {zip_abs} -> {dest_abs} ({restaurados} arqs)")
            return f"Sucesso: backup '{os.path.basename(zip_abs)}' restaurado em '{dest_abs}' ({restaurados} arquivo(s))."

        # acao == "criar"
        origem_abs = ctx.resolver_leitura(origem, cwd)
        if not os.path.exists(origem_abs):
            return f"Erro: origem '{origem}' não existe ({origem_abs})."
        ctx.verificar_escrita(pasta_backups)
        os.makedirs(pasta_backups, exist_ok=True)

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        nome_base = os.path.basename(origem_abs.rstrip(os.sep)) or "projeto"
        caminho_zip = ""
        # Reserva o nome com O_EXCL para nunca sobrescrever backup anterior, inclusive em corrida.
        for sufixo in range(1000):
            parte = f"_{sufixo}" if sufixo else ""
            candidato_zip = os.path.join(pasta_backups, f"backup_{nome_base}_{timestamp}{parte}.zip")
            try:
                fd = os.open(candidato_zip, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                caminho_zip = candidato_zip
                caminho_zip_reservado = candidato_zip
                break
            except FileExistsError:
                continue
        if not caminho_zip:
            return "Erro: não foi possível reservar um nome exclusivo para o backup."

        ignorados = set() if incluir_caches else set(PASTAS_IGNORADAS_PADRAO)
        ignorados.update(PASTAS_PROIBIDAS_BACKUP)
        zip_real = os.path.realpath(caminho_zip)
        total_arqs = 0

        with zipfile.ZipFile(caminho_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if os.path.isfile(origem_abs):
                if os.path.realpath(origem_abs) == zip_real:
                    return "Erro: backup bloqueado para o próprio arquivo de saída."
                if ctx.eh_credencial(origem_abs):
                    return "Erro: backup bloqueado para arquivo de credenciais."
                zf.write(origem_abs, arcname=os.path.basename(origem_abs))
                total_arqs = 1
            else:
                for atual, dirs, files in os.walk(origem_abs):
                    dirs[:] = [d for d in dirs if d not in ignorados]
                    for f in files:
                        caminho_f = os.path.join(atual, f)
                        real_f = os.path.realpath(caminho_f)
                        if real_f == zip_real:
                            continue
                        if not any(ctx.esta_dentro(real_f, r) for r in ctx.obter_allowed_roots()):
                            continue
                        if ctx.eh_credencial(caminho_f) or ctx.eh_credencial(real_f):
                            continue
                        rel = os.path.relpath(caminho_f, origem_abs)
                        zf.write(caminho_f, arcname=rel)
                        total_arqs += 1

        tam_zip = os.path.getsize(caminho_zip)
        registrar_log_operacao("criar_backup_projeto", f"{caminho_zip} ({total_arqs} arqs)")
        return (
            f"Backup criado com sucesso!\n"
            f"Arquivo ZIP: {caminho_zip}\n"
            f"Origem: {origem_abs}\n"
            f"Arquivos incluídos: {total_arqs}\n"
            f"Tamanho: {tam_zip / 1024:.1f} KB\n"
            f"Data/Hora: {timestamp}"
        )
    except Exception as erro:
        if caminho_zip_reservado:
            try:
                os.unlink(caminho_zip_reservado)
            except OSError:
                pass
        registrar_log_operacao("criar_backup_projeto", str(erro), "erro")
        return f"Erro no backup: {erro}"


# ---------------------------------------------------------------------------
# 10. validar_projeto
# ---------------------------------------------------------------------------

def validar_projeto_impl(
    ctx: ContextoServidorMCP,
    pasta: str = ".",
    executar_testes: bool = True,
    executar_compilacao_check: bool = True,
    comparar_git: bool = True,
) -> str:
    try:
        cwd = ctx.obter_cwd()
        raiz_abs = ctx.resolver_leitura(pasta, cwd)
        if not os.path.isdir(raiz_abs):
            return f"Erro: diretório '{pasta}' não existe ({raiz_abs})."

        arqs_py, trunc_py = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=200, extensoes=(".py",))
        arqs_js, trunc_js = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=200, extensoes=(".js", ".mjs", ".cjs"))
        arqs_ts, trunc_ts = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=200, extensoes=(".ts", ".tsx"))
        arqs_c, trunc_c = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=200, extensoes=(".c", ".cpp", ".cc", ".cxx"))
        arqs_ino, trunc_ino = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=6, limite_arquivos=100, extensoes=(".ino",))
        arqs_json, trunc_json = _coletar_arquivos(raiz_abs, ctx, profundidade_maxima=5, limite_arquivos=50, extensoes=(".json",))

        linguagens_detectadas: list[str] = []
        if arqs_py:
            linguagens_detectadas.append(f"Python ({len(arqs_py)})")
        if arqs_js:
            linguagens_detectadas.append(f"JavaScript ({len(arqs_js)})")
        if arqs_ts or os.path.isfile(os.path.join(raiz_abs, "tsconfig.json")):
            linguagens_detectadas.append(f"TypeScript ({len(arqs_ts)})")
        if arqs_c:
            linguagens_detectadas.append(f"C/C++ ({len(arqs_c)})")
        if arqs_ino:
            linguagens_detectadas.append(f"Arduino ({len(arqs_ino)})")
        if arqs_json:
            linguagens_detectadas.append(f"JSON ({len(arqs_json)})")

        erros_sintaxe: list[str] = []
        erros_imports: list[str] = []
        pendencias_verificacao: list[str] = []
        arquivos_ignorados: list[str] = []
        if trunc_py or trunc_js or trunc_ts or trunc_c or trunc_ino or trunc_json:
            pendencias_verificacao.append("Limite de coleta de arquivos atingido; nem todos os arquivos foram inspecionados.")

        if ctx.esta_somente_leitura(raiz_abs):
            if executar_testes:
                executar_testes = False
                pendencias_verificacao.append("Testes não executados: diretório autorizado somente para leitura.")
            if executar_compilacao_check:
                executar_compilacao_check = False
                pendencias_verificacao.append("Compilação não executada: diretório autorizado somente para leitura.")

        locais_py = {os.path.splitext(os.path.basename(p))[0] for p in arqs_py}
        for p in arqs_py:
            rel_p = os.path.relpath(p, raiz_abs)
            partes_p = rel_p.split(os.sep)
            if len(partes_p) > 1:
                locais_py.add(partes_p[0])

        stdlib_py = getattr(sys, "stdlib_module_names", frozenset()) | frozenset(sys.builtin_module_names)
        for p in arqs_py:
            conteudo, erro_l = _ler_texto_seguro(p)
            rel = os.path.relpath(p, raiz_abs)
            if erro_l or conteudo is None:
                arquivos_ignorados.append(f"{rel}: {erro_l}")
                continue
            try:
                arvore = ast.parse(conteudo, filename=rel)
            except SyntaxError as e_syn:
                erros_sintaxe.append(f"{rel}:{e_syn.lineno}: {e_syn.msg}")
                continue
            for node in ast.walk(arvore):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        raiz_mod = alias.name.split(".")[0]
                        if raiz_mod not in locais_py and raiz_mod not in stdlib_py:
                            if importlib.util.find_spec(raiz_mod) is None:
                                erros_imports.append(f"{rel}:{node.lineno}: módulo '{raiz_mod}' não encontrado")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    raiz_mod = node.module.split(".")[0]
                    if raiz_mod not in locais_py and raiz_mod not in stdlib_py:
                        if importlib.util.find_spec(raiz_mod) is None:
                            erros_imports.append(f"{rel}:{node.lineno}: módulo '{raiz_mod}' não encontrado")

        for j in arqs_json:
            conteudo, erro_l = _ler_texto_seguro(j)
            rel = os.path.relpath(j, raiz_abs)
            if erro_l or conteudo is None:
                arquivos_ignorados.append(f"{rel}: {erro_l}")
                continue
            try:
                json.loads(conteudo)
            except ValueError as e_json:
                erros_sintaxe.append(f"{rel}: JSON inválido ({e_json})")

        # Validação real de JavaScript com node --check
        if arqs_js:
            node_bin = shutil.which("node")
            if not node_bin:
                pendencias_verificacao.append(f"JavaScript ({len(arqs_js)} arquivo(s)): 'node' indisponível para validar sintaxe.")
            else:
                for js_path in arqs_js:
                    rel_js = os.path.relpath(js_path, raiz_abs)
                    proc_js = subprocess.run([node_bin, "--check", js_path], capture_output=True, text=True, timeout=15)
                    if proc_js.returncode != 0:
                        msg_js = (proc_js.stderr or proc_js.stdout or "").strip()
                        m_ln = re.search(r":(\d+)\b", msg_js)
                        ln_str = f":{m_ln.group(1)}" if m_ln else ""
                        primeira_err = next((l.strip() for l in msg_js.splitlines() if "Error" in l or "SyntaxError" in l), msg_js.splitlines()[0] if msg_js else "erro de sintaxe JS")
                        erros_sintaxe.append(f"{rel_js}{ln_str}: {primeira_err}")

        # Validação real de TypeScript quando tsc funcional estiver disponível
        ts_verificado = True
        if arqs_ts or os.path.isfile(os.path.join(raiz_abs, "tsconfig.json")):
            cmd_tsc, erro_tsc = _resolver_tsc(raiz_abs)
            if not cmd_tsc:
                ts_verificado = False
                pendencias_verificacao.append(f"TypeScript: {erro_tsc}")
            else:
                args_tsc = ["--noEmit"]
                if not os.path.isfile(os.path.join(raiz_abs, "tsconfig.json")) and arqs_ts:
                    args_tsc.extend(arqs_ts[:50])
                proc_ts = subprocess.run(cmd_tsc + args_tsc, cwd=raiz_abs, capture_output=True, text=True, timeout=30)
                if proc_ts.returncode != 0:
                    saida_ts = ((proc_ts.stdout or "") + "\n" + (proc_ts.stderr or "")).strip()
                    linhas_ts = [l.strip() for l in saida_ts.splitlines() if l.strip()][:8]
                    erros_sintaxe.extend(linhas_ts or ["TypeScript retornou erro de compilação."])

        if arquivos_ignorados:
            pendencias_verificacao.append(f"{len(arquivos_ignorados)} arquivo(s) relevante(s) ignorado(s) na leitura.")

        # Validação real de C/C++ com -fsyntax-only quando compilador disponível
        if arqs_c:
            for c_path in arqs_c[:50]:
                rel_c = os.path.relpath(c_path, raiz_abs)
                eh_cpp = os.path.splitext(c_path)[1].lower() in (".cpp", ".cc", ".cxx")
                comp_c = shutil.which("g++" if eh_cpp else "gcc") or shutil.which("clang++" if eh_cpp else "clang")
                if not comp_c:
                    pendencias_verificacao.append(f"C/C++ ({rel_c}): compilador indisponível para validar sintaxe.")
                    break
                proc_c = subprocess.run([comp_c, "-fsyntax-only", "-Wall", c_path], capture_output=True, text=True, timeout=15)
                if proc_c.returncode != 0:
                    msg_c = (proc_c.stderr or proc_c.stdout or "").strip().splitlines()
                    erros_sintaxe.extend(msg_c[:5] or [f"{rel_c}: erro de compilação C/C++"])

        if arqs_ino and not (shutil.which("pio") or shutil.which("arduino-cli")):
            pendencias_verificacao.append(f"Arduino ({len(arqs_ino)} arquivo(s)): 'pio'/'arduino-cli' indisponível.")

        comp_resumo = "Não executada"
        comp_falhou = False
        if executar_compilacao_check:
            if not linguagens_detectadas:
                pendencias_verificacao.append("Nenhuma linguagem suportada detectada para validação automática.")
            elif arqs_py or os.path.isfile(os.path.join(raiz_abs, "Makefile")) or os.path.isfile(os.path.join(raiz_abs, "platformio.ini")):
                comp_txt = executar_compilacao_impl(ctx, pasta=raiz_abs, tipo_projeto="auto", timeout_segundos=30)
                if "Resultado: FALHOU" in comp_txt:
                    comp_falhou = True
                    comp_resumo = "FALHOU"
                elif "Resultado: SUCESSO" in comp_txt:
                    comp_resumo = "OK"
                else:
                    comp_resumo = (comp_txt.splitlines() or ["NÃO EXECUTADA"])[0]
                    pendencias_verificacao.append(f"Compilação não concluída: {comp_resumo[:300]}")
            elif arqs_ts and not ts_verificado:
                comp_resumo = "NÃO VERIFICADO (tsc indisponível)"
            elif arqs_js and not shutil.which("node"):
                comp_resumo = "NÃO VERIFICADO (node indisponível)"
            else:
                comp_resumo = "OK (verificação de sintaxe/tipos)" if not erros_sintaxe else "FALHOU"

        testes_resumo = "Não executados"
        testes_falhou = False
        if executar_testes and not os.environ.get("TUXASSIST_EM_TESTE"):
            if any(os.path.basename(p).startswith("test_") for p in arqs_py):
                proc_t = subprocess.run(
                    [sys.executable, "-m", "pytest", "-q"],
                    cwd=raiz_abs,
                    capture_output=True,
                    text=True,
                    timeout=45,
                    env={**os.environ, "TUXASSIST_EM_TESTE": "1"},
                )
                testes_falhou = proc_t.returncode != 0
                ultima = (proc_t.stdout or proc_t.stderr or "").strip().splitlines()
                testes_resumo = ultima[-1] if ultima else f"rc={proc_t.returncode}"
            elif os.path.isfile(os.path.join(raiz_abs, "package.json")) and shutil.which("npm"):
                try:
                    with open(os.path.join(raiz_abs, "package.json"), encoding="utf-8") as f:
                        scripts = json.load(f).get("scripts", {})
                    if "test" in scripts and "no test specified" not in str(scripts["test"]):
                        proc_t = subprocess.run(["npm", "test"], cwd=raiz_abs, capture_output=True, text=True, timeout=45)
                        testes_falhou = proc_t.returncode != 0
                        testes_resumo = f"npm test rc={proc_t.returncode}"
                except Exception:
                    pass

        git_resumo = "Git indisponível ou repositório sem .git"
        if comparar_git and os.path.isdir(os.path.join(raiz_abs, ".git")) and shutil.which("git"):
            proc_g = subprocess.run(["git", "status", "--short"], cwd=raiz_abs, capture_output=True, text=True, timeout=10)
            if proc_g.returncode == 0:
                git_resumo = proc_g.stdout.strip() or "Árvore limpa (sem alterações pendentes)"

        if erros_sintaxe or erros_imports or comp_falhou or testes_falhou:
            status_geral = "REPROVADO"
        elif pendencias_verificacao or not linguagens_detectadas:
            status_geral = "NÃO VERIFICADO"
        else:
            status_geral = "APROVADO"

        registrar_log_operacao("validar_projeto", f"{raiz_abs} -> {status_geral}")

        partes = [
            "=== RELATÓRIO DE VALIDAÇÃO DO PROJETO ===",
            f"Projeto: {raiz_abs}",
            f"Linguagens detectadas: {', '.join(linguagens_detectadas) or 'nenhuma'}",
            f"Status Geral: {status_geral}",
            f"Sintaxe ({len(arqs_py)} .py, {len(arqs_js)} .js, {len(arqs_ts)} .ts, {len(arqs_json)} .json): {'OK' if not erros_sintaxe else f'{len(erros_sintaxe)} erro(s)'}",
        ]
        if erros_sintaxe:
            partes.extend(f"  - {e}" for e in erros_sintaxe[:15])
        partes.append(f"Imports Python: {'OK' if not erros_imports else f'{len(erros_imports)} erro(s)'}")
        if erros_imports:
            partes.extend(f"  - {e}" for e in erros_imports[:15])
        if pendencias_verificacao:
            partes.append("Pendências de verificação:")
            partes.extend(f"  - {p}" for p in pendencias_verificacao[:10])
        partes.append(f"Compilação: {comp_resumo}")
        partes.append(f"Testes: {testes_resumo}")
        partes.append(f"Estado Git:\n{git_resumo}")
        return _limitar_saida("\n".join(partes))
    except Exception as erro:
        registrar_log_operacao("validar_projeto", str(erro), "erro")
        return f"Erro ao validar projeto: {erro}"
