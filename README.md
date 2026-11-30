# TuxAssist v2.7.5

Aplicação web local em React/Vite com backend Express e Gemini. O cliente de terminal Python (`chat.py`) continua disponível separadamente.

## Aplicação web

1. Instale as dependências Node: `npm install`.
2. Copie `.env.example` para `.env` e configure `GEMINI_API_KEY`.
3. No primeiro terminal, inicie a API: `npm start`.
4. No segundo terminal, inicie a interface: `npm run dev` e abra `http://127.0.0.1:3000`.

Para produção, rode `npm run build` e depois `npm start`; o Express serve os arquivos compilados e a API na porta `3001` (ou no valor de `PORT`). `CHAT_ROOT` define o diretório que as ferramentas de leitura podem acessar; por padrão, é o diretório de onde `npm start` foi executado. Na interface do navegador, use o seletor **Modelo** no topo para alternar entre Gemini 3.8 Flash, Gemini 3.6 Flash, Gemini 3.5 Flash-Lite e Gemini 3.1 Flash-Lite. A escolha fica salva neste navegador; a conversa é reaproveitada como texto ao trocar de modelo. Se uma chamada receber erro 429 de cota, a interface orienta a escolher outro modelo e reenviar o pedido. A disponibilidade e a cota de cada modelo dependem do projeto Google AI Studio. Abra **Pasta de trabalho** abaixo do campo de mensagem para escolher e salvar permanentemente o diretório permitido (por exemplo, `/data/data/com.termux/files/home`). Sem escolha salva, o servidor usa `CHAT_ROOT` ou a pasta de onde foi iniciado; quando `CHAT_ROOT` estiver definido, ele prevalece sobre a pasta salva. Pedidos simples como `ls`, `faz o ls` e `faz o ls pra mim` são listados localmente sem chamada ao modelo. Pedidos explícitos como `Entrar nessa pasta aí pra mim. Nmap.ip` entram em uma subpasta localmente, atualizam a pasta de trabalho e salvam a escolha sem depender do Gemini; pedidos de análise continuam usando Gemini. A pasta selecionada é persistida em `tuxassist_web_config.json`. As ferramentas web só listam, procuram e leem arquivos. A API e o Vite ficam vinculados a `127.0.0.1`.

## Cliente de terminal Python

Instale as dependências listadas em `requirements.txt` no Python do Termux e execute `python chat.py`. Ao iniciar, escolha o provedor no menu 1 (Gemini), 2 (Groq) ou 3 (Codex). Uma chave já salva é reutilizada sem perguntar novamente; ao selecionar o mesmo provedor, o modelo salvo também é reaproveitado. Modelos incompatíveis com o provedor escolhido são corrigidos pelo menu de seleção. Use `/mu` para trocar durante a conversa. O esforço AUTO é o padrão: classifica cada pedido localmente e escolhe modelo e profundidade de raciocínio conforme a tarefa. Use `/esforco baixo|medio|alto` para fixar um nível ou `/esforco auto` (alias `/auto`) para voltar à seleção automática. Use `/pasta /caminho/absoluto` para selecionar e salvar a pasta de trabalho; `/pasta` mostra a pasta atual. A opção 3 do menu usa o **Codex CLI** autenticado com sua conta ChatGPT, sem API key. Instale o Codex CLI e entre uma vez com `codex login`; no primeiro uso, o TuxAssist também oferece o login por código de dispositivo. Os modelos e esforços são carregados do Codex App Server. A cota varia conforme o plano ChatGPT; o Codex está disponível também no plano Free, sujeito aos limites desse plano. As ferramentas de arquivos e comandos continuam passando pelas permissões do TuxAssist; o shell interno do Codex fica em somente leitura. Use `/chaves apagar openai` para desconectar a conta Codex. O nível padrão é `media`. Use `/permissao total|media|restrita` para alterar nesta sessão e acrescente `permanente` para salvar a escolha (por exemplo, `/permissao restrita permanente`); `/permissao salvar` grava o nível atual. TOTAL executa sem perguntar, MÉDIA executa leituras e tarefas rotineiras e pede confirmação para ações importantes ou destrutivas, e RESTRITA pede confirmação para qualquer ação que altere dados. Leituras como `ls` não pedem confirmação. A política vale igualmente para comandos `!`, atalhos e ferramentas sugeridas pela IA. Nas confirmações interativas, navegue pelas opções com as setas e confirme com Enter. O seletor roda em thread separada para funcionar dentro do loop assíncrono do chat; em terminais sem TTY, a seleção numérica continua disponível. `/modo` permanece como atalho legado entre TOTAL e RESTRITA.

O acesso opcional ao ESP32 usa `TUXASSIST_ESP32_HOST` e `TUXASSIST_ESP32_PORT` (padrão `2222`), definidos no ambiente antes de iniciar `python chat.py`.

## Verificações

- `npm run lint` — checagem TypeScript.
- `npm run build` — build do frontend.
- `python test_tuxassist.py` — suíte de testes Python.
