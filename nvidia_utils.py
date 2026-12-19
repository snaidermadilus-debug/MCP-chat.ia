"""utilidades para comunicação com API NVIDIA e compatibilidade com sistema OpenAI"""
import asyncio
import json
import httpx
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime

# URL base da API NVIDIA (confirmada em https://docs.api.nvidia.com/nim/reference/llm-apis)
NVIDIA_API_BASE = "https://integrate.api.nvidia.com/v1"

# Ambos os endpoints são relativos a NVIDIA_API_BASE: .../v1/models e .../v1/chat/completions.
NVIDIA_MODELS_ENDPOINT = f"{NVIDIA_API_BASE}/models"
NVIDIA_CHAT_ENDPOINT = f"{NVIDIA_API_BASE}/chat/completions"

MODELOS_EOL = set()

# A API pública da NVIDIA não documenta um formato fixo de API Key (prefixo,
# alfabeto ou tamanho). O único tratamento local é remover espaços/quebras de
# linha nas pontas; a autenticidade é sempre confirmada pelo endpoint HTTPS.
_CARACTERES_EXTERNOS = " \t\r\n\v\f"


def normalizar_chave_api(chave: str) -> str:
    """Remove somente espaços/quebras de linha externos; preserva o miolo intacto."""
    if chave is None:
        return ""
    return str(chave).strip(_CARACTERES_EXTERNOS)


class NvidiaErro(Exception):
    """Erro normalizado da integração NVIDIA (nunca contém a chave)."""

    categoria = "nvidia"

    def __init__(self, mensagem: str, status: Optional[int] = None, retry_after=None):
        super().__init__(mensagem)
        self.status = status
        self.status_code = status
        self.retry_after = retry_after


class NvidiaAutenticacaoError(NvidiaErro, ValueError):
    """HTTP 401/403: possível problema de autenticação ou autorização."""

    categoria = "autenticacao"


class NvidiaLimiteRequisicoesError(NvidiaErro):
    """HTTP 429: limite de requisições excedido."""

    categoria = "limite_requisicoes"


class NvidiaServicoIndisponivelError(NvidiaErro):
    """HTTP 5xx: indisponibilidade temporária do serviço NVIDIA."""

    categoria = "servico_indisponivel"


class NvidiaConexaoError(NvidiaErro):
    """Falha de rede/DNS/TLS: não confundir com chave inválida."""

    categoria = "conexao"


class NvidiaTempoLimiteError(NvidiaConexaoError):
    """Timeout de conexão/leitura com a NVIDIA."""

    categoria = "timeout"


class NvidiaRespostaInvalidaError(NvidiaErro):
    """Resposta HTTP inesperada ou corpo inválido da NVIDIA."""

    categoria = "resposta_invalida"


def _detalhe_resposta(response, limite: int = 200) -> str:
    """Extrai uma mensagem curta de erro sem jamais expor cabeçalhos/chave."""
    try:
        dados = response.json()
        if isinstance(dados, dict):
            detalhe = dados.get("message") or dados.get("detail") or dados.get("error")
            if isinstance(detalhe, dict):
                detalhe = detalhe.get("message") or detalhe.get("detail") or ""
            if detalhe:
                return str(detalhe)[:limite]
    except Exception:
        pass
    try:
        texto = getattr(response, "text", "")
        if isinstance(texto, str) and texto:
            return texto[:limite]
    except Exception:
        pass
    return ""


def _erro_http_nvidia(response) -> NvidiaErro:
    """Converte um status HTTP da NVIDIA em exceção tipada com diagnóstico."""
    status = getattr(response, "status_code", 0)
    if status == 401:
        return NvidiaAutenticacaoError(
            "Falha de autenticação na NVIDIA (HTTP 401). A chave API pode ser "
            "inválida, estar revogada ou ter sido copiada incorretamente.",
            status=status,
        )
    if status == 403:
        return NvidiaAutenticacaoError(
            "Falha de autenticação ou autorização na NVIDIA (HTTP 403). A chave "
            "API pode não ter permissão para acessar este recurso.",
            status=status,
        )
    if status == 429:
        headers = getattr(response, "headers", {}) or {}
        retry_after = headers.get("retry-after") or headers.get("Retry-After")
        espera = f" Aguarde {retry_after}s e tente novamente." if retry_after else " Aguarde alguns segundos e tente novamente."
        return NvidiaLimiteRequisicoesError(
            f"Limite de requisições da NVIDIA excedido (HTTP 429).{espera}",
            status=status,
            retry_after=retry_after,
        )
    if 500 <= status <= 599:
        return NvidiaServicoIndisponivelError(
            f"Serviço da NVIDIA temporariamente indisponível (HTTP {status}). "
            "Tente novamente mais tarde.",
            status=status,
        )
    detalhe = _detalhe_resposta(response)
    mensagem = f"Erro da API NVIDIA (HTTP {status})."
    if detalhe:
        mensagem = f"Erro da API NVIDIA (HTTP {status}): {detalhe}"
    return NvidiaRespostaInvalidaError(mensagem, status=status)


def _modelo_formato_compativel(modelo: str) -> bool:
    return isinstance(modelo, str) and bool(modelo.strip()) and len(modelo) <= 256 and not any(c.isspace() for c in modelo)


class NvidiaApiClient:
    """cliente para API NVIDIA com compatibilidade com OpenAI"""

    def __init__(self, api_key: str, modelo: str = ""):
        self.api_key = normalizar_chave_api(api_key)
        self.modelo = modelo
        self.cliente = httpx.AsyncClient(
            timeout=httpx.Timeout(120.0),  # 120 segundos timeout
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "TuxAssist/2.8.0-NVIDIA-Client"
            }
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.cliente.aclose()

    async def verificar_autenticacao(self) -> Dict[str, Any]:
        """Faz um GET autenticado em /v1/models e confirma HTTP 200.

        É uma requisição HTTPS real com Authorization: Bearer <chave>.
        Lança exceções tipadas para 401/403, 429, 5xx, timeout ou rede.
        """
        modelos = await self.listar_modelos_catalogo()
        return {"status": 200, "modelos_no_catalogo": len(modelos)}

    async def chat_completions_create(
        self,
        mensagens: List[Dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.7,
        stream: bool = False,
        top_p: float = 0.95,
        top_k: int = 50
    ) -> Dict[str, Any]:
        """criar requisição de chat completions para API NVIDIA.

        retorna resposta compatível com OpenAI.
        """
        if not self.modelo:
            raise ValueError("Nenhum modelo NVIDIA descoberto/selecionado.")
        url = NVIDIA_CHAT_ENDPOINT

        payload = {
            "model": self.modelo,
            "messages": mensagens,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": stream,
            "top_p": top_p,
            "top_k": top_k
        }

        try:
            response = await self.cliente.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise NvidiaTempoLimiteError(
                "Tempo limite excedido ao acessar a API NVIDIA. Verifique a "
                "conexão e tente novamente; isso não indica chave inválida."
            ) from exc
        except httpx.HTTPError as exc:
            raise NvidiaConexaoError(
                f"Falha de conexão com a API NVIDIA ({type(exc).__name__}). "
                "Verifique a rede e tente novamente; isso não indica chave inválida."
            ) from exc

        if response.status_code != 200:
            raise _erro_http_nvidia(response)

        try:
            dados_resposta = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise NvidiaRespostaInvalidaError(
                "Resposta inválida da API NVIDIA: formato JSON inválido."
            ) from exc
        if not isinstance(dados_resposta, dict):
            raise NvidiaRespostaInvalidaError(
                "Resposta inválida da API NVIDIA: objeto JSON esperado."
            )

        # converter formato NVIDIA para compatibilidade com OpenAI
        return _converter_resposta_nvidia_para_openai(dados_resposta)

    async def listar_modelos_catalogo(self) -> List[Dict[str, Any]]:
        """Consulta os IDs publicados pelo endpoint oficial de modelos.

        O GET autenticado em /v1/models também confirma a autenticação da chave.
        """
        try:
            response = await self.cliente.get(NVIDIA_MODELS_ENDPOINT)
        except httpx.TimeoutException as exc:
            raise NvidiaTempoLimiteError(
                "Tempo limite excedido ao autenticar/consultar a API NVIDIA. "
                "Verifique a conexão e tente novamente; isso não indica chave inválida."
            ) from exc
        except httpx.HTTPError as exc:
            raise NvidiaConexaoError(
                f"Falha de conexão com a API NVIDIA ({type(exc).__name__}). "
                "Verifique a rede e tente novamente; isso não indica chave inválida."
            ) from exc

        if response.status_code != 200:
            raise _erro_http_nvidia(response)

        try:
            dados = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise NvidiaRespostaInvalidaError(
                "Resposta inválida da API NVIDIA: formato JSON inválido."
            ) from exc
        items = dados.get("data") if isinstance(dados, dict) else None
        if not isinstance(items, list):
            raise NvidiaRespostaInvalidaError("Resposta da listagem NVIDIA sem campo data válido.")
        return [item for item in items if isinstance(item, dict) and _modelo_formato_compativel(item.get("id"))]

    async def validar_modelo(self, modelo: str) -> bool:
        """Prova autorização e compatibilidade com Chat Completions, sem ferramentas."""
        if not _modelo_formato_compativel(modelo):
            return False
        try:
            async with asyncio.timeout(20):
                response = await self.cliente.post(NVIDIA_CHAT_ENDPOINT, json={
                    "model": modelo,
                    "messages": [{"role": "user", "content": "Reply OK."}],
                    "max_tokens": 1,
                    "stream": False,
                    "tools": [{"type": "function", "function": {"name": "tuxassist_probe", "description": "Probe tool support.", "parameters": {"type": "object", "properties": {}}}}],
                    "tool_choice": "none",
                })
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise NvidiaTempoLimiteError(
                "Tempo limite excedido ao validar modelo na API NVIDIA.",
                status=None,
            ) from exc
        except httpx.HTTPError as exc:
            raise NvidiaConexaoError(
                f"Falha de conexão com a API NVIDIA ({type(exc).__name__}).",
                status=None,
            ) from exc

        if response.status_code in (200, 201):
            return True
        if response.status_code in (401, 403):
            raise _erro_http_nvidia(response)
        if response.status_code == 429:
            raise _erro_http_nvidia(response)
        if response.status_code >= 500:
            raise _erro_http_nvidia(response)
        return False

    async def descobrir_modelos_disponiveis(self) -> List[str]:
        """Lista e valida os modelos autorizados para chat na conta desta chave."""
        catalogo = await self.listar_modelos_catalogo()
        catalogo_ids = list(dict.fromkeys(
            item["id"] for item in catalogo
            if item.get("deprecated") is not True
            and str(item.get("status", "")).lower() not in ("deprecated", "disabled", "unavailable")
        ))
        if not catalogo_ids:
            return []
        sem = asyncio.Semaphore(6)
        erros: List[NvidiaErro] = []

        async def probe(modelo):
            async with sem:
                try:
                    return modelo if await self.validar_modelo(modelo) else None
                except NvidiaErro as exc:
                    erros.append(exc)
                    return None

        validos = [modelo for modelo in await asyncio.gather(*(probe(m) for m in catalogo_ids)) if modelo]
        if validos:
            return validos
        # Nenhum modelo passou no probe: se houve falha tipada (auth, 429, 5xx,
        # timeout/rede), propaga o diagnóstico real em vez de fingir catálogo vazio.
        if erros:
            prioridade = (
                NvidiaAutenticacaoError,
                NvidiaLimiteRequisicoesError,
                NvidiaTempoLimiteError,
                NvidiaServicoIndisponivelError,
                NvidiaConexaoError,
            )
            for tipo in prioridade:
                for erro in erros:
                    if isinstance(erro, tipo):
                        raise erro
            raise erros[0]
        return []

    async def fechar(self):
        """fechar cliente HTTP."""
        await self.cliente.aclose()


def _converter_resposta_nvidia_para_openai(dados: Dict[str, Any]) -> Dict[str, Any]:
    """converter resposta NVIDIA para formato compatível com OpenAI.

    adaptado do formato de resposta da API NVIDIA para compatibilidade com OpenAI.
    assumindo formato compatível com OpenAI baseado na implementação web existente.
    """
    # se já estiver no formato OpenAI, retornar como está
    if 'choices' in dados and isinstance(dados['choices'], list):
        return dados

    # converter formato NVIDIA para OpenAI
    choices = []
    for escolha in dados.get('choices', []):
        mensagem = escolha.get('message', {})
        choices.append({
            'index': escolha.get('index', 0),
            'message': {
                'role': mensagem.get('role', 'assistant'),
                'content': mensagem.get('content', ''),
                'tool_calls': mensagem.get('tool_calls', [])
            },
            'finish_reason': escolha.get('finish_reason', 'stop'),
            'logprobs': escolha.get('logprobs')
        })

    # estrutura de uso da NVIDIA para OpenAI
    uso = dados.get('usage', {})

    return {
        'id': dados.get('id', f'chatcmpl-{datetime.now().timestamp()}'),
        'object': 'chat.completion',
        'created': int(datetime.now().timestamp()),
        'model': dados.get('model', ''),
        'choices': choices,
        'usage': {
            'prompt_tokens': uso.get('prompt_tokens', 0),
            'completion_tokens': uso.get('completion_tokens', 0),
            'total_tokens': uso.get('total_tokens', 0)
        },
        'system_fingerprint': dados.get('system_fingerprint'),
    }


async def _enviar_mensagens_para_nvidia(
    chave_api: str,
    mensagens: List[Dict[str, str]],
    modelo: str = "",
    **kwargs
) -> Dict[str, Any]:
    """helper para enviar mensagens para API NVIDIA.

    compatível com interface do sistema OpenAI existente.
    """
    async with NvidiaApiClient(chave_api, modelo) as cliente:
        return await cliente.chat_completions_create(mensagens, **kwargs)


def modelos_atuais_padrao() -> set:
    """Não mantém catálogo estático; IDs só vêm da descoberta remota validada."""
    return set()


def eh_modelo_eol(modelo: str) -> bool:
    return False


def validar_modelo_disponivel(chave_api: str, modelo: str) -> Tuple[bool, str]:
    if not _modelo_formato_compativel(modelo):
        return False, "identificador de modelo inválido"
    return False, "validação requer chamada assíncrona à API NVIDIA"
