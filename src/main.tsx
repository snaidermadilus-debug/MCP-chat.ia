import { Component, type ErrorInfo, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.tsx';
import './index.css';

type BoundaryState = { error: Error | null };

class AppErrorBoundary extends Component<{ children: ReactNode }, BoundaryState> {
  state: BoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): BoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    if (typeof console !== 'undefined' && typeof console.error === 'function') {
      console.error('Falha ao renderizar a interface TuxAssist:', error, info.componentStack);
    }
    if (info.componentStack && error.stack && !error.stack.includes('Componente React:')) {
      error.stack += `\n\nComponente React:${info.componentStack}`;
    }
  }

  render() {
    if (this.state.error) {
      return (
        <main role="alert" style={{ maxWidth: 640, margin: '12vh auto', padding: 24, color: '#f3eeeb', fontFamily: 'system-ui, sans-serif' }}>
          <h1>A interface encontrou um erro</h1>
          <p>{this.state.error.message}</p>
          <details style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: '16px 0', color: '#c5bbb4', fontSize: 12 }}>
            <summary>Detalhes técnicos</summary>
            <pre>{this.state.error.stack || 'Pilha JavaScript indisponível neste navegador.'}</pre>
          </details>
          <button onClick={() => window.location.reload()}>Recarregar a interface</button>
        </main>
      );
    }
    return this.props.children;
  }
}

const rootElement = document.getElementById('root');
if (!rootElement) throw new Error('Elemento #root não encontrado em index.html.');

createRoot(rootElement).render(<AppErrorBoundary><App /></AppErrorBoundary>);
