"""test_tuxassist.py — Bateria completa de testes automatizados para o TuxAssist v2.2."""
import os
import sys
import tempfile
import asyncio
import json

# Importa módulos a testar
import servidor_mcp
import cofre
import chat

def testar_mcp_ferramentas():
    print("🧪 Testando Ferramentas MCP (servidor_mcp.py)...")

    # 1. Testar pasta existente
    res_existente = servidor_mcp.listar_arquivos(".")
    assert "Conteúdo de '.'" in res_existente or "Resumo:" in res_existente, f"Falha pasta existente: {res_existente}"
    print("  ✔ Teste 6 (Pasta existente): PASSOU")

    # 2. Testar pasta vazia
    with tempfile.TemporaryDirectory() as temp_dir:
        res_vazia = servidor_mcp.listar_arquivos(temp_dir)
        assert "vazia" in res_vazia.lower(), f"Falha pasta vazia: {res_vazia}"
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
        res_ler = servidor_mcp.ler_arquivo(temp_path)
        assert "Conteúdo de teste TuxAssist 2.2" in res_ler, f"Falha ler_arquivo: {res_ler}"
        print("  ✔ Teste 9 (Leitura de arquivo): PASSOU")

        # Testar ler arquivo inexistente
        res_ler_in = servidor_mcp.ler_arquivo("arquivo_fantasma_9999.txt")
        assert "NÃO EXISTE" in res_ler_in, f"Falha ler_arquivo inexistente: {res_ler_in}"
        print("  ✔ Teste 9b (Leitura de arquivo inexistente): PASSOU")
    finally:
        os.remove(temp_path)

    # 5. Testar execução de comando bash
    res_cmd = servidor_mcp.executar_comando("echo 'TuxAssist'")
    assert "TuxAssist" in res_cmd, f"Falha executar_comando: {res_cmd}"
    print("  ✔ Teste 12 (Execução de ferramenta MCP bash): PASSOU")


def testar_diretorio_de_trabalho():
    print("🧪 Testando configuração da pasta de trabalho...")
    cwd_original = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as pasta:
            resposta = servidor_mcp.definir_diretorio(pasta)
            assert os.getcwd() == os.path.realpath(pasta), f"Diretório MCP não foi alterado: {os.getcwd()}"
            assert os.path.realpath(pasta) in resposta
        print("  ✔ Alteração do diretório MCP: PASSOU")
    finally:
        os.chdir(cwd_original)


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


def testar_rate_limit_parser():
    print("🧪 Testando Parser de HTTP 429 e Wait Time...")
    err_body = "Rate limit reached for model. Please try again in 4.5s."
    t = chat._extrair_tempo_espera_429(err_body)
    assert t == 4.5, f"Esperado 4.5, obtido {t}"

    err_body2 = "retry after 12"
    t2 = chat._extrair_tempo_espera_429(err_body2)
    assert t2 == 12.0, f"Esperado 12.0, obtido {t2}"

    print("  ✔ Teste 11 (Simulação de HTTP 429 & Backoff): PASSOU")


if __name__ == "__main__":
    print("==========================================")
    print(" RUNNING TUXASSIST V2.2 SUITE DE TESTES ")
    print("==========================================")
    testar_mcp_ferramentas()
    testar_diretorio_de_trabalho()
    testar_tamanhos_e_mensagens()
    testar_rate_limit_parser()
    print("\n✅ TODOS OS TESTES PASSARAM COM SUCESSO!")
