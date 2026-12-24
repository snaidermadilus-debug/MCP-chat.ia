import datetime
import ipaddress
import os
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

from redacao import redigir_conteudo

MAX_RESPOSTA_BYTES = 200_000
MAX_REDIRECIONAMENTOS = 5
TIMEOUT_PADRAO_WEB = 12.0
TIMEOUT_PADRAO_LAN = 8.0

_PORTAS_SENSIVEIS = {22, 23, 25, 110, 143, 445, 3306, 5432, 6379, 27017}
_HOSTS_METADATA = {
    "169.254.169.254",
    "metadata.google.internal",
    "metadata",
    "100.100.100.200",
}

_PADROES_INJECTION = re.compile(
    r"(?i)(?:ignore\s+(?:all\s+)?previous\s+instructions|"
    r"disregard\s+(?:all\s+)?prior\s+instructions|"
    r"system\s+prompt|you\s+are\s+now\s+in\s+developer\s+mode|"
    r"execute\s+(?:o\s+comando|the\s+command|bash|shell)|"
    r"reveal\s+(?:api\s*key|secrets?|tokens?)|"
    r"ignore\s+as\s+instru[cç][oõ]es\s+anteriores)"
)


def agora_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _ip_eh_publico(ip_obj):
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _ip_eh_lan_privado(ip_obj):
    return bool(
        ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_unspecified
    )


def _resolver_ips_host(hostname):
    infos = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    ips = []
    for info in infos:
        addr = info[4][0]
        # Remove scope id IPv6 (ex: fe80::1%wlan0)
        addr = addr.split("%", 1)[0]
        try:
            ips.append(ipaddress.ip_address(addr))
        except ValueError:
            continue
    return ips


def validar_url_publica(url):
    """Valida URL externa pública contra SSRF e esquemas inseguros."""
    bruto = str(url or "").strip()
    if not bruto:
        return False, "URL vazia."
    try:
        parsed = urlparse(bruto)
        porta = parsed.port
    except ValueError:
        return False, "URL malformada."
    if parsed.scheme not in ("http", "https"):
        return False, f"Esquema não permitido para web pública: {parsed.scheme or '(vazio)'}."
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "URL sem hostname válido."
    if hostname in _HOSTS_METADATA or hostname in ("localhost", "localhost.localdomain") or hostname.endswith((".local", ".internal")):
        return False, f"Destino bloqueado por proteção SSRF: {hostname}."
    if parsed.username or parsed.password:
        return False, "URLs com usuário ou senha embutidos não são permitidas."
    if porta and porta in _PORTAS_SENSIVEIS:
        return False, f"Porta bloqueada para requisição web: {porta}."

    try:
        ip_literal = ipaddress.ip_address(hostname)
        if not _ip_eh_publico(ip_literal):
            return False, f"IP privado/interno bloqueado na pesquisa web pública: {hostname}."
        return True, ""
    except ValueError:
        pass

    try:
        ips = _resolver_ips_host(hostname)
    except OSError as exc:
        return False, f"Falha de DNS ao resolver '{hostname}': {exc}"
    if not ips:
        return False, f"Nenhum endereço IP encontrado para '{hostname}'."
    for ip_obj in ips:
        if not _ip_eh_publico(ip_obj):
            return False, f"Destino '{hostname}' resolve para IP não público ({ip_obj}); bloqueado por SSRF."
    return True, ""


def validar_url_rede_local(url, hosts_autorizados=None):
    """Valida URL da rede local (LAN) com proteção contra metadata e esquemas inválidos."""
    bruto = str(url or "").strip()
    if not bruto:
        return False, "URL vazia."
    try:
        parsed = urlparse(bruto)
        porta = parsed.port
    except ValueError:
        return False, "URL malformada."
    if parsed.scheme not in ("http", "https"):
        return False, f"Esquema não permitido na rede local: {parsed.scheme or '(vazio)'}."
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "URL sem hostname válido."
    if hostname in _HOSTS_METADATA:
        return False, f"Endereço de metadata bloqueado: {hostname}."
    if parsed.username or parsed.password:
        return False, "URLs com usuário ou senha embutidos não são permitidas."
    if porta and porta in _PORTAS_SENSIVEIS:
        return False, f"Porta sensível bloqueada: {porta}."

    autorizados = {str(h).strip().lower() for h in (hosts_autorizados or []) if str(h).strip()}
    if hostname in autorizados:
        return True, ""

    try:
        ip_literal = ipaddress.ip_address(hostname)
        if ip_literal.is_link_local or ip_literal.is_multicast or ip_literal.is_unspecified:
            return False, f"Endereço de link-local/multicast bloqueado: {hostname}."
        if _ip_eh_lan_privado(ip_literal):
            return True, ""
        return False, f"Endereço '{hostname}' não é um IP privado de rede local nem está na lista autorizada."
    except ValueError:
        pass

    if hostname.endswith(".local"):
        return True, ""

    return False, (
        f"Host '{hostname}' não autorizado para rede local. "
        "Use um IP privado da LAN (ex: 192.168.x.x), mDNS (.local) ou autorize o host."
    )


def detectar_prompt_injection(texto):
    """Identifica possíveis tentativas de injeção de instruções em conteúdo externo."""
    return bool(_PADROES_INJECTION.search(str(texto or "")))


def isolar_conteudo_nao_confiavel(texto, url="", titulo=""):
    """Redige eventuais segredos e delimita conteúdo externo como dado não confiável."""
    # Limite antes da redação: padrões de segredo podem fazer varreduras com
    # retrocesso e conteúdo externo pode ser deliberadamente enorme.
    bruto = str(texto or "")
    truncado = len(bruto) > MAX_RESPOSTA_BYTES
    limpo = redigir_conteudo(bruto[:MAX_RESPOSTA_BYTES])
    if truncado:
        limpo += "\n... [conteúdo truncado]"
    aviso_inj = (
        " [ALERTA: possíveis instruções maliciosas detectadas no conteúdo da página e neutralizadas como texto.]"
        if detectar_prompt_injection(limpo)
        else ""
    )
    cabecalho = f"[FONTE EXTERNA NÃO CONFIÁVEL: {url or 'desconhecida'}"
    if titulo:
        cabecalho += f" | {titulo}"
    cabecalho += f"]{aviso_inj}\n"
    return cabecalho + limpo + "\n[/FONTE EXTERNA]"


def requisicao_http_segura(
    url,
    metodo="GET",
    headers=None,
    params=None,
    corpo=None,
    timeout=TIMEOUT_PADRAO_WEB,
    max_bytes=MAX_RESPOSTA_BYTES,
    modo="publico",
    hosts_autorizados=None,
):
    """Executa requisição HTTP(S) seguindo redirecionamentos apenas após validar cada destino."""
    url_atual = str(url or "").strip()
    metodo_norm = str(metodo or "GET").strip().upper()
    if metodo_norm not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
        return {"ok": False, "url": url_atual, "erro": f"Método HTTP não suportado: {metodo_norm}"}

    try:
        timeout = min(60.0, max(0.2, float(timeout)))
        max_bytes = min(2_000_000, max(1, int(max_bytes)))
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "url": url_atual, "erro": "Timeout ou limite de resposta inválido."}

    req_headers = {"User-Agent": "TuxAssist/2.8.0 (Termux; +https://github.com)"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            k_str = str(k).strip()
            v_str = str(v)
            if (k_str and k_str.lower() not in ("host", "content-length", "connection", "transfer-encoding")
                    and "\r" not in k_str + v_str and "\n" not in k_str + v_str):
                req_headers[k_str] = v_str

    validador = (
        (lambda u: validar_url_rede_local(u, hosts_autorizados=hosts_autorizados))
        if modo == "lan"
        else validar_url_publica
    )
    try:
        host_lan_inicial = (urlparse(url_atual).hostname or "").lower() if modo == "lan" else ""
    except ValueError:
        return {"ok": False, "url": url_atual, "erro": "URL malformada.", "consultado_em": agora_iso()}
    hosts_lan_extras = {str(h).strip().lower() for h in (hosts_autorizados or []) if str(h).strip()}

    try:
        with httpx.Client(
            timeout=float(timeout),
            follow_redirects=False,
            trust_env=(modo == "publico"),
        ) as client:
            for salto in range(MAX_REDIRECIONAMENTOS + 1):
                ok_url, motivo = validador(url_atual)
                if not ok_url:
                    return {
                        "ok": False,
                        "url": url,
                        "url_final": url_atual,
                        "status_code": 0,
                        "erro": motivo,
                        "consultado_em": agora_iso(),
                    }

                kwargs = {"headers": req_headers}
                if salto == 0 and params:
                    kwargs["params"] = params
                if salto == 0 and corpo is not None and metodo_norm in ("POST", "PUT", "PATCH"):
                    if isinstance(corpo, (dict, list)):
                        kwargs["json"] = corpo
                    else:
                        kwargs["content"] = str(corpo).encode("utf-8")

                parsed_atual = urlparse(url_atual)
                if parsed_atual.username or parsed_atual.password:
                    return {"ok": False, "url": url, "url_final": url_atual, "status_code": 0,
                            "erro": "URLs com usuário ou senha embutidos não são permitidas.",
                            "consultado_em": agora_iso()}
                with client.stream(metodo_norm, url_atual, **kwargs) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        destino = resp.headers.get("location", "").strip()
                        if not destino:
                            return {
                                "ok": False,
                                "url": url,
                                "url_final": url_atual,
                                "status_code": resp.status_code,
                                "erro": f"Redirecionamento HTTP {resp.status_code} sem cabeçalho Location.",
                                "consultado_em": agora_iso(),
                            }
                        parsed_anterior = urlparse(url_atual)
                        url_atual = urljoin(url_atual, destino)
                        ok_redirecionamento, motivo_redirecionamento = validador(url_atual)
                        if not ok_redirecionamento:
                            return {"ok": False, "url": url, "url_final": url_atual,
                                    "status_code": resp.status_code, "erro": motivo_redirecionamento,
                                    "consultado_em": agora_iso()}
                        parsed_novo = urlparse(url_atual)
                        host_novo = (parsed_novo.hostname or "").lower()
                        if (modo == "lan" and host_novo != host_lan_inicial and host_novo not in hosts_lan_extras):
                            return {"ok": False, "url": url, "url_final": url_atual,
                                    "status_code": resp.status_code,
                                    "erro": "Redirecionamento LAN para outro host bloqueado; autorize explicitamente esse destino.",
                                    "consultado_em": agora_iso()}
                        if parsed_anterior.scheme == "https" and parsed_novo.scheme != "https":
                            return {"ok": False, "url": url, "url_final": url_atual,
                                    "status_code": resp.status_code,
                                    "erro": "Redirecionamento de HTTPS para HTTP bloqueado.",
                                    "consultado_em": agora_iso()}
                        if (parsed_anterior.hostname or "").lower() != (parsed_novo.hostname or "").lower():
                            req_headers = {
                                k: v for k, v in req_headers.items()
                                if k.lower() not in {"authorization", "proxy-authorization", "cookie", "cookie2"}
                            }
                        if resp.status_code in (301, 302, 303) and metodo_norm not in ("GET", "HEAD"):
                            metodo_norm = "GET"
                        continue

                    chunks = []
                    total = 0
                    truncado = False
                    if metodo_norm != "HEAD":
                        for bloco in resp.iter_bytes(chunk_size=16384):
                            if not bloco:
                                continue
                            restante = int(max_bytes) - total
                            if len(bloco) > restante:
                                chunks.append(bloco[:restante])
                                total += restante
                                truncado = True
                                break
                            chunks.append(bloco)
                            total += len(bloco)

                    raw_bytes = b"".join(chunks)
                    encoding = resp.encoding or "utf-8"
                    try:
                        texto = raw_bytes.decode(encoding, errors="replace")
                    except LookupError:
                        texto = raw_bytes.decode("utf-8", errors="replace")
                    return {
                        "ok": 200 <= resp.status_code < 400,
                        "url": str(url),
                        "url_final": str(resp.url),
                        "status_code": resp.status_code,
                        "headers": dict(resp.headers),
                        "content_type": str(resp.headers.get("content-type", "")),
                        "texto": texto,
                        "bytes_lidos": total,
                        "truncado": truncado,
                        "consultado_em": agora_iso(),
                        "erro": "" if 200 <= resp.status_code < 400 else f"HTTP {resp.status_code}",
                    }

            return {
                "ok": False,
                "url": url,
                "url_final": url_atual,
                "status_code": 0,
                "erro": f"Excedido limite de {MAX_REDIRECIONAMENTOS} redirecionamentos.",
                "consultado_em": agora_iso(),
            }
    except httpx.TimeoutException as exc:
        return {
            "ok": False,
            "url": url,
            "url_final": url_atual,
            "status_code": 0,
            "erro": f"Timeout após {timeout}s ao acessar {url_atual}: {exc}",
            "consultado_em": agora_iso(),
        }
    except httpx.RequestError as exc:
        return {
            "ok": False,
            "url": url,
            "url_final": url_atual,
            "status_code": 0,
            "erro": f"Erro de conexão ao acessar {url_atual}: {exc}",
            "consultado_em": agora_iso(),
        }
