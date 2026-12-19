"""Integra o Codex App Server autenticado pela conta ChatGPT do Codex CLI."""
import atexit
import asyncio
from collections import deque
import json
import queue
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser


class CodexEngineError(RuntimeError):
    """Falha ao iniciar, autenticar ou consultar o Codex App Server."""


def formatar_historico_para_input(historico, limite=10):
    """Serializa os últimos turnos para dentro do input do turn/start do Codex.

    O App Server mantém a thread, mas isso garante a continuidade mesmo se a
    thread for recriada (troca de modelo, logout ou reinício do processo).
    """
    linhas = []
    for mensagem in historico or []:
        if not isinstance(mensagem, dict):
            continue
        papel = mensagem.get("role")
        conteudo = mensagem.get("content")
        if papel in ("user", "assistant") and conteudo:
            rotulo = "Usuário" if papel == "user" else "Assistente"
            linhas.append(f"{rotulo}: {str(conteudo)[:1200]}")
    if not linhas:
        return ""
    return (
        "[Histórico recente da conversa — use-o para interpretar mensagens curtas, "
        "referências e erros de digitação; não peça ao usuário para repetir]\n"
        + "\n".join(linhas[-max(1, limite):])
        + "\n[/Fim do histórico]\n\n"
    )


class CodexAppServer:
    def __init__(self, executable=None):
        self.executable = executable or shutil.which("codex")
        self.process = None
        self._initialized = False
        self.messages = queue.Queue()
        self._write_lock = threading.Lock()
        self._request_lock = threading.RLock()
        self._async_lock = None
        self._async_lock_loop = None
        self._next_id = 1
        self.thread_id = None
        self._thread_instructions = None
        self.account = None
        self.models = []
        self._reader = None
        self._stderr_reader = None
        self._stderr_lines = deque(maxlen=20)

    def _read_stdout(self):
        try:
            for line in self.process.stdout:
                try:
                    self.messages.put(json.loads(line))
                except (json.JSONDecodeError, TypeError):
                    continue
        finally:
            self.messages.put({"_eof": True})

    def _read_stderr(self):
        try:
            if not self.process or not self.process.stderr:
                return
            for line in self.process.stderr:
                texto = line.strip()
                if texto:
                    self._stderr_lines.append(texto)
        except OSError:
            pass

    def _get_async_lock(self):
        loop = asyncio.get_running_loop()
        if self._async_lock is None or self._async_lock_loop is not loop:
            self._async_lock = asyncio.Lock()
            self._async_lock_loop = loop
        return self._async_lock

    def _start_process(self):
        if self.process and self.process.poll() is None and self._initialized:
            return
        if self.process and self.process.poll() is None:
            self.fechar()
        if not self.executable:
            raise CodexEngineError(
                "Não encontrei o Codex CLI. Instale o Codex no Termux e execute `codex login` primeiro."
            )
        self._initialized = False
        try:
            self.messages = queue.Queue()
            self._stderr_lines.clear()
            self.process = subprocess.Popen(
                [self.executable, "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as exc:
            self.process = None
            raise CodexEngineError(f"Não consegui iniciar o Codex App Server: {exc}") from exc
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_reader.start()
        try:
            self._send({
                "method": "initialize",
                "id": 0,
                "params": {
                    "clientInfo": {
                        "name": "tuxassist",
                        "title": "TuxAssist",
                        "version": "2.8.0",
                    },
                    "capabilities": {"experimentalApi": True},
                },
            })
            self._wait_for_id(0, timeout=30)
            self._send({"method": "initialized", "params": {}})
            self._initialized = True
        except Exception:
            self.fechar()
            raise

    def _send(self, payload):
        if not self.process or self.process.poll() is not None:
            raise CodexEngineError("O Codex App Server foi encerrado.")
        try:
            with self._write_lock:
                self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self.process.stdin.flush()
        except (OSError, BrokenPipeError) as exc:
            raise CodexEngineError("Perdi a conexão com o Codex App Server.") from exc

    def _get_message(self, timeout):
        try:
            message = self.messages.get(timeout=timeout)
        except queue.Empty as exc:
            raise CodexEngineError("O Codex App Server demorou demais para responder.") from exc
        if message.get("_eof"):
            detalhe = " | ".join(list(self._stderr_lines)[-3:])
            sufixo = f" ({detalhe})" if detalhe else ""
            raise CodexEngineError(f"O Codex App Server encerrou a conexão inesperadamente{sufixo}.")
        return message

    def _wait_for_id(self, request_id, timeout=60):
        deadline = time.monotonic() + timeout
        while True:
            if time.monotonic() >= deadline:
                raise CodexEngineError("O Codex App Server demorou demais para responder.")
            message = self._get_message(max(0.05, deadline - time.monotonic()))
            if message.get("id") != request_id or "method" in message:
                continue
            if message.get("error"):
                error = message["error"]
                raise CodexEngineError(error.get("message") or str(error))
            return message.get("result") or {}

    def _request(self, method, params=None, timeout=60):
        request_id = self._next_id
        self._next_id += 1
        self._send({"method": method, "id": request_id, "params": params or {}})
        return self._wait_for_id(request_id, timeout)

    def conectar(self, abrir_url=None):
        """Inicia o servidor, completa login gerenciado se necessário e lista modelos."""
        with self._request_lock:
            self._start_process()
            info = self._request("account/read", {"refreshToken": True})
            conta = info.get("account") or {}
            if conta.get("type") != "chatgpt":
                self._login_chatgpt(abrir_url)
                conta = self._conta_apos_login()
            if conta.get("type") != "chatgpt":
                raise CodexEngineError(
                    "O Codex não confirmou o login da conta ChatGPT. Verifique se a conta "
                    "tem acesso ao Codex, rode `codex login` no Termux e tente outra vez."
                )
            self.account = conta
            catalogo = self._request("model/list", {"limit": 100, "includeHidden": False}, timeout=60)
            self.models = [
                {
                    "slug": item.get("id") or item.get("model"),
                    "display_name": item.get("displayName") or item.get("id") or item.get("model"),
                    "efforts": [
                        entry.get("reasoningEffort") for entry in item.get("supportedReasoningEfforts", [])
                        if entry.get("reasoningEffort")
                    ],
                    "default": bool(item.get("isDefault")),
                }
                for item in catalogo.get("data", [])
                if isinstance(item, dict) and not item.get("hidden") and (item.get("id") or item.get("model"))
            ]
            if not self.models:
                raise CodexEngineError("O Codex não retornou modelos disponíveis para esta conta.")
            return self.account, self.models

    def _conta_apos_login(self, tentativas=3):
        """Relê a conta após o login; o servidor pode gravar a sessão com um pequeno atraso."""
        conta = {}
        for tentativa in range(tentativas):
            info = self._request("account/read", {"refreshToken": True})
            conta = info.get("account") or {}
            if conta.get("type") == "chatgpt":
                break
            if tentativa + 1 < tentativas:
                time.sleep(1)
        return conta

    def _abrir_url(self, abrir_url, url):
        if abrir_url:
            try:
                if abrir_url(url):
                    return
            except Exception:
                pass
            print("Não consegui abrir o navegador automaticamente. Abra o endereço acima manualmente.")
            return
        try:
            webbrowser.open(url)
        except Exception:
            print("Não consegui abrir o navegador automaticamente. Abra o endereço acima manualmente.")

    def _login_chatgpt(self, abrir_url):
        """Inicia o login da conta ChatGPT e espera a autorização feita no navegador."""
        try:
            result = self._request("account/login/start", {"type": "chatgptDeviceCode"})
        except CodexEngineError as erro_codigo:
            # Fallback para o login OAuth padrão do Codex pelo navegador.
            try:
                result = self._request("account/login/start", {"type": "chatgpt"})
            except CodexEngineError:
                raise erro_codigo
            login_id = result.get("loginId")
            auth_url = result.get("authUrl")
            if not login_id or not auth_url:
                raise CodexEngineError("O Codex não iniciou o login pelo navegador.")
            print("\nEntre na sua conta ChatGPT para autorizar o Codex:")
            print(f"  Endereço: {auth_url}\n")
            self._abrir_url(abrir_url, auth_url)
            self._aguardar_login(login_id)
            return

        login_id = result.get("loginId")
        verification_url = result.get("verificationUrl")
        user_code = result.get("userCode")
        if not login_id or not verification_url or not user_code:
            raise CodexEngineError("O Codex não iniciou o login por código de dispositivo.")
        print("\nEntre na sua conta ChatGPT para autorizar o Codex:")
        print(f"  Endereço: {verification_url}")
        print(f"  Código:   {user_code}")
        print("  Digite o código na página, aprove o acesso e volte; não precisa pressionar nada.\n")
        self._abrir_url(abrir_url, verification_url)
        self._aguardar_login(login_id)

    def _aguardar_login(self, login_id, timeout=600):
        """Espera a notificação account/login/completed do login iniciado."""
        concluido = False
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                message = self._get_message(max(0.05, deadline - time.monotonic()))
                if message.get("method") != "account/login/completed":
                    continue
                params = message.get("params") or {}
                evento_id = params.get("loginId")
                if evento_id is not None and evento_id != login_id:
                    continue
                if not params.get("success"):
                    raise CodexEngineError(
                        params.get("error") or "O login ChatGPT não foi concluído."
                    )
                concluido = True
                return
            raise CodexEngineError(
                "Tempo esgotado aguardando a autorização do Codex. Tente novamente; "
                "se o problema continuar, rode `codex login` no Termux."
            )
        finally:
            if not concluido:
                try:
                    self._request("account/login/cancel", {"loginId": login_id}, timeout=10)
                except CodexEngineError:
                    pass

    def nova_conversa(self):
        self.thread_id = None
        self._thread_instructions = None

    def _iniciar_thread(self, modelo, cwd, instrucoes, ferramentas):
        result = self._request("thread/start", {
            "model": modelo,
            "cwd": cwd,
            "ephemeral": True,
            "baseInstructions": instrucoes,
            "dynamicTools": ferramentas,
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "serviceName": "tuxassist",
        }, timeout=90)
        thread = result.get("thread") or {}
        if not thread.get("id"):
            raise CodexEngineError("O Codex não retornou um identificador de conversa.")
        self.thread_id = thread["id"]
        self._thread_instructions = instrucoes

    async def responder(self, texto, modelo, esforco, cwd, instrucoes, ferramentas, executar_ferramenta, ao_pedaco=None, historico=None):
        async with self._get_async_lock():
            await asyncio.to_thread(self._start_process)
            if not self.account:
                info = await asyncio.to_thread(self._request, "account/read", {"refreshToken": True})
                self.account = info.get("account") or {}
            if self._thread_instructions is not None and self._thread_instructions != instrucoes:
                self.thread_id = None
            if not self.thread_id:
                await asyncio.to_thread(self._iniciar_thread, modelo, cwd, instrucoes, ferramentas)
            request_id = self._next_id
            self._next_id += 1
            texto_entrada = formatar_historico_para_input(historico) + texto
            await asyncio.to_thread(self._send, {
                "method": "turn/start",
                "id": request_id,
                "params": {
                    "threadId": self.thread_id,
                    "input": [{"type": "text", "text": texto_entrada}],
                    "model": modelo,
                    "effort": esforco,
                    "cwd": cwd,
                    "approvalPolicy": "never",
                },
            })
            deadline = time.monotonic() + 120
            ack = False
            pendentes = []
            while not ack:
                if time.monotonic() >= deadline:
                    raise CodexEngineError("O Codex App Server demorou demais para confirmar o pedido.")
                message = await asyncio.to_thread(self._get_message, max(0.05, deadline - time.monotonic()))
                if message.get("id") == request_id and "method" not in message:
                    if message.get("error"):
                        raise CodexEngineError(message["error"].get("message") or str(message["error"]))
                    ack = True
                else:
                    pendentes.append(message)
            deadline = time.monotonic() + 900
            texto_final = ""
            while time.monotonic() < deadline:
                if pendentes:
                    message = pendentes.pop(0)
                else:
                    message = await asyncio.to_thread(self._get_message, max(0.05, deadline - time.monotonic()))
                method = message.get("method")
                params = message.get("params") or {}
                if method == "item/agentMessage/delta":
                    delta = params.get("delta", "")
                    if delta:
                        texto_final += delta
                        if ao_pedaco:
                            ao_pedaco(delta)
                elif method == "item/tool/call":
                    await self._responder_chamada_ferramenta(message, executar_ferramenta)
                elif method == "turn/completed":
                    turn = params.get("turn") or {}
                    if turn.get("id") is None and params.get("threadId") != self.thread_id:
                        continue
                    if turn.get("status") != "completed":
                        erro = turn.get("error") or {}
                        raise CodexEngineError(erro.get("message") or f"Turno Codex terminou com status {turn.get('status')}.")
                    return texto_final, []
                elif message.get("id") == request_id and message.get("error"):
                    raise CodexEngineError(message["error"].get("message") or str(message["error"]))
            raise CodexEngineError("O Codex não concluiu a resposta dentro do limite de tempo.")

    async def _responder_chamada_ferramenta(self, message, executar_ferramenta):
        params = message.get("params") or {}
        try:
            resultado = await executar_ferramenta(params.get("tool", ""), params.get("arguments") or {})
            success = True
        except Exception as exc:
            resultado = f"Erro ao executar a ferramenta: {exc}"
            success = False
        self._send({
            "id": message["id"],
            "result": {
                "contentItems": [{"type": "inputText", "text": str(resultado)}],
                "success": success,
            },
        })

    def fechar(self):
        process = self.process
        self.process = None
        self._initialized = False
        if process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass


ENGINE = CodexAppServer()
atexit.register(ENGINE.fechar)
