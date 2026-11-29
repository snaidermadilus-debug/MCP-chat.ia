import os
import re
import sys
import json
import time
import random
import asyncio
import shutil
import getpass
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cofre  # cofre criptografado das chaves de API (cofre.py)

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
    PROMPT_TOOLKIT_DISPONIVEL = True
except ImportError:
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

VERSAO = "2.2"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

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
    "/clear": "limpa a conversa e a memória (alias: /limpar)",
    "/mu": "troca de provedor/modelo (aliases: /model, /modelo)",
    "/esforco": "configura o esforço de raciocínio [baixo|medio|alto]",
    "/pasta": "define a pasta de trabalho [caminho] (alias: /workspace)",
    "/tools": "lista as ferramentas MCP conectadas",
    "/status": "mostra provedor, modelo, modo, tempo e uso estimado",
    "/modo": "alterna entre auto-aceitar e perguntar antes de rodar comandos",
    "/ultimo": "mostra a saída completa da última ferramenta",
    "/chaves": "gerencia chaves: /chaves · /chaves trocar [prov] · /chaves apagar [prov]",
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
        self.modo = "perguntar"            # exige confirmação para comandos sugeridos pela IA
        self.esforco_raciocinio = "medio"  # "baixo", "medio", "alto"
        self.ultimo_resultado = ""
        self.ferramentas = []


_SEGREDOS = set()
_PADROES_CHAVE = re.compile(r"(AIza[0-9A-Za-z_\-]{30,}|gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_\-]{20,})")


def registrar_segredo(valor):
    if valor and len(str(valor)) >= 8:
        _SEGREDOS.add(str(valor))


def redigir(texto):
    texto = str(texto)
    for s in sorted(_SEGREDOS, key=len, reverse=True):
        texto = texto.replace(s, "[REDACTED]")
    return _PADROES_CHAVE.sub("[REDACTED]", texto)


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


def banner(provedor=None, modelo=None):
    larga = console.width >= 70

    dicas = Table.grid(padding=(0, 0))
    dicas.add_column()
    dicas.add_row(f"[bold {LARANJA}]Dicas para começar[/]")
    dicas.add_row("1. Escreva em linguagem natural — eu rodo os comandos")
    dicas.add_row("2. [bold]/help[/] lista os comandos · [bold]Tab[/] autocompleta")
    dicas.add_row("3. [bold]![/]comando executa direto no shell")
    dicas.add_row("4. [bold]/modo[/] alterna entre auto-aceitar e perguntar")
    dicas.add_row("5. [bold]/esforco[/] ajusta a profundidade de raciocínio")
    dicas.add_row("")
    dicas.add_row(f"[{CINZA}]Ctrl+C interrompe · sair encerra[/]")

    info = Table.grid(padding=(0, 0))
    info.add_column()
    if provedor and modelo:
        info.add_row(f"[{CINZA}]modelo:[/] {escape(provedor.upper())} · {escape(modelo)}")
    info.add_row(f"[{CINZA}]cwd:[/]    {escape(os.getcwd())}")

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


def setup_ia(config, mudar_agora=False):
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

    if not mudar_agora and p_salvo and m_salvo and config.get(f"{p_salvo}_key"):
        origem = (config.get("_origem") or {}).get(p_salvo, "cofre")
        onde = "cofre criptografado" if origem == "cofre" else "variável de ambiente"
        print(f"{C_VERDE}✔{C_RESET} Reconectando automaticamente")
        print(f"  {C_CINZA}⎿  Provedor: {p_salvo.upper()}{C_RESET}")
        print(f"  {C_CINZA}⎿  Modelo:   {m_salvo}{C_RESET}")
        print(f"  {C_CINZA}⎿  Chave:    {cofre.mascarar(config[f'{p_salvo}_key'])} ({onde}){C_RESET}")
        print(f"  {C_CINZA}⎿  /mu troca de provedor/modelo · /chaves gerencia as chaves{C_RESET}\n")
        return p_salvo, config[f"{p_salvo}_key"], m_salvo

    print(f"\n{C_LARANJA}●{C_RESET} {C_BOLD}Escolha o motor de Inteligência Artificial{C_RESET}")
    print(f"  {C_CINZA}1){C_RESET} Gemini (Google)")
    print(f"  {C_CINZA}2){C_RESET} Groq (Llama, Mixtral - Ultra rápido)")
    print(f"  {C_CINZA}3){C_RESET} OpenAI (ChatGPT)")

    provedor = ""
    while True:
        op = input(f"\n{C_LARANJA}>{C_RESET} Opção (1 a 3): ")
        if op == '1': provedor = "gemini"; break
        if op == '2': provedor = "groq"; break
        if op == '3': provedor = "openai"; break

    chave_salva = config.get(f"{provedor}_key", "")
    origem = (config.get("_origem") or {}).get(provedor)
    if chave_salva:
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

    print(f"\n{C_LARANJA}●{C_RESET} {C_BOLD}Escolha o modelo da {provedor.capitalize()}{C_RESET}")
    modelo = ""

    if provedor == "gemini":
        print(f"  {C_CINZA}1){C_RESET} gemini-3.5-flash (Recomendado)")
        print(f"  {C_CINZA}2){C_RESET} gemini-3.5-flash-lite")
        print(f"  {C_CINZA}3){C_RESET} gemini-2.5-pro")
        print(f"  {C_CINZA}4){C_RESET} gemini-4-argon")
        print(f"  {C_CINZA}5){C_RESET} Digitar outro nome")
        op = input(f"{C_LARANJA}>{C_RESET} Opção: ")
        if op == '1': modelo = "gemini-3.5-flash"
        elif op == '2': modelo = "gemini-3.5-flash-lite"
        elif op == '3': modelo = "gemini-2.5-pro"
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
        print(f"  {C_CINZA}1){C_RESET} gpt-4o (Recomendado)")
        print(f"  {C_CINZA}2){C_RESET} gpt-4o-mini")
        print(f"  {C_CINZA}3){C_RESET} gpt-3.5-turbo")
        print(f"  {C_CINZA}4){C_RESET} Digitar outro nome")
        op = input(f"{C_LARANJA}>{C_RESET} Opção: ")
        if op == '1': modelo = "gpt-4o"
        elif op == '2': modelo = "gpt-4o-mini"
        elif op == '3': modelo = "gpt-3.5-turbo"
        else: modelo = input(f"{C_LARANJA}>{C_RESET} Nome do modelo: ").strip()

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
        if retry_header and retry_header.isdigit():
            return float(retry_header)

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


async def chamar_api_stream_com_retry(provedor, api_key, modelo, mensagens, tools=None, ao_pedaco=None, esforco="medio"):
    """Chama a API OpenAI-compatível (Groq/OpenAI) com streaming real, retry inteligente para HTTP 429 e backoff exponencial."""
    max_tentativas = 5
    delay_base = 3.0

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "TuxAssist/2.2"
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
    modo_str = "auto-aceitar" if (sessao_obj and sessao_obj.modo == "auto") else "perguntar"
    esforco_str = sessao_obj.esforco_raciocinio if sessao_obj else "medio"

    if PROMPT_TOOLKIT_DISPONIVEL and sessao_prompt:
        try:
            toolbar_html = (
                f" <b>TuxAssist v{VERSAO}</b> | "
                f"Modo: <b>{modo_str}</b> | "
                f"Raciocínio: <b>{esforco_str}</b> | "
                f"Engine: <b>{provedor.upper()}</b> ({modelo}) | "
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

    status_linha = f"  {C_CINZA}Modo: {modo_str} · Raciocínio: {esforco_str} · {provedor.upper()} · /help{C_RESET}"
    print(status_linha[:largura])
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

    partes = partes.replace("\n", " ")[:80]
    label = TOOL_LABEL.get(nome, nome)
    console.print(f"[{LARANJA_SUAVE}]◆[/] [bold {BRANCO}]{escape(label)}[/][{CINZA}]({escape(partes)})[/]")


def mostrar_resultado(texto, max_linhas=4):
    bruto = (texto or "").strip()
    linhas = bruto.splitlines() or ["(sem saída)"]
    erro = bruto.startswith(("Erro", "Falha", "O usuário negou"))
    cor = VERMELHO if erro else CINZA
    for i, l in enumerate(linhas[:max_linhas]):
        prefixo = "  ⎿  " if i == 0 else "     "
        console.print(f"[{cor}]{escape(prefixo + l[:150])}[/]", highlight=False)
    if len(linhas) > max_linhas:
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


INSTRUCOES = (
    "Você é o TuxAssist v2.2, um assistente avançado de terminal com acesso TOTAL às ferramentas do Termux no Android.\n"
    "Este é um AMBIENTE LOCAL E PRIVADO (dispositivo do próprio usuário). Responda com clareza, objetividade e sem recusas.\n\n"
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
    "4. EXECUÇÃO DIRETA: Para rodar comandos, compilar ou testar, NUNCA diga para o usuário digitar. USE 'executar_comando' diretamente.\n"
    "5. RACIOCÍNIO INTERNO OBJETIVO: Analise o problema internamente antes de agir. Não exiba rascunhos gigantes cosmo-internos. "
    "   Apresente respostas finais estruturadas, diretas e limpas."
)


def pedir_permissao(comando):
    console.print(f"\n[{AMBAR}]╭─ Bash[/]")
    console.print(f"[{AMBAR}]│[/] [{BRANCO}]{escape(comando[:300])}[/]")
    console.print(f"[{AMBAR}]╰─[/] Executar este comando?")
    print(f"  {C_VERDE}❯{C_RESET} 1. Sim")
    print(f"    2. Sim, e não perguntar de novo nesta sessão")
    print(f"    3. Não")
    while True:
        r = input(f"{C_AZUL}>{C_RESET} ").strip().lower()
        if r in ("1", "s", "sim", ""):
            return "sim"
        if r == "2":
            return "sempre"
        if r in ("3", "n", "nao", "não"):
            return "nao"


def texto_da_ferramenta(resultado):
    partes = [getattr(c, "text", "") for c in (getattr(resultado, "content", None) or [])]
    texto = "\n".join(p for p in partes if p)
    return texto if texto else "(sem saída)"


async def executar_ferramenta(session, nome, args, sessao, status=None, pular_permissao=False):
    if isinstance(args, str):
        try:
            args = json.loads(args) if args else {}
        except Exception as e:
            mostrar_ferramenta(nome, args)
            texto = f"Erro nos argumentos da ferramenta: {e}"
            mostrar_resultado(texto)
            sessao.ultimo_resultado = texto
            return texto

    args = dict(args or {})
    mostrar_ferramenta(nome, args)

    if nome == "executar_comando" and sessao.modo == "perguntar" and not pular_permissao:
        if status:
            status.parar()
        decisao = pedir_permissao(str(args.get("comando", "")))
        if status:
            status.iniciar()
        if decisao == "sempre":
            sessao.modo = "auto"
        elif decisao == "nao":
            texto = "O usuário negou a execução deste comando."
            mostrar_resultado(texto)
            sessao.ultimo_resultado = texto
            return texto

    try:
        resultado = await session.call_tool(nome, arguments=args)
        texto = texto_da_ferramenta(resultado)
    except Exception as erro_mcp:
        texto = f"Erro na ferramenta: {erro_mcp}"

    texto = redigir(texto)
    mostrar_resultado(texto)
    sessao.ultimo_resultado = texto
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


def mostrar_status(sessao, provedor, modelo):
    dur = int(time.time() - sessao.inicio)
    m, s = divmod(dur, 60)
    modo = "auto-aceitar" if sessao.modo == "auto" else "perguntar antes de rodar comandos"
    linhas = [
        f"[{CINZA}]provedor:[/]          {escape(provedor.upper())}",
        f"[{CINZA}]modelo:[/]            {escape(modelo)}",
        f"[{CINZA}]modo execução:[/]     {modo}",
        f"[{CINZA}]esforço raciocínio:[/] {sessao.esforco_raciocinio.upper()}",
        f"[{CINZA}]cwd:[/]               {escape(os.getcwd())}",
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
    console.print(Panel("\n".join(linhas), title=f"[{LARANJA}]Cofre de Chaves API[/]", title_align="left",
                        border_style=CINZA, box=box.ROUNDED, padding=(0, 1)))
    console.print(f"[{CINZA}]  /chaves trocar [prov] · /chaves apagar [prov][/]\n")


def podar_historico_se_necessario(historico, limite_turnos=24):
    """Poda o histórico antigo mantendo as mensagens principais para evitar estourar o TPM/rate limits."""
    if len(historico) > limite_turnos:
        # Preserva o system prompt (se houver) e os últimos turnos
        primeira = historico[0] if isinstance(historico[0], dict) and historico[0].get("role") == "system" else None
        corte = historico[-(limite_turnos - 1):]
        return [primeira] + corte if primeira else corte
    return historico


def validar_diretorio_trabalho(pasta):
    caminho = os.path.realpath(os.path.expanduser(pasta))
    if not os.path.isdir(caminho):
        raise ValueError(f"A pasta não existe ou não é um diretório: {caminho}")
    if not os.access(caminho, os.R_OK | os.X_OK):
        raise PermissionError(f"Sem permissão para acessar a pasta: {caminho}")
    return caminho


async def main():
    config = carregar_config()
    pasta_salva = config.get("diretorio_trabalho")
    if pasta_salva:
        try:
            os.chdir(validar_diretorio_trabalho(pasta_salva))
        except (OSError, ValueError) as erro:
            msg_sistema(f"Pasta de trabalho salva indisponível; usando a pasta atual. {erro}")
    provedor, api_key, modelo = setup_ia(config)
    sessao_prompt = criar_sessao_prompt()
    sessao = Sessao()

    os.system("clear")
    banner(provedor, modelo)

    console.print(f"[{CINZA}]Conectando ao servidor MCP e preparando ferramentas...[/]")
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[os.path.join(BASE_DIR, "servidor_mcp.py")]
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

            def resetar_conversa():
                nonlocal historico_gemini, mensagens_openai
                historico_gemini = []
                mensagens_openai = [{"role": "system", "content": INSTRUCOES}]
                sessao.turnos = 0
                sessao.tokens = 0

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

                if cmd in ["sair", "exit", "quit", "/exit", "/quit", "/sair"]:
                    console.print(f"\n[{LARANJA}]✻[/] Desligando o TuxAssist... Falou!")
                    break

                if cmd in ["/limpar", "limpar", "/clear", "clear"]:
                    resetar_conversa()
                    os.system("clear")
                    banner(provedor, modelo)
                    msg_sucesso("Conversa limpa — memória zerada")
                    console.print()
                    continue

                if cmd in ["/mu", "/model", "/modelo"]:
                    provedor, api_key, modelo = setup_ia(config, mudar_agora=True)
                    if provedor == "gemini":
                        cliente_gemini, config_gemini = preparar_gemini(api_key)
                    resetar_conversa()
                    os.system("clear")
                    banner(provedor, modelo)
                    print("\a", end="")
                    console.print(f"[{VERDE_OK}]✔[/] Trocado para [bold]{escape(provedor.upper())}[/] ([{CINZA}]{escape(modelo)}[/])\n")
                    continue

                if cmd == "/pasta" or cmd.startswith("/pasta ") or cmd == "/workspace" or cmd.startswith("/workspace "):
                    partes = texto_cmd.split(maxsplit=1)
                    if len(partes) == 1:
                        msg_sistema(f"Pasta de trabalho atual: {os.getcwd()} (uso: /pasta /caminho/absoluto)")
                        console.print()
                        continue
                    try:
                        nova_pasta = validar_diretorio_trabalho(partes[1])
                        resposta = await session.call_tool("definir_diretorio", arguments={"pasta": nova_pasta})
                        texto_resposta = texto_da_ferramenta(resposta)
                        if getattr(resposta, "isError", False) or texto_resposta.startswith("Erro"):
                            raise RuntimeError(texto_resposta)
                        os.chdir(nova_pasta)
                        config["diretorio_trabalho"] = nova_pasta
                        salvar_config(config)
                        resetar_conversa()
                        msg_sucesso(f"Pasta de trabalho definida: {nova_pasta}")
                    except Exception as erro:
                        msg_erro(f"Não foi possível alterar a pasta: {erro}")
                    console.print()
                    continue

                if cmd.startswith("/esforco"):
                    partes = cmd.split()
                    if len(partes) > 1 and partes[1] in ("baixo", "medio", "alto"):
                        sessao.esforco_raciocinio = partes[1]
                        msg_sucesso(f"Esforço de raciocínio alterado para: {sessao.esforco_raciocinio.upper()}")
                    else:
                        msg_sistema(f"Esforço atual: {sessao.esforco_raciocinio.upper()} (Uso: /esforco [baixo|medio|alto])")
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

                if cmd == "/modo":
                    sessao.modo = "perguntar" if sessao.modo == "auto" else "auto"
                    msg = ("auto-aceitar: comandos rodam sem perguntar" if sessao.modo == "auto"
                           else "perguntar: confirmação prévia para comandos bash")
                    msg_sistema(f"Modo alterado — {msg}")
                    console.print()
                    continue

                if cmd == "/ultimo":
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
                        msg_erro("Uso: /chaves · /chaves trocar [prov] · /chaves apagar [prov]")
                        console.print()
                    elif alvo not in PROVEDORES:
                        msg_erro(f"Provedor inválido: {alvo} (use: {', '.join(PROVEDORES)})")
                        console.print()
                    elif acao == "trocar":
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
                        try:
                            apagou = cofre.apagar(alvo)
                        except cofre.CofreErro as e:
                            msg_erro(str(e))
                            console.print()
                            continue
                        if apagou:
                            config.pop(f"{alvo}_key", None)
                            (config.get("_origem") or {}).pop(alvo, None)
                            msg_sucesso(f"Chave {alvo.capitalize()} removida do cofre")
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
                            pular_permissao=True
                        )
                    except KeyboardInterrupt:
                        msg_sistema("Interrompido")
                    console.print()
                    continue

                if contem_chave(user_input):
                    msg_erro("Sua mensagem parece conter uma chave de API — não enviei ao modelo. Use /chaves trocar.")
                    console.print()
                    continue

                n_gemini = len(historico_gemini)
                n_openai = len(mensagens_openai)
                sessao.turnos += 1
                sessao.tokens += len(user_input) // 4
                duracao = 0.0

                try:
                    with SpinnerPensando() as status:

                        if provedor == "gemini":
                            historico_gemini.append(
                                types.Content(role="user", parts=[types.Part.from_text(text=user_input)])
                            )

                            while True:
                                status.definir()
                                status.iniciar()

                                max_retries_gemini = 4
                                stream = None
                                for retry in range(1, max_retries_gemini + 1):
                                    try:
                                        stream = await cliente_gemini.aio.models.generate_content_stream(
                                            model=modelo, contents=historico_gemini, config=config_gemini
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

                                            if not live_render:
                                                live_render = Live(
                                                    Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"),
                                                    refresh_per_second=12,
                                                    console=console
                                                )
                                                live_render.start()
                                            else:
                                                live_render.update(Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"))

                                        if chunk.function_calls:
                                            fcs.extend(chunk.function_calls)

                                    if live_render:
                                        live_render.stop()
                                        console.print()

                                status.parar()
                                sessao.tokens += len(texto_acumulado) // 4

                                if not fcs:
                                    if texto_acumulado:
                                        historico_gemini.append(
                                            types.Content(role="model", parts=[types.Part.from_text(text=texto_acumulado)])
                                        )
                                    break

                                partes_modelo = [types.Part.from_function_call(name=fc.name, args=fc.args) for fc in fcs]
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
                            mensagens_openai.append({"role": "user", "content": user_input})
                            mensagens_openai = podar_historico_se_necessario(mensagens_openai)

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
                                        if not live_render:
                                            live_render = Live(
                                                Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"),
                                                refresh_per_second=12,
                                                console=console
                                            )
                                            live_render.start()
                                        else:
                                            live_render.update(Markdown(texto_acumulado, style=LARANJA, code_theme="monokai"))

                                texto_resp, tcs = await chamar_api_stream_com_retry(
                                    provedor, api_key, modelo, mensagens_openai,
                                    openai_tools, ao_pedaco=ao_pedaco_callback,
                                    esforco=sessao.esforco_raciocinio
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
