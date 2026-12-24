import copy
import datetime
import json
import os
import threading
import uuid


def _agora_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def formatar_data_hora(iso_str):
    """Formata ISO-8601 como 'DD/MM/YYYY · HH:MM'."""
    bruto = str(iso_str or "").strip()
    if not bruto:
        return "--/--/---- · --:--"
    try:
        dt = datetime.datetime.fromisoformat(bruto)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%d/%m/%Y · %H:%M")
    except ValueError:
        return bruto[:16]


def gerar_titulo_conversa(texto, fallback="Nova conversa"):
    """Gera um título curto a partir da primeira mensagem do usuário."""
    for linha in str(texto or "").splitlines():
        limpa = " ".join(linha.strip().split())
        if limpa:
            return limpa[:57] + "..." if len(limpa) > 60 else limpa
    return fallback


def reconstruir_contexto_provedor(mensagens, max_chars=80000):
    """Seleciona mensagens em ordem cronológica respeitando o limite de contexto.

    Retorna (mensagens_restauradas, truncado, total_original).
    """
    originais = [
        m for m in (mensagens or [])
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and str(m.get("content") or "")
    ]
    total = len(originais)
    if not originais:
        return [], False, 0

    selecionadas = []
    acumulado = 0
    for msg in reversed(originais):
        tamanho = len(str(msg.get("content") or ""))
        if selecionadas and acumulado + tamanho > max_chars:
            break
        selecionadas.append(copy.deepcopy(msg))
        acumulado += tamanho

    selecionadas.reverse()
    truncado = len(selecionadas) < total
    return selecionadas, truncado, total


class HistoricoConversas:
    """Armazenamento persistente e compartilhado de conversas do TuxAssist."""

    VERSAO = 1

    def __init__(self, caminho):
        self.caminho = os.path.abspath(os.path.expanduser(caminho))
        self._lock = threading.RLock()
        self.dados = self._carregar()

    def _estado_vazio(self):
        return {
            "versao": self.VERSAO,
            "conversa_ativa_id": "",
            "conversas": [],
        }

    def _normalizar_mensagem(self, msg, conversa_id):
        if not isinstance(msg, dict):
            return None
        role = "user" if msg.get("role") == "user" else "assistant"
        content = str(msg.get("content") if msg.get("content") is not None else msg.get("text") or "")
        return {
            "id": str(msg.get("id") or uuid.uuid4()),
            "role": role,
            "content": content,
            "timestamp": str(msg.get("timestamp") or _agora_iso()),
            "conversa_id": str(msg.get("conversa_id") or conversa_id),
            "estado": str(msg.get("estado") or ("enviada" if role == "user" else "concluida")),
            "turno": int(msg.get("turno") or 1),
            "provedor": str(msg.get("provedor") or ""),
            "modelo": str(msg.get("modelo") or ""),
        }

    def _normalizar_conversa(self, conv):
        if not isinstance(conv, dict):
            return None
        cid = str(conv.get("id") or uuid.uuid4())
        mensagens = []
        for m in conv.get("mensagens") or []:
            norm = self._normalizar_mensagem(m, cid)
            if norm is not None:
                mensagens.append(norm)
        titulo = str(conv.get("titulo") or "").strip()
        if not titulo:
            primeira_user = next((m["content"] for m in mensagens if m["role"] == "user"), "")
            titulo = gerar_titulo_conversa(primeira_user)
        agora = _agora_iso()
        return {
            "id": cid,
            "titulo": titulo,
            "criada_em": str(conv.get("criada_em") or agora),
            "atualizada_em": str(conv.get("atualizada_em") or (mensagens[-1]["timestamp"] if mensagens else agora)),
            "provedor": str(conv.get("provedor") or ""),
            "modelo": str(conv.get("modelo") or ""),
            "cwd": str(conv.get("cwd") or ""),
            "mensagens": mensagens,
        }

    def _carregar(self):
        with self._lock:
            if not os.path.exists(self.caminho):
                return self._estado_vazio()
            try:
                with open(self.caminho, "r", encoding="utf-8") as arquivo:
                    bruto = json.load(arquivo)
            except (OSError, json.JSONDecodeError):
                return self._estado_vazio()

            if not isinstance(bruto, dict):
                return self._estado_vazio()
            conversas = []
            ids_vistos = set()
            for item in bruto.get("conversas") or []:
                norm = self._normalizar_conversa(item)
                if norm and norm["id"] not in ids_vistos:
                    conversas.append(norm)
                    ids_vistos.add(norm["id"])
            ativa = str(bruto.get("conversa_ativa_id") or "")
            if ativa and ativa not in ids_vistos:
                ativa = ""
            return {
                "versao": self.VERSAO,
                "conversa_ativa_id": ativa,
                "conversas": conversas,
            }

    def recarregar(self):
        with self._lock:
            self.dados = self._carregar()
            return self.dados

    def salvar(self):
        with self._lock:
            pasta = os.path.dirname(self.caminho)
            if pasta:
                os.makedirs(pasta, mode=0o700, exist_ok=True)
            tmp = f"{self.caminho}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
                    json.dump(self.dados, arquivo, ensure_ascii=False, indent=2)
                    arquivo.write("\n")
                os.replace(tmp, self.caminho)
                os.chmod(self.caminho, 0o600)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

    def _buscar_ref(self, conversa_id):
        for conv in self.dados["conversas"]:
            if conv["id"] == conversa_id:
                return conv
        return None

    def criar_conversa(self, provedor="", modelo="", cwd="", ativar=True, titulo="Nova conversa"):
        with self._lock:
            self.dados = self._carregar()
            agora = _agora_iso()
            conv = {
                "id": str(uuid.uuid4()),
                "titulo": titulo or "Nova conversa",
                "criada_em": agora,
                "atualizada_em": agora,
                "provedor": str(provedor or ""),
                "modelo": str(modelo or ""),
                "cwd": str(cwd or ""),
                "mensagens": [],
            }
            self.dados["conversas"].append(conv)
            if ativar:
                self.dados["conversa_ativa_id"] = conv["id"]
            self.salvar()
            return copy.deepcopy(conv)

    def obter_conversa(self, conversa_id):
        with self._lock:
            self.dados = self._carregar()
            conv = self._buscar_ref(conversa_id)
            return copy.deepcopy(conv) if conv else None

    def obter_ou_criar_ativa(self, provedor="", modelo="", cwd=""):
        with self._lock:
            self.dados = self._carregar()
            ativa_id = self.dados.get("conversa_ativa_id") or ""
            conv = self._buscar_ref(ativa_id) if ativa_id else None
            if conv is not None:
                return copy.deepcopy(conv)
            return self.criar_conversa(provedor=provedor, modelo=modelo, cwd=cwd, ativar=True)

    def definir_ativa(self, conversa_id):
        with self._lock:
            self.dados = self._carregar()
            conv = self._buscar_ref(conversa_id)
            if conv is None:
                return None
            self.dados["conversa_ativa_id"] = conv["id"]
            self.salvar()
            return copy.deepcopy(conv)

    def listar_conversas(self, incluir_vazias=False):
        with self._lock:
            self.dados = self._carregar()
            ativa_id = self.dados.get("conversa_ativa_id") or ""
            itens = []
            for conv in self.dados["conversas"]:
                total = len(conv.get("mensagens") or [])
                if not incluir_vazias and total == 0:
                    continue
                itens.append({
                    "id": conv["id"],
                    "titulo": conv["titulo"],
                    "criada_em": conv["criada_em"],
                    "atualizada_em": conv["atualizada_em"],
                    "provedor": conv.get("provedor", ""),
                    "modelo": conv.get("modelo", ""),
                    "cwd": conv.get("cwd", ""),
                    "total_mensagens": total,
                    "ativa": conv["id"] == ativa_id,
                })
            itens.sort(key=lambda x: x.get("atualizada_em") or "", reverse=True)
            return itens

    def registrar_mensagem(
        self,
        conversa_id,
        role,
        content,
        turno=1,
        estado=None,
        provedor="",
        modelo="",
        msg_id=None,
    ):
        with self._lock:
            self.dados = self._carregar()
            conv = self._buscar_ref(conversa_id)
            if conv is None:
                agora = _agora_iso()
                conv = {
                    "id": str(conversa_id or uuid.uuid4()),
                    "titulo": "Nova conversa",
                    "criada_em": agora,
                    "atualizada_em": agora,
                    "provedor": str(provedor or ""),
                    "modelo": str(modelo or ""),
                    "cwd": "",
                    "mensagens": [],
                }
                self.dados["conversas"].append(conv)

            papel = "user" if role == "user" else "assistant"
            mid = str(msg_id or uuid.uuid4())
            for existente in conv["mensagens"]:
                if existente["id"] == mid:
                    return copy.deepcopy(existente)

            agora = _agora_iso()
            registro = {
                "id": mid,
                "role": papel,
                "content": str(content or ""),
                "timestamp": agora,
                "conversa_id": conv["id"],
                "estado": str(estado or ("enviada" if papel == "user" else "concluida")),
                "turno": int(turno or 1),
                "provedor": str(provedor or conv.get("provedor") or ""),
                "modelo": str(modelo or conv.get("modelo") or ""),
            }
            conv["mensagens"].append(registro)
            if papel == "user" and (not conv.get("titulo") or conv["titulo"] == "Nova conversa"):
                conv["titulo"] = gerar_titulo_conversa(registro["content"])
            conv["atualizada_em"] = agora
            if provedor:
                conv["provedor"] = str(provedor)
            if modelo:
                conv["modelo"] = str(modelo)
            self.salvar()
            return copy.deepcopy(registro)

    def atualizar_mensagem(self, conversa_id, msg_id, content=None, estado=None):
        with self._lock:
            self.dados = self._carregar()
            conv = self._buscar_ref(conversa_id)
            if conv is None:
                return False
            for msg in conv["mensagens"]:
                if msg["id"] == msg_id:
                    if content is not None:
                        msg["content"] = str(content)
                    if estado is not None:
                        msg["estado"] = str(estado)
                    conv["atualizada_em"] = _agora_iso()
                    self.salvar()
                    return True
            return False

    def remover_mensagem(self, conversa_id, msg_id):
        with self._lock:
            self.dados = self._carregar()
            conv = self._buscar_ref(conversa_id)
            if conv is None:
                return False
            antes = len(conv["mensagens"])
            conv["mensagens"] = [m for m in conv["mensagens"] if m.get("id") != msg_id]
            if len(conv["mensagens"]) == antes:
                return False
            if not conv["mensagens"]:
                conv["titulo"] = "Nova conversa"
            conv["atualizada_em"] = _agora_iso()
            self.salvar()
            return True

    def excluir_conversa(self, conversa_id):
        with self._lock:
            self.dados = self._carregar()
            antes = len(self.dados["conversas"])
            self.dados["conversas"] = [
                c for c in self.dados["conversas"] if c["id"] != conversa_id
            ]
            if len(self.dados["conversas"]) == antes:
                return False
            if self.dados.get("conversa_ativa_id") == conversa_id:
                self.dados["conversa_ativa_id"] = ""
            self.salvar()
            return True

    def limpar_todo_historico(self):
        with self._lock:
            self.dados = self._estado_vazio()
            self.salvar()
            return True
