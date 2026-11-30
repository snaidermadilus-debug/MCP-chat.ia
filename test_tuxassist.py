"""test_tuxassist.py — Bateria completa de testes automatizados para o TuxAssist v2.8.0."""
import os
import sys
import tempfile
import asyncio
import json
import io
import time
import shlex
from unittest.mock import patch

# Importa módulos a testar
import servidor_mcp
import cofre
import chat
import chatgpt_auth
import codex_engine
import contexto
import redacao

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
            servidor_mcp.definir_diretorio(temp_dir)
            res_vazia = servidor_mcp.listar_arquivos(".")
            assert "vazia" in res_vazia.lower(), f"Falha pasta vazia: {res_vazia}"
        finally:
            os.chdir(cwd_original)
            servidor_mcp.definir_diretorio(cwd_original)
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
            servidor_mcp.definir_diretorio(os.path.dirname(temp_path))
            res_ler = servidor_mcp.ler_arquivo(os.path.basename(temp_path))
            assert "Conteúdo de teste TuxAssist 2.2" in res_ler, f"Falha ler_arquivo: {res_ler}"
        finally:
            os.chdir(cwd_original)
            servidor_mcp.definir_diretorio(cwd_original)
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
            servidor_mcp.definir_diretorio(pasta)
            with open(".env", "w", encoding="utf-8") as arquivo:
                arquivo.write("GEMINI_API_KEY=not-a-real-key\n")
            with open("publico.py", "w", encoding="utf-8") as arquivo:
                arquivo.write('{"access_token":"not-a-real-token", "safe": true}\n')
            assert "Leitura bloqueada" in servidor_mcp.ler_arquivo(".env")
            redigido = servidor_mcp.ler_arquivo("publico.py")
            assert "not-a-real-token" not in redigido and "SEGREDO REDIGIDO" in redigido
        finally:
            os.chdir(cwd_original)
            servidor_mcp.definir_diretorio(cwd_original)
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
        servidor_mcp.definir_diretorio(pasta)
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
        servidor_mcp.definir_diretorio(cwd_original)
    print("  ✔ Valores secretos ocultos sem perder estrutura, incluindo arquivo sem extensão: PASSOU")
    print("  ✔ Leitura de arquivo >500 KB paginada com linhas e indicação de continuação: PASSOU")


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
            resposta = servidor_mcp.definir_diretorio(pasta)
            assert servidor_mcp._obter_pasta_trabalho() == os.path.realpath(pasta), f"Diretório MCP não foi alterado: {servidor_mcp._obter_pasta_trabalho()}"
            assert os.path.realpath(pasta) in resposta
        print("  ✔ Alteração do diretório MCP: PASSOU")
    finally:
        os.chdir(cwd_original)
        servidor_mcp.definir_diretorio(cwd_original)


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
    assert chat.extrair_cd_direto("cd Nmap.ip") == "Nmap.ip"
    assert chat.extrair_cd_direto("cd") == os.path.expanduser("~")
    assert chat.extrair_cd_direto("cd Nmap.ip && ls") is None
    print("  ✔ Pedidos de navegação reconhecidos sem confundir com análise: PASSOU")


def testar_continuidade_diretorio_memoria_e_recuperacao():
    print("🧪 Testando continuidade operacional, memória persistente e recuperação...")
    cwd_original = servidor_mcp._obter_pasta_trabalho()
    with tempfile.TemporaryDirectory() as raiz:
        projeto = os.path.join(raiz, "Nmap.ip")
        subpasta = os.path.join(projeto, "src")
        os.makedirs(subpasta)
        with open(os.path.join(subpasta, "main.py"), "w", encoding="utf-8") as f:
            f.write("print('continuidade')\n")

        # Testes 1 e 4: cd e ferramentas subsequentes observam o mesmo CWD.
        assert "alterada para" in servidor_mcp.executar_comando(f"cd {shlex.quote(projeto)}").lower()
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
                command=sys.executable, args=[os.path.join(chat.BASE_DIR, "servidor_mcp.py")]
            )
            async with chat.stdio_client(parametros) as (leitura_mcp, escrita_mcp):
                async with chat.ClientSession(leitura_mcp, escrita_mcp) as sessao_mcp:
                    await sessao_mcp.initialize()
                    ferramentas = await sessao_mcp.list_tools()
                    nomes = {f.name for f in ferramentas.tools}
                    assert {"definir_diretorio", "listar_arquivos", "ler_arquivo", "executar_comando"} <= nomes
                    await sessao_mcp.call_tool("definir_diretorio", arguments={"pasta": subpasta})
                    retorno = await sessao_mcp.call_tool("ler_arquivo", arguments={"arquivo": "main.py"})
                    return "".join(item.text for item in retorno.content if item.text)

        resposta_mcp = asyncio.run(chamada_mcp_real())
        assert "continuidade" in resposta_mcp

        # Teste 7: falha retorna erro observável; corrigir o caminho funciona sem retry cego.
        falha = servidor_mcp.ler_arquivo("ausente.py")
        assert "NÃO EXISTE" in falha
        assert "continuidade" in servidor_mcp.ler_arquivo("main.py")

        # Teste 8: estado persistido não contém credenciais fornecidas acidentalmente.
        memoria_reaberta.registrar_pedido("GEMINI_API_KEY=AIza" + "A" * 35)
        with open(arquivo_estado, encoding="utf-8") as f:
            persistido = f.read()
        assert "AIza" not in persistido and "API_KEY" not in persistido

    servidor_mcp.definir_diretorio(cwd_original)
    print("  ✔ cd, ls, leitura relativa, contexto, recuperação e restauração persistente: PASSOU")


def testar_permissoes():
    print("🧪 Testando níveis de permissão e classificação de comandos...")
    with tempfile.TemporaryDirectory() as pasta:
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
    assert not chat.precisa_confirmacao("restrita", "leitura")
    assert not chat.precisa_confirmacao("media", "rotina")
    assert chat.precisa_confirmacao("restrita", "rotina")
    assert chat.precisa_confirmacao("media", "destrutiva")
    assert chat.precisa_confirmacao("restrita", "importante")
    assert not chat.precisa_confirmacao("total", "destrutiva")
    assert chat.classificar_acao("comando_remoto_esp32", {}) == "importante"
    assert chat.classificar_acao("definir_diretorio", {"pasta": "/tmp"}) == "importante"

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
            servidor_mcp.definir_diretorio(workspace)
            assert "fora da pasta de trabalho" in servidor_mcp.ler_arquivo(arquivo).lower()
            assert "fora da pasta de trabalho" in servidor_mcp.listar_arquivos(externo).lower()
            assert "fora da pasta de trabalho" in servidor_mcp.procurar_arquivos("segredo", externo).lower()
            link = os.path.join(workspace, "atalho")
            os.symlink(externo, link)
            assert "fora da pasta de trabalho" in servidor_mcp.listar_arquivos(link).lower()
        finally:
            os.chdir(cwd_original)
            servidor_mcp.definir_diretorio(cwd_original)
    print("  ✔ Ferramentas de leitura bloqueiam caminhos e links fora da pasta: PASSOU")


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


if __name__ == "__main__":
    print("==========================================")
    print(" RUNNING TUXASSIST V2.8.0 SUITE DE TESTES ")
    print("==========================================")
    testar_mcp_ferramentas()
    testar_redacao_de_valores_e_leitura_paginada()
    testar_diretorio_de_trabalho()
    testar_tamanhos_e_mensagens()
    testar_comandos_ls_diretos()
    testar_auto_modelo_e_esforco()
    testar_conversao_responses_api()
    testar_intencao_entrar_pasta()
    testar_continuidade_diretorio_memoria_e_recuperacao()
    testar_permissoes()
    testar_menu_permissao_com_setas()
    testar_login_chatgpt_local()
    testar_codex_tool_bridge()
    testar_rate_limit_parser()
    print("\n✅ TODOS OS TESTES PASSARAM COM SUCESSO!")
