from mcp.server.mcpserver import MCPServer
import os
import select
import subprocess
import socket
import re
import threading
import shlex
from redacao import comando_menciona_credenciais, redigir_conteudo
import json
import web_security
import web_browser as _web_browser_mod
import web_search as _web_search_mod
from ferramentas_engenharia import (
    ContextoServidorMCP,
    analisar_codigo_impl,
    corrigir_erros_codigo_impl,
    criar_backup_projeto_impl,
    escrever_codigo_impl,
    executar_compilacao_impl,
    explorar_projeto_impl,
    gerenciar_dependencias_impl,
    modificar_codigo_impl,
    navegar_codigo_impl,
    validar_projeto_impl,
)

_WORKSPACE_LOCK = threading.RLock()


def _detectar_raiz_projeto(cwd: str) -> str:
    """Procura marcadores próximos; não sobe indefinidamente até uma home abrangente."""
    atual = os.path.realpath(cwd)
    inicio = atual
    home = os.path.realpath(os.path.expanduser("~"))
    marcadores = (".git", "pyproject.toml", "package.json", "Cargo.toml", "go.mod", "setup.py", "requirements.txt", "pom.xml")
    for _ in range(3):
        if (atual != home or inicio == home) and any(os.path.exists(os.path.join(atual, marcador)) for marcador in marcadores):
            return atual
        pai = os.path.dirname(atual)
        if pai == atual:
            break
        atual = pai
    return os.path.realpath(cwd)


_CWD = os.path.realpath(os.environ.get("TUXASSIST_CWD") or os.getcwd())
CWD = _CWD
_SESSION_HOME_CONFIGURADO = "TUXASSIST_SESSION_HOME" in os.environ
SESSION_HOME = os.path.realpath(os.path.expanduser(
    os.environ.get("TUXASSIST_SESSION_HOME") or _CWD
))
TERMUX_HOME = os.path.realpath(
    os.environ.get("TUXASSIST_TERMUX_HOME") or os.environ.get("HOME") or os.path.expanduser("~")
)
PROJECT_ROOT = os.path.realpath(os.path.expanduser(
    os.environ.get("TUXASSIST_PROJECT_ROOT") or _detectar_raiz_projeto(_CWD)
))
if PROJECT_ROOT == TERMUX_HOME:
    PROJECT_ROOT = os.path.realpath(os.path.dirname(__file__))
_roots_env = os.environ.get("TUXASSIST_ALLOWED_ROOTS", "")
_raizes_padrao = [PROJECT_ROOT, _CWD]
_raizes_navegacao = {TERMUX_HOME}
if _SESSION_HOME_CONFIGURADO:
    _raizes_navegacao.add(SESSION_HOME)
_raizes_padrao = [
    r for r in _raizes_padrao
    if r != TERMUX_HOME and (r not in _raizes_navegacao or r == PROJECT_ROOT)
]
ALLOWED_ROOTS = list(dict.fromkeys(
    _raizes_padrao + [
        os.path.realpath(os.path.expanduser(p)) for p in _roots_env.split(os.pathsep)
        if p and os.path.isdir(os.path.expanduser(p))
        and os.path.realpath(os.path.expanduser(p)) != TERMUX_HOME
    ]
))
READ_ONLY_ROOTS = []
# Raízes com autorização explícita completa (com escrita); prevalecem sobre
# uma marcação somente leitura de uma raiz ancestral temporária.
FULL_WRITE_ROOTS = []
_WORKSPACE = _CWD


def _obter_pasta_trabalho() -> str:
    with _WORKSPACE_LOCK:
        return CWD


def _caminho_na_pasta_de_trabalho(caminho: str, raiz=None) -> str:
    """Resolve relativo ao CWD e permite o destino só se pertencer a ALLOWED_ROOTS."""
    base = os.path.realpath(raiz or _obter_pasta_trabalho())
    expandido = _expandir_home_terminal(caminho)
    alvo = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(base, expandido))
    if not any(_esta_dentro(alvo, autorizado) for autorizado in ALLOWED_ROOTS):
        raise PermissionError("O caminho não está dentro de nenhuma raiz autorizada (ALLOWED_ROOTS).")
    return alvo


def _esta_dentro(caminho: str, raiz: str) -> bool:
    try:
        return os.path.commonpath((os.path.realpath(raiz), os.path.realpath(caminho))) == os.path.realpath(raiz)
    except ValueError:
        return False


_RAIZES_SISTEMA_PROIBIDAS = (
    "/proc", "/sys", "/dev", "/system", "/vendor", "/apex",
    "/data/system", "/data/misc", "/data/adb",
)


def _caminho_sensivel_sistema(real: str) -> bool:
    """Bloqueia raiz do sistema, diretórios Android protegidos e dados de outros apps."""
    try:
        real = os.path.realpath(real)
    except (OSError, TypeError, ValueError):
        return True
    if real == os.path.realpath(os.sep):
        return True
    for proibida in _RAIZES_SISTEMA_PROIBIDAS:
        alvo = os.path.realpath(proibida)
        if real == alvo or _esta_dentro(real, alvo):
            return True
    if real.startswith("/data/data/"):
        pacote = real[len("/data/data/"):].split("/", 1)[0]
        if pacote and pacote != "com.termux":
            return True
    return False


def _em_raiz_somente_leitura(caminho: str) -> bool:
    alvo = os.path.realpath(caminho)
    marca_leitura = any(_esta_dentro(alvo, raiz) for raiz in READ_ONLY_ROOTS)
    escrita_explicita = any(_esta_dentro(alvo, raiz) for raiz in FULL_WRITE_ROOTS)
    return marca_leitura and not escrita_explicita


def _eh_destino_navegacao(caminho: str) -> bool:
    """Permite navegação sob TERMUX_HOME e o retorno exato a SESSION_HOME, sem autorizar arquivos."""
    destino = os.path.realpath(os.path.expanduser(str(caminho)))
    return destino == SESSION_HOME or _esta_dentro(destino, TERMUX_HOME)


def _expandir_home_terminal(caminho: str) -> str:
    valor = str(caminho or "").strip()
    if valor in ("", "$HOME", "${HOME}", "~"):
        return TERMUX_HOME
    if valor.startswith("$HOME/"):
        return os.path.join(TERMUX_HOME, valor[len("$HOME/"):])
    if valor.startswith("${HOME}/"):
        return os.path.join(TERMUX_HOME, valor[len("${HOME}/"):])
    if valor.startswith("~/"):
        return os.path.join(TERMUX_HOME, valor[2:])
    return os.path.expanduser(valor)


def configurar_espaco(cwd: str, project_root: str, allowed_roots=None, session_home=None, termux_home=None):
    """Configura o estado de diretórios (também usado nos testes)."""
    global _WORKSPACE, CWD, PROJECT_ROOT, ALLOWED_ROOTS, READ_ONLY_ROOTS, FULL_WRITE_ROOTS, SESSION_HOME, TERMUX_HOME
    session_home_explicito = session_home is not None
    cwd = os.path.realpath(os.path.expanduser(cwd))
    project_root = os.path.realpath(os.path.expanduser(project_root))
    session_home = os.path.realpath(os.path.expanduser(session_home or cwd))
    termux_home = os.path.realpath(os.path.expanduser(termux_home or TERMUX_HOME))
    if not all(os.path.isdir(p) for p in (cwd, project_root, session_home, termux_home)):
        raise ValueError("CWD, PROJECT_ROOT, SESSION_HOME e TERMUX_HOME precisam ser diretórios existentes.")
    # Quando SESSION_HOME foi explicitado, não promova essa pasta a raiz de arquivos,
    # exceto quando ela mesma for o PROJECT_ROOT informado.
    raizes = [r for r in (project_root, cwd) if r != termux_home]
    if session_home_explicito:
        raizes = [r for r in raizes if r != session_home or r == project_root]
    raizes.extend(
        os.path.realpath(os.path.expanduser(r)) for r in (allowed_roots or [])
        if os.path.isdir(os.path.expanduser(r))
        and os.path.realpath(os.path.expanduser(r)) != termux_home
    )
    with _WORKSPACE_LOCK:
        _WORKSPACE = cwd
        CWD = cwd
        PROJECT_ROOT = project_root
        SESSION_HOME = session_home
        TERMUX_HOME = termux_home
        ALLOWED_ROOTS = list(dict.fromkeys(raizes))
        READ_ONLY_ROOTS = []
        FULL_WRITE_ROOTS = []


def _arquivo_com_credenciais(caminho: str) -> bool:
    partes = [parte.lower() for parte in os.path.normpath(caminho).split(os.sep)]
    nome = partes[-1]
    excecoes = {".env.example", ".env.sample", ".env.template"}
    if any(parte in {".ssh", ".gnupg", ".aws", ".git", ".tuxassist"} for parte in partes):
        return True
    if nome.startswith(".env") and nome not in excecoes:
        return True
    if nome in {
        ".netrc", ".npmrc", ".pypirc", ".git-credentials", "auth.json", "chatgpt_auth.json",
        "credentials.json", "token.json", "tokens.json", "cookies.sqlite",
        "cofre.py", "tuxassist_config.json", "tuxassist_context.json",
        "tuxassist_web_config.json", "tuxassist_project_state.json", "tuxassist_chaves.enc",
    }:
        return True
    if nome.startswith(("secret.", "secrets.", "credential.", "credentials.")):
        return True
    return os.path.splitext(nome)[1] in {".enc", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"} or bool(re.fullmatch(r"id_(?:rsa|dsa|ecdsa|ed25519)", nome))


def _comando_toca_credenciais(comando: str, cwd: str) -> bool:
    """Detecta referências a caminhos/nomes de credenciais em comandos de shell."""
    if comando_menciona_credenciais(comando):
        return True
    try:
        lexer = shlex.shlex(comando, posix=True, punctuation_chars=";&|<>()")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return True
    for token in tokens:
        if not token or token in (";", "&&", "||", "|", ">", ">>", "<", "<<", "(", ")", "&"):
            continue
        candidatos = [token]
        if "=" in token and not token.startswith(("http://", "https://")):
            candidatos.append(token.split("=", 1)[1])
        for candidato in candidatos:
            candidato = candidato.strip().strip("'\"")
            if not candidato:
                continue
            expandido = _expandir_home_terminal(candidato)
            expandido = os.path.expandvars(os.path.expanduser(expandido))
            if not os.path.isabs(expandido):
                expandido = os.path.join(cwd, expandido)
            real = os.path.realpath(expandido)
            if _arquivo_com_credenciais(expandido) or _arquivo_com_credenciais(real):
                return True
    return False


_OPERADORES_COMANDO = {"&", "&&", "|", "||", ";", "<", ">", ">>", "<<", "(",")"}
_CAMINHOS_DEV_SEGUROS = frozenset(
    os.path.realpath(p) for p in ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/dev/tty")
)


def _avaliar_caminho_comando(candidato: str, cwd: str) -> bool:
    candidato = str(candidato or "").strip().strip("\"'")
    if not candidato or "://" in candidato:
        return False
    expandido = _expandir_home_terminal(candidato)
    expandido = os.path.expandvars(os.path.expanduser(expandido))
    base = os.path.realpath(cwd or _obter_pasta_trabalho())
    absoluto = expandido if os.path.isabs(expandido) else os.path.join(base, expandido)
    real = os.path.realpath(absoluto)
    if real in _CAMINHOS_DEV_SEGUROS:
        return False
    return not any(_esta_dentro(real, raiz) for raiz in ALLOWED_ROOTS)


def _comando_acessa_fora_das_raizes(comando: str, cwd: str) -> bool:
    """Impede que o shell leia/grave caminhos fora de ALLOWED_ROOTS (inclui .. e symlinks)."""
    try:
        lexer = shlex.shlex(comando, posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return True
    if not tokens:
        return False
    for token in tokens[1:]:
        if not token or token in _OPERADORES_COMANDO or token.isdigit():
            continue
        if all(caractere in ";&|<>" for caractere in token):
            continue
        candidatos = []
        if token.startswith("-"):
            if "=" in token:
                candidatos.append(token.split("=", 1)[1])
            else:
                continue
        elif "=" in token and not token.startswith(("/", "~", ".")):
            esquerda, direita = token.split("=", 1)
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", esquerda):
                candidatos.append(direita)
            else:
                candidatos.append(token)
        else:
            candidatos.append(token)
        for candidato in candidatos:
            if not candidato or "://" in candidato:
                continue
            expandido = _expandir_home_terminal(candidato)
            existe = os.path.lexists(
                expandido if os.path.isabs(expandido) else os.path.join(cwd, expandido)
            )
            caminho_like = (
                candidato in (".", "..")
                or candidato.startswith(("./", "../", "~", "$HOME", "${HOME}"))
                or "/" in candidato
                or existe
            )
            if not caminho_like:
                continue
            prefixo = re.split(r"[*?\[\]]", candidato, maxsplit=1)[0] or "."
            if _avaliar_caminho_comando(prefixo, cwd):
                return True
    # Caminhos absolutos ou com '..' embutidos em strings/argumentos de código.
    for correspondencia in re.finditer(
        r"(?<![A-Za-z0-9_:/])(?:(?:\.\.?/)+[^\s\"'`;&|<>()]+|"
        r"(?:~|\$HOME|\$\{HOME\})?/[A-Za-z0-9._@%+=-]+(?:/[A-Za-z0-9._@%+=-]+)*)",
        comando,
    ):
        if _avaliar_caminho_comando(correspondencia.group(0), cwd):
            return True
    return False


mcp = MCPServer("TuxServer")

@mcp.tool()
def definir_diretorio(pasta: str, adicionar_raiz: bool = False, definir_projeto: bool = False,
                      somente_leitura: bool = False, alterar_cwd: bool = True) -> str:
    """Define CWD; adicionar_raiz só é usado após seleção explícita do usuário no cliente."""
    global _WORKSPACE, CWD, PROJECT_ROOT, ALLOWED_ROOTS, READ_ONLY_ROOTS, FULL_WRITE_ROOTS
    try:
        cwd = _obter_pasta_trabalho()
        expandido = _expandir_home_terminal(pasta)
        caminho = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(cwd, expandido))
        if not os.path.isdir(caminho):
            return (f"Erro: '{pasta}' não existe ou não é uma pasta. CWD atual: '{cwd}'. "
                    f"Caminho resolvido: '{caminho}'. Caminhos relativos são resolvidos a partir do CWD atual.")
        if not os.access(caminho, os.R_OK | os.X_OK):
            return f"Erro: sem permissão para acessar '{caminho}'."
        if adicionar_raiz and caminho == TERMUX_HOME:
            return "Erro: TERMUX_HOME é permitido somente para navegação; não pode ser adicionado a ALLOWED_ROOTS."
        if adicionar_raiz and os.path.abspath(caminho) == os.path.abspath(os.sep):
            return "Erro: a raiz do sistema não pode ser autorizada como pasta de trabalho."
        if adicionar_raiz and _esta_dentro(TERMUX_HOME, caminho):
            return "Erro: pastas ancestrais do TERMUX_HOME não podem ser adicionadas a ALLOWED_ROOTS."
        if adicionar_raiz and _arquivo_com_credenciais(caminho):
            return f"Erro: pasta sensível/privada não pode ser adicionada a ALLOWED_ROOTS: '{caminho}'."
        if adicionar_raiz and _caminho_sensivel_sistema(caminho):
            return f"Erro: pasta sensível do sistema não pode ser adicionada a ALLOWED_ROOTS: '{caminho}'."
        if somente_leitura and not adicionar_raiz:
            return "Erro: autorização somente leitura exige adicionar_raiz=True."
        dentro_raiz_autorizada = any(_esta_dentro(caminho, raiz) for raiz in ALLOWED_ROOTS)
        destino_navegacao = _eh_destino_navegacao(caminho)
        if not adicionar_raiz and not dentro_raiz_autorizada and not destino_navegacao:
            return f"Erro: pasta fora das raízes autorizadas: '{caminho}'."
        if definir_projeto and not adicionar_raiz and not dentro_raiz_autorizada:
            return f"Erro: definir_projeto exige uma raiz já autorizada ou adicionar_raiz=True: '{caminho}'."
        with _WORKSPACE_LOCK:
            if adicionar_raiz:
                ALLOWED_ROOTS.append(caminho)
                ALLOWED_ROOTS[:] = list(dict.fromkeys(ALLOWED_ROOTS))
                if somente_leitura:
                    # Não rebaixa uma pasta que já possui autorização completa.
                    if not any(_esta_dentro(caminho, r) for r in FULL_WRITE_ROOTS):
                        READ_ONLY_ROOTS.append(caminho)
                        READ_ONLY_ROOTS[:] = list(dict.fromkeys(READ_ONLY_ROOTS))
                else:
                    # Autorização explícita completa prevalece sobre marcações
                    # somente leitura da própria pasta ou de subpastas cobertas.
                    FULL_WRITE_ROOTS.append(caminho)
                    FULL_WRITE_ROOTS[:] = list(dict.fromkeys(FULL_WRITE_ROOTS))
                    READ_ONLY_ROOTS[:] = [
                        r for r in READ_ONLY_ROOTS
                        if not _esta_dentro(r, caminho)
                    ]
            if alterar_cwd:
                _WORKSPACE = caminho
                CWD = caminho
            if definir_projeto:
                PROJECT_ROOT = caminho
        return f"CWD: {CWD}\nSESSION_HOME: {SESSION_HOME}\nPROJECT_ROOT: {PROJECT_ROOT}\nALLOWED_ROOTS: {', '.join(ALLOWED_ROOTS)}"
    except Exception as erro:
        return f"Erro ao definir pasta de trabalho: {erro}"


@mcp.tool()
def listar_arquivos(pasta: str = ".", profundidade_maxima: int = 3) -> str:
    """Lista todos os arquivos e subpastas de um diretório com verificação rigorosa de existência, permissões e tipo de caminho."""
    try:
        cwd = _obter_pasta_trabalho()
        expandido = _expandir_home_terminal(pasta)
        destino = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(cwd, expandido))
        listagem_home_navegacao = destino in {SESSION_HOME, TERMUX_HOME} and not any(
            _esta_dentro(destino, raiz) for raiz in ALLOWED_ROOTS
        )
        caminho_abs = destino if listagem_home_navegacao else _caminho_na_pasta_de_trabalho(pasta, cwd)

        # 1. Verifica se o caminho realmente existe
        if not os.path.exists(caminho_abs):
            return (
                f"Erro: O caminho '{pasta}' NÃO EXISTE.\n"
                f"Caminho absoluto verificado: '{caminho_abs}'\n"
                f"Diretório atual de trabalho (CWD): '{cwd}'\n"
                "Dica: Use 'procurar_arquivos' para localizar pastas ou verifique se o nome/caminho relativo está correto."
            )

        # 2. Verifica se é um diretório
        if not os.path.isdir(caminho_abs):
            return (
                f"Erro: '{pasta}' é um arquivo, não uma pasta/diretório.\n"
                f"Caminho absoluto: '{caminho_abs}'\n"
                "Dica: Use a ferramenta 'ler_arquivo' para visualizar o conteúdo deste arquivo."
            )

        # 3. Verifica permissões de leitura
        if not os.access(caminho_abs, os.R_OK):
            return f"Erro de Permissão: Sem acesso de leitura para a pasta '{caminho_abs}'."

        resultado = []
        contagem_dirs = 0
        contagem_arqs = 0
        limite_itens = 120
        truncado = False

        # Limita a profundidade mesmo quando a ferramenta recebe um valor extremo.
        try:
            profundidade_maxima = max(1, min(int(profundidade_maxima), 8))
        except (TypeError, ValueError):
            profundidade_maxima = 3
        if listagem_home_navegacao:
            # Permite somente nomes de itens imediatos para o comando ls solicitado.
            profundidade_maxima = 1

        # os.walk para varredura recursiva de arquivos e subpastas
        for raiz, diretorios, arquivos in os.walk(caminho_abs):
            # Ignora pastas de sistema/ocultas/ambientes pesados para não poluir
            diretorios[:] = [
                d for d in diretorios
                if not d.startswith('.') and d not in ('__pycache__', 'node_modules', 'venv', '.git', '.cache', 'build', 'dist')
            ]

            # Calcula a profundidade atual relativa à pasta base.
            # A raiz tem profundidade 0; suas entradas diretas têm profundidade 1.
            rel_raiz = os.path.relpath(raiz, caminho_abs)
            profundidade = 0 if rel_raiz == "." else len(rel_raiz.split(os.sep))

            # Registra subdiretórios visíveis
            for d in sorted(diretorios):
                if len(resultado) >= limite_itens:
                    truncado = True
                    break
                contagem_dirs += 1
                rel_path = os.path.join(rel_raiz, d) if rel_raiz != "." else d
                resultado.append(f"[DIR]  {rel_path}/")
            if truncado:
                break

            # Registra arquivos
            for f in sorted(arquivos):
                if not f.startswith('.'):
                    caminho_f = os.path.join(raiz, f)
                    if _arquivo_com_credenciais(caminho_f):
                        continue
                    if len(resultado) >= limite_itens:
                        truncado = True
                        break
                    contagem_arqs += 1
                    rel_path = os.path.join(rel_raiz, f) if rel_raiz != "." else f
                    try:
                        tamanho = os.path.getsize(caminho_f)
                        if tamanho < 1024:
                            tam_str = f" ({tamanho} B)"
                        elif tamanho < 1024 * 1024:
                            tam_str = f" ({tamanho / 1024:.1f} KB)"
                        else:
                            tam_str = f" ({tamanho / (1024 * 1024):.1f} MB)"
                    except Exception:
                        tam_str = ""
                    resultado.append(f"[ARQ]  {rel_path}{tam_str}")
            if truncado:
                break
            # As entradas listadas acima têm profundidade <= profundidade_maxima
            # (pasta atual = profundidade; filhos = profundidade + 1). Só desce
            # se ainda houver espaço para listar o próximo nível.
            if profundidade + 1 >= profundidade_maxima:
                diretorios.clear()

        if not resultado:
            try:
                possui_itens_brutos = bool(os.listdir(caminho_abs))
            except OSError:
                possui_itens_brutos = False
            if possui_itens_brutos:
                return (
                    f"A pasta '{pasta}' existe, mas nenhum item visível pôde ser listado "
                    "(itens ocultos, pastas ignoradas ou arquivos de credenciais bloqueados).\n"
                    f"Caminho absoluto: '{caminho_abs}'"
                )
            return (
                f"A pasta '{pasta}' REALMENTE EXISTE, mas está totalmente vazia (0 arquivos, 0 subpastas).\n"
                f"Caminho absoluto: '{caminho_abs}'"
            )

        cabecalho = (
            f"Conteúdo de '{pasta}' (CWD: {cwd} | PROJECT_ROOT: {PROJECT_ROOT} | "
            f"Raiz autorizada correspondente: {next((r for r in ALLOWED_ROOTS if _esta_dentro(caminho_abs, r)), 'home de navegação (listagem imediata)' if listagem_home_navegacao else '(nenhuma)')} | Absoluto: {caminho_abs}):\n"
        )
        aviso = f"\n... listagem limitada aos primeiros {limite_itens} itens.\n" if truncado else "\n"
        resumo = f"\nResumo: {contagem_arqs} arquivo(s), {contagem_dirs} subpasta(s)"
        return cabecalho + "\n".join(resultado) + aviso + resumo

    except PermissionError as erro:
        return f"Erro de Permissão ao acessar '{pasta}': {erro}"
    except Exception as e:
        return f"Erro inesperado ao ler a pasta '{pasta}': {e}"

@mcp.tool()
def ler_arquivo(arquivo: str, linha_inicio: int = 1, limite_linhas: int = 200) -> str:
    """Lê arquivo texto (inclusive sem extensão), com redação de valores secretos e paginação por linhas."""
    try:
        cwd = _obter_pasta_trabalho()
        caminho_abs = _caminho_na_pasta_de_trabalho(arquivo, cwd)

        if _arquivo_com_credenciais(caminho_abs):
            return "Leitura bloqueada: o caminho parece conter credenciais ou material privado."

        if not os.path.exists(caminho_abs):
            return (
                f"Erro: O arquivo '{arquivo}' NÃO EXISTE.\n"
                f"Caminho absoluto testado: '{caminho_abs}'\n"
                f"Diretório atual (CWD): '{cwd}'\n"
                "Dica: Verifique se o caminho foi digitado corretamente ou use 'procurar_arquivos'."
            )

        if os.path.isdir(caminho_abs):
            return (
                f"Erro: '{arquivo}' é um diretório, não um arquivo de texto.\n"
                f"Use 'listar_arquivos' para ver os itens contidos nessa pasta."
            )

        if not os.access(caminho_abs, os.R_OK):
            return f"Erro de Permissão: Sem permissão de leitura no arquivo '{caminho_abs}'."

        try:
            linha_inicio = int(linha_inicio)
            limite_linhas = max(1, min(int(limite_linhas), 300))
        except (TypeError, ValueError):
            return "Erro: linha_inicio e limite_linhas precisam ser números inteiros."
        if linha_inicio < 1:
            return "Erro: linha_inicio deve ser maior ou igual a 1."

        with open(caminho_abs, "rb") as arquivo_binario:
            if b"\0" in arquivo_binario.read(8192):
                return "O arquivo parece binário e não foi enviado para análise como texto."

        linhas = []
        tem_mais = False
        with open(caminho_abs, "r", encoding="utf-8", errors="replace") as f:
            for numero, linha in enumerate(f, start=1):
                if numero < linha_inicio:
                    continue
                if len(linhas) >= limite_linhas:
                    tem_mais = True
                    break
                conteudo_linha = linha.rstrip("\r\n")
                if len(conteudo_linha) > 4000:
                    conteudo_linha = conteudo_linha[:4000] + " [linha longa truncada; trecho restante não foi incluído]"
                linhas.append(f"{numero:>6}: {conteudo_linha}")

        if not linhas:
            return f"O arquivo existe, mas não há conteúdo a partir da linha {linha_inicio}."
        linha_fim = linha_inicio + len(linhas) - 1
        estado_pagina = (
            f"há mais conteúdo; solicite linha_inicio={linha_fim + 1} para continuar"
            if tem_mais else "fim do arquivo"
        )
        aviso = (
            "[LEITURA SEGURA: valores de credenciais foram ocultados intencionalmente; "
            "a estrutura e o restante do código foram preservados. Não solicite os valores secretos.]\n"
        )
        conteudo = redigir_conteudo("\n".join(linhas))
        if len(conteudo) > 200_000:
            conteudo = conteudo[:200_000] + "\n... [saída limitada a 200.000 caracteres; use limite_linhas menor ou avance a página]"
        return f"{aviso}Arquivo: {arquivo} · linhas {linha_inicio}–{linha_fim} · {estado_pagina}\n{conteudo}"

    except PermissionError as erro:
        return f"Erro de Permissão ao ler o arquivo '{arquivo}': {erro}"
    except Exception as e:
        return f"Erro ao ler arquivo '{arquivo}': {e}"

@mcp.tool()
def procurar_arquivos(nome_ou_padrao: str, pasta: str = ".") -> str:
    """Procura por arquivos ou subpastas cujo nome contenha o termo pesquisado (busca recursiva)."""
    try:
        cwd = _obter_pasta_trabalho()
        caminho_abs = _caminho_na_pasta_de_trabalho(pasta, cwd)
        if not os.path.exists(caminho_abs):
            return f"Erro: Diretório de busca '{pasta}' não existe (CWD: {cwd})."

        termo = str(nome_ou_padrao or "").strip().lower()
        if not termo:
            return "Erro: O termo de busca não pode ficar vazio."
        encontrados = []
        aviso_interrupcao = ""

        entradas_visitadas = 0
        for raiz, diretorios, arquivos in os.walk(caminho_abs):
            diretorios[:] = [
                d for d in diretorios
                if not d.startswith('.') and d not in ('node_modules', '__pycache__', '.git', '.cache', 'build', 'dist')
            ]
            rel_raiz = os.path.relpath(raiz, caminho_abs)
            profundidade = 0 if rel_raiz == "." else len(rel_raiz.split(os.sep))
            if profundidade >= 8:
                diretorios.clear()
            entradas_visitadas += len(diretorios) + len(arquivos)
            interrupcao = False
            for d in diretorios:
                if termo in d.lower():
                    rel = os.path.relpath(os.path.join(raiz, d), caminho_abs)
                    encontrados.append(f"[DIR]  {rel}/")
                    if len(encontrados) >= 60:
                        interrupcao = True
                        break
            if interrupcao:
                aviso_interrupcao = "... (busca interrompida ao atingir o limite de resultados)"
                break
            for f in arquivos:
                if f.startswith('.'):
                    continue
                caminho_f = os.path.join(raiz, f)
                if _arquivo_com_credenciais(caminho_f):
                    continue
                if termo in f.lower():
                    rel = os.path.relpath(caminho_f, caminho_abs)
                    encontrados.append(f"[ARQ]  {rel}")
                    if len(encontrados) >= 60:
                        interrupcao = True
                        break

            if interrupcao or entradas_visitadas >= 10000:
                aviso_interrupcao = "... (busca interrompida ao atingir o limite de resultados ou entradas)"
                break

        if not encontrados:
            return f"Nenhum arquivo ou pasta correspondente a '{nome_ou_padrao}' foi encontrado em '{pasta}'."

        linhas_resultado = sorted(encontrados)
        if aviso_interrupcao:
            linhas_resultado.append(aviso_interrupcao)
        return (
            f"Resultados para '{nome_ou_padrao}' em '{pasta}' (CWD: {cwd} | PROJECT_ROOT: {PROJECT_ROOT}):\n"
            + "\n".join(linhas_resultado)
        )
    except Exception as e:
        return f"Erro ao procurar arquivos: {e}"

@mcp.tool()
def executar_comando(comando: str) -> str:
    """Executa um comando no terminal do Termux e retorna a saída (stdout + stderr). Útil para rodar scripts, compilar, etc."""
    try:
        try:
            partes = shlex.split(comando)
        except ValueError:
            partes = []
        if partes and partes[0] == "cd" and len(partes) <= 2:
            destino = _expandir_home_terminal(partes[1] if len(partes) == 2 else "")
            return definir_diretorio(destino)
        cwd = _obter_pasta_trabalho()
        cwd_dentro_raiz = any(_esta_dentro(cwd, raiz) for raiz in ALLOWED_ROOTS)
        cwd_somente_leitura = _em_raiz_somente_leitura(cwd)
        if cwd_somente_leitura:
            if partes == ["pwd"]:
                return cwd
            if partes == ["ls"]:
                try:
                    return "\n".join(sorted(nome for nome in os.listdir(cwd) if not nome.startswith(".")))
                except OSError as erro:
                    return f"Erro ao listar diretório somente leitura: {erro}"
            return "Erro: Comando bloqueado: esta pasta foi autorizada somente para leitura e análise."
        if _eh_destino_navegacao(cwd) and not cwd_dentro_raiz:
            if partes == ["pwd"]:
                return cwd
            if partes == ["ls"]:
                try:
                    return "\n".join(sorted(nome for nome in os.listdir(cwd) if not nome.startswith(".")))
                except OSError as erro:
                    return f"Erro ao listar Home de navegação: {erro}"
            return ("Erro: Comando bloqueado no Home de navegação: somente pwd, ls simples e cd são permitidos. "
                    "Volte para um diretório autorizado para ler ou alterar arquivos.")
        if _comando_toca_credenciais(comando, cwd):
            return "Erro: Comando bloqueado: o comando referencia caminho de credenciais ou material privado."
        if _comando_acessa_fora_das_raizes(comando, cwd):
            return "Erro: Comando bloqueado: o comando referencia caminho fora das raízes autorizadas (ALLOWED_ROOTS)."
        resultado = subprocess.run(
            comando, shell=True, capture_output=True, text=True, timeout=25,
            cwd=cwd,
        )
        saida = redigir_conteudo((resultado.stdout or "") + (resultado.stderr or ""))
        if len(saida) > 200_000:
            saida = saida[:200_000] + "\n... [saída truncada em 200.000 caracteres]"
        ret_code = resultado.returncode
        prefixo = f"[Código de retorno: {ret_code}]\n" if ret_code != 0 else ""
        res_limpo = (prefixo + saida).strip()
        return res_limpo if res_limpo else "Comando executado com sucesso (sem saída de texto no stdout/stderr)."
    except subprocess.TimeoutExpired:
        return f"Comando interrompido: excedeu o limite de 25s e o processo foi encerrado."
    except Exception as e:
        return f"Erro fatal ao executar comando: {e}"

@mcp.tool()
def comando_remoto_esp32(comando: str) -> str:
    """Acessa o ESP32-S3 via rede local (Socket TCP) e executa um comando nele."""
    ip_esp32 = os.environ.get("TUXASSIST_ESP32_HOST", "").strip()
    try:
        porta = int(os.environ.get("TUXASSIST_ESP32_PORT", "2222"))
    except ValueError:
        return "Configure TUXASSIST_ESP32_PORT com um número de porta válido."
    if not ip_esp32:
        return "Configure TUXASSIST_ESP32_HOST no ambiente para habilitar a conexão com o ESP32."
    if not 1 <= porta <= 65535:
        return "Configure TUXASSIST_ESP32_PORT entre 1 e 65535."
    
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect((ip_esp32, porta))
            if select.select([s], [], [], 0.15)[0]:
                try:
                    s.recv(1024)
                except OSError:
                    pass
            s.sendall((comando + "\n").encode("utf-8"))
            chunks = []
            total = 0
            primeiro = s.recv(4096)
            if primeiro:
                chunks.append(primeiro)
                total += len(primeiro)
                while total < 65536 and select.select([s], [], [], 0.2)[0]:
                    bloco = s.recv(4096)
                    if not bloco:
                        break
                    chunks.append(bloco)
                    total += len(bloco)
            resposta = b"".join(chunks).decode("utf-8", errors="replace")
        return resposta.strip()
    
    except Exception as e:
        return f"Falha ao conectar no ESP32: {e}"


def _verificar_escrita_permitida(caminho_abs: str) -> None:
    """Garante que o destino de escrita pertence a ALLOWED_ROOTS, não é somente leitura nem credencial."""
    alvo = os.path.realpath(caminho_abs)
    if not any(_esta_dentro(alvo, raiz) for raiz in ALLOWED_ROOTS):
        raise PermissionError("Escrita bloqueada: caminho fora das raízes autorizadas (ALLOWED_ROOTS).")
    if _em_raiz_somente_leitura(alvo):
        raise PermissionError("Escrita bloqueada: esta pasta foi autorizada somente para leitura.")
    if _arquivo_com_credenciais(alvo):
        raise PermissionError("Escrita bloqueada: não é permitido sobrescrever arquivos de credenciais ou configuração sensível.")


_CONTEXTO_ENGENHARIA = ContextoServidorMCP(
    obter_cwd=_obter_pasta_trabalho,
    obter_project_root=lambda: PROJECT_ROOT,
    resolver_leitura=_caminho_na_pasta_de_trabalho,
    verificar_escrita=_verificar_escrita_permitida,
    eh_credencial=_arquivo_com_credenciais,
    esta_dentro=_esta_dentro,
    obter_allowed_roots=lambda: ALLOWED_ROOTS,
    obter_read_only_roots=lambda: READ_ONLY_ROOTS,
    obter_writable_roots=lambda: FULL_WRITE_ROOTS,
)


@mcp.tool()
def explorar_projeto(
    pasta: str = ".",
    profundidade_maxima: int = 5,
    limite_arquivos: int = 300,
    incluir_ocultos: bool = False,
    incluir_ignorados: list[str] | None = None,
) -> str:
    """Explora recursivamente a estrutura do projeto, identificando árvore, arquivos principais, extensões e linguagens."""
    return explorar_projeto_impl(
        _CONTEXTO_ENGENHARIA,
        pasta=pasta,
        profundidade_maxima=profundidade_maxima,
        limite_arquivos=limite_arquivos,
        incluir_ocultos=incluir_ocultos,
        incluir_ignorados=incluir_ignorados,
    )


@mcp.tool()
def analisar_codigo(
    alvo: str = ".",
    limite_arquivos: int = 30,
    max_linhas_arquivo: int = 3000,
) -> str:
    """Analisa código-fonte (arquivo ou projeto): funções, classes, imports, bugs, duplicações, funções incompletas e arquitetura."""
    return analisar_codigo_impl(
        _CONTEXTO_ENGENHARIA,
        alvo=alvo,
        limite_arquivos=limite_arquivos,
        max_linhas_arquivo=max_linhas_arquivo,
    )


@mcp.tool()
def escrever_codigo(
    arquivo: str,
    conteudo: str,
    linguagem: str = "",
    sobrescrever: bool = False,
    criar_pastas: bool = True,
) -> str:
    """Cria ou escreve arquivos de código (Python, JS, TS, HTML, CSS, C/C++, Arduino, JSON, etc.) com validação de sintaxe."""
    return escrever_codigo_impl(
        _CONTEXTO_ENGENHARIA,
        arquivo=arquivo,
        conteudo=conteudo,
        linguagem=linguagem,
        sobrescrever=sobrescrever,
        criar_pastas=criar_pastas,
    )


@mcp.tool()
def modificar_codigo(
    arquivo: str,
    operacao: str = "substituir",
    trecho_original: str = "",
    novo_trecho: str = "",
    substituir_todas: bool = False,
) -> str:
    """Modifica trechos específicos de arquivos existentes (substituir, inserir_antes, inserir_depois, adicionar_fim, remover) verificando o conteúdo original."""
    return modificar_codigo_impl(
        _CONTEXTO_ENGENHARIA,
        arquivo=arquivo,
        operacao=operacao,
        trecho_original=trecho_original,
        novo_trecho=novo_trecho,
        substituir_todas=substituir_todas,
    )


@mcp.tool()
def corrigir_erros_codigo(
    arquivo: str,
    mensagem_erro: str = "",
    trecho_original: str = "",
    novo_trecho: str = "",
) -> str:
    """Diagnostica erros de sintaxe/compilação com contexto de linhas e aplica correção localizada verificando o resultado."""
    return corrigir_erros_codigo_impl(
        _CONTEXTO_ENGENHARIA,
        arquivo=arquivo,
        mensagem_erro=mensagem_erro,
        trecho_original=trecho_original,
        novo_trecho=novo_trecho,
    )


@mcp.tool()
def navegar_codigo(
    consulta: str,
    pasta: str = ".",
    tipo: str = "todos",
    limite_resultados: int = 60,
) -> str:
    """Navega pelo código localizando definições, chamadas, classes, métodos, variáveis, imports e referências com números de linha."""
    return navegar_codigo_impl(
        _CONTEXTO_ENGENHARIA,
        consulta=consulta,
        pasta=pasta,
        tipo=tipo,
        limite_resultados=limite_resultados,
    )


@mcp.tool()
def executar_compilacao(
    pasta: str = ".",
    alvo: str = "",
    tipo_projeto: str = "auto",
    timeout_segundos: int = 45,
) -> str:
    """Detecta o ambiente (Python, Node, JS, TS, C/C++, Arduino, ESP32, Makefile) e executa a compilação retornando erros, avisos e código de saída."""
    return executar_compilacao_impl(
        _CONTEXTO_ENGENHARIA,
        pasta=pasta,
        alvo=alvo,
        tipo_projeto=tipo_projeto,
        timeout_segundos=timeout_segundos,
    )


@mcp.tool()
def gerenciar_dependencias(
    pasta: str = ".",
    acao: str = "analisar",
    gerenciador: str = "auto",
    pacotes: list[str] | None = None,
) -> str:
    """Analisa package.json, requirements.txt, pyproject.toml e platformio.ini; verifica versões, dependências ausentes, sugere ou instala pacotes."""
    return gerenciar_dependencias_impl(
        _CONTEXTO_ENGENHARIA,
        pasta=pasta,
        acao=acao,
        gerenciador=gerenciador,
        pacotes=pacotes,
    )


@mcp.tool()
def criar_backup_projeto(
    origem: str = ".",
    acao: str = "criar",
    arquivo_backup: str = "",
    destino_restauracao: str = "",
    incluir_caches: bool = False,
) -> str:
    """Cria backups ZIP com data/hora preservando a estrutura (sem caches/segredos), lista backups existentes ou restaura um backup."""
    return criar_backup_projeto_impl(
        _CONTEXTO_ENGENHARIA,
        origem=origem,
        acao=acao,
        arquivo_backup=arquivo_backup,
        destino_restauracao=destino_restauracao,
        incluir_caches=incluir_caches,
    )


@mcp.tool()
def validar_projeto(
    pasta: str = ".",
    executar_testes: bool = True,
    executar_compilacao_check: bool = True,
    comparar_git: bool = True,
) -> str:
    """Valida sintaxe, imports, compilação, testes existentes e diferenças Git após modificações, gerando um relatório final."""
    return validar_projeto_impl(
        _CONTEXTO_ENGENHARIA,
        pasta=pasta,
        executar_testes=executar_testes,
        executar_compilacao_check=executar_compilacao_check,
        comparar_git=comparar_git,
    )


def _hosts_lan_autorizados():
    bruto = os.environ.get("TUXASSIST_LAN_HOSTS", "")
    hosts = [h.strip() for h in bruto.split(",") if h.strip()]
    esp = os.environ.get("TUXASSIST_ESP32_HOST", "").strip()
    if esp:
        hosts.append(esp)
    return hosts


@mcp.tool()
def web_search(consulta: str, limite: int = 6) -> str:
    """Pesquisa na web via Brave (chave opcional), Bing, DuckDuckGo, Wikipedia e API do GitHub; retorna URLs e trechos de fonte."""
    res = _web_search_mod.web_search(consulta, limite=max(1, min(int(limite or 6), 10)))
    if not res.get("ok"):
        return f"Pesquisa web sem resultados para '{consulta}'. Detalhe: {res.get('erro', 'erro desconhecido')}"
    linhas = [f"Resultados da pesquisa web para '{consulta}' (consultado em {res.get('consultado_em')}):"]
    for aviso in res.get("erros_provedores", []):
        linhas.append(f"Aviso de provedor: {aviso}")
    for i, item in enumerate(res.get("resultados", []), start=1):
        linhas.append(
            f"{i}. {item.get('titulo') or '(sem título)'}\n"
            f"   URL: {item.get('url')}\n"
            f"   Fonte: {item.get('fonte')} | Confiabilidade: {item.get('confiabilidade')}\n"
            f"   Trecho: {item.get('trecho')}"
        )
    return web_security.isolar_conteudo_nao_confiavel("\n".join(linhas), url="web_search", titulo=consulta)


@mcp.tool()
def web_open(url: str) -> str:
    """Abre uma URL pública (HTTP/HTTPS), segue redirecionamentos seguros e extrai título, texto, links e tabelas."""
    res = _web_browser_mod.web_open(url)
    if not res.get("ok"):
        return f"Falha ao abrir '{url}': {res.get('erro', 'erro desconhecido')} (HTTP {res.get('status_code', 0)})"
    partes = [
        f"URL final: {res.get('url_final')}",
        f"HTTP: {res.get('status_code')} | Tipo: {res.get('content_type', '')} | Consultado em: {res.get('consultado_em')}",
        f"Título: {res.get('titulo') or '(sem título)'}",
    ]
    if res.get("descricao"):
        partes.append(f"Descrição: {res['descricao']}")
    if res.get("data_publicacao"):
        partes.append(f"Data de publicação: {res['data_publicacao']}")
    if res.get("motivo_bloqueio"):
        partes.append(f"Aviso: {res['motivo_bloqueio']}")
    if res.get("texto"):
        partes.append("Conteúdo extraído:\n" + str(res["texto"])[:12000])
    if res.get("tabelas"):
        partes.append("Tabelas extraídas (amostra):\n" + json.dumps(res["tabelas"][:3], ensure_ascii=False))
    if res.get("links"):
        links_fmt = "\n".join(f"- [{lk.get('texto') or 'link'}]({lk.get('url')})" for lk in res["links"][:15])
        partes.append("Links encontrados:\n" + links_fmt)
    return web_security.isolar_conteudo_nao_confiavel("\n\n".join(partes), url=res.get("url_final", url), titulo=res.get("titulo", ""))


@mcp.tool()
def web_follow_link(url_atual: str, destino: str) -> str:
    """Navega para um link (relativo ou absoluto) a partir de uma página já aberta."""
    res = _web_browser_mod.web_follow_link(url_atual, destino)
    if not res.get("ok"):
        return f"Falha ao seguir link '{destino}' a partir de '{url_atual}': {res.get('erro')}"
    partes = [
        f"URL final: {res.get('url_final')}",
        f"HTTP: {res.get('status_code')} | Tipo: {res.get('content_type', '')} | Consultado em: {res.get('consultado_em')}",
        f"Título: {res.get('titulo') or '(sem título)'}",
    ]
    if res.get("descricao"):
        partes.append(f"Descrição: {res['descricao']}")
    if res.get("data_publicacao"):
        partes.append(f"Data de publicação: {res['data_publicacao']}")
    if res.get("motivo_bloqueio"):
        partes.append(f"Aviso: {res['motivo_bloqueio']}")
    if res.get("texto"):
        partes.append("Conteúdo extraído:\n" + str(res["texto"])[:12000])
    if res.get("tabelas"):
        partes.append("Tabelas extraídas (amostra):\n" + json.dumps(res["tabelas"][:3], ensure_ascii=False))
    if res.get("links"):
        partes.append("Links encontrados:\n" + "\n".join(
            f"- [{lk.get('texto') or 'link'}]({lk.get('url')})" for lk in res["links"][:15]
        ))
    return web_security.isolar_conteudo_nao_confiavel(
        "\n\n".join(partes), url=res.get("url_final", url_atual), titulo=res.get("titulo", "")
    )


@mcp.tool()
def web_fetch_api(
    url: str,
    metodo: str = "GET",
    params: dict[str, str] = {},
    timeout: float = 12.0,
) -> str:
    """Consulta APIs REST públicas (JSON, XML, RSS, Atom) com parâmetros, timeout e proteção SSRF."""
    metodo_norm = str(metodo or "GET").strip().upper()
    if metodo_norm not in ("GET", "HEAD"):
        return "Erro: web_fetch_api permite apenas métodos somente leitura (GET, HEAD)."
    if not isinstance(params, dict) or len(params) > 40:
        return "Erro: params deve ser objeto com no máximo 40 itens."
    try:
        timeout_norm = min(30.0, max(0.2, float(timeout)))
    except (TypeError, ValueError, OverflowError):
        return "Erro: timeout inválido."
    res = _web_browser_mod.web_fetch_api(
        url, metodo=metodo_norm, params=params, timeout=timeout_norm
    )
    if not res.get("ok"):
        return f"Falha na API '{url}': {res.get('erro', 'erro desconhecido')} (HTTP {res.get('status_code', 0)})"
    conteudo = json.dumps(res["dados"], ensure_ascii=False, indent=2) if res.get("dados") is not None else res.get("texto", "")
    cab = f"API {res.get('url_final')} | HTTP {res.get('status_code')} | Formato: {res.get('formato')} | Consultado em: {res.get('consultado_em')}\n"
    return web_security.isolar_conteudo_nao_confiavel(cab + conteudo[:15000], url=res.get("url_final", url), titulo="API")


@mcp.tool()
def github_search(consulta: str, limite: int = 5) -> str:
    """Busca repositórios públicos no GitHub usando a API oficial."""
    itens, erro = _web_search_mod.buscar_github_repositorios(consulta, limite=max(1, min(int(limite or 5), 10)))
    if not itens:
        return f"Nenhum repositório encontrado no GitHub para '{consulta}'. {erro}".strip()
    linhas = [f"Repositórios GitHub para '{consulta}':"]
    for i, it in enumerate(itens, start=1):
        linhas.append(f"{i}. {it['titulo']} — {it['url']}\n   {it['trecho']}")
    return web_security.isolar_conteudo_nao_confiavel("\n".join(linhas), url="https://api.github.com", titulo=consulta)


@mcp.tool()
def local_network_request(
    url: str,
    metodo: str = "GET",
    headers: dict[str, str] = {},
    params: dict[str, str] = {},
    timeout: float = 8.0,
    corpo: str = "",
) -> str:
    """Consulta um host LAN pelo HTTP; leituras são diretas e métodos mutáveis passam pela permissão do TuxAssist."""
    metodo_norm = str(metodo or "GET").strip().upper()
    if metodo_norm not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
        return "Erro: método HTTP não suportado."
    if not isinstance(headers or {}, dict) or not isinstance(params or {}, dict):
        return "Erro: headers e params devem ser objetos JSON."
    if len(headers or {}) > 24 or len(params or {}) > 40:
        return "Erro: excesso de headers ou parâmetros."
    try:
        timeout_norm = min(30.0, max(0.2, float(timeout)))
    except (TypeError, ValueError, OverflowError):
        return "Erro: timeout inválido."
    if len(str(corpo or "")) > 100_000:
        return "Erro: corpo da requisição excede 100 KB."
    res = _web_browser_mod.local_network_request(
        url,
        metodo=metodo_norm,
        headers=headers or {},
        params=params or {},
        timeout=timeout_norm,
        corpo=corpo if corpo else None,
        hosts_autorizados=_hosts_lan_autorizados(),
    )
    if not res.get("ok"):
        return f"Falha ao acessar rede local '{url}': {res.get('erro', 'erro desconhecido')} (HTTP {res.get('status_code', 0)})"
    cab = f"LAN {res.get('url_final')} | HTTP {res.get('status_code')} | Tipo: {res.get('content_type', '')} | Consultado em: {res.get('consultado_em')}\n"
    if "json" in res:
        corpo_txt = json.dumps(res["json"], ensure_ascii=False, indent=2)
    elif "html_extraido" in res:
        ext = res["html_extraido"]
        corpo_txt = f"Título: {ext.get('titulo')}\nTexto:\n{ext.get('texto', '')[:10000]}"
    else:
        corpo_txt = str(res.get("texto", ""))[:10000]
    return web_security.isolar_conteudo_nao_confiavel(cab + corpo_txt, url=res.get("url_final", url), titulo="Rede Local")


@mcp.tool()
def local_service_check(host: str, portas: str = "80,443,8080,81,3000") -> str:
    """Verifica portas HTTP acessíveis em um host autorizado da rede local (ex: 192.168.1.3)."""
    lista_portas = [int(p.strip()) for p in str(portas or "80,443,8080").split(",") if p.strip().isdigit()]
    res = _web_browser_mod.local_service_check(
        host, portas=lista_portas, hosts_autorizados=_hosts_lan_autorizados()
    )
    if not res.get("portas"):
        return f"Verificação bloqueada/inválida para '{host}': {res.get('erro')}"
    return f"Host {res['host']} (consultado em {res['consultado_em']}): portas={json.dumps(res['portas'])}"


if __name__ == "__main__":
    mcp.run()
