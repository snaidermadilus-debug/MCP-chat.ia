# TuxAssist v2.8.0

Aplicação web local em React/Vite com backend Express e Gemini. O cliente de terminal Python (`chat.py`) continua disponível separadamente.

## Baixar e entrar na pasta no Termux

Instale Git e Node.js e clone o repositório:

```sh
pkg update
pkg upgrade
pkg install git nodejs
git clone https://github.com/snaidermadilus-debug/MCP-chat.ia.git
cd MCP-chat.ia
pwd
```

`cd MCP-chat.ia` muda o terminal para a pasta do projeto; `pwd` confirma o caminho atual. Rode os próximos comandos a partir dessa pasta.

## Aplicação web

Instale as dependências usando o lockfile e crie o arquivo local de configuração:

```sh
npm ci
cp .env.example .env
```

Edite `.env` e defina `GEMINI_API_KEY` com sua chave do Google AI Studio. O arquivo `.env` é local e está ignorado pelo Git.

Para desenvolver, deixe a API rodando no primeiro terminal:

```sh
npm start
```

Abra outro terminal, entre de novo na pasta do projeto e inicie a interface:

```sh
cd ~/MCP-chat.ia
npm run dev
```

Abra `http://127.0.0.1:3000` no navegador do aparelho. Para executar a versão de produção, rode `npm run build` e depois `npm start`; ela será servida em `http://127.0.0.1:3001` (ou na porta definida por `PORT`).

`CHAT_ROOT` define o diretório que as ferramentas de leitura podem acessar; por padrão, o servidor usa a pasta de onde `npm start` foi executado. No seletor **Modelo**, a opção **AUTO** (padrão) classifica cada solicitação localmente e seleciona esforço baixo/médio/alto e o modelo Gemini adequado, sem uma chamada extra de classificação. O modelo e o esforço usados aparecem abaixo de cada resposta. Se preferir, selecione um modelo fixo; nesse caso, o esforço ainda se ajusta automaticamente à solicitação. A escolha fica salva neste navegador. Se uma chamada receber erro 429 de cota, escolha outro modelo e reenvie o pedido. Abra **Pasta de trabalho** abaixo do campo de mensagem para escolher e salvar o diretório acessível. Quando `CHAT_ROOT` estiver definido, ele prevalece sobre a pasta salva. Pedidos simples como `ls` são listados localmente, sem chamada ao modelo. Pedidos explícitos para entrar em uma subpasta atualizam a pasta de trabalho; pedidos de análise continuam usando Gemini. As ferramentas web só listam, procuram e leem arquivos. A API e o Vite ficam vinculados a `127.0.0.1`.

## Cliente de terminal Python

Para habilitar o cliente de terminal, instale Python, pip e a biblioteca criptográfica do Termux; depois instale os requisitos do projeto:

```sh
pkg install python python-pip python-cryptography
python -m pip install -r requirements.txt
python chat.py
```

Ao iniciar, escolha o provedor no menu 1 (Gemini), 2 (Groq) ou 3 (Codex). Gemini e Groq pedem uma chave quando necessário e a guardam no cofre local criptografado. Para usar Codex, instale o Codex CLI e autentique com `codex login`; o TuxAssist também oferece login por código de dispositivo. Na primeira execução, a pasta de trabalho padrão é a pasta do projeto, independentemente de onde o Termux foi aberto; uma pasta escolhida anteriormente continua sendo usada. Use `/pasta /caminho/absoluto` para escolher outra pasta ou `/pasta` para conferir a atual. O comando `/permissao total|media|restrita` altera as confirmações das ferramentas; `/help` lista os demais comandos.

O terminal aceita `cd pasta` e pedidos como “entre na pasta Nmap.ip”; o diretório é aplicado ao cliente e ao servidor MCP. `ls`, leitura de arquivos e comandos seguintes usam esse mesmo diretório. A navegação não apaga a conversa. A memória operacional entre sessões fica em `tuxassist_context.json` (ignorado pelo Git): guarda diretório/projeto, último arquivo aberto, tarefa recente e operações, sem transcrição, conteúdo de arquivos ou chaves. `/clear` limpa a conversa ativa, preservando o diretório de trabalho e o estado persistente da tarefa.

A ferramenta `ler_arquivo` aceita arquivos de texto com ou sem extensão. Valores sensíveis são ocultados mantendo aspas, atribuição e código ao redor; `[SEGREDO REDIGIDO]` informa ao modelo que aquele valor foi removido intencionalmente e que deve analisar o restante sem pedir nem adivinhar o segredo. A leitura é paginada por linhas (`linha_inicio` e `limite_linhas`, padrão 200 e máximo 300), informa a faixa recebida e como pedir a próxima página. Arquivos binários são identificados e não enviados como texto.

O servidor MCP oferece listagem, leitura, busca, execução Bash e comando remoto opcional para ESP32. Este repositório não registra ferramenta nem integração YouTube; nenhuma chamada ou resultado de YouTube é simulado.

O acesso opcional ao ESP32 usa `TUXASSIST_ESP32_HOST` e `TUXASSIST_ESP32_PORT` (padrão `2222`), definidos no ambiente antes de iniciar `python chat.py`.

## Verificações

- `npm run lint` — checagem TypeScript.
- `npm run build` — build do frontend.
- `python test_tuxassist.py` — suíte de testes Python.
