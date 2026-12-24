# TuxAssist v2.8.0

Assistente local para Termux/Android com duas superfícies independentes: uma **interface web** (React + Vite + Express + Gemini) e um **cliente de terminal** em Python que conversa com Gemini, Groq ou Codex e opera arquivos e comandos por meio de um servidor MCP local.

> Documentação baseada no código-fonte atual do repositório (versão 2.8.0). O projeto é local e de usuário único: não há backend remoto, banco de dados, telemetria ou cadastro de usuários.

## Sumário

1. [Visão geral](#1-visão-geral)
2. [Funcionalidades reais](#2-funcionalidades-reais)
3. [Arquitetura e estrutura de diretórios](#3-arquitetura-e-estrutura-de-diretórios)
4. [Como o sistema de IA funciona](#4-como-o-sistema-de-ia-funciona)
5. [Tecnologias utilizadas](#5-tecnologias-utilizadas)
6. [Principais módulos](#6-principais-módulos)
7. [Dependências necessárias](#7-dependências-necessárias)
8. [Instalação](#8-instalação)
9. [Configuração](#9-configuração)
10. [Como iniciar o projeto](#10-como-iniciar-o-projeto)
11. [Comandos disponíveis](#11-comandos-disponíveis)
12. [Como acessar a interface web local](#12-como-acessar-a-interface-web-local)
13. [Segurança e configurações importantes](#13-segurança-e-configurações-importantes)
14. [Limitações conhecidas](#14-limitações-conhecidas)
15. [Verificações e testes](#15-verificações-e-testes)

## 1. Visão geral

O TuxAssist foi feito para inspecionar e operar um ambiente Termux a partir de linguagem natural. Ele possui dois pontos de entrada que **não compartilham sessão nem configuração entre si**:

- **Interface web** — React/Vite no navegador, backend Express com Gemini. As ferramentas expostas ao modelo são somente de leitura: listar, procurar e ler arquivos da pasta de trabalho selecionada.
- **Cliente de terminal** — `chat.py`, um REPL com interface Rich que oferece ferramentas MCP de leitura, escrita, execução de comandos e um comando TCP opcional para ESP32. O nível de permissão controla o que pode ser executado.

A aplicação foi desenhada para rodar no próprio aparelho Android. A interface web escuta apenas em `127.0.0.1`; o cliente de terminal é interativo e não expõe uma API HTTP. As chamadas de IA saem do aparelho para os provedores configurados (Google, Groq ou OpenAI/Codex), mas os arquivos e comandos permanecem locais.

Fluxo resumido:

```text
Interface web
  Navegador (React/Vite)
        │  /api
        ▼
  Express (server.ts) ──► Gemini API
        │
        └── ferramentas somente leitura na pasta de trabalho

Cliente de terminal
  chat.py
    ├── Gemini / Groq / Codex (streaming)
    ├── cofre, contexto, NLU, permissões, redação
    └── MCP via stdio ──► servidor_mcp.py
                              ├── listar / procurar / ler arquivos
                              ├── executar_comando (Bash)
                              └── comando_remoto_esp32 (TCP opcional)
```

## 2. Funcionalidades reais

### Interface web

- **Chat com Gemini** usando `@google/genai`, com resposta completa por requisição (o backend não usa streaming para o navegador).
- **Seletor de modelo** com a opção **AUTO** (padrão) e quatro modelos fixos:
  - `gemini-3.8-flash`
  - `gemini-3.6-flash`
  - `gemini-3.5-flash-lite` (padrão de fallback do servidor)
  - `gemini-3.1-flash-lite`
- **Classificação local de esforço** (`low`, `medium`, `high`) por palavras-chave, tamanho da mensagem, quantidade de linhas e blocos de código. No modo AUTO, o esforço escolhe o modelo; no modo fixo, o modelo é mantido, mas o nível de raciocínio ainda se adapta ao pedido.
- **Indicador de roteamento** abaixo de cada resposta, no formato `AUTO/FIXO · esforço · modelo`.
- **Ferramentas somente leitura** expostas ao Gemini: `listar_arquivos`, `ler_arquivo` e `procurar_arquivos`.
  - Leitura paginada por linhas, com padrão de 200 e máximo de 300 linhas por página.
  - Bloqueio de caminhos com aparência de credenciais (`.env`, `.ssh`, `.git`, `.tuxassist`, chaves, tokens, cofres e arquivos de configuração sensíveis).
  - Redação de segredos no conteúdo lido e no histórico enviado ao modelo.
- **Atalhos locais sem chamada ao modelo**:
  - Pedidos simples de `ls` listam a pasta de trabalho diretamente.
  - Pedidos explícitos para entrar em uma subpasta atualizam a pasta de trabalho, sem consultar o Gemini.
- **Seletor de pasta de trabalho** abaixo do campo de mensagem. Aceita caminho absoluto, valida que é um diretório legível e salva a escolha em `tuxassist_web_config.json`.
- **Persistência de sessão no navegador**: transcrição em `sessionStorage`, modelo escolhido em `localStorage` e identificador de sessão UUID por aba/navegador.
- **Nova conversa**, indicador de conexão/health, aviso quando `GEMINI_API_KEY` está ausente e mensagens de erro com sugestão de troca de modelo em caso de cota/429.
- **API local** com três rotas: `/api/health`, `/api/workspace` e `/api/chat`.
- **Serviço de produção** pelo próprio Express, servindo `dist/` e fazendo fallback de SPA para `index.html`.

### Cliente de terminal

- **Três motores de IA**:
  - **Gemini** via `google-genai`, com streaming, níveis de raciocínio e chamadas de ferramentas.
  - **Groq** via API compatível com OpenAI Chat Completions, com streaming, retry para HTTP 429 e `reasoning_effort` nos modelos compatíveis.
  - **Codex** via `codex app-server --listen stdio://`, autenticado pela conta ChatGPT do Codex CLI, sem necessidade de API key.
- **Menu inicial** para escolher provedor e modelo. Chaves já salvas são reutilizadas; o modelo salvo é mantido quando compatível com o provedor.
- **Modo AUTO** que classifica o pedido localmente e escolhe modelo e esforço por provedor. O usuário também pode fixar um modelo e escolher o esforço manualmente.
- **Ferramentas MCP**:
  - `definir_diretorio` (navegação, não exposta ao modelo)
  - `listar_arquivos`
  - `ler_arquivo`
  - `procurar_arquivos`
  - `executar_comando`
  - `comando_remoto_esp32`
  - `web_search`, `web_open`, `web_follow_link`, `web_fetch_api`, `github_search`
  - `local_network_request`, `local_service_check`
- **Navegação persistente** com `cd`, `/pasta`, pedidos em linguagem natural e confirmação por `pwd` antes de atualizar o estado.
- **Memória operacional entre sessões** em `tuxassist_context.json`: CWD, projeto, SESSION_HOME, arquivo ativo, tarefa recente, operações e pastas listadas. Não guarda transcrição, conteúdo de arquivos nem chaves.
- **NLU para português informal**: abreviações, gírias e erros de digitação recebem uma dica anexada ao texto original, sem descartar a mensagem do usuário. Pedidos como “não entendi” instruem o modelo a reexplicar o último assunto.
- **Sistema de permissões** com níveis `total`, `media` e `restrita`, classificação de comandos e confirmação interativa para ações importantes ou destrutivas.
- **Cofre criptografado** para chaves de API em `tuxassist_chaves.enc`, com chave mestra separada em `~/.tuxassist/master.key`.
- **Modos de saída** `normal`, `diagnostico` e `depuracao`, além de `/ultimo` para ver a saída completa da última ferramenta.
- **Diagnóstico visual de código**: quando o pedido é de análise/revisão/depuração, a resposta pode ser renderizada em cartões com ícones (🔴, 🟡, 🔵, 🔹, ⚪, 🟢), arquivo/linha, trecho e recomendação.
- **Redação de segredos** em leituras, argumentos de ferramentas e mensagens que pareçam conter chaves.
- **Comando remoto opcional para ESP32** via TCP, habilitado por variáveis de ambiente.
- **Pesquisa e navegação web no terminal**: Bing e DuckDuckGo públicos, Wikipedia e GitHub; Brave Search só é chamado com `BRAVE_API_KEY` e `TUXASSIST_ALLOW_PAID_WEB_SEARCH=1`.
- **Acesso HTTP à LAN** para o host mencionado pelo usuário no turno atual ou configurado por `TUXASSIST_LAN_HOSTS` / `TUXASSIST_ESP32_HOST`. GET e HEAD são leituras; métodos mutáveis passam pela confirmação conforme as permissões.
- **Navegação HTTP no Termux** com extração HTML, JSON, XML/RSS/Atom, links e tabelas. Não executa JavaScript nem exige navegador gráfico.
- **Histórico de prompt** em `~/.tuxassist/historico_prompt.txt` com permissão `0600`.
- **Encerramento por comandos ou frases naturais**, como `/exit`, `sair`, “fechar o agente” e “encerrar o programa”.

## 3. Arquitetura e estrutura de diretórios

```text
.
├── index.html                  # Entrada do Vite
├── package.json                # Scripts e dependências Node
├── package-lock.json
├── server.ts                   # Backend Express + Gemini + ferramentas web
├── vite.config.ts              # React, Tailwind, alias @, proxy /api e HMR
├── tsconfig.json
├── metadata.json               # Metadados de app AI Studio
├── src/
│   ├── App.tsx                 # Interface React do chat
│   ├── main.tsx                # Bootstrap e Error Boundary
│   └── index.css               # Tema, layout e componentes visuais
├── public/                     # Atualmente vazio (nenhum asset próprio)
├── dist/                       # Build de produção gerado por `npm run build`
├── chat.py                     # Cliente de terminal / orquestrador principal
├── servidor_mcp.py             # Servidor MCP local (stdio)
├── cofre.py                    # Cofre Fernet das chaves de API
├── contexto.py                 # Memória operacional sanitizada
├── redacao.py                  # Redação estrutural de segredos
├── diagnostico_visual.py       # Renderização dos cartões de diagnóstico
├── codex_engine.py             # Integração com o Codex App Server
├── chatgpt_auth.py             # OAuth oficial “Sign in with ChatGPT”
├── test_tuxassist.py           # Suíte de testes Python (script direto)
├── test_mcp_engenharia.py      # Testes pytest das ferramentas MCP de engenharia
├── requirements.txt            # Dependências Python
├── .env.example                # Modelo de configuração do servidor web
├── .gitignore
├── tuxassist_config.json       # Runtime do CLI (ignorado pelo Git)
├── tuxassist_context.json      # Memória do CLI (ignorado pelo Git)
├── tuxassist_web_config.json   # Pasta da interface web (ignorado pelo Git)
└── tuxassist_chaves.enc        # Cofre de chaves (ignorado pelo Git)
```

Arquivos fora do repositório usados em tempo de execução:

```text
~/.tuxassist/master.key            # Chave mestra do cofre (0600)
~/.tuxassist/historico_prompt.txt  # Histórico do prompt do CLI (0600)
~/.tuxassist/chatgpt_auth.json     # Tokens OAuth, quando o módulo é usado (0600)
```

### Componentes e comunicação

- **Web**: o navegador fala com o Express por `/api`. Em desenvolvimento, o Vite roda em `127.0.0.1:3000` e faz proxy de `/api` para `127.0.0.1:3001`. Em produção, `npm run build` gera `dist/` e o próprio Express serve a interface e a API em `127.0.0.1:3001` (ou `PORT`).
- **Terminal**: `chat.py` inicia `servidor_mcp.py` como processo filho via MCP sobre stdio, usando o SDK Python `mcp`. O cliente descobre as ferramentas, remove `definir_diretorio` da lista enviada ao modelo e executa as chamadas localmente, aplicando permissões antes de cada ação.
- **Estado**: os dois modos não compartilham arquivos de estado. O web usa `tuxassist_web_config.json`; o terminal usa `tuxassist_config.json` e `tuxassist_context.json`.
- **Separação de caminhos no terminal**:
  - `TERMUX_HOME`: home do usuário no Termux; serve para navegação, não como autorização geral de leitura.
  - `SESSION_HOME`: diretório em que o processo `chat.py` foi iniciado; capturado a cada execução.
  - `CWD`: diretório de trabalho atual; base de caminhos relativos.
  - `PROJECT_ROOT`: raiz do projeto detectada por marcadores (`.git`, `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `setup.py`, `requirements.txt`, `pom.xml`) ou definida explicitamente.
  - `ALLOWED_ROOTS`: raízes em que leitura/escrita são permitidas. A home inteira não entra automaticamente.
- **Camada de arquivos**: o MCP bloqueia caminhos fora de `ALLOWED_ROOTS`, resolve links simbólicos com `realpath` e impede leitura de arquivos com aparência de credenciais. No Home de navegação, apenas `pwd`, `ls` simples e `cd` são aceitos; pastas autorizadas temporariamente para análise aceitam somente esses mesmos comandos.

### Rotas da API web

| Método | Rota | Função |
| --- | --- | --- |
| `GET` | `/api/health` | Retorna status, se `GEMINI_API_KEY` está configurada, ferramentas, modelos, modelo padrão, modo padrão e pasta de trabalho. |
| `POST` | `/api/workspace` | Recebe `{ "path": "/caminho/absoluto" }`, valida e persiste a pasta de trabalho. |
| `POST` | `/api/chat` | Recebe `sessionId`, `message`, `model` e `history`; responde com texto, ferramentas usadas, modelo, esforço e pasta atual. |

## 4. Como o sistema de IA funciona

### Interface web

1. O Express valida `sessionId` (UUID), tamanho da mensagem e presença de padrões de chave de API.
2. Se a mensagem for um pedido simples de `ls`, a listagem é feita localmente, sem Gemini.
3. Se for um pedido explícito para entrar em uma pasta, a pasta é alterada localmente, sem Gemini.
4. Caso contrário, `classifyEffort` classifica o pedido localmente:
   - **high** para código, depuração, auditoria, arquitetura, segurança, mensagens muito longas ou com bloco de código;
   - **medium** para explicações, comparações, resumos e pedidos médios;
   - **low** para mensagens curtas e diretas.
5. No modo AUTO, o esforço seleciona o modelo (`high` → 3.8 Flash, `medium` → 3.6 Flash, `low` → 3.5 Flash-Lite). No modo fixo, o modelo escolhido é usado e o nível de raciocínio continua sendo ajustado.
6. O backend envia o histórico recente e a mensagem ao Gemini com as três ferramentas de leitura. Se o modelo pedir uma ferramenta, o Express executa, devolve o resultado e continua o loop por até seis iterações (a sexta, se ainda houver chamada de ferramenta, retorna um aviso de limite).
7. A resposta final é devolvida ao navegador; a transcrição é mantida no `sessionStorage` e o contexto do servidor em um `Map` por `sessionId`, com expiração de 30 minutos e limite de 100 conversas.

### Cliente de terminal

1. `chat.py` carrega configuração, cofre, contexto e raízes autorizadas; inicia o servidor MCP e exibe o banner.
2. Comandos locais (`cd`, `ls`, `!comando`, `/pasta`, `/help`, etc.) são tratados antes da IA.
3. Pedidos de análise de código podem conceder leitura temporária da pasta atual (somente nesta sessão), restringindo o shell a `pwd`, `ls` simples e `cd`.
4. O texto do usuário recebe dicas de NLU quando há abreviações/erros conhecidos.
5. O modo AUTO escolhe modelo e esforço com `perfil_auto`; o modo manual usa o modelo salvo e o esforço escolhido.
6. O provedor é chamado em streaming:
   - **Gemini**: `generate_content_stream`, `ThinkingConfig` para modelos `gemini-3*`/`gemini-4*`, `max_output_tokens` por esforço, ferramentas e tratamento de 429.
   - **Groq**: SSE da API compatível com OpenAI, retry com `Retry-After`/backoff e limites de tokens para modelos `gpt-oss`/`qwen`.
   - **Codex**: `thread/start` + `turn/start` no App Server, eventos de delta e chamadas de ferramenta encaminhadas para as ferramentas TuxAssist.
7. Cada chamada de ferramenta passa pela classificação de ação e pelo nível de permissão antes de ser executada. O resultado volta ao modelo.
8. O loop de ferramentas tem limite de 12 rodadas. O histórico é podado: últimas 10 mensagens para OpenAI/Groq; no Gemini, após 80 itens, ficam os últimos 12 turnos de usuário.

### Provedores e autenticação

| Provedor | Opção no menu | Autenticação | Modelos exibidos no menu |
| --- | --- | --- | --- |
| Gemini | `1` | API key no cofre ou `GEMINI_API_KEY` | `gemini-3.8-flash`, `gemini-3.5-flash-lite`, `gemini-3.6-flash`, `gemini-4-argon` ou nome digitado |
| Groq | `2` | API key no cofre ou `GROQ_API_KEY` | `llama-3.3-70b-versatile`, `llama3-8b-8192`, `mixtral-8x7b-32768`, `gemma2-9b-it`, `openai/gpt-oss-120b` ou nome digitado |
| Codex / ChatGPT | `3` | Login da conta ChatGPT pelo Codex CLI; sem API key | Catálogo retornado pela conta via `model/list` do Codex App Server |

O modo AUTO do Codex prefere modelos da família `gpt-6.*` conforme o esforço; o catálogo e os esforços disponíveis vêm da própria conta. O modo AUTO do Groq usa `openai/gpt-oss-120b` para pedidos altos e `openai/gpt-oss-20b` para os demais.

> O código também contém um cliente interno da **Responses API** da OpenAI e um módulo de OAuth oficial “Sign in with ChatGPT” (`chatgpt_auth.py`). O fluxo atual do menu para a opção `3` é o **Codex App Server**; o módulo OAuth é usado na remoção de credenciais e coberto pelos testes.

No cliente de terminal, o Gemini é chamado com `safety_settings` em `BLOCK_NONE` para as categorias de segurança suportadas pela biblioteca. A interface web não define `safety_settings` e usa o comportamento padrão do modelo.

## 5. Tecnologias utilizadas

| Camada | Tecnologias |
| --- | --- |
| Frontend | React 19, TypeScript 5.9, Vite 8, Tailwind CSS 4, `@vitejs/plugin-react`, `lucide-react` |
| Backend web | Node.js, Express 4, `tsx`, `dotenv`, `@google/genai` 3 |
| IA web | Gemini (modelos `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`) |
| Cliente de terminal | Python 3.11+, `google-genai`, SDK `mcp` 2.x, `rich`, `prompt-toolkit` |
| Segurança local | `cryptography` (Fernet/AES-128-CBC + HMAC-SHA256), permissões de arquivo `0600`/`0700`, redação por regex |
| Integração Codex | Codex CLI, `codex app-server`, JSON-RPC sobre stdio, `asyncio` |
| Build e verificação | `npm run build`, `tsc --noEmit`, suíte Python com `assert` |
| Metadados | `metadata.json` de app AI Studio |

Requisitos de runtime derivados das dependências:

- **Node.js** `^20.19.0` ou `>=22.12.0` (exigência do Vite 8).
- **Python** `>=3.11` (exigência do `google-genai` 3.x).
- **Termux** com `git`, `nodejs`, `python`, `python-pip` e `python-cryptography`.

## 6. Principais módulos

### Backend web

| Arquivo | Responsabilidade |
| --- | --- |
| `server.ts` | Servidor Express em `127.0.0.1`; valida Host loopback, carrega `.env`, expõe `/api/health`, `/api/workspace` e `/api/chat`, executa as ferramentas somente leitura, mantém conversas em memória e serve `dist/` em produção. |
| `src/App.tsx` | Interface do chat: mensagens, seletor AUTO/modelos, nova conversa, pasta de trabalho, indicador de conexão, renderização de ferramentas consultadas e erros. |
| `src/main.tsx` | Monta o React e implementa um Error Boundary com detalhes técnicos. |
| `src/index.css` | Tema escuro, layout responsivo, componentes do chat, seletor de modelo e formulário de pasta. |
| `index.html` | Documento base do Vite, com metadados de título/descrição em português. |
| `vite.config.ts` | Plugins React/Tailwind, alias `@`, proxy `/api` para `127.0.0.1:3001` e opção `DISABLE_HMR`. |

### Cliente de terminal e bibliotecas locais

| Arquivo | Responsabilidade |
| --- | --- |
| `chat.py` | Orquestrador do REPL: menu de provedores, configuração, cofre, streaming, modo AUTO, NLU, histórico, permissões, navegação, comandos, diagnóstico visual e integração MCP/Codex. |
| `servidor_mcp.py` | Servidor MCP (`MCPServer("TuxServer")`) com as seis ferramentas, política de caminhos, bloqueio de credenciais, redação, timeout de 25 s e limites de saída. Normalmente é iniciado por `chat.py`, mas pode ser executado diretamente para depuração. |
| `cofre.py` | Cofre Fernet para as chaves `gemini`, `groq` e `openai`; escrita atômica, permissões restritas, chave mestra separada e arquivamento de cofres inválidos com sufixo `.invalido`. |
| `contexto.py` | Estado operacional persistente e sanitizado; grava CWD, projeto, SESSION_HOME, arquivo ativo, tarefa, operações, pastas listadas e raízes autorizadas. |
| `redacao.py` | Redige valores associados a campos secretos, tokens conhecidos e chaves privadas sem remover a estrutura do código. |
| `diagnostico_visual.py` | Extrai e renderiza os cartões de diagnóstico produzidos pelo modelo, com cabeçalhos por ícone, trecho, impacto e solução. |
| `codex_engine.py` | Gerencia o processo `codex app-server`, login por código de dispositivo ou navegador, catálogo de modelos, threads, turnos, streaming de deltas e ponte de ferramentas dinâmicas. |
| `chatgpt_auth.py` | Implementa OAuth oficial com PKCE, callback loopback em `127.0.0.1`, validação de ID token RS256 via JWKS, armazenamento/renovação de tokens e logout. |
| `test_tuxassist.py` | Suíte de 22 funções de teste executadas diretamente com `python test_tuxassist.py`. |
| `test_mcp_engenharia.py` | Testes unitários, de segurança e de integração MCP das ferramentas de engenharia, executados com `python -m pytest -q test_mcp_engenharia.py`. |
| `metadata.json` | Metadados de app AI Studio; declara capacidade de API Gemini do lado do servidor. |

### Arquivos de configuração e estado

| Arquivo | Camada | Conteúdo |
| --- | --- | --- |
| `.env` | Web | `GEMINI_API_KEY`, `CHAT_ROOT` e `PORT` (criado a partir de `.env.example`, ignorado pelo Git). |
| `tuxassist_config.json` | CLI | Provedor, modelo, diretório de trabalho, esforço, nível de permissão, raiz do projeto e raízes autorizadas. Sem chaves de API. Ignorado pelo Git. |
| `tuxassist_context.json` | CLI | Memória operacional sanitizada; sem transcrição nem conteúdo de arquivos. Ignorado pelo Git. |
| `tuxassist_web_config.json` | Web | Pasta de trabalho salva pela interface. Ignorado pelo Git. |
| `tuxassist_chaves.enc` | CLI | Cofre criptografado das chaves. Ignorado pelo Git. |
| `~/.tuxassist/master.key` | CLI | Chave mestra do cofre, separada do arquivo `.enc`. |
| `~/.tuxassist/historico_prompt.txt` | CLI | Histórico de linhas digitadas no prompt; pode conter texto do usuário. |
| `~/.tuxassist/chatgpt_auth.json` | CLI | Credenciais OAuth do ChatGPT, quando o módulo OAuth é utilizado. |

## 7. Dependências necessárias

### Sistema (Termux)

```sh
pkg install git nodejs python python-pip python-cryptography
```

- `git` para clonar o repositório.
- `nodejs` inclui o `npm`; o Vite 8 exige Node `^20.19.0` ou `>=22.12.0`.
- `python` e `python-pip` para o cliente de terminal.
- `python-cryptography` é necessário para o cofre Fernet e para a validação RSA do OAuth. Sem ele, o cliente avisa e as chaves valem apenas para a sessão.

### Python

Definidas em `requirements.txt`:

| Pacote | Faixa |
| --- | --- |
| `google-genai` | `>=3.0,<4` |
| `mcp` | `>=2.0,<3` |
| `rich` | `>=13.0` |
| `prompt-toolkit` | `>=3.0` |
| `cryptography` | `>=41.0` |
| `pytest` | `>=8.0` |

O `google-genai` 3.x requer Python 3.11 ou superior. O `prompt-toolkit` é opcional em tempo de execução: sem ele, o cliente usa `input()` e `readline` como fallback. O `pytest` é usado pela suíte `test_mcp_engenharia.py`; `test_tuxassist.py` roda sem dependências externas de teste.

### Node.js

Definidas em `package.json`:

- **Runtime**: `@google/genai`, `express`, `dotenv`, `react`, `react-dom`, `lucide-react`, `vite`, `@vitejs/plugin-react`, `@tailwindcss/vite`.
- **Desenvolvimento**: `typescript`, `tsx`, `@types/*`, `tailwindcss`.

`tsx` é uma **devDependency**, mas é usado por `npm start`. Não instale com `--omit=dev` se for iniciar o servidor por esse comando.

### Opcionais

- **Codex CLI** para a opção `3` do terminal. O binário precisa estar no `PATH` e suportar `codex app-server`; a autenticação é feita com a conta ChatGPT.
- **`termux-open-url`**, se disponível, é usado para tentar abrir automaticamente as URLs de login no navegador.
- **ESP32** acessível por TCP para `comando_remoto_esp32`, ou por HTTP para `local_network_request`.
- **Acesso à internet** para provedores de IA e pesquisa web do cliente de terminal.
- **Brave Search API** opcional; chamadas só são feitas com `TUXASSIST_ALLOW_PAID_WEB_SEARCH=1`.
- Hosts LAN persistentes opcionais em `TUXASSIST_LAN_HOSTS` (lista separada por vírgulas) ou `TUXASSIST_ESP32_HOST`.

## 8. Instalação

### 1. Clonar o repositório

```sh
pkg update
pkg upgrade
pkg install git nodejs python python-pip python-cryptography
git clone https://github.com/snaidermadilus-debug/MCP-chat.ia.git
cd MCP-chat.ia
```

O diretório criado pelo clone é `MCP-chat.ia`. Se o projeto já estiver no aparelho, entre na pasta existente e pule o `git clone`.

### 2. Instalar dependências do frontend/backend web

```sh
npm ci
cp .env.example .env
```

`npm ci` usa o `package-lock.json` e instala também as devDependencies necessárias ao `tsx` e ao build.

### 3. Instalar dependências do cliente de terminal

```sh
python -m pip install -r requirements.txt
```

### 4. Configurar a chave do Gemini

Edite `.env` e preencha:

```dotenv
GEMINI_API_KEY="sua-chave-do-google-ai-studio"
```

O arquivo `.env` é local e está no `.gitignore`. Mantenha a permissão restrita:

```sh
chmod 600 .env
```

A chave fica apenas no backend; o navegador recebe somente o booleano `configured` em `/api/health`.

### 5. Opcional: preparar o Codex

Para usar a opção `3` do terminal, instale o Codex CLI conforme a documentação oficial, confirme que `codex` está no `PATH` e autentique a conta ChatGPT com `codex login`. O TuxAssist também oferece login por código de dispositivo/URL pelo próprio menu.

## 9. Configuração

### Variáveis do servidor web (`.env`)

| Variável | Padrão | Função |
| --- | --- | --- |
| `GEMINI_API_KEY` | vazio | Chave da API Gemini usada pelo backend. Sem ela, `/api/chat` responde 503 e a interface mostra aviso. |
| `CHAT_ROOT` | `process.cwd()` | Caminho absoluto da raiz inicial de arquivos. Quando definido, impede a restauração da pasta salva em `tuxassist_web_config.json` no boot. A interface ainda pode alterar a pasta em tempo de execução. |
| `PORT` | `3001` | Porta do Express. Em desenvolvimento, o proxy do Vite aponta fixamente para `127.0.0.1:3001`; se alterar a porta, ajuste o proxy em `vite.config.ts`. |
| `DISABLE_HMR` | vazio | Quando `true`, desativa HMR e file watching do Vite. Útil em edição automatizada; não é necessário para uso normal. |

### Chaves e autenticação no terminal

1. **Cofre criptografado**: as chaves fornecidas no menu são gravadas em `tuxassist_chaves.enc` usando Fernet. A chave mestra fica em `~/.tuxassist/master.key`, separada do cofre.
2. **Variáveis de ambiente como fallback**: se a chave não estiver no cofre, o cliente lê `GEMINI_API_KEY` e `GROQ_API_KEY`. Uma chave já existente no cofre tem precedência.
3. **Codex**: não usa API key. A opção `3` inicia o Codex App Server e conclui o login da conta ChatGPT por código de dispositivo (com fallback para OAuth no navegador). `OPENAI_API_KEY` não é exigida nem usada por esse fluxo.
4. **Remoção**: `/chaves apagar openai` encerra o Codex, executa `codex logout` quando possível e remove credenciais OAuth locais. `/chaves apagar gemini|groq` remove a chave do cofre.

### Estado do cliente de terminal

| Chave em `tuxassist_config.json` | Significado |
| --- | --- |
| `provedor_atual` | `gemini`, `groq` ou `openai` (Codex). |
| `modelo_atual` | Slug do modelo escolhido. |
| `diretorio_trabalho` | Último CWD válido; usado na próxima execução. |
| `esforco_raciocinio` | `auto`, `baixo`, `medio` ou `alto`. |
| `nivel_permissao` | `total`, `media` ou `restrita`. |
| `raiz_projeto` | PROJECT_ROOT salvo. |
| `raizes_autorizadas` | Lista de ALLOWED_ROOTS persistidas. |

O arquivo é gravado com permissão `0600`, não contém chaves de API e é ignorado pelo Git. `tuxassist_context.json` guarda apenas o estado operacional descrito na seção 6.

### Raízes e variáveis do MCP

Quando `chat.py` inicia o servidor MCP, ele define no processo filho:

- `TUXASSIST_CWD`
- `TUXASSIST_PROJECT_ROOT`
- `TUXASSIST_ALLOWED_ROOTS` (separadas por `os.pathsep`, `:` no Termux/Linux)
- `TUXASSIST_SESSION_HOME`
- `TUXASSIST_TERMUX_HOME`

Esses valores são calculados pelo cliente e **sobrescrevem** variáveis herdadas do ambiente. Para o uso normal do terminal, escolha raízes com `/pasta /caminho/absoluto` (que também adiciona a pasta às raízes autorizadas) ou ajuste as raízes pela configuração do cliente. As variáveis `TUXASSIST_*` acima são úteis principalmente ao executar `servidor_mcp.py` diretamente para depuração.

### ESP32

| Variável | Padrão | Função |
| --- | --- | --- |
| `TUXASSIST_ESP32_HOST` | vazio | IP/host do ESP32. Sem essa variável, a ferramenta retorna instrução de configuração. |
| `TUXASSIST_ESP32_PORT` | `2222` | Porta TCP do ESP32, entre 1 e 65535. |

A conexão é TCP simples, com timeout de 5 s; não há TLS nem autenticação na ferramenta.

### Permissões e comportamento inicial

- Nível inicial padrão: `media` (se o valor salvo for inválido, o cliente usa `restrita`).
- Esforço inicial padrão: `auto`.
- Pasta inicial: a última pasta válida salva; na primeira execução, a pasta do projeto (`BASE_DIR`), independentemente de onde o Termux foi aberto.
- Modo de saída inicial: `normal`.
- A permissão `total` não pede confirmação; `media` libera leitura e rotinas e pede confirmação para ações importantes/destrutivas; `restrita` pede confirmação para tudo que não for leitura.

## 10. Como iniciar o projeto

### Desenvolvimento da interface web

Use dois terminais na pasta do projeto.

Terminal 1 — API:

```sh
npm start
```

Terminal 2 — interface Vite:

```sh
npm run dev
```

Abra `http://127.0.0.1:3000` no navegador do aparelho. O Vite faz proxy de `/api` para `http://127.0.0.1:3001`.

### Produção da interface web

```sh
npm run build
npm start
```

Abra `http://127.0.0.1:3001` (ou a porta definida em `PORT`). O Express serve o conteúdo de `dist/` e as rotas da API. O build é obrigatório para a interface de produção; sem `dist/`, o servidor não tem os arquivos estáticos.

### Cliente de terminal

```sh
python chat.py
```

Na primeira execução:

1. Escolha o provedor: `1` Gemini, `2` Groq ou `3` Codex.
2. Informe a API key (Gemini/Groq) ou conclua o login da conta ChatGPT (Codex).
3. Escolha o modelo ou aceite o padrão indicado.
4. Use `/help` para ver os comandos e `/permissao` para ajustar o nível de confirmação.

O cliente de terminal e a interface web podem rodar ao mesmo tempo. Eles são processos independentes, não compartilham conversa, pasta de trabalho nem permissões. A interface web é somente leitura; o terminal pode escrever e executar comandos conforme o nível de permissão.

## 11. Comandos disponíveis

### Scripts npm

| Comando | O que faz |
| --- | --- |
| `npm run dev` | Inicia o Vite em `127.0.0.1:3000`, com proxy `/api` para `127.0.0.1:3001`. |
| `npm run build` | Gera o build de produção em `dist/`. |
| `npm start` | Inicia o Express/tsx em `127.0.0.1:3001` e serve `dist/` se existir. |
| `npm run preview` | Pré-visualização do build pelo Vite (porta padrão 4173); o proxy `/api` é herdado da configuração, mas a API precisa estar rodando via `npm start`. |
| `npm run lint` | Executa `tsc --noEmit` (checagem TypeScript). |
| `npm run clean` | Remove a pasta `dist/`. |

### Comandos Python

| Comando | O que faz |
| --- | --- |
| `python chat.py` | Inicia o cliente de terminal interativo. |
| `python test_tuxassist.py` | Executa a suíte completa de testes Python (script direto). |
| `python -m pytest -q test_mcp_engenharia.py` | Executa os testes pytest das ferramentas MCP de engenharia. |
| `python -m pip install -r requirements.txt` | Instala as dependências Python, incluindo `pytest`. |
| `python servidor_mcp.py` | Inicia o servidor MCP diretamente via stdio; normalmente é iniciado por `chat.py`. |

### Comandos do cliente de terminal

| Comando | Função |
| --- | --- |
| `/help` (`/ajuda`, `/`, `?`) | Mostra a tabela de comandos. |
| `/clear` (`/limpar`, `clear`, `limpar`) | Limpa a conversa ativa, preservando pasta e estado da tarefa. |
| `/mu` (`/model`, `/modelo`) | Troca provedor/modelo. |
| `/esforco [auto\|baixo\|medio\|alto]` | Define o esforço de raciocínio. |
| `/auto` | Ativa a escolha automática de modelo e esforço por pedido. |
| `/pasta [caminho]` (`/workspace`, `/parta`) | Define a pasta de trabalho; com caminho, autoriza a pasta como raiz. |
| `/saida [normal\|diagnostico\|depuracao]` | Define o modo de exibição de ferramentas e resultados. |
| `/permissao [total\|media\|restrita] [permanente]` | Define o nível de permissão; `permanente`/`salvar` grava a escolha. |
| `/debug` | Alterna o modo de saída para `depuracao`. |
| `/tools` | Lista as ferramentas MCP conectadas. |
| `/status` | Mostra provedor, modelo, permissão, esforço, CWD, SESSION_HOME, PROJECT_ROOT, ALLOWED_ROOTS, ferramentas, mensagens, tokens estimados e tempo de sessão. |
| `/conversas [n]` | Exibe o histórico da sessão; `n` limita às últimas mensagens. |
| `/modo` | Atalho legado que alterna entre permissão total e restrita nesta sessão. |
| `/ultimo` | Mostra a saída completa da última ferramenta. |
| `/chaves` | Mostra contas/chaves e o estado do cofre. |
| `/chaves trocar [prov]` | Troca a chave de `gemini` ou `groq`; para `openai`, orienta usar o login Codex. |
| `/chaves apagar [prov]` | Remove a chave do provedor; em `openai`, encerra o Codex e remove o login local. |
| `/exit` (`sair`, `quit`, `/sair`) | Encerra o TuxAssist. |

Além dos comandos com barra:

- `ls` e `ls -la` são executados diretamente, sem chamar a IA.
- `pwd` mostra o CWD atual.
- `cd pasta` altera o diretório de trabalho com confirmação por `pwd`.
- `!comando` executa o comando no shell, sem passar pela IA (sujeito às permissões).
- Frases como “entre na pasta X”, “voltar uma pasta”, “sair daqui”, “voltar ao início da sessão” e “fechar o agente” são reconhecidas pelo classificador de intenções.

## 12. Como acessar a interface web local

Com o backend e o frontend rodando:

- **Desenvolvimento**: `http://127.0.0.1:3000`
- **Produção**: `http://127.0.0.1:3001` (ou `http://127.0.0.1:PORT`)

Abra o endereço no navegador do próprio aparelho Android. A interface mostra:

- indicador **Gemini conectado** ou **Chave Gemini ausente**;
- seletor **Modelo** com AUTO e os modelos disponíveis;
- botão **Nova conversa**;
- campo de mensagem com envio por Enter e quebra de linha por Shift+Enter;
- seção **Pasta de trabalho** para visualizar/alterar a raiz usada pelas ferramentas;
- abaixo das respostas, o roteamento (`AUTO/FIXO · esforço · modelo`) e as ferramentas consultadas;
- avisos de erro, incluindo sugestão de troca de modelo em caso de cota/429.

Para verificar o backend sem a interface:

```sh
curl http://127.0.0.1:3001/api/health
```

O servidor e o Vite escutam apenas em `127.0.0.1`. Não há opção de configuração para expor a interface na rede local; para acessar de outro dispositivo seria necessário alterar o bind no código e adicionar autenticação, o que não faz parte do estado atual do projeto.

## 13. Segurança e configurações importantes

### Interface web

- **Loopback obrigatório**: o Express faz `listen` em `127.0.0.1` e rejeita requisições cujo cabeçalho `Host` não seja `127.0.0.1` ou `localhost` (proteção contra DNS rebinding). O Vite também usa `--host=127.0.0.1`.
- **Chave somente no servidor**: `GEMINI_API_KEY` é lida do `.env` no backend; o navegador nunca recebe a chave. `/api/health` expõe apenas `configured: true/false`.
- **Ferramentas somente leitura**: o modelo web não tem Bash, escrita, exclusão ou execução de comandos. As ações se limitam a listar, procurar e ler arquivos.
- **Validação de caminhos**: `safePath` exige caminho relativo, resolve o caminho real com `realpath` e rejeita qualquer destino fora da pasta de trabalho.
- **Bloqueio de arquivos sensíveis**: `.env` (exceto exemplos), `.ssh`, `.gnupg`, `.aws`, `.git`, `.tuxassist`, cofres, chaves, tokens, credenciais e configurações internas não são lidos.
- **Redação e rejeição de segredos**: o histórico e a saída das ferramentas passam por `redactSecrets`; mensagens que parecem conter chave de API são recusadas antes de chegar ao Gemini.
- **Limites de entrada**: JSON de até 2 MB, mensagem de até 12.000 caracteres, histórico de até 120.000 caracteres e contexto de conversa podado em 80 itens.
- **Sem autenticação de usuário**: qualquer processo/pessoa com acesso ao loopback do aparelho pode usar a interface. Não exponha a porta 3001/3000 em redes públicas nem faça port forwarding sem adicionar autenticação.

### Cliente de terminal

- **Cofre criptografado**: Fernet (AES-128-CBC + HMAC-SHA256), com chave mestra separada em `~/.tuxassist/master.key` (pasta `0700`, arquivo `0600`). Copiar apenas o `.enc` não revela as chaves.
- **Sem chaves em texto puro**: `tuxassist_config.json` é limpo antes de gravar e não contém campos `*_key`. O cofre e os arquivos de estado são gravados com permissão `0600`.
- **Cofre inválido preservado**: se o cofre ou a chave mestra estiverem ilegíveis, o arquivo antigo é renomeado para `.invalido` em vez de ser apagado; o usuário precisa informar a chave novamente.
- **Permissões por ação**: leitura, rotina, importante e destrutiva são classificadas antes da execução. `total` libera tudo; `media` libera leitura/rotina; `restrita` só libera leitura. As confirmações oferecem “uma vez”, “total nesta sessão”, “total permanente” ou “não”.
- **Bloqueio de credenciais**: o MCP recusa leitura de `.env`, `.ssh`, `.gnupg`, `.aws`, `.git`, `.tuxassist`, cofres, chaves privadas, tokens e configurações internas.
- **Redação estrutural**: valores sensíveis são substituídos por `[SEGREDO REDIGIDO]`, preservando aspas, atribuições e o restante do código; chaves privadas e tokens conhecidos também são removidos.
- **Contexto sanitizado**: `contexto.py` remove padrões de senha/token/API key antes de gravar tarefa, operações e resumo. A memória não guarda transcrição nem conteúdo de arquivos.
- **Histórico do prompt**: `~/.tuxassist/historico_prompt.txt` é criado com `0600` e pode conter texto digitado pelo usuário; trate-o como dado privado.
- **Codex**: o App Server é iniciado com `sandbox: read-only` e `approvalPolicy: never` na camada do Codex. As ferramentas dinâmicas do TuxAssist continuam sujeitas às permissões locais antes de qualquer escrita/execução.
- **ESP32**: a ferramenta usa TCP simples, sem TLS nem autenticação. Use apenas em rede local confiável.
- **Dados enviados ao provedor**: mensagens, histórico, conteúdo de arquivos lidos e resultados de ferramentas podem ser enviados ao Gemini/Groq/OpenAI conforme o provedor escolhido. O projeto não é offline.

### Recomendações

- Mantenha `.env`, `tuxassist_config.json`, `tuxassist_context.json`, `tuxassist_web_config.json`, `tuxassist_chaves.enc` e `~/.tuxassist/` fora de repositórios e backups públicos.
- Se fizer backup do cofre, guarde a chave mestra separadamente; juntos, os dois arquivos permitem ler as chaves.
- Revogue/rotacione chaves expostas e prefira chaves com escopo mínimo.
- Não execute o cliente de terminal com permissão `total` sem revisar o que o modelo propõe.
- A redação é uma proteção adicional baseada em padrões, não uma garantia absoluta; evite colar segredos no chat.

## 14. Limitações conhecidas

### Pesquisa e navegação no cliente de terminal

- O navegador usa HTTP(S) e extração local. Páginas que dependem de JavaScript não são renderizadas; não há Playwright/Chromium instalado como requisito no Termux.
- Bing e DuckDuckGo podem apresentar desafios anti-bot. O mecanismo registra o provedor indisponível e tenta os demais; Brave exige chave e opt-in separado.
- O acesso LAN requer que o usuário cite o host no pedido atual ou configure `TUXASSIST_LAN_HOSTS` / `TUXASSIST_ESP32_HOST`. Redirecionamentos para outro host LAN exigem autorização na configuração.
- A interface web Express continua sem pesquisa web; as ferramentas descritas aqui pertencem ao cliente de terminal/MCP.

### Interface web

- Usa **somente Gemini**; não há suporte a Groq ou Codex no navegador.
- As ferramentas são **somente leitura**; não há Bash, escrita, edição, exclusão ou execução de comandos.
- **Sem streaming** para o navegador: a resposta chega completa ao final do processamento. Também não há botão de cancelar uma requisição em andamento.
- O contexto do servidor fica em memória: expira após **30 minutos**, há limite de **100 conversas** e tudo é perdido ao reiniciar o processo. A transcrição do navegador fica em `sessionStorage` e o modelo em `localStorage`.
- A pasta de trabalho é **global no processo Express**: alterar `/api/workspace` em uma sessão afeta as demais. O projeto assume uso local de usuário único.
- A lista de modelos é fixa no servidor (`availableModels`); nomes personalizados não são aceitos pela API web.
- Limites: mensagem de 12.000 caracteres, histórico de 120.000 caracteres, corpo JSON de 2 MB, listagem de 200 itens, busca de 60 resultados/10.000 entradas e profundidade máxima de 8 na busca.
- Não há autenticação de usuário nem suporte a múltiplos usuários.
- `npm run preview` usa a porta padrão do Vite (4173) e depende do backend `npm start` para `/api`; o modo de produção documentado é `npm run build` + `npm start`.
- O `public/` está vazio; os únicos assets servidos em produção são os gerados em `dist/`.

### Cliente de terminal

- Depende da disponibilidade, cota e latência dos provedores externos. Erros 429 são repetidos com backoff, mas podem persistir.
- Limite de **12 rodadas de ferramentas** por pedido; depois disso a conversa retorna aviso.
- Histórico podado para as últimas **10 mensagens** em OpenAI/Groq; no Gemini, após 80 itens, ficam os últimos **12 turnos de usuário**.
- Comandos shell têm timeout de **25 s**; saídas são limitadas a **200.000 caracteres**.
- Listagem: até **120 itens**, profundidade máxima **8**; busca: até **60 resultados** e **10.000 entradas**; leitura: até **300 linhas** por página e **200.000 caracteres** por resposta.
- No Home de navegação e em raízes temporárias de análise, o shell aceita apenas `pwd`, `ls` simples e `cd`.
- O Codex exige o Codex CLI compatível e uma conta ChatGPT com acesso; o catálogo de modelos e os esforços disponíveis variam por conta e podem mudar.
- A opção `3` do menu usa o Codex App Server; o módulo OAuth (`chatgpt_auth.py`) não é uma opção separada de login no menu atual.
- Chaves do cofre dependem da chave mestra. Se `~/.tuxassist/master.key` for perdida, as chaves antigas não podem ser descriptografadas; o cofre antigo é arquivado e as chaves precisam ser informadas novamente.
- O cliente é interativo (REPL); não há servidor HTTP nem API pública do terminal.
- A suíte de testes não cobre a interface React no navegador nem fluxos E2E completos.

### Gerais

- Projeto local de usuário único, sem banco de dados, telemetria, controle de acesso ou multiusuário.
- Não funciona offline: as respostas dependem dos provedores de IA.
- Nomes de modelos e catálogos podem mudar nos provedores; o código contém listas e preferências que podem ficar desatualizadas.
- A detecção de intenção e a classificação de esforço são heurísticas locais; pedidos ambíguos podem exigir reformulação.
- A documentação não descreve deploy em nuvem, containerização ou exposição pública, pois o projeto foi projetado para loopback no Termux.

## 15. Verificações e testes

### Suíte Python

```sh
python test_tuxassist.py
```

A suíte é um script com 22 funções de teste (não é pytest) e cobre:

- ferramentas MCP, pastas existentes/vazias/inexistentes, leitura e execução;
- redação de valores, leitura paginada e bloqueio de arquivos privados;
- renderização de diagnóstico e modos de saída;
- diretório de trabalho, tamanhos de mensagem, `ls` direto e intenções de navegação;
- modelo/esforço automático, conversão para a Responses API e parser de 429;
- memória de conversa, NLU e comando `/conversas`;
- navegação com SESSION_HOME, `pwd`, continuidade e recuperação;
- níveis de permissão, CWD/PROJECT_ROOT/ALLOWED_ROOTS e menu de permissão;
- OAuth local do ChatGPT, login Codex e ponte de ferramentas do Codex;
- regressões da auditoria de segurança (bloqueios de credenciais, backup, contexto e MCP).

A suíte usa mocks/fakes para as chamadas externas e não precisa de chaves reais de API para a maior parte dos testes.

### Testes das ferramentas MCP de engenharia (pytest)

```sh
python -m pytest -q test_mcp_engenharia.py
```

`pytest` está declarado em `requirements.txt` (`>=8.0`). A suíte `test_mcp_engenharia.py` cobre exploração/análise de código, escrita/edição/correção, compilação, gerenciamento de dependências, backup/restauração, validação de projeto, bloqueios de credenciais e integração MCP via stdio.

### Frontend e TypeScript

```sh
npm run lint
npm run build
```

- `npm run lint` executa `tsc --noEmit` e verifica os tipos do frontend e do servidor.
- `npm run build` gera o bundle de produção em `dist/`.

Não há testes automatizados de navegador nem configuração de E2E no repositório.
