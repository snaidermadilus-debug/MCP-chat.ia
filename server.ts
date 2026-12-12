import 'dotenv/config';
import express, { type Request, type Response } from 'express';
import { GoogleGenAI, ThinkingLevel, Type, type Content, type FunctionDeclaration, type Part } from '@google/genai';
import { randomUUID } from 'node:crypto';
import { constants as fsConstants, promises as fs } from 'node:fs';
import { createReadStream } from 'node:fs';
import { createInterface } from 'node:readline';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

type ToolArgs = Record<string, unknown>;

function isSensitiveFile(file: string): boolean {
  const parts = file.split(path.sep).map((part) => part.toLowerCase());
  const name = parts.at(-1) || '';
  const safeEnvFiles = new Set(['.env.example', '.env.sample', '.env.template']);
  if (parts.some((part) => ['.ssh', '.gnupg', '.aws', '.git', '.tuxassist'].includes(part))) return true;
  if (name.startsWith('.env') && !safeEnvFiles.has(name)) return true;
  if ([
    '.netrc', '.npmrc', '.pypirc', '.git-credentials', 'auth.json', 'chatgpt_auth.json',
    'credentials.json', 'token.json', 'tokens.json', 'cookies.sqlite',
    'cofre.py', 'tuxassist_config.json', 'tuxassist_context.json',
    'tuxassist_web_config.json', 'tuxassist_chaves.enc',
  ].includes(name)) return true;
  if (/^(secret|secrets|credential|credentials)\./.test(name) || /^id_(rsa|dsa|ecdsa|ed25519)$/.test(name)) return true;
  return ['.enc', '.pem', '.key', '.p12', '.pfx', '.jks', '.keystore'].includes(path.extname(name));
}

function redactSecrets(text: string): string {
  return text
    .replace(/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/g, '[CHAVE PRIVADA REDIGIDA]')
    .replace(/\b(?:AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9_-]{20,}|gsk_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|mfa\.[\w-]{80,})\b/g, '[SEGREDO REDIGIDO]')
    .replace(/((?:["']?)(?:[\w.-]*(?:api[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|refresh[_-]?token|secret[_-]?key|authorization|database[_-]?url|connection[_-]?string|dsn)|[\w.-]+[_\-.](?:token|secret|senha|cookie|bearer)|token|secret|senha|cookie|bearer)["']?\s*[:=]\s*)(["'])(?:\\.|(?!(?:\2))[\s\S])*?\2/gim, (_match, prefix: string, quote: string) => `${prefix}${quote}[SEGREDO REDIGIDO]${quote}`)
    .replace(/((?:["']?)(?:[\w.-]*(?:api[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|refresh[_-]?token|secret[_-]?key|authorization|database[_-]?url|connection[_-]?string|dsn)|[\w.-]+[_\-.](?:token|secret|senha|cookie|bearer)|token|secret|senha|cookie|bearer)["']?\s*[:=]\s*)(?:(?:Bearer|Basic)\s+)?(?![$({["'])(?!(?:string|number|boolean|bigint|symbol|object|unknown|any|never|void|null|undefined|true|false)\b)(?!(?:process\.env|import\.meta\.env|os\.environ|os\.getenv|getenv|deno\.env)\b)(?![A-Za-z_$][\w.$]*\s*[\(\[])([^\s,;#]{6,})/gim, '$1[SEGREDO REDIGIDO]')
    .replace(/(authorization\s*:\s*bearer\s+)[^\s,]+/gim, '$1[SEGREDO REDIGIDO]');
}

const secretInputPattern = /(AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|mfa\.[\w-]{80,}|[\w-]{24}\.[\w-]{6}\.[\w-]{25,})/;

const app = express();
const port = Number(process.env.PORT || 3001);
const currentDir = path.dirname(fileURLToPath(import.meta.url));
const distDir = path.join(currentDir, 'dist');
const workspaceConfigFile = path.join(currentDir, 'tuxassist_web_config.json');
// SESSION_HOME: the directory where TuxAssist was initially started
const sessionHome = path.resolve(process.env.CHAT_ROOT?.trim() || process.cwd());
let root = sessionHome;
const maxMessageLength = 12_000;
const maxHistoryChars = 120_000;
const maxToolOutputChars = 200_000;
const conversations = new Map<string, { contents: Content[]; updatedAt: number; model: string }>();
const availableModels = [
  { id: 'gemini-3.8-flash', label: 'Gemini 3.8 Flash · equilibrado' },
  { id: 'gemini-3.6-flash', label: 'Gemini 3.6 Flash · rápido' },
  { id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite · econômico' },
  { id: 'gemini-3.1-flash-lite', label: 'Gemini 3.1 Flash-Lite · econômico' },
] as const;
const defaultModel = 'gemini-3.5-flash-lite';
type Effort = 'low' | 'medium' | 'high';

function classifyEffort(message: string): Effort {
  const normalized = message.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const highSignals = /\b(codigo|code|program|implemente|implementar|bug|erro|debug|corrija|corrigir|auditoria|seguranca|arquitetura|migracao|refator|analise completa|analise todo|otimiz|race condition|vazamento|deploy|build|typecheck|lint)\b/;
  if (highSignals.test(normalized) || message.length > 1800 || (message.match(/\n/g)?.length ?? 0) >= 12 || /```/.test(message)) return 'high';
  if (message.length > 350 || /\b(explique|explique|compare|resuma|resumir|analise|como funciona|por que|planeje|passo a passo|diferenca|diferenca entre)\b/.test(normalized)) return 'medium';
  return 'low';
}

function modelForEffort(effort: Effort): string {
  if (effort === 'high') return 'gemini-3.8-flash';
  if (effort === 'medium') return 'gemini-3.6-flash';
  return 'gemini-3.5-flash-lite';
}
app.disable('x-powered-by');
// Evita DNS rebinding: o servidor é local e só aceita Host loopback.
app.use((req: Request, res: Response, next) => {
  const host = String(req.headers.host || '').toLowerCase();
  if (!/^(?:127\.0\.0\.1|localhost)(?::\d+)?$/.test(host)) {
    res.status(403).json({ error: 'Host não permitido.' });
    return;
  }
  next();
});
// O histórico do cliente pode ser grande; o servidor limita o total aceito em maxHistoryChars.
app.use(express.json({ limit: '2mb' }));

const declarations: FunctionDeclaration[] = [
  { name: 'listar_arquivos', description: 'Lista arquivos e pastas dentro da raiz permitida.', parameters: { type: Type.OBJECT, properties: { pasta: { type: Type.STRING, description: 'Caminho relativo à raiz permitida.' } } } },
  { name: 'ler_arquivo', description: 'Lê arquivos de texto, inclusive sem extensão, com segredos redigidos e paginação por linhas.', parameters: { type: Type.OBJECT, properties: { arquivo: { type: Type.STRING, description: 'Caminho relativo à raiz permitida.' }, linha_inicio: { type: Type.NUMBER, description: 'Primeira linha da página (padrão 1).' }, limite_linhas: { type: Type.NUMBER, description: 'Linhas por página, máximo 300 (padrão 200).' } }, required: ['arquivo'] } },
  { name: 'procurar_arquivos', description: 'Busca nomes de arquivos e pastas dentro da raiz permitida.', parameters: { type: Type.OBJECT, properties: { nome_ou_padrao: { type: Type.STRING }, pasta: { type: Type.STRING } }, required: ['nome_ou_padrao'] } },
];

function getString(args: ToolArgs, key: string, fallback = ''): string {
  const value = args[key];
  return typeof value === 'string' ? value : fallback;
}

// Enhanced navigation intent detection
function isSimpleListRequest(message: string): boolean {
  const normalized = message.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase().trim();
  return /^(?:(?:por favor|pode|poderia)\s+)?(?:(?:faz|faca|fazer|roda|rode|executa|execute|lista|liste|listar|mostra|mostre)\s+)?(?:o\s+)?(?:comando\s+)?ls(?:\s+(?:pra mim|para mim|par mim|aqui|nessa pasta|nesta pasta|na pasta atual))?[.!?]*$/.test(normalized);
}

function extractWorkspaceNavigation(message: string): string | null {
  const match = message.trim().match(
    /^(?:por favor\s+)?(?:entrar|entra|entre|acessar|acesse|acessa|abrir|abra|abre|ir|vá|vai)\s+(?:(?:nessa|na|em|para a|para|à)\s+)?(?:pasta|diretório|diretorio)(?:\s+de trabalho)?(?:\s+(?:aí|ai))?(?:\s+(?:pra mim|para mim))?[\s:,.!?-]*(.*)$/i,
  );
  return match ? match[1].trim().replace(/[!?;,]+$/, '') : null;
}

function historyAsContents(value: unknown): Content[] {
  if (!Array.isArray(value)) return [];
  const result: Content[] = [];
  let used = 0;
  // Keep the most recent messages that fit in the context budget, in original order.
  for (const item of value.slice(-30).reverse()) {
    if (!item || typeof item !== 'object') continue;
    const entry = item as { role?: unknown; text?: unknown };
    if ((entry.role !== 'user' && entry.role !== 'model') || typeof entry.text !== 'string') continue;
    const text = redactSecrets(entry.text.slice(0, maxMessageLength));
    if (used + text.length > maxHistoryChars) break;
    result.unshift({ role: entry.role, parts: [{ text }] });
    used += text.length;
  }
  return result;
}

function pruneConversations(now = Date.now()): void {
  for (const [id, conversation] of conversations) {
    if (now - conversation.updatedAt > 30 * 60 * 1000) conversations.delete(id);
  }
  while (conversations.size >= 100) {
    const oldest = [...conversations.entries()].sort((a, b) => a[1].updatedAt - b[1].updatedAt)[0];
    if (!oldest) break;
    conversations.delete(oldest[0]);
  }
}

async function safePath(input: string): Promise<string> {
  if (!input || path.isAbsolute(input)) throw new Error('Informe um caminho relativo à raiz permitida.');
  const target = path.resolve(root, input);
  if (target !== root && !target.startsWith(`${root}${path.sep}`)) throw new Error('Caminho fora da raiz permitida.');
  const real = await fs.realpath(target);
  if (real !== root && !real.startsWith(`${root}${path.sep}`)) throw new Error('O caminho aponta para fora da raiz permitida.');
  return real;
}

async function setWorkspace(requestedPath: string, allowedBase?: string): Promise<string> {
  const target = path.resolve(path.isAbsolute(requestedPath) ? requestedPath : path.join(root, requestedPath));
  if (allowedBase && target !== allowedBase && !target.startsWith(`${allowedBase}${path.sep}`)) {
    throw new Error('A navegação relativa só pode entrar em pastas dentro da pasta de trabalho atual.');
  }
  const workspace = await fs.realpath(target);
  const stat = await fs.stat(workspace);
  await fs.access(workspace, fsConstants.R_OK | fsConstants.X_OK);
  if (!stat.isDirectory()) throw new Error('O caminho informado não é uma pasta.');
  if (allowedBase && workspace !== allowedBase && !workspace.startsWith(`${allowedBase}${path.sep}`)) {
    throw new Error('A pasta aponta para fora da pasta de trabalho atual.');
  }
  const temporaryFile = `${workspaceConfigFile}.${process.pid}.${randomUUID()}.tmp`;
  try {
    await fs.writeFile(temporaryFile, `${JSON.stringify({ workspace }, null, 2)}\n`, { mode: 0o600 });
    await fs.chmod(temporaryFile, 0o600);
    await fs.rename(temporaryFile, workspaceConfigFile);
  } catch (error) {
    await fs.unlink(temporaryFile).catch(() => undefined);
    throw error;
  }
  root = workspace;
  return root;
}

async function executeTool(name: string, args: ToolArgs): Promise<string> {
  try {
    if (name === 'ler_arquivo') {
      const file = await safePath(getString(args, 'arquivo'));
      if (isSensitiveFile(file)) return 'Leitura bloqueada: o caminho parece conter credenciais ou material privado.';
      const stat = await fs.stat(file);
      if (!stat.isFile()) return 'O caminho informado não é um arquivo.';
      const linhaInicio = Math.max(1, Math.floor(Number(args.linha_inicio) || 1));
      const limiteLinhas = Math.max(1, Math.min(300, Math.floor(Number(args.limite_linhas) || 200)));
      const amostra = await fs.open(file, 'r');
      try {
        const buffer = Buffer.alloc(8192);
        const { bytesRead } = await amostra.read(buffer, 0, buffer.length, 0);
        if (buffer.subarray(0, bytesRead).includes(0)) return 'O arquivo parece binário e não foi enviado para análise como texto.';
      } finally {
        await amostra.close();
      }
      const linhas: string[] = [];
      let temMais = false;
      let numero = 0;
      const leitor = createInterface({ input: createReadStream(file, { encoding: 'utf8' }), crlfDelay: Infinity });
      for await (const linha of leitor) {
        numero += 1;
        if (numero < linhaInicio) continue;
        if (linhas.length >= limiteLinhas) { temMais = true; leitor.close(); break; }
        const segura = linha.length > 4000 ? `${linha.slice(0, 4000)} [linha longa truncada]` : linha;
        linhas.push(`${String(numero).padStart(6)}: ${segura}`);
      }
      if (!linhas.length) return `O arquivo existe, mas não há conteúdo a partir da linha ${linhaInicio}.`;
      const linhaFim = linhaInicio + linhas.length - 1;
      const pagina = temMais ? `há mais conteúdo; próxima página começa na linha ${linhaFim + 1}` : 'fim do arquivo';
      const corpo = redactSecrets(linhas.join('\n'));
      const limitado = corpo.length > maxToolOutputChars
        ? `${corpo.slice(0, maxToolOutputChars)}\n[saída limitada a ${maxToolOutputChars} caracteres; use limite_linhas menor ou avance a página]`
        : corpo;
      return `[LEITURA SEGURA: valores de credenciais foram ocultados intencionalmente; estrutura e restante do código foram preservados. Não solicite valores secretos.]\nArquivo: ${getString(args, 'arquivo')} · linhas ${linhaInicio}–${linhaFim} · ${pagina}\n${limitado}`;
    }

    if (name === 'listar_arquivos') {
      const dir = await safePath(getString(args, 'pasta', '.'));
      const entries: string[] = [];
      const directory = await fs.opendir(dir);
      for await (const entry of directory) {
        if (entry.name.startsWith('.') || ['node_modules', 'dist', 'build', '__pycache__', '.cache'].includes(entry.name)) continue;
        if (isSensitiveFile(path.join(dir, entry.name))) continue;
        entries.push(`${entry.isDirectory() ? '[DIR]' : '[ARQ]'} ${entry.name}`);
        if (entries.length >= 200) break;
      }
      return entries.join('\n') || '(pasta vazia)';
    }

    if (name === 'procurar_arquivos') {
      const term = getString(args, 'nome_ou_padrao').toLocaleLowerCase();
      if (!term) return 'O termo de busca não pode ficar vazio.';
      const start = await safePath(getString(args, 'pasta', '.'));
      const results: string[] = [];
      const pending = [{ dir: start, depth: 0 }];
      let visited = 0;
      while (pending.length && results.length < 60 && visited < 10_000) {
        const current = pending.pop()!;
        const directory = await fs.opendir(current.dir);
        for await (const entry of directory) {
          if (entry.name.startsWith('.') || ['node_modules', 'dist', 'build', '__pycache__', '.cache'].includes(entry.name)) continue;
          const entryPath = path.join(current.dir, entry.name);
          if (isSensitiveFile(entryPath)) continue;
          visited += 1;
          const relative = path.relative(root, entryPath);
          if (entry.name.toLocaleLowerCase().includes(term)) results.push(`${entry.isDirectory() ? '[DIR]' : '[ARQ]'} ${relative}`);
          if (entry.isDirectory() && current.depth < 8) pending.push({ dir: entryPath, depth: current.depth + 1 });
          if (results.length >= 60) break;
        }
      }
      const suffix = visited >= 10_000 ? '\n... (busca limitada a 10.000 itens).' : '';
      return results.length ? results.join('\n') + suffix : visited >= 10_000 ? 'Busca interrompida após 10.000 itens sem resultados.' : 'Nenhum resultado encontrado.';
    }
    return 'Ferramenta desconhecida.';
  } catch (error) {
    return `Falha na ferramenta: ${error instanceof Error ? error.message : 'erro desconhecido'}`;
  }
}

app.get('/api/health', (_req: Request, res: Response) => {
  res.json({
    ok: true,
    configured: Boolean(process.env.GEMINI_API_KEY),
    tools: declarations.map(({ name }) => name),
    models: availableModels,
    defaultModel,
    defaultMode: 'auto',
    workspace: root,
  });
});

app.post('/api/workspace', async (req: Request, res: Response) => {
  const requestedPath = req.body?.path;
  if (typeof requestedPath !== 'string' || !path.isAbsolute(requestedPath) || requestedPath.length > 1024) {
    res.status(400).json({ error: 'Informe o caminho absoluto de uma pasta.' });
    return;
  }
  try {
    const workspace = await setWorkspace(requestedPath);
    res.json({ workspace });
  } catch (error) {
    res.status(400).json({ error: error instanceof Error ? error.message : 'Não foi possível selecionar essa pasta.' });
  }
});

app.post('/api/chat', async (req: Request, res: Response) => {
  const { message, sessionId, model: requestedModel, history: requestedHistory } = req.body as {
    message?: unknown; sessionId?: unknown; model?: unknown; history?: unknown;
  };
  if (typeof sessionId !== 'string' || !/^[0-9a-f-]{36}$/i.test(sessionId)) {
    res.status(400).json({ error: 'Identificador de conversa inválido.' });
    return;
  }
  if (typeof message !== 'string' || message.trim().length === 0 || message.length > maxMessageLength) {
    res.status(400).json({ error: `A mensagem deve ter entre 1 e ${maxMessageLength} caracteres.` });
    return;
  }
  if (secretInputPattern.test(message)) {
    res.status(400).json({ error: 'A mensagem parece conter uma chave de API. Remova o segredo antes de enviar.' });
    return;
  }
  const autoMode = requestedModel === undefined || requestedModel === 'auto';
  const model = autoMode
    ? modelForEffort(classifyEffort(message))
    : typeof requestedModel === 'string' && availableModels.some(({ id }) => id === requestedModel) ? requestedModel : null;
  const conversationMode = autoMode ? 'auto' : model;
  if (!model || !conversationMode) {
    res.status(400).json({ error: 'Modelo inválido. Escolha um modelo disponível no seletor.' });
    return;
  }
  pruneConversations();
  if (isSimpleListRequest(message)) {
    const output = `Conteúdo de ${root}:\n${await executeTool('listar_arquivos', { pasta: '.' })}`;
    const previous = conversations.get(sessionId);
    const history = previous?.model === conversationMode
      ? previous.contents
      : historyAsContents(requestedHistory);
    const contents = [...history, { role: 'user', parts: [{ text: message }] }, { role: 'model', parts: [{ text: output }] }];
    conversations.set(sessionId, { contents: contents.slice(-80), updatedAt: Date.now(), model: conversationMode });
    res.json({ text: output, tools: ['listar_arquivos'], model, local: true, effort: classifyEffort(message), complexity: classifyEffort(message), mode: conversationMode });
    return;
  }
  const navigationPath = extractWorkspaceNavigation(message);
  if (navigationPath !== null) {
    let output: string;
    let workspace: string | undefined;
    if (!navigationPath.trim()) {
      output = `Qual pasta você quer abrir? A pasta atual é ${root}.`;
      workspace = root;
    } else {
      try {
        workspace = await setWorkspace(navigationPath.trim(), root);
        output = `Pasta de trabalho definida: ${workspace}. Vou usar essa pasta nos próximos pedidos de arquivos.`;
      } catch (error) {
        output = `Não consegui entrar nessa pasta: ${error instanceof Error ? error.message : 'erro desconhecido'}`;
        workspace = root;
      }
    }
    const previous = conversations.get(sessionId);
    const history = previous?.model === conversationMode ? previous.contents : historyAsContents(requestedHistory);
    const contents = [...history, { role: 'user', parts: [{ text: message }] }, { role: 'model', parts: [{ text: output }] }];
    conversations.set(sessionId, { contents: contents.slice(-80), updatedAt: Date.now(), model: conversationMode });
    res.json({ text: output, tools: [], model, local: true, workspace, effort: classifyEffort(message), complexity: classifyEffort(message), mode: conversationMode });
    return;
  }
  if (!process.env.GEMINI_API_KEY) {
    res.status(503).json({ error: 'GEMINI_API_KEY não está configurada no servidor.' });
    return;
  }

  try {
    const ai = new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY });
    const now = Date.now();
    const plainHistory = historyAsContents(requestedHistory);
    const previousState = conversations.get(sessionId);
    const state = previousState && previousState.model === conversationMode
      ? previousState
      : { contents: plainHistory, updatedAt: now, model: conversationMode };
    const contents: Content[] = [...state.contents, { role: 'user', parts: [{ text: message }] }];
    let responseText = '';
    const usedTools: string[] = [];
    for (let turn = 0; turn < 6; turn += 1) {
      const effort = classifyEffort(message);
      const thinkingLevel = effort === 'high' ? ThinkingLevel.HIGH : effort === 'medium' ? ThinkingLevel.MEDIUM : model === 'gemini-3.8-flash' ? ThinkingLevel.LOW : ThinkingLevel.MINIMAL;
      const response = await ai.models.generateContent({
        model,
        contents,
        config: {
          systemInstruction: 'Você é o TuxAssist, assistente em português. Use as ferramentas disponíveis para consultar arquivos dentro da raiz permitida. As ferramentas são somente leitura; nunca afirme ter alterado ou executado algo. [SEGREDO REDIGIDO] significa que somente o valor confidencial foi ocultado intencionalmente: analise o código restante, não invente o valor e nunca peça ao usuário que o revele. Quando uma leitura indicar que há mais conteúdo, solicite a próxima página usando linha_inicio.',
          tools: [{ functionDeclarations: declarations }],
          maxOutputTokens: effort === 'high' ? 8192 : effort === 'medium' ? 4096 : 2048,
          thinkingConfig: { thinkingLevel },
        },
      });
      const candidate = response.candidates?.[0]?.content;
      const calls = response.functionCalls ?? [];
      if (!calls.length) {
        const finishReason = response.candidates?.[0]?.finishReason;
        const blockReason = response.promptFeedback?.blockReason;
        responseText = response.text?.trim() || (blockReason
          ? `O Gemini bloqueou a solicitação (motivo: ${blockReason}). Reformule o pedido ou escolha outro modelo.`
          : finishReason
            ? `O Gemini encerrou a resposta sem texto (motivo: ${finishReason}). Tente novamente ou escolha outro modelo.`
            : 'O Gemini não retornou texto nem uma chamada de ferramenta. Tente novamente ou escolha outro modelo.');
        if (candidate) contents.push(candidate);
        else contents.push({ role: 'model', parts: [{ text: responseText }] });
        break;
      }
      if (turn === 5) {
        responseText = 'A conversa excedeu o limite de chamadas de ferramentas. Tente dividir o pedido.';
        contents.push({ role: 'model', parts: [{ text: responseText }] });
        break;
      }
      if (candidate) contents.push(candidate);
      const functionResponses: Part[] = [];
      for (const call of calls) {
        const name = call.name || '';
        usedTools.push(name);
        functionResponses.push({ functionResponse: { name, response: { result: await executeTool(name, (call.args || {}) as ToolArgs) } } });
      }
      contents.push({ role: 'user', parts: functionResponses });
    }
    while (contents.length > 80) {
      const nextTurn = contents.findIndex((item) => item.role === 'user' && item.parts?.some((part) => Boolean(part.text)));
      if (nextTurn <= 0) break;
      contents.splice(0, nextTurn);
    }
    state.contents = contents;
    state.updatedAt = Date.now();
    state.model = conversationMode;
    conversations.set(sessionId, state);
    res.json({ text: responseText, tools: usedTools, model, effort: classifyEffort(message), complexity: classifyEffort(message), mode: conversationMode });
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Falha ao consultar o Gemini.';
    res.status(502).json({ error: message.slice(0, 500) });
  }
});

app.use(express.static(distDir));
app.get('*', (_req, res) => res.sendFile(path.join(distDir, 'index.html')));

async function carregarWorkspaceSalvo(): Promise<void> {
  if (process.env.CHAT_ROOT?.trim()) return;
  try {
    const saved = JSON.parse(await fs.readFile(workspaceConfigFile, 'utf8')) as { workspace?: unknown };
    if (typeof saved.workspace !== 'string') return;
    const workspace = await fs.realpath(saved.workspace);
    const stat = await fs.stat(workspace);
    if (stat.isDirectory()) root = workspace;
  } catch {
    // First run or stale saved path: keep CHAT_ROOT/current working directory.
  }
}

async function prepararRaiz(): Promise<void> {
  try {
    const real = await fs.realpath(sessionHome);
    const stat = await fs.stat(real);
    if (stat.isDirectory()) root = real;
  } catch {
    // Mantém sessionHome; safePath ainda impedirá acessos fora da raiz.
  }
}

async function iniciar(): Promise<void> {
  await prepararRaiz();
  await carregarWorkspaceSalvo();
  app.listen(port, '127.0.0.1', () => {
    console.log(`TuxAssist API em http://127.0.0.1:${port} (raiz de arquivos: ${root})`);
  });
}

void iniciar();
