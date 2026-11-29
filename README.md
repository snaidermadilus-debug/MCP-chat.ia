# TuxAssist

Aplicação web local em React/Vite com backend Express e Gemini. O cliente de terminal Python (`chat.py`) continua disponível separadamente.

## Aplicação web

1. Instale as dependências Node: `npm install`.
2. Copie `.env.example` para `.env` e configure `GEMINI_API_KEY`.
3. No primeiro terminal, inicie a API: `npm start`.
4. No segundo terminal, inicie a interface: `npm run dev` e abra `http://127.0.0.1:3000`.

Para produção, rode `npm run build` e depois `npm start`; o Express serve os arquivos compilados e a API na porta `3001` (ou no valor de `PORT`). `CHAT_ROOT` define o diretório que as ferramentas de leitura podem acessar; por padrão, é o diretório de onde `npm start` foi executado. As ferramentas web só listam, procuram e leem arquivos. A API e o Vite ficam vinculados a `127.0.0.1`.

## Cliente de terminal Python

Instale as dependências listadas em `requirements.txt` no Python usado pelo Termux e execute `python chat.py`. Use `/pasta /caminho/absoluto` para selecionar e salvar a pasta de trabalho (por exemplo `/pasta /data/data/com.termux/files/home`); `/pasta` mostra a pasta atual. O cliente inicia pedindo confirmação antes de comandos de shell sugeridos pela IA; `/modo` permite alternar esse comportamento. `!comando` continua sendo execução direta no terminal.

## Verificações

- `npm run lint` — checagem TypeScript.
- `npm run build` — build do frontend.
- `python test_tuxassist.py` — suíte de testes Python.
