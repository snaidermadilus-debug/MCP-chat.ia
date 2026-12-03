"""Leitura e renderização de diagnósticos estruturados no terminal Rich do TuxAssist."""
from dataclasses import dataclass
import re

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
    if diagnostico.local:
        return diagnostico.local
    arquivo = re.search(r"(?im)^\s*\*{0,2}(?:arquivo|local)\*{0,2}\s*:\s*(.+)$", diagnostico.corpo)
    linha = re.search(r"(?im)^\s*\*{0,2}linha\*{0,2}\s*:\s*(\d+)\s*$", diagnostico.corpo)
    if arquivo and linha:
        return f"{arquivo.group(1).strip()}:{linha.group(1)}"
    if arquivo:
        return arquivo.group(1).strip()
    if linha:
        return f"linha {linha.group(1)}"
    return "linha não informada"


def _renderizar_cartao(console: Console, item: Diagnostico):
    _, estilo, cor = _CATEGORIAS[item.icone]
    corpo = item.corpo.strip()
    local = _localizar_arquivo_linha(item)
    console.print(Text(f"{item.icone} {item.rotulo}", style=estilo))
    loc = Text()
    if local != "linha não informada":
        parte = re.match(r"^(.*?):(\d+)$", local)
        if parte:
            loc.append("Arquivo: ", style="bold")
            loc.append(parte.group(1), style=f"bold {cor}")
            console.print(loc)
            console.print(Text(f"Linha: {parte.group(2)}", style=f"bold {cor}"))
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
        if re.match(r"^\s*\*{0,2}(?:trecho|código|codigo)\*{0,2}\s*:", linha, re.IGNORECASE):
            capturando = True
            valor = re.sub(r"^\s*\*{0,2}(?:trecho|código|codigo)\*{0,2}\s*:\s*", "", linha, flags=re.IGNORECASE)
            if valor.strip():
                snippet_linhas.append(valor.strip().strip("`"))
            continue
        if capturando:
            if linha.strip().startswith("```"):
                dentro_codigo = not dentro_codigo
                continue
            if dentro_codigo or linha.startswith(("    ", "\t")):
                snippet_linhas.append(linha.strip())
                continue
        capturando = False
        campo = re.match(r"^\s*\*{0,2}(Tipo|Problema|Descrição|Explicação|Impacto|Solução sugerida|Solução|Recomendação|Resultado|Testes realizados)\*{0,2}\s*:\s*(.*)$", linha, re.IGNORECASE)
        if campo:
            campos.append((campo.group(1).lower(), campo.group(2).strip()))
        elif linha.strip() and not re.match(r"^\s*(?:Arquivo|Linha)\s*:", linha, re.IGNORECASE):
            campos.append(("explicação", linha.strip()))
    if snippet_linhas:
        console.print(Text("Trecho:", style=f"bold {cor}"))
        extensao = re.search(r"\.(py|pyw|js|jsx|ts|tsx|json|html|css|sh)(?::\d+)?$", item.local, re.IGNORECASE)
        linguagem = {"py": "python", "pyw": "python", "js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "typescript", "json": "json", "html": "html", "css": "css", "sh": "bash"}.get(extensao.group(1).lower(), "text") if extensao else "text"
        console.print(Syntax("\n".join(snippet_linhas), linguagem, theme="monokai", line_numbers=False, word_wrap=True, padding=(0, 0)))
    problema = next((v for k, v in campos if k == "problema"), "") or next((v for k, v in campos if k in ("descrição", "explicação", "tipo")), "")
    solucao = next((v for k, v in campos if k in ("solução sugerida", "solução", "recomendação")), "")
    resultado = next((v for k, v in campos if k in ("resultado", "testes realizados")), "")
    impacto = next((v for k, v in campos if k == "impacto"), "")
    if item.icone == "🟢":
        verificado = resultado or next((v for k, v in campos if k in ("explicação", "descrição", "tipo")), "Verificações informadas como concluídas.")
        console.print(Text(f"Resultado: {verificado}", style="white"))
    elif problema:
        console.print(Text(f"Problema: {problema}", style="white"))
    if impacto and item.icone in ("🔴", "🟡"):
        console.print(Text(f"Impacto: {impacto}", style="dim"))
    elif resultado:
        console.print(Text(f"Resultado: {resultado}", style="white"))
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
