import os
import re
import sys
import json
import time
import random
import asyncio
import shutil
import subprocess
import getpass
import shlex
import urllib.request
import urllib.error
import unicodedata
import contexto as contexto_modulo
import redacao as redacao_modulo
import diagnostico_visual

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cofre  # cofre criptografado das chaves de API (cofre.py)
import chatgpt_auth
import codex_engine

from mcp.client.stdio import stdio_client, StdioServerParameters
from mcp.client.session import ClientSession
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.theme import Theme
from rich.live import Live
from rich import box

# Tenta importar prompt_toolkit para a caixa de texto avançada
try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory, InMemoryHistory
    from prompt_toolkit.completion import WordCompleter
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.styles import Style
    from prompt_toolkit.shortcuts import radiolist_dialog
    PROMPT_TOOLKIT_DISPONIVEL = True
except ImportError:
    radiolist_dialog = None
    PROMPT_TOOLKIT_DISPONIVEL = False

try:
    import readline
except ImportError:
    readline = None

try:
    from google import genai
    from google.genai import types
    from google.genai.errors import APIError as GeminiAPIError
except ImportError:
    print("❌ Falta a biblioteca do Gemini! Rode: python -m pip install google-genai rich")
    exit()

VERSAO = "2.8.0"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TERMUX_HOME = os.path.realpath(os.environ.get("HOME") or os.path.expanduser("~"))

# ── Paleta de Cores ────────────────────────────────────────────────────────────
LARANJA = "#d97757"        # IA: texto das respostas + identidade TuxAssist
LARANJA_SUAVE = "#b8795f"  # Ferramentas MCP
AZUL = "#55C7F2"           # Mensagens e prompt do usuário (Ciano)
BRANCO = "#e4e4e4"         # Texto neutro/destaques
CINZA = "grey50"           # Informações discretas/sistema
VERDE_OK = "#5fd787"       # Sucesso
VERMELHO = "#ff5f5f"       # Erros
AMBAR = "#e5a84b"          # Alertas / confirmações / modo perguntar

# ANSI para saídas diretas
C_LARANJA = "\033[38;2;217;119;87m"
C_AZUL = "\033[38;2;85;199;242m"
C_AMBAR = "\033[38;2;229;168;75m"
C_CINZA = "\033[90m"
C_VERDE = "\033[92m"
C_BOLD = "\033[1m"
C_RESET = "\033[0m"

TEMA = Theme({
    "markdown.paragraph": LARANJA,
    "markdown.text": LARANJA,
    "markdown.item": LARANJA,
    "markdown.list": LARANJA,
    "markdown.em": f"italic {LARANJA}",
    "markdown.emph": f"italic {LARANJA}",
    "markdown.strong": f"bold {LARANJA}",
    "markdown.s": f"strike {LARANJA}",
    "markdown.h1": f"bold {LARANJA}",
    "markdown.h1.border": LARANJA,
    "markdown.h2": f"bold underline {LARANJA}",
    "markdown.h3": f"bold {LARANJA}",
    "markdown.h4": f"bold italic {LARANJA}",
    "markdown.h5": f"italic {LARANJA}",
    "markdown.h6": f"italic {LARANJA}",
    "markdown.code": f"bold {LARANJA}",
    "markdown.code_block": LARANJA,
    "markdown.item.bullet": f"bold {LARANJA}",
    "markdown.item.number": f"bold {LARANJA}",
    "markdown.link": f"underline {LARANJA}",
    "markdown.link_url": f"underline {LARANJA}",
    "markdown.block_quote": f"italic {LARANJA}",
    "markdown.hr": LARANJA,
})

console = Console(theme=TEMA)

CONFIG_FILE = os.path.join(BASE_DIR, "tuxassist_config.json")
CONFIG_LEGADO = "tuxassist_config.json"
PROVEDORES = cofre.PROVEDORES
MODELOS_OPENAI_DISPONIVEIS = []
RAIZES_CAMINHO_AUTORIZADAS = []
SESSION_HOME_CAMINHO = ""

SPINNER_NOME = "dots"
try:
    from rich.spinner import SPINNERS as _SPINNERS
    _SPINNERS["tux"] = {"interval": 130, "frames": ["✢", "✳", "✶", "✻", "✽", "✻", "✶", "✳"]}
    SPINNER_NOME = "tux"
except Exception:
    pass

VERBOS = [
    "Pensando", "Cogitando", "Processando", "Maquinando", "Compilando ideias",
    "Raciocinando", "Elucubrando", "Ruminando", "Tramando", "Destrinchando"
]

TUX = (
    "   .--.\n"
    "  |o_o |\n"
    "  |:_/ |\n"
    " //   \\ \\\n"
    "(|     | )\n"
    "/'\\_   _/`\\\n"
    "\\___)=(___/"
)

TOOL_LABEL = {
    "listar_arquivos": "Listar",
    "ler_arquivo": "Ler",
    "procurar_arquivos": "Procurar",
    "executar_comando": "Bash",
    "comando_remoto_esp32": "ESP32",
}

COMANDOS = {
    "/help": "mostra esta ajuda",
    "/clear": "limpa a conversa ativa (mantém pasta e estado da tarefa; alias: /limpar)",
    "/mu": "troca de provedor/modelo (aliases: /model, /modelo)",
    "/esforco": "esforço automático ou manual [auto|baixo|medio|alto]",
    "/auto": "seleciona esforço e modelo automaticamente por pedido",
    "/pasta": "define a pasta de trabalho [caminho] (aliases: /workspace, /parta)",
    "/saida": "modo de saída [normal|diagnostico|depuracao]",
    "/permissao": "configura permissões [total|media|restrita] [permanente]",
    "/debug": "atalho para /saida depuracao",
    "/tools": "lista as ferramentas MCP conectadas",
    "/status": "mostra provedor, modelo, modo, tempo e uso estimado",
    "/conversas": "mostra o histórico desta sessão [nº de mensagens] (ex: /conversas 10)",
    "/modo": "atalho legado: alterna entre permissão total e restrita",
    "/ultimo": "mostra a saída completa da última ferramenta",
    "/chaves": "gerencia chaves: /chaves · /chaves trocar [prov] · /chaves apagar [prov] (openai desconecta ChatGPT)",
    "/exit": "encerra o TuxAssist (aliases: sair, quit, /sair)",
}

CATEGORIAS_SEGURANCA = []
for _nome in [
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
    "HARM_CATEGORY_CIVIC_INTEGRITY",
]:
    if hasattr(types.HarmCategory, _nome):
        CATEGORIAS_SEGURANCA.append(getattr(types.HarmCategory, _nome))

SAFETY_SETTINGS = [
    types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.BLOCK_NONE)
    for c in CATEGORIAS_SEGURANCA
] or None


class Sessao:
    """Guarda o estado da sessão do TuxAssist."""

    def __init__(self):
        self.inicio = time.time()
        self.turnos = 0
        self.tokens = 0
        self.permissao = "media"
        self.config = None
        self.esforco_raciocinio = "auto"  # AUTO ou esforço manual baixo/médio/alto
        self.ultimo_modelo_auto = ""
        self.ultimo_esforco_auto = ""
        self.ultimo_nivel_auto = ""
        self.ultimo_resultado = ""
        self.ferramentas = []
        self.modo_saida = "normal"
        self.modo_diagnostico_turno = False


_SEGREDOS = set()
_PADROES_CHAVE = re.compile(
    r"(AIza[0-9A-Za-z_\-]{30,}|gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_\-]{20,}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|"
    r"mfa\.[\w-]{80,}|[\w-]{24}\.[\w-]{6}\.[\w-]{25,})"
)


def registrar_segredo(valor):
    if valor and len(str(valor)) >= 8:
        _SEGREDOS.add(str(valor))


def redigir(texto):
    texto = str(texto)
    for s in sorted(_SEGREDOS, key=len, reverse=True):
        texto = texto.replace(s, "[REDACTED]")
    return redacao_modulo.redigir_conteudo(texto)


def pedido_de_diagnostico_visual(texto, arquivo_ativo=False):
    """Detecta pedidos de revisão/correção de código sem tratar conversa geral como auditoria."""
    normalizado = str(texto or "").lower()
    verbo = re.search(r"\b(analis\w*|diagn[oó]stic\w*|audit\w*|revis\w*|debug\w*|depur\w*|corrig\w*|corrij\w*|verific\w*|test\w*)\b", normalizado)
    alvo = re.search(r"\b(c[oó]dig\w*|arquivo\w*|script\w*|fun[cç][aã]o\w*|bug\w*|erro\w*|program\w*)\b", normalizado)
    return bool(verbo and (alvo or arquivo_ativo))


def mostrar_resposta_diagnostica(resposta):
    """Exibe cartões coloridos; se o modelo não seguiu o formato, conserva resposta Markdown."""
    if not diagnostico_visual.renderizar_resposta(console, resposta):
        console.print(Markdown(str(resposta or ""), style=LARANJA, code_theme="monokai"))


def contem_chave(texto):
    if _PADROES_CHAVE.search(texto):
        return True
    return any(s in texto for s in _SEGREDOS)


def _gravar_json_privado(caminho, dados):
    tmp = f"{caminho}.tmp.{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, caminho)
    try:
        os.chmod(caminho, 0o600)
    except OSError:
        pass


def carregar_config():
    config = {}
    for caminho in (CONFIG_FILE, CONFIG_LEGADO):
        if os.path.exists(caminho):
            try:
                with open(caminho, "r", encoding="utf-8") as f:
                    config = json.load(f)
                break
            except Exception:
                config = {}

    legadas = {
        k[:-4]: v for k, v in config.items()
        if k.endswith("_key") and k[:-4] in PROVEDORES and isinstance(v, str) and v
    }
    if legadas and cofre.disponivel():
        try:
            for prov, chave in legadas.items():
                cofre.salvar(prov, chave)
            config = {k: v for k, v in config.items() if not k.endswith("_key")}
            _gravar_json_privado(CONFIG_FILE, config)
        except Exception:
            pass
    config = {k: v for k, v in config.items() if not k.endswith("_key")}

    chaves, estado = cofre.carregar_todas()
    config["_cofre"] = estado
    config["_origem"] = {}
    for prov in PROVEDORES:
        if chaves.get(prov):
            config[f"{prov}_key"] = chaves[prov]
            config["_origem"][prov] = "cofre"

    for prov in PROVEDORES:
        env_key = os.environ.get(f"{prov.upper()}_API_KEY")
        if env_key and not config.get(f"{prov}_key"):
            config[f"{prov}_key"] = env_key
            config["_origem"][prov] = "env"

    for prov in PROVEDORES:
        registrar_segredo(config.get(f"{prov}_key"))
    registrar_segredo(cofre.master_texto())
    return config


def salvar_config(config):
    limpo = {k: v for k, v in config.items() if not k.endswith("_key") and not k.startswith("_")}
    _gravar_json_privado(CONFIG_FILE, limpo)


def ler_chave(rotulo, obrigatoria=True):
    while True:
        try:
            valor = getpass.getpass(f"{C_AZUL}>{C_RESET} {rotulo}: ")
        except (EOFError, KeyboardInterrupt):
            raise
        valor = valor.strip()
        if valor or not obrigatoria:
            return valor
        print(f"  {C_CINZA}⎿  A chave não pode ficar vazia.{C_RESET}")


def guardar_chave(config, provedor, chave):
    config[f"{provedor}_key"] = chave
    registrar_segredo(chave)
    try:
        cofre.salvar(provedor, chave)
        config.setdefault("_origem", {})[provedor] = "cofre"
        return True
    except cofre.CofreErro as e:
        print(f"  {C_AMBAR}⚠{C_RESET} {e}")
        if not cofre.disponivel():
            print(f"  {C_CINZA}⎿  Instale com: pkg install python-cryptography  (a chave vale só nesta sessão){C_RESET}")
        return False


def banner(provedor=None, modelo=None, session_home=None):
    larga = console.width >= 70

    dicas = Table.grid(padding=(0, 0))
    dicas.add_column()
    dicas.add_row(f"[bold {LARANJA}]Dicas para começar[/]")
    dicas.add_row("1. Escreva em linguagem natural — eu rodo os comandos")
    dicas.add_row("2. [bold]/help[/] lista os comandos · [bold]Tab[/] autocompleta")
    dicas.add_row("3. [bold]![/]comando executa direto no shell")
    dicas.add_row("4. [bold]/permissao[/] define total, média ou restrita")
    dicas.add_row("5. [bold]/esforco auto[/] escolhe esforço e modelo por pedido")
    dicas.add_row("")
    dicas.add_row(f"[{CINZA}]Ctrl+C interrompe · sair encerra[/]")

    info = Table.grid(padding=(0, 0))
    info.add_column()
    if provedor and modelo:
        nome_motor = "CODEX" if provedor == "openai" else provedor.upper()
        info.add_row(f"[{CINZA}]modelo:[/] {escape(nome_motor)} · {escape(modelo)}")
    info.add_row(f"[{CINZA}]cwd:[/]    {escape(os.getcwd())}")
    if session_home:
        info.add_row(f"[{CINZA}]sessão:[/] {escape(session_home)}")

    esquerda = Table.grid(padding=(0, 0))
    esquerda.add_column()
    esquerda.add_row("[bold]Bem-vindo ao TuxAssist![/]")
    esquerda.add_row("")
    if larga:
        esquerda.add_row(f"[{LARANJA}]{escape(TUX)}[/]")
        esquerda.add_row("")
    esquerda.add_row(info)

    grade = Table.grid(padding=(0, 3))
    if larga:
        grade.add_column()
        grade.add_column()
        grade.add_row(esquerda, dicas)
    else:
        grade.add_column()
        grade.add_row(esquerda)
        grade.add_row("")
        grade.add_row(dicas)

    console.print(Panel(
        grade,
        title=f"[{LARANJA}]✻ TuxAssist v{VERSAO}[/]",
        title_align="left",
        border_style=LARANJA,
        box=box.ROUNDED,
        padding=(1, 2),
    ))
    console.print()


def _conectar_codex():
    def abrir_url(url):
        comando = shutil.which("termux-open-url")
        if not comando:
            return False
        try:
            subprocess.Popen([comando, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            return False

    return codex_engine.ENGINE.conectar(abrir_url)


def _modelo_padrao(provedor):
    """Modelo inicial usado ao retomar automaticamente uma chave salva."""
    return {
        "gemini": "gemini-3.8-flash",
        "groq": "llama-3.3-70b-versatile",
    }.get(provedor, "")


def _modelo_compativel_com_provedor(provedor, modelo):
    modelo = (modelo or "").strip().lower()
    if not modelo:
        return False
    if provedor == "gemini":
        return not modelo.startswith(("gpt-", "openai/", "llama", "mixtral", "gemma"))
    if provedor == "groq":
        return not modelo.startswith(("gemini-", "gpt-6", "gpt-5", "claude-"))
    return True


def setup_ia(config, mudar_agora=False):
    global MODELOS_OPENAI_DISPONIVEIS
    os.system("clear")
    banner()

    p_salvo = config.get("provedor_atual")
    m_salvo = config.get("modelo_atual")

    estado = config.get("_cofre")
    if estado in ("sem_master", "corrompido"):
        print(f"{C_AMBAR}⚠{C_RESET} Não consegui descriptografar o cofre de chaves "
              f"({'chave mestra ausente' if estado == 'sem_master' else 'arquivo ilegível'}). "
              f"Informe a chave novamente; o arquivo antigo será preservado com sufixo .invalido.")
    elif estado == "sem_cripto":
        print(f"{C_AMBAR}⚠{C_RESET} Biblioteca 'cryptography' ausente: as chaves não podem ser salvas. "
              f"Instale com: pkg install python-cryptography")

    print(f"\n{C_LARANJA}●{C_RESET} {C_BOLD}Escolha o motor de Inteligência Artificial{C_RESET}")
    print(f"  {C_CINZA}1){C_RESET} Gemini (Google)")
    print(f"  {C_CINZA}2){C_RESET} Groq (Llama, Mixtral - Ultra rápido)")
    print(f"  {C_CINZA}3){C_RESET} Codex (login da conta ChatGPT; cota Free incluída)")

    provedor = ""
    while True:
        op = input(f"\n{C_LARANJA}>{C_RESET} Opção (1 a 3): ")
        if op == '1': provedor = "gemini"; break
        if op == '2': provedor = "groq"; break
        if op == '3': provedor = "openai"; break

    if provedor == "openai":
        try:
            conta, MODELOS_OPENAI_DISPONIVEIS = _conectar_codex()
            api_key = "codex_app_server"
        except codex_engine.CodexEngineError as erro:
            console.print(f"\n[{VERMELHO}]Não foi possível conectar ao Codex: {escape(str(erro))}[/]")
            input(f"{C_CINZA}Pressione ENTER para voltar ao menu de provedores...{C_RESET}")
            return setup_ia(config, mudar_agora=True)
        print(f"{C_VERDE}✔{C_RESET} Codex conectado à conta ChatGPT ({conta.get('planType') or 'plano ativo'}).")
        print(f"  {C_CINZA}O uso respeita a cota do seu plano; nenhuma API key é necessária.{C_RESET}")
        slugs_codex = {item["slug"] for item in MODELOS_OPENAI_DISPONIVEIS}
        if not mudar_agora and p_salvo == "openai" and m_salvo in slugs_codex:
            print(f"{C_VERDE}✔{C_RESET} Usando o modelo Codex salvo ({m_salvo}).")
            return "openai", api_key, m_salvo
    else:
        chave_salva = config.get(f"{provedor}_key", "")
        origem = (config.get("_origem") or {}).get(provedor)
        if chave_salva and not mudar_agora:
            api_key = chave_salva
            print(f"{C_VERDE}✔{C_RESET} Chave {provedor.capitalize()} salva reutilizada ({cofre.mascarar(chave_salva)}).")
        elif chave_salva:
            print(f"\n{C_VERDE}✔{C_RESET} Chave {provedor.capitalize()} já salva ({cofre.mascarar(chave_salva)}).")
            nova = ler_chave("ENTER para usar a mesma, ou cole uma nova (não aparece na tela)", obrigatoria=False)
            api_key = nova if nova else chave_salva
        else:
            print()
            api_key = ler_chave(f"Cole sua API Key da {provedor.capitalize()} (não aparece na tela)")

        if api_key != chave_salva or origem != "cofre":
            if guardar_chave(config, provedor, api_key):
                print(f"{C_VERDE}✔{C_RESET} Chave {provedor.capitalize()} salva com criptografia ({cofre.mascarar(api_key)})")
        registrar_segredo(api_key)

    if (not mudar_agora and provedor == p_salvo and
            _modelo_compativel_com_provedor(provedor, m_salvo) and
            (provedor != "openai" or m_salvo in {item["slug"] for item in MODELOS_OPENAI_DISPONIVEIS})):
        modelo = m_salvo
        config["provedor_atual"] = provedor
        config["modelo_atual"] = modelo
        salvar_config(config)
        return provedor, api_key, modelo

    print(f"\n{C_LARANJA}●{C_RESET} {C_BOLD}Escolha o modelo da {provedor.capitalize()}{C_RESET}")
    modelo = ""

    if provedor == "gemini":
        print(f"  {C_CINZA}1){C_RESET} gemini-3.8-flash (Recomendado)")
        print(f"  {C_CINZA}2){C_RESET} gemini-3.5-flash-lite (Econômico)")
        print(f"  {C_CINZA}3){C_RESET} gemini-3.6-flash")
        print(f"  {C_CINZA}4){C_RESET} gemini-4-argon")
        print(f"  {C_CINZA}5){C_RESET} Digitar outro nome")
        op = input(f"{C_LARANJA}>{C_RESET} Opção: ")
        if op == '1': modelo = "gemini-3.8-flash"
        elif op == '2': modelo = "gemini-3.5-flash-lite"
        elif op == '3': modelo = "gemini-3.6-flash"
        elif op == '4': modelo = "gemini-4-argon"
        else: modelo = input(f"{C_LARANJA}>{C_RESET} Nome do modelo: ").strip()

    elif provedor == "groq":
        print(f"  {C_CINZA}1){C_RESET} llama-3.3-70b-versatile (Recomendado)")
        print(f"  {C_CINZA}2){C_RESET} llama3-8b-8192")
        print(f"  {C_CINZA}3){C_RESET} mixtral-8x7b-32768")
        print(f"  {C_CINZA}4){C_RESET} gemma2-9b-it")
        print(f"  {C_CINZA}5){C_RESET} openai/gpt-oss-120b")
        print(f"  {C_CINZA}6){C_RESET} Digitar outro nome")
        op = input(f"{C_LARANJA}>{C_RESET} Opção: ")
        if op == '1': modelo = "llama-3.3-70b-versatile"
        elif op == '2': modelo = "llama3-8b-8192"
        elif op == '3': modelo = "mixtral-8x7b-32768"
        elif op == '4': modelo = "gemma2-9b-it"
        elif op == '5': modelo = "openai/gpt-oss-120b"
        else: modelo = input(f"{C_LARANJA}>{C_RESET} Nome do modelo: ").strip()

    elif provedor == "openai":
        print(f"  {C_CINZA}Modelos Codex disponíveis na sua conta:{C_RESET}")
        for indice, item in enumerate(MODELOS_OPENAI_DISPONIVEIS[:30], 1):
            recomendacao = " (padrão)" if indice == 1 else ""
            print(f"  {C_CINZA}{indice}){C_RESET} {item['display_name']} [{item['slug']}]{recomendacao}")
        if not MODELOS_OPENAI_DISPONIVEIS:
            raise RuntimeError("A conta ChatGPT não retornou modelos disponíveis.")
        op = input(f"{C_LARANJA}>{C_RESET} Modelo (1 a {min(len(MODELOS_OPENAI_DISPONIVEIS), 30)}): ").strip()
        try:
            indice = int(op) - 1
            modelo = MODELOS_OPENAI_DISPONIVEIS[indice]["slug"] if 0 <= indice < min(len(MODELOS_OPENAI_DISPONIVEIS), 30) else ""
        except ValueError:
            modelo = next((item["slug"] for item in MODELOS_OPENAI_DISPONIVEIS if op == item["slug"]), "")
        if not modelo:
            modelo = MODELOS_OPENAI_DISPONIVEIS[0]["slug"]
            print(f"Modelo inválido; usando {modelo}.")

    if provedor != "openai":
        config[f"{provedor}_key"] = api_key
    config["provedor_atual"] = provedor
    config["modelo_atual"] = modelo
    salvar_config(config)

    return provedor, api_key, modelo


def url_api(provedor):
    return ("https://api.groq.com/openai/v1/chat/completions"
            if provedor == "groq"
            else "https://api.openai.com/v1/chat/completions")


def _extrair_tempo_espera_429(erro_str, response_headers=None):
    """Extrai o tempo recomendado de espera em segundos para erros de Rate Limit (HTTP 429)."""
    if response_headers:
        retry_header = response_headers.get("Retry-After") or response_headers.get("retry-after")
        if retry_header:
            retry_header = str(retry_header).strip()
            if retry_header.isdigit():
                return float(retry_header)
            try:
                from datetime import datetime, timezone
                from email.utils import parsedate_to_datetime
                data_retry = parsedate_to_datetime(retry_header)
                if data_retry.tzinfo is None:
                    data_retry = data_retry.replace(tzinfo=timezone.utc)
                espera = (data_retry - datetime.now(timezone.utc)).total_seconds()
                if espera > 0:
                    return espera
            except (TypeError, ValueError, OverflowError):
                pass

    m = re.search(r"try again in (\d+(?:\.\d+)?)s", erro_str, re.IGNORECASE)
    if m:
        return float(m.group(1))

    m2 = re.search(r"retry after (\d+(?:\.\d+)?)", erro_str, re.IGNORECASE)
    if m2:
        return float(m2.group(1))

    m3 = re.search(r"in (\d+)m(\d+(?:\.\d+)?)s", erro_str, re.IGNORECASE)
    if m3:
        return float(m3.group(1)) * 60 + float(m3.group(2))

    return None


def classificar_complexidade(texto):
    """Classifica o pedido localmente, sem gastar outra chamada de modelo."""
    texto = (texto or "").strip().lower()
    normalizado = unicodedata.normalize("NFKD", texto)
    normalizado = "".join(c for c in normalizado if not unicodedata.combining(c))

    marcadores_altos = (
        "implemen", "corrig", "consert", "depur", "debug", "refator", "codigo",
        "program", "script", "bug", "erro", "analis", "analise o projeto", "analise inteiro",
        "causa raiz", "arquitetura", "auditoria", "vulnerabilidade", "seguranca",
        "migracao", "otimiz", "multi-etapa", "passo a passo", "plano completo",
        "crie um aplicativo", "aplicacao", "aplicativo",
    )
    marcadores_medios = (
        "explique", "compare", "resuma", "pesquise", "investigue", "como funciona",
        "vantagens", "desvantagens", "detalhadamente",
    )
    score_alto = sum(1 for termo in marcadores_altos if termo in normalizado)
    score_medio = sum(1 for termo in marcadores_medios if termo in normalizado)
    if score_alto or len(texto) >= 700 or (len(texto) >= 350 and texto.count("\n") >= 3):
        return "alto"
    if score_medio or len(texto) >= 220 or texto.count("?") >= 2 or texto.count(";") >= 2:
        return "medio"
    return "baixo"


def perfil_auto(provedor, texto):
    """Escolhe modelo e esforço adequados dentro do provedor já configurado."""
    nivel = classificar_complexidade(texto)
    if provedor == "gemini":
        if nivel == "alto":
            return nivel, "gemini-3.8-flash", "high"
        return nivel, "gemini-3.5-flash-lite", "minimal" if nivel == "baixo" else "medium"
    if provedor == "groq":
        if nivel == "alto":
            return nivel, "openai/gpt-oss-120b", "high"
        return nivel, "openai/gpt-oss-20b", "low" if nivel == "baixo" else "medium"
    modelos = [item.get("slug", "") for item in MODELOS_OPENAI_DISPONIVEIS]
    preferencias = {
        "alto": ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-sol", "gpt-6.1-terra"),
        "medio": ("gpt-6.1-terra", "gpt-6.1-flash", "gpt-6-luna"),
        "baixo": ("gpt-6-luna", "gpt-6.1-flash", "gpt-6.1-terra"),
    }[nivel]
    modelo = next((item for item in preferencias if item in modelos), modelos[0] if modelos else {
        "alto": "gpt-6.2-sol", "medio": "gpt-6.1-terra", "baixo": "gpt-6-luna"
    }[nivel])
    esforco = {"alto": "high", "medio": "medium", "baixo": "low"}[nivel]
    escolhido = next((item for item in MODELOS_OPENAI_DISPONIVEIS if item.get("slug") == modelo), {})
    suportados = escolhido.get("efforts") or []
    if suportados and esforco not in suportados:
        ordem = {
            "alto": ("xhigh", "high", "medium", "low", "minimal", "none"),
            "medio": ("medium", "low", "high", "minimal", "none", "xhigh"),
            "baixo": ("low", "minimal", "none", "medium", "high", "xhigh"),
        }[nivel]
        esforco = next((opcao for opcao in ordem if opcao in suportados), suportados[0])
    return nivel, modelo, esforco


def _converter_historico_responses(mensagens):
    """Converte o histórico Chat Completions para os itens de entrada da Responses API."""
    instrucoes = []
    entrada = []
    for mensagem in mensagens:
        papel = mensagem.get("role")
        conteudo = mensagem.get("content")
        if papel in ("system", "developer"):
            if conteudo:
                instrucoes.append(str(conteudo))
            continue
        if papel == "tool":
            entrada.append({
                "type": "function_call_output",
                "call_id": mensagem.get("tool_call_id", ""),
                "output": str(conteudo or ""),
            })
            continue
        if papel in ("user", "assistant") and conteudo:
            entrada.append({"role": papel, "content": conteudo})
        if papel == "assistant":
            for chamada in mensagem.get("tool_calls") or []:
                funcao = chamada.get("function") or {}
                entrada.append({
                    "type": "function_call",
                    "call_id": chamada.get("id", ""),
                    "name": funcao.get("name", ""),
                    "arguments": funcao.get("arguments", "{}"),
                })
    return "\n\n".join(instrucoes), entrada


def _tools_responses(tools):
    declaracoes = []
    for ferramenta in tools or []:
        funcao = ferramenta.get("function") or {}
        declaracoes.append({
            "type": "function",
            "name": funcao.get("name", ""),
            "description": funcao.get("description", ""),
            "parameters": funcao.get("parameters", {"type": "object", "properties": {}}),
            "strict": False,
        })
    return declaracoes


async def chamar_openai_responses_stream(api_key, modelo, mensagens, tools=None,
                                         ao_pedaco=None, esforco="low"):
    """Usa Responses API para modelos OpenAI com raciocínio e chamadas de ferramentas."""
    if api_key.startswith("chatgpt_oauth:"):
        api_key = chatgpt_auth.obter_access_token()
        registrar_segredo(api_key)
    instrucoes, entrada = _converter_historico_responses(mensagens)
    limites_saida = {"low": 2048, "medium": 4096, "high": 12288}
    payload = {
        "model": modelo,
        "instructions": instrucoes,
        "input": entrada,
        "stream": True,
        "store": False,
        "max_output_tokens": limites_saida.get(esforco, 4096),
        "reasoning": {"effort": esforco},
    }
    ferramentas = _tools_responses(tools)
    if ferramentas:
        payload["tools"] = ferramentas
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": f"TuxAssist/{VERSAO}",
    }
    max_tentativas = 4
    for tentativa in range(1, max_tentativas + 1):
        requisicao = urllib.request.Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
        )
        texto = ""
        chamadas = {}
        try:
            with urllib.request.urlopen(requisicao, timeout=120) as resposta:
                for raw in resposta:
                    linha = raw.decode("utf-8", errors="replace").strip()
                    if not linha.startswith("data:"):
                        continue
                    dados = linha[5:].strip()
                    if dados == "[DONE]":
                        break
                    try:
                        evento = json.loads(dados)
                    except json.JSONDecodeError:
                        continue
                    tipo = evento.get("type", "")
                    if tipo == "response.output_text.delta":
                        pedaco = evento.get("delta", "")
                        if pedaco:
                            texto += pedaco
                            if ao_pedaco:
                                ao_pedaco(pedaco)
                    elif tipo in ("response.output_item.added", "response.output_item.done"):
                        item = evento.get("item") or {}
                        if item.get("type") == "function_call":
                            call_id = item.get("call_id") or item.get("id")
                            chamadas[call_id] = {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": item.get("name", ""),
                                    "arguments": item.get("arguments", "{}"),
                                },
                            }
                    elif tipo == "response.function_call_arguments.done":
                        item_id = evento.get("item_id")
                        for chamada in chamadas.values():
                            if chamada.get("id") == evento.get("call_id") or chamada.get("id") == item_id:
                                chamada["function"]["arguments"] = evento.get("arguments", "{}")
                    elif tipo in ("response.failed", "error"):
                        erro = evento.get("response", {}).get("error") or evento.get("error") or evento
                        raise RuntimeError(f"OpenAI Responses API: {erro}")
                    elif tipo == "response.completed":
                        resposta_final = evento.get("response") or {}
                        for item in resposta_final.get("output") or []:
                            if item.get("type") == "function_call":
                                call_id = item.get("call_id") or item.get("id")
                                chamadas[call_id] = {
                                    "id": call_id,
                                    "type": "function",
                                    "function": {
                                        "name": item.get("name", ""),
                                        "arguments": item.get("arguments", "{}"),
                                    },
                                }
            return texto, list(chamadas.values())
        except urllib.error.HTTPError as erro:
            corpo = erro.read().decode("utf-8", errors="replace")
            if erro.code == 429 and tentativa < max_tentativas:
                espera = _extrair_tempo_espera_429(corpo, erro.headers)
                espera = max(espera + 0.5, 1.0) if espera is not None else 2.0 * tentativa
                console.print(f"[{AMBAR}]⚠ Limite OpenAI; nova tentativa em {espera:.1f}s ({tentativa + 1}/{max_tentativas})[/]")
                await asyncio.sleep(espera)
                continue
            raise RuntimeError(f"Erro HTTP OpenAI Responses {erro.code}: {corpo}") from erro
    return "", []


async def chamar_api_stream_com_retry(provedor, api_key, modelo, mensagens, tools=None, ao_pedaco=None, esforco="medio"):
    """Chama a API OpenAI-compatível (Groq/OpenAI) com streaming real, retry inteligente para HTTP 429 e backoff exponencial."""
    max_tentativas = 5
    delay_base = 3.0

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": f"TuxAssist/{VERSAO}"
    }

    payload = {
        "model": modelo,
        "messages": mensagens,
        "stream": True
    }

    # Aplica reasoning_effort apenas a modelos raciocinadores compatíveis da OpenAI (ex: o1, o3)
    if provedor == "openai" and any(r in modelo.lower() for r in ["o1", "o3"]):
        mapeamento_esforco = {"baixo": "low", "medio": "medium", "alto": "high"}
        payload["reasoning_effort"] = mapeamento_esforco.get(esforco, "medium")

    if provedor == "groq" and modelo in (
        "openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"
    ):
        payload["reasoning_effort"] = esforco if esforco in ("low", "medium", "high") else "low"
        payload["reasoning_format"] = "hidden"
        payload["max_completion_tokens"] = {
            "low": 2048, "medium": 4096, "high": 12288
        }.get(esforco, 4096)

    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    for tentativa in range(1, max_tentativas + 1):
        try:
            req = urllib.request.Request(
                url_api(provedor),
                data=json.dumps(payload).encode('utf-8'),
                headers=headers
            )

            texto = ""
            tool_calls = {}

            with urllib.request.urlopen(req, timeout=120) as response:
                for raw in response:
                    linha = raw.decode('utf-8', errors='replace').strip()
                    if not linha.startswith("data:"):
                        continue
                    dados = linha[5:].strip()
                    if dados == "[DONE]":
                        break
                    try:
                        chunk = json.loads(dados)
                    except json.JSONDecodeError:
                        continue

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue

                    delta = choices[0].get("delta") or {}
                    pedaco = delta.get("content")
                    if pedaco:
                        texto += pedaco
                        if ao_pedaco:
                            ao_pedaco(pedaco)

                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = tool_calls.setdefault(idx, {
                            "id": "", "type": "function",
                            "function": {"name": "", "arguments": ""}
                        })
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]

            return texto, [tool_calls[k] for k in sorted(tool_calls)]

        except urllib.error.HTTPError as he:
            corpo = he.read().decode('utf-8', errors='replace')
            if he.code == 429:
                tempo = _extrair_tempo_espera_429(corpo, he.headers)
                if tempo is None:
                    tempo = delay_base * (2 ** (tentativa - 1)) + random.uniform(0.5, 1.5)
                else:
                    tempo = max(tempo + 0.5, 1.0)

                if tentativa < max_tentativas:
                    console.print(
                        f"[{AMBAR}]⚠ Limite de requisições (Rate Limit - HTTP 429) atingido. "
                        f"Aguardando {tempo:.1f}s antes da tentativa {tentativa + 1}/{max_tentativas}...[/]"
                    )
                    await asyncio.sleep(tempo)
                    continue
                else:
                    raise Exception(f"Rate Limit persistente (HTTP 429) após {max_tentativas} tentativas. Detalhes: {corpo}")
            else:
                raise Exception(f"Erro HTTP {he.code}: {corpo}")

        except Exception as ex:
            if tentativa < max_tentativas and "429" in str(ex):
                tempo = delay_base * (2 ** (tentativa - 1))
                console.print(f"[{AMBAR}]⚠ Conexão instável ou limite atingido. Aguardando {tempo:.1f}s...[/]")
                await asyncio.sleep(tempo)
                continue
            raise ex


# ── Gerenciador de Input (prompt_toolkit + fallback) ───────────────────────────
def criar_sessao_prompt():
    """Cria uma sessão do prompt_toolkit com autocompletar e histórico em arquivo."""
    if not PROMPT_TOOLKIT_DISPONIVEL:
        return None

    pasta_hist = os.path.join(os.path.expanduser("~"), ".tuxassist")
    os.makedirs(pasta_hist, mode=0o700, exist_ok=True)
    arquivo_hist = os.path.join(pasta_hist, "historico_prompt.txt")

    # O histórico do prompt pode conter texto digitado pelo usuário; mantenha-o
    # privado mesmo quando o umask do terminal for permissivo.
    try:
        os.close(os.open(arquivo_hist, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
        os.chmod(arquivo_hist, 0o600)
    except OSError:
        pass

    try:
        historico = FileHistory(arquivo_hist)
    except Exception:
        historico = InMemoryHistory()

    opcoes_completer = list(COMANDOS.keys()) + ["/model", "/modelo", "/limpar", "/sair", "sair", "exit"]
    autocompletar = WordCompleter(opcoes_completer, ignore_case=True, sentence=True)

    estilo = Style.from_dict({
        'prompt': '#55c7f2 bold',
        'bottom-toolbar': '#909090 bg:#181818',
    })

    return PromptSession(
        history=historico,
        completer=autocompletar,
        style=estilo,
        enable_history_search=True
    )


async def pedir_entrada(sessao_prompt=None, sessao_obj=None, provedor="", modelo=""):
    """Solicita a entrada do usuário com quebra de linha automática e histórico robusto."""
    nivel_permissao = sessao_obj.permissao if sessao_obj else "media"
    permissao_str = {"total": "TOTAL", "media": "MÉDIA", "restrita": "RESTRITA"}.get(
        nivel_permissao, "RESTRITA"
    )
    esforco_str = sessao_obj.esforco_raciocinio.upper() if sessao_obj else "AUTO"

    if PROMPT_TOOLKIT_DISPONIVEL and sessao_prompt:
        try:
            toolbar_html = (
                f" <b>TuxAssist v{VERSAO}</b> | "
                f"Permissão: <b>{permissao_str}</b> | "
                f"Raciocínio: <b>{esforco_str}</b> | "
                f"Engine: <b>{provedor.upper()}</b> ({modelo}) | "
                f"CWD: <b>{os.getcwd()}</b> | "
                f"Digite <b>/help</b> para ajuda"
            )

            # Desenha topo visual elegante
            largura = max(shutil.get_terminal_size((80, 20)).columns, 20)
            interno = largura - 2
            print(f"{C_CINZA}╭{'─' * interno}╮{C_RESET}")

            texto = await sessao_prompt.prompt_async(
                HTML('<b><style fg="#55C7F2">❯ </style></b>'),
                bottom_toolbar=HTML(toolbar_html),
                multiline=False,
            )
            print(f"{C_CINZA}╰{'─' * interno}╯{C_RESET}")
            return texto
        except (KeyboardInterrupt, EOFError):
            raise

    # Fallback standard caso prompt_toolkit não esteja instalado
    def _rl(seq):
        return f"\001{seq}\002" if readline else seq

    largura = max(shutil.get_terminal_size((80, 20)).columns, 20)
    interno = largura - 2
    print(f"{C_CINZA}╭{'─' * interno}╮{C_RESET}")
    print(f"{C_CINZA}│{' ' * interno}│{C_RESET}")
    print(f"{C_CINZA}╰{'─' * interno}╯{C_RESET}")

    status_texto = f"  Permissão: {permissao_str} · Raciocínio: {esforco_str} · {provedor.upper()} · /help"
    print(f"{C_CINZA}{status_texto[:largura]}{C_RESET}")
    if sys.stdout.isatty():
        print("\033[2A\r", end="")
    try:
        texto = input(f"{_rl(C_CINZA)}│{_rl(C_RESET)} {_rl(C_AZUL)}❯{_rl(C_RESET)} {_rl(C_AZUL)}")
    finally:
        print(C_RESET, end="")
        print()
        print()
        print()
    return texto


def msg_sistema(texto):
    console.print(f"[{CINZA}]  ⎿  {escape(str(texto))}[/]")


def msg_sucesso(texto):
    console.print(f"[{VERDE_OK}]✔[/] {escape(str(texto))}")


def msg_erro(texto):
    console.print(f"[bold {VERMELHO}]✖[/] [{VERMELHO}]{escape(str(texto))}[/]")


def mostrar_ferramenta(nome, args):
    if isinstance(args, str):
        try:
            args = json.loads(args) if args else {}
        except Exception:
            args = {"args": args}
    try:
        itens = list(dict(args or {}).items())
    except Exception:
        itens = [("args", args)]

    if len(itens) == 1:
        partes = str(itens[0][1])
    else:
        partes = ", ".join(f"{k}={repr(v)[:40]}" for k, v in itens)

    partes = redigir(partes.replace("\n", " "))[:120]
    label = TOOL_LABEL.get(nome, nome)
    console.print(f"[{LARANJA_SUAVE}]◆[/] [bold {BRANCO}]{escape(label)}[/][{CINZA}]({escape(partes)})[/]")


def mostrar_resultado(texto, max_linhas=4):
    bruto = (texto or "").strip()
    linhas = bruto.splitlines() or ["(sem saída)"]
    erro = bruto.startswith(("Erro", "Falha", "O usuário negou"))
    cor = VERMELHO if erro else CINZA
    linhas_exibidas = linhas if max_linhas is None else linhas[:max_linhas]
    for i, linha in enumerate(linhas_exibidas):
        prefixo = "  ⎿  " if i == 0 else "     "
        conteudo = prefixo + linha
        console.print(f"[{cor}]{escape(conteudo)}[/]", highlight=False)
    if max_linhas is not None and len(linhas) > max_linhas:
        console.print(f"[{CINZA}]     … +{len(linhas) - max_linhas} linhas (/ultimo mostra tudo)[/]")


def mostrar_erro(msg):
    msg_erro(redigir(msg))
    console.print()


class _TextoSpinner:
    def __init__(self, verbo=None):
        self.t0 = time.time()
        self.verbo = verbo or random.choice(VERBOS)
        self.chars = 0

    def __rich__(self):
        seg = int(time.time() - self.t0)
        extra = f"{seg}s"
        if self.chars:
            extra += f" · ↓ ~{self.chars // 4} tokens"
        return f"[{LARANJA}]{self.verbo}…[/] [{CINZA}]({extra} · ctrl+c para interromper)[/]"


class SpinnerPensando:
    def __init__(self, verbo=None):
        self._status = None
        self.ativo = False
        self.texto = _TextoSpinner(verbo)

    def contar(self, pedaco):
        self.texto.chars += len(pedaco or "")

    def definir(self, verbo=None):
        self.texto.verbo = verbo or random.choice(VERBOS)

    def iniciar(self):
        if self._status is None:
            self._status = console.status(self.texto, spinner=SPINNER_NOME, spinner_style=LARANJA)
        if not self.ativo:
            self._status.start()
            self.ativo = True

    def parar(self):
        if self._status is not None and self.ativo:
            self.ativo = False
            self._status.stop()

    def __enter__(self):
        self.iniciar()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.parar()
        return False

    @property
    def tempo(self):
        return time.time() - self.texto.t0


# Memória de curto prazo: últimas mensagens user/assistant enviadas a cada turno.
LIMITE_HISTORICO_MENSAGENS = 10

# Correções comuns de português informal, gírias e erros de digitação.
# A frase original NÃO é descartada: apenas acrescentamos uma dica para o modelo.
CORRECOES_NLU = {
    "itemdi": "entendi",
    "intendi": "entendi",
    "enti": "entendi",
    "oq": "o que",
    "oqe": "o que",
    "q": "que",
    "qm": "quem",
    "cosige": "consegue",
    "consige": "consegue",
    "cmo": "como",
    "qro": "quero",
    "qr": "quer",
    "vc": "você",
    "voce": "você",
    "vcs": "vocês",
    "n": "não",
    "nao": "não",
    "blz": "beleza",
    "obg": "obrigado",
    "vlw": "valeu",
    "msm": "mesmo",
    "td": "tudo",
    "tdo": "tudo",
    "pq": "por que",
    "pke": "porque",
    "slv": "salve",
    "dps": "depois",
    "pfv": "por favor",
    "è": "é",
}


def normalizar_texto_usuario(texto):
    """Acrescenta uma dica NLU ao texto original, sem apagar o que o usuário digitou."""
    original = str(texto or "")
    if not original.strip():
        return original
    tokens = []
    for token in re.findall(r"[A-Za-zÀ-ÿ]+", original):
        chave = token.lower()
        if chave in CORRECOES_NLU and CORRECOES_NLU[chave] != chave:
            tokens.append(CORRECOES_NLU[chave])

    # Frases curtas de "não entendi" pedem para reexplicar o último assunto.
    if re.search(r"(?i)\b(?:n(?:ao|ão)?|nao)\s+(?:itemdi|intendi|entendi|enti|eentendi)\b", original):
        tokens.append("reexplicar o último assunto da conversa de forma mais simples")

    if not tokens:
        return original
    dicas = list(dict.fromkeys(tokens))
    return original + "\n\n[Dica de linguagem (NLU): " + "; ".join(dicas) + ".]"


def historico_recente(mensagens, limite=LIMITE_HISTORICO_MENSAGENS):
    """Mantém o system prompt e só as últimas `limite` mensagens da conversa.

    Evita iniciar o corte com um resultado de ferramenta órfão (a API recusa
    mensagens 'tool' sem o assistant/tool_calls que as originou).
    """
    if not mensagens:
        return []
    sistema = [m for m in mensagens if isinstance(m, dict) and m.get("role") == "system"]
    resto = [m for m in mensagens if not (isinstance(m, dict) and m.get("role") == "system")]
    corte = resto[-max(1, limite):]
    inicio = next((i for i, m in enumerate(corte)
                   if isinstance(m, dict) and m.get("role") == "user"), None)
    if inicio is not None:
        corte = corte[inicio:]
    elif corte and isinstance(corte[0], dict) and corte[0].get("role") == "tool":
        corte = []
    return sistema + corte


INSTRUCOES = (
    "Você é o TuxAssist v2.8.0, um assistente de terminal com acesso às ferramentas do Termux no Android, "
    "respeitando as permissões e a pasta de trabalho selecionadas pelo usuário.\n"
    "Este é um ambiente local. Responda com clareza e objetividade.\n\n"
    "REGRAS DE OURO E FLUXO INTELIGENTE DE TRABALHO:\n"
    "1. VERIFICAÇÃO RIGOROSA DE CAMINHOS: Antes de afirmar que uma pasta está vazia ou que um arquivo não existe, "
    "   USE OBRIGATORIAMENTE 'listar_arquivos' ou 'procurar_arquivos'. NUNCA assuma ou invente estruturas de diretórios!\n"
    "2. ANÁLISE DE PROJETOS COMPLETA: Quando o usuário pedir para analisar um projeto ou pasta:\n"
    "   a) Verifique a existência do caminho e o diretório de trabalho (CWD).\n"
    "   b) Liste a estrutura de pastas e subpastas.\n"
    "   c) Leia os arquivos principais e dependências (ex: package.json, main.py, README).\n"
    "   d) Somente após verificar os dados reais dos arquivos apresente seu diagnóstico.\n"
    "3. DIAGNÓSTICO E AUTO-CORREÇÃO DE ERROS DE FERRAMENTA: Se uma ferramenta retornar erro (ex: 'caminho não existe'), "
    "   analise a causa real (caminho relativo vs absoluto), tente localizar com 'procurar_arquivos' e auto-corrija a operação.\n"
    "3a. ARQUIVOS COM SEGREDOS: O marcador [SEGREDO REDIGIDO] indica que somente o valor sensível foi ocultado intencionalmente. "
    "A estrutura e o restante do código foram preservados; analise sintaxe, lógica, imports e configuração normalmente. "
    "Nunca peça que o usuário revele o valor nem invente o conteúdo oculto. Se o marcador aparecer na resposta, examine o restante recebido.\n"
    "3b. DIAGNÓSTICO VISUAL DE CÓDIGO: Ao analisar código, apresente cada achado em um bloco próprio, usando exatamente um cabeçalho por item: "
    "🔴 ERRO CONFIRMADO — caminho/arquivo:linha; 🟡 PONTO DE ATENÇÃO — caminho/arquivo:linha; "
    "🔵 INFORMAÇÃO TÉCNICA — caminho/arquivo; 🔹 DEPENDÊNCIA EXTERNA — caminho/arquivo; "
    "⚪ INFORMAÇÃO INSUFICIENTE — motivo; 🟢 VERIFICADO — caminho/arquivo:linha. "
    "Em cada bloco inclua Tipo, Trecho, Explicação, Impacto e Solução sugerida/Recomendação. Use trecho literal curto. "
    "Só marque erro confirmado com evidência concreta; procure definições em módulos relacionados antes de declarar função/variável ausente. "
    "Se não puder verificar, marque informação insuficiente ou dependência externa. Só use verde depois de executar a verificação e dizer qual foi. Não altere arquivos por avisos sem autorização.\n"
    "4. EXECUÇÃO DIRETA: Para rodar comandos, compilar ou testar, NUNCA diga para o usuário digitar. USE 'executar_comando' diretamente.\n"
    "4a. RAÍZES E PROJETO: Diferencie SESSION_HOME (destino de navegação, sem acesso geral a arquivos), CWD (base de caminhos relativos), PROJECT_ROOT e ALLOWED_ROOTS (limites de acesso a arquivos). "
    "Ao analisar um projeto, informe o CWD, identifique a raiz pelo contexto/marcadores e liste arquivos relacionados em subpastas autorizadas. "
    "Use caminhos relativos ao CWD; `..` é permitido somente quando o destino está dentro de uma ALLOWED_ROOT. Se um caminho for bloqueado, examine a raiz autorizada e normalize/recalcule o caminho antes de tentar novamente; não repita o mesmo caminho bloqueado.\n"
    "5. NAVEGAÇÃO DE PASTAS: Quando o usuário pedir apenas para entrar, mudar ou acessar uma pasta, "
    "não liste arquivos, não execute Bash/Git e não faça análise. A troca de diretório é a ação completa; "
    "responda brevemente e aguarde o próximo pedido. Se o caminho não estiver claro, pergunte qual é.\n"
    "6. PERMISSÕES: Todas as ferramentas, inclusive Bash e ferramentas remotas, passam pela autorização local do cliente. "
    "Nunca afirme que uma ação foi executada se a ferramenta retornar que o usuário a negou.\n"
    "7. CONTINUIDADE E PLANEJAMENTO: Use o estado operacional e o histórico da conversa para resolver referências como 'esse arquivo', 'ali', 'continue' "
    "e mensagens curtas ou com erros de digitação (veja a regra 9). "
    "Para pedidos com várias etapas, identifique os passos, execute ferramentas na ordem necessária e confira os resultados antes de declarar conclusão. "
    "Após falha, use a mensagem completa, identifique a causa e faça uma tentativa corrigida; não repita o mesmo comando sem mudança.\n"
    "8. RACIOCÍNIO INTERNO OBJETIVO: Analise o problema internamente antes de agir. Não exiba rascunhos internos gigantes. "
    "   Apresente respostas finais estruturadas, diretas e limpas.\n"
    "9. COMPREENSÃO DE LINGUAGEM NATURAL (NLU) E TOLERÂNCIA A ERROS:\n"
    "   a) Entenda português informal, gírias, abreviações e erros de digitação. Exemplos: 'itemdi'/'intendi' = 'entendi', "
    "'oq' = 'o que', 'cosige'/'consige' = 'consegue', 'vc' = 'você', 'n'/'nao' = 'não', 'cmo' = 'como', 'q' = 'que', "
    "'blz' = 'beleza', 'obg' = 'obrigado', 'vlw' = 'valeu', 'msm' = 'mesmo', 'td' = 'tudo', 'pq' = 'por que', 'è' = 'é'. "
    "Quando aparecer uma linha '[Dica de linguagem (NLU): ...]', use-a como ajuda para interpretar, mas continue respondendo ao usuário normalmente.\n"
    "   b) Corrija mentalmente a grafia e interprete a INTENÇÃO pelo contexto. NUNCA responda com 'Desculpe, não entendi sua mensagem', "
    "'Poderia reformular?', 'Não compreendi' ou qualquer frase evasiva parecida; essas respostas são proibidas.\n"
    "   c) Mensagens curtas ou erradas como 'eu não itemdi', 'não entendi', 'n itemdi', 'fala de novo' significam: explique novamente "
    "o último assunto da conversa. Consulte as mensagens anteriores (o histórico é enviado junto com a pergunta) e reexplique de forma "
    "mais simples e direta, usando um exemplo curto quando ajudar. Não peça para o usuário repetir o que já escreveu.\n"
    "   d) Se, mesmo depois de usar o histórico, a intenção continuar ambígua, faça UMA pergunta objetiva com opções concretas "
    "extraídas do próprio contexto (por exemplo: 'Você quer que eu reexplique X ou que eu execute Y?'). "
    "Nunca diga apenas que não entendeu."
)


PERMISSOES = ("total", "media", "restrita")
ACOES = ("leitura", "rotina", "importante", "destrutiva")
COMANDOS_DESTRUTIVOS = {"rm", "rmdir", "unlink", "shred", "wipe", "truncate", "dd"}
OPERADORES_SHELL = set(";&|<>")


def _caminho_no_workspace(caminho, cwd=None, raizes_autorizadas=None):
    if any(caractere in str(caminho) for caractere in "$*?[]"):
        return False
    cwd = os.path.realpath(cwd or os.getcwd())
    caminho = os.path.expanduser(caminho)
    alvo = os.path.realpath(caminho if os.path.isabs(caminho) else os.path.join(cwd, caminho))
    if raizes_autorizadas is not None:
        raizes = raizes_autorizadas
    elif RAIZES_CAMINHO_AUTORIZADAS:
        raizes = RAIZES_CAMINHO_AUTORIZADAS
    elif eh_pasta_de_navegacao(cwd):
        raizes = []
    else:
        raizes = [cwd]
    for raiz in raizes:
        try:
            if os.path.commonpath((os.path.realpath(raiz), alvo)) == os.path.realpath(raiz):
                return True
        except ValueError:
            continue
    return False


def eh_pasta_de_navegacao(caminho):
    """Diretório que aceita navegação, sem convertê-lo em raiz de arquivos."""
    destino = os.path.realpath(os.path.expanduser(str(caminho)))
    if destino == SESSION_HOME_CAMINHO:
        return True
    try:
        return os.path.commonpath((TERMUX_HOME, destino)) == TERMUX_HOME
    except ValueError:
        return False


def pasta_pode_receber_autorizacao_temporaria(caminho, raizes=None):
    """Evita conceder leitura automática ao Home inteiro ou duplicar uma raiz já autorizada."""
    atual = os.path.realpath(os.path.expanduser(str(caminho)))
    if atual == TERMUX_HOME or not eh_pasta_de_navegacao(atual):
        return False
    for raiz in RAIZES_CAMINHO_AUTORIZADAS if raizes is None else raizes:
        try:
            if os.path.commonpath((os.path.realpath(raiz), atual)) == os.path.realpath(raiz):
                return False
        except ValueError:
            continue
    return True


def configurar_raizes_caminho(raizes):
    global RAIZES_CAMINHO_AUTORIZADAS
    RAIZES_CAMINHO_AUTORIZADAS = list(dict.fromkeys(
        caminho for caminho in (os.path.realpath(os.path.expanduser(r)) for r in raizes)
        if os.path.isdir(caminho) and caminho != TERMUX_HOME
    ))


def configurar_session_home(caminho):
    global SESSION_HOME_CAMINHO
    SESSION_HOME_CAMINHO = os.path.realpath(os.path.expanduser(caminho)) if caminho else ""


def resolver_destino_cd(caminho, cwd=None):
    """Resolve cd, tilde e $HOME sem expandir variáveis arbitrárias de shell."""
    valor = str(caminho or "").strip()
    if not valor or valor in ("$HOME", "${HOME}", "~"):
        return TERMUX_HOME
    if valor.startswith("$HOME/"):
        valor = os.path.join(TERMUX_HOME, valor[len("$HOME/"):])
    elif valor.startswith("${HOME}/"):
        valor = os.path.join(TERMUX_HOME, valor[len("${HOME}/"):])
    elif valor.startswith("~/"):
        valor = os.path.join(TERMUX_HOME, valor[2:])
    else:
        valor = os.path.expanduser(valor)
    base = os.path.realpath(cwd or os.getcwd())
    return os.path.realpath(valor if os.path.isabs(valor) else os.path.join(base, valor))


def _operadores_shell(comando):
    """Tokeniza operadores sem confundir separadores protegidos por aspas simples."""
    try:
        lexer = shlex.shlex(comando, posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        return [token for token in lexer if token and all(c in OPERADORES_SHELL for c in token)]
    except ValueError:
        return ["?erro_de_parse?"]


def classificar_comando_shell(comando, cwd=None):
    """Classifica comandos de shell; desconhecidos são tratados como importantes."""
    comando = str(comando or "").strip()
    if not comando:
        return "importante"
    try:
        args = shlex.split(comando, posix=True)
    except ValueError:
        return "importante"
    if not args:
        return "importante"

    # Expansões e encadeamentos podem esconder outras operações no mesmo comando.
    if _operadores_shell(comando) or "$((" in comando or "$(" in comando or "`" in comando or "\n" in comando:
        # Saída simples para arquivo: criar/editar arquivo dentro do workspace é rotina
        # em nível médio quando cria um arquivo; sobrescrever exige confirmação.
        if not any(token in comando for token in (";", "&&", "||", "|", "$(", "`")):
            try:
                tokens = list(shlex.shlex(comando, posix=True, punctuation_chars=";&|<>"))
                tokens = [t for t in tokens if t.strip()]
                if len(tokens) >= 4 and tokens[0] in ("echo", "printf") and tokens[-2] in (">", ">>"):
                    destino = tokens[-1]
                    if _caminho_no_workspace(destino, cwd):
                        base = cwd or os.getcwd()
                        existe = os.path.lexists(destino if os.path.isabs(destino) else os.path.join(base, destino))
                        if tokens[-2] == ">>" or not existe:
                            return "rotina"
                        return "importante"
            except (ValueError, OSError):
                pass
        return "importante"

    executavel = os.path.basename(args[0])
    if executavel == "cd" and len(args) <= 2:
        destino_cd = resolver_destino_cd(args[1] if len(args) == 2 else "", cwd)
        if eh_pasta_de_navegacao(destino_cd) or _caminho_no_workspace(destino_cd, cwd):
            return "rotina"
        return "importante"
    if executavel in COMANDOS_DESTRUTIVOS:
        return "destrutiva"
    if executavel == "find" and any(arg in ("-delete", "-exec", "-execdir", "-ok", "-okdir") for arg in args[1:]):
        return "destrutiva" if "-delete" in args[1:] else "importante"
    if executavel == "git":
        subcomando = None
        i = 1
        while i < len(args):
            arg = args[i]
            if arg in ("-C", "-c", "--git-dir", "--work-tree"):
                i += 2
                continue
            if not arg.startswith("-"):
                subcomando = arg
                break
            i += 1
        if subcomando in ("status", "log", "diff", "show", "branch", "remote", "rev-parse"):
            return "importante"
        if subcomando in ("clean", "reset", "restore", "checkout", "rm"):
            return "destrutiva"
        return "importante"
    if executavel == "find":
        return "importante"
    # Listagens nas raízes autorizadas são leitura; caminhos externos seguem exigindo confirmação.
    # Leitores de conteúdo, buscas, ambiente e ferramentas com caminhos podem expor
    # arquivos fora da pasta de trabalho, então exigem autorização explícita.
    if executavel == "ls":
        caminhos = [arg for arg in args[1:] if not arg.startswith("-")]
        if all(_caminho_no_workspace(caminho, cwd) for caminho in caminhos):
            return "leitura"
        return "importante"
    if executavel in {"pwd", "whoami", "date", "uname", "id"} and len(args) == 1:
        return "leitura"

    if executavel in ("mkdir", "touch"):
        caminhos = [arg for arg in args[1:] if not arg.startswith("-")]
        if caminhos and all(_caminho_no_workspace(c, cwd) for c in caminhos):
            return "rotina"
    if executavel == "cp":
        operandos = [arg for arg in args[1:] if not arg.startswith("-")]
        if (len(operandos) == 2 and "-r" not in args[1:] and "-R" not in args[1:]
                and _caminho_no_workspace(operandos[0], cwd)
                and _caminho_no_workspace(operandos[-1], cwd)
                and not os.path.lexists(operandos[-1] if os.path.isabs(operandos[-1]) else os.path.join(cwd or os.getcwd(), operandos[-1]))):
            return "rotina"
    if executavel == "sed" and any(arg == "-i" or arg.startswith("-i") for arg in args[1:]):
        # sed -i sobrescreve o arquivo existente; não deve ser rotina silenciosa.
        return "importante"
    if executavel == "tee":
        destinos = [arg for arg in args[1:] if not arg.startswith("-")]
        if destinos and all(_caminho_no_workspace(c, cwd) for c in destinos):
            if "-a" in args[1:] or not any(os.path.lexists(c if os.path.isabs(c) else os.path.join(cwd or os.getcwd(), c)) for c in destinos):
                return "rotina"
            return "importante"
    if executavel in ("mv", "chmod", "chown", "install", "npm", "npx", "pip", "pkg", "apt", "apt-get", "su", "sudo", "doas"):
        return "importante"
    return "importante"


def classificar_acao(nome, args):
    if nome in ("listar_arquivos", "ler_arquivo", "procurar_arquivos"):
        return "leitura"
    if nome == "definir_diretorio":
        return "importante" if args.get("adicionar_raiz") or args.get("definir_projeto") else "rotina"
    if nome == "executar_comando":
        return classificar_comando_shell(args.get("comando", ""))
    # A ferramenta remota e qualquer ferramenta não reconhecida podem ter efeitos laterais.
    return "importante"


def precisa_confirmacao(permissao, acao):
    if permissao == "total":
        return False
    if acao == "leitura":
        return False
    if permissao == "media" and acao == "rotina":
        return False
    return True


def configurar_permissao(sessao, config, nivel, permanente=False):
    if nivel not in PERMISSOES:
        raise ValueError("Use total, media ou restrita.")
    sessao.permissao = nivel
    if permanente:
        config["nivel_permissao"] = nivel
        salvar_config(config)
    return nivel


def selecionar_opcao_terminal(titulo, texto, opcoes, padrao=None):
    """Mostra opções navegáveis por setas; preserva entrada numérica em pipes/sem TTY."""
    if radiolist_dialog and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            return radiolist_dialog(
                title=titulo,
                text=texto,
                values=[(valor, rotulo) for valor, rotulo in opcoes],
                default=padrao,
                ok_text="Confirmar",
                cancel_text="Cancelar",
            ).run(in_thread=True)
        except (EOFError, KeyboardInterrupt):
            return None
        except Exception:
            # Há terminais em que o widget não consegue iniciar; mantém o fallback.
            pass

    for indice, (valor, rotulo) in enumerate(opcoes, 1):
        marcador = "❯" if valor == padrao else " "
        print(f"  {marcador} {indice}. {rotulo}")
    while True:
        resposta = input("> ").strip().lower()
        if not resposta and padrao is not None:
            return padrao
        if resposta.isdigit() and 1 <= int(resposta) <= len(opcoes):
            return opcoes[int(resposta) - 1][0]
        for valor, rotulo in opcoes:
            if resposta == str(valor).lower() or resposta == rotulo.lower():
                return valor


def pedir_permissao(nome, args, acao):
    if nome == "executar_comando":
        titulo = "Bash"
        detalhes = str(args.get("comando", ""))
    else:
        titulo = TOOL_LABEL.get(nome, nome)
        detalhes = json.dumps(args, ensure_ascii=False, sort_keys=True)
    console.print(f"\n[{AMBAR}]╭─ Autorizar {escape(titulo)} ({acao})[/]")
    console.print(f"[{AMBAR}]│[/] [{BRANCO}]{escape(detalhes[:500])}[/]")
    console.print(f"[{AMBAR}]╰─[/] Executar esta ação?")
    decisao = selecionar_opcao_terminal(
        "Autorizar ação",
        f"{titulo} ({acao})\n{detalhes[:500]}",
        [
            ("uma_vez", "Sim, apenas esta ação"),
            ("total_sessao", "Sim, usar PERMISSÃO TOTAL nesta sessão"),
            ("total_permanente", "Sim, usar PERMISSÃO TOTAL e salvar permanentemente"),
            ("nao", "Não"),
        ],
        padrao="uma_vez",
    )
    return decisao if decisao is not None else "nao"


def autorizar_acao(nome, args, acao, sessao):
    """Aplica a política também a ações locais fora da camada MCP."""
    nivel = sessao.permissao if sessao.permissao in PERMISSOES else "restrita"
    if not precisa_confirmacao(nivel, acao):
        return True
    decisao = pedir_permissao(nome, args, acao)
    if decisao == "total_sessao":
        configurar_permissao(sessao, sessao.config or {}, "total")
        return True
    if decisao == "total_permanente":
        configurar_permissao(sessao, sessao.config or {}, "total", permanente=True)
        return True
    return decisao == "uma_vez"


def texto_da_ferramenta(resultado):
    partes = [getattr(c, "text", "") for c in (getattr(resultado, "content", None) or [])]
    texto = "\n".join(p for p in partes if p)
    return texto if texto else "(sem saída)"


async def executar_ferramenta(session, nome, args, sessao, status=None, mostrar_saida=False):
    modo_saida = getattr(sessao, "modo_saida", "normal")
    if isinstance(args, str):
        try:
            args = json.loads(args) if args else {}
        except Exception as e:
            texto = f"Erro nos argumentos da ferramenta: {e}"
            msg_erro(f"Argumentos inválidos para {TOOL_LABEL.get(nome, nome)}: {redigir(str(e))} (use /ultimo para detalhes)")
            sessao.ultimo_resultado = texto
            return texto

    args = dict(args or {})
    if modo_saida in ("diagnostico", "depuracao"):
        mostrar_ferramenta(nome, args)
    tipo_acao = classificar_acao(nome, args)
    nivel = sessao.permissao if sessao.permissao in PERMISSOES else "restrita"
    if precisa_confirmacao(nivel, tipo_acao):
        if status:
            status.parar()
        autorizado = autorizar_acao(nome, args, tipo_acao, sessao)
        if status:
            status.iniciar()
        if not autorizado:
            texto = "O usuário negou a execução desta ação."
            msg_erro(texto)
            sessao.ultimo_resultado = texto
            return texto

    houve_erro = False
    try:
        comando_cd = None
        if nome == "executar_comando":
            try:
                partes_cd = shlex.split(str(args.get("comando", "")))
                if len(partes_cd) in (1, 2) and partes_cd[0] == "cd":
                    comando_cd = partes_cd[1] if len(partes_cd) == 2 else ""
            except ValueError:
                pass
        if comando_cd is not None:
            destino_cd = resolver_destino_cd(comando_cd)
            resultado = await session.call_tool("definir_diretorio", arguments={"pasta": destino_cd})
            texto = texto_da_ferramenta(resultado)
            houve_erro = bool(getattr(resultado, "isError", False))
            if not getattr(resultado, "isError", False) and not texto.startswith("Erro"):
                verificacao = await session.call_tool("executar_comando", arguments={"comando": "pwd"})
                pwd_real = texto_da_ferramenta(verificacao).strip()
                if (getattr(verificacao, "isError", False) or os.path.realpath(pwd_real) != destino_cd):
                    houve_erro = True
                    texto = f"Navegação não confirmada por pwd: {pwd_real}"
                else:
                    os.chdir(destino_cd)
                    if getattr(sessao, "contexto", None):
                        sessao.contexto.definir_cwd(destino_cd)
        else:
            resultado = await session.call_tool(nome, arguments=args)
            texto = texto_da_ferramenta(resultado)
            houve_erro = bool(getattr(resultado, "isError", False))
    except Exception as erro_mcp:
        houve_erro = True
        texto = f"Erro na ferramenta: {erro_mcp}"

    texto = redigir(texto)
    if nome == "ler_arquivo" and not texto.startswith(("Erro", "Leitura bloqueada", "O arquivo parece binário")):
        sessao.modo_diagnostico_turno = True
    comando = args.get("comando", "")
    falha = houve_erro or texto.lower().startswith(("erro", "falha", "o usuário negou", "leitura bloqueada", "o arquivo parece binário"))
    codigo_retorno = re.search(r"\[código de retorno:\s*(-?\d+)\]", texto, re.IGNORECASE)
    falha = falha or bool(codigo_retorno and int(codigo_retorno.group(1)) != 0)
    if mostrar_saida or modo_saida == "depuracao":
        if modo_saida == "depuracao":
            mostrar_ferramenta(nome, args)
        mostrar_resultado(texto, max_linhas=None)
    elif modo_saida == "diagnostico":
        mostrar_resultado(texto, max_linhas=None)
    elif falha:
        resumo = next((linha.strip() for linha in texto.splitlines() if linha.strip()), "A ferramenta retornou erro.")
        msg_erro(f"{TOOL_LABEL.get(nome, nome)} falhou: {resumo[:180]} (use /ultimo para detalhes)")
    sessao.ultimo_resultado = texto
    contexto = getattr(sessao, "contexto", None)
    if contexto:
        arquivo = ""
        if nome == "ler_arquivo" and not texto.startswith(("Erro", "Leitura bloqueada")):
            arquivo = os.path.realpath(os.path.join(os.getcwd(), str(args.get("arquivo", ""))))
        argumentos_resumo = ", ".join(f"{k}={v}" for k, v in args.items())
        estado_execucao = "falha" if houve_erro or texto.lower().startswith(("erro", "falha", "comando interrompido", "leitura bloqueada")) or "[código de retorno:" in texto.lower() else "concluída"
        contexto.registrar_operacao(nome, f"{estado_execucao}; {argumentos_resumo}", arquivo=arquivo)
        if nome == "listar_arquivos":
            contexto.registrar_pastas_listadas(texto)
        elif nome == "executar_comando" and argumentos_ls_direto(str(args.get("comando", ""))) is not None:
            contexto.registrar_listagem_local(os.getcwd())
    return texto


def mostrar_ajuda():
    tabela = Table.grid(padding=(0, 2))
    tabela.add_column()
    tabela.add_column()
    for cmd, desc in COMANDOS.items():
        tabela.add_row(f"[{LARANJA}]{cmd}[/]", f"[{CINZA}]{desc}[/]")
    tabela.add_row(f"[{LARANJA}]!comando[/]", f"[{CINZA}]executa direto no shell, sem passar pela IA[/]")

    console.print(Panel(tabela, title=f"[{LARANJA}]Comandos do TuxAssist[/]", title_align="left",
                        border_style=CINZA, box=box.ROUNDED, padding=(0, 1)))
    console.print(f"[{AZUL}]❯ você[/] [{CINZA}]·[/] [{LARANJA}]● IA[/] [{CINZA}]·[/] "
                  f"[{LARANJA_SUAVE}]◆ ferramenta[/] [{CINZA}]·[/] [{CINZA}]⎿ sistema[/] [{CINZA}]·[/] "
                  f"[{VERDE_OK}]✔ sucesso[/] [{CINZA}]·[/] [{VERMELHO}]✖ erro[/]\n")


def formatar_conversas(conversa, limite=None, limite_chars=600):
    """Formata o transcript da sessão para exibição no terminal."""
    mensagens = list(conversa or [])
    if limite is not None:
        mensagens = mensagens[-max(1, limite):]
    linhas = []
    for mensagem in mensagens:
        papel = mensagem.get("role") if isinstance(mensagem, dict) else "assistant"
        conteudo = str(mensagem.get("content") or "") if isinstance(mensagem, dict) else str(mensagem)
        turno = mensagem.get("turno") if isinstance(mensagem, dict) else None
        usuario = papel == "user"
        rotulo = "você" if usuario else "IA "
        cor = AZUL if usuario else LARANJA
        if len(conteudo) > limite_chars:
            conteudo = conteudo[:limite_chars].rstrip() + f" … (+{len(conteudo) - limite_chars} caracteres)"
        partes = conteudo.splitlines() or [""]
        for indice, parte in enumerate(partes):
            marcador = f"[{cor}]{rotulo}[/]" if indice == 0 else "    "
            sufixo = f" [{CINZA}]turno {turno}[/]" if indice == 0 and turno else ""
            linhas.append(marcador + sufixo + " [" + CINZA + "]│[/] " + escape(parte))
    return linhas


def mostrar_conversas(conversa, argumento=""):
    """Exibe o histórico de user/assistant da sessão, independente do provedor."""
    if not conversa:
        msg_sistema("Nenhuma conversa nesta sessão ainda.")
        console.print()
        return
    argumento = (argumento or "").strip()
    limite = None
    if argumento:
        if not argumento.isdigit() or int(argumento) <= 0:
            msg_erro("Uso: /conversas [número de mensagens] — ex: /conversas 10")
            console.print()
            return
        limite = int(argumento)
    linhas = formatar_conversas(conversa, limite=limite)
    titulo = f"Histórico da conversa · {len(conversa)} mensagens"
    if limite is not None:
        titulo += f" · últimas {min(limite, len(conversa))}"
    console.print(Panel("\n".join(linhas), title=titulo, title_align="left",
                        border_style=CINZA, box=box.ROUNDED, padding=(0, 1)))
    console.print(f"[{CINZA}]Dica: /conversas 10 mostra só as últimas 10 mensagens; /limpar zera o histórico.[/]\n")


def mostrar_status(sessao, provedor, modelo):
    dur = int(time.time() - sessao.inicio)
    m, s = divmod(dur, 60)
    permissao = sessao.permissao.upper()
    linhas = [
        f"[{CINZA}]provedor:[/]          {escape(provedor.upper())}",
        f"[{CINZA}]modelo:[/]            {escape(modelo)}",
        f"[{CINZA}]permissão:[/]         {permissao}",
        f"[{CINZA}]esforço raciocínio:[/] {sessao.esforco_raciocinio.upper()}",
        f"[{CINZA}]saída:[/]             {escape(getattr(sessao, 'modo_saida', 'normal').upper())}",
        f"[{CINZA}]perfil automático:[/]  {escape(sessao.ultimo_nivel_auto or 'aguardando pedido')}",
        f"[{CINZA}]último modelo AUTO:[/] {escape(sessao.ultimo_modelo_auto or '(nenhum)')}",
        f"[{CINZA}]cwd:[/]               {escape(os.getcwd())}",
        f"[{CINZA}]session home:[/]     {escape(getattr(sessao, 'contexto', None).estado.get('session_home', '(não definido)') if getattr(sessao, 'contexto', None) else '(não definido)')}",
        f"[{CINZA}]project root:[/]      {escape(getattr(sessao, 'contexto', None).estado.get('projeto', '(não detectado)') if getattr(sessao, 'contexto', None) else '(não detectado)')}",
        f"[{CINZA}]allowed roots:[/]     {escape(', '.join(RAIZES_CAMINHO_AUTORIZADAS) or '(nenhuma)')}",
        f"[{CINZA}]ferramentas MCP:[/]   {len(sessao.ferramentas)}",
        f"[{CINZA}]mensagens:[/]         {sessao.turnos}",
        f"[{CINZA}]tokens:[/]            ~{sessao.tokens} (estimativa)",
        f"[{CINZA}]tempo de sessão:[/]   {m}m{s:02d}s",
    ]
    console.print(Panel("\n".join(linhas), title=f"[{LARANJA}]Status do TuxAssist[/]", title_align="left",
                        border_style=CINZA, box=box.ROUNDED, padding=(0, 1)))
    console.print()


def mostrar_chaves(config, provedor_atual):
    diag = cofre.diagnostico()
    linhas = []
    for prov in PROVEDORES:
        chave = config.get(f"{prov}_key")
        origem = (config.get("_origem") or {}).get(prov)
        conta_codex = codex_engine.ENGINE.account if prov == "openai" else None
        if prov == "openai" and conta_codex and conta_codex.get("type") == "chatgpt":
            conta = conta_codex.get("email") or "conta ChatGPT"
            plano = conta_codex.get("planType") or "ChatGPT"
            marca = f"[{LARANJA}]●[/] " if prov == provedor_atual else "  "
            linhas.append(f"{marca}[bold {BRANCO}]{prov:<7}[/] [{VERDE_OK}]Codex / {escape(plano)}: {escape(conta)}[/]")
            continue
        if chave:
            onde = "cofre criptografado" if origem == "cofre" else "variável de ambiente (não salva)"
            marca = f"[{LARANJA}]●[/] " if prov == provedor_atual else "  "
            linhas.append(f"{marca}[bold {BRANCO}]{prov:<7}[/] [{VERDE_OK}]{escape(cofre.mascarar(chave))}[/] [{CINZA}]{onde}[/]")
        else:
            linhas.append(f"  [bold {BRANCO}]{prov:<7}[/] [{CINZA}]sem chave[/]")

    linhas.append("")
    linhas.append(f"[{CINZA}]criptografia:[/] " +
                  (f"[{VERDE_OK}]Fernet (AES-128 + HMAC)[/]" if diag["cripto"]
                   else f"[{VERMELHO}]indisponível — pkg install python-cryptography[/]"))
    linhas.append(f"[{CINZA}]cofre:[/]        {escape(diag['arquivo_chaves'])}")
    linhas.append(f"[{CINZA}]chave mestra:[/] {escape(diag['arquivo_master'])}")
    console.print(Panel("\n".join(linhas), title=f"[{LARANJA}]Contas e chaves[/]", title_align="left",
                        border_style=CINZA, box=box.ROUNDED, padding=(0, 1)))
    console.print(f"[{CINZA}]  /chaves trocar [prov] · /chaves apagar [prov] (openai desconecta ChatGPT)[/]\n")


def podar_historico_se_necessario(historico, limite_turnos=LIMITE_HISTORICO_MENSAGENS):
    """Mantém o system prompt e as últimas mensagens para controlar TPM/rate limits."""
    return historico_recente(historico, limite_turnos)


def podar_historico_gemini(historico, limite_turnos=12):
    """Mantém os últimos turnos completos do Gemini, começando por uma mensagem de texto do usuário."""
    if len(historico) <= 80:
        return historico
    inicios = [
        indice for indice, conteudo in enumerate(historico)
        if getattr(conteudo, "role", None) == "user"
        and any(getattr(parte, "text", None) for parte in (getattr(conteudo, "parts", None) or []))
    ]
    if len(inicios) <= limite_turnos:
        return historico
    return historico[inicios[-limite_turnos]:]


def validar_diretorio_trabalho(pasta):
    cwd = os.path.realpath(os.getcwd())
    expandido = os.path.expanduser(str(pasta))
    caminho = os.path.realpath(expandido if os.path.isabs(expandido) else os.path.join(cwd, expandido))
    if not os.path.isdir(caminho):
        raise ValueError(
            f"A pasta '{pasta}' não existe ou não é um diretório. CWD atual: '{cwd}'. "
            f"Caminho resolvido: '{caminho}'. Caminhos relativos são resolvidos a partir do CWD atual."
        )
    if not os.access(caminho, os.R_OK | os.X_OK):
        raise PermissionError(f"Sem permissão para acessar a pasta: {caminho}")
    return caminho


def detectar_raiz_projeto(pasta):
    """Encontra uma raiz de projeto até dois níveis acima, sem autorizar a home inteira."""
    atual = os.path.realpath(os.path.expanduser(pasta))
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
    return os.path.realpath(pasta)


def resolver_diretorio_inicial(config, pasta_padrao=None):
    """Prioriza a pasta salva e usa a pasta do projeto como padrão de primeira execução."""
    salva = config.get("diretorio_trabalho")
    if isinstance(salva, str) and salva:
        try:
            return validar_diretorio_trabalho(salva)
        except (OSError, TypeError, ValueError):
            pass
    return validar_diretorio_trabalho(pasta_padrao or BASE_DIR)


def capturar_session_home():
    """Captura o diretório do processo no início desta execução, sem usar estado persistido."""
    return validar_diretorio_trabalho(os.getcwd())


def extrair_argumento_comando_pasta(texto):
    """Aceita /pasta, /workspace e a variante digitada /parta."""
    correspondencia = re.match(r"^/(?:pasta|workspace|parta)(?:\s+(.*))?$", texto.strip(), re.IGNORECASE)
    return (correspondencia.group(1) or "").strip() if correspondencia else None


def eh_comando_ultimo(texto):
    """Reconhece /ultimo mesmo quando o usuário acrescenta instruções como 'mostra tudo'."""
    partes = texto.strip().lower().split(maxsplit=1)
    return bool(partes and partes[0] == "/ultimo")


def normalizar_modo_saida(valor):
    valor = str(valor or "").strip().lower()
    valor = "".join(c for c in unicodedata.normalize("NFD", valor) if unicodedata.category(c) != "Mn")
    aliases = {"normal": "normal", "diagnostico": "diagnostico", "diagnostico tecnico": "diagnostico", "debug": "depuracao", "depuracao": "depuracao", "depurar": "depuracao"}
    return aliases.get(valor)


def argumentos_ls_direto(texto):
    """Reconhece comandos ls isolados para execução local sem chamar o modelo."""
    try:
        argumentos = shlex.split(texto)
    except ValueError:
        return None
    if argumentos and os.path.basename(argumentos[0]) == "ls":
        return argumentos
    return None


def extrair_pedido_navegacao(texto):
    """Retorna o caminho de um pedido explícito para entrar em uma pasta, ou None."""
    padrao = re.compile(
        r"^(?:por favor\s+)?(?:entrar|entra|entre|acessar|acesse|acessa|abrir|abra|abre|ir|vá|vai)\s+"
        r"(?:(?:nessa|na|em|para a|para|à)\s+)?"
        r"(?:pasta|diretório|diretorio)(?:\s+de trabalho)?"
        r"(?:\s+(?:aí|ai))?(?:\s+(?:pra mim|para mim))?"
        r"[\s:,.!?-]*(.*)$",
        re.IGNORECASE,
    )
    correspondencia = padrao.match(texto.strip())
    if not correspondencia:
        return None
    caminho = correspondencia.group(1).strip().strip("\"'")
    return caminho.rstrip("!?,;").strip()


def _normalizar_intencao_diretorio(texto):
    texto = str(texto or "").strip().lower()
    texto = "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")
    texto = re.sub(r"[^a-z0-9./~]+", " ", texto).strip()
    return re.sub(r"[.!?]+$", "", texto).strip()


def classificar_intencao_diretorio(texto):
    """Separa navegação ao Home do terminal, SESSION_HOME, subida e encerramento."""
    normalizado = _normalizar_intencao_diretorio(texto)
    if re.fullmatch(r"(?:(?:agora|por favor) )?(?:sair|sai|exit|quit|/exit|/quit|/sair|sair do tuxassist|sai do tuxassist|encerrar|encerra|encerre)(?: o programa| o tuxassist| o agente)?|(?:(?:agora|por favor) )?(?:fechar|fecha|feche)(?: o programa| o agente| o tuxassist)?", normalizado):
        return "encerrar"
    # Só reconhece pedidos explícitos de subida de nível. Frases como
    # "criar uma pasta" ou "analise uma pasta" não devem mudar o diretório.
    if (
        normalizado == "cd .."
        or re.search(r"\b(?:para|pra|a|ao)\s+(?:a\s+|o\s+)?(?:pasta|diretorio)\s+(?:pai|mae)\b", normalizado)
        or re.fullmatch(
            r"(?:(?:agora|por favor)\s+)?(?:voltar|volte|subir|suba|ir|vai|va)\s+"
            r"(?:uma|um)\s+(?:pasta|diretorio|nivel)(?:\s+acima)?",
            normalizado,
        )
        or normalizado in {"pasta pai", "diretorio pai", "pasta mae", "diretorio mae"}
    ):
        return "pai"
    if normalizado in {
        "voltar para session home",
        "voltar ao inicio da sessao",
        "voltar para a pasta inicial",
    }:
        return "session_home"
    if normalizado in {
        "sair dessa pasta", "sair desta pasta", "sair daqui",
        "voltar para o home", "voltar pro home", "voltar para home", "voltar pro home do termux",
        "voltar para o home do termux", "voltar para o home do terminal",
        "voltar para o inicio do terminal", "ir para o home", "vai para o home",
        "quero sair do projeto", "sair do projeto",
    }:
        return "termux_home"
    return None


def extrair_cd_direto(texto):
    """Reconhece cd isolado (sem shell composto) para persistir o diretório real."""
    try:
        partes = shlex.split(texto.strip())
    except ValueError:
        return None
    if partes and partes[0] == "cd" and len(partes) <= 2:
        return resolver_destino_cd(partes[1] if len(partes) == 2 else "")
    return None


async def main():
    # SESSION_HOME é o diretório real de lançamento e não muda quando CWD muda.
    session_home = capturar_session_home()
    config = carregar_config()
    pasta_salva = config.get("diretorio_trabalho")
    try:
        pasta_inicial = resolver_diretorio_inicial(config)
        if isinstance(pasta_salva, str) and pasta_salva and os.path.realpath(os.path.expanduser(pasta_salva)) != pasta_inicial:
            msg_sistema(f"Pasta salva indisponível; usando a pasta do projeto: {pasta_inicial}")
        os.chdir(pasta_inicial)
    except (OSError, ValueError) as erro:
        msg_sistema(f"Não consegui acessar a pasta do projeto; mantendo a pasta atual. {erro}")
    provedor, api_key, modelo = setup_ia(config)
    sessao_prompt = criar_sessao_prompt()
    sessao = Sessao()
    contexto = contexto_modulo.ContextoTuxAssist(
        os.path.join(BASE_DIR, "tuxassist_context.json"), pasta_inicial, session_home=session_home
    )
    raiz_salva = config.get("raiz_projeto")
    try:
        raiz_projeto = validar_diretorio_trabalho(raiz_salva) if isinstance(raiz_salva, str) and raiz_salva else detectar_raiz_projeto(pasta_inicial)
    except (OSError, ValueError):
        raiz_projeto = detectar_raiz_projeto(pasta_inicial)
    if raiz_projeto == TERMUX_HOME:
        raiz_projeto = detectar_raiz_projeto(pasta_inicial)
        if raiz_projeto == TERMUX_HOME:
            raiz_projeto = validar_diretorio_trabalho(BASE_DIR)
    contexto.definir_projeto(raiz_projeto)
    raizes_config = config.get("raizes_autorizadas", [])
    if not isinstance(raizes_config, list):
        raizes_config = []
    raizes_base = [r for r in (raiz_projeto, pasta_inicial) if r not in {session_home, TERMUX_HOME}]
    raizes_persistidas = [
        validar_diretorio_trabalho(r) for r in raizes_config
        if isinstance(r, str) and os.path.isdir(os.path.expanduser(r))
        and os.path.realpath(os.path.expanduser(r)) != TERMUX_HOME
    ]
    raizes_autorizadas = list(dict.fromkeys(
        raizes_base + raizes_persistidas
    ))
    contexto.definir_raizes_autorizadas(raizes_autorizadas)
    configurar_raizes_caminho(raizes_autorizadas)
    configurar_session_home(session_home)
    sessao.contexto = contexto
    esforco_salvo = config.get("esforco_raciocinio", "auto")
    if esforco_salvo in ("auto", "baixo", "medio", "alto"):
        sessao.esforco_raciocinio = esforco_salvo
    sessao.config = config
    permissao_salva = config.get("nivel_permissao", "media")
    sessao.permissao = permissao_salva if permissao_salva in PERMISSOES else "restrita"

    os.system("clear")
    banner(provedor, modelo, session_home)

    console.print(f"[{CINZA}]Conectando ao servidor MCP e preparando ferramentas...[/]")
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[os.path.join(BASE_DIR, "servidor_mcp.py")],
        cwd=pasta_inicial,
        env={
            **os.environ,
            "TUXASSIST_CWD": pasta_inicial,
            "TUXASSIST_PROJECT_ROOT": raiz_projeto,
            "TUXASSIST_ALLOWED_ROOTS": os.pathsep.join(raizes_autorizadas),
            "TUXASSIST_SESSION_HOME": session_home,
            "TUXASSIST_TERMUX_HOME": TERMUX_HOME,
        },
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            mcp_tools = await session.list_tools()
            sessao.ferramentas = [t.name for t in mcp_tools.tools]

            ferramentas_ia = [t for t in mcp_tools.tools if t.name != "definir_diretorio"]
            gemini_tools = [{"function_declarations": [
                {"name": t.name, "description": t.description, "parameters": t.input_schema}
                for t in ferramentas_ia
            ]}]

            openai_tools = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.input_schema}
            } for t in ferramentas_ia]
            codex_tools = [{
                "type": "function",
                "name": tool["function"]["name"],
                "description": tool["function"].get("description", ""),
                "inputSchema": tool["function"].get("parameters", {"type": "object", "properties": {}}),
            } for tool in openai_tools]

            def preparar_gemini(chave):
                cliente = genai.Client(api_key=chave)
                cfg = types.GenerateContentConfig(
                    system_instruction=INSTRUCOES,
                    tools=gemini_tools,
                    safety_settings=SAFETY_SETTINGS,
                )
                return cliente, cfg

            cliente_gemini = None
            config_gemini = None
            if provedor == "gemini":
                cliente_gemini, config_gemini = preparar_gemini(api_key)

            historico_gemini = []
            mensagens_openai = [{"role": "system", "content": INSTRUCOES}]
            # Transcript legível da sessão (user/assistant), válido para qualquer provedor.
            conversa_sessao = []

            def resetar_conversa():
                nonlocal historico_gemini, mensagens_openai
                historico_gemini = []
                mensagens_openai = [{"role": "system", "content": INSTRUCOES}]
                conversa_sessao.clear()
                codex_engine.ENGINE.nova_conversa()
                sessao.turnos = 0
                sessao.tokens = 0

            async def trocar_diretorio(nova_pasta, autorizar_raiz=False):
                nova_pasta = validar_diretorio_trabalho(nova_pasta)
                argumentos_diretorio = {
                    "pasta": nova_pasta,
                    "adicionar_raiz": autorizar_raiz,
                    "definir_projeto": autorizar_raiz,
                }
                acao_diretorio = classificar_acao("definir_diretorio", argumentos_diretorio)
                if (precisa_confirmacao(sessao.permissao, acao_diretorio)
                        and not autorizar_acao("definir_diretorio", argumentos_diretorio, acao_diretorio, sessao)):
                    raise PermissionError("Navegação cancelada pela política de permissões.")
                resposta = await session.call_tool(
                    "definir_diretorio", arguments=argumentos_diretorio
                )
                texto_resposta = texto_da_ferramenta(resposta)
                if getattr(resposta, "isError", False) or texto_resposta.startswith("Erro"):
                    raise RuntimeError(texto_resposta)
                verificacao = await session.call_tool("executar_comando", arguments={"comando": "pwd"})
                caminho_confirmado = texto_da_ferramenta(verificacao).strip()
                if (getattr(verificacao, "isError", False) or caminho_confirmado.startswith("Erro")
                        or os.path.realpath(caminho_confirmado) != nova_pasta):
                    raise RuntimeError(f"A navegação não foi confirmada por pwd. Retorno: {caminho_confirmado}")
                os.chdir(nova_pasta)
                if os.path.realpath(os.getcwd()) != nova_pasta:
                    raise RuntimeError(f"O processo local não confirmou o diretório: {os.getcwd()}")
                config["diretorio_trabalho"] = nova_pasta
                if autorizar_raiz:
                    contexto.definir_projeto(nova_pasta)
                    config["raiz_projeto"] = nova_pasta
                    raizes_config = config.get("raizes_autorizadas", [])
                    if not isinstance(raizes_config, list):
                        raizes_config = []
                    config["raizes_autorizadas"] = list(dict.fromkeys(raizes_config + [nova_pasta]))
                    contexto.definir_raizes_autorizadas(config["raizes_autorizadas"])
                    configurar_raizes_caminho(config["raizes_autorizadas"])
                salvar_config(config)
                contexto.definir_cwd(nova_pasta)
                contexto.registrar_operacao("definir_diretorio", f"Diretório de trabalho: {nova_pasta}")
                evento = f"[Estado atualizado] Diretório de trabalho alterado para {nova_pasta}. Preserve o contexto da tarefa."
                historico_gemini.append(types.Content(role="user", parts=[types.Part.from_text(text=evento)]))
                historico_gemini.append(types.Content(role="model", parts=[types.Part.from_text(text="Entendido; vou usar esse diretório nas próximas operações.")]))
                mensagens_openai.extend([
                    {"role": "user", "content": evento},
                    {"role": "assistant", "content": "Entendido; vou usar esse diretório nas próximas operações."},
                ])
                return nova_pasta

            async def autorizar_leitura_temporaria_da_pasta_atual():
                """Concede leitura apenas nesta sessão quando o usuário pediu análise da pasta atual."""
                atual = os.path.realpath(os.getcwd())
                if not pasta_pode_receber_autorizacao_temporaria(atual):
                    return False
                args = {"pasta": atual, "adicionar_raiz": True, "somente_leitura": True}
                resultado = await session.call_tool("definir_diretorio", arguments=args)
                texto = texto_da_ferramenta(resultado)
                if getattr(resultado, "isError", False) or not texto.startswith("CWD:"):
                    raise PermissionError(texto or "A ferramenta não confirmou a autorização temporária de leitura.")
                if atual not in RAIZES_CAMINHO_AUTORIZADAS:
                    configurar_raizes_caminho(RAIZES_CAMINHO_AUTORIZADAS + [atual])
                contexto.adicionar_raiz_temporaria_leitura(atual)
                return True

            print("\a", end="")
            console.print(f"[{VERDE_OK}]✔[/] Conectado via [bold]{escape(provedor.upper())}[/] "
                          f"([{CINZA}]{escape(modelo)}[/]) · {len(sessao.ferramentas)} ferramentas MCP\n")

            while True:
                try:
                    user_input = await pedir_entrada(sessao_prompt, sessao, provedor, modelo)
                except (EOFError, KeyboardInterrupt):
                    console.print(f"\n[{LARANJA}]✻[/] Desligando o TuxAssist... Falou!")
                    break

                texto_cmd = user_input.strip()
                cmd = texto_cmd.lower()

                if not texto_cmd:
                    continue

                intencao_diretorio = classificar_intencao_diretorio(texto_cmd)
                if intencao_diretorio == "encerrar":
                    console.print(f"\n[{LARANJA}]✻[/] Desligando o TuxAssist... Falou!")
                    break

                if intencao_diretorio in ("termux_home", "session_home", "pai"):
                    destino = {
                        "termux_home": TERMUX_HOME,
                        "session_home": session_home,
                        "pai": "..",
                    }[intencao_diretorio]
                    try:
                        nova_pasta = await trocar_diretorio(destino)
                        rotulo = {
                            "termux_home": "Home do terminal",
                            "session_home": "Diretório inicial da sessão",
                            "pai": "Pasta pai",
                        }[intencao_diretorio]
                        msg_sucesso(f"{rotulo} confirmado por pwd: {nova_pasta}")
                    except Exception as erro:
                        msg_erro(f"Não foi possível confirmar a navegação: {erro}")
                    console.print()
                    continue

                if cmd in ["/limpar", "limpar", "/clear", "clear"]:
                    resetar_conversa()
                    os.system("clear")
                    banner(provedor, modelo, session_home)
                    msg_sucesso("Conversa limpa — memória zerada")
                    console.print()
                    continue

                pedido_navegacao = extrair_pedido_navegacao(texto_cmd)
                if pedido_navegacao is None and re.search(r"\b(?:entra|entre|entrar|acessa|acesse|abrir|abre|abra)\b", texto_cmd, re.I):
                    if re.search(r"\b(?:naquela|nessa|nesta|nela|ali)\s+pasta\b|\bnaquela\b", texto_cmd, re.I):
                        pastas = contexto.estado.get("pastas_listadas", [])
                        pedido_navegacao = pastas[-1] if pastas else None
                    else:
                        candidato = re.sub(r"(?i)^\s*(?:entra|entre|entrar|acessa|acesse|abrir|abre|abra)\s+(?:na|no|em|para|a)\s+", "", texto_cmd).strip(" .!?\"'")
                        alvo_candidato = os.path.realpath(os.path.join(os.getcwd(), candidato))
                        if candidato and re.fullmatch(r"[\w .@+-]+", candidato) and os.path.isdir(alvo_candidato):
                            pedido_navegacao = candidato
                if pedido_navegacao is not None:
                    if not pedido_navegacao:
                        msg_sistema("Qual é o caminho da pasta que você quer acessar?")
                    else:
                        try:
                            caminho_pasta = pedido_navegacao
                            try:
                                nova_pasta = await trocar_diretorio(caminho_pasta)
                            except ValueError:
                                # Frases naturais podem terminar o caminho com ponto final.
                                caminho_sem_ponto = caminho_pasta.rstrip(".")
                                if caminho_sem_ponto == caminho_pasta:
                                    raise
                                nova_pasta = await trocar_diretorio(caminho_sem_ponto)
                            msg_sucesso(f"Pasta de trabalho definida: {nova_pasta}")
                        except Exception as erro:
                            msg_erro(f"Não foi possível alterar a pasta: {erro}")
                    console.print()
                    continue

                pedido_cd = extrair_cd_direto(texto_cmd)
                if pedido_cd is not None:
                    try:
                        nova_pasta = await trocar_diretorio(pedido_cd)
                        msg_sucesso(f"Diretório de trabalho alterado: {nova_pasta}")
                    except Exception as erro:
                        msg_erro(f"Não foi possível alterar o diretório: {erro}")
                    console.print()
                    continue

                argumentos_ls = argumentos_ls_direto(texto_cmd)
                if argumentos_ls is not None:
                    try:
                        # shlex.join quotes every argument before it reaches the shell-backed MCP.
                        await executar_ferramenta(
                            session,
                            "executar_comando",
                            {"comando": shlex.join(argumentos_ls)},
                            sessao,
                            mostrar_saida=True,
                        )
                    except KeyboardInterrupt:
                        msg_sistema("Listagem interrompida pelo usuário.")
                    console.print()
                    continue

                if cmd == "pwd":
                    msg_sistema(os.getcwd())
                    console.print()
                    sessao.ultimo_resultado = os.getcwd()
                    continue

                if cmd in ["/mu", "/model", "/modelo"]:
                    provedor, api_key, modelo = setup_ia(config, mudar_agora=True)
                    if provedor == "gemini":
                        cliente_gemini, config_gemini = preparar_gemini(api_key)
                    resetar_conversa()
                    os.system("clear")
                    banner(provedor, modelo, session_home)
                    print("\a", end="")
                    console.print(f"[{VERDE_OK}]✔[/] Trocado para [bold]{escape(provedor.upper())}[/] ([{CINZA}]{escape(modelo)}[/])\n")
                    continue

                argumento_pasta = extrair_argumento_comando_pasta(texto_cmd)
                if argumento_pasta is not None:
                    if not argumento_pasta:
                        msg_sistema(f"Pasta de trabalho atual: {os.getcwd()} (uso: /pasta /caminho/absoluto)")
                        console.print()
                        continue
                    try:
                        nova_pasta = await trocar_diretorio(argumento_pasta, autorizar_raiz=True)
                        msg_sucesso(f"Pasta de trabalho definida: {nova_pasta}")
                    except Exception as erro:
                        msg_erro(f"Não foi possível alterar a pasta: {erro}")
                    console.print()
                    continue

                if cmd == "/auto":
                    sessao.esforco_raciocinio = "auto"
                    config["esforco_raciocinio"] = "auto"
                    salvar_config(config)
                    msg_sucesso("AUTO ativado: modelo e esforço serão escolhidos para cada solicitação")
                    console.print()
                    continue

                if cmd.startswith("/esforco"):
                    partes = cmd.split()
                    if len(partes) > 1:
                        valor = partes[1].replace("é", "e")
                    else:
                        valor = ""
                    if valor in ("auto", "baixo", "medio", "alto"):
                        sessao.esforco_raciocinio = valor
                        config["esforco_raciocinio"] = valor
                        salvar_config(config)
                        msg_sucesso(f"Esforço de raciocínio alterado para: {valor.upper()}")
                    else:
                        msg_sistema(
                            f"Esforço atual: {sessao.esforco_raciocinio.upper()} "
                            "(Uso: /esforco [auto|baixo|medio|alto])"
                        )
                    console.print()
                    continue

                if cmd in ["/help", "/ajuda", "/", "?"]:
                    mostrar_ajuda()
                    continue

                if cmd == "/tools":
                    console.print(f"[{LARANJA_SUAVE}]◆[/] [bold {BRANCO}]Ferramentas MCP Conectadas[/]")
                    for t in mcp_tools.tools:
                        desc = (t.description or "").strip().splitlines()[0] if t.description else ""
                        console.print(f"[{CINZA}]  ⎿  [/][bold {BRANCO}]{escape(t.name)}[/] [{CINZA}]{escape(desc[:90])}[/]")
                    console.print()
                    continue

                if cmd == "/status":
                    mostrar_status(sessao, provedor, modelo)
                    continue

                if cmd == "/conversas" or cmd.startswith("/conversas "):
                    partes_conv = texto_cmd.split(maxsplit=1)
                    mostrar_conversas(conversa_sessao, partes_conv[1] if len(partes_conv) > 1 else "")
                    continue

                if cmd == "/debug":
                    sessao.modo_saida = "normal" if sessao.modo_saida == "depuracao" else "depuracao"
                    msg_sucesso(f"Modo de saída: {sessao.modo_saida.upper()}")
                    console.print()
                    continue

                if cmd == "/saida" or cmd.startswith("/saida "):
                    partes_saida = texto_cmd.split(maxsplit=1)
                    if len(partes_saida) == 1:
                        msg_sistema(f"Modo de saída atual: {sessao.modo_saida.upper()} · uso: /saida normal|diagnostico|depuracao")
                    else:
                        modo_escolhido = normalizar_modo_saida(partes_saida[1])
                        if not modo_escolhido:
                            msg_erro("Use /saida normal, /saida diagnostico ou /saida depuracao")
                        else:
                            sessao.modo_saida = modo_escolhido
                            msg_sucesso(f"Modo de saída: {modo_escolhido.upper()}")
                    console.print()
                    continue

                if cmd == "/permissao" or cmd.startswith("/permissao "):
                    partes = cmd.split()
                    if len(partes) == 1:
                        msg_sistema(
                            f"Permissão atual: {sessao.permissao.upper()} · "
                            "Uso: /permissao [total|media|restrita] [permanente] · "
                            "/permissao salvar"
                        )
                    elif partes[1] == "salvar" and len(partes) == 2:
                        configurar_permissao(sessao, config, sessao.permissao, permanente=True)
                        msg_sucesso(f"Permissão {sessao.permissao.upper()} salva permanentemente")
                    elif partes[1] in PERMISSOES:
                        permanente = len(partes) > 2 and partes[2] in ("permanente", "salvar", "sempre")
                        if len(partes) > 3 or (len(partes) == 3 and not permanente):
                            msg_erro("Uso: /permissao [total|media|restrita] [permanente]")
                        else:
                            configurar_permissao(sessao, config, partes[1], permanente=permanente)
                            destino = "salva permanentemente" if permanente else "ativa nesta sessão"
                            msg_sucesso(f"Permissão {sessao.permissao.upper()} {destino}")
                    else:
                        msg_erro("Uso: /permissao [total|media|restrita] [permanente]")
                    console.print()
                    continue

                if cmd == "/modo":
                    nivel = "restrita" if sessao.permissao == "total" else "total"
                    configurar_permissao(sessao, config, nivel)
                    msg_sistema(f"Atalho legado /modo — permissão {nivel.upper()} nesta sessão")
                    console.print()
                    continue

                if eh_comando_ultimo(texto_cmd):
                    console.print(f"[{LARANJA_SUAVE}]◆[/] [bold {BRANCO}]Última saída da ferramenta[/]")
                    console.print(f"[{CINZA}]{escape(sessao.ultimo_resultado or '(nenhuma ferramenta executada ainda)')}[/]", highlight=False)
                    console.print()
                    continue

                if cmd == "/chaves" or cmd.startswith("/chaves "):
                    partes = cmd.split()
                    acao = partes[1] if len(partes) > 1 else ""
                    alvo = partes[2] if len(partes) > 2 else provedor
                    if acao == "":
                        mostrar_chaves(config, provedor)
                    elif acao not in ("trocar", "apagar"):
                        msg_erro("Uso: /chaves · /chaves trocar [prov] · /chaves apagar [prov] (openai desconecta ChatGPT)")
                        console.print()
                    elif alvo not in PROVEDORES:
                        msg_erro(f"Provedor inválido: {alvo} (use: {', '.join(PROVEDORES)})")
                        console.print()
                    elif acao == "trocar":
                        if alvo == "openai":
                            msg_sistema("A opção 3 usa o login do Codex. Para trocar a conta, desconecte com /chaves apagar openai e depois use /mu → 3.")
                            console.print()
                            continue
                        if not autorizar_acao("trocar_chave", {"provedor": alvo}, "importante", sessao):
                            msg_sistema("Alteração da chave cancelada")
                            console.print()
                            continue
                        try:
                            nova = ler_chave(f"Nova API Key da {alvo.capitalize()} (não aparece na tela)")
                        except (EOFError, KeyboardInterrupt):
                            print()
                            msg_sistema("Cancelado")
                            console.print()
                            continue
                        if guardar_chave(config, alvo, nova):
                            msg_sucesso(f"Chave {alvo.capitalize()} salva com criptografia ({cofre.mascarar(nova)})")
                        else:
                            msg_sistema("Chave atualizada só nesta sessão")
                        if alvo == provedor:
                            api_key = nova
                            if provedor == "gemini":
                                cliente_gemini, config_gemini = preparar_gemini(api_key)
                        console.print()
                    else:
                        if not autorizar_acao("apagar_chave", {"provedor": alvo}, "destrutiva", sessao):
                            msg_sistema("Remoção da chave cancelada")
                            console.print()
                            continue
                        try:
                            apagou_login = False
                            if alvo == "openai":
                                codex_engine.ENGINE.fechar()
                                codex_engine.ENGINE.account = None
                                codex_engine.ENGINE.models = []
                                codex_engine.ENGINE.nova_conversa()
                                codex_bin = shutil.which("codex")
                                if codex_bin:
                                    logout = subprocess.run(
                                        [codex_bin, "logout"],
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,
                                        check=False,
                                    )
                                    apagou_login = logout.returncode == 0
                                apagou_login = chatgpt_auth.sair() or apagou_login
                            apagou_chave = cofre.apagar(alvo)
                            apagou = apagou_login or apagou_chave
                        except cofre.CofreErro as e:
                            msg_erro(str(e))
                            console.print()
                            continue
                        if apagou:
                            config.pop(f"{alvo}_key", None)
                            (config.get("_origem") or {}).pop(alvo, None)
                            msg_sucesso("Login do Codex e credenciais OpenAI removidos" if alvo == "openai"
                                        else f"Chave {alvo.capitalize()} removida do cofre")
                        else:
                            msg_sistema(f"Não há chave {alvo.capitalize()} no cofre")
                        console.print()
                    continue

                if cmd.startswith("/") and " " not in cmd:
                    msg_erro(f"Comando desconhecido: {cmd} — digite /help")
                    console.print()
                    continue

                if texto_cmd.startswith("!") and len(texto_cmd) > 1:
                    try:
                        await executar_ferramenta(
                            session, "executar_comando",
                            {"comando": texto_cmd[1:].strip()}, sessao,
                            mostrar_saida=True,

                        )
                    except KeyboardInterrupt:
                        msg_sistema("Interrompido")
                    console.print()
                    continue

                if contem_chave(user_input):
                    msg_erro("Sua mensagem parece conter uma chave de API — não enviei ao modelo. Use /chaves trocar.")
                    console.print()
                    continue

                if pedido_de_diagnostico_visual(user_input, bool(contexto.estado.get("arquivo_ativo"))):
                    try:
                        if await autorizar_leitura_temporaria_da_pasta_atual():
                            msg_sistema(f"Leitura temporária autorizada para análise: {os.getcwd()} (somente leitura; não será salva).")
                    except Exception as erro:
                        msg_erro(f"Não consegui autorizar a leitura temporária da pasta: {erro}")
                        console.print()
                        continue

                contexto.registrar_pedido(user_input)
                conversa_sessao.append({
                    "role": "user", "content": user_input, "turno": sessao.turnos + 1,
                })

                historico_gemini = podar_historico_gemini(historico_gemini)
                n_gemini = len(historico_gemini)
                n_openai = len(mensagens_openai)
                sessao.turnos += 1
                sessao.tokens += len(user_input) // 4
                arquivo_ativo = bool(contexto.estado.get("arquivo_ativo"))
                sessao.modo_diagnostico_turno = pedido_de_diagnostico_visual(user_input, arquivo_ativo)
                duracao = 0.0
                # Texto enviado ao modelo: mantém o original e acrescenta dicas NLU
                # quando há erros de digitação/abreviações.
                mensagem_usuario = normalizar_texto_usuario(user_input)
                # Histórico do turno anterior (antes de acrescentar a pergunta atual).
                historico_turno = list(mensagens_openai)
                modo_auto = sessao.esforco_raciocinio == "auto"
                if modo_auto:
                    nivel_auto, modelo_turno, esforco_efetivo = perfil_auto(provedor, user_input)
                    sessao.ultimo_nivel_auto = nivel_auto.upper()
                    sessao.ultimo_modelo_auto = modelo_turno
                    sessao.ultimo_esforco_auto = esforco_efetivo
                    if sessao.modo_saida in ("diagnostico", "depuracao"):
                        console.print(
                            f"[{CINZA}]AUTO · {nivel_auto} · {modelo_turno} · esforço {esforco_efetivo}[/]"
                        )
                else:
                    nivel_auto = ""
                    modelo_turno = modelo
                    esforco_efetivo = {
                        "baixo": "low", "medio": "medium", "alto": "high"
                    }.get(sessao.esforco_raciocinio, "medium")

                try:
                    with SpinnerPensando() as status:

                        if provedor == "gemini":
                            nivel_thinking = esforco_efetivo
                            if modelo_turno != "gemini-3.5-flash-lite" and nivel_thinking == "minimal":
                                nivel_thinking = "low"
                            if modelo_turno.startswith(("gemini-3", "gemini-4")):
                                config_turno = config_gemini.model_copy(deep=True, update={
                                    "thinking_config": types.ThinkingConfig(
                                        thinking_level=types.ThinkingLevel[nivel_thinking.upper()],
                                        include_thoughts=False,
                                    ),
                                    "max_output_tokens": {
                                        "minimal": 2048, "low": 2048,
                                        "medium": 4096, "high": 12288,
                                    }.get(nivel_thinking, 4096),
                                })
                            else:
                                config_turno = config_gemini
                            n_gemini = len(historico_gemini)
                            historico_gemini.append(
                                types.Content(role="user", parts=[types.Part.from_text(text=mensagem_usuario)])
                            )
                            config_turno = config_turno.model_copy(deep=True, update={
                                "system_instruction": INSTRUCOES + contexto.prompt()
                            })

                            rodadas_ferramentas = 0
                            while True:
                                status.definir()
                                status.iniciar()

                                max_retries_gemini = 4
                                stream = None
                                for retry in range(1, max_retries_gemini + 1):
                                    try:
                                        stream = await cliente_gemini.aio.models.generate_content_stream(
                                            model=modelo_turno, contents=historico_gemini, config=config_turno
                                        )
                                        break
                                    except GeminiAPIError as gerr:
                                        if getattr(gerr, "code", 0) != 429 and "429" not in str(gerr):
                                            raise
                                        if retry == max_retries_gemini:
                                            raise RuntimeError(
                                                f"Rate limit Gemini persistente após {max_retries_gemini} tentativas: {gerr}"
                                            ) from gerr
                                        espera = _extrair_tempo_espera_429(str(gerr)) or (3.0 * (2 ** (retry - 1)))
                                        status.parar()
                                        console.print(f"[{AMBAR}]⚠ Rate limit Gemini (429). Aguardando {espera:.1f}s (Tentativa {retry + 1}/{max_retries_gemini})...[/]")
                                        await asyncio.sleep(espera)
                                        status.iniciar()

                                texto_acumulado = ""
                                fcs = []
                                partes_chamada_modelo = []

                                if stream:
                                    primeiro_token = True
                                    live_render = None

                                    async for chunk in stream:
                                        pedaco = chunk.text or ""
                                        if pedaco:
                                            if primeiro_token:
                                                status.parar()
                                                primeiro_token = False

                                            texto_acumulado += pedaco
                                            status.contar(pedaco)

                                            if not live_render and not sessao.modo_diagnostico_turno:
                                                live_render = Live(
                                                    Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"),
                                                    refresh_per_second=12,
                                                    console=console,
                                                )
                                                live_render.start()
                                            elif live_render:
                                                live_render.update(Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"))

                                        if chunk.function_calls:
                                            fcs.extend(chunk.function_calls)

                                        # Preserve original Gemini parts: function calls may
                                        # carry thought_signature required for the next turn.
                                        for candidate in chunk.candidates or []:
                                            conteudo = candidate.content
                                            if not conteudo or not conteudo.parts:
                                                continue
                                            for parte in conteudo.parts:
                                                if parte.function_call:
                                                    partes_chamada_modelo.append(
                                                        parte.model_copy(deep=True)
                                                    )

                                    if live_render:
                                        live_render.stop()
                                        console.print()

                                status.parar()
                                sessao.tokens += len(texto_acumulado) // 4

                                if not fcs:
                                    texto_resp = texto_acumulado
                                    if texto_acumulado:
                                        historico_gemini.append(
                                            types.Content(role="model", parts=[types.Part.from_text(text=texto_acumulado)])
                                        )
                                    break

                                rodadas_ferramentas += 1
                                if rodadas_ferramentas > 12:
                                    texto_resp = (
                                        "A conversa excedeu o limite de 12 rodadas de ferramentas. "
                                        "Tente dividir o pedido em partes menores."
                                    )
                                    console.print(f"[{AMBAR}]⚠ {texto_resp}[/]")
                                    historico_gemini.append(
                                        types.Content(role="model", parts=[types.Part.from_text(text=texto_resp)])
                                    )
                                    break

                                partes_modelo = []
                                partes_originais_restantes = list(partes_chamada_modelo)
                                for fc in fcs:
                                    indice_original = next(
                                        (i for i, p in enumerate(partes_originais_restantes)
                                         if p.function_call
                                         and p.function_call.name == fc.name),
                                        None,
                                    )
                                    if indice_original is not None:
                                        partes_modelo.append(
                                            partes_originais_restantes.pop(indice_original)
                                        )
                                    else:
                                        # Fallback for streams that expose calls separately.
                                        partes_modelo.append(
                                            types.Part.from_function_call(
                                                name=fc.name, args=fc.args
                                            )
                                        )
                                if texto_acumulado:
                                    partes_modelo.insert(0, types.Part.from_text(text=texto_acumulado))
                                historico_gemini.append(types.Content(role="model", parts=partes_modelo))

                                status.definir("Executando")
                                status.iniciar()
                                respostas = []
                                for fc in fcs:
                                    texto_resultado = await executar_ferramenta(session, fc.name, fc.args, sessao, status)
                                    respostas.append(
                                        types.Part.from_function_response(name=fc.name, response={"result": texto_resultado})
                                    )
                                historico_gemini.append(types.Content(role="user", parts=respostas))

                        else:
                            # OpenAI / Groq
                            mensagens_openai[0]["content"] = INSTRUCOES + contexto.prompt()
                            mensagens_openai = podar_historico_se_necessario(mensagens_openai)
                            n_openai = len(mensagens_openai)
                            mensagens_openai.append({"role": "user", "content": mensagem_usuario})

                            rodadas_ferramentas = 0
                            while True:
                                status.definir()
                                status.iniciar()

                                texto_acumulado = ""
                                live_render = None

                                def ao_pedaco_callback(pedaco):
                                    nonlocal texto_acumulado, live_render
                                    if pedaco:
                                        status.contar(pedaco)
                                        if status.ativo:
                                            status.parar()
                                        texto_acumulado += pedaco
                                        if not live_render and not sessao.modo_diagnostico_turno:
                                            live_render = Live(
                                                Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"),
                                                refresh_per_second=12,
                                                console=console,
                                            )
                                            live_render.start()
                                        elif live_render:
                                            live_render.update(Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"))

                                if api_key == "codex_app_server":
                                    async def executar_tool_codex(nome, argumentos):
                                        status.definir("Executando")
                                        status.iniciar()
                                        try:
                                            return await executar_ferramenta(
                                                session, nome, argumentos, sessao, status
                                            )
                                        finally:
                                            status.parar()

                                    instrucoes_codex = (
                                        INSTRUCOES
                                        + contexto.prompt()
                                        + "\n\nPara executar ações, use exclusivamente as ferramentas TuxAssist fornecidas. "
                                        + "Não use ferramentas internas do Codex para alterar arquivos nem executar comandos; "
                                        + "as ferramentas TuxAssist aplicam o nível de permissão escolhido pelo usuário."
                                    )
                                    texto_resp, tcs = await codex_engine.ENGINE.responder(
                                        mensagem_usuario,
                                        modelo_turno,
                                        esforco_efetivo,
                                        os.getcwd(),
                                        instrucoes_codex,
                                        codex_tools,
                                        executar_tool_codex,
                                        historico=historico_turno,
                                        ao_pedaco=ao_pedaco_callback,
                                    )
                                elif provedor == "openai" and modo_auto:
                                    texto_resp, tcs = await chamar_openai_responses_stream(
                                        api_key, modelo_turno, mensagens_openai,
                                        openai_tools, ao_pedaco=ao_pedaco_callback,
                                        esforco=esforco_efetivo,
                                    )
                                else:
                                    texto_resp, tcs = await chamar_api_stream_com_retry(
                                        provedor, api_key, modelo_turno, mensagens_openai,
                                        openai_tools, ao_pedaco=ao_pedaco_callback,
                                        esforco=esforco_efetivo,
                                    )

                                if live_render:
                                    live_render.stop()
                                    console.print()

                                status.parar()
                                sessao.tokens += len(texto_resp) // 4

                                if not tcs:
                                    if texto_resp:
                                        mensagens_openai.append({"role": "assistant", "content": texto_resp})
                                    break

                                rodadas_ferramentas += 1
                                if rodadas_ferramentas > 12:
                                    texto_resp = (
                                        "A conversa excedeu o limite de 12 rodadas de ferramentas. "
                                        "Tente dividir o pedido em partes menores."
                                    )
                                    console.print(f"[{AMBAR}]⚠ {texto_resp}[/]")
                                    mensagens_openai.append({"role": "assistant", "content": texto_resp})
                                    break

                                mensagens_openai.append({
                                    "role": "assistant",
                                    "content": texto_resp or None,
                                    "tool_calls": tcs,
                                })
                                status.definir("Executando")
                                status.iniciar()
                                for fc in tcs:
                                    f_name = fc["function"]["name"]
                                    texto_resultado = await executar_ferramenta(
                                        session, f_name, fc["function"]["arguments"], sessao, status
                                    )
                                    mensagens_openai.append({
                                        "role": "tool",
                                        "tool_call_id": fc["id"],
                                        "name": f_name,
                                        "content": texto_resultado,
                                    })

                        if getattr(sessao, "modo_diagnostico_turno", False):
                            mostrar_resposta_diagnostica(texto_resp)
                        if texto_resp:
                            conversa_sessao.append({
                                "role": "assistant", "content": texto_resp, "turno": sessao.turnos,
                            })

                        duracao = status.tempo

                    if duracao >= 1:
                        extra = f" · ↓ ~{status.texto.chars // 4} tokens" if status.texto.chars else ""
                        console.print(f"[{CINZA}]✻ Trabalhou por {int(duracao)}s{extra}[/]\n")

                except KeyboardInterrupt:
                    del historico_gemini[n_gemini:]
                    del mensagens_openai[n_openai:]
                    console.print()
                    msg_sistema("Operação interrompida pelo usuário.")
                    console.print()
                except Exception as e:
                    del historico_gemini[n_gemini:]
                    del mensagens_openai[n_openai:]
                    mostrar_erro(f"Erro no processamento: {e}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        console.print(f"\n[{LARANJA}]✻[/] Desligando o TuxAssist... Falou!")
