import { useState, type FormEvent } from 'react';
import { api, errorMessage } from '../api/client';
import type { MeOut } from '../api/types';

export function LoginPage({ onLogin }: { onLogin: (me: MeOut) => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!username.trim() || !password) return;
    setBusy(true);
    setError(undefined);
    try {
      await api.login({ username: username.trim(), password });
      onLogin(await api.me());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-dvh items-center justify-center px-4">
      <div className="w-full max-w-sm rounded-2xl border border-line bg-surface p-6">
        <h1 className="text-2xl font-bold">HomeMusic</h1>
        <p className="mt-1 text-sm text-muted">Панель настроек инстанса</p>
        <form className="mt-6 space-y-4" onSubmit={submit}>
          <label className="block">
            <span className="mb-1 block text-sm text-muted">Имя пользователя</span>
            <input
              className="input"
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              disabled={busy}
              required
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-sm text-muted">Пароль</span>
            <input
              className="input"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={busy}
              required
            />
          </label>
          {error ? <p className="text-sm text-danger">{error}</p> : null}
          <button type="submit" className="btn-primary w-full" disabled={busy}>
            {busy ? 'Вход…' : 'Войти'}
          </button>
        </form>
        <p className="mt-4 text-center text-xs text-dim">
          <a className="text-muted hover:text-fg" href="/">
            Перейти в HomeMusic
          </a>
        </p>
      </div>
    </main>
  );
}
