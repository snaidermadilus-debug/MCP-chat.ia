from mcp.server.mcpserver import MCPServer
import os
import subprocess
import socket
import re
import threading
import shlex
from redacao import redigir_conteudo

_WORKSPACE_LOCK = threading.RLock()
_WORKSPACE = os.path.realpath(os.getcwd())


def _obter_pasta_trabalho() -> str:
    with _WORKSPACE_LOCK:
        return _WORKSPACE


def _caminho_na_pasta_de_trabalho(caminho: str, raiz=None) -> str:
    """Resolve um caminho e impede que ferramentas de leitura escapem do CWD."""
    raiz = os.path.realpath(raiz or _obter_pasta_trabalho())
    expandido = os.path.expanduser(caminho)
    alvo = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(raiz, expandido))
    try:
        dentro = os.path.commonpath((raiz, alvo)) == raiz
    except ValueError:
        dentro = False
    if not dentro:
        raise PermissionError("O caminho está fora da pasta de trabalho selecionada.")
    return alvo


def _arquivo_com_credenciais(caminho: str) -> bool:
    partes = [parte.lower() for parte in os.path.normpath(caminho).split(os.sep)]
    nome = partes[-1]
    excecoes = {".env.example", ".env.sample", ".env.template"}
    if any(parte in {".ssh", ".gnupg", ".aws"} for parte in partes):
        return True
    if nome.startswith(".env") and nome not in excecoes:
        return True
    if nome in {".netrc", ".npmrc", ".pypirc", ".git-credentials", "auth.json", "credentials.json", "token.json", "tokens.json", "cookies.sqlite"}:
        return True
    if nome.startswith(("secret.", "secrets.", "credential.", "credentials.")):
        return True
    return os.path.splitext(nome)[1] in {".enc", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"} or bool(re.fullmatch(r"id_(?:rsa|dsa|ecdsa|ed25519)", nome))


mcp = MCPServer("TuxServer")

@mcp.tool()
def definir_diretorio(pasta: str) -> str:
    """Define a pasta de trabalho para ferramentas relativas e comandos deste servidor MCP."""
    try:
        expandido = os.path.expanduser(pasta)
        caminho = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(_obter_pasta_trabalho(), expandido))
        if not os.path.isdir(caminho):
            return f"Erro: '{caminho}' não existe ou não é uma pasta."
        if not os.access(caminho, os.R_OK | os.X_OK):
            return f"Erro: sem permissão para acessar '{caminho}'."
        global _WORKSPACE
        with _WORKSPACE_LOCK:
            _WORKSPACE = caminho
        return f"Pasta de trabalho MCP alterada para: {caminho}"
    except Exception as erro:
        return f"Erro ao definir pasta de trabalho: {erro}"


@mcp.tool()
def listar_arquivos(pasta: str = ".", profundidade_maxima: int = 3) -> str:
    """Lista todos os arquivos e subpastas de um diretório com verificação rigorosa de existência, permissões e tipo de caminho."""
    try:
        cwd = _obter_pasta_trabalho()
        caminho_abs = _caminho_na_pasta_de_trabalho(pasta, cwd)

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

        cabecalho = f"Conteúdo de '{pasta}' (CWD: {cwd} | Absoluto: {caminho_abs}):\n"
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
                if len(conteudo_linha) > 16000:
                    conteudo_linha = conteudo_linha[:16000] + " [linha longa truncada; trecho restante não foi incluído]"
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

        return f"Resultados para '{nome_ou_padrao}' em '{pasta}' (CWD: {cwd}):\n" + "\n".join(sorted(encontrados))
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
            destino = partes[1] if len(partes) == 2 else os.path.expanduser("~")
            return definir_diretorio(destino)
        resultado = subprocess.run(
            comando, shell=True, capture_output=True, text=True, timeout=25,
            cwd=_obter_pasta_trabalho(),
        )
        saida = (resultado.stdout or "") + (resultado.stderr or "")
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
