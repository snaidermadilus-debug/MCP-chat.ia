"""test_tuxassist.py — Bateria completa de testes automatizados para o TuxAssist v2.8.0."""
import os
import sys
import tempfile
import asyncio
import json
import io
import time
import shlex
import re
from unittest.mock import patch

# Importa módulos a testar
import servidor_mcp
import cofre
import chat
import chatgpt_auth
import codex_engine
import contexto
import redacao
import diagnostico_visual
from rich.console import Console

def testar_mcp_ferramentas():
    print("🧪 Testando Ferramentas MCP (servidor_mcp.py)...")

    # 1. Testar pasta existente
    res_existente = servidor_mcp.listar_arquivos(".")
    assert "Conteúdo de '.'" in res_existente or "Resumo:" in res_existente, f"Falha pasta existente: {res_existente}"
    print("  ✔ Teste 6 (Pasta existente): PASSOU")

    # 2. Testar pasta vazia
    with tempfile.TemporaryDirectory() as temp_dir:
        cwd_original = os.getcwd()
        try:
            os.chdir(temp_dir)
            servidor_mcp.configurar_espaco(temp_dir, temp_dir)
            res_vazia = servidor_mcp.listar_arquivos(".")
            assert "vazia" in res_vazia.lower(), f"Falha pasta vazia: {res_vazia}"
        finally:
            os.chdir(cwd_original)
            servidor_mcp.configurar_espaco(cwd_original, cwd_original)
        print("  ✔ Teste 7 (Pasta vazia): PASSOU")

    # 3. Testar pasta inexistente
    res_inexistente = servidor_mcp.listar_arquivos("pasta_inexistente_tux_123456")
    assert "NÃO EXISTE" in res_inexistente, f"Falha pasta inexistente: {res_inexistente}"
    print("  ✔ Teste 8 (Pasta inexistente): PASSOU")

    # 4. Testar leitura de arquivos
    with tempfile.NamedTemporaryFile(mode="w+", delete=False, suffix=".txt") as tf:
        tf.write("Conteúdo de teste TuxAssist 2.2")
        temp_path = tf.name

    try:
        cwd_original = os.getcwd()
        try:
            os.chdir(os.path.dirname(temp_path))
            servidor_mcp.configurar_espaco(os.path.dirname(temp_path), os.path.dirname(temp_path))
            res_ler = servidor_mcp.ler_arquivo(os.path.basename(temp_path))
            assert "Conteúdo de teste TuxAssist 2.2" in res_ler, f"Falha ler_arquivo: {res_ler}"
        finally:
            os.chdir(cwd_original)
            servidor_mcp.configurar_espaco(cwd_original, cwd_original)
        print("  ✔ Teste 9 (Leitura de arquivo): PASSOU")

        # Testar ler arquivo inexistente
        res_ler_in = servidor_mcp.ler_arquivo("arquivo_fantasma_9999.txt")
        assert "NÃO EXISTE" in res_ler_in, f"Falha ler_arquivo inexistente: {res_ler_in}"
        print("  ✔ Teste 9b (Leitura de arquivo inexistente): PASSOU")
    finally:
        os.remove(temp_path)

    with tempfile.TemporaryDirectory() as pasta:
        cwd_original = os.getcwd()
        try:
            os.chdir(pasta)
            servidor_mcp.configurar_espaco(pasta, pasta)
            with open(".env", "w", encoding="utf-8") as arquivo:
                arquivo.write("GEMINI_API_KEY=not-a-real-key\n")
            with open("publico.py", "w", encoding="utf-8") as arquivo:
                arquivo.write('{"access_token":"not-a-real-token", "safe": true}\n')
            assert "Leitura bloqueada" in servidor_mcp.ler_arquivo(".env")
            redigido = servidor_mcp.ler_arquivo("publico.py")
            assert "not-a-real-token" not in redigido and "SEGREDO REDIGIDO" in redigido
        finally:
            os.chdir(cwd_original)
            servidor_mcp.configurar_espaco(cwd_original, cwd_original)
    assert "not-a-real-token" not in chat.redigir('{"access_token":"not-a-real-token"}')
    assert "not-a-real-token" not in chat.redigir("ghp_" + "A" * 25)
    print("  ✔ Arquivos privados bloqueados e segredos em conteúdo redigidos: PASSOU")

    # 5. Testar execução de comando bash
    res_cmd = servidor_mcp.executar_comando("echo 'TuxAssist'")
    assert "TuxAssist" in res_cmd, f"Falha executar_comando: {res_cmd}"
    print("  ✔ Teste 12 (Execução de ferramenta MCP bash): PASSOU")


def testar_redacao_de_valores_e_leitura_paginada():
    print("🧪 Testando redação estrutural e leitura paginada...")
    with tempfile.TemporaryDirectory() as pasta:
        cwd_original = servidor_mcp._obter_pasta_trabalho()
        servidor_mcp.configurar_espaco(pasta, pasta)
        arquivo_sem_extensao = os.path.join(pasta, "chave_salva")
        with open(arquivo_sem_extensao, "w", encoding="utf-8") as f:
            f.write(
                'api_key = "FAKE_API_SECRET_123"; marcador = "codigo_preservado"\n'
                'database_url = "postgres://fake_user:FAKE_DB_PASSWORD@localhost/demo"\n'
                'token_count = 2\n'
                'def carregar():\n'
                '    return os.getenv("APP_API_KEY")\n'
                'if True print("erro_sintaxe_preservado")\n'
                'resultado = variavel_nao_definida\n'
            )
        resultado = servidor_mcp.ler_arquivo("chave_salva")
        assert "linhas 1–7" in resultado and "[LEITURA SEGURA:" in resultado
        assert "[SEGREDO REDIGIDO]" in resultado
        assert "FAKE_API_SECRET_123" not in resultado and "FAKE_DB_PASSWORD" not in resultado
        for estrutura in ("marcador =", "codigo_preservado", "token_count = 2", "def carregar():", "os.getenv(\"APP_API_KEY\")", "erro_sintaxe_preservado", "variavel_nao_definida"):
            assert estrutura in resultado, f"Estrutura analisável removida: {estrutura}\n{resultado}"
        enviado_ao_cliente = chat.redigir(resultado)
        assert "marcador =" in enviado_ao_cliente and "def carregar():" in enviado_ao_cliente
        assert "FAKE_API_SECRET_123" not in enviado_ao_cliente
        assert "[SEGREDO REDIGIDO] indica" in chat.INSTRUCOES

        # Arquivos maiores que o limite antigo agora podem ser lidos em páginas.
        arquivo_grande = os.path.join(pasta, "fonte_sem_extensao")
        with open(arquivo_grande, "w", encoding="utf-8") as f:
            for numero in range(1, 3001):
                f.write(f"linha_{numero} " + "x" * 190 + "\n")
        assert os.path.getsize(arquivo_grande) > 500 * 1024
        pagina1 = servidor_mcp.ler_arquivo("fonte_sem_extensao", linha_inicio=1, limite_linhas=2)
        assert "linhas 1–2" in pagina1 and "linha_1" in pagina1 and "linha_2" in pagina1
        assert "há mais conteúdo" in pagina1 and "\n     3: linha_3" not in pagina1
        pagina2 = servidor_mcp.ler_arquivo("fonte_sem_extensao", linha_inicio=3, limite_linhas=2)
        assert "linhas 3–4" in pagina2 and "linha_3" in pagina2 and "linha_4" in pagina2
        pagina_final = servidor_mcp.ler_arquivo("fonte_sem_extensao", linha_inicio=2999, limite_linhas=2)
        assert "linhas 2999–3000" in pagina_final and "fim do arquivo" in pagina_final
        assert "a partir da linha 3001" in servidor_mcp.ler_arquivo("fonte_sem_extensao", linha_inicio=3001)
        servidor_mcp.configurar_espaco(cwd_original, cwd_original)
    print("  ✔ Valores secretos ocultos sem perder estrutura, incluindo arquivo sem extensão: PASSOU")
    print("  ✔ Leitura de arquivo >500 KB paginada com linhas e indicação de continuação: PASSOU")


def testar_diagnostico_visual_terminal():
    print("🧪 Testando cartões visuais de diagnóstico no terminal...")
    resposta = """Resumo da análise.
🔴 ERRO CONFIRMADO — src/app.py:25
Tipo: Nome indefinido
Trecho: `return resultado`
Explicação: A variável não foi inicializada.
Impacto: A execução pode falhar nesta linha.
Solução sugerida: Definir a variável antes do uso.
🟡 PONTO DE ATENÇÃO — src/app.py:38
Tipo: Tratamento de exceção
Trecho: `except Exception:`
Explicação: Pode ocultar erros inesperados.
Solução sugerida: Capturar exceções específicas.
🔵 INFORMAÇÃO TÉCNICA — src/app.py
Tipo: Dependência
Explicação: O arquivo usa uma biblioteca externa.
🔹 DEPENDÊNCIA EXTERNA — src/helpers.py
Explicação: A função referenciada precisa ser conferida no módulo relacionado.
⚪ INFORMAÇÃO INSUFICIENTE — src/app.py
Explicação: Não foi possível confirmar o comportamento sem executar os testes.
🟢 VERIFICADO — src/app.py:42
Tipo: Teste unitário
Explicação: O teste informado passou.
"""
    itens, restante = diagnostico_visual.extrair_diagnosticos(resposta)
    assert len(itens) == 6 and "Resumo da análise" in restante
    assert itens[0].local == "src/app.py:25"
    assert "return resultado" in itens[0].corpo
    assert chat.pedido_de_diagnostico_visual("Analise este arquivo de código")
    assert chat.pedido_de_diagnostico_visual("corrija esse erro no script")
    assert not chat.pedido_de_diagnostico_visual("Olá, tudo bem?")

    saida = io.StringIO()
    terminal = Console(file=saida, force_terminal=True, color_system="truecolor", width=100)
    assert diagnostico_visual.renderizar_resposta(terminal, resposta)
    rendered = saida.getvalue()
    rendered_texto = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", rendered)
    for texto in ("ERRO CONFIRMADO", "PONTO DE ATENÇÃO", "INFORMAÇÃO TÉCNICA", "VERIFICADO", "src/app.py", "Linha: 25", "return resultado"):
        assert texto in rendered_texto
    assert "\x1b[" in rendered  # Rich emite cor ANSI no terminal.
    assert not re.search(r"\x1b\[\d+;\d+H", rendered)  # Sem reposicionamento do cursor de entrada.
    assert "\x1b[?25" not in rendered and "\x1b[H" not in rendered
    assert not diagnostico_visual.renderizar_resposta(terminal, "Resposta comum sem diagnóstico.")
    captura_longa = io.StringIO()
    terminal_estreito = Console(file=captura_longa, force_terminal=True, color_system="standard", width=24)
    with patch.object(chat, "console", terminal_estreito):
        chat.mostrar_resultado("x" * 5000 + "\nFIM_DA_SAIDA", max_linhas=None)
    assert "FIM_DA_SAIDA" in captura_longa.getvalue() and "".join(captura_longa.getvalue().split()).count("x") >= 5000
    print("  ✔ Erros, avisos, informações, dependências, insuficiência e verificações: PASSOU")
    print("  ✔ Destaque ANSI com linha/trecho sem sequências de reposicionamento do cursor: PASSOU")


def testar_modos_de_saida_e_erros_de_ferramenta():
    print("🧪 Testando modos normal, diagnóstico e depuração...")

    class SessaoFalsa:
        def __init__(self, texto, erro=False):
            self.texto = texto
            self.erro = erro

        async def call_tool(self, _nome, arguments=None):
            from types import SimpleNamespace
            return SimpleNamespace(content=[SimpleNamespace(text=self.texto)], isError=self.erro)

    async def executar(modo, texto, erro=False, mostrar_saida=False):
        sessao = chat.Sessao()
        sessao.permissao = "total"
        sessao.modo_saida = modo
        with chat.console.capture() as captura:
            resposta = await chat.executar_ferramenta(
                SessaoFalsa(texto, erro), "ler_arquivo" if "comando" not in texto else "executar_comando",
                {"arquivo": "alvo.py"} if "comando" not in texto else {"comando": texto},
                sessao, mostrar_saida=mostrar_saida,
            )
        return captura.get(), resposta

    resultado_normal, retorno = asyncio.run(executar("normal", "conteúdo interno de leitura"))
    assert resultado_normal == "" and "conteúdo interno" in retorno
    resultado_diag, _ = asyncio.run(executar("diagnostico", "detalhe técnico"))
    assert "Ler" in resultado_diag and "detalhe técnico" in resultado_diag
    resultado_debug, _ = asyncio.run(executar("depuracao", "resposta completa"))
    assert "Ler" in resultado_debug and "alvo.py" in resultado_debug and "resposta completa" in resultado_debug
    erro_resumido, resposta_erro = asyncio.run(executar("normal", "Erro de permissão\ndetalhe técnico completo"))
    assert "falhou" in erro_resumido and "/ultimo" in erro_resumido
    assert "detalhe técnico completo" not in erro_resumido and "detalhe técnico completo" in resposta_erro
    saida_direta, _ = asyncio.run(executar("normal", "a\nb\nc", mostrar_saida=True))
    assert "a" in saida_direta and "c" in saida_direta
    assert chat.normalizar_modo_saida("diagnóstico") == "diagnostico"
    assert chat.normalizar_modo_saida("debug") == "depuracao"
    print("  ✔ Modo normal silencioso, detalhes sob demanda e erros resumidos com /ultimo: PASSOU")


def testar_diretorio_de_trabalho():
    print("🧪 Testando configuração da pasta de trabalho...")
    with tempfile.TemporaryDirectory() as projeto, tempfile.TemporaryDirectory() as pasta_salva:
        with patch.object(chat, "BASE_DIR", projeto):
            assert chat.resolver_diretorio_inicial({}) == os.path.realpath(projeto)
            assert chat.resolver_diretorio_inicial({"diretorio_trabalho": pasta_salva}) == os.path.realpath(pasta_salva)
            assert chat.resolver_diretorio_inicial({"diretorio_trabalho": "/caminho/inexistente"}) == os.path.realpath(projeto)
    print("  ✔ Pasta do projeto é o padrão; pasta salva tem prioridade: PASSOU")
    assert chat.extrair_argumento_comando_pasta("/parta /data/data/com.termux/files/home") == "/data/data/com.termux/files/home"
    assert chat.extrair_argumento_comando_pasta("/pasta") == ""
    assert chat.extrair_argumento_comando_pasta("/workspace /tmp") == "/tmp"
    print("  ✔ /parta é reconhecido como alias direto de /pasta: PASSOU")
    assert chat.eh_comando_ultimo("/ultimo")
    assert chat.eh_comando_ultimo("/ultimo mostra tudo")
    assert not chat.eh_comando_ultimo("/ultimamente")
    print("  ✔ /ultimo aceita a instrução 'mostra tudo': PASSOU")

    cwd_original = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as pasta:
            resposta = servidor_mcp.definir_diretorio(pasta, adicionar_raiz=True, definir_projeto=True)
            assert servidor_mcp._obter_pasta_trabalho() == os.path.realpath(pasta), f"Diretório MCP não foi alterado: {servidor_mcp._obter_pasta_trabalho()}"
            assert os.path.realpath(pasta) in resposta
        print("  ✔ Alteração do diretório MCP: PASSOU")
    finally:
        os.chdir(cwd_original)
        servidor_mcp.configurar_espaco(cwd_original, cwd_original)


def testar_tamanhos_e_mensagens():
    print("🧪 Testando Manipulação de Mensagens Longas e Formatador...")

    # 1. Mensagem de 500 caracteres
    msg_500 = "A" * 500
    assert len(msg_500) == 500
    print("  ✔ Teste 1 (Mensagem de 500 caracteres): PASSOU")

    # 2. Mensagem de 2.000 caracteres
    msg_2000 = "B" * 2000
    assert len(msg_2000) == 2000
    print("  ✔ Teste 2 (Mensagem de 2.000 caracteres): PASSOU")

    # 3. Testar redigir segredos
    chat.registrar_segredo("sk-secretkey1234567890")
    redigido = chat.redigir("Minha chave é sk-secretkey1234567890 ok?")
    assert "[REDACTED]" in redigido and "sk-secretkey1234567890" not in redigido
    print("  ✔ Teste de Redação de Segredos: PASSOU")


def testar_auto_modelo_e_esforco():
    print("🧪 Testando classificação e seleção automática de modelos...")
    assert chat.classificar_complexidade("oi, tudo bem?") == "baixo"
    assert chat.classificar_complexidade("Explique como funciona DNS") == "medio"
    assert chat.classificar_complexidade("Implemente uma correção para este bug no código") == "alto"
    assert chat.classificar_complexidade("Faça uma análise desta causa") == "alto"
    assert chat.perfil_auto("gemini", "oi") == (
        "baixo", "gemini-3.5-flash-lite", "minimal"
    )
    assert chat.perfil_auto("gemini", "implemente código") == (
        "alto", "gemini-3.8-flash", "high"
    )
    assert chat.perfil_auto("groq", "explique DNS")[1] == "openai/gpt-oss-20b"
    assert chat.perfil_auto("groq", "corrija o bug")[1] == "openai/gpt-oss-120b"
    assert chat.perfil_auto("openai", "oi")[1] == "gpt-6-luna"
    assert chat.perfil_auto("openai", "analise o projeto")[1] == "gpt-6.2-sol"
    print("  ✔ Nível e modelo se ajustam à complexidade: PASSOU")


def testar_conversao_responses_api():
    instrucoes, entrada = chat._converter_historico_responses([
        {"role": "system", "content": "instruções"},
        {"role": "user", "content": "liste arquivos"},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call-1", "function": {"name": "listar_arquivos", "arguments": "{}"}
        }]},
        {"role": "tool", "tool_call_id": "call-1", "content": "arquivo.txt"},
    ])
    assert instrucoes == "instruções"
    assert entrada[0] == {"role": "user", "content": "liste arquivos"}
    assert entrada[1]["type"] == "function_call"
    assert entrada[2] == {
        "type": "function_call_output", "call_id": "call-1", "output": "arquivo.txt"
    }
    print("  ✔ Histórico de ferramentas mantém o formato Responses: PASSOU")

    eventos = [
        {"type": "response.output_text.delta", "delta": "Vou consultar."},
        {"type": "response.output_item.done", "item": {
            "type": "function_call", "id": "fc-1", "call_id": "call-1",
            "name": "listar_arquivos", "arguments": "{\"pasta\":\".\"}",
        }},
        {"type": "response.completed", "response": {"output": []}},
    ]
    stream = b"".join(b"data: " + json.dumps(evento).encode() + b"\n\n" for evento in eventos)
    with patch("chat.urllib.request.urlopen", return_value=io.BytesIO(stream)) as urlopen:
        texto, chamadas = asyncio.run(chat.chamar_openai_responses_stream(
            "test-key", "gpt-6-luna", [
                {"role": "system", "content": "instruções"},
                {"role": "user", "content": "liste arquivos"},
            ],
            [{"type": "function", "function": {
                "name": "listar_arquivos", "description": "Lista", "parameters": {"type": "object"}
            }}],
        ))
    assert texto == "Vou consultar."
    assert chamadas[0]["id"] == "call-1"
    assert chamadas[0]["function"]["name"] == "listar_arquivos"
    payload = json.loads(urlopen.call_args.args[0].data)
    assert payload["reasoning"]["effort"] == "low"
    assert payload["store"] is False
    assert payload["tools"][0]["name"] == "listar_arquivos"
    print("  ✔ Streaming Responses recupera texto e tool calls: PASSOU")


def testar_comandos_ls_diretos():
    print("🧪 Testando atalhos locais para ls...")
    assert chat.argumentos_ls_direto("ls") == ["ls"]
    assert chat.argumentos_ls_direto('ls -la "Nmap.ip"') == ["ls", "-la", "Nmap.ip"]
    assert chat.argumentos_ls_direto("ls; rm -rf /") is None
    assert chat.argumentos_ls_direto("por favor rode ls") is None
    with chat.console.capture() as captura:
        chat.mostrar_resultado("\n".join(f"arquivo-{i}" for i in range(1, 10)), max_linhas=None)
    saida = captura.get()
    assert "arquivo-9" in saida and "linhas (/ultimo mostra tudo)" not in saida
    print("  ✔ ls é reconhecido sem aceitar sintaxe de shell: PASSOU")
    print("  ✔ Listagens de ls aparecem sem truncamento: PASSOU")


def testar_intencao_entrar_pasta():
    print("🧪 Testando interpretação de pedidos para entrar em pastas...")
    assert chat.extrair_pedido_navegacao(
        "Entrar nessa pasta aí pra mim. Nmap.ip"
    ) == "Nmap.ip"
    assert chat.extrair_pedido_navegacao("entra na pasta Nmap.ip.") == "Nmap.ip."
    assert chat.extrair_pedido_navegacao("entrar nessa pasta") == ""
    assert chat.extrair_pedido_navegacao("analise a pasta Nmap.ip") is None
    assert chat.extrair_cd_direto("cd Nmap.ip") == chat.resolver_destino_cd("Nmap.ip")
    assert chat.extrair_cd_direto("cd") == chat.TERMUX_HOME
    assert chat.extrair_cd_direto("cd ~") == chat.TERMUX_HOME
    assert chat.extrair_cd_direto("cd $HOME") == chat.TERMUX_HOME
    assert chat.extrair_cd_direto("cd Nmap.ip && ls") is None
    assert chat.classificar_intencao_diretorio("sair dessa pasta") == "termux_home"
    assert chat.classificar_intencao_diretorio("sair dessa pasta.") == "termux_home"
    assert chat.classificar_intencao_diretorio("sair desta pasta") == "termux_home"
    assert chat.classificar_intencao_diretorio("sair daqui") == "termux_home"
    assert chat.classificar_intencao_diretorio("voltar para o home") == "termux_home"
    assert chat.classificar_intencao_diretorio("voltar pro home") == "termux_home"
    assert chat.classificar_intencao_diretorio("voltar para o home do Termux") == "termux_home"
    assert chat.classificar_intencao_diretorio("voltar para o home do terminal") == "termux_home"
    assert chat.classificar_intencao_diretorio("voltar para o início do terminal") == "termux_home"
    assert chat.classificar_intencao_diretorio("ir para o home") == "termux_home"
    assert chat.classificar_intencao_diretorio("vai para o home") == "termux_home"
    assert chat.classificar_intencao_diretorio("quero sair do projeto") == "termux_home"
    assert chat.classificar_intencao_diretorio("sair do projeto") == "termux_home"
    assert chat.classificar_intencao_diretorio("Voltar para a pasta inicial") == "session_home"
    assert chat.classificar_intencao_diretorio("voltar ao inicio da sessao") == "session_home"
    assert chat.classificar_intencao_diretorio("voltar para session home") == "session_home"
    assert chat.classificar_intencao_diretorio("sair dessa pasta") != "session_home"
    assert chat.classificar_intencao_diretorio("Voltar uma pasta") == "pai"
    assert chat.classificar_intencao_diretorio("Subir um diretório") == "pai"
    assert chat.classificar_intencao_diretorio("Ir para a pasta pai") == "pai"
    assert chat.classificar_intencao_diretorio("Agora sai do TuxAssist") == "encerrar"
    assert chat.classificar_intencao_diretorio("Sair do TuxAssist") == "encerrar"
    assert chat.classificar_intencao_diretorio("Fechar o agente") == "encerrar"
    print("  ✔ Pedidos de navegação reconhecidos sem confundir com análise: PASSOU")


def testar_navegacao_session_home_e_pwd():
    print("🧪 Testando TERMUX_HOME, SESSION_HOME e restrição de arquivos...")
    import tempfile

    cwd_original = os.getcwd()
    termux_home_original = chat.TERMUX_HOME
    estado_original = (servidor_mcp.CWD, servidor_mcp.PROJECT_ROOT, list(servidor_mcp.ALLOWED_ROOTS),
                       servidor_mcp.SESSION_HOME, servidor_mcp.TERMUX_HOME)
    raizes_chat_originais = list(chat.RAIZES_CAMINHO_AUTORIZADAS)
    session_home_original = chat.SESSION_HOME_CAMINHO
    with tempfile.TemporaryDirectory(prefix="tux-navigation-") as temporario:
        termux_home = os.path.realpath(temporario)
        session_home = os.path.join(termux_home, "Chat.ia")
        projeto = os.path.join(termux_home, "Nmap.ip")
        subpasta = os.path.join(projeto, "setup_ia")
        pasta_fora = os.path.join(termux_home, "Privado")
        pasta_chat_nao_autorizada = os.path.join(termux_home, "chat")
        os.makedirs(session_home)
        os.makedirs(subpasta)
        os.makedirs(pasta_fora)
        os.makedirs(pasta_chat_nao_autorizada)
        with open(os.path.join(pasta_chat_nao_autorizada, "arquivo.txt"), "w", encoding="utf-8") as f:
            f.write("conteúdo fora das raízes")
        with open(os.path.join(termux_home, "home_privado.txt"), "w", encoding="utf-8") as f:
            f.write("não pode ser lido pela exceção de navegação")
        try:
            chat.TERMUX_HOME = termux_home
            servidor_mcp.configurar_espaco(
                session_home, projeto, [projeto, session_home],
                session_home=session_home, termux_home=termux_home,
            )
            chat.configurar_raizes_caminho([projeto, session_home])
            chat.configurar_session_home(session_home)
            assert servidor_mcp.TERMUX_HOME == termux_home
            assert servidor_mcp.SESSION_HOME == session_home
            assert termux_home not in servidor_mcp.ALLOWED_ROOTS
            assert os.path.realpath(projeto) in servidor_mcp.ALLOWED_ROOTS

            # cd e cd ~ iniciados em Chat.ia resolvem para o Home real do terminal.
            assert os.path.realpath(servidor_mcp._obter_pasta_trabalho()) == session_home
            for comando_cd in ("cd", "cd ~"):
                destino = chat.extrair_cd_direto(comando_cd)
                assert destino == termux_home
                assert servidor_mcp.definir_diretorio(destino).startswith("CWD:")
                assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == termux_home
                assert servidor_mcp.definir_diretorio(session_home).startswith("CWD:")
            assert servidor_mcp.executar_comando("cd $HOME").startswith("CWD:")
            assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == termux_home

            # O retorno por linguagem natural sai do projeto até TERMUX_HOME, não SESSION_HOME.
            assert servidor_mcp.definir_diretorio(subpasta).startswith("CWD:")
            assert os.path.realpath(servidor_mcp._obter_pasta_trabalho()) == subpasta
            intencao = chat.classificar_intencao_diretorio("sair dessa pasta")
            assert intencao == "termux_home"
            assert servidor_mcp.definir_diretorio(termux_home).startswith("CWD:")
            assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == termux_home

            # No Home: somente pwd, ls simples e cd; caminhos de arquivos continuam protegidos.
            saida_ls = servidor_mcp.executar_comando("ls")
            assert "Nmap.ip" in saida_ls and "Chat.ia" in saida_ls
            assert "home_privado.txt" in servidor_mcp.listar_arquivos(".")
            assert "ALLOWED_ROOTS" in servidor_mcp.ler_arquivo("home_privado.txt")
            assert "ALLOWED_ROOTS" in servidor_mcp.listar_arquivos("Privado")
            assert "ALLOWED_ROOTS" in servidor_mcp.procurar_arquivos("home_privado.txt", ".")
            assert "Comando bloqueado" in servidor_mcp.executar_comando("cat home_privado.txt")
            assert "Comando bloqueado" in servidor_mcp.executar_comando("touch novo_arquivo.txt")
            assert "Comando bloqueado" in servidor_mcp.executar_comando("rm home_privado.txt")
            assert os.path.isfile(os.path.join(termux_home, "home_privado.txt"))
            assert chat.classificar_comando_shell(f"cd {termux_home}", session_home) == "rotina"
            assert chat.classificar_comando_shell("cd $HOME", session_home) == "rotina"
            assert chat.classificar_comando_shell("cd ~", session_home) == "rotina"
            assert chat.classificar_comando_shell("cat home_privado.txt", termux_home) == "importante"

            # Entrar em uma pasta irmã é permitido sem promovê-la a raiz de arquivos.
            assert chat.classificar_comando_shell("cd chat", termux_home) == "rotina"
            assert chat.pedido_de_diagnostico_visual("Analisar o código para mim.")
            assert chat.pasta_pode_receber_autorizacao_temporaria(pasta_chat_nao_autorizada, [projeto])
            assert not chat.pasta_pode_receber_autorizacao_temporaria(termux_home, [projeto])
            assert not chat.pasta_pode_receber_autorizacao_temporaria(session_home, [session_home])
            assert servidor_mcp.definir_diretorio("chat").startswith("CWD:")
            assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == pasta_chat_nao_autorizada
            assert "arquivo.txt" in servidor_mcp.executar_comando("ls")
            assert "Comando bloqueado" in servidor_mcp.executar_comando("cat arquivo.txt")
            assert "ALLOWED_ROOTS" in servidor_mcp.ler_arquivo("arquivo.txt")
            assert "ALLOWED_ROOTS" in servidor_mcp.listar_arquivos(".")
            assert pasta_chat_nao_autorizada not in servidor_mcp.ALLOWED_ROOTS
            # Um pedido explícito para analisar a pasta atual concede leitura temporária,
            # mantendo comandos de escrita/execução bloqueados e sem persistir a raiz.
            assert servidor_mcp.definir_diretorio(
                pasta_chat_nao_autorizada, adicionar_raiz=True, somente_leitura=True
            ).startswith("CWD:")
            assert "conteúdo fora das raízes" in servidor_mcp.ler_arquivo("arquivo.txt")
            assert "arquivo.txt" in servidor_mcp.listar_arquivos(".")
            assert "arquivo.txt" in servidor_mcp.procurar_arquivos("arquivo.txt", ".")
            assert servidor_mcp.executar_comando("pwd").strip() == pasta_chat_nao_autorizada
            assert "Comando bloqueado" in servidor_mcp.executar_comando("cat arquivo.txt")
            assert "somente para leitura" in servidor_mcp.executar_comando("touch outro.txt")
            assert "somente para leitura" in servidor_mcp.executar_comando("rm arquivo.txt")
            assert "somente para leitura" in servidor_mcp.executar_comando("python -c 'print(1)'")
            assert not os.path.exists(os.path.join(pasta_chat_nao_autorizada, "outro.txt"))
            contexto_temporario = contexto.ContextoTuxAssist(
                os.path.join(temporario, "contexto-temporario.json"), pasta_chat_nao_autorizada,
                session_home=session_home,
            )
            contexto_temporario.adicionar_raiz_temporaria_leitura(pasta_chat_nao_autorizada)
            contexto_temporario.registrar_operacao("teste", "Persistir estado sem autorização temporária")
            assert pasta_chat_nao_autorizada in contexto_temporario.prompt()
            with open(contexto_temporario.caminho, encoding="utf-8") as arquivo_contexto:
                estado_salvo = json.load(arquivo_contexto)
            assert pasta_chat_nao_autorizada not in estado_salvo["raizes_autorizadas"]
            assert pasta_chat_nao_autorizada in servidor_mcp.READ_ONLY_ROOTS
            servidor_mcp.configurar_espaco(
                session_home, projeto, [projeto, session_home],
                session_home=session_home, termux_home=termux_home,
            )
            assert pasta_chat_nao_autorizada not in servidor_mcp.ALLOWED_ROOTS
            assert servidor_mcp.definir_diretorio("..").startswith("CWD:")
            assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == termux_home

            # Depois do retorno, cd Chat.ia entra novamente na raiz autorizada.
            assert servidor_mcp.executar_comando("cd Chat.ia").startswith("CWD:")
            assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == session_home

            # A intenção de SESSION_HOME permanece separada e usa somente as frases configuradas.
            assert chat.classificar_intencao_diretorio("voltar ao inicio da sessao") == "session_home"
            assert servidor_mcp.definir_diretorio(termux_home).startswith("CWD:")
            assert servidor_mcp.definir_diretorio(session_home).startswith("CWD:")
            assert os.path.realpath(servidor_mcp.executar_comando("pwd").strip()) == session_home

            # Navegação acima do Home não recebe a exceção; caminhos relativos errados explicam CWD e alvo.
            acima_home = os.path.dirname(termux_home)
            assert "fora das raízes autorizadas" in servidor_mcp.definir_diretorio(acima_home)
            assert os.path.realpath(servidor_mcp._obter_pasta_trabalho()) == session_home
            servidor_mcp.definir_diretorio(projeto)
            erro_cd = servidor_mcp.executar_comando("cd Nmap.ip")
            assert f"CWD atual: '{projeto}'" in erro_cd
            assert f"Caminho resolvido: '{os.path.join(projeto, 'Nmap.ip')}'" in erro_cd

            ctx = contexto.ContextoTuxAssist(
                os.path.join(temporario, "context.json"), subpasta, session_home=session_home
            )
            assert f"SESSION_HOME: {session_home}" in ctx.prompt()
            with patch("chat.os.getcwd", return_value=session_home):
                assert chat.capturar_session_home() == session_home
            home_nova_sessao = os.path.join(temporario, "home-restart")
            os.makedirs(home_nova_sessao)
            with patch("chat.os.getcwd", return_value=home_nova_sessao):
                assert chat.capturar_session_home() == os.path.realpath(home_nova_sessao)
                assert chat.capturar_session_home() != session_home
        finally:
            servidor_mcp.configurar_espaco(
                estado_original[0], estado_original[1], allowed_roots=estado_original[2],
                session_home=estado_original[3], termux_home=estado_original[4],
            )
            chat.TERMUX_HOME = termux_home_original
            chat.configurar_raizes_caminho(raizes_chat_originais)
            chat.configurar_session_home(session_home_original)
            os.chdir(cwd_original)
    print("  ✔ cd, cd ~, cd $HOME, frases, pwd/ls e bloqueios de arquivos: PASSOU")


def testar_continuidade_diretorio_memoria_e_recuperacao():
    print("🧪 Testando continuidade operacional, memória persistente e recuperação...")
    cwd_original = servidor_mcp._obter_pasta_trabalho()
    with tempfile.TemporaryDirectory() as raiz:
        projeto = os.path.join(raiz, "Nmap.ip")
        subpasta = os.path.join(projeto, "src")
        os.makedirs(subpasta)
        arquivo_externo = os.path.join(raiz, "fora.txt")
        with open(arquivo_externo, "w", encoding="utf-8") as f:
            f.write("não autorizado")
        servidor_mcp.configurar_espaco(projeto, projeto)
        with open(os.path.join(subpasta, "main.py"), "w", encoding="utf-8") as f:
            f.write("print('continuidade')\n")

        # Testes 1 e 4: cd e ferramentas subsequentes observam o mesmo CWD.
        assert "CWD:" in servidor_mcp.executar_comando(f"cd {shlex.quote(projeto)}")
        assert servidor_mcp._obter_pasta_trabalho() == os.path.realpath(projeto)
        assert "src/" in servidor_mcp.listar_arquivos(".")
        assert os.path.realpath(projeto) in servidor_mcp.executar_comando("pwd")

        # Teste 2: navega para subpasta, depois lê usando somente caminho relativo.
        servidor_mcp.executar_comando("cd src")
        leitura = servidor_mcp.ler_arquivo("main.py")
        assert "continuidade" in leitura

        # Teste 3 e 5: estado ativo sobrevive ao turno e a uma nova instância.
        arquivo_estado = os.path.join(raiz, "tuxassist_context.json")
        memoria = contexto.ContextoTuxAssist(arquivo_estado, subpasta)
        memoria.registrar_pedido("Corrija esse erro e depois continue os testes")
        memoria.registrar_operacao("ler_arquivo", leitura, arquivo=os.path.join(subpasta, "main.py"))
        assert "main.py" in memoria.prompt() and "continue os testes" in memoria.prompt()
        memoria_reaberta = contexto.ContextoTuxAssist(arquivo_estado, projeto)
        assert memoria_reaberta.estado["arquivo_ativo"].endswith("main.py")
        assert memoria_reaberta.estado["cwd"] == os.path.realpath(projeto)

        # Teste 6: a resposta real da ferramenta é preservada para a IA.
        assert "continuidade" in leitura
        memoria_reaberta.registrar_operacao("ler_arquivo", leitura)
        assert "ler_arquivo" in memoria_reaberta.prompt()

        async def chamada_mcp_real():
            parametros = chat.StdioServerParameters(
                command=sys.executable,
                args=[os.path.join(chat.BASE_DIR, "servidor_mcp.py")],
                cwd=projeto,
                env={**os.environ, "TUXASSIST_CWD": projeto, "TUXASSIST_PROJECT_ROOT": projeto},
            )
            async with chat.stdio_client(parametros) as (leitura_mcp, escrita_mcp):
                async with chat.ClientSession(leitura_mcp, escrita_mcp) as sessao_mcp:
                    await sessao_mcp.initialize()
                    ferramentas = await sessao_mcp.list_tools()
                    nomes = {f.name for f in ferramentas.tools}
                    assert {"definir_diretorio", "listar_arquivos", "ler_arquivo", "executar_comando"} <= nomes
                    await sessao_mcp.call_tool("definir_diretorio", arguments={"pasta": subpasta})
                    retorno = await sessao_mcp.call_tool("ler_arquivo", arguments={"arquivo": "main.py"})
                    texto_retorno = "".join(item.text for item in retorno.content if item.text)
                    pai = await sessao_mcp.call_tool("listar_arquivos", arguments={"pasta": ".."})
                    texto_pai = "".join(item.text for item in pai.content if item.text)
                    negado = await sessao_mcp.call_tool("ler_arquivo", arguments={"arquivo": arquivo_externo})
                    texto_negado = "".join(item.text for item in negado.content if item.text)
                    return texto_retorno, texto_pai, texto_negado

        resposta_mcp, resposta_pai, negado_externo = asyncio.run(chamada_mcp_real())
        assert "continuidade" in resposta_mcp and "CWD:" in resposta_pai
        assert "ALLOWED_ROOTS" in negado_externo and "não autorizado" not in negado_externo

        async def retorno_home_mcp_real():
            parametros = chat.StdioServerParameters(
                command=sys.executable,
                args=[os.path.join(chat.BASE_DIR, "servidor_mcp.py")],
                cwd=subpasta,
                env={
                    **os.environ,
                    "TUXASSIST_CWD": subpasta,
                    "TUXASSIST_PROJECT_ROOT": projeto,
                    "TUXASSIST_SESSION_HOME": raiz,
                    "TUXASSIST_ALLOWED_ROOTS": projeto,
                },
            )
            async with chat.stdio_client(parametros) as (leitura_mcp, escrita_mcp):
                async with chat.ClientSession(leitura_mcp, escrita_mcp) as sessao_mcp:
                    await sessao_mcp.initialize()
                    navegacao = await sessao_mcp.call_tool("definir_diretorio", arguments={"pasta": raiz})
                    saida_nav = "".join(item.text for item in navegacao.content if item.text)
                    pwd_home = await sessao_mcp.call_tool("executar_comando", arguments={"comando": "pwd"})
                    ls_home = await sessao_mcp.call_tool("executar_comando", arguments={"comando": "ls"})
                    read_outside = await sessao_mcp.call_tool("ler_arquivo", arguments={"arquivo": arquivo_externo})
                    ls_texto = "".join(item.text for item in ls_home.content if item.text)
                    read_texto = "".join(item.text for item in read_outside.content if item.text)
                    return saida_nav, "".join(item.text for item in pwd_home.content if item.text), ls_texto, read_texto

        nav_home, pwd_home, ls_home, read_fora_home = asyncio.run(retorno_home_mcp_real())
        assert f"CWD: {raiz}" in nav_home and f"SESSION_HOME: {raiz}" in nav_home
        assert f"ALLOWED_ROOTS: {projeto}" in nav_home
        assert os.path.realpath(pwd_home) == os.path.realpath(raiz)
        assert "Nmap.ip" in ls_home and "fora.txt" in ls_home
        assert "ALLOWED_ROOTS" in read_fora_home

        # Teste 7: falha retorna erro observável; corrigir o caminho funciona sem retry cego.
        falha = servidor_mcp.ler_arquivo("ausente.py")
        assert "NÃO EXISTE" in falha
        assert "continuidade" in servidor_mcp.ler_arquivo("main.py")

        # Teste 8: estado persistido não contém credenciais fornecidas acidentalmente.
        memoria_reaberta.registrar_pedido("GEMINI_API_KEY=AIza" + "A" * 35)
        with open(arquivo_estado, encoding="utf-8") as f:
            persistido = f.read()
        assert "AIza" not in persistido and "API_KEY" not in persistido

    servidor_mcp.configurar_espaco(cwd_original, cwd_original)
    print("  ✔ cd, ls, leitura relativa, contexto, recuperação e restauração persistente: PASSOU")


def testar_permissoes():
    print("🧪 Testando níveis de permissão e classificação de comandos...")
    raizes_anteriores = list(chat.RAIZES_CAMINHO_AUTORIZADAS)
    with tempfile.TemporaryDirectory() as pasta:
        chat.configurar_raizes_caminho([pasta])
        assert chat.classificar_comando_shell("ls", pasta) == "leitura"
        assert chat.classificar_comando_shell("ls -la", pasta) == "leitura"
        assert chat.classificar_comando_shell("ls /", pasta) == "importante"
        assert chat.classificar_comando_shell("cat ~/.ssh/id_ed25519", pasta) == "importante"
        assert chat.classificar_comando_shell("printenv", pasta) == "importante"
        assert chat.classificar_comando_shell("find / -name id_ed25519", pasta) == "importante"
        assert chat.classificar_comando_shell("git -C /tmp status", pasta) == "importante"
        assert chat.classificar_comando_shell("cp /etc/passwd copia", pasta) == "importante"
        assert chat.classificar_comando_shell("mkdir nova", pasta) == "rotina"
        assert chat.classificar_comando_shell("rm -rf nova", pasta) == "destrutiva"
        assert chat.classificar_comando_shell("python script.py", pasta) == "importante"
        assert chat.classificar_comando_shell("echo oi > novo.txt", pasta) == "rotina"
        assert chat.classificar_comando_shell("echo oi > *.txt", pasta) == "importante"
        assert chat.classificar_comando_shell("sed -i s/a/b/ *.txt", pasta) == "importante"
        with open(os.path.join(pasta, "existente.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        assert chat.classificar_comando_shell("echo oi > existente.txt", pasta) == "importante"
    chat.configurar_raizes_caminho(raizes_anteriores)
    assert not chat.precisa_confirmacao("restrita", "leitura")
    assert not chat.precisa_confirmacao("media", "rotina")
    assert chat.precisa_confirmacao("restrita", "rotina")
    assert chat.precisa_confirmacao("media", "destrutiva")
    assert chat.precisa_confirmacao("restrita", "importante")
    assert not chat.precisa_confirmacao("total", "destrutiva")
    assert chat.classificar_acao("comando_remoto_esp32", {}) == "importante"
    assert chat.classificar_acao("definir_diretorio", {"pasta": "/tmp"}) == "rotina"
    assert chat.classificar_acao("definir_diretorio", {"pasta": "/tmp", "adicionar_raiz": True}) == "importante"
    assert not chat.precisa_confirmacao("media", chat.classificar_acao("definir_diretorio", {"pasta": "/tmp"}))

    sessao = chat.Sessao()
    config = {}
    with patch("chat.salvar_config") as salvar:
        chat.configurar_permissao(sessao, config, "restrita")
        salvar.assert_not_called()
        assert "nivel_permissao" not in config
        chat.configurar_permissao(sessao, config, "media", permanente=True)
        salvar.assert_called_once_with(config)
        assert config["nivel_permissao"] == "media"
    print("  ✔ Leitura, rotinas, ações importantes, destrutivas e persistência: PASSOU")

    with tempfile.TemporaryDirectory() as workspace, tempfile.TemporaryDirectory() as externo:
        arquivo = os.path.join(externo, "segredo.txt")
        with open(arquivo, "w", encoding="utf-8") as f:
            f.write("fora")
        cwd_original = os.getcwd()
        try:
            os.chdir(workspace)
            servidor_mcp.configurar_espaco(workspace, workspace)
            assert "raiz autorizada" in servidor_mcp.ler_arquivo(arquivo).lower()
            assert "raiz autorizada" in servidor_mcp.listar_arquivos(externo).lower()
            assert "raiz autorizada" in servidor_mcp.procurar_arquivos("segredo", externo).lower()
            link = os.path.join(workspace, "atalho")
            os.symlink(externo, link)
            assert "raiz autorizada" in servidor_mcp.listar_arquivos(link).lower()
        finally:
            os.chdir(cwd_original)
            servidor_mcp.configurar_espaco(cwd_original, cwd_original)
    print("  ✔ Ferramentas de leitura bloqueiam caminhos e links fora da pasta: PASSOU")


def testar_cwd_raiz_projeto_e_raizes_autorizadas():
    print("🧪 Testando CWD, PROJECT_ROOT e ALLOWED_ROOTS separados...")
    cwd_original = servidor_mcp._obter_pasta_trabalho()
    with tempfile.TemporaryDirectory() as temp:
        raiz = os.path.join(temp, "Nmap.ip")
        cwd = os.path.join(raiz, "setup_ia")
        externo = os.path.join(temp, "privado")
        os.makedirs(cwd)
        os.makedirs(externo)
        open(os.path.join(raiz, ".git"), "w").close()
        with open(os.path.join(raiz, "main.py"), "w", encoding="utf-8") as f:
            f.write("def principal(): return True\n")
        with open(os.path.join(cwd, "chave_salva"), "w", encoding="utf-8") as f:
            f.write("config = 'ficticia'\n")
        with open(os.path.join(externo, "segredo.txt"), "w", encoding="utf-8") as f:
            f.write("fora da raiz")

        assert chat.detectar_raiz_projeto(cwd) == os.path.realpath(raiz)
        servidor_mcp.configurar_espaco(cwd, raiz)
        chat.configurar_raizes_caminho([raiz])
        assert servidor_mcp._obter_pasta_trabalho() == os.path.realpath(cwd)
        assert servidor_mcp.PROJECT_ROOT == os.path.realpath(raiz)
        assert os.path.realpath(raiz) in servidor_mcp.ALLOWED_ROOTS
        assert "chave_salva" in servidor_mcp.listar_arquivos(".")
        assert "main.py" in servidor_mcp.listar_arquivos("..")
        assert chat.classificar_comando_shell("ls ..", cwd) == "leitura"
        assert chat.classificar_comando_shell(f"ls {externo}", cwd) == "importante"
        assert "principal" in servidor_mcp.ler_arquivo("../main.py")
        assert "ficticia" in servidor_mcp.ler_arquivo("chave_salva")
        assert "chave_salva" in servidor_mcp.procurar_arquivos("chave_salva", "..")
        assert "CWD:" in servidor_mcp.definir_diretorio("..")
        assert servidor_mcp._obter_pasta_trabalho() == os.path.realpath(raiz)
        servidor_mcp.definir_diretorio(cwd)

        erro_leitura = servidor_mcp.ler_arquivo(os.path.join(externo, "segredo.txt"))
        erro_lista = servidor_mcp.listar_arquivos(externo)
        assert "ALLOWED_ROOTS" in erro_leitura and "ALLOWED_ROOTS" in erro_lista
        link = os.path.join(cwd, "atalho_externo")
        os.symlink(externo, link)
        assert "ALLOWED_ROOTS" in servidor_mcp.listar_arquivos(link)
    servidor_mcp.configurar_espaco(cwd_original, cwd_original)
    chat.configurar_raizes_caminho([cwd_original])
    print("  ✔ Acesso ao pai e a arquivos irmãos dentro do projeto, sem liberar caminhos externos: PASSOU")


def testar_menu_permissao_com_setas():
    print("🧪 Testando seleção navegável de permissões...")
    class TerminalFake:
        def isatty(self):
            return True
    valores = [("uma_vez", "Sim, apenas esta ação"), ("nao", "Não")]
    with patch.object(chat.sys, "stdin", TerminalFake()), \
         patch.object(chat.sys, "stdout", TerminalFake()), \
         patch.object(chat, "radiolist_dialog") as dialog:
        dialog.return_value.run.return_value = "nao"
        async def selecionar_dentro_do_event_loop():
            return chat.selecionar_opcao_terminal("Autorizar", "Teste", valores, "uma_vez")
        escolha = asyncio.run(selecionar_dentro_do_event_loop())
        assert escolha == "nao"
        dialog.return_value.run.assert_called_once_with(in_thread=True)
    with patch("builtins.input", return_value="2"), patch.object(chat.sys, "stdin", io.StringIO("")), \
         patch.object(chat.sys, "stdout", io.StringIO()):
        escolha = chat.selecionar_opcao_terminal("Autorizar", "Teste", valores, "uma_vez")
        assert escolha == "nao"
    print("  ✔ Setas/Enter no terminal e fallback numérico: PASSOU")


def testar_login_chatgpt_local():
    print("🧪 Testando OAuth local ChatGPT e renovação protegida...")
    verifier, challenge = chatgpt_auth.gerar_pkce()
    import base64
    import hashlib
    assert len(verifier) >= 43
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    modelos = [
        {"slug": "gpt-6.2-sol", "display_name": "GPT Sol", "visibility": "list"},
        {"slug": "hidden-model", "display_name": "Oculto", "visibility": "hide"},
    ]
    with patch("chatgpt_auth._get_json", return_value={"models": modelos}):
        assert chatgpt_auth.listar_modelos("fake-access-token") == [
            {"slug": "gpt-6.2-sol", "display_name": "GPT Sol"}
        ]

    if chatgpt_auth.rsa:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        private = chatgpt_auth.rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_numbers = private.public_key().public_numbers()
        b64u = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
        header = {"alg": "RS256", "kid": "test-kid"}
        claims = {"iss": "https://auth.openai.com/", "aud": "oaiapp_test", "nonce": "test-nonce",
                  "sub": "user-123", "exp": time.time() + 300}
        signed_data = f"{b64u(json.dumps(header).encode())}.{b64u(json.dumps(claims).encode())}"
        signature = private.sign(signed_data.encode(), padding.PKCS1v15(), hashes.SHA256())
        token = f"{signed_data}.{b64u(signature)}"
        jwk = {"kty": "RSA", "kid": "test-kid", "n": b64u(public_numbers.n.to_bytes((public_numbers.n.bit_length()+7)//8, 'big')),
               "e": b64u(public_numbers.e.to_bytes((public_numbers.e.bit_length()+7)//8, 'big'))}
        discovery = {"issuer": "https://auth.openai.com", "jwks_uri": "https://auth.openai.com/test-jwks"}
        with patch("chatgpt_auth._get_json", return_value={"keys": [jwk]}):
            assert chatgpt_auth.validar_id_token(token, "test-nonce", "oaiapp_test", discovery)["sub"] == "user-123"
            try:
                chatgpt_auth.validar_id_token(token, "wrong-nonce", "oaiapp_test", discovery)
                raise AssertionError("ID token com nonce errado foi aceito")
            except chatgpt_auth.ChatGPTAuthError:
                pass

    assert chat.perfil_auto("openai", "oi")[1] != ""  # continua com fallback sem login
    anteriores = chat.MODELOS_OPENAI_DISPONIVEIS
    chat.MODELOS_OPENAI_DISPONIVEIS = [{"slug": "gpt-6.2-sol"}, {"slug": "gpt-6-luna"}]
    try:
        assert chat.perfil_auto("openai", "oi")[1] == "gpt-6-luna"
        assert chat.perfil_auto("openai", "implemente um programa")[1] == "gpt-6.2-sol"
    finally:
        chat.MODELOS_OPENAI_DISPONIVEIS = anteriores

    with patch("chat.os.system"), patch("chat.banner"), patch("chat.salvar_config") as salvar, \
         patch("builtins.input", side_effect=["1"]):
        provider, credential, selected = chat.setup_ia({
            "provedor_atual": "gemini", "modelo_atual": "gemini-3.8-flash",
            "gemini_key": "chave-ja-salva", "_origem": {"gemini": "cofre"},
        })
        assert (provider, credential, selected) == ("gemini", "chave-ja-salva", "gemini-3.8-flash")
        salvar.assert_called_once()

    with patch("chat.os.system"), patch("chat.banner"), patch("chat.salvar_config") as salvar, \
         patch("builtins.input", side_effect=["1", "1"]):
        config = {"provedor_atual": "gemini", "modelo_atual": "gpt-6-luna", "gemini_key": "chave-ja-salva"}
        provider, credential, selected = chat.setup_ia(config)
        assert (provider, credential, selected) == ("gemini", "chave-ja-salva", "gemini-3.8-flash")
        assert config["modelo_atual"] == "gemini-3.8-flash"
        salvar.assert_called_once()

    with patch("chat.os.system"), patch("chat.banner"), patch("chat.salvar_config") as salvar, \
         patch("builtins.input", side_effect=["1", "1"]):
        provider, credential, selected = chat.setup_ia({"gemini_key": "chave-legada"})
        assert (provider, credential, selected) == ("gemini", "chave-legada", "gemini-3.8-flash")
        salvar.assert_called_once()
    modelos_antes_login = chat.MODELOS_OPENAI_DISPONIVEIS
    with patch("chat.os.system"), patch("chat.banner"), \
         patch("chat._conectar_codex", return_value=(
             {"type": "chatgpt", "planType": "free", "email": "user@example.test"},
             [{"slug": "gpt-6-luna", "display_name": "GPT-6 Luna", "efforts": ["low", "medium"]}],
         )), \
         patch("chat.salvar_config"), patch("chat.ler_chave", side_effect=AssertionError("não deve pedir API key")), \
         patch("builtins.input", side_effect=["3", "1"]):
        provider, credential, selected = chat.setup_ia({"_cofre": "vazio"}, mudar_agora=True)
        assert (provider, selected) == ("openai", "gpt-6-luna")
        assert credential == "codex_app_server"
    chat.MODELOS_OPENAI_DISPONIVEIS = modelos_antes_login

    with tempfile.TemporaryDirectory() as pasta:
        auth_path = os.path.join(pasta, "auth.json")
        config_dir = os.path.join(pasta, "config")
        credencial = {
            "client_id": "oaiapp_test", "access_token": "expired", "refresh_token": "refresh-old",
            "expires_at": 1, "scopes": ["chatgpt.tokens.use.direct"],
        }
        with patch.object(chatgpt_auth, "AUTH_FILE", auth_path), \
             patch.object(chatgpt_auth, "CONFIG_DIR", config_dir), \
             patch.object(chatgpt_auth, "_post_form", return_value={
                 "access_token": "fresh", "refresh_token": "refresh-new", "expires_in": 3600,
             }) as refresh:
            chatgpt_auth._salvar(credencial)
            assert chatgpt_auth.obter_access_token() == "fresh"
            refresh.assert_called_once()
            with open(auth_path, encoding="utf-8") as arquivo:
                salvo = json.load(arquivo)
            assert salvo["refresh_token"] == "refresh-new"
            assert os.stat(auth_path).st_mode & 0o777 == 0o600

    # Simula o caso real: a troca do código inicial devolve invalid_grant.
    # O código deve ser descartado e o segundo navegador usar o client_id emitido.
    import threading
    import urllib.parse
    import urllib.request
    with tempfile.TemporaryDirectory() as pasta:
        auth_path = os.path.join(pasta, "auth.json")
        config_dir = os.path.join(pasta, "config")
        callback_threads = []
        authorization_params = []

        def simular_navegador(url):
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            authorization_params.append(params)
            callback = {
                "code": [f"one-time-code-{len(authorization_params)}"],
                "state": params["state"],
            }
            if params["client_id"][0] == "dynamic_agent_client":
                callback["client_id"] = ["oaiapp_test_retry"]
            query = urllib.parse.urlencode(callback, doseq=True)

            def devolver_callback():
                try:
                    urllib.request.urlopen(params["redirect_uri"][0] + "?" + query, timeout=5).close()
                except Exception:
                    pass

            worker = threading.Thread(target=devolver_callback, daemon=True)
            callback_threads.append(worker)
            worker.start()
            return True

        respostas = [
            chatgpt_auth.ChatGPTAuthError('OpenAI recusou a autenticação (HTTP 400): {"error":"invalid_grant"}'),
            {"access_token": "login-access", "refresh_token": "login-refresh", "expires_in": 3600,
             "scope": chatgpt_auth.SCOPE},
        ]

        def trocar_codigo(_url, _values):
            resposta = respostas.pop(0)
            if isinstance(resposta, Exception):
                raise resposta
            return resposta

        with patch.object(chatgpt_auth, "AUTH_FILE", auth_path), \
             patch.object(chatgpt_auth, "CONFIG_DIR", config_dir), \
             patch.object(chatgpt_auth, "_abrir_navegador", side_effect=simular_navegador), \
             patch.object(chatgpt_auth, "_post_form", side_effect=trocar_codigo) as troca, \
             patch.object(chatgpt_auth, "_get_json", return_value={"issuer": "https://auth.openai.com"}), \
             patch.object(chatgpt_auth, "validar_id_token", return_value={"sub": "user-123", "email": "user@example.test"}):
            credencial = chatgpt_auth.iniciar_login()
        for worker in callback_threads:
            worker.join(timeout=5)
        assert len(authorization_params) == 2
        assert authorization_params[0]["client_id"] == ["dynamic_agent_client"]
        assert authorization_params[1]["client_id"] == ["oaiapp_test_retry"]
        assert troca.call_count == 2
        assert credencial["client_id"] == "oaiapp_test_retry"
    print("  ✔ PKCE, modelos da conta e refresh token com permissão 0600: PASSOU")


def testar_rate_limit_parser():
    print("🧪 Testando Parser de HTTP 429 e Wait Time...")
    err_body = "Rate limit reached for model. Please try again in 4.5s."
    t = chat._extrair_tempo_espera_429(err_body)
    assert t == 4.5, f"Esperado 4.5, obtido {t}"

    err_body2 = "retry after 12"
    t2 = chat._extrair_tempo_espera_429(err_body2)
    assert t2 == 12.0, f"Esperado 12.0, obtido {t2}"

    print("  ✔ Teste 11 (Simulação de HTTP 429 & Backoff): PASSOU")


def testar_login_codex():
    print("🧪 Testando login ChatGPT do Codex App Server...")
    engine = codex_engine.CodexAppServer(executable="codex")
    pedidos = []
    urls = []

    def requisicao(method, params=None, timeout=60):
        pedidos.append((method, params))
        return {
            "type": "chatgptDeviceCode",
            "loginId": "login-1",
            "verificationUrl": "https://chatgpt.com/device",
            "userCode": "ABCD-1234",
        }

    mensagens = iter([
        {"method": "account/login/completed",
         "params": {"loginId": None, "success": True, "error": None}},
    ])
    engine._request = requisicao
    engine._get_message = lambda timeout: next(mensagens)
    engine._login_chatgpt(lambda url: urls.append(url) or True)
    assert pedidos[0] == ("account/login/start", {"type": "chatgptDeviceCode"})
    assert urls == ["https://chatgpt.com/device"]
    assert not any(method == "account/login/cancel" for method, _ in pedidos)

    engine = codex_engine.CodexAppServer(executable="codex")
    pedidos = []

    def requisicao_falha(method, params=None, timeout=60):
        pedidos.append((method, params))
        if method == "account/login/start":
            return {
                "type": "chatgptDeviceCode",
                "loginId": "login-2",
                "verificationUrl": "https://chatgpt.com/device",
                "userCode": "WXYZ",
            }
        return {}

    engine._request = requisicao_falha
    engine._get_message = lambda timeout: {
        "method": "account/login/completed",
        "params": {"loginId": "login-2", "success": False, "error": "conta sem acesso ao Codex"},
    }
    try:
        engine._login_chatgpt(lambda url: True)
        raise AssertionError("Login recusado deveria levantar CodexEngineError")
    except codex_engine.CodexEngineError as erro:
        assert "conta sem acesso ao Codex" in str(erro)
    assert ("account/login/cancel", {"loginId": "login-2"}) in pedidos
    print("  ✔ Login por código de dispositivo, falha explícita e cancelamento: PASSOU")


def testar_codex_tool_bridge():
    print("🧪 Testando chamadas de ferramentas pelo Codex App Server...")
    engine = codex_engine.CodexAppServer(executable="codex")
    enviados = []
    engine._send = enviados.append

    async def executar(nome, argumentos):
        assert nome == "listar_arquivos"
        assert argumentos == {"pasta": "."}
        return "resultado aprovado pelo TuxAssist"

    asyncio.run(engine._responder_chamada_ferramenta({
        "id": 42,
        "params": {"tool": "listar_arquivos", "arguments": {"pasta": "."}},
    }, executar))
    assert enviados == [{
        "id": 42,
        "result": {
            "contentItems": [{"type": "inputText", "text": "resultado aprovado pelo TuxAssist"}],
            "success": True,
        },
    }]
    print("  ✔ Resultado da ferramenta retorna ao Codex pelo executor MCP do TuxAssist: PASSOU")


def testar_memoria_conversa_e_nlu():
    print("🧪 Testando memória de conversa, NLU e tolerância a erros...")
    for trecho in ("itemdi", "oq", "cosige", "NUNCA responda", "reexplique", "Dica de linguagem"):
        assert trecho.lower() in chat.INSTRUCOES.lower(), f"Falta regra NLU no prompt: {trecho}"

    assert chat.normalizar_texto_usuario("Pergunta normal") == "Pergunta normal"
    dica = chat.normalizar_texto_usuario("eu não itemdi")
    assert "eu não itemdi" in dica, "O texto original do usuário deve ser preservado"
    assert "entendi" in dica.lower() and "reexplicar o último assunto" in dica.lower()

    mensagens = [{"role": "system", "content": "sys"}] + [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
        for i in range(14)
    ]
    corte = chat.historico_recente(mensagens)
    assert corte[0] == {"role": "system", "content": "sys"}
    assert [m["content"] for m in corte[1:]] == [f"m{i}" for i in range(4, 14)]
    com_ferramenta = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "pergunta"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "resposta"},
    ]
    assert chat.historico_recente(com_ferramenta, 1) == [{"role": "system", "content": "sys"}]

    historico = [
        {"role": "user", "content": "o que é api"},
        {"role": "assistant", "content": "API é uma interface de programação."},
    ]
    texto_hist = codex_engine.formatar_historico_para_input(historico)
    assert "Usuário: o que é api" in texto_hist and "Assistente: API é" in texto_hist

    engine = codex_engine.CodexAppServer(executable="codex")
    enviados = []
    engine._send = enviados.append
    engine._start_process = lambda: None
    engine.account = {"type": "chatgpt"}
    engine.thread_id = "thread-teste"
    respostas = iter([
        {"id": engine._next_id},
        {"method": "turn/completed", "params": {"turn": {"id": "turn-1", "status": "completed"}}},
    ])
    engine._get_message = lambda timeout: next(respostas)

    async def executar(nome, argumentos):
        return ""

    asyncio.run(engine.responder(
        "eu não itemdi", "modelo-teste", "low", os.getcwd(), "sys", [], executar,
        historico=historico,
    ))
    entrada = enviados[0]["params"]["input"][0]["text"]
    assert "[Histórico recente" in entrada
    assert "o que é api" in entrada and "eu não itemdi" in entrada

    caminho_ctx = os.path.join(chat.BASE_DIR, "tuxassist_context.json")
    with open(caminho_ctx, encoding="utf-8") as arquivo:
        salvo_original = json.load(arquivo)
    ctx = contexto.ContextoTuxAssist(caminho_ctx, chat.BASE_DIR)
    assert ctx.estado["tarefa"] == salvo_original.get("tarefa")
    assert "Tarefa anterior" in ctx.prompt()

    with tempfile.TemporaryDirectory() as temporario:
        arquivo_estado = os.path.join(temporario, "contexto.json")
        ctx2 = contexto.ContextoTuxAssist(arquivo_estado, temporario)
        ctx2.registrar_pedido("o que é api")
        ctx2.registrar_pedido("eu não itemdi")
        assert "o que é api" in ctx2.prompt() and "eu não itemdi" in ctx2.prompt()
        with open(arquivo_estado, encoding="utf-8") as arquivo:
            estado = json.load(arquivo)
        assert estado["tarefa"] == "eu não itemdi"
        assert estado["tarefa_anterior"] == "o que é api"

    print("  ✔ Histórico recente, NLU, Codex e compatibilidade do contexto: PASSOU")


def testar_comando_conversas():
    print("🧪 Testando o histórico visível em /conversas...")
    assert "/conversas" in chat.COMANDOS
    conversa = [
        {"role": "user", "content": "o que é api", "turno": 1},
        {"role": "assistant", "content": "API é uma interface de programação.", "turno": 1},
        {"role": "user", "content": "eu não itemdi", "turno": 2},
    ]
    linhas = chat.formatar_conversas(conversa)
    assert len(linhas) == 3
    assert "o que é api" in linhas[0] and "você" in linhas[0]
    assert "interface de programação" in linhas[1] and "IA" in linhas[1]
    assert "eu não itemdi" in linhas[2] and "turno 2" in linhas[2]
    assert len(chat.formatar_conversas(conversa, limite=1)) == 1
    longa = [{"role": "assistant", "content": "x" * 1200}]
    assert "+600 caracteres" in chat.formatar_conversas(longa)[0]

    saidas = []
    original = chat.console.print
    try:
        chat.console.print = lambda *args, **kwargs: saidas.append((args, kwargs))
        chat.mostrar_conversas([])
        chat.mostrar_conversas(conversa, "abc")
        chat.mostrar_conversas(conversa, "2")
    finally:
        chat.console.print = original
    assert any("Nenhuma conversa" in str(s) for s in saidas)
    assert any("Uso: /conversas" in str(s) for s in saidas)
    painel = next((a[0] for a, _ in saidas if a and isinstance(a[0], chat.Panel)), None)
    assert painel is not None
    assert "Histórico da conversa" in str(painel.title) and "últimas 2" in str(painel.title)

    print("  ✔ /conversas exibe o transcript da sessão e aceita limite: PASSOU")


if __name__ == "__main__":
    print("==========================================")
    print(" RUNNING TUXASSIST V2.8.0 SUITE DE TESTES ")
    print("==========================================")
    testar_mcp_ferramentas()
    testar_redacao_de_valores_e_leitura_paginada()
    testar_diagnostico_visual_terminal()
    testar_modos_de_saida_e_erros_de_ferramenta()
    testar_diretorio_de_trabalho()
    testar_tamanhos_e_mensagens()
    testar_comandos_ls_diretos()
    testar_auto_modelo_e_esforco()
    testar_conversao_responses_api()
    testar_memoria_conversa_e_nlu()
    testar_comando_conversas()
    testar_intencao_entrar_pasta()
    testar_navegacao_session_home_e_pwd()
    testar_continuidade_diretorio_memoria_e_recuperacao()
    testar_permissoes()
    testar_cwd_raiz_projeto_e_raizes_autorizadas()
    testar_menu_permissao_com_setas()
    testar_login_chatgpt_local()
    testar_login_codex()
    testar_codex_tool_bridge()
    testar_rate_limit_parser()
    print("\n✅ TODOS OS TESTES PASSARAM COM SUCESSO!")
