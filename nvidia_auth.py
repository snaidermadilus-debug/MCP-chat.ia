"""Autenticação e descoberta de modelos da API oficial NVIDIA (API Catalog).

A NVIDIA não documenta um formato fixo (prefixo, alfabeto ou tamanho) para suas
API Keys; a documentação oficial apenas exige o cabeçalho
``Authorization: Bearer <chave>`` sobre HTTPS em
``https://integrate.api.nvidia.com/v1``. Portanto, não há validação local de
formato: apenas limpamos espaços/quebras externos e confirmamos a chave contra
o endpoint autenticado ``GET /v1/models``.
"""
import getpass
from typing import List, Tuple

NVIDIA_API_BASE = "https://integrate.api.nvidia.com/v1"
NVIDIA_MODELS_ENDPOINT = f"{NVIDIA_API_BASE}/models"
NVIDIA_CHAT_ENDPOINT = f"{NVIDIA_API_BASE}/chat/completions"

# ID exato do modelo NVIDIA Nemotron 3.5 Super VL 120B-A12B, conforme
# https://docs.api.nvidia.com/nim/reference/nvidia-nemotron-3_5-super-vl-120b-a12b-infer
NVIDIA_MODELO_PREFERIDO = "nvidia/nemotron-3.5-super-vl-120b-a12b"

_CARACTERES_EXTERNOS = " \t\r\n\v\f"


def normalizar_chave_nvidia(chave: str) -> str:
    """Remove apenas espaços/quebras de linha externos, sem alterar o miolo nem truncar."""
    if chave is None:
        return ""
    return str(chave).strip(_CARACTERES_EXTERNOS)


def validar_chave_nvidia(chave: str) -> Tuple[bool, str]:
    """Validação local mínima: apenas confirma que há uma chave não vazia.

    Não exige prefixo, alfabeto ou comprimento e nunca declara uma chave
    autêntica como inválida. A autenticidade só é atestada pela resposta real
    da API NVIDIA (ver ``validar_chave_nvidia_api``/``obter_modelos_disponiveis``).
    """
    chave = normalizar_chave_nvidia(chave)
    if not chave:
        return False, "chave API NVIDIA não pode estar vazia"
    return True, "chave API NVIDIA presente; autenticidade a confirmar pela API NVIDIA"


def solicitar_chave_nvidia_segura() -> str:
    """Solicita a chave sem eco no terminal e retorna a versão normalizada."""
    while True:
        chave = normalizar_chave_nvidia(getpass.getpass("\nDigite a chave API NVIDIA: "))
        valido, erro = validar_chave_nvidia(chave)
        if not valido:
            print(f"\nERRO: {erro}")
            continue
        if chave != normalizar_chave_nvidia(getpass.getpass("Confirme a chave: ")):
            print("\nERRO: as chaves não coincidem.")
            continue
        return chave


async def validar_chave_nvidia_api(chave_api: str) -> Tuple[bool, str]:
    """Valida a chave diretamente na NVIDIA via HTTPS (GET /v1/models).

    Diferencia autenticação/autorização (401/403), limite de requisições (429),
    indisponibilidade do serviço (5xx), timeout e falha de conexão.
    """
    from nvidia_utils import NvidiaApiClient, NvidiaErro
    chave = normalizar_chave_nvidia(chave_api)
    if not chave:
        return False, "chave API NVIDIA não pode estar vazia"
    try:
        async with NvidiaApiClient(chave) as cliente:
            await cliente.verificar_autenticacao()
        return True, "autenticação confirmada pela NVIDIA (HTTP 200)"
    except NvidiaErro as exc:
        return False, str(exc)


def extrair_id_seguro(chave: str) -> str:
    if not chave:
        return "[SEM_CHAVE]"
    return f"[{chave[:4]}...{chave[-4:]}]" if len(chave) > 12 else "[REDACTED]"


def eh_modelo_eol(modelo: str) -> bool:
    """EOL é decidido por resposta do serviço; não há catálogo local de IDs."""
    return False


def _modelo_formato_compativel(modelo: str) -> bool:
    """IDs de catálogo são opacos; somente exige ID não vazio e sintaticamente seguro."""
    return isinstance(modelo, str) and bool(modelo.strip()) and len(modelo) <= 256 and not any(c.isspace() for c in modelo)


async def obter_modelos_disponiveis(chave_api: str) -> List[str]:
    """Retorna IDs do catálogo que respondem a uma prova Chat Completions.

    A listagem (GET /v1/models com Authorization: Bearer) é a requisição de
    autenticação à NVIDIA; ela não prova suporte à operação, então cada ID
    passa por um probe curto. Erros são propagados de forma tipada, sem
    fallback inventado.
    """
    from nvidia_utils import NvidiaApiClient, NvidiaAutenticacaoError
    chave = normalizar_chave_nvidia(chave_api)
    if not chave:
        raise NvidiaAutenticacaoError("chave API NVIDIA não pode estar vazia")
    async with NvidiaApiClient(chave) as cliente:
        return await cliente.descobrir_modelos_disponiveis()


def validar_modelo_disponivel(chave_api: str, modelo: str) -> Tuple[bool, str]:
    if not _modelo_formato_compativel(modelo):
        return False, "identificador de modelo inválido"
    return False, "validação requer chamada assíncrona à API NVIDIA"
