import base64
import binascii
import html
import os
import re
from urllib.parse import parse_qs, unquote, urlparse

import web_browser
import web_security


def _limpar_html_snippet(texto):
    sem_tags = re.sub(r"<[^>]+>", " ", str(texto or ""))
    return " ".join(html.unescape(sem_tags).split())


def _extrair_url_ddg(href):
    bruto = str(href or "").strip()
    if "uddg=" in bruto:
        qs = parse_qs(urlparse(bruto).query)
        if qs.get("uddg"):
            return unquote(qs["uddg"][0])
    if bruto.startswith("//"):
        return "https:" + bruto
    return bruto


def buscar_duckduckgo_html(consulta, limite=6, timeout=10.0):
    """Pesquisa pública sem chave via DuckDuckGo HTML."""
    resp = web_security.requisicao_http_segura(
        "https://html.duckduckgo.com/html/",
        metodo="GET",
        params={"q": consulta},
        timeout=timeout,
        modo="publico",
    )
    if not resp.get("ok"):
        return [], resp.get("erro", "DuckDuckGo indisponível")

    corpo = resp.get("texto", "")
    if resp.get("status_code") == 202 or "anomaly-modal" in corpo.lower():
        return [], "DuckDuckGo retornou desafio anti-bot."
    resultados = []
    blocos = re.findall(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
        r'(?:[\s\S]{0,600}?<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>)?',
        corpo,
        flags=re.IGNORECASE,
    )
    for href, titulo_raw, snippet_raw in blocos:
        url = _extrair_url_ddg(href)
        ok_url, _ = web_security.validar_url_publica(url)
        if not ok_url:
            continue
        resultados.append({
            "titulo": _limpar_html_snippet(titulo_raw)[:180],
            "url": url,
            "trecho": _limpar_html_snippet(snippet_raw)[:350],
            "fonte": "DuckDuckGo",
            "confiabilidade": "media",
            "consultado_em": resp.get("consultado_em", web_security.agora_iso()),
        })
        if len(resultados) >= limite:
            break
    return resultados, ""




def _extrair_url_bing(href):
    bruto = html.unescape(str(href or "").strip())
    if bruto.startswith("//"):
        bruto = "https:" + bruto
    parsed = urlparse(bruto)
    if (parsed.hostname or "").lower().endswith("bing.com"):
        encoded = parse_qs(parsed.query).get("u", [""])[0]
        if encoded.startswith("a1"):
            try:
                dados = encoded[2:]
                dados += "=" * (-len(dados) % 4)
                destino = base64.urlsafe_b64decode(dados.encode("ascii")).decode("utf-8", errors="strict")
                if destino.startswith(("http://", "https://")):
                    return destino
            except (ValueError, UnicodeError, binascii.Error):
                pass
    return bruto


def buscar_bing_html(consulta, limite=6, timeout=10.0):
    """Pesquisa pública via HTML do Bing, sem chave de API."""
    resp = web_security.requisicao_http_segura(
        "https://www.bing.com/search",
        metodo="GET",
        params={"q": consulta},
        timeout=timeout,
        modo="publico",
        max_bytes=500_000,
    )
    if not resp.get("ok"):
        return [], resp.get("erro", "Bing indisponível")
    corpo = resp.get("texto", "")
    resultados = []
    blocos = re.findall(r'<li[^>]+class="[^"]*\bb_algo\b[^"]*"[^>]*>([\s\S]*?)</li>', corpo, re.IGNORECASE)
    for bloco in blocos:
        m_link = re.search(
            r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>',
            bloco,
            re.IGNORECASE,
        )
        if not m_link:
            continue
        url = _extrair_url_bing(m_link.group(1))
        ok_url, _ = web_security.validar_url_publica(url)
        if not ok_url:
            continue
        m_snippet = re.search(r'<p[^>]*>([\s\S]*?)</p>', bloco, re.IGNORECASE)
        resultados.append({
            "titulo": _limpar_html_snippet(m_link.group(2))[:180],
            "url": url,
            "trecho": _limpar_html_snippet(m_snippet.group(1) if m_snippet else "")[:350],
            "fonte": "Bing Search",
            "confiabilidade": "media",
            "consultado_em": resp.get("consultado_em", web_security.agora_iso()),
        })
        if len(resultados) >= limite:
            break
    if not resultados:
        corpo_lower = corpo.lower()
        if "anomaly" in corpo_lower or "captcha" in corpo_lower or "verify you are" in corpo_lower:
            return [], "Bing retornou desafio anti-bot."
        return [], "Bing respondeu, mas nenhum resultado foi extraído."
    return resultados, ""


def buscar_wikipedia(consulta, limite=3, timeout=8.0, idioma="pt"):
    """Consulta a API pública da Wikipedia."""
    resp = web_browser.web_fetch_api(
        f"https://{idioma}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": consulta,
            "format": "json",
            "utf8": "1",
            "srlimit": str(limite),
        },
        timeout=timeout,
    )
    if not resp.get("ok") or not isinstance(resp.get("dados"), dict):
        return [], resp.get("erro", "Wikipedia indisponível")
    itens = (resp["dados"].get("query") or {}).get("search") or []
    resultados = []
    for item in itens[:limite]:
        titulo = str(item.get("title") or "").strip()
        if not titulo:
            continue
        slug = titulo.replace(" ", "_")
        resultados.append({
            "titulo": titulo,
            "url": f"https://{idioma}.wikipedia.org/wiki/{slug}",
            "trecho": _limpar_html_snippet(item.get("snippet", ""))[:350],
            "fonte": f"Wikipedia ({idioma})",
            "confiabilidade": "media",
            "consultado_em": resp.get("consultado_em", web_security.agora_iso()),
        })
    return resultados, ""


def buscar_github_repositorios(consulta, limite=5, timeout=10.0):
    """Busca repositórios públicos diretamente na API oficial do GitHub."""
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = web_browser.web_fetch_api(
        "https://api.github.com/search/repositories",
        headers=headers,
        params={"q": consulta, "sort": "stars", "order": "desc", "per_page": str(limite)},
        timeout=timeout,
    )
    if not resp.get("ok") or not isinstance(resp.get("dados"), dict):
        return [], resp.get("erro", "GitHub API indisponível")
    itens = resp["dados"].get("items") or []
    resultados = []
    for repo in itens[:limite]:
        resultados.append({
            "titulo": str(repo.get("full_name") or ""),
            "url": str(repo.get("html_url") or ""),
            "trecho": (
                f"{repo.get('description') or 'Sem descrição'} | "
                f"★ {repo.get('stargazers_count', 0)} | "
                f"Linguagem: {repo.get('language') or 'N/A'}"
            )[:350],
            "fonte": "GitHub API",
            "confiabilidade": "alta",
            "consultado_em": resp.get("consultado_em", web_security.agora_iso()),
        })
    return resultados, ""


def buscar_brave_api(consulta, api_key, limite=5, timeout=10.0):
    """Busca via Brave Search API quando configurada."""
    resp = web_browser.web_fetch_api(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
        params={"q": consulta, "count": str(limite)},
        timeout=timeout,
    )
    if not resp.get("ok") or not isinstance(resp.get("dados"), dict):
        return [], resp.get("erro", "Brave Search indisponível")
    itens = ((resp["dados"].get("web") or {}).get("results")) or []
    resultados = []
    for item in itens[:limite]:
        url = str(item.get("url") or "")
        ok_url, _ = web_security.validar_url_publica(url)
        if not ok_url:
            continue
        resultados.append({
            "titulo": str(item.get("title") or "")[:180],
            "url": url,
            "trecho": str(item.get("description") or "")[:350],
            "fonte": "Brave Search API",
            "confiabilidade": "media",
            "consultado_em": resp.get("consultado_em", web_security.agora_iso()),
        })
    return resultados, ""


def web_search(consulta, limite=6, timeout=10.0):
    """Pesquisa multi-provedor com fallback automático e preservação de fontes."""
    q = str(consulta or "").strip()
    if not q:
        return {"ok": False, "consulta": q, "resultados": [], "erro": "Consulta vazia."}
    if len(q) > 500:
        return {"ok": False, "consulta": q[:500], "resultados": [], "erro": "Consulta excede o limite de 500 caracteres."}
    try:
        limite = max(1, min(int(limite), 10))
        timeout = max(0.5, min(float(timeout), 30.0))
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "consulta": q, "resultados": [], "erro": "Limite ou timeout inválido."}

    erros = []
    resultados = []
    urls_vistas = set()

    def adicionar(novos):
        for item in novos:
            u = item.get("url", "")
            if u and u not in urls_vistas:
                urls_vistas.add(u)
                resultados.append(item)

    brave_key = os.environ.get("BRAVE_API_KEY", "").strip()
    brave_liberado = os.environ.get("TUXASSIST_ALLOW_PAID_WEB_SEARCH", "").strip().lower() in {
        "1", "true", "yes", "on"
    }
    if brave_key and brave_liberado:
        res_b, err_b = buscar_brave_api(q, brave_key, limite=limite, timeout=timeout)
        if res_b:
            adicionar(res_b)
        elif err_b:
            erros.append(f"Brave: {err_b}")
    elif brave_key:
        erros.append("Brave: chamada paga omitida; defina TUXASSIST_ALLOW_PAID_WEB_SEARCH=1 para autorizar.")

    if len(resultados) < limite:
        res_ddg, err_ddg = buscar_duckduckgo_html(q, limite=limite, timeout=timeout)
        if res_ddg:
            adicionar(res_ddg)
        elif err_ddg:
            erros.append(f"DuckDuckGo: {err_ddg}")

    if len(resultados) < limite:
        res_bing, err_bing = buscar_bing_html(q, limite=limite, timeout=timeout)
        if res_bing:
            adicionar(res_bing)
        elif err_bing:
            erros.append(f"Bing: {err_bing}")

    if len(resultados) < limite:
        res_wiki, err_wiki = buscar_wikipedia(q, limite=3, timeout=timeout)
        if res_wiki:
            adicionar(res_wiki)
        elif err_wiki:
            erros.append(f"Wikipedia: {err_wiki}")

    if any(k in q.lower() for k in ("github", "repo", "repositorio", "repositório", "código", "codigo", "library", "cli")):
        res_gh, err_gh = buscar_github_repositorios(q, limite=3, timeout=timeout)
        if res_gh:
            adicionar(res_gh)
        elif err_gh:
            erros.append(f"GitHub: {err_gh}")

    return {
        "ok": len(resultados) > 0,
        "consulta": q,
        "resultados": resultados[:limite],
        "erros_provedores": erros,
        "consultado_em": web_security.agora_iso(),
        "erro": "" if resultados else ("Nenhum resultado encontrado. " + "; ".join(erros)).strip(),
    }
