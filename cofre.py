"""cofre.py — cofre criptografado das chaves de API do TuxAssist.

Como funciona
-------------
* As chaves (gemini, groq, openai, nvidia) ficam num único arquivo criptografado com Fernet
  (AES-128-CBC + HMAC-SHA256, da biblioteca 'cryptography'):  tuxassist_chaves.enc
  (na mesma pasta do chat.py).
* A chave de criptografia ("chave mestra") fica SEPARADA do cofre, em
  ~/.tuxassist/master.key (pasta 0700, arquivo 0600). Quem copiar só o cofre
  não consegue ler nada.
* Nenhuma chave é gravada em texto puro. Escrita atômica (arquivo temporário + replace).
* Se o cofre ou a chave mestra estiverem ausentes/ilegíveis, o arquivo antigo NÃO é
  apagado: ele é renomeado para *.invalido antes de criar um novo.

Instalação no Termux:
    pkg install python-cryptography
"""
import json
import os
import tempfile
import time

try:
    from cryptography.fernet import Fernet, InvalidToken
    _CRIPTO = True
except ImportError:  # o chat.py avisa o usuário via estado "sem_cripto"
    Fernet = None
    _CRIPTO = False

    class InvalidToken(Exception):
        pass

PROVEDORES = ("gemini", "groq", "openai", "nvidia")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ARQUIVO_CHAVES = os.path.join(BASE_DIR, "tuxassist_chaves.enc")
PASTA_MASTER = os.path.join(os.path.expanduser("~"), ".tuxassist")
ARQUIVO_MASTER = os.path.join(PASTA_MASTER, "master.key")

MSG_SEM_CRIPTO = ("Biblioteca 'cryptography' ausente — instale com: "
                  "pkg install python-cryptography")


class CofreErro(Exception):
    """Erro ao ler/gravar o cofre de chaves."""


# ── utilitários de arquivo ─────────────────────────────────────────────────────────────────────
def _gravar_privado(caminho, dados: bytes):
    """Grava de forma atômica com permissão 0600."""
    pasta = os.path.dirname(caminho) or "."
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tuxassist_cofre.", suffix=".tmp", dir=pasta)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, caminho)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    try:
        os.chmod(caminho, 0o600)
    except OSError:
        pass


def _ler_bytes(caminho):
    with open(caminho, "rb") as f:
        return f.read()


def _arquivar_invalido(caminho):
    """Preserva um arquivo problemático renomeando-o para <nome>.invalido."""
    if not os.path.exists(caminho):
        return
    destino = caminho + ".invalido"
    if os.path.exists(destino):
        destino = f"{destino}.{int(time.time())}"
    os.replace(caminho, destino)


def _ler_master():
    """Retorna os bytes da chave mestra, ou None se não existir."""
    try:
        return _ler_bytes(ARQUIVO_MASTER).strip() or None
    except FileNotFoundError:
        return None
    except OSError as e:
        raise CofreErro(f"Não consegui ler a chave mestra: {e}")


def _master_valida(master):
    try:
        Fernet(master)
        return True
    except Exception:
        return False


def _garantir_master():
    """Devolve uma chave mestra válida; cria (ou recria, arquivando a inválida) se preciso."""
    master = _ler_master()
    if master is not None and _master_valida(master):
        return master
    if master is not None:
        _arquivar_invalido(ARQUIVO_MASTER)
    master = Fernet.generate_key()
    try:
        _gravar_privado(ARQUIVO_MASTER, master + b"\n")
    except OSError as e:
        raise CofreErro(f"Não consegui gravar a chave mestra em {ARQUIVO_MASTER}: {e}")
    return master


def _gravar_cofre(chaves, master):
    token = Fernet(master).encrypt(json.dumps(chaves, ensure_ascii=False).encode("utf-8"))
    try:
        _gravar_privado(ARQUIVO_CHAVES, token)
    except OSError as e:
        raise CofreErro(f"Não consegui gravar o cofre em {ARQUIVO_CHAVES}: {e}")


# ── API usada pelo chat.py ─────────────────────────────────────────────────────────────────────
def disponivel():
    """True se a biblioteca 'cryptography' está instalada."""
    return _CRIPTO


def carregar_todas():
    """Retorna (chaves, estado).

    chaves: {"gemini": "...", ...} (descriptografadas, só na memória)
    estado: "ok" | "vazio" | "sem_cripto" | "sem_master" | "corrompido"
    """
    if not _CRIPTO:
        return {}, "sem_cripto"
    if not os.path.exists(ARQUIVO_CHAVES):
        return {}, "vazio"
    try:
        master = _ler_master()
    except CofreErro:
        return {}, "sem_master"
    if master is None:
        return {}, "sem_master"
    try:
        bruto = Fernet(master).decrypt(_ler_bytes(ARQUIVO_CHAVES))
        dados = json.loads(bruto.decode("utf-8"))
    except (InvalidToken, ValueError, OSError):
        return {}, "corrompido"
    if not isinstance(dados, dict):
        return {}, "corrompido"
    chaves = {p: v for p, v in dados.items()
              if p in PROVEDORES and isinstance(v, str) and v}
    return chaves, "ok"


def salvar(provedor, chave):
    """Grava (ou substitui) a chave de um provedor no cofre criptografado."""
    if provedor not in PROVEDORES:
        raise CofreErro(f"Provedor desconhecido: {provedor}")
    chave = (chave or "").strip()
    if not chave:
        raise CofreErro("A chave não pode ficar vazia.")
    if not _CRIPTO:
        raise CofreErro(MSG_SEM_CRIPTO)

    master = _garantir_master()
    chaves, estado = carregar_todas()
    if estado in ("sem_master", "corrompido"):
        _arquivar_invalido(ARQUIVO_CHAVES)  # nunca destrói o cofre antigo
        chaves = {}
    chaves[provedor] = chave
    _gravar_cofre(chaves, master)


def apagar(provedor):
    """Remove a chave de um provedor do cofre. Retorna True se havia algo para apagar."""
    if not _CRIPTO:
        raise CofreErro(MSG_SEM_CRIPTO)
    chaves, estado = carregar_todas()
    if estado != "ok" or provedor not in chaves:
        return False
    del chaves[provedor]
    _gravar_cofre(chaves, _garantir_master())
    return True


def master_texto():
    """Texto da chave mestra (para o chat.py removê-la de qualquer saída). '' se não existir."""
    try:
        m = _ler_master()
        return m.decode("utf-8", errors="ignore") if m else ""
    except CofreErro:
        return ""


def mascarar(chave):
    """Mostra só os 4 últimos caracteres."""
    if not chave:
        return ""
    if len(chave) <= 8:
        return "••••"
    return "••••" + chave[-4:]


def diagnostico():
    """Informações para o comando /chaves."""
    ok = True
    for caminho, esperado_dir in ((ARQUIVO_CHAVES, False), (ARQUIVO_MASTER, False), (PASTA_MASTER, True)):
        if os.path.exists(caminho):
            try:
                tipo_ok = os.path.isdir(caminho) if esperado_dir else os.path.isfile(caminho)
                if not tipo_ok or (os.stat(caminho).st_mode & 0o077):
                    ok = False
            except OSError:
                ok = False
    return {
        "cripto": _CRIPTO,
        "arquivo_chaves": ARQUIVO_CHAVES,
        "arquivo_master": ARQUIVO_MASTER,
        "permissoes_ok": ok,
    }
