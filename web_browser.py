import html
import json
import re
import socket
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import web_security

_TAGS_IGNORAR = {"script", "style", "noscript", "svg", "template"}


class _ExtratorHTML(HTMLParser):
    """Extrator leve de HTML em stdlib: título, descrição, texto, links e tabelas."""

    def __init__(self, base_url=""):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.titulo = ""
        self.descricao = ""
        self.data_publicacao = ""
        self.links = []
        self.tabelas = []
        self._textos = []
        self._pilha_ignorar = []
        self._em_title = False
        self._link_atual = None
        self._link_texto = []
        self._em_tabela = False
        self._tabela_atual = []
        self._linha_atual = []
        self._em_celula = False
        self._celula_texto = []
        self.tem_script = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attrs_dict = {str(k).lower(): (v or "") for k, v in attrs}
        if t == "script":
            self.tem_script = True
        if t in _TAGS_IGNORAR:
            self._pilha_ignorar.append(t)
            return
        if self._pilha_ignorar:
            return
        if t == "title":
            self._em_title = True
        elif t == "meta":
            nome = attrs_dict.get("name", "").lower() or attrs_dict.get("property", "").lower()
            if nome in ("description", "og:description") and not self.descricao:
                self.descricao = attrs_dict.get("content", "").strip()
            data_nome = nome.replace("-", "").replace("_", "").lower()
            if (data_nome in {"article:publishedtime", "datepublished", "pubdate", "dcdate", "date"}
                    and not self.data_publicacao):
                self.data_publicacao = attrs_dict.get("content", "").strip()
        elif t == "time" and attrs_dict.get("datetime") and not self.data_publicacao:
            self.data_publicacao = attrs_dict["datetime"].strip()
        elif t == "a" and attrs_dict.get("href"):
            href = attrs_dict["href"].strip()
            if href and not href.startswith(("javascript:", "mailto:", "tel:", "#")):
                self._link_atual = urljoin(self.base_url, href)
                self._link_texto = []
        elif t == "table":
            self._em_tabela = True
            self._tabela_atual = []
        elif t == "tr" and self._em_tabela:
            self._linha_atual = []
        elif t in ("td", "th") and self._em_tabela:
            self._em_celula = True
            self._celula_texto = []
        elif t in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self._textos.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._pilha_ignorar:
            if self._pilha_ignorar[-1] == t:
                self._pilha_ignorar.pop()
            return
        if t == "title":
            self._em_title = False
        elif t == "a" and self._link_atual is not None:
            rotulo = " ".join("".join(self._link_texto).split())
            if len(self.links) < 60:
                self.links.append({"texto": rotulo[:120], "url": self._link_atual})
            self._link_atual = None
            self._link_texto = []
        elif t in ("td", "th") and self._em_celula:
            cel = " ".join("".join(self._celula_texto).split())
            self._linha_atual.append(cel)
            self._em_celula = False
            self._celula_texto = []
        elif t == "tr" and self._em_tabela:
            if any(self._linha_atual):
                self._tabela_atual.append(self._linha_atual)
            self._linha_atual = []
        elif t == "table" and self._em_tabela:
            if self._tabela_atual and len(self.tabelas) < 10:
                self.tabelas.append(self._tabela_atual[:30])
            self._em_tabela = False
            self._tabela_atual = []

    def handle_data(self, data):
        if self._pilha_ignorar:
            return
        if self._em_title:
            self.titulo += data
        if self._link_atual is not None:
            self._link_texto.append(data)
        if self._em_celula:
            self._celula_texto.append(data)
        self._textos.append(data)

    def resultado(self):
        bruto = html.unescape("".join(self._textos))
        linhas = [" ".join(ln.split()) for ln in bruto.splitlines()]
        texto_limpo = "\n".join(ln for ln in linhas if ln)
        return {
            "titulo": " ".join(self.titulo.split())[:200],
            "descricao": " ".join(self.descricao.split())[:400],
            "data_publicacao": self.data_publicacao[:80],
            "texto": texto_limpo,
            "links": self.links,
            "tabelas": self.tabelas,
            "tem_script": self.tem_script,
        }


def navegador_js_disponivel():
    """Verifica se há navegador headless (Playwright) disponível no ambiente."""
    try:
        __import__("playwright")
        return True, "Playwright disponível."
    except ImportError:
        return False, "Playwright/Chromium indisponível no Termux; usando navegação HTTP + extração HTML."


def extrair_conteudo_html(html_bruto, url=""):
    parser = _ExtratorHTML(base_url=url)
    parser.feed(str(html_bruto or ""))
    parser.close()
    res = parser.resultado()
    texto_lower = res["texto"].lower()
    exige_js = (
        len(res["texto"]) < 120
        and res["tem_script"]
        and bool(re.search(r"enable javascript|please enable js|__next_data__|root", str(html_bruto or "").lower()))
    )
    bloqueado = bool(re.search(
        r"captcha|cloudflare|verify you are human|access denied|attention required|403 forbidden",
        texto_lower + " " + res["titulo"].lower(),
    ))
    motivo = ""
    if bloqueado:
        motivo = "Página protegida por anti-bot/CAPTCHA ou acesso negado; não é possível contornar automaticamente."
    elif exige_js:
        _, info_js = navegador_js_disponivel()
        motivo = f"Página aparenta exigir execução de JavaScript. {info_js}"
    elif not res["texto"]:
        motivo = "Conteúdo textual vazio após extração HTML."
    res["exige_js"] = exige_js
    res["bloqueado"] = bloqueado
    res["motivo_bloqueio"] = motivo
    return res


def web_open(url, timeout=web_security.TIMEOUT_PADRAO_WEB, max_bytes=web_security.MAX_RESPOSTA_BYTES):
    """Abre uma URL pública (HTTP/HTTPS), segue redirecionamentos seguros e extrai conteúdo."""
    resp = web_security.requisicao_http_segura(
        url, metodo="GET", timeout=timeout, max_bytes=max_bytes, modo="publico"
    )
    if not resp.get("ok"):
        return {
            "ok": False,
            "url": url,
            "url_final": resp.get("url_final", url),
            "status_code": resp.get("status_code", 0),
            "erro": resp.get("erro", "Falha ao abrir URL."),
            "consultado_em": resp.get("consultado_em", web_security.agora_iso()),
        }

    ctype = resp.get("content_type", "").lower()
    url_final = resp.get("url_final", url)
    texto_bruto = resp.get("texto", "")

    if "json" in ctype:
        try:
            dados_json = json.loads(texto_bruto)
            texto_fmt = json.dumps(dados_json, ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            texto_fmt = texto_bruto
        return {
            "ok": True,
            "url": url,
            "url_final": url_final,
            "status_code": resp["status_code"],
            "content_type": ctype,
            "titulo": f"JSON ({urlparse(url_final).netloc})",
            "descricao": "",
            "texto": texto_fmt[:25_000],
            "links": [],
            "tabelas": [],
            "exige_js": False,
            "bloqueado": False,
            "motivo_bloqueio": "",
            "truncado": resp.get("truncado", False),
            "consultado_em": resp["consultado_em"],
        }

    if "html" in ctype or "<html" in texto_bruto[:500].lower():
        extraido = extrair_conteudo_html(texto_bruto, url=url_final)
        return {
            "ok": True,
            "url": url,
            "url_final": url_final,
            "status_code": resp["status_code"],
            "content_type": ctype,
            **extraido,
            "truncado": resp.get("truncado", False),
            "consultado_em": resp["consultado_em"],
        }

    return {
        "ok": True,
        "url": url,
        "url_final": url_final,
        "status_code": resp["status_code"],
        "content_type": ctype,
        "titulo": urlparse(url_final).path.rsplit("/", 1)[-1] or urlparse(url_final).netloc,
        "descricao": "",
        "texto": texto_bruto[:25_000],
        "links": [],
        "tabelas": [],
        "exige_js": False,
        "bloqueado": False,
        "motivo_bloqueio": "",
        "truncado": resp.get("truncado", False),
        "consultado_em": resp["consultado_em"],
    }


def web_follow_link(url_atual, destino):
    """Resolve e abre um link a partir de uma página atual."""
    url_alvo = urljoin(str(url_atual or ""), str(destino or "").strip())
    return web_open(url_alvo)


def web_fetch_api(url, metodo="GET", headers=None, params=None, timeout=web_security.TIMEOUT_PADRAO_WEB):
    """Consulta APIs REST públicas (JSON, XML, RSS, Atom ou texto)."""
    resp = web_security.requisicao_http_segura(
        url, metodo=metodo, headers=headers, params=params, timeout=timeout, modo="publico"
    )
    if not resp.get("ok"):
        return resp
    ctype = resp.get("content_type", "").lower()
    texto = resp.get("texto", "")
    formato = "texto"
    dados = None
    if "json" in ctype or texto.lstrip().startswith(("{", "[")):
        try:
            dados = json.loads(texto)
            formato = "json"
        except json.JSONDecodeError:
            pass
    elif "xml" in ctype or "rss" in ctype or "atom" in ctype or texto.lstrip().startswith("<"):
        try:
            raiz = ET.fromstring(texto)
            formato = "rss/atom" if raiz.tag.lower().endswith(("rss", "feed")) else "xml"
            itens = []
            for elem in raiz.iter():
                tag_l = elem.tag.lower().split("}")[-1]
                if tag_l in ("item", "entry"):
                    titulo_it = ""
                    link_it = ""
                    for filho in elem:
                        ft = filho.tag.lower().split("}")[-1]
                        if ft == "title" and filho.text:
                            titulo_it = filho.text.strip()
                        elif ft == "link":
                            link_it = (filho.attrib.get("href") or filho.text or "").strip()
                    data_it = ""
                    for filho in elem:
                        ft = filho.tag.lower().split("}")[-1]
                        if ft in ("pubdate", "published", "updated", "date") and filho.text:
                            data_it = filho.text.strip()
                            break
                    if titulo_it or link_it:
                        itens.append({"titulo": titulo_it, "link": link_it, "publicado_em": data_it})
                    if len(itens) >= 20:
                        break
            dados = {"root_tag": raiz.tag, "itens": itens} if itens else {"root_tag": raiz.tag}
        except ET.ParseError:
            pass
    return {
        "ok": True,
        "url": url,
        "url_final": resp.get("url_final", url),
        "status_code": resp["status_code"],
        "formato": formato,
        "dados": dados,
        "texto": texto[:25_000],
        "truncado": resp.get("truncado", False),
        "consultado_em": resp["consultado_em"],
    }


def local_network_request(
    url,
    metodo="GET",
    headers=None,
    params=None,
    corpo=None,
    timeout=web_security.TIMEOUT_PADRAO_LAN,
    hosts_autorizados=None,
):
    """Acessa dispositivos/serviços na rede local autorizada (ex: ESP32 em 192.168.1.3)."""
    resp = web_security.requisicao_http_segura(
        url,
        metodo=metodo,
        headers=headers,
        params=params,
        corpo=corpo,
        timeout=timeout,
        modo="lan",
        hosts_autorizados=hosts_autorizados,
    )
    if not resp.get("ok"):
        return resp
    texto = resp.get("texto", "")
    ctype = resp.get("content_type", "").lower()
    if "json" in ctype or texto.lstrip().startswith(("{", "[")):
        try:
            resp["json"] = json.loads(texto)
        except json.JSONDecodeError:
            pass
    elif "html" in ctype or "<html" in texto[:400].lower():
        resp["html_extraido"] = extrair_conteudo_html(texto, url=resp.get("url_final", url))
    return resp


def local_service_check(host, portas=None, timeout=2.0, hosts_autorizados=None):
    """Verifica conectividade TCP em portas HTTP comuns de um host autorizado da rede local."""
    host_limpo = str(host or "").strip()
    ok_url, motivo = web_security.validar_url_rede_local(
        f"http://{host_limpo}/", hosts_autorizados=hosts_autorizados
    )
    if not ok_url:
        return {"ok": False, "host": host_limpo, "erro": motivo, "portas": {}}
    lista_portas = [int(p) for p in (portas or [80, 443, 8080, 81, 3000]) if 1 <= int(p) <= 65535]
    resultados = {}
    for porta in lista_portas[:10]:
        if porta in web_security._PORTAS_SENSIVEIS:
            resultados[porta] = "bloqueada"
            continue
        try:
            with socket.create_connection((host_limpo, porta), timeout=float(timeout)):
                resultados[porta] = "aberta"
        except OSError:
            resultados[porta] = "fechada"
    return {
        "ok": any(v == "aberta" for v in resultados.values()),
        "host": host_limpo,
        "portas": resultados,
        "consultado_em": web_security.agora_iso(),
    }
