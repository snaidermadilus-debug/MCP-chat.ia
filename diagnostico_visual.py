"""Leitura e renderização de diagnósticos estruturados no terminal Rich do TuxAssist."""
from dataclasses import dataclass
import re
import textwrap
import unicodedata

from rich.console import Console
from rich.syntax import Syntax
from rich.text import Text


_CATEGORIAS = {
    "🔴": ("ERRO CONFIRMADO", "bold white on red", "red"),
    "🟡": ("PONTO DE ATENÇÃO", "bold black on yellow", "yellow"),
    "🔵": ("INFORMAÇÃO TÉCNICA", "bold white on blue", "blue"),
    "🟢": ("VERIFICADO", "bold white on green", "green"),
    "🔹": ("DEPENDÊNCIA EXTERNA", "bold white on blue", "blue"),
    "⚪": ("INFORMAÇÃO INSUFICIENTE", "bold black on bright_white", "bright_white"),
}
_CABECALHO = re.compile(
    r"^\s*(?P<icone>🔴|🟡|🔵|🟢|🔹|⚪)\s*"
    r"(?P<rotulo>ERRO CONFIRMADO|PONTO DE ATENÇÃO|INFORMAÇÃO TÉCNICA|VERIFICADO|DEPENDÊNCIA EXTERNA|INFORMAÇÃO INSUFICIENTE)"
    r"(?:\s*[—–-]\s*(?P<local>.*?))?\s*$",
    re.IGNORECASE,
)
_CAMPO = re.compile(
    r"^\s*(?:[-*•]\s+)?"
    r"(?:\*\*|__|\*|_)?\s*"
    r"(?P<rotulo>Tipo|Problema|Descrição|Explicação|Impacto|"
    r"Solução sugerida(?:/Recomendação)?|Solução(?:/Recomendação)?|Recomendação|"
    r"Resultado|Testes realizados|Classificação|Arquivo|Linha|"
    r"Trecho(?:/Evidência)?|Código|Confiança|Método)"
    r"\s*(?:\*\*|__|\*|_)?\s*:\s*"
    r"(?:\*\*|__|\*|_)?\s*(?P<valor>.*)$",
    re.IGNORECASE,
)


def _normalizar_rotulo_campo(rotulo):
    texto = unicodedata.normalize("NFD", str(rotulo or "").lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z]", "", texto)


def _rotulo_canonico(rotulo):
    chave = _normalizar_rotulo_campo(rotulo)
    if chave in ("trecho", "trechoevidencia", "codigo"):
        return "trecho"
    if chave in ("explicacao", "problema", "descricao"):
        return "explicacao"
    if chave.startswith("solucao") or chave == "recomendacao":
        return "solucao"
    if chave in ("resultado", "testesrealizados"):
        return "resultado"
    if chave in ("arquivo", "linha", "impacto", "confianca", "metodo", "tipo", "classificacao"):
        return chave
    return chave


def _valor_limpo(valor):
    return str(valor or "").strip().strip("`*_ ").strip()
@dataclass
class Diagnostico:
    icone: str
    rotulo: str
    local: str
    corpo: str


def extrair_diagnosticos(resposta: str):
    """Extrai cartões quando a resposta segue o formato de diagnóstico instruído ao modelo."""
    achados = []
    atual = None
    linhas_livres = []
    prefixo = []
    sufixo = []
    encontrou = False
    for linha in str(resposta or "").splitlines():
        limpa = linha.strip().strip("*# `")
        correspondencia = _CABECALHO.match(limpa)
        if correspondencia:
            if atual:
                achados.append(atual)
            elif not encontrou:
                prefixo.extend(linhas_livres)
                linhas_livres = []
            encontrou = True
            icone = correspondencia.group("icone")
            rótulo = correspondencia.group("rotulo").upper()
            atual = Diagnostico(icone, rótulo, (correspondencia.group("local") or "").strip(), "")
            linhas_livres = []
        elif atual:
            if re.match(r"^\s*(?:#{1,6}\s*)?(?:🔴|🟡|🔵|🟢|🔹|⚪)", linha):
                achados.append(atual)
                atual = None
                sufixo.append(linha)
            else:
                atual.corpo += linha + "\n"
        elif encontrou:
            sufixo.append(linha)
        else:
            linhas_livres.append(linha)
    if atual:
        achados.append(atual)
    if not encontrou:
        return [], str(resposta or "")
    texto_sobra = "\n".join(prefixo + linhas_livres + sufixo).strip()
    return achados, texto_sobra


def _localizar_arquivo_linha(diagnostico: Diagnostico):
    local = _valor_limpo(diagnostico.local)
    arquivo = ""
    linha = ""
    for trecho in str(diagnostico.corpo or "").splitlines():
        achado = _CAMPO.match(trecho)
        if not achado:
            continue
        rotulo = _rotulo_canonico(achado.group("rotulo"))
        valor = _valor_limpo(achado.group("valor"))
        if rotulo == "arquivo" and not arquivo:
            arquivo = valor
        elif rotulo == "linha" and not linha:
            linha = valor
    if local and arquivo and not re.search(r":\d", local):
        return local
    if local and not arquivo:
        if linha and ":" not in local and re.fullmatch(r"\d+(?:\s*[–,-]\s*\d+)?", linha):
            return f"{local}:{linha}"
        return local
    if arquivo and linha and re.fullmatch(r"\d+(?:\s*[–,-]\s*\d+)?", linha):
        return f"{arquivo}:{linha}"
    if arquivo:
        return arquivo
    if linha:
        return f"linha {linha}"
    return "linha não informada"


def _renderizar_cartao(console: Console, item: Diagnostico):
    _, estilo, cor = _CATEGORIAS[item.icone]
    corpo = item.corpo.strip()
    local = _localizar_arquivo_linha(item)
    console.print(Text(f"{item.icone} {item.rotulo}", style=estilo))
    loc = Text()
    if local != "linha não informada":
        parte = re.match(r"^(.*?):(\d+(?:\s*[–,-]\s*\d+)?(?::\d+)?)$", local)
        if parte:
            loc.append("Arquivo: ", style="bold")
            loc.append(parte.group(1).strip(), style=f"bold {cor}")
            console.print(loc)
            console.print(Text(f"Linha: {parte.group(2).strip()}", style=f"bold {cor}"))
        else:
            loc.append("Arquivo: ", style="bold")
            loc.append(local, style=f"bold {cor}")
            console.print(loc)
    elif item.icone in ("🔴", "🟡"):
        console.print(Text("Linha: não informada na evidência", style="dim"))

    snippet_linhas = []
    campos = []
    capturando = False
    dentro_codigo = False
    for linha in corpo.splitlines():
        if capturando:
            if linha.strip().startswith("```"):
                dentro_codigo = not dentro_codigo
                continue
            if dentro_codigo:
                snippet_linhas.append(linha.rstrip())
                continue
            if not linha.strip() and not snippet_linhas:
                continue
            if linha.startswith(("    ", "\t")):
                snippet_linhas.append(linha.rstrip())
                continue
            if not _CAMPO.match(linha):
                capturando = False
        campo = _CAMPO.match(linha)
        if campo:
            rotulo = _rotulo_canonico(campo.group("rotulo"))
            valor = campo.group("valor").strip()
            if rotulo == "trecho":
                capturando = True
                if valor:
                    snippet_linhas.append(_valor_limpo(valor))
                continue
            capturando = False
            if rotulo in ("arquivo", "linha", "classificacao"):
                continue
            campos.append((rotulo, valor))
            continue
        if linha.strip():
            texto_linha = linha.strip()
            if campos and campos[-1][0] in ("explicacao", "impacto", "solucao", "resultado", "confianca", "metodo", "tipo"):
                rotulo_anterior, valor_anterior = campos[-1]
                campos[-1] = (rotulo_anterior, (valor_anterior + " " + texto_linha).strip())
            else:
                campos.append(("explicacao", texto_linha))
    if snippet_linhas:
        console.print(Text("Trecho:", style=f"bold {cor}"))
        extensao = re.search(r"\.(py|pyw|js|jsx|ts|tsx|json|html|css|sh)(?::\d+)?$", local, re.IGNORECASE)
        linguagem = {"py": "python", "pyw": "python", "js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "typescript", "json": "json", "html": "html", "css": "css", "sh": "bash"}.get(extensao.group(1).lower(), "text") if extensao else "text"
        trecho_limpo = textwrap.dedent("\n".join(snippet_linhas)).strip("\n")
        console.print(Syntax(trecho_limpo, linguagem, theme="monokai", line_numbers=False, word_wrap=True, padding=(0, 0)))
    tipo = " ".join(v for k, v in campos if k == "tipo" and v)
    explicacoes = [v for k, v in campos if k == "explicacao" and v]
    problema = " ".join(explicacoes) if explicacoes else tipo
    solucao = " ".join(v for k, v in campos if k == "solucao" and v)
    resultado = " ".join(v for k, v in campos if k == "resultado" and v)
    impacto = " ".join(v for k, v in campos if k == "impacto" and v)
    confianca = " ".join(v for k, v in campos if k == "confianca" and v)
    metodo = " ".join(v for k, v in campos if k == "metodo" and v)
    if tipo and explicacoes and tipo.lower() not in problema.lower():
        console.print(Text(f"Tipo: {tipo}", style="dim"))
    if item.icone == "🟢":
        verificado = resultado or problema or "Verificações informadas como concluídas."
        console.print(Text(f"Resultado: {verificado}", style="white"))
    elif problema:
        console.print(Text(f"Problema: {problema}", style="white"))
    if impacto and item.icone in ("🔴", "🟡"):
        console.print(Text(f"Impacto: {impacto}", style="dim"))
    elif resultado:
        console.print(Text(f"Resultado: {resultado}", style="white"))
    if confianca:
        console.print(Text(f"Confiança: {confianca}", style="dim"))
    if metodo:
        console.print(Text(f"Método: {metodo}", style="dim"))
    if solucao:
        rotulo = "Recomendação" if item.icone == "🟡" else "Solução"
        console.print(Text(f"{rotulo}: {solucao}", style="white"))
    console.print()


def renderizar_resposta(console: Console, resposta: str) -> bool:
    """Renderiza cartões quando há diagnóstico estruturado; retorna False para resposta comum."""
    diagnosticos, sobra = extrair_diagnosticos(resposta)
    if not diagnosticos:
        return False
    if sobra:
        console.print(Text(sobra, style="white"))
    for item in diagnosticos:
        _renderizar_cartao(console, item)
    return True
