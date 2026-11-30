import { FormEvent, useEffect, useRef, useState } from 'react';
import { ArrowUp, Bot, LoaderCircle, Plus, Wrench } from 'lucide-react';

type Message = { role: 'user' | 'model'; text: string; tools?: string[]; routing?: string };
type ModelOption = { id: string; label: string };
type Health = { ok: boolean; configured: boolean; tools: string[]; models: ModelOption[]; defaultModel: string; defaultMode?: string; workspace: string };
const STORAGE_KEY = 'tuxassist:conversation:v1';
const SESSION_KEY = 'tuxassist:session:v1';
const MODEL_KEY = 'tuxassist:model:v1';
const FALLBACK_MODEL = 'auto';

function readModel(): string {
  try { return localStorage.getItem(MODEL_KEY) || FALLBACK_MODEL; } catch { return FALLBACK_MODEL; }
}

function makeSessionId(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (char) => {
    const value = Math.floor(Math.random() * 16);
    return (char === 'x' ? value : (value & 0x3) | 0x8).toString(16);
  });
}

function readMessages(): Message[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || '[]');
    if (!Array.isArray(stored)) return [];
    return stored.filter((item): item is Message =>
      typeof item === 'object' && item !== null &&
      ((item as Message).role === 'user' || (item as Message).role === 'model') &&
      typeof (item as Message).text === 'string',
    );
  } catch {
    return [];
  }
}

function readSessionId(): string {
  try {
    const stored = sessionStorage.getItem(SESSION_KEY);
    if (stored) return stored;
  } catch {
    // Some embedded browsers block session storage; the in-memory ID still works.
  }
  const id = makeSessionId();
  try { sessionStorage.setItem(SESSION_KEY, id); } catch { /* Storage is optional. */ }
  return id;
}

export default function App() {
  const [messages, setMessages] = useState<Message[]>(readMessages);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState<Health | null>(null);
  const [selectedModel, setSelectedModel] = useState(readModel);
  const [workspaceInput, setWorkspaceInput] = useState('');
  const [workspaceBusy, setWorkspaceBusy] = useState(false);
  const [workspaceNotice, setWorkspaceNotice] = useState('');
  const [error, setError] = useState('');
  const endRef = useRef<HTMLDivElement>(null);
  const sessionId = useRef(readSessionId());

  useEffect(() => {
    fetch('/api/health')
      .then(async (response) => {
        if (!response.ok) throw new Error('Não foi possível conectar ao servidor.');
        return response.json() as Promise<Health>;
      })
      .then((data) => {
        setHealth(data);
        setWorkspaceInput(data.workspace);
        const saved = readModel();
        const valid = saved === 'auto' || data.models.some(({ id }) => id === saved);
        const nextModel = valid ? saved : (data.defaultMode || 'auto');
        setSelectedModel(nextModel);
        try { localStorage.setItem(MODEL_KEY, nextModel); } catch { /* Storage is optional. */ }
      })
      .catch(() => setError('Backend indisponível. Inicie o servidor com `npm start`.'));
  }, []);

  useEffect(() => {
    try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(messages)); } catch { /* Storage is optional. */ }
  }, [messages]);

  useEffect(() => {
    const element = endRef.current;
    if (!element || typeof element.scrollIntoView !== 'function') return;
    try {
      element.scrollIntoView({ behavior: 'smooth', block: 'end' });
    } catch {
      try { element.scrollIntoView(false); } catch { /* Scrolling is optional in older WebViews. */ }
    }
  }, [messages, loading]);

  function startNewConversation() {
    setMessages([]);
    setInput('');
    setError('');
    sessionId.current = makeSessionId();
    try {
      sessionStorage.removeItem(STORAGE_KEY);
      sessionStorage.setItem(SESSION_KEY, sessionId.current);
    } catch { /* Storage is optional. */ }
  }

  function changeModel(model: string) {
    setSelectedModel(model);
    setError('');
    try { localStorage.setItem(MODEL_KEY, model); } catch { /* Storage is optional. */ }
  }

  async function saveWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const path = workspaceInput.trim();
    if (!path || workspaceBusy) return;
    setWorkspaceBusy(true);
    setError('');
    setWorkspaceNotice('');
    try {
      const response = await fetch('/api/workspace', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      });
      const payload = await response.json() as { workspace?: string; error?: string };
      if (!response.ok || !payload.workspace) throw new Error(payload.error || 'Não foi possível salvar essa pasta.');
      setWorkspaceInput(payload.workspace);
      setHealth((current) => current ? { ...current, workspace: payload.workspace! } : current);
      setWorkspaceNotice('Pasta salva para as próximas sessões.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Falha ao salvar a pasta.');
    } finally {
      setWorkspaceBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = input.trim();
    if (!text || loading) return;
    const retryingLastMessage = messages.at(-1)?.role === 'user' && messages.at(-1)?.text === text;
    const history = retryingLastMessage ? messages.slice(0, -1) : messages;
    const next = retryingLastMessage ? messages : [...messages, { role: 'user' as const, text }];
    setMessages(next);
    setInput('');
    setError('');
    setLoading(true);
    try {
      const response = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: sessionId.current,
          message: text,
          model: selectedModel,
          history: history.map(({ role, text: messageText }) => ({ role, text: messageText })),
        }),
      });
      const payload = await response.json() as { text?: string; tools?: string[]; error?: string; workspace?: string; model?: string; effort?: string; complexity?: string; mode?: string };
      if (!response.ok) throw new Error(payload.error || 'Erro ao consultar o assistente.');
      if (payload.workspace) {
        setWorkspaceInput(payload.workspace);
        setHealth((current) => current ? { ...current, workspace: payload.workspace! } : current);
      }
      const routing = payload.model ? `${payload.mode === 'auto' ? 'AUTO' : 'FIXO'} · ${payload.effort || 'auto'} · ${payload.model}` : undefined;
      setMessages([...next, { role: 'model', text: payload.text || 'Sem resposta.', tools: payload.tools, routing }]);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : 'Falha de comunicação com o backend.';
      setError(/429|quota|resource_exhausted/i.test(message)
        ? `${message} Você pode trocar o modelo no seletor acima e tentar novamente.`
        : message);
      setInput(text);
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand-mark"><Bot size={21} /></div>
        <div className="brand-copy"><strong>TuxAssist</strong><span>Assistente para seu ambiente local · v2.8.0</span></div>
        <button className="new-chat" onClick={startNewConversation} type="button">Nova conversa</button>
        <label className="model-picker">
          <span>Modelo</span>
          <select aria-label="Modelo Gemini" value={selectedModel} onChange={(event) => changeModel(event.target.value)}>
            <option value="auto">AUTO · esforço e modelo</option>
            {(health?.models || [{ id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite · econômico' }]).map(({ id, label }) => (
              <option key={id} value={id}>{label}</option>
            ))}
          </select>
        </label>
        <div className={`connection ${health?.configured ? 'online' : ''}`}>
          <i />{health?.configured ? 'Gemini conectado' : health ? 'Chave Gemini ausente' : 'Conectando'}
        </div>
      </header>

      <section className="conversation" aria-live="polite">
        {messages.length === 0 ? (
          <div className="welcome">
            <div className="welcome-icon"><Bot size={27} /></div>
            <p className="eyebrow">TUXASSIST · {selectedModel === 'auto' ? 'AUTO' : selectedModel.toUpperCase()}</p>
            <h1>Como posso ajudar?</h1>
            <p className="welcome-note">Pergunte sobre seus arquivos. Pedidos simples de ls são atendidos localmente; também posso procurar e ler itens da pasta selecionada.</p>
            <div className="suggestions">
              {['Liste os arquivos deste projeto', 'Procure onde a API é chamada', 'Leia o package.json'].map((suggestion) => (
                <button key={suggestion} onClick={() => setInput(suggestion)}>{suggestion}</button>
              ))}
            </div>
          </div>
        ) : (
          <div className="message-list">
            {messages.map((message, index) => (
              <article className={`message ${message.role}`} key={`${index}-${message.role}`}>
                {message.role === 'model' && <div className="assistant-avatar"><Bot size={16} /></div>}
                <div className="message-body">
                  <div className="message-label">{message.role === 'user' ? 'Você' : 'TuxAssist'}</div>
                  <div className="message-text">{message.text}</div>
                  {message.routing && <div className="routing-note">{message.routing}</div>}
                  {!!message.tools?.length && (
                    <div className="tool-list"><Wrench size={13} /> Consultou: {message.tools.join(', ')}</div>
                  )}
                </div>
              </article>
            ))}
            {loading && <div className="working"><LoaderCircle size={16} className="spinner" /> Analisando e consultando arquivos…</div>}
            <div ref={endRef} />
          </div>
        )}
      </section>

      <footer className="composer-wrap">
        <details className="workspace-settings">
          <summary>Pasta de trabalho: {health?.workspace || 'carregando…'}</summary>
          <form className="workspace-form" onSubmit={saveWorkspace}>
            <label htmlFor="workspace-path">Pasta usada para listar, procurar e ler arquivos</label>
            <div>
              <input
                id="workspace-path"
                value={workspaceInput}
                onChange={(event) => setWorkspaceInput(event.target.value)}
                placeholder="/data/data/com.termux/files/home"
                autoComplete="off"
              />
              <button type="submit" disabled={workspaceBusy || !workspaceInput.trim()}>
                {workspaceBusy ? 'Salvando…' : 'Salvar pasta'}
              </button>
            </div>
            {workspaceNotice && <small role="status">{workspaceNotice}</small>}
          </form>
        </details>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {health && !health.configured && <div className="setup-note">Configure <code>GEMINI_API_KEY</code> no arquivo <code>.env</code> do servidor.</div>}
        <form className="composer" onSubmit={submit}>
          <textarea
            aria-label="Mensagem para TuxAssist"
            placeholder="Escreva sua mensagem…"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                const form = event.currentTarget.form;
                if (form && typeof form.requestSubmit === 'function') form.requestSubmit();
                else form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
              }
            }}
            rows={1}
            maxLength={12000}
          />
          <div className="composer-bottom">
            <span><Plus size={14} /> Ferramentas locais somente para leitura</span>
            <button className="send-button" type="submit" aria-label="Enviar mensagem" disabled={loading || !input.trim()}><ArrowUp size={18} /></button>
          </div>
        </form>
        <p className="footer-caption">A chave da API permanece no backend. Evite enviar segredos nas mensagens.</p>
      </footer>
    </main>
  );
}
