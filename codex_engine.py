"""Integra o Codex App Server autenticado pela conta ChatGPT do Codex CLI."""
import atexit
import asyncio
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


class CodexAppServer:
    def __init__(self, executable=None):
        self.executable = executable or shutil.which("codex")
        self.process = None
        self.messages = queue.Queue()
        self._write_lock = threading.Lock()
        self._request_lock = threading.RLock()
        self._next_id = 1
        self.thread_id = None
        self.account = None
        self.models = []
        self._reader = None

    def _read_stdout(self):
        try:
            for line in self.process.stdout:
                try:
                    self.messages.put(json.loads(line))
                except (json.JSONDecodeError, TypeError):
                    continue
        finally:
            self.messages.put({"_eof": True})

    def _start_process(self):
        if self.process and self.process.poll() is None:
            return
        if not self.executable:
            raise CodexEngineError(
                "Não encontrei o Codex CLI. Instale o Codex no Termux e execute `codex login` primeiro."
            )
        try:
            self.messages = queue.Queue()
            self.process = subprocess.Popen(
                [self.executable, "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as exc:
            raise CodexEngineError(f"Não consegui iniciar o Codex App Server: {exc}") from exc
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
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
            raise CodexEngineError("O Codex App Server encerrou a conexão inesperadamente.")
        return message

    def _wait_for_id(self, request_id, timeout=60):
        deadline = time.monotonic() + timeout
        while True:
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

    def conectar(self, abrir_url=None, aguardar_codigo=None):
        """Inicia o servidor, completa login gerenciado se necessário e lista modelos."""
        with self._request_lock:
            self._start_process()
            info = self._request("account/read", {"refreshToken": True})
            conta = info.get("account") or {}
            if conta.get("type") != "chatgpt":
                self._login_chatgpt(abrir_url, aguardar_codigo)
                info = self._request("account/read", {"refreshToken": True})
                conta = info.get("account") or {}
            if conta.get("type") != "chatgpt":
                raise CodexEngineError(
                    "O Codex não confirmou o login da conta ChatGPT. Rode `codex login` no Termux e tente outra vez."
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

    def _login_chatgpt(self, abrir_url, aguardar_codigo):
        result = self._request("account/login/start", {"type": "chatgptDeviceCode"})
        login_id = result.get("loginId")
        verification_url = result.get("verificationUrl")
        user_code = result.get("userCode")
        if not login_id or not verification_url or not user_code:
            raise CodexEngineError("O Codex não iniciou o login por código de dispositivo.")
        print("\nEntre na sua conta ChatGPT para autorizar o Codex:")
        print(f"  Endereço: {verification_url}")
        print(f"  Código:   {user_code}\n")
        if abrir_url:
            abrir_url(verification_url)
        else:
            try:
                webbrowser.open(verification_url)
            except Exception:
                pass
        if aguardar_codigo:
            aguardar_codigo()
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            message = self._get_message(max(0.05, deadline - time.monotonic()))
            if message.get("method") != "account/login/completed":
                continue
            params = message.get("params") or {}
            if params.get("loginId") != login_id:
                continue
            if not params.get("success"):
                raise CodexEngineError(params.get("error") or "O login ChatGPT não foi concluído.")
            return
        raise CodexEngineError("Tempo esgotado aguardando autorização do Codex.")

    def nova_conversa(self):
        self.thread_id = None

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

    async def responder(self, texto, modelo, esforco, cwd, instrucoes, ferramentas, executar_ferramenta, ao_pedaco=None):
        with self._request_lock:
            self._start_process()
            if not self.account:
                info = self._request("account/read", {"refreshToken": True})
                self.account = info.get("account") or {}
            if not self.thread_id:
                self._iniciar_thread(modelo, cwd, instrucoes, ferramentas)
            request_id = self._next_id
            self._next_id += 1
            self._send({
                "method": "turn/start",
                "id": request_id,
                "params": {
                    "threadId": self.thread_id,
                    "input": [{"type": "text", "text": texto}],
                    "model": modelo,
                    "effort": esforco,
                    "cwd": cwd,
                    "sandbox": "read-only",
                    "approvalPolicy": "never",
                },
            })
            deadline = time.monotonic() + 120
            ack = False
            while not ack:
                message = await asyncio.to_thread(self._get_message, max(0.05, deadline - time.monotonic()))
                if message.get("id") == request_id and "method" not in message:
                    if message.get("error"):
                        raise CodexEngineError(message["error"].get("message") or str(message["error"]))
                    ack = True
            deadline = time.monotonic() + 900
            texto_final = ""
            while time.monotonic() < deadline:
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
