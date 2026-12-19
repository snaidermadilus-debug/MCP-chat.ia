"""OAuth local oficial Sign in with ChatGPT para clientes open-source."""
import base64
import hashlib
import http.server
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
except ImportError:  # pragma: no cover - Termux instala cryptography nos requisitos
    hashes = padding = rsa = None


AUTH_URL = "https://auth.openai.com/api/accounts/authorize"
TOKEN_URL = "https://auth.openai.com/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".tuxassist")
AUTH_FILE = os.path.join(CONFIG_DIR, "chatgpt_auth.json")
APP_NAME = "TuxAssist"
_LOCK = threading.RLock()


class ChatGPTAuthError(RuntimeError):
    """Falha de autenticação ou de autorização da conta ChatGPT."""


def _b64url(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def gerar_pkce():
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _json_dict(bruto, contexto):
    try:
        dados = json.loads(bruto) if bruto.strip() else {}
    except ValueError as exc:
        raise ChatGPTAuthError(f"{contexto}: resposta JSON inválida.") from exc
    if not isinstance(dados, dict):
        raise ChatGPTAuthError(f"{contexto}: resposta JSON inesperada.")
    return dados


def _get_json(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            bruto = response.read().decode("utf-8")
            return _json_dict(bruto, "OpenAI")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ChatGPTAuthError(f"OpenAI retornou HTTP {exc.code}: {detail[:400]}") from exc
    except (urllib.error.URLError, TimeoutError, UnicodeDecodeError) as exc:
        raise ChatGPTAuthError(f"Falha de conexão com OpenAI: {exc}") from exc


def _post_form(url, values):
    data = urllib.parse.urlencode(values).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            bruto = response.read().decode("utf-8")
            return _json_dict(bruto, "OpenAI")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ChatGPTAuthError(f"OpenAI recusou a autenticação (HTTP {exc.code}): {detail[:400]}") from exc
    except (urllib.error.URLError, TimeoutError, UnicodeDecodeError) as exc:
        raise ChatGPTAuthError(f"Falha de conexão com OpenAI: {exc}") from exc


def _salvar(credencial):
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    try:
        os.chmod(CONFIG_DIR, 0o700)
    except OSError:
        pass
    import tempfile
    fd, temporario = tempfile.mkstemp(prefix=".chatgpt_auth.", suffix=".tmp", dir=CONFIG_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
            json.dump(credencial, arquivo, ensure_ascii=False)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, AUTH_FILE)
        os.chmod(AUTH_FILE, 0o600)
    except Exception:
        try:
            os.remove(temporario)
        except OSError:
            pass
        raise


_CAMPOS_TEXTO_CREDENCIAL = (
    "client_id", "ext_agent_host_id", "issuer", "subject", "email", "id_token",
    "access_token", "refresh_token", "token_type",
)


def carregar():
    try:
        with open(AUTH_FILE, encoding="utf-8") as arquivo:
            credencial = json.load(arquivo)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise ChatGPTAuthError(f"O arquivo de login ChatGPT está ilegível: {AUTH_FILE}")
    if not isinstance(credencial, dict):
        raise ChatGPTAuthError(f"O arquivo de login ChatGPT está inválido: {AUTH_FILE}")
    for campo in _CAMPOS_TEXTO_CREDENCIAL:
        valor = credencial.get(campo)
        if valor is not None and not isinstance(valor, str):
            raise ChatGPTAuthError(f"O arquivo de login ChatGPT está inválido ({campo}): {AUTH_FILE}")
    if credencial.get("expires_at") is not None:
        try:
            float(credencial["expires_at"])
        except (TypeError, ValueError):
            raise ChatGPTAuthError(f"O arquivo de login ChatGPT está inválido (expires_at): {AUTH_FILE}")
    if not (credencial.get("client_id") or credencial.get("ext_agent_host_id")):
        return None
    return credencial


def conectado():
    """Indica uma sessão completa (um host_id sozinho só marca login iniciado)."""
    credencial = carregar()
    return bool(credencial and credencial.get("client_id") and
                (credencial.get("access_token") or credencial.get("refresh_token")))


def _decodificar_segmento(texto):
    return json.loads(base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4)))


def validar_id_token(id_token, nonce, client_id, discovery=None):
    """Valida assinatura RS256 e os claims OIDC exigidos pelo fluxo oficial."""
    if not all((hashes, padding, rsa)):
        raise ChatGPTAuthError("Para validar o login instale a dependência cryptography (pkg install python-cryptography).")
    discovery = discovery or _get_json("https://auth.openai.com/.well-known/openid-configuration")
    try:
        cabecalho_b64, claims_b64, assinatura_b64 = id_token.split(".")
        header = _decodificar_segmento(cabecalho_b64)
        claims = _decodificar_segmento(claims_b64)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise ChatGPTAuthError("O ID token usou uma assinatura não suportada.")
        jwks = _get_json(discovery["jwks_uri"])
        jwk = next((item for item in jwks.get("keys", []) if item.get("kid") == header["kid"]), None)
        if not jwk or jwk.get("kty") != "RSA":
            raise ChatGPTAuthError("Não encontrei a chave pública para validar o ID token.")
        n = int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "=" * (-len(jwk["n"]) % 4)), "big")
        e = int.from_bytes(base64.urlsafe_b64decode(jwk["e"] + "=" * (-len(jwk["e"]) % 4)), "big")
        public_key = rsa.RSAPublicNumbers(e, n).public_key()
        signed = f"{cabecalho_b64}.{claims_b64}".encode("ascii")
        signature = base64.urlsafe_b64decode(assinatura_b64 + "=" * (-len(assinatura_b64) % 4))
        public_key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except ChatGPTAuthError:
        raise
    except Exception as exc:
        raise ChatGPTAuthError("Não consegui validar a assinatura do ID token do ChatGPT.") from exc

    issuer = discovery.get("issuer", "https://auth.openai.com")
    if claims.get("iss", "").rstrip("/") != issuer.rstrip("/"):
        raise ChatGPTAuthError("O emissor do ID token não corresponde ao OpenAI.")
    audiences = claims.get("aud", [])
    if isinstance(audiences, str):
        audiences = [audiences]
    if client_id not in audiences:
        raise ChatGPTAuthError("O ID token não foi emitido para este cadastro do TuxAssist.")
    if claims.get("nonce") != nonce:
        raise ChatGPTAuthError("O nonce do ID token não corresponde a esta tentativa de login.")
    if not claims.get("sub") or float(claims.get("exp", 0)) <= time.time():
        raise ChatGPTAuthError("O ID token expirou ou não identifica a conta.")
    return claims


def _abrir_navegador(url):
    termux_open = shutil.which("termux-open-url")
    if termux_open:
        try:
            subprocess.Popen([termux_open, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def iniciar_login(_repeticao_invalid_grant=False):
    """Executa OAuth com PKCE via navegador do sistema e callback loopback."""
    anterior = carregar()
    host_id = (anterior or {}).get("ext_agent_host_id") or f"urn:uuid:{uuid.uuid4()}"
    if not (anterior or {}).get("ext_agent_host_id"):
        _salvar({"ext_agent_host_id": host_id})
    issued_client_id = (anterior or {}).get("client_id")
    client_id = issued_client_id or "dynamic_agent_client"
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier, challenge = gerar_pkce()
    resultado = {}
    concluido = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path != "/auth/callback":
                self.send_error(404)
                return
            resultado.update({k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items() if v})
            body = ("<html><meta charset='utf-8'><title>TuxAssist</title>"
                    "<h2>Login recebido. Pode voltar ao TuxAssist.</h2></html>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            concluido.set()

        def log_message(self, *_args):
            return

    listener = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
    listener.timeout = 1
    redirect_uri = f"http://127.0.0.1:{listener.server_address[1]}/auth/callback"
    query = {
        "client_id": client_id,
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPE,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if not issued_client_id:
        query["agent_name_hint"] = APP_NAME
    elif anterior.get("id_token"):
        query["id_token_hint"] = anterior["id_token"]
    if anterior and anterior.get("email"):
        query["login_hint"] = anterior["email"]
    authorization_url = f"{AUTH_URL}?{urllib.parse.urlencode(query)}"

    print("\nAbrindo o navegador para entrar na sua conta ChatGPT…")
    if not _abrir_navegador(authorization_url):
        print("Não consegui abrir o navegador automaticamente. Abra este endereço no navegador do aparelho:")
        print(authorization_url)
    print("Aguardando a autorização do ChatGPT (até 5 minutos)…")
    deadline = time.monotonic() + 300
    try:
        while not concluido.is_set() and time.monotonic() < deadline:
            listener.handle_request()
    finally:
        listener.server_close()
    if not concluido.is_set():
        raise ChatGPTAuthError("O login não voltou ao TuxAssist. Tente novamente e conclua a autorização no navegador.")
    if not secrets.compare_digest(resultado.get("state", ""), state):
        raise ChatGPTAuthError("A validação de segurança OAuth falhou (state diferente).")
    if resultado.get("error"):
        description = resultado.get("error_description", resultado["error"])
        raise ChatGPTAuthError(f"Login cancelado ou não autorizado: {description}")
    code = resultado.get("code")
    callback_client_id = resultado.get("client_id")
    if not code:
        raise ChatGPTAuthError("O retorno do navegador não incluiu código de autorização.")
    if issued_client_id:
        if callback_client_id and callback_client_id != issued_client_id:
            raise ChatGPTAuthError("A conta retornou outro cadastro OAuth; o login foi recusado por segurança.")
        token_client_id = issued_client_id
    else:
        token_client_id = callback_client_id
        if not token_client_id or token_client_id == "dynamic_agent_client":
            raise ChatGPTAuthError("O cadastro inicial do TuxAssist não foi concluído pelo ChatGPT.")

    # Guarde imediatamente o ID dinâmico emitido. Se o código inicial já tiver
    # expirado/ sido consumido, a próxima tentativa deve reautorizar com esse ID,
    # conforme o fluxo de cadastro de clientes OSS da OpenAI.
    if not issued_client_id:
        _salvar({"client_id": token_client_id, "ext_agent_host_id": host_id})
    try:
        token_data = _post_form(TOKEN_URL, {
            "grant_type": "authorization_code",
            "client_id": token_client_id,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
    except ChatGPTAuthError as erro:
        if not _repeticao_invalid_grant and "invalid_grant" in str(erro):
            print("\nO código de autorização não pôde ser trocado. Descartando-o e iniciando uma nova autorização…")
            return iniciar_login(_repeticao_invalid_grant=True)
        raise
    discovery = _get_json("https://auth.openai.com/.well-known/openid-configuration")
    id_token = token_data.get("id_token", "")
    claims = validar_id_token(id_token, nonce, token_client_id, discovery)
    if issued_client_id and anterior.get("subject") and claims["sub"] != anterior["subject"]:
        raise ChatGPTAuthError("O login retornou uma conta diferente da conta ChatGPT já conectada.")
    scopes = (token_data.get("scope") or "").split()
    if "chatgpt.tokens.use.direct" not in scopes:
        raise ChatGPTAuthError(
            "O login foi feito, mas o uso do plano ChatGPT não foi autorizado. "
            "Repita o login e aceite o compartilhamento de uso do plano com o TuxAssist."
        )
    if not token_data.get("access_token"):
        raise ChatGPTAuthError("O ChatGPT não retornou um token de acesso.")
    credencial = {
        "client_id": token_client_id,
        "ext_agent_host_id": host_id,
        "issuer": discovery.get("issuer", "https://auth.openai.com"),
        "subject": claims["sub"],
        "email": claims.get("email", ""),
        "id_token": id_token,
        "access_token": token_data["access_token"],
        "refresh_token": token_data.get("refresh_token", ""),
        "token_type": token_data.get("token_type", "Bearer"),
        "expires_at": time.time() + int(token_data.get("expires_in") or 3600),
        "scopes": scopes,
    }
    with _LOCK:
        _salvar(credencial)
    return credencial


def obter_access_token():
    """Retorna token válido e persiste rotação antes de sua expiração."""
    with _LOCK:
        credencial = carregar()
        if not credencial:
            raise ChatGPTAuthError("A conta ChatGPT não está conectada. Escolha OpenAI no menu para entrar.")
        try:
            expira_em = float(credencial.get("expires_at", 0) or 0)
        except (TypeError, ValueError):
            expira_em = 0
        access_token = credencial.get("access_token")
        if isinstance(access_token, str) and access_token and expira_em > time.time() + 90:
            return access_token
        refresh_token = credencial.get("refresh_token")
        client_id = credencial.get("client_id")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise ChatGPTAuthError("A sessão ChatGPT expirou. Escolha OpenAI no menu para entrar novamente.")
        if not isinstance(client_id, str) or not client_id:
            raise ChatGPTAuthError("O cadastro OAuth do ChatGPT está incompleto. Entre novamente na sua conta.")
        atualizado = _post_form(TOKEN_URL, {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
            "resource": RESOURCE,
        })
        novo_token = atualizado.get("access_token")
        if not isinstance(novo_token, str) or not novo_token:
            raise ChatGPTAuthError("OpenAI não retornou um token renovado. Entre novamente na sua conta.")
        credencial["access_token"] = novo_token
        novo_refresh = atualizado.get("refresh_token")
        credencial["refresh_token"] = novo_refresh if isinstance(novo_refresh, str) and novo_refresh else refresh_token
        try:
            expires_in = int(atualizado.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600
        credencial["expires_at"] = time.time() + max(60, expires_in)
        escopo = atualizado.get("scope")
        if isinstance(escopo, str) and escopo:
            credencial["scopes"] = escopo.split()
        _salvar(credencial)
        return credencial["access_token"]


def listar_modelos(access_token=None):
    token = access_token or obter_access_token()
    response = _get_json(f"{RESOURCE}/models", {"Authorization": f"Bearer {token}"})
    modelos = response.get("models", [])
    if not isinstance(modelos, list):
        raise ChatGPTAuthError("A OpenAI retornou uma lista de modelos inválida.")
    disponiveis = []
    for modelo in modelos:
        if not isinstance(modelo, dict) or modelo.get("visibility") != "list":
            continue
        slug = modelo.get("slug")
        if isinstance(slug, str) and slug:
            disponiveis.append({"slug": slug, "display_name": modelo.get("display_name") or slug})
    if not disponiveis:
        raise ChatGPTAuthError("Sua conta não retornou modelos disponíveis para o TuxAssist.")
    return disponiveis


def sair():
    """Revoga o refresh token remoto quando possível e remove a sessão local."""
    with _LOCK:
        credencial = carregar()
        if not credencial:
            return False
        revogado = True
        if credencial.get("refresh_token"):
            try:
                discovery = _get_json("https://auth.openai.com/.well-known/openid-configuration")
                _post_form(discovery["revocation_endpoint"], {
                    "token": credencial["refresh_token"],
                    "token_type_hint": "refresh_token",
                    "client_id": credencial["client_id"],
                })
            except ChatGPTAuthError:
                revogado = False
        try:
            os.remove(AUTH_FILE)
        except FileNotFoundError:
            pass
        return revogado
