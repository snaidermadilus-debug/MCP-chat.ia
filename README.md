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

O terminal aceita `cd pasta` e pedidos como “entre na pasta Nmap.ip”; o diretório é aplicado ao cliente e ao servidor MCP e confirmado com `pwd` antes de atualizar o contexto. Navegar por subpastas de **TERMUX_HOME** é permitido sem adicioná-las a `ALLOWED_ROOTS`; fora das raízes autorizadas, `pwd`, `ls` simples e `cd` funcionam. Ao pedir explicitamente uma análise do código na pasta atual, o TuxAssist concede acesso de leitura temporário apenas para essa pasta e sessão, sem alterar a configuração persistente. Nesse escopo, comandos Bash ficam restritos a `pwd`, `ls` simples e `cd`; escrita, exclusão e execução arbitrária continuam bloqueadas. Leitura e análise continuam protegidas pela redação de segredos. “Sair dessa pasta”, “sair daqui”, “voltar para o Home” e “quero sair do projeto” retornam ao Home real do terminal (`$HOME`). No início de cada execução, **SESSION_HOME** registra separadamente o diretório de lançamento. “Voltar ao início da sessão”, “voltar para session home” e “voltar para a pasta inicial” retornam a SESSION_HOME. “Voltar uma pasta”, “subir um diretório” e “ir para a pasta pai” executam uma subida de nível. “Sair do TuxAssist”, “encerrar o programa” e “fechar o agente” encerram a aplicação. A barra de entrada exibe o CWD atual, e `/status` mostra também SESSION_HOME. A memória operacional entre sessões fica em `tuxassist_context.json` (ignorado pelo Git): guarda diretório/projeto, último arquivo aberto, tarefa recente e operações, sem transcrição, conteúdo de arquivos ou chaves. SESSION_HOME é capturado novamente a cada execução e não substitui o diretório salvo. `/clear` limpa a conversa ativa, preservando o diretório de trabalho e o estado persistente da tarefa.

As permissões de caminho separam **TERMUX_HOME** (destino de navegação, sem acesso geral a arquivos), **SESSION_HOME**, **CWD** (base de caminhos relativos), **PROJECT_ROOT** (raiz detectada por marcadores próximos como `.git`/`package.json`, ou configurada) e **ALLOWED_ROOTS** (limites de acesso a arquivos). `..` e arquivos de outras subpastas são aceitos depois de normalizar o caminho, desde que continuem dentro de uma raiz permitida; links simbólicos são resolvidos antes da verificação. Um caminho externo continua bloqueado para leitura/escrita. `/pasta /caminho/do/projeto` é uma escolha explícita: define esse projeto como raiz e o adiciona às raízes autorizadas. Para raízes adicionais, defina `TUXASSIST_ALLOWED_ROOTS` separando caminhos por `:` no Termux; `TUXASSIST_PROJECT_ROOT` pode fixar a raiz do projeto. `/status` mostra CWD, raiz e raízes permitidas.

`/saida normal` (padrão) oculta chamadas e resultados internos bem-sucedidos; comandos digitados diretamente (`ls` e `!comando`) continuam mostrando sua saída. Falhas aparecem resumidas, e `/ultimo` mostra a resposta completa da última ferramenta. `/saida diagnostico` mostra informações das ferramentas e a resposta técnica completa. `/saida depuracao` (ou `/debug`) mostra ferramenta, argumentos redigidos e resposta completa. Os modos não escondem erros e podem ser alterados a qualquer momento.

A ferramenta `ler_arquivo` aceita arquivos de texto com ou sem extensão. Valores sensíveis são ocultados mantendo aspas, atribuição e código ao redor; `[SEGREDO REDIGIDO]` informa ao modelo que aquele valor foi removido intencionalmente e que deve analisar o restante sem pedir nem adivinhar o segredo. A leitura é paginada por linhas (`linha_inicio` e `limite_linhas`, padrão 200 e máximo 300), informa a faixa recebida e como pedir a próxima página. Arquivos binários são identificados e não enviados como texto.

Ao solicitar análise, revisão, depuração ou correção de código, o cliente de terminal formata diagnósticos compactos com cores ANSI: 🔴 erro confirmado, 🟡 ponto de atenção, 🔵 informação técnica, 🔹 dependência externa, ⚪ informação insuficiente e 🟢 verificado. Os itens mostram arquivo/linha quando informados, trecho e explicação; a IA recebe instruções para pesquisar dependências relacionadas, declarar incerteza e só marcar código verificado quando houver uma checagem concreta. A saída usa rolagem normal, sem caixas ou sequências de reposicionamento do cursor. Avisos, por si só, não autorizam alterações automáticas.

O servidor MCP oferece listagem, leitura, busca, execução Bash e comando remoto opcional para ESP32. Este repositório não registra ferramenta nem integração YouTube; nenhuma chamada ou resultado de YouTube é simulado.

O acesso opcional ao ESP32 usa `TUXASSIST_ESP32_HOST` e `TUXASSIST_ESP32_PORT` (padrão `2222`), definidos no ambiente antes de iniciar `python chat.py`.

## Verificações

- `npm run lint` — checagem TypeScript.
- `npm run build` — build do frontend.
- `python test_tuxassist.py` — suíte de testes Python.
