"""Estado de tarefa pequeno e persistente; nunca guarda transcrições nem credenciais."""
import json
import os
import re
import threading
from datetime import datetime, timezone


_SEGREDOS = re.compile(
    r"(?i)(api[_-]?key|client[_-]?secret|password|passwd|senha|access[_-]?token|refresh[_-]?token|token|secret|secret[_-]?key|authorization|cookie|bearer)(\s*[:=]\s*)[^\s,;]+"
)


def _limpar(valor, limite=500):
    texto = _SEGREDOS.sub(r"\1\2[redigido]", str(valor or ""))
    texto = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{25,})\b", "[redigido]", texto)
    return texto[:limite]


class ContextoTuxAssist:
    """Mantém CWD, projeto, arquivo ativo, tarefa e operações recentes."""

    def __init__(self, caminho, cwd, session_home=None):
        self.caminho = caminho
        self._lock = threading.RLock()
        # Autorizações concedidas para uma análise valem só nesta sessão e nunca são salvas.
        self.raizes_temporarias_leitura = []
        self.estado = {
            "cwd": os.path.realpath(cwd), "projeto": os.path.realpath(cwd),
            "session_home": os.path.realpath(session_home or cwd),
            "arquivo_ativo": "", "tarefa": "", "tarefa_anterior": "",
            "pendencias": [], "operacoes": [],
            "pastas_listadas": [], "raizes_autorizadas": [],
        }
        self.carregar()
        self.definir_cwd(cwd, persistir=False)

    def carregar(self):
        try:
            with open(self.caminho, encoding="utf-8") as f:
                salvo = json.load(f)
            for campo in ("cwd", "projeto", "arquivo_ativo", "tarefa", "tarefa_anterior"):
                if isinstance(salvo.get(campo), str):
                    self.estado[campo] = _limpar(salvo[campo], 1000)
            self.estado["pendencias"] = [_limpar(x, 300) for x in salvo.get("pendencias", []) if isinstance(x, str)][:10]
            self.estado["operacoes"] = [
                {"ferramenta": _limpar(x.get("ferramenta", ""), 80), "resumo": _limpar(x.get("resumo", ""), 240)}
                for x in salvo.get("operacoes", [])[-12:] if isinstance(x, dict)
            ]
            self.estado["pastas_listadas"] = [_limpar(x, 1000) for x in salvo.get("pastas_listadas", []) if isinstance(x, str)][-20:]
            self.estado["raizes_autorizadas"] = [_limpar(x, 1000) for x in salvo.get("raizes_autorizadas", []) if isinstance(x, str)][-20:]
        except (OSError, ValueError, TypeError):
            pass

    def salvar(self):
        pasta = os.path.dirname(self.caminho)
        os.makedirs(pasta, exist_ok=True)
        tmp = f"{self.caminho}.tmp.{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.estado, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.caminho)
            try:
                os.chmod(self.caminho, 0o600)
            except OSError:
                pass
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    def definir_cwd(self, caminho, persistir=True):
        caminho = os.path.realpath(os.path.expanduser(caminho))
        if not os.path.isdir(caminho):
            raise ValueError(f"Diretório inválido: {caminho}")
        with self._lock:
            self.estado["cwd"] = caminho
            if not self.estado.get("projeto"):
                self.estado["projeto"] = caminho
            if persistir:
                self.salvar()

    def definir_projeto(self, caminho, persistir=True):
        caminho = os.path.realpath(os.path.expanduser(caminho))
        if not os.path.isdir(caminho):
            raise ValueError(f"Raiz do projeto inválida: {caminho}")
        with self._lock:
            self.estado["projeto"] = caminho
            if persistir:
                self.salvar()

    def definir_raizes_autorizadas(self, raizes, persistir=True):
        limpas = list(dict.fromkeys(os.path.realpath(os.path.expanduser(r)) for r in raizes if isinstance(r, str)))
        with self._lock:
            self.estado["raizes_autorizadas"] = limpas[:20]
            if persistir:
                self.salvar()

    def adicionar_raiz_temporaria_leitura(self, raiz):
        raiz = os.path.realpath(os.path.expanduser(raiz))
        with self._lock:
            if raiz not in self.raizes_temporarias_leitura:
                self.raizes_temporarias_leitura.append(raiz)

    def registrar_pedido(self, pedido):
        pedido = _limpar(pedido, 500)
        if (not pedido or "[redigido]" in pedido.lower()
                or re.search(r"(?i)\b(?:senha|password|token|secret|api.?key|credential|cookie|chave privada)\b", pedido)):
            return
        with self._lock:
            anterior = self.estado.get("tarefa", "")
            if anterior and anterior != pedido:
                self.estado["tarefa_anterior"] = anterior
            self.estado["tarefa"] = pedido
            self.salvar()

    def registrar_operacao(self, ferramenta, resumo, arquivo=""):
        with self._lock:
            self.estado["operacoes"].append({"ferramenta": _limpar(ferramenta, 80), "resumo": _limpar(resumo, 240)})
            self.estado["operacoes"] = self.estado["operacoes"][-12:]
            if arquivo:
                self.estado["arquivo_ativo"] = _limpar(arquivo, 1000)
            self.salvar()

    def registrar_pastas_listadas(self, resultado):
        """Guarda somente caminhos de diretórios existentes, nunca a saída completa."""
        with self._lock:
            for linha in str(resultado).splitlines():
                if linha.startswith("[DIR]"):
                    relativo = linha.split(None, 1)[-1].rstrip("/")
                    caminho = os.path.realpath(os.path.join(self.estado["cwd"], relativo))
                    if os.path.isdir(caminho):
                        self.estado["pastas_listadas"].append(caminho)
            self.estado["pastas_listadas"] = list(dict.fromkeys(self.estado["pastas_listadas"]))[-20:]
            self.salvar()

    def registrar_listagem_local(self, caminho=None):
        caminho = os.path.realpath(caminho or self.estado["cwd"])
        if not os.path.isdir(caminho):
            return
        with self._lock:
            for nome in os.listdir(caminho):
                alvo = os.path.join(caminho, nome)
                if os.path.isdir(alvo):
                    self.estado["pastas_listadas"].append(os.path.realpath(alvo))
            self.estado["pastas_listadas"] = list(dict.fromkeys(self.estado["pastas_listadas"]))[-20:]
            self.salvar()

    def prompt(self):
        with self._lock:
            s = self.estado
            operacoes = "; ".join(f"{x['ferramenta']}: {x['resumo']}" for x in s["operacoes"][-5:]) or "nenhuma"
            return (
                "\n\nESTADO OPERACIONAL ATUAL (fonte de verdade; atualize após ferramentas):\n"
                f"- Diretório de trabalho: {s['cwd']}\n- Projeto: {s['projeto']}\n"
                f"- SESSION_HOME: {s['session_home']}\n"
                f"- ALLOWED_ROOTS: {', '.join(dict.fromkeys(s['raizes_autorizadas'] + self.raizes_temporarias_leitura)) or s['projeto']}\n"
                f"- Arquivo ativo: {s['arquivo_ativo'] or 'nenhum identificado'}\n"
                f"- Tarefa mais recente: {s['tarefa'] or 'nenhuma'}\n"
                f"- Tarefa anterior: {s.get('tarefa_anterior') or 'nenhuma'}\n- Operações recentes: {operacoes}\n"
                "Mantenha continuidade com este estado. Não diga que mudou de diretório sem usar a ferramenta ou confirmar a mudança. "
                "Use caminhos relativos ao diretório atual quando o usuário disser aqui/essa pasta. Após uma falha, leia o erro e diagnostique antes de tentar outra vez. "
                "Mensagens curtas ou com erros de digitação devem ser interpretadas com a tarefa anterior e o histórico da conversa, sem pedir para o usuário repetir."
            )
