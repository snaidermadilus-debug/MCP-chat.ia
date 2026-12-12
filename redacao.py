"""Redação de valores sensíveis sem remover a estrutura do código analisado."""
import re


_CAMPOS = (
    r"(?:[\w.-]*(?:api[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|"
    r"refresh[_-]?token|secret[_-]?key|authorization|database[_-]?url|connection[_-]?string|dsn)|"
    r"[\w.-]+[_\-.](?:token|secret|senha|cookie|bearer)|(?:token|secret|senha|cookie|bearer))"
)
_ATRIBUICAO_COM_VALOR_CITADO = re.compile(
    rf'''(?im)(?P<prefix>(?:["']?{_CAMPOS}["']?\s*[:=]\s*))'''
    r'''(?P<quote>["'])(?P<value>(?:\\.|(?!(?P=quote)).)*?)(?P=quote)'''
)
_ATRIBUICAO_SEM_ASPAS = re.compile(
    rf'''(?im)(?P<prefix>(?:["']?{_CAMPOS}["']?\s*[:=]\s*))'''
    r'''(?P<value>(?:(?:Bearer|Basic)\s+)?(?![$({["'])'''
    r'''(?!(?:string|number|boolean|bigint|symbol|object|unknown|any|never|void|null|undefined|true|false)\b)'''
    r'''(?!(?:process\.env|import\.meta\.env|os\.environ|os\.getenv|getenv|deno\.env)\b)'''
    r'''(?![A-Za-z_$][\w.$]*\s*[\(\[])[^\s,;#]{6,})'''
)
_TOKENS = re.compile(
    r"\b(?:AIza[0-9A-Za-z_-]{25,}|sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b"
)
_CHAVE_PRIVADA = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)


def redigir_conteudo(texto: str) -> str:
    """Oculta somente literais associados a campos secretos e tokens conhecidos."""
    texto = _CHAVE_PRIVADA.sub("[CHAVE PRIVADA REDIGIDA]", str(texto))
    texto = _TOKENS.sub("[SEGREDO REDIGIDO]", texto)
    texto = _ATRIBUICAO_COM_VALOR_CITADO.sub(
        lambda m: f"{m.group('prefix')}{m.group('quote')}[SEGREDO REDIGIDO]{m.group('quote')}",
        texto,
    )
    return _ATRIBUICAO_SEM_ASPAS.sub(
        lambda m: f"{m.group('prefix')}[SEGREDO REDIGIDO]",
        texto,
    )
