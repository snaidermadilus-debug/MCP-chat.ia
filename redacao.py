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
    r"nvapi-[A-Za-z0-9_-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|"
    r"mfa\.[\w-]{80,}|[\w-]{24}\.[\w-]{6}\.[\w-]{25,})\b"
)
_CHAVE_PRIVADA = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)
_POSSIVEL_SEGREDO = re.compile(
    r"(?i)(?:api[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|"
    r"refresh[_-]?token|secret[_-]?key|authorization|database[_-]?url|"
    r"connection[_-]?string|dsn|token|secret|senha|cookie|bearer|"
    r"AIza|sk-|gsk_|nvapi-|gh[pousr]_|github_pat_|AKIA|mfa\.|"
    r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY)"
)
_CREDENCIAIS_COMANDO = re.compile(
    r"(?i)(?:^|[^a-z0-9_])(?:"
    r"\.env(?:\.[a-z0-9_-]+)?|\.ssh|\.gnupg|\.aws|\.tuxassist|\.git(?:/|\\|\s|$)|"
    r"tuxassist_(?:config|context|web_config)\.json|tuxassist_chaves\.enc|cofre\.py|"
    r"auth\.json|chatgpt_auth\.json|credentials?\.json|tokens?\.json|cookies\.sqlite|"
    r"\.netrc|\.npmrc|\.pypirc|\.git-credentials|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)|secrets?\.|credentials?\."
    r")"
)


def comando_menciona_credenciais(comando: str) -> bool:
    """Detecta nomes de arquivos/diretórios sensíveis citados em comandos de shell."""
    comando_seguro = re.sub(r"(?i)\.env\.(?:example|sample|template)\b", "", str(comando or ""))
    return bool(_CREDENCIAIS_COMANDO.search(comando_seguro))


def redigir_conteudo(texto: str) -> str:
    """Oculta somente literais associados a campos secretos e tokens conhecidos."""
    texto = str(texto)
    if not _POSSIVEL_SEGREDO.search(texto):
        return texto
    texto = _CHAVE_PRIVADA.sub("[CHAVE PRIVADA REDIGIDA]", texto)
    texto = _TOKENS.sub("[SEGREDO REDIGIDO]", texto)
    texto = _ATRIBUICAO_COM_VALOR_CITADO.sub(
        lambda m: f"{m.group('prefix')}{m.group('quote')}[SEGREDO REDIGIDO]{m.group('quote')}",
        texto,
    )
    return _ATRIBUICAO_SEM_ASPAS.sub(
        lambda m: f"{m.group('prefix')}[SEGREDO REDIGIDO]",
        texto,
    )
