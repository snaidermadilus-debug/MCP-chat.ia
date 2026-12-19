"""Estado de tarefa pequeno e persistente; nunca guarda transcrições nem credenciais."""
import json
import os
import re
import tempfile
import threading
import uuid


_SEGREDOS = re.compile(
    r"(?i)(api[_-]?key|client[_-]?secret|password|passwd|senha|access[_-]?token|refresh[_-]?token|token|secret|secret[_-]?key|authorization|cookie|bearer)(\s*[:=]\s*)[^\s,;]+"
)


def _limpar(valor, limite=500):
    texto = _SEGREDOS.sub(r"\1\2[redigido]", str(valor or ""))
    texto = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{16,}|nvapi-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{25,})\b", "[redigido]", texto)
    return texto[:limite]


def caminho_estado_projeto(caminho_contexto):
    return os.path.join(os.path.dirname(os.path.abspath(caminho_contexto)), "tuxassist_project_state.json")


def carregar_estado_projeto_compartilhado(caminho_contexto):
    """Lê o workspace comum da UI e do CLI; caminhos precisam existir no disco."""
    try:
        with open(caminho_estado_projeto(caminho_contexto), encoding="utf-8") as arquivo:
            salvo = json.load(arquivo)
        if not isinstance(salvo, dict):
            return {}
        resultado = {}
        for campo in ("cwd", "projeto"):
            valor = salvo.get(campo)
            if isinstance(valor, str) and valor:
                real = os.path.realpath(os.path.expanduser(valor))
                if os.path.isdir(real):
                    resultado[campo] = real
        raizes = salvo.get("raizes_autorizadas", [])
        if isinstance(raizes, list):
            resultado["raizes_autorizadas"] = list(dict.fromkeys(
                os.path.realpath(os.path.expanduser(r)) for r in raizes
                if isinstance(r, str) and os.path.isdir(os.path.realpath(os.path.expanduser(r)))
            ))[:20]
        cwd = resultado.get("cwd")
        if cwd:
            coberto = False
            for raiz in resultado.get("raizes_autorizadas", []):
                try:
                    if os.path.commonpath((cwd, raiz)) == raiz:
                        coberto = True
                        break
                except ValueError:
                    continue
            if not coberto:
                return {}
        return resultado
    except (OSError, ValueError, TypeError):
        return {}


def salvar_estado_projeto_compartilhado(caminho_contexto, cwd, projeto, raizes):
    """Persiste atomicamente apenas o escopo do projeto, sem transcrição ou credenciais."""
    caminho = caminho_estado_projeto(caminho_contexto)
    pasta = os.path.dirname(caminho)
    os.makedirs(pasta, exist_ok=True)
    estado = {
        "cwd": os.path.realpath(os.path.expanduser(cwd)),
        "projeto": os.path.realpath(os.path.expanduser(projeto)),
        "raizes_autorizadas": list(dict.fromkeys(
            os.path.realpath(os.path.expanduser(r)) for r in raizes if isinstance(r, str)
        ))[:20],
    }
    fd, temporario = tempfile.mkstemp(prefix=".tuxassist_project.", suffix=".tmp", dir=pasta)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
            json.dump(estado, arquivo, ensure_ascii=False, indent=2)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, caminho)
        try:
            os.chmod(caminho, 0o600)
        except OSError:
            pass
    finally:
        try:
            os.unlink(temporario)
        except FileNotFoundError:
            pass


class ContextoTuxAssist:
    """Mantém CWD, projeto, arquivo ativo, tarefa e operações recentes."""

    def __init__(self, caminho, cwd, session_home=None):
        self.caminho = caminho
        self._lock = threading.RLock()
        # Autorizações concedidas para uma análise valem só nesta sessão e nunca são salvas.
        self.raizes_temporarias_leitura = []
        self.estado = {
            "cwd": os.path.realpath(cwd), "cwd_anterior": "", "projeto": os.path.realpath(cwd),
            "session_home": os.path.realpath(session_home or cwd),
            "arquivo_ativo": "", "tarefa": "", "tarefa_anterior": "",
            "escopo_tarefa": "", "escopos_tarefa": [],
            "pendencias": [], "operacoes": [],
            "pastas_listadas": [], "raizes_autorizadas": [],
            "tarefa_execucao": {},
        }
        self.carregar()
        compartilhado = carregar_estado_projeto_compartilhado(self.caminho)
        self.estado["projeto"] = compartilhado.get("projeto", self.estado.get("projeto", os.path.realpath(cwd)))
        self.estado["raizes_autorizadas"] = compartilhado.get("raizes_autorizadas", self.estado.get("raizes_autorizadas", []))
        self.definir_cwd(compartilhado.get("cwd", cwd), persistir=False)

    def carregar(self):
        try:
            with open(self.caminho, encoding="utf-8") as f:
                salvo = json.load(f)
            if not isinstance(salvo, dict):
                return
            for campo in ("cwd", "cwd_anterior", "projeto", "arquivo_ativo", "tarefa", "tarefa_anterior", "escopo_tarefa"):
                if isinstance(salvo.get(campo), str):
                    self.estado[campo] = _limpar(salvo[campo], 1000)
            tarefa = salvo.get("tarefa_execucao")
            if isinstance(tarefa, dict):
                self.estado["tarefa_execucao"] = self._sanitizar_tarefa(tarefa)

            escopos_salvos = salvo.get("escopos_tarefa", [])
            if isinstance(escopos_salvos, list):
                self.estado["escopos_tarefa"] = [
                    _limpar(x, 1000) for x in escopos_salvos if isinstance(x, str)
                ][:10]

            pendencias = salvo.get("pendencias", [])
            if isinstance(pendencias, list):
                self.estado["pendencias"] = [_limpar(x, 300) for x in pendencias if isinstance(x, str)][:10]

            operacoes = salvo.get("operacoes", [])
            if isinstance(operacoes, list):
                self.estado["operacoes"] = [
                    {"ferramenta": _limpar(x.get("ferramenta", ""), 80), "resumo": _limpar(x.get("resumo", ""), 240)}
                    for x in operacoes[-12:] if isinstance(x, dict)
                ]

            pastas_listadas = salvo.get("pastas_listadas", [])
            if isinstance(pastas_listadas, list):
                self.estado["pastas_listadas"] = [_limpar(x, 1000) for x in pastas_listadas if isinstance(x, str)][-20:]

            raizes_autorizadas = salvo.get("raizes_autorizadas", [])
            if isinstance(raizes_autorizadas, list):
                self.estado["raizes_autorizadas"] = [_limpar(x, 1000) for x in raizes_autorizadas if isinstance(x, str)][-20:]
        except (OSError, ValueError, TypeError):
            pass

    def salvar(self):
        pasta = os.path.dirname(os.path.abspath(self.caminho))
        os.makedirs(pasta, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tuxassist_ctx.", suffix=".tmp", dir=pasta)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.estado, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.caminho)
            try:
                os.chmod(self.caminho, 0o600)
            except OSError:
                pass
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
        salvar_estado_projeto_compartilhado(
            self.caminho, self.estado.get("cwd", os.getcwd()),
            self.estado.get("projeto", self.estado.get("cwd", os.getcwd())),
            self.estado.get("raizes_autorizadas", []),
        )

    def definir_cwd(self, caminho, persistir=True):
        caminho = os.path.realpath(os.path.expanduser(caminho))
        if not os.path.isdir(caminho):
            raise ValueError(f"Diretório inválido: {caminho}")
        with self._lock:
            anterior = self.estado.get("cwd")
            if anterior and os.path.realpath(anterior) != caminho:
                self.estado["cwd_anterior"] = os.path.realpath(anterior)
            self.estado["cwd"] = caminho
            if not self.estado.get("projeto"):
                self.estado["projeto"] = caminho
            if persistir:
                self.salvar()

    @staticmethod
    def _sanitizar_tarefa(tarefa):
        """Normaliza um registro limitado, sem transcrição nem credenciais."""
        campos = ("id", "status", "objetivo", "projeto", "cwd", "escopo", "interrupcao", "criada_em", "atualizada_em")
        resultado = {k: _limpar(tarefa.get(k, ""), 1200) for k in campos}
        for campo, limite in (("etapas", 40), ("evidencias", 80), ("falhas", 80)):
            valores = tarefa.get(campo, [])
            itens = []
            if isinstance(valores, list):
                for valor in valores[-limite:]:
                    if isinstance(valor, dict):
                        itens.append({_limpar(k, 40): _limpar(v, 1200) for k, v in list(valor.items())[:10]
                                      if isinstance(v, (str, int, float, bool)) or v is None})
                    elif isinstance(valor, str):
                        itens.append(_limpar(valor, 1200))
            resultado[campo] = itens
        ledger = tarefa.get("evidencias_turno", {})
        if not isinstance(ledger, dict):
            ledger = {}
        seguro = {}
        for campo in ("arquivos_listados", "pastas_listadas", "comandos_executados", "testes_executados"):
            valores = ledger.get(campo, [])
            seguro[campo] = [_limpar(x, 1000) for x in valores[-80:] if isinstance(x, str)] if isinstance(valores, list) else []
        seguro["cwd_inicial"] = _limpar(ledger.get("cwd_inicial", ""), 1000)
        seguro["ferramentas"] = []
        for item in ledger.get("ferramentas", [])[-80:] if isinstance(ledger.get("ferramentas", []), list) else []:
            if isinstance(item, dict):
                seguro["ferramentas"].append({
                    _limpar(k, 40): _limpar(v, 1000) if isinstance(v, str) else bool(v) if isinstance(v, bool) else _limpar(v, 100)
                    for k, v in list(item.items())[:10]
                })
        seguro["falhas_recuperadas"] = []
        for item in ledger.get("falhas_recuperadas", [])[-40:] if isinstance(ledger.get("falhas_recuperadas", []), list) else []:
            if isinstance(item, dict):
                seguro["falhas_recuperadas"].append({_limpar(k, 40): _limpar(v, 1000) for k, v in list(item.items())[:10]})
        seguro["arquivos_lidos"] = {}
        lidos = ledger.get("arquivos_lidos", {})
        if isinstance(lidos, dict):
            for caminho, dados in list(lidos.items())[-80:]:
                if not isinstance(dados, dict):
                    continue
                seguro["arquivos_lidos"][_limpar(caminho, 1000)] = {
                    "linhas": [int(n) for n in (dados.get("linhas") or []) if str(n).isdigit()][:500],
                    "intervalos": [[int(par[0]), int(par[1])] for par in (dados.get("intervalos") or [])
                                   if isinstance(par, (list, tuple)) and len(par) == 2
                                   and str(par[0]).isdigit() and str(par[1]).isdigit()][:100],
                    "cwd": _limpar(dados.get("cwd", ""), 1000),
                }
        for campo in ("sucessos", "falhas"):
            valores = ledger.get(campo, [])
            seguro[campo] = resultado.get(campo, []) if isinstance(valores, list) else []
        resultado["evidencias_turno"] = seguro
        return resultado

    def iniciar_tarefa(self, objetivo, projeto=None, cwd=None, escopo=None, etapas=None):
        """Cria um plano persistente; conclusão exige validação do chamador."""
        import datetime
        agora = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        passos = etapas or ["executar as ferramentas necessárias", "validar evidências", "apresentar o resultado"]
        tarefa = {
            "id": uuid.uuid4().hex, "status": "em_execucao", "objetivo": _limpar(objetivo, 1200),
            "projeto": os.path.realpath(projeto or self.estado.get("projeto") or os.getcwd()),
            "cwd": os.path.realpath(cwd or self.estado.get("cwd") or os.getcwd()),
            "escopo": _limpar(escopo or "", 1200), "criada_em": agora, "atualizada_em": agora,
            "etapas": [{"descricao": _limpar(p, 240), "status": "pendente"} for p in passos[:40]],
            "evidencias": [], "falhas": [], "interrupcao": "",
        }
        with self._lock:
            self.estado["tarefa_execucao"] = tarefa
            self.salvar()
        return tarefa

    def obter_tarefa_ativa(self):
        with self._lock:
            tarefa = self.estado.get("tarefa_execucao", {})
            if not isinstance(tarefa, dict) or tarefa.get("status") not in ("em_execucao", "interrompida", "aguardando_recuperacao"):
                return None
            return self._sanitizar_tarefa(tarefa)

    def atualizar_tarefa(self, status=None, interrupcao=None):
        import datetime
        with self._lock:
            tarefa = self.estado.get("tarefa_execucao")
            if not isinstance(tarefa, dict) or not tarefa:
                return
            if status:
                tarefa["status"] = _limpar(status, 40)
                if status == "concluida":
                    for etapa in tarefa.get("etapas", []):
                        if isinstance(etapa, dict):
                            etapa["status"] = "concluida"
            if interrupcao is not None:
                tarefa["interrupcao"] = _limpar(interrupcao, 500)
            tarefa["atualizada_em"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
            self.salvar()

    def salvar_evidencias_tarefa(self, evidencias):
        """Guarda apenas evidências estruturadas necessárias para retomar a mesma tarefa."""
        if not isinstance(evidencias, dict):
            return
        arquivos_lidos = {}
        for caminho, dados in list((evidencias.get("arquivos_lidos") or {}).items())[-80:]:
            if not isinstance(dados, dict):
                continue
            intervalos = []
            for par in (dados.get("intervalos") or []):
                if not isinstance(par, (list, tuple)) or len(par) != 2:
                    continue
                try:
                    inicio, fim = int(par[0]), int(par[1])
                except (TypeError, ValueError):
                    continue
                if 1 <= inicio <= fim <= 200_000:
                    intervalos.append([inicio, fim])
            arquivos_lidos[_limpar(caminho, 1000)] = {
                "linhas": [int(n) for n in (dados.get("linhas") or []) if str(n).isdigit()][:500],
                "intervalos": intervalos[:100],
                "cwd": _limpar(dados.get("cwd", ""), 1000),
            }
        chaves_texto = ("arquivos_listados", "pastas_listadas", "comandos_executados", "testes_executados")
        ledger = {k: [_limpar(x, 1000) for x in (evidencias.get(k) or [])[-80:]] for k in chaves_texto}
        ledger["arquivos_lidos"] = arquivos_lidos
        ledger["sucessos"] = self._sanitizar_tarefa({"evidencias": evidencias.get("sucessos", [])})["evidencias"]
        ledger["falhas"] = self._sanitizar_tarefa({"falhas": evidencias.get("falhas", [])})["falhas"]
        ledger["ferramentas"] = self._sanitizar_tarefa({"evidencias_turno": {"ferramentas": evidencias.get("ferramentas", [])}})["evidencias_turno"]["ferramentas"]
        ledger["falhas_recuperadas"] = self._sanitizar_tarefa({"evidencias_turno": {"falhas_recuperadas": evidencias.get("falhas_recuperadas", [])}})["evidencias_turno"]["falhas_recuperadas"]
        ledger["cwd_inicial"] = _limpar(evidencias.get("cwd_inicial", ""), 1000)
        with self._lock:
            tarefa = self.estado.get("tarefa_execucao")
            if not isinstance(tarefa, dict) or not tarefa:
                return
            tarefa["evidencias_turno"] = ledger
            self.salvar()

    def registrar_evento_tarefa(self, ferramenta, resultado, sucesso, alvo="", tipo_erro=""):
        """Persiste resultados observados; uma falha permanece explicitamente registrada."""
        import datetime
        with self._lock:
            tarefa = self.estado.get("tarefa_execucao")
            if not isinstance(tarefa, dict) or not tarefa:
                return
            evento = {"ferramenta": _limpar(ferramenta, 80), "alvo": _limpar(alvo, 300),
                      "resultado": _limpar(resultado, 1200), "sucesso": bool(sucesso),
                      "tipo_erro": _limpar(tipo_erro, 40)}
            tarefa.setdefault("evidencias", []).append(evento)
            tarefa["evidencias"] = tarefa["evidencias"][-80:]
            if sucesso:
                for etapa in tarefa.get("etapas", []):
                    if isinstance(etapa, dict) and etapa.get("descricao") == "executar as ferramentas necessárias":
                        etapa["status"] = "concluida"
                        break
            if not sucesso:
                tarefa.setdefault("falhas", []).append(evento)
                tarefa["falhas"] = tarefa["falhas"][-80:]
                if tipo_erro in ("timeout", "conexao", "ferramenta", "codigo_retorno"):
                    tarefa["status"] = "aguardando_recuperacao"
            tarefa["atualizada_em"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
            self.salvar()

    def definir_projeto(self, caminho, persistir=True):
        caminho = os.path.realpath(os.path.expanduser(caminho))
        if not os.path.isdir(caminho):
            raise ValueError(f"Raiz do projeto inválida: {caminho}")
        with self._lock:
            self.estado["projeto"] = caminho
            if persistir:
                self.salvar()

    def definir_raizes_autorizadas(self, raizes, persistir=True):
        limpas = list(dict.fromkeys(os.path.realpath(os.path.expanduser(r)) for r in raizes if isinstance(r, str)))
        with self._lock:
            self.estado["raizes_autorizadas"] = limpas[:20]
            if persistir:
                self.salvar()

    def definir_escopo_tarefa(self, escopo, escopos=None, persistir=True):
        """Registra o alvo explícito da tarefa atual (pasta/arquivo/projeto), sem trocar o projeto ativo."""
        def _normalizar(valor):
            texto = str(valor or "").strip()
            if not texto:
                return ""
            try:
                real = os.path.realpath(os.path.expanduser(texto))
                if os.path.exists(real):
                    return real
            except (OSError, TypeError, ValueError):
                pass
            return _limpar(texto, 1000)

        primario = _normalizar(escopo)
        if escopos is None:
            lista = [primario] if primario else []
        else:
            lista = []
            for item in escopos:
                norm = _normalizar(item)
                if norm and norm not in lista:
                    lista.append(norm)
            if primario and primario not in lista:
                lista.insert(0, primario)
        with self._lock:
            self.estado["escopo_tarefa"] = primario
            self.estado["escopos_tarefa"] = lista[:10]
            if persistir:
                self.salvar()

    def obter_escopo_tarefa(self):
        with self._lock:
            return self.estado.get("escopo_tarefa", "")

    def raizes_efetivas(self):
        """Fonte única das raízes efetivas da sessão: persistentes + temporárias de leitura."""
        with self._lock:
            raizes = list(self.estado.get("raizes_autorizadas", []))
            for raiz in self.raizes_temporarias_leitura:
                if raiz not in raizes:
                    raizes.append(raiz)
            return list(dict.fromkeys(raizes))

    def adicionar_raiz_temporaria_leitura(self, raiz):
        raiz = os.path.realpath(os.path.expanduser(raiz))
        with self._lock:
            if raiz not in self.raizes_temporarias_leitura:
                self.raizes_temporarias_leitura.append(raiz)

    def definir_raizes_temporarias_leitura(self, raizes):
        limpas = []
        for raiz in raizes or []:
            if not isinstance(raiz, str):
                continue
            try:
                real = os.path.realpath(os.path.expanduser(raiz))
            except (OSError, TypeError, ValueError):
                continue
            if os.path.isdir(real) and real not in limpas:
                limpas.append(real)
        with self._lock:
            self.raizes_temporarias_leitura = limpas

    def remover_raiz_temporaria_leitura(self, raiz):
        """Remove a marca temporária quando a pasta recebe autorização explícita completa."""
        raiz = os.path.realpath(os.path.expanduser(raiz))
        with self._lock:
            restantes = []
            for item in self.raizes_temporarias_leitura:
                try:
                    coberto = os.path.commonpath((raiz, os.path.realpath(item))) == raiz
                except ValueError:
                    coberto = False
                if not coberto:
                    restantes.append(item)
            self.raizes_temporarias_leitura = restantes

    def registrar_pedido(self, pedido):
        pedido = _limpar(pedido, 500)
        if (not pedido or "[redigido]" in pedido.lower()
                or re.search(r"(?i)\b(?:senha|password|token|secret|api.?key|credential|cookie|chave privada)\s*(?:[:=]|é|eh)\s*\S+", pedido)):
            return
        with self._lock:
            anterior = self.estado.get("tarefa", "")
            if anterior and anterior != pedido:
                self.estado["tarefa_anterior"] = anterior
            self.estado["tarefa"] = pedido
            self.salvar()

    def registrar_operacao(self, ferramenta, resumo, arquivo=""):
        with self._lock:
            self.estado["operacoes"].append({"ferramenta": _limpar(ferramenta, 80), "resumo": _limpar(resumo, 240)})
            self.estado["operacoes"] = self.estado["operacoes"][-12:]
            if arquivo:
                self.estado["arquivo_ativo"] = _limpar(arquivo, 1000)
            self.salvar()

    def registrar_pastas_listadas(self, resultado):
        """Guarda somente caminhos de diretórios existentes, nunca a saída completa."""
        texto = str(resultado)
        base = self.estado["cwd"]
        cabecalho_abs = re.search(r"Absoluto:\s*([^\)\n]+)\)", texto)
        if cabecalho_abs:
            candidato = os.path.realpath(cabecalho_abs.group(1).strip())
            if os.path.isdir(candidato):
                base = candidato
        with self._lock:
            for linha in texto.splitlines():
                if linha.startswith("[DIR]"):
                    relativo = linha.split(None, 1)[-1].rstrip("/")
                    caminho = os.path.realpath(os.path.join(base, relativo))
                    if os.path.isdir(caminho):
                        self.estado["pastas_listadas"].append(caminho)
            self.estado["pastas_listadas"] = list(dict.fromkeys(self.estado["pastas_listadas"]))[-20:]
            self.salvar()

    def registrar_listagem_local(self, caminho=None):
        caminho = os.path.realpath(caminho or self.estado["cwd"])
        if not os.path.isdir(caminho):
            return
        ignorados = {"__pycache__", "node_modules", "venv", ".cache", "build", "dist"}
        try:
            nomes = sorted(os.listdir(caminho))
        except OSError:
            return
        with self._lock:
            for nome in nomes:
                if nome.startswith(".") or nome in ignorados:
                    continue
                alvo = os.path.join(caminho, nome)
                if os.path.isdir(alvo):
                    self.estado["pastas_listadas"].append(os.path.realpath(alvo))
            self.estado["pastas_listadas"] = list(dict.fromkeys(self.estado["pastas_listadas"]))[-20:]
            self.salvar()

    def prompt(self):
        with self._lock:
            s = self.estado
            operacoes = "; ".join(f"{x['ferramenta']}: {x['resumo']}" for x in s["operacoes"][-5:]) or "nenhuma"
            raizes = list(dict.fromkeys(list(s.get("raizes_autorizadas", [])) + list(self.raizes_temporarias_leitura)))
            escopo = s.get("escopo_tarefa") or ""
            escopos = s.get("escopos_tarefa") or ([escopo] if escopo else [])
            escopo_txt = ", ".join(escopos) if escopos else "não definido (use o CWD para pedidos implícitos)"
            tarefa = s.get("tarefa_execucao") if isinstance(s.get("tarefa_execucao"), dict) else {}
            tarefa_ativa = tarefa if tarefa.get("status") in ("em_execucao", "interrompida", "aguardando_recuperacao") else None
            estado_tarefa = ""
            if tarefa_ativa:
                etapas_pendentes = [x.get("descricao", "") for x in tarefa_ativa.get("etapas", [])
                                    if isinstance(x, dict) and x.get("status") != "concluida"]
                evidencias_tarefa = tarefa_ativa.get("evidencias", [])[-6:]
                falhas_tarefa = tarefa_ativa.get("falhas", [])[-4:]
                estado_tarefa = (
                    "\nTAREFA ATIVA RETOMÁVEL (persistida; mesmo objetivo e projeto):\n"
                    f"- ID/status: {tarefa_ativa.get('id')} / {tarefa_ativa.get('status')}\n"
                    f"- Objetivo: {tarefa_ativa.get('objetivo')}\n"
                    f"- Escopo/projeto: {tarefa_ativa.get('escopo') or tarefa_ativa.get('cwd')} / {tarefa_ativa.get('projeto')}\n"
                    f"- Etapas ainda não confirmadas: {', '.join(etapas_pendentes) or 'nenhuma etapa declarada'}\n"
                    f"- Resultados recentes de ferramentas: {evidencias_tarefa}\n"
                    f"- Falhas preservadas: {falhas_tarefa}\n"
                )
            return (
                "\n\nESTADO OPERACIONAL ATUAL (fonte única de verdade; atualize após ferramentas):\n"
                f"- Diretório de trabalho (CWD): {s['cwd']}\n- Diretório anterior: {s.get('cwd_anterior') or 'nenhum'}\n- Projeto ativo (PROJECT_ROOT): {s['projeto']}\n"
                f"- SESSION_HOME: {s['session_home']}\n"
                f"- Escopo da tarefa atual: {escopo_txt}\n"
                f"- ALLOWED_ROOTS (raízes autorizadas; temporárias somente leitura incluídas): {', '.join(raizes) or s['projeto']}\n"
                f"- Arquivo ativo: {s['arquivo_ativo'] or 'nenhum identificado'}\n"
                f"- Tarefa mais recente: {s['tarefa'] or 'nenhuma'}\n"
                f"- Tarefa anterior: {s.get('tarefa_anterior') or 'nenhuma'}\n- Operações recentes: {operacoes}\n"
                f"{estado_tarefa}"
                "REGRAS DE ESCOPO E INTEGRIDADE:\n"
                "- 'esta pasta' significa o CWD acima; 'este projeto' significa o Projeto ativo; 'a pasta X' significa exatamente X. "
                "Use o caminho do Escopo da tarefa atual em TODAS as ferramentas. Nunca troque de projeto silenciosamente, "
                "nunca analise projetos vizinhos/antigos por conta própria e só trate múltiplos projetos se o pedido citar vários explicitamente.\n"
                "- Operações de outra tarefa não são evidência. Na retomada da mesma tarefa, use apenas os resultados persistidos acima e retome etapas pendentes; não repita operações que já tiveram sucesso. "
                "não reutilize leituras anteriores nem misture arquivos de projetos diferentes.\n"
                "- Se uma ferramenta falhar, registre a falha, não afirme que leu/explorou o que falhou e interrompa conclusões dependentes.\n"
                "- Para cada achado, informe Arquivo, Linha, Trecho/evidência, Explicação, Impacto, Confiança e Método, "
                "classificando como Erro confirmado / Possível problema / Sugestão de melhoria / Não foi possível verificar. "
                "Hipótese não é erro confirmado; sem evidência, use 'Não foi possível verificar'.\n"
                "Mantenha continuidade com este estado. Não diga que mudou de diretório sem usar a ferramenta ou confirmar a mudança. "
                "Use caminhos relativos ao diretório atual quando o usuário disser aqui/essa pasta. Após uma falha, leia o erro e diagnostique antes de tentar outra vez. "
                "Mensagens curtas ou com erros de digitação devem ser interpretadas com a tarefa anterior e o histórico da conversa, sem pedir para o usuário repetir. "
                "Em pedidos de análise de pasta, explore automaticamente a estrutura e leia os arquivos relevantes; não pergunte ao usuário quais arquivos ler."
            )
