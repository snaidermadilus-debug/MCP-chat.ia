from mcp.server.mcpserver import MCPServer
import os
import subprocess
import socket
import re
import threading
import shlex
from redacao import redigir_conteudo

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
_raizes_padrao = [r for r in _raizes_padrao if r not in _raizes_navegacao]
ALLOWED_ROOTS = list(dict.fromkeys(
    _raizes_padrao + [
        os.path.realpath(os.path.expanduser(p)) for p in _roots_env.split(os.pathsep)
        if p and os.path.isdir(os.path.expanduser(p))
        and os.path.realpath(os.path.expanduser(p)) != TERMUX_HOME
    ]
))
READ_ONLY_ROOTS = []
_WORKSPACE = _CWD


def _obter_pasta_trabalho() -> str:
    with _WORKSPACE_LOCK:
        return CWD


def _caminho_na_pasta_de_trabalho(caminho: str, raiz=None) -> str:
    """Resolve relativo ao CWD e permite o destino só se pertencer a ALLOWED_ROOTS."""
    base = os.path.realpath(raiz or _obter_pasta_trabalho())
    expandido = os.path.expanduser(caminho)
    alvo = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(base, expandido))
    if not any(_esta_dentro(alvo, autorizado) for autorizado in ALLOWED_ROOTS):
        raise PermissionError("O caminho não está dentro de nenhuma raiz autorizada (ALLOWED_ROOTS).")
    return alvo


def _esta_dentro(caminho: str, raiz: str) -> bool:
    try:
        return os.path.commonpath((os.path.realpath(raiz), os.path.realpath(caminho))) == os.path.realpath(raiz)
    except ValueError:
        return False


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
    global _WORKSPACE, CWD, PROJECT_ROOT, ALLOWED_ROOTS, READ_ONLY_ROOTS, SESSION_HOME, TERMUX_HOME
    session_home_explicito = session_home is not None
    cwd = os.path.realpath(os.path.expanduser(cwd))
    project_root = os.path.realpath(os.path.expanduser(project_root))
    session_home = os.path.realpath(os.path.expanduser(session_home or cwd))
    termux_home = os.path.realpath(os.path.expanduser(termux_home or TERMUX_HOME))
    if not all(os.path.isdir(p) for p in (cwd, project_root, session_home, termux_home)):
        raise ValueError("CWD, PROJECT_ROOT, SESSION_HOME e TERMUX_HOME precisam ser diretórios existentes.")
    # Quando SESSION_HOME foi explicitado, não promova essa pasta a raiz de arquivos.
    raizes = [r for r in (project_root, cwd) if r != termux_home]
    if session_home_explicito:
        raizes = [r for r in raizes if r != session_home]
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
        "tuxassist_web_config.json", "tuxassist_chaves.enc",
    }:
        return True
    if nome.startswith(("secret.", "secrets.", "credential.", "credentials.")):
        return True
    return os.path.splitext(nome)[1] in {".enc", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"} or bool(re.fullmatch(r"id_(?:rsa|dsa|ecdsa|ed25519)", nome))


mcp = MCPServer("TuxServer")

@mcp.tool()
def definir_diretorio(pasta: str, adicionar_raiz: bool = False, definir_projeto: bool = False,
                      somente_leitura: bool = False) -> str:
    """Define CWD; adicionar_raiz só é usado após seleção explícita do usuário no cliente."""
    global _WORKSPACE, CWD, PROJECT_ROOT, ALLOWED_ROOTS, READ_ONLY_ROOTS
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
        if somente_leitura and not adicionar_raiz:
            return "Erro: autorização somente leitura exige adicionar_raiz=True."
        dentro_raiz_autorizada = any(_esta_dentro(caminho, raiz) for raiz in ALLOWED_ROOTS)
        destino_navegacao = _eh_destino_navegacao(caminho)
        if not adicionar_raiz and not dentro_raiz_autorizada and not destino_navegacao:
            return f"Erro: pasta fora das raízes autorizadas: '{caminho}'."
        with _WORKSPACE_LOCK:
            _WORKSPACE = caminho
            CWD = caminho
            if adicionar_raiz:
                ALLOWED_ROOTS.append(caminho)
                ALLOWED_ROOTS[:] = list(dict.fromkeys(ALLOWED_ROOTS))
                if somente_leitura:
                    READ_ONLY_ROOTS.append(caminho)
                    READ_ONLY_ROOTS[:] = list(dict.fromkeys(READ_ONLY_ROOTS))
            if definir_projeto:
                PROJECT_ROOT = caminho
                if caminho not in ALLOWED_ROOTS:
                    ALLOWED_ROOTS.append(caminho)
        return f"CWD: {caminho}\nSESSION_HOME: {SESSION_HOME}\nPROJECT_ROOT: {PROJECT_ROOT}\nALLOWED_ROOTS: {', '.join(ALLOWED_ROOTS)}"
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

            # Calcula a profundidade atual relativa à pasta base
            rel_raiz = os.path.relpath(raiz, caminho_abs)
            profundidade = 0 if rel_raiz == "." else len(rel_raiz.split(os.sep))

            if profundidade >= profundidade_maxima:
                diretorios.clear()
                continue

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
                    if len(resultado) >= limite_itens:
                        truncado = True
                        break
                    contagem_arqs += 1
                    rel_path = os.path.join(rel_raiz, f) if rel_raiz != "." else f
                    caminho_f = os.path.join(raiz, f)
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

        if not resultado:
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

        termo = nome_ou_padrao.lower()
        encontrados = []

        entradas_visitadas = 0
        for raiz, diretorios, arquivos in os.walk(caminho_abs):
            diretorios[:] = [
                d for d in diretorios
                if not d.startswith('.') and d not in ('node_modules', '__pycache__', '.git', '.cache')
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
                encontrados.append("... (busca interrompida ao atingir o limite de resultados)")
                break
            for f in arquivos:
                if termo in f.lower():
                    rel = os.path.relpath(os.path.join(raiz, f), caminho_abs)
                    encontrados.append(f"[ARQ]  {rel}")
                    if len(encontrados) >= 60:
                        interrupcao = True
                        break

            if interrupcao or entradas_visitadas >= 10000:
                encontrados.append("... (busca interrompida ao atingir o limite de resultados ou entradas)")
                break

        if not encontrados:
            return f"Nenhum arquivo ou pasta correspondente a '{nome_ou_padrao}' foi encontrado em '{pasta}'."

        return (
            f"Resultados para '{nome_ou_padrao}' em '{pasta}' (CWD: {cwd} | PROJECT_ROOT: {PROJECT_ROOT}):\n"
            + "\n".join(sorted(encontrados))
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
        cwd_somente_leitura = any(_esta_dentro(cwd, raiz) for raiz in READ_ONLY_ROOTS)
        if cwd_somente_leitura:
            if partes == ["pwd"]:
                return cwd
            if partes == ["ls"]:
                try:
                    return "\n".join(sorted(nome for nome in os.listdir(cwd) if not nome.startswith(".")))
                except OSError as erro:
                    return f"Erro ao listar diretório somente leitura: {erro}"
            if partes and partes[0] == "cd" and len(partes) <= 2:
                destino = _expandir_home_terminal(partes[1] if len(partes) == 2 else "")
                return definir_diretorio(destino)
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
        resultado = subprocess.run(
            comando, shell=True, capture_output=True, text=True, timeout=25,
            cwd=cwd,
        )
        saida = (resultado.stdout or "") + (resultado.stderr or "")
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
            s.recv(1024)
            s.sendall((comando + "\n").encode('utf-8'))
            resposta = s.recv(4096).decode('utf-8')
        return resposta.strip()
    
    except Exception as e:
        return f"Falha ao conectar no ESP32: {e}"

if __name__ == "__main__":
    mcp.run()
