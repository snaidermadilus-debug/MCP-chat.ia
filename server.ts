import 'dotenv/config';
import express, { type Request, type Response } from 'express';
import { GoogleGenAI, Type, type Content, type FunctionDeclaration, type Part } from '@google/genai';
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

type ToolArgs = Record<string, unknown>;

const app = express();
const port = Number(process.env.PORT || 3001);
const root = path.resolve(process.env.CHAT_ROOT?.trim() || process.cwd());
const maxMessageLength = 12_000;
const conversations = new Map<string, { contents: Content[]; updatedAt: number }>();
app.disable('x-powered-by');
app.use(express.json({ limit: '256kb' }));

const declarations: FunctionDeclaration[] = [
  { name: 'listar_arquivos', description: 'Lista arquivos e pastas dentro da raiz permitida.', parameters: { type: Type.OBJECT, properties: { pasta: { type: Type.STRING, description: 'Caminho relativo à raiz permitida.' } } } },
  { name: 'ler_arquivo', description: 'Lê um arquivo de texto de até 500 KB dentro da raiz permitida.', parameters: { type: Type.OBJECT, properties: { arquivo: { type: Type.STRING, description: 'Caminho relativo à raiz permitida.' } }, required: ['arquivo'] } },
  { name: 'procurar_arquivos', description: 'Busca nomes de arquivos e pastas dentro da raiz permitida.', parameters: { type: Type.OBJECT, properties: { nome_ou_padrao: { type: Type.STRING }, pasta: { type: Type.STRING } }, required: ['nome_ou_padrao'] } },
];

function getString(args: ToolArgs, key: string, fallback = ''): string {
  const value = args[key];
  return typeof value === 'string' ? value : fallback;
}

async function safePath(input: string): Promise<string> {
  if (!input || path.isAbsolute(input)) throw new Error('Informe um caminho relativo à raiz permitida.');
  const target = path.resolve(root, input);
  if (target !== root && !target.startsWith(`${root}${path.sep}`)) throw new Error('Caminho fora da raiz permitida.');
  const real = await fs.realpath(target);
  if (real !== root && !real.startsWith(`${root}${path.sep}`)) throw new Error('O caminho aponta para fora da raiz permitida.');
  return real;
}

async function executeTool(name: string, args: ToolArgs): Promise<string> {
  try {
    if (name === 'ler_arquivo') {
      const file = await safePath(getString(args, 'arquivo'));
      const stat = await fs.stat(file);
      if (!stat.isFile()) return 'O caminho informado não é um arquivo.';
      if (stat.size > 500 * 1024) return 'Arquivo maior que o limite de leitura de 500 KB.';
      return (await fs.readFile(file, 'utf8')) || '(arquivo vazio)';
    }

    if (name === 'listar_arquivos') {
      const dir = await safePath(getString(args, 'pasta', '.'));
      const entries = await fs.readdir(dir, { withFileTypes: true });
      return entries.filter((entry) => !entry.name.startsWith('.'))
        .slice(0, 200)
        .map((entry) => `${entry.isDirectory() ? '[DIR]' : '[ARQ]'} ${entry.name}`)
        .join('\n') || '(pasta vazia)';
    }

    if (name === 'procurar_arquivos') {
      const term = getString(args, 'nome_ou_padrao').toLocaleLowerCase();
      if (!term) return 'O termo de busca não pode ficar vazio.';
      const start = await safePath(getString(args, 'pasta', '.'));
      const results: string[] = [];
      const pending = [{ dir: start, depth: 0 }];
      while (pending.length && results.length < 60) {
        const current = pending.pop()!;
        const entries = await fs.readdir(current.dir, { withFileTypes: true });
        for (const entry of entries) {
          if (entry.name.startsWith('.')) continue;
          const entryPath = path.join(current.dir, entry.name);
          const relative = path.relative(root, entryPath);
          if (entry.name.toLocaleLowerCase().includes(term)) results.push(`${entry.isDirectory() ? '[DIR]' : '[ARQ]'} ${relative}`);
          if (entry.isDirectory() && current.depth < 8) pending.push({ dir: entryPath, depth: current.depth + 1 });
          if (results.length >= 60) break;
        }
      }
      return results.join('\n') || 'Nenhum resultado encontrado.';
    }
    return 'Ferramenta desconhecida.';
  } catch (error) {
    return `Falha na ferramenta: ${error instanceof Error ? error.message : 'erro desconhecido'}`;
  }
}

app.get('/api/health', (_req: Request, res: Response) => {
  res.json({ ok: true, configured: Boolean(process.env.GEMINI_API_KEY), tools: declarations.map(({ name }) => name) });
});

app.post('/api/chat', async (req: Request, res: Response) => {
  const { message, sessionId } = req.body as { message?: unknown; sessionId?: unknown };
  if (typeof sessionId !== 'string' || !/^[0-9a-f-]{36}$/i.test(sessionId)) {
    res.status(400).json({ error: 'Identificador de conversa inválido.' });
    return;
  }
  if (typeof message !== 'string' || message.trim().length === 0 || message.length > maxMessageLength) {
    res.status(400).json({ error: `A mensagem deve ter entre 1 e ${maxMessageLength} caracteres.` });
    return;
  }
  if (/(AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,})/.test(message)) {
    res.status(400).json({ error: 'A mensagem parece conter uma chave de API. Remova o segredo antes de enviar.' });
    return;
  }
  if (!process.env.GEMINI_API_KEY) {
    res.status(503).json({ error: 'GEMINI_API_KEY não está configurada no servidor.' });
    return;
  }

  try {
    const ai = new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY });
    const now = Date.now();
    for (const [id, conversation] of conversations) {
      if (now - conversation.updatedAt > 30 * 60 * 1000) conversations.delete(id);
    }
    if (!conversations.has(sessionId) && conversations.size >= 100) {
      const oldest = [...conversations.entries()].sort((a, b) => a[1].updatedAt - b[1].updatedAt)[0];
      if (oldest) conversations.delete(oldest[0]);
    }
    const state = conversations.get(sessionId) || { contents: [], updatedAt: now };
    const contents: Content[] = [...state.contents, { role: 'user', parts: [{ text: message }] }];
    let responseText = '';
    const usedTools: string[] = [];
    for (let turn = 0; turn < 6; turn += 1) {
      const response = await ai.models.generateContent({
        model: 'gemini-3.5-flash',
        contents,
        config: {
          systemInstruction: 'Você é o TuxAssist, assistente em português. Use as ferramentas disponíveis para consultar arquivos dentro da raiz permitida. As ferramentas são somente leitura; nunca afirme ter alterado ou executado algo.',
          tools: [{ functionDeclarations: declarations }],
        },
      });
      const candidate = response.candidates?.[0]?.content;
      const calls = response.functionCalls ?? [];
      if (!calls.length) {
        responseText = response.text || 'Não consegui gerar uma resposta.';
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
    conversations.set(sessionId, state);
    res.json({ text: responseText, tools: usedTools });
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Falha ao consultar o Gemini.';
    res.status(502).json({ error: message.slice(0, 500) });
  }
});

const currentDir = path.dirname(fileURLToPath(import.meta.url));
const distDir = path.join(currentDir, 'dist');
app.use(express.static(distDir));
app.get('*', (_req, res) => res.sendFile(path.join(distDir, 'index.html')));
app.listen(port, '127.0.0.1', () => {
  console.log(`TuxAssist API em http://127.0.0.1:${port} (raiz de arquivos: ${root})`);
});
