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
    'tuxassist_web_config.json', 'tuxassist_project_state.json', 'tuxassist_chaves.enc',
  ].includes(name)) return true;
  if (/^(secret|secrets|credential|credentials)\./.test(name) || /^id_(rsa|dsa|ecdsa|ed25519)$/.test(name)) return true;
  return ['.enc', '.pem', '.key', '.p12', '.pfx', '.jks', '.keystore'].includes(path.extname(name));
}

const secretFields = String.raw`(?:[\w.-]*(?:api[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|refresh[_-]?token|secret[_-]?key|authorization|database[_-]?url|connection[_-]?string|dsn)|[\w.-]+[_\-.](?:token|secret|senha|cookie|bearer)|(?:token|secret|senha|cookie|bearer))`;
const quotedSecretAssignment = new RegExp(
  String.raw`((?:["']?${secretFields}["']?\s*[:=]\s*))(["'])((?:\\.|(?!\2)[\s\S])*?)\2`,
  'gi',
);
const unquotedSecretAssignment = new RegExp(
  String.raw`((?:["']?${secretFields}["']?\s*[:=]\s*))(?:(?:Bearer|Basic)\s+)?(?![$({["'])` +
    String.raw`(?!(?:string|number|boolean|bigint|symbol|object|unknown|any|never|void|null|undefined|true|false)\b)` +
    String.raw`(?!(?:process\.env|import\.meta\.env|os\.environ|os\.getenv|getenv|deno\.env)\b)` +
    String.raw`(?![A-Za-z_$][\w.$]*\s*[(\[])[^\s,;#]{6,}`,
  'gi',
);

function redactSecrets(text: string): string {
  return text
    .replace(/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/g, '[CHAVE PRIVADA REDIGIDA]')
    // Chaves API Gemini (AIza...), OpenAI/Codex (sk-...), Groq (gsk_...), NVIDIA (nvapi-...) e GitHub PAT
    .replace(/\b(?:AIza[0-9A-Za-z_-]{25,}|sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9]{16,}|nvapi-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|mfa\.[\w-]{80,}|[\w-]{24}\.[\w-]{6}\.[\w-]{25,})\b/g, '[SEGREDO REDIGIDO]')
    // Pares chave/valor com valor citado, preservando o formato do código
    .replace(quotedSecretAssignment, (_match, prefix: string, quote: string) => `${prefix}${quote}[SEGREDO REDIGIDO]${quote}`)
    // Pares chave/valor sem aspas, ignorando tipos, chamadas de função e variáveis de ambiente
    .replace(unquotedSecretAssignment, (_match, prefix: string) => `${prefix}[SEGREDO REDIGIDO]`)
    // Tokens no formato Bearer <token>
    .replace(/bearer\s+[^\s,]+/gim, 'bearer [SEGREDO REDIGIDO]')
    // Tokens JWT-like genéricos: xxx.yyy.zzz
    .replace(/\b[\w-]{20,}\.[\w-]{20,}\.[\w-]{20,}\b/g, '[TOKEN REDIGIDO]');
}

const secretInputPattern = /(AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|nvapi-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|mfa\.[\w-]{80,}|[\w-]{24}\.[\w-]{6}\.[\w-]{25,})/;

const app = express();
const port = Number(process.env.PORT || 3001);
const currentDir = path.dirname(fileURLToPath(import.meta.url));
const distDir = path.join(currentDir, 'dist');
const workspaceConfigFile = path.join(currentDir, 'tuxassist_web_config.json');
const sharedProjectStateFile = path.join(currentDir, 'tuxassist_project_state.json');
const historyStoreFile = path.join(currentDir, 'tuxassist_historico.json');
// SESSION_HOME: the directory where TuxAssist was initially started
const sessionHome = path.resolve(process.env.CHAT_ROOT?.trim() || process.cwd());
let root = sessionHome;
let workspaceBoundary = sessionHome;
const maxMessageLength = 12_000;
const maxMessageBytes = 48_000;
const maxHistoryChars = 120_000;
const maxHistoryBytes = 120_000;
const maxConversationItems = 80;
const maxConversationBytes = 1_000_000;
const maxToolOutputChars = 200_000;
type Provider = 'gemini' | 'nvidia';
const conversations = new Map<string, { contents: Content[]; updatedAt: number; model: string; provider: Provider }>();
const geminiModels = [
  { id: 'gemini-3.8-flash', label: 'Gemini 3.8 Flash · equilibrado', provider: 'gemini' as const },
  { id: 'gemini-3.6-flash', label: 'Gemini 3.6 Flash · rápido', provider: 'gemini' as const },
  { id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite · econômico', provider: 'gemini' as const },
  { id: 'gemini-3.1-flash-lite', label: 'Gemini 3.1 Flash-Lite · econômico', provider: 'gemini' as const },
];
const nvidiaModelsUrl = 'https://integrate.api.nvidia.com/v1/models';
const nvidiaApiUrl = 'https://integrate.api.nvidia.com/v1/chat/completions';
const preferredNvidiaModel = 'nvidia/nemotron-3.5-super-vl-120b-a12b';
let nvidiaModelsCache: Array<{ id: string; label: string; provider: 'nvidia' }> = [];
let nvidiaModelsCheckedAt = 0;
const nvidiaModelsTtlMs = 60_000;

type StoredMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  conversa_id: string;
  estado: string;
  turno: number;
  provedor: string;
  modelo: string;
};

type StoredConversation = {
  id: string;
  titulo: string;
  criada_em: string;
  atualizada_em: string;
  provedor: string;
  modelo: string;
  cwd: string;
  mensagens: StoredMessage[];
};

type HistoryStoreData = {
  versao: number;
  conversa_ativa_id: string;
  conversas: StoredConversation[];
};

function makeConversationTitle(text: string): string {
  for (const line of String(text || '').split(/\r?\n/)) {
    const clean = line.trim().replace(/\s+/g, ' ');
    if (clean) return clean.length > 60 ? `${clean.slice(0, 57)}...` : clean;
  }
  return 'Nova conversa';
}

let historyLockQueue: Promise<void> = Promise.resolve();

function withHistoryLock<T>(task: () => Promise<T>): Promise<T> {
  const run = historyLockQueue.then(task, task);
  historyLockQueue = run.then(() => undefined, () => undefined);
  return run;
}

async function readHistoryStore(): Promise<HistoryStoreData> {
  try {
    const raw = JSON.parse(await fs.readFile(historyStoreFile, 'utf8')) as Partial<HistoryStoreData>;
    const conversas = Array.isArray(raw.conversas) ? raw.conversas : [];
    return {
      versao: 1,
      conversa_ativa_id: typeof raw.conversa_ativa_id === 'string' ? raw.conversa_ativa_id : '',
      conversas,
    };
  } catch {
    return { versao: 1, conversa_ativa_id: '', conversas: [] };
  }
}

async function writeHistoryStore(data: HistoryStoreData): Promise<void> {
  const temporaryFile = `${historyStoreFile}.${process.pid}.${randomUUID()}.tmp`;
  try {
    await fs.writeFile(temporaryFile, `${JSON.stringify(data, null, 2)}\n`, { mode: 0o600 });
    await fs.chmod(temporaryFile, 0o600);
    await fs.rename(temporaryFile, historyStoreFile);
  } catch (error) {
    await fs.unlink(temporaryFile).catch(() => undefined);
    throw error;
  }
}

async function persistHistoryTurn(
  sessionId: string,
  userMessage: string,
  assistantMessage: string,
  provider: string,
  model: string,
): Promise<void> {
  return withHistoryLock(async () => {
    const store = await readHistoryStore();
  const now = new Date().toISOString();
  let conv = store.conversas.find((item) => item.id === sessionId);
  if (!conv) {
    conv = {
      id: sessionId,
      titulo: makeConversationTitle(userMessage),
      criada_em: now,
      atualizada_em: now,
      provedor: provider,
      modelo: model,
      cwd: root,
      mensagens: [],
    };
    store.conversas.push(conv);
  }
  const turno = Math.floor(conv.mensagens.length / 2) + 1;
  conv.mensagens.push(
    {
      id: randomUUID(),
      role: 'user',
      content: userMessage,
      timestamp: now,
      conversa_id: conv.id,
      estado: 'enviada',
      turno,
      provedor: provider,
      modelo: model,
    },
    {
      id: randomUUID(),
      role: 'assistant',
      content: assistantMessage,
      timestamp: new Date().toISOString(),
      conversa_id: conv.id,
      estado: 'concluida',
      turno,
      provedor: provider,
      modelo: model,
    },
  );
  if (!conv.titulo || conv.titulo === 'Nova conversa') {
    conv.titulo = makeConversationTitle(userMessage);
  }
  conv.atualizada_em = now;
  conv.provedor = provider;
  conv.modelo = model;
  store.conversa_ativa_id = conv.id;
  await writeHistoryStore(store);
  });
}

async function writeSharedProjectState(cwd: string, project: string, allowedRoots: string[]): Promise<void> {
  const state = {
    cwd,
    projeto: project,
    raizes_autorizadas: [...new Set(allowedRoots)],
  };
  const temporaryFile = `${sharedProjectStateFile}.${process.pid}.${randomUUID()}.tmp`;
  try {
    await fs.writeFile(temporaryFile, `${JSON.stringify(state, null, 2)}\n`, { mode: 0o600 });
    await fs.chmod(temporaryFile, 0o600);
    await fs.rename(temporaryFile, sharedProjectStateFile);
  } catch (error) {
    await fs.unlink(temporaryFile).catch(() => undefined);
    throw error;
  }
}

async function carregarProjetoCompartilhado(): Promise<void> {
  if (process.env.CHAT_ROOT?.trim()) return;
  try {
    const saved = JSON.parse(await fs.readFile(sharedProjectStateFile, 'utf8')) as {
      cwd?: unknown; projeto?: unknown; raizes_autorizadas?: unknown;
    };
    if (typeof saved.cwd !== 'string' || !Array.isArray(saved.raizes_autorizadas)) return;
    const cwd = await fs.realpath(saved.cwd);
    const roots: string[] = [];
    for (const candidate of saved.raizes_autorizadas) {
      if (typeof candidate !== 'string') continue;
      try { roots.push(await fs.realpath(candidate)); } catch { /* raiz removida */ }
    }
    if (!roots.some((rootPath) => cwd === rootPath || cwd.startsWith(`${rootPath}${path.sep}`))) return;
    const stat = await fs.stat(cwd);
    if (!stat.isDirectory()) return;
    let project = cwd;
    if (typeof saved.projeto === 'string') {
      try {
        const candidato = await fs.realpath(saved.projeto);
        const projetoStat = await fs.stat(candidato);
        if (projetoStat.isDirectory() && (cwd === candidato || cwd.startsWith(`${candidato}${path.sep}`))) project = candidato;
      } catch { /* mantém CWD como raiz do projeto */ }
    }
    root = cwd;
    workspaceBoundary = project;
  } catch {
    // Primeiro uso ou estado compartilhado inválido: mantém o workspace selecionado localmente.
  }
}
function normalizeNvidiaKey(value: string | undefined): string {
  return (value || '').replace(/^[ \t\r\n\v\f]+|[ \t\r\n\v\f]+$/g, '');
}
type NvidiaModelPayload = { data?: Array<{ id?: unknown; deprecated?: unknown; status?: unknown }> };
async function discoverNvidiaModels(force = false) {
  const key = normalizeNvidiaKey(process.env.NVIDIA_API_KEY);
  if (!key) return [];
  if (!force && Date.now() - nvidiaModelsCheckedAt < nvidiaModelsTtlMs) return nvidiaModelsCache;
  let listed: globalThis.Response;
  try {
    listed = await fetch(nvidiaModelsUrl, {
      headers: { Authorization: `Bearer ${key}`, Accept: 'application/json' },
      signal: AbortSignal.timeout(30_000),
    });
  } catch (error) {
    if (error instanceof Error && (error.name === 'TimeoutError' || error.name === 'AbortError')) {
      throw new Error('Tempo limite excedido ao conectar à API NVIDIA. Verifique a conexão e tente novamente.');
    }
    throw new Error(`Falha de conexão com a API NVIDIA: ${error instanceof Error ? error.message : 'erro de rede'}.`);
  }
  if (!listed.ok) {
    if (listed.status === 401 || listed.status === 403) {
      throw new Error(`Falha de autenticação ou autorização na NVIDIA (HTTP ${listed.status}). Verifique NVIDIA_API_KEY.`);
    }
    if (listed.status === 429) {
      throw new Error('Limite de requisições da NVIDIA excedido (HTTP 429). Aguarde alguns segundos e tente novamente.');
    }
    if (listed.status >= 500) {
      throw new Error(`Serviço da NVIDIA temporariamente indisponível (HTTP ${listed.status}). Tente novamente mais tarde.`);
    }
    throw new Error(`Falha ao consultar modelos NVIDIA (HTTP ${listed.status}).`);
  }
  let payload: NvidiaModelPayload;
  try {
    payload = await listed.json() as NvidiaModelPayload;
  } catch {
    throw new Error('Resposta inválida da API NVIDIA: JSON inválido.');
  }
  if (!Array.isArray(payload.data)) throw new Error('Resposta NVIDIA sem lista de modelos válida.');
  const candidates = payload.data.filter((item) => {
    const id = typeof item.id === 'string' ? item.id.trim() : '';
    if (!id || id.length > 256 || /\s/.test(id) || item.deprecated === true
        || ['deprecated', 'disabled', 'unavailable'].includes(String(item.status || '').toLowerCase())) return false;
    return true;
  });
  const found: Array<{ id: string; label: string; provider: 'nvidia' }> = [];
  let cursor = 0;
  const worker = async () => {
    while (cursor < candidates.length) {
      const item = candidates[cursor++];
      const id = String(item.id).trim();
      try {
        const probe = await fetch(nvidiaApiUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${key}` },
          body: JSON.stringify({ model: id, messages: [{ role: 'user', content: 'Reply OK.' }], max_tokens: 1, stream: false, tools: [{ type: 'function', function: { name: 'tuxassist_probe', description: 'Probe tool support.', parameters: { type: 'object', properties: {} } } }], tool_choice: 'none' }),
          signal: AbortSignal.timeout(30_000),
        });
        if (probe.ok && !found.some((entry) => entry.id === id)) found.push({ id, label: id, provider: 'nvidia' });
      } catch { /* A model that cannot be probed is not advertised as usable. */ }
    }
  };
  await Promise.all(Array.from({ length: Math.min(6, candidates.length) }, () => worker()));
  nvidiaModelsCache = found;
  nvidiaModelsCheckedAt = Date.now();
  return found;
}
function bestNvidiaModel(models = nvidiaModelsCache) {
  if (models.some(({ id }) => id === preferredNvidiaModel)) return preferredNvidiaModel;
  return [...models].sort((a, b) => Number(/70b|120b/i.test(b.id)) - Number(/70b|120b/i.test(a.id)))[0]?.id || '';
}
const availableModels = [...geminiModels];
const defaultModel = 'gemini-3.5-flash-lite';
type Effort = 'low' | 'medium' | 'high';

function classifyEffort(message: string): Effort {
  const normalized = message.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const highSignals = /\b(codigo|code|program|implemente|implementar|bug|erro|debug|corrija|corrigir|auditoria|seguranca|arquitetura|migracao|refator|analise completa|analise todo|otimiz|race condition|vazamento|deploy|build|typecheck|lint)\b/;
  if (highSignals.test(normalized) || message.length > 1800 || (message.match(/\n/g)?.length ?? 0) >= 12 || /```/.test(message)) return 'high';
  if (message.length > 350 || /\b(explique|explique|compare|resuma|resumir|analise|como funciona|por que|planeje|passo a passo|diferenca|diferenca entre)\b/.test(normalized)) return 'medium';
  return 'low';
}

function modelForEffort(effort: Effort, provider: Provider = 'gemini'): string {
  if (provider === 'nvidia') {
    return bestNvidiaModel();
  }
  if (effort === 'high') return 'gemini-3.8-flash';
  if (effort === 'medium') return 'gemini-3.6-flash';
  return 'gemini-3.5-flash-lite';
}

const openAiToolDeclarations = [
  {
    type: 'function',
    function: {
      name: 'listar_arquivos',
      description: 'Lista arquivos e pastas dentro da raiz permitida.',
      parameters: { type: 'object', properties: { pasta: { type: 'string', description: 'Caminho relativo à raiz permitida.' } } },
    },
  },
  {
    type: 'function',
    function: {
      name: 'ler_arquivo',
      description: 'Lê arquivos de texto, inclusive sem extensão, com segredos redigidos e paginação por linhas.',
      parameters: {
        type: 'object',
        properties: {
          arquivo: { type: 'string', description: 'Caminho relativo à raiz permitida.' },
          linha_inicio: { type: 'number', description: 'Primeira linha da página (padrão 1).' },
          limite_linhas: { type: 'number', description: 'Linhas por página, máximo 300 (padrão 200).' },
        },
        required: ['arquivo'],
      },
    },
  },
  {
    type: 'function',
    function: {
      name: 'procurar_arquivos',
      description: 'Busca nomes de arquivos e pastas dentro da raiz permitida.',
      parameters: {
        type: 'object',
        properties: { nome_ou_padrao: { type: 'string' }, pasta: { type: 'string' } },
        required: ['nome_ou_padrao'],
      },
    },
  },
];

const systemInstructionText = 'Você é o TuxAssist, assistente em português. Use as ferramentas disponíveis para consultar arquivos dentro da raiz permitida. As ferramentas são somente leitura; nunca afirme ter alterado ou executado algo. [SEGREDO REDIGIDO] significa que somente o valor confidencial foi ocultado intencionalmente: analise o código restante, não invente o valor e nunca peça ao usuário que o revele. Quando uma leitura indicar que há mais conteúdo, solicite a próxima página usando linha_inicio.';
const conversationalInstructionText = 'Você é o TuxAssist, assistente em português. Responda naturalmente à conversa, ao raciocínio ou à pergunta do usuário sem explorar pastas ou listar arquivos desnecessariamente.';

function webMessageNeedsFileTools(message: string): boolean {
  const normalized = message.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  if (/(?:^|\s)(?:~\/|\.{1,2}\/|\/[\w.-]+)/.test(message)) return true;
  if (/\b[\w.-]+\.(?:py|ts|tsx|js|jsx|json|md|txt|css|html|sh|yml|yaml|toml)\b/i.test(message)) return true;
  const hasVerb = /\b(?:analis\w*|leia|ler|liste|listar|explor\w*|procur\w*|busqu\w*|buscar|verifiqu\w*|verificar|revis\w*|inspec\w*)\b/.test(normalized);
  const hasTarget = /\b(?:arquivo|arquivos|pasta|pastas|diretorio|diretorios|projeto|projetos|repositorio|codigo|package\.json|requirements\.txt|tsconfig\.json)\b/.test(normalized);
  return hasVerb && hasTarget;
}
app.disable('x-powered-by');
// Evita DNS rebinding: o servidor é local e só aceita Host loopback.
app.use((req: Request, res: Response, next) => {
  const host = String(req.headers.host || '').toLowerCase();
  if (!/^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?$/.test(host)) {
    res.status(403).json({ error: 'Host não permitido.' });
    return;
  }
  next();
});
function isLoopbackOrigin(value: string): boolean {
  try {
    const parsed = new URL(value);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
    return parsed.hostname.toLowerCase() === '127.0.0.1'
      || parsed.hostname.toLowerCase() === 'localhost'
      || parsed.hostname === '[::1]'
      || parsed.hostname === '::1';
  } catch {
    return false;
  }
}
// Proteção contra CSRF/DNS rebinding em chamadas do navegador para /api/*.
app.use('/api', (req: Request, res: Response, next) => {
  const origin = req.headers.origin;
  const referer = req.headers.referer;
  if (origin && !isLoopbackOrigin(origin)) {
    res.status(403).json({ error: 'Origem não permitida.' });
    return;
  }
  if (!origin && referer && !isLoopbackOrigin(referer)) {
    res.status(403).json({ error: 'Referer não permitido.' });
    return;
  }
  const fetchSite = req.headers['sec-fetch-site'];
  if (typeof fetchSite === 'string' && fetchSite && !['same-origin', 'same-site', 'none'].includes(fetchSite)) {
    res.status(403).json({ error: 'Requisição entre sites bloqueada.' });
    return;
  }
  next();
});
// O histórico do cliente pode ser grande; o servidor limita o total aceito em caracteres e bytes.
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
  const trimmed = message.trim();
  if (/[\r\n;]/.test(trimmed)) return null;
  const match = trimmed.match(
    /^(?:por favor\s+)?(?:entrar|entra|entre|acessar|acesse|acessa|abrir|abra|abre|ir|vá|vai)\s+(?:(?:nessa|na|em|para a|para|à)\s+)?(?:pasta|diretório|diretorio)(?:\s+de trabalho)?(?:\s+(?:aí|ai))?(?:\s+(?:pra mim|para mim))?[\s:,.!?-]*(.*)$/i,
  );
  if (!match) return null;
  const target = match[1].trim().replace(/[!?;,]+$/, '');
  if (/\s+e\s+(?:leia|ler|analise|analisar|liste|listar|procure|procurar|mostre|mostrar|explique|explicar|verifique|verificar|resuma|resumir)\b/i.test(target)) {
    return null;
  }
  return target;
}

function contentBytes(content: Content): number {
  return Buffer.byteLength(JSON.stringify(content), 'utf8');
}

function trimConversationContents(contents: Content[]): Content[] {
  const trimmed = contents.slice(-maxConversationItems);
  let total = trimmed.reduce((sum, item) => sum + contentBytes(item), 0);
  while (trimmed.length > 1 && total > maxConversationBytes) {
    const nextTurn = trimmed.findIndex((item, index) => index > 0
      && item.role === 'user'
      && item.parts?.some((part) => Boolean(part.text)));
    const removeCount = nextTurn > 0 ? nextTurn : 1;
    const removed = trimmed.splice(0, removeCount);
    total -= removed.reduce((sum, item) => sum + contentBytes(item), 0);
  }
  return trimmed;
}

function historyAsContents(value: unknown): Content[] {
  if (!Array.isArray(value)) return [];
  const result: Content[] = [];
  let usedChars = 0;
  let usedBytes = 0;
  // Keep the most recent messages that fit in the context budget, in original order.
  for (const item of value.slice(-30).reverse()) {
    if (!item || typeof item !== 'object') continue;
    const entry = item as { role?: unknown; text?: unknown };
    if ((entry.role !== 'user' && entry.role !== 'model') || typeof entry.text !== 'string') continue;
    const text = redactSecrets(entry.text.slice(0, maxMessageLength));
    const bytes = Buffer.byteLength(text, 'utf8');
    if (usedChars + text.length > maxHistoryChars || usedBytes + bytes > maxHistoryBytes) break;
    result.unshift({ role: entry.role, parts: [{ text }] });
    usedChars += text.length;
    usedBytes += bytes;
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

async function setWorkspace(requestedPath: string, allowedBase?: string, persist = true): Promise<string> {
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
  if (persist) {
    const temporaryFile = `${workspaceConfigFile}.${process.pid}.${randomUUID()}.tmp`;
    try {
      await fs.writeFile(temporaryFile, `${JSON.stringify({ workspace }, null, 2)}\n`, { mode: 0o600 });
      await fs.chmod(temporaryFile, 0o600);
      await fs.rename(temporaryFile, workspaceConfigFile);
    } catch (error) {
      await fs.unlink(temporaryFile).catch(() => undefined);
      throw error;
    }
    workspaceBoundary = workspace;
  }
  root = workspace;
  let allowedRoots = [workspace];
  let project = workspace;
  if (!persist) {
    try {
      const previous = JSON.parse(await fs.readFile(sharedProjectStateFile, 'utf8')) as {
        projeto?: unknown; raizes_autorizadas?: unknown;
      };
      if (Array.isArray(previous.raizes_autorizadas)) {
        allowedRoots = previous.raizes_autorizadas.filter((item): item is string => typeof item === 'string');
        if (!allowedRoots.some((candidate) => workspace === candidate || workspace.startsWith(`${candidate}${path.sep}`))) {
          allowedRoots.push(workspace);
        }
      }
      if (typeof previous.projeto === 'string') project = previous.projeto;
    } catch { /* primeira seleção */ }
  }
  await writeSharedProjectState(workspace, project, allowedRoots);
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
      const stream = createReadStream(file, { encoding: 'utf8' });
      const leitor = createInterface({ input: stream, crlfDelay: Infinity });
      try {
        for await (const linha of leitor) {
          numero += 1;
          if (numero < linhaInicio) continue;
          if (linhas.length >= limiteLinhas) { temMais = true; break; }
          const segura = linha.length > 4000 ? `${linha.slice(0, 4000)} [linha longa truncada]` : linha;
          linhas.push(`${String(numero).padStart(6)}: ${segura}`);
        }
      } finally {
        leitor.close();
        stream.destroy();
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

app.get('/api/health', async (_req: Request, res: Response) => {
  let nvidiaModels: Array<{ id: string; label: string; provider: 'nvidia' }> = [];
  let nvidiaDiscoveryError = '';
  if (process.env.NVIDIA_API_KEY) { try { nvidiaModels = await discoverNvidiaModels(); } catch (error) { nvidiaDiscoveryError = error instanceof Error ? error.message : 'Falha na descoberta NVIDIA.'; } }
  res.json({
    ok: true,
    configured: Boolean(process.env.GEMINI_API_KEY || process.env.NVIDIA_API_KEY),
    providers: {
      gemini: { configured: Boolean(process.env.GEMINI_API_KEY), label: 'Gemini (Google)' },
      nvidia: { configured: Boolean(process.env.NVIDIA_API_KEY), label: 'NVIDIA (API Key)' },
    },
    defaultProvider: 'gemini',
    tools: declarations.map(({ name }) => name),
    models: [...availableModels, ...nvidiaModels],
    nvidiaDiscoveryError,
    defaultModel,
    defaultMode: 'auto',
    workspace: root,
  });
});

app.post('/api/models/refresh', async (_req: Request, res: Response) => {
  try {
    const nvidiaModels = await discoverNvidiaModels(true);
    res.json({ models: [...geminiModels, ...nvidiaModels], selected: bestNvidiaModel(nvidiaModels) });
  } catch (error) {
    res.status(502).json({ error: error instanceof Error ? error.message : 'Falha ao atualizar modelos NVIDIA.' });
  }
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
  const { message, sessionId, model: requestedModel, history: requestedHistory, provider: requestedProvider } = req.body as {
    message?: unknown; sessionId?: unknown; model?: unknown; history?: unknown; provider?: unknown;
  };
  if (typeof sessionId !== 'string' || !/^[0-9a-f-]{36}$/i.test(sessionId)) {
    res.status(400).json({ error: 'Identificador de conversa inválido.' });
    return;
  }
  if (typeof message !== 'string' || message.trim().length === 0 || message.length > maxMessageLength
      || Buffer.byteLength(message, 'utf8') > maxMessageBytes) {
    res.status(400).json({ error: `A mensagem deve ter entre 1 e ${maxMessageLength} caracteres (limite de ${maxMessageBytes} bytes).` });
    return;
  }
  if (secretInputPattern.test(message)) {
    res.status(400).json({ error: 'A mensagem parece conter uma chave de API. Remova o segredo antes de enviar.' });
    return;
  }
  await carregarProjetoCompartilhado();
  const matchedModel = typeof requestedModel === 'string'
    ? [...availableModels, ...nvidiaModelsCache].find(({ id }) => id === requestedModel)
    : undefined;
  const provider: Provider = requestedProvider === 'nvidia' || matchedModel?.provider === 'nvidia'
    ? 'nvidia'
    : requestedProvider === undefined || requestedProvider === 'gemini'
      ? 'gemini'
      : 'gemini';
  if (requestedProvider !== undefined && requestedProvider !== 'gemini' && requestedProvider !== 'nvidia') {
    res.status(400).json({ error: 'Provedor inválido. Escolha Gemini ou NVIDIA.' });
    return;
  }
  const webNeedsTools = webMessageNeedsFileTools(message);
  const activeSystemInstruction = webNeedsTools ? systemInstructionText : conversationalInstructionText;
  if (provider === 'nvidia') {
    try { await discoverNvidiaModels(); } catch (error) {
      res.status(503).json({ error: error instanceof Error ? error.message : 'Falha na descoberta de modelos NVIDIA.' }); return;
    }
  }
  const autoMode = requestedModel === undefined || requestedModel === 'auto';
  let model = autoMode
    ? (provider === 'nvidia' ? bestNvidiaModel() : modelForEffort(classifyEffort(message), provider))
    : matchedModel && matchedModel.provider === provider
      ? (provider === 'nvidia' ? nvidiaModelsCache.find(({ id }) => id === matchedModel.id)?.id || null : matchedModel.id)
      : null;
  let conversationMode = autoMode ? 'auto' : model;
  if (!model || !conversationMode) {
    res.status(400).json({ error: 'Modelo inválido para o provedor selecionado.' });
    return;
  }
  pruneConversations();
  if (isSimpleListRequest(message)) {
    const output = `Conteúdo de ${root}:\n${await executeTool('listar_arquivos', { pasta: '.' })}`;
    const previous = conversations.get(sessionId);
    const history = previous?.model === conversationMode && previous?.provider === provider
      ? previous.contents
      : historyAsContents(requestedHistory);
    const contents = trimConversationContents([...history, { role: 'user', parts: [{ text: message }] }, { role: 'model', parts: [{ text: output }] }]);
    conversations.set(sessionId, { contents, updatedAt: Date.now(), model: conversationMode, provider });
    await persistHistoryTurn(sessionId, message, output, provider, model).catch(() => undefined);
    res.json({ text: output, tools: ['listar_arquivos'], model, provider, effort: classifyEffort(message), complexity: classifyEffort(message), mode: conversationMode });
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
        workspace = await setWorkspace(navigationPath.trim(), workspaceBoundary, false);
        output = `Pasta de trabalho definida: ${workspace}. Vou usar essa pasta nos próximos pedidos de arquivos.`;
      } catch (error) {
        output = `Não consegui entrar nessa pasta: ${error instanceof Error ? error.message : 'erro desconhecido'}`;
        workspace = root;
      }
    }
    const previous = conversations.get(sessionId);
    const history = previous?.model === conversationMode && previous?.provider === provider ? previous.contents : historyAsContents(requestedHistory);
    const contents = trimConversationContents([...history, { role: 'user', parts: [{ text: message }] }, { role: 'model', parts: [{ text: output }] }]);
    conversations.set(sessionId, { contents, updatedAt: Date.now(), model: conversationMode, provider });
    await persistHistoryTurn(sessionId, message, output, provider, model).catch(() => undefined);
    res.json({ text: output, tools: [], model, provider, local: true, workspace, effort: classifyEffort(message), complexity: classifyEffort(message), mode: conversationMode });
    return;
  }
  if (provider === 'nvidia') {
    const nvidiaKey = normalizeNvidiaKey(process.env.NVIDIA_API_KEY);
    if (!nvidiaKey) {
      res.status(503).json({ error: 'NVIDIA_API_KEY não está configurada no servidor.' });
      return;
    }
    try {
      const now = Date.now();
      const plainHistory = historyAsContents(requestedHistory);
      const previousState = conversations.get(sessionId);
      const state = previousState && previousState.model === conversationMode && previousState.provider === provider
        ? previousState
        : { contents: plainHistory, updatedAt: now, model: conversationMode, provider };
      const contents: Content[] = [...state.contents, { role: 'user', parts: [{ text: message }] }];
      const nvidiaMessages: Array<Record<string, unknown>> = [
        { role: 'system', content: activeSystemInstruction },
        ...contents.map((item) => ({
          role: item.role === 'model' ? 'assistant' : 'user',
          content: (item.parts || []).map((p) => p.text || '').join('\n'),
        })),
      ];
      let responseText = '';
      const usedTools: string[] = [];
      const effort = classifyEffort(message);
      let refreshedFallbackUsed = false;
      for (let turn = 0; turn < 6; turn += 1) {
        let apiRes: globalThis.Response;
        let apiDetail = '';
        for (let modelAttempt = 0; modelAttempt < 2; modelAttempt += 1) {
          apiRes = await fetch(nvidiaApiUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${nvidiaKey}`,
          },
          body: JSON.stringify({
            model,
            messages: nvidiaMessages,
            ...(webNeedsTools ? { tools: openAiToolDeclarations, tool_choice: 'auto' } : {}),
            max_tokens: effort === 'high' ? 8192 : effort === 'medium' ? 4096 : 2048,
            stream: false,
          }),
            signal: AbortSignal.timeout(120_000),
          });
          if (apiRes.ok) break;
          const detail = redactSecrets(await apiRes.text().catch(() => ''));
          apiDetail = detail;
          if ((apiRes.status === 404 || apiRes.status === 410 || /deprecated|end.of.life|no longer available|model.*unavailable/i.test(detail)) && !refreshedFallbackUsed) {
            refreshedFallbackUsed = true;
            const refreshed = await discoverNvidiaModels(true).catch(() => []);
            const replacement = refreshed.find((item) => item.id !== model)?.id;
            if (replacement) {
              model = replacement;
              if (conversationMode !== 'auto') conversationMode = replacement;
              nvidiaMessages[0] = { role: 'system', content: activeSystemInstruction };
              continue;
            }
          }
          break;
        }
        if (!apiRes!.ok) {
          const detail = apiDetail;
          if (apiRes!.status === 401 || apiRes!.status === 403) {
            res.status(502).json({ error: `Falha de autenticação ou autorização na NVIDIA (HTTP ${apiRes!.status}). Verifique NVIDIA_API_KEY.` });
            return;
          }
          if (apiRes!.status === 429) {
            res.status(429).json({ error: 'Limite de requisições da NVIDIA atingido (HTTP 429). Aguarde alguns segundos e tente novamente.' });
            return;
          }
          if (apiRes!.status >= 500) {
            res.status(502).json({ error: `Serviço da NVIDIA temporariamente indisponível (HTTP ${apiRes!.status}). Tente novamente mais tarde.` });
            return;
          }
          res.status(502).json({ error: `Erro da NVIDIA (HTTP ${apiRes!.status}): ${detail.slice(0, 300)}` });
          return;
        }
        const payload = (await apiRes!.json()) as {
          choices?: Array<{ message?: { content?: string | null; tool_calls?: Array<{ id?: string; function?: { name?: string; arguments?: string } }> } }>;
        };
        const msg = payload.choices?.[0]?.message;
        const calls = msg?.tool_calls || [];
        if (!calls.length) {
          responseText = msg?.content?.trim() || 'A NVIDIA não retornou texto nem uma chamada de ferramenta. Tente novamente ou escolha outro modelo.';
          contents.push({ role: 'model', parts: [{ text: responseText }] });
          break;
        }
        if (turn === 5) {
          responseText = 'A conversa excedeu o limite de chamadas de ferramentas. Tente dividir o pedido.';
          contents.push({ role: 'model', parts: [{ text: responseText }] });
          break;
        }
        nvidiaMessages.push({ role: 'assistant', content: msg?.content || null, tool_calls: calls });
        for (const call of calls) {
          const name = call.function?.name || '';
          usedTools.push(name);
          let parsedArgs: ToolArgs = {};
          try {
            parsedArgs = call.function?.arguments ? (JSON.parse(call.function.arguments) as ToolArgs) : {};
          } catch {
            parsedArgs = {};
          }
          const result = await executeTool(name, parsedArgs);
          nvidiaMessages.push({ role: 'tool', tool_call_id: call.id || randomUUID(), name, content: result });
        }
      }
      state.contents = trimConversationContents(contents);
      state.updatedAt = Date.now();
      state.model = conversationMode;
      state.provider = provider;
      conversations.set(sessionId, state);
      await persistHistoryTurn(sessionId, message, responseText, provider, model).catch(() => undefined);
      res.json({ text: responseText, tools: usedTools, model, provider, effort, complexity: effort, mode: conversationMode });
    } catch (error) {
      const msg = error instanceof Error ? redactSecrets(error.message) : 'Falha ao consultar a NVIDIA.';
      res.status(502).json({ error: msg.slice(0, 500) });
    }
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
    const state = previousState && previousState.model === conversationMode && previousState.provider === provider
      ? previousState
      : { contents: plainHistory, updatedAt: now, model: conversationMode, provider };
    const contents: Content[] = [...state.contents, { role: 'user', parts: [{ text: message }] }];
    let responseText = '';
    const usedTools: string[] = [];
    for (let turn = 0; turn < 6; turn += 1) {
      const effort = classifyEffort(message);
      const thinkingLevel = effort === 'high'
        ? ThinkingLevel.HIGH
        : effort === 'medium'
          ? ThinkingLevel.MEDIUM
          : model.endsWith('-lite')
            ? ThinkingLevel.MINIMAL
            : ThinkingLevel.LOW;
      const response = await ai.models.generateContent({
        model,
        contents,
        config: {
          systemInstruction: activeSystemInstruction,
          ...(webNeedsTools ? { tools: [{ functionDeclarations: declarations }] } : {}),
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
      const trimmed = trimConversationContents(contents);
      if (trimmed.length !== contents.length) {
        contents.length = 0;
        contents.push(...trimmed);
      }
    }
    state.contents = trimConversationContents(contents);
    state.updatedAt = Date.now();
    state.model = conversationMode;
    state.provider = provider;
    conversations.set(sessionId, state);
    await persistHistoryTurn(sessionId, message, responseText, provider, model).catch(() => undefined);
    res.json({ text: responseText, tools: usedTools, model, provider, effort: classifyEffort(message), complexity: classifyEffort(message), mode: conversationMode });
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Falha ao consultar o Gemini.';
    res.status(502).json({ error: message.slice(0, 500) });
  }
});

app.get('/api/history', async (_req: Request, res: Response) => {
  const store = await readHistoryStore();
  const items = store.conversas
    .filter((c) => Array.isArray(c.mensagens) && c.mensagens.length > 0)
    .map((c) => ({
      id: c.id,
      titulo: c.titulo || 'Nova conversa',
      criada_em: c.criada_em,
      atualizada_em: c.atualizada_em,
      provedor: c.provedor,
      modelo: c.modelo,
      total_mensagens: c.mensagens.length,
      ativa: c.id === store.conversa_ativa_id,
    }))
    .sort((a, b) => String(b.atualizada_em || '').localeCompare(String(a.atualizada_em || '')));
  res.json({ conversations: items, activeId: store.conversa_ativa_id });
});

app.get('/api/history/:id', async (req: Request, res: Response) => {
  const id = String(req.params.id || '');
  const store = await readHistoryStore();
  const conv = store.conversas.find((c) => c.id === id);
  if (!conv) {
    res.status(404).json({ error: 'Conversa não encontrada.' });
    return;
  }
  res.json({ conversation: conv });
});

app.post('/api/history/:id/open', async (req: Request, res: Response) => {
  const id = String(req.params.id || '');
  const conv = await withHistoryLock(async () => {
    const store = await readHistoryStore();
    const found = store.conversas.find((c) => c.id === id);
    if (!found) return null;
    store.conversa_ativa_id = found.id;
    await writeHistoryStore(store);
    return found;
  });
  if (!conv) {
    res.status(404).json({ error: 'Conversa não encontrada.' });
    return;
  }
  res.json({ conversation: conv });
});

app.delete('/api/history/:id', async (req: Request, res: Response) => {
  const id = String(req.params.id || '');
  const removed = await withHistoryLock(async () => {
    const store = await readHistoryStore();
    const before = store.conversas.length;
    store.conversas = store.conversas.filter((c) => c.id !== id);
    if (store.conversas.length === before) return false;
    if (store.conversa_ativa_id === id) store.conversa_ativa_id = '';
    conversations.delete(id);
    await writeHistoryStore(store);
    return true;
  });
  if (!removed) {
    res.status(404).json({ error: 'Conversa não encontrada.' });
    return;
  }
  res.json({ ok: true });
});

app.delete('/api/history', async (_req: Request, res: Response) => {
  await withHistoryLock(async () => {
    conversations.clear();
    await writeHistoryStore({ versao: 1, conversa_ativa_id: '', conversas: [] });
  });
  res.json({ ok: true });
});

app.use('/api', (_req: Request, res: Response) => {
  res.status(404).json({ error: 'Rota da API não encontrada.' });
});
app.use(express.static(distDir));
app.get('*', async (_req: Request, res: Response) => {
  const indexFile = path.join(distDir, 'index.html');
  try {
    await fs.access(indexFile, fsConstants.R_OK);
    res.sendFile(indexFile);
  } catch {
    res.status(503).type('text/plain; charset=utf-8').send('Interface web não compilada. Execute `npm run build` ou acesse o servidor Vite em desenvolvimento.');
  }
});

async function carregarWorkspaceSalvo(): Promise<void> {
  if (process.env.CHAT_ROOT?.trim()) return;
  try {
    const saved = JSON.parse(await fs.readFile(workspaceConfigFile, 'utf8')) as { workspace?: unknown };
    if (typeof saved.workspace !== 'string') return;
    const workspace = await fs.realpath(saved.workspace);
    const stat = await fs.stat(workspace);
    if (stat.isDirectory()) {
      root = workspace;
      workspaceBoundary = workspace;
    }
  } catch {
    // First run or stale saved path: keep CHAT_ROOT/current working directory.
  }
}

async function prepararRaiz(): Promise<void> {
  try {
    const real = await fs.realpath(sessionHome);
    const stat = await fs.stat(real);
    if (stat.isDirectory()) {
      root = real;
      workspaceBoundary = real;
    }
  } catch {
    // Mantém sessionHome; safePath ainda impedirá acessos fora da raiz.
  }
}

async function iniciar(): Promise<void> {
  await prepararRaiz();
  await carregarWorkspaceSalvo();
  await carregarProjetoCompartilhado();
  app.listen(port, '127.0.0.1', () => {
    console.log(`TuxAssist API em http://127.0.0.1:${port} (raiz de arquivos: ${root})`);
  });
}

void iniciar();
