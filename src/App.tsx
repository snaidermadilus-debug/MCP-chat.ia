import { FormEvent, useEffect, useRef, useState } from 'react';
import { ArrowUp, Bot, Copy, History, LoaderCircle, Plus, Square, Trash2, X } from 'lucide-react';

type Provider = 'gemini' | 'nvidia';
type Message = { id?: string; role: 'user' | 'model'; text: string; tools?: string[]; routing?: string; timestamp?: string };
type HistorySummary = {
  id: string;
  titulo: string;
  atualizada_em: string;
  total_mensagens: number;
  ativa?: boolean;
};
type ModelOption = { id: string; label: string; provider?: Provider };
type ProviderStatus = { configured: boolean; label: string };
type Health = {
  ok: boolean;
  configured: boolean;
  providers?: Record<Provider, ProviderStatus>;
  defaultProvider?: Provider;
  tools: string[];
  models: ModelOption[];
  defaultModel: string;
  defaultMode?: string;
  nvidiaDiscoveryError?: string;
  workspace: string;
};
const STORAGE_KEY = 'tuxassist:conversation:v1';
const SESSION_KEY = 'tuxassist:session:v1';
const MODEL_KEY = 'tuxassist:model:v1';
const PROVIDER_KEY = 'tuxassist:provider:v1';
const FALLBACK_MODEL = 'auto';

function readProvider(): Provider {
  try {
    const saved = localStorage.getItem(PROVIDER_KEY);
    return saved === 'nvidia' ? 'nvidia' : 'gemini';
  } catch {
    return 'gemini';
  }
}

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

async function parseJsonPayload<T>(response: Response): Promise<T> {
  const raw = await response.text();
  if (!raw.trim()) return {} as T;
  try {
    return JSON.parse(raw) as T;
  } catch {
    throw new Error(`Resposta inválida do servidor (HTTP ${response.status}).`);
  }
}

export default function App() {
  const [messages, setMessages] = useState<Message[]>(readMessages);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState<Health | null>(null);
  const [selectedProvider, setSelectedProvider] = useState<Provider>(readProvider);
  const [selectedModel, setSelectedModel] = useState(readModel);
  const [workspaceInput, setWorkspaceInput] = useState('');
  const [workspaceBusy, setWorkspaceBusy] = useState(false);
  const [modelsBusy, setModelsBusy] = useState(false);
  const [workspaceNotice, setWorkspaceNotice] = useState('');
  const [error, setError] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyList, setHistoryList] = useState<HistorySummary[]>([]);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [copiedIndex, setCopiedIndex] = useState<number | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const sessionId = useRef(readSessionId());
  const chatAbortRef = useRef<AbortController | null>(null);
  const lastTurnFailedRef = useRef(false);

  useEffect(() => () => chatAbortRef.current?.abort(), []);

  useEffect(() => {
    fetch('/api/health')
      .then(async (response) => {
        if (!response.ok) throw new Error('Não foi possível conectar ao servidor.');
        return response.json() as Promise<Health>;
      })
      .then((data) => {
        setHealth(data);
        setWorkspaceInput(data.workspace);
        const savedProvider = readProvider();
        const nextProvider: Provider = savedProvider === 'nvidia' ? 'nvidia' : (data.defaultProvider || 'gemini');
        setSelectedProvider(nextProvider);
        try { localStorage.setItem(PROVIDER_KEY, nextProvider); } catch { /* Storage is optional. */ }
        const saved = readModel();
        const providerModels = data.models.filter((item) => (item.provider || 'gemini') === nextProvider);
        const valid = saved === 'auto' || providerModels.some(({ id }) => id === saved);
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
    chatAbortRef.current?.abort();
    chatAbortRef.current = null;
    lastTurnFailedRef.current = false;
    setLoading(false);
    setMessages([]);
    setInput('');
    setError('');
    setHistoryOpen(false);
    sessionId.current = makeSessionId();
    try {
      sessionStorage.removeItem(STORAGE_KEY);
      sessionStorage.setItem(SESSION_KEY, sessionId.current);
    } catch { /* Storage is optional. */ }
  }

  async function loadHistoryList() {
    setHistoryBusy(true);
    try {
      const response = await fetch('/api/history');
      const payload = await parseJsonPayload<{ conversations?: HistorySummary[] }>(response);
      if (response.ok && Array.isArray(payload.conversations)) {
        setHistoryList(payload.conversations);
      }
    } catch {
      setError('Não foi possível carregar o histórico de conversas.');
    } finally {
      setHistoryBusy(false);
    }
  }

  function toggleHistoryPanel() {
    const nextOpen = !historyOpen;
    setHistoryOpen(nextOpen);
    if (nextOpen) void loadHistoryList();
  }

  async function openHistoryConversation(id: string) {
    setHistoryBusy(true);
    setError('');
    try {
      const response = await fetch(`/api/history/${encodeURIComponent(id)}/open`, { method: 'POST' });
      const payload = await parseJsonPayload<{
        conversation?: {
          id: string;
          mensagens?: Array<{ id?: string; role: string; content: string; timestamp?: string }>;
        };
        error?: string;
      }>(response);
      if (!response.ok || !payload.conversation) {
        throw new Error(payload.error || 'Não foi possível abrir a conversa.');
      }
      const restored: Message[] = (payload.conversation.mensagens || []).map((m) => ({
        id: m.id,
        role: m.role === 'user' ? 'user' : 'model',
        text: m.content || '',
        timestamp: m.timestamp,
      }));
      sessionId.current = payload.conversation.id;
      try {
        sessionStorage.setItem(SESSION_KEY, sessionId.current);
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify(restored));
      } catch { /* Storage is optional. */ }
      setMessages(restored);
      setHistoryOpen(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Falha ao abrir conversa.');
    } finally {
      setHistoryBusy(false);
    }
  }

  async function deleteHistoryConversation(id: string, title: string) {
    if (!window.confirm(`Confirma a exclusão da conversa "${title}"?`)) return;
    setHistoryBusy(true);
    try {
      const response = await fetch(`/api/history/${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (!response.ok) throw new Error('Falha ao excluir conversa.');
      if (sessionId.current === id) {
        startNewConversation();
      }
      await loadHistoryList();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Erro ao excluir conversa.');
    } finally {
      setHistoryBusy(false);
    }
  }

  async function clearAllHistory() {
    if (!window.confirm('ATENÇÃO: Todas as conversas salvas serão apagadas permanentemente. Confirmar?')) return;
    setHistoryBusy(true);
    try {
      const response = await fetch('/api/history', { method: 'DELETE' });
      if (!response.ok) throw new Error('Falha ao limpar histórico.');
      setHistoryList([]);
      startNewConversation();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Erro ao limpar histórico.');
    } finally {
      setHistoryBusy(false);
    }
  }

  async function copyMessageText(text: string, index: number) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedIndex(index);
      setTimeout(() => setCopiedIndex((cur) => (cur === index ? null : cur)), 1500);
    } catch {
      setError('Não foi possível copiar a mensagem para a área de transferência.');
    }
  }

  function changeProvider(provider: Provider) {
    setSelectedProvider(provider);
    setSelectedModel('auto');
    setError('');
    try {
      localStorage.setItem(PROVIDER_KEY, provider);
      localStorage.setItem(MODEL_KEY, 'auto');
    } catch { /* Storage is optional. */ }
  }

  async function refreshModels() {
    if (modelsBusy) return;
    setModelsBusy(true);
    setError('');
    try {
      const response = await fetch('/api/models/refresh', { method: 'POST' });
      const payload = await parseJsonPayload<{ models?: ModelOption[]; error?: string }>(response);
      if (!response.ok || !payload.models) throw new Error(payload.error || 'Não foi possível atualizar os modelos.');
      setHealth((current) => current ? { ...current, models: payload.models! } : current);
      if (selectedProvider === 'nvidia' && selectedModel !== 'auto' && !payload.models.some((item) => item.id === selectedModel)) {
        changeModel('auto');
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Falha ao atualizar modelos NVIDIA.');
    } finally {
      setModelsBusy(false);
    }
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
      const payload = await parseJsonPayload<{ workspace?: string; error?: string }>(response);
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
    const replacingFailedUserMessage = lastTurnFailedRef.current && messages.at(-1)?.role === 'user';
    const retryingLastMessage = replacingFailedUserMessage || (messages.at(-1)?.role === 'user' && messages.at(-1)?.text === text);
    const history = retryingLastMessage ? messages.slice(0, -1) : messages;
    const next = [...history, { role: 'user' as const, text }];
    const activeSessionId = sessionId.current;
    const controller = new AbortController();
    chatAbortRef.current?.abort();
    chatAbortRef.current = controller;
    lastTurnFailedRef.current = false;
    setMessages(next);
    setInput('');
    setError('');
    setLoading(true);
    try {
      const response = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          sessionId: activeSessionId,
          message: text,
          provider: selectedProvider,
          model: selectedModel,
          history: history.map(({ role, text: messageText }) => ({ role, text: messageText })),
        }),
      });
      const payload = await parseJsonPayload<{ text?: string; tools?: string[]; error?: string; workspace?: string; model?: string; effort?: string; complexity?: string; mode?: string }>(response);
      if (controller.signal.aborted || sessionId.current !== activeSessionId) return;
      if (!response.ok) throw new Error(payload.error || 'Erro ao consultar o assistente.');
      if (payload.workspace) {
        setWorkspaceInput(payload.workspace);
        setHealth((current) => current ? { ...current, workspace: payload.workspace! } : current);
      }
      const routing = payload.model ? `${payload.mode === 'auto' ? 'AUTO' : 'FIXO'} · ${payload.effort || 'auto'} · ${payload.model}` : undefined;
      setMessages([...next, { role: 'model', text: payload.text || 'Sem resposta.', tools: payload.tools, routing }]);
    } catch (cause) {
      if ((cause instanceof DOMException && cause.name === 'AbortError') || sessionId.current !== activeSessionId) return;
      lastTurnFailedRef.current = true;
      const message = cause instanceof Error ? cause.message : 'Falha de comunicação com o backend.';
      setError(/429|quota|resource_exhausted/i.test(message)
        ? `${message} Você pode trocar o modelo no seletor acima e tentar novamente.`
        : message);
      setInput(text);
    } finally {
      if (chatAbortRef.current === controller) chatAbortRef.current = null;
      if (sessionId.current === activeSessionId) setLoading(false);
    }
  }

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand-mark"><Bot size={21} /></div>
        <div className="brand-copy"><strong>TuxAssist</strong><span>Assistente para seu ambiente local · v2.8.0</span></div>
        <button className="new-chat" onClick={toggleHistoryPanel} type="button">
          <History size={13} style={{ marginRight: 5, verticalAlign: 'middle' }} />Histórico
        </button>
        <button className="new-chat" onClick={startNewConversation} type="button">Nova conversa</button>
        <label className="model-picker">
          <span>Motor</span>
          <select
            aria-label="Motor de IA"
            value={selectedProvider}
            onChange={(event) => changeProvider(event.target.value === 'nvidia' ? 'nvidia' : 'gemini')}
          >
            <option value="gemini">Gemini (Google)</option>
            <option value="nvidia">NVIDIA (API Key)</option>
          </select>
        </label>
        <label className="model-picker">
          <span>Modelo</span>
          <select aria-label="Modelo de IA" value={selectedModel} onChange={(event) => changeModel(event.target.value)}>
            <option value="auto">AUTO · esforço e modelo</option>
            {(health?.models || [{ id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite · econômico', provider: 'gemini' as const }])
              .filter((item) => (item.provider || 'gemini') === selectedProvider)
              .map(({ id, label }) => (
                <option key={id} value={id}>{label}</option>
              ))}
          </select>
        </label>
        {selectedProvider === 'nvidia' && (
          <button className="new-chat" type="button" onClick={refreshModels} disabled={modelsBusy}>
            {modelsBusy ? 'Atualizando…' : 'Atualizar modelos'}
          </button>
        )}
        <div className={`connection ${health?.providers?.[selectedProvider]?.configured ?? (selectedProvider === 'gemini' ? health?.configured : false) ? 'online' : ''}`}>
          <i />{
            !health
              ? 'Conectando'
              : (health.providers?.[selectedProvider]?.configured ?? (selectedProvider === 'gemini' ? health.configured : false))
                ? `${selectedProvider === 'nvidia' ? 'NVIDIA' : 'Gemini'} conectado`
                : `Chave ${selectedProvider === 'nvidia' ? 'NVIDIA' : 'Gemini'} ausente`
          }
        </div>
      </header>

      <section className="conversation" aria-live="polite">
        {historyOpen && (
          <aside className="history-panel" aria-label="Histórico de conversas">
            <div className="history-header">
              <strong>Histórico de conversas</strong>
              <div className="history-actions">
                {historyList.length > 0 && (
                  <button className="history-clear-btn" type="button" onClick={clearAllHistory} disabled={historyBusy}>
                    Limpar histórico
                  </button>
                )}
                <button className="history-close-btn" type="button" aria-label="Fechar histórico" onClick={() => setHistoryOpen(false)}>
                  <X size={15} />
                </button>
              </div>
            </div>
            {historyBusy ? (
              <p className="history-empty">Carregando…</p>
            ) : historyList.length === 0 ? (
              <p className="history-empty">Nenhuma conversa salva ainda.</p>
            ) : (
              <ul className="history-list">
                {historyList.map((item) => (
                  <li key={item.id} className={`history-item ${item.id === sessionId.current ? 'active' : ''}`}>
                    <button className="history-open-btn" type="button" onClick={() => openHistoryConversation(item.id)}>
                      <span className="history-title">{item.titulo}</span>
                      <span className="history-meta">{item.total_mensagens} mensagens · {item.atualizada_em.slice(0, 16).replace('T', ' ')}</span>
                    </button>
                    <button
                      className="history-delete-btn"
                      type="button"
                      aria-label={`Excluir ${item.titulo}`}
                      onClick={() => deleteHistoryConversation(item.id, item.titulo)}
                    >
                      <Trash2 size={14} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </aside>
        )}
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
                  <div className="message-label">
                    <span>{message.role === 'user' ? 'Você' : 'TuxAssist'}</span>
                    <button
                      className="copy-msg-btn"
                      type="button"
                      onClick={() => copyMessageText(message.text, index)}
                      title="Copiar mensagem"
                    >
                      <Copy size={12} /> {copiedIndex === index ? 'Copiado' : 'Copiar'}
                    </button>
                  </div>
                  <div className="message-text">{message.text}</div>
                  {message.routing && <div className="routing-note">{message.routing}</div>}
                </div>
              </article>
            ))}
            {loading && <div className="working"><LoaderCircle size={16} className="spinner" /> Preparando a resposta…</div>}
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
                onChange={(event) => {
                  setWorkspaceInput(event.target.value);
                  if (workspaceNotice) setWorkspaceNotice('');
                }}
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
        {health && !(health.providers?.[selectedProvider]?.configured ?? (selectedProvider === 'gemini' ? health.configured : false)) && (
          <div className="setup-note">
            Configure <code>{selectedProvider === 'nvidia' ? 'NVIDIA_API_KEY' : 'GEMINI_API_KEY'}</code> no arquivo <code>.env</code> do servidor.
          </div>
        )}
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
            {loading
              ? <button className="send-button stop-button" type="button" aria-label="Interromper geração" onClick={() => chatAbortRef.current?.abort()}><Square size={15} /></button>
              : <button className="send-button" type="submit" aria-label="Enviar mensagem" disabled={!input.trim()}><ArrowUp size={18} /></button>}
          </div>
        </form>
        <p className="footer-caption">A chave da API permanece no backend. Evite enviar segredos nas mensagens.</p>
      </footer>
    </main>
  );
}
