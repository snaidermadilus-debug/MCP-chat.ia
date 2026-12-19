"""Cliente de alto nível para modelos NVIDIA descobertos e validados."""
from typing import Dict, List, Optional, Any
from nvidia_auth import NVIDIA_MODELO_PREFERIDO
from nvidia_utils import NvidiaApiClient


def _selecionar_modelo_nvidia(modelos: List[str], atual: str = "") -> str:
    """Seleciona ID exato descoberto, preservando o Nemotron 3.5 Super VL quando disponível."""
    if atual and atual in modelos:
        return atual
    if NVIDIA_MODELO_PREFERIDO in modelos:
        return NVIDIA_MODELO_PREFERIDO
    return modelos[0] if modelos else ""


class NvidiaEngine:
    def __init__(self, api_key: str, modelo: str = ""):
        self.api_key = api_key
        self.modelo = modelo
        self._cliente = NvidiaApiClient(api_key, modelo)
        self._modelos_cache: List[str] = []

    async def inicializar_com_descoberta(self) -> str:
        from nvidia_auth import normalizar_chave_nvidia, validar_chave_nvidia
        self.api_key = normalizar_chave_nvidia(self.api_key)
        valido, erro = validar_chave_nvidia(self.api_key)
        if not valido:
            raise ValueError(erro)
        self._modelos_cache = await self._cliente.descobrir_modelos_disponiveis()
        if not self._modelos_cache:
            raise RuntimeError("Nenhum modelo NVIDIA acessível foi descoberto.")
        self.modelo = _selecionar_modelo_nvidia(self._modelos_cache, self.modelo)
        self._cliente.modelo = self.modelo
        return self.modelo

    async def atualizar_modelos(self) -> List[str]:
        self._modelos_cache = await self._cliente.descobrir_modelos_disponiveis()
        self.modelo = _selecionar_modelo_nvidia(self._modelos_cache, self.modelo)
        self._cliente.modelo = self.modelo
        return list(self._modelos_cache)

    async def conversar(self, mensagens: List[Dict[str, str]], ao_pedaco=None, timeout: Optional[float] = None) -> Dict[str, Any]:
        if not self.modelo or self.modelo not in self._modelos_cache:
            await self.atualizar_modelos()
        if not self.modelo:
            raise RuntimeError("Nenhum modelo NVIDIA validado está disponível.")
        return await self._cliente.chat_completions_create(mensagens=mensagens, stream=False)

    async def fechar(self):
        await self._cliente.fechar()
