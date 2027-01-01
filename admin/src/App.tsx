import { useCallback, useEffect, useMemo, useState } from 'react';
import { ApiError, api, errorMessage } from './api/client';
import type { AdminSettingsHistoryOut, AdminSettingsOut, MeOut } from './api/types';
import { SettingCard } from './components/SettingCard';
import { Banner, Spinner } from './components/ui';
import { GROUP_TITLES } from './format';
import { HistoryPanel } from './pages/HistoryPanel';
import { LoginPage } from './pages/LoginPage';

export function App() {
  const [me, setMe] = useState<MeOut | null | undefined>(undefined);
  const [bootError, setBootError] = useState<string>();
  const [settings, setSettings] = useState<AdminSettingsOut>();
  const [history, setHistory] = useState<AdminSettingsHistoryOut[]>([]);
  const [historyHasMore, setHistoryHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [comment, setComment] = useState('');
  const [loadError, setLoadError] = useState<string>();
  const [mutationError, setMutationError] = useState<string>();
  const [notice, setNotice] = useState<string>();

  const boot = useCallback(() => {
    setBootError(undefined);
    api
      .me()
      .then(setMe)
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) setMe(null);
        else setBootError(errorMessage(err));
      });
  }, []);

  useEffect(boot, [boot]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setLoadError(undefined);
    try {
      const [nextSettings, nextHistory] = await Promise.all([api.getSettings(), api.getHistory(50)]);
      setSettings(nextSettings);
      setHistory(nextHistory);
      setHistoryHasMore(nextHistory.length >= 50);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setMe(null);
        return;
      }
      setLoadError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (me && me.is_admin && !me.must_change_password) void loadAll();
  }, [me, loadAll]);

  const handleMutationError = useCallback(
    async (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        setMe(null);
        return;
      }
      if (err instanceof ApiError && err.status === 409) {
        await loadAll();
        setNotice(`${errorMessage(err)}. Данные уже обновлены.`);
        return;
      }
      setMutationError(errorMessage(err));
    },
    [loadAll],
  );

  const saveSetting = useCallback(
    async (key: string, value: unknown, reset: boolean) => {
      if (!settings) return;
      setBusy(true);
      setMutationError(undefined);
      setNotice(undefined);
      try {
        const updated = await api.updateSettings({
          revision: settings.revision,
          changes: { [key]: value },
          comment: comment.trim() || null,
        });
        setSettings(updated);
        const nextHistory = await api.getHistory(50);
        setHistory(nextHistory);
        setHistoryHasMore(nextHistory.length >= 50);
        setComment('');
        setNotice(reset ? `Настройка «${key}» сброшена` : `Настройка «${key}» сохранена`);
      } catch (err) {
        await handleMutationError(err);
      } finally {
        setBusy(false);
      }
    },
    [settings, comment, handleMutationError],
  );

  const rollback = useCallback(
    async (toRevision: number) => {
      if (!settings) return;
      setBusy(true);
      setMutationError(undefined);
      setNotice(undefined);
      try {
        const updated = await api.rollback({
          revision: settings.revision,
          to_revision: toRevision,
          comment: comment.trim() || null,
        });
        setSettings(updated);
        const nextHistory = await api.getHistory(50);
        setHistory(nextHistory);
        setHistoryHasMore(nextHistory.length >= 50);
        setComment('');
        setNotice(`Настройки откатаны к ревизии ${toRevision} (новая ревизия ${updated.revision})`);
      } catch (err) {
        await handleMutationError(err);
      } finally {
        setBusy(false);
      }
    },
    [settings, comment, handleMutationError],
  );

  const loadMore = useCallback(async () => {
    if (!history.length) return;
    setLoadingMore(true);
    setMutationError(undefined);
    try {
      const older = await api.getHistory(50, history[history.length - 1].revision);
      setHistory((current) => {
        const seen = new Set(current.map((entry) => entry.revision));
        return [...current, ...older.filter((entry) => !seen.has(entry.revision))];
      });
      setHistoryHasMore(older.length >= 50);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setMe(null);
        return;
      }
      setMutationError(errorMessage(err));
    } finally {
      setLoadingMore(false);
    }
  }, [history]);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      /* ignore: drop the session anyway */
    }
    setMe(null);
    setSettings(undefined);
    setHistory([]);
    setHistoryHasMore(false);
    setLoadError(undefined);
    setMutationError(undefined);
    setNotice(undefined);
    setComment('');
  }, []);

  const groups = useMemo(() => {
    const map = new Map<string, AdminSettingsOut['settings']>();
    for (const setting of settings?.settings ?? []) {
      const items = map.get(setting.group);
      if (items) items.push(setting);
      else map.set(setting.group, [setting]);
    }
    return [...map.entries()];
  }, [settings]);

  if (me === undefined) {
    return (
      <main className="flex min-h-dvh flex-col items-center justify-center gap-4 px-4">
        {bootError ? (
          <div className="w-full max-w-sm space-y-3 text-center">
            <Banner kind="error">Не удалось связаться с сервером. {bootError}</Banner>
            <button type="button" className="btn-secondary" onClick={boot}>
              Повторить
            </button>
          </div>
        ) : (
          <Spinner />
        )}
      </main>
    );
  }

  if (me === null) {
    return <LoginPage onLogin={setMe} />;
  }

  if (!me.is_admin) {
    return (
      <main className="flex min-h-dvh items-center justify-center px-4">
        <div className="w-full max-w-md rounded-2xl border border-line bg-surface p-6 text-center">
          <h1 className="text-xl font-bold">Только для администратора</h1>
          <p className="mt-2 text-sm text-muted">
            Учётная запись «{me.username}» не является администратором инстанса, поэтому настройки недоступны.
          </p>
          <div className="mt-5 flex flex-col items-center gap-2">
            <a className="btn-primary" href="/">
              Открыть HomeMusic
            </a>
            <button type="button" className="btn-secondary" onClick={logout}>
              Выйти
            </button>
          </div>
        </div>
      </main>
    );
  }

  if (me.must_change_password) {
    return (
      <main className="flex min-h-dvh items-center justify-center px-4">
        <div className="w-full max-w-md rounded-2xl border border-line bg-surface p-6 text-center">
          <h1 className="text-xl font-bold">Сначала смените пароль</h1>
          <p className="mt-2 text-sm text-muted">
            Для доступа к настройкам инстанса нужно сменить временный пароль в HomeMusic.
          </p>
          <div className="mt-5 flex flex-col items-center gap-2">
            <a className="btn-primary" href="/#/password">
              Сменить пароль
            </a>
            <button type="button" className="btn-secondary" onClick={logout}>
              Выйти
            </button>
          </div>
        </div>
      </main>
    );
  }

  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-10 border-b border-line bg-bg/90 backdrop-blur">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div>
            <div className="flex items-baseline gap-2">
              <h1 className="text-lg font-bold">Настройки инстанса</h1>
              {settings ? (
                <span className="badge bg-raised font-mono text-muted">ревизия {settings.revision}</span>
              ) : null}
            </div>
            <p className="text-xs text-dim">Администратор: {me.username}</p>
          </div>
          <div className="flex items-center gap-2">
            <a className="btn-secondary" href="/">
              HomeMusic
            </a>
            <button type="button" className="btn-secondary" onClick={logout}>
              Выйти
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-6">
        <div className="space-y-3">
          {loadError ? (
            <Banner kind="error">
              {loadError}
              <button type="button" className="ml-2 underline" onClick={loadAll}>
                Повторить
              </button>
            </Banner>
          ) : null}
          {mutationError ? <Banner kind="error">{mutationError}</Banner> : null}
          {notice ? <Banner kind="notice">{notice}</Banner> : null}
        </div>

        {loading && !settings ? (
          <div className="flex justify-center py-10">
            <Spinner />
          </div>
        ) : null}

        {settings ? (
          <>
            <div className="mt-4 rounded-xl border border-line bg-surface p-4">
              <label className="block">
                <span className="mb-1 block text-sm text-muted">Комментарий к изменению (необязательно)</span>
                <input
                  className="input"
                  maxLength={500}
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  placeholder="Зачем меняются настройки"
                  disabled={busy}
                />
              </label>
              <p className="mt-2 text-xs text-dim">
                Комментарий попадёт в историю изменений. Значения применяются сразу; настройки с пометкой
                «после перезапуска Hub» начнут действовать после перезапуска.
              </p>
            </div>

            <div className="mt-8 space-y-8">
              {groups.map(([group, items]) => (
                <section key={group}>
                  <h2 className="mb-3 text-lg font-bold">{GROUP_TITLES[group] ?? group}</h2>
                  <div className="space-y-3">
                    {items.map((setting) => (
                      <SettingCard
                        key={setting.key}
                        setting={setting}
                        busy={busy}
                        onSave={(key, value, reset) => void saveSetting(key, value, reset)}
                      />
                    ))}
                  </div>
                </section>
              ))}
            </div>

            <HistoryPanel
              history={history}
              revision={settings.revision}
              busy={busy}
              hasMore={historyHasMore}
              loadingMore={loadingMore}
              onRollback={(toRevision) => void rollback(toRevision)}
              onLoadMore={() => void loadMore()}
            />
          </>
        ) : null}
      </main>
    </div>
  );
}
