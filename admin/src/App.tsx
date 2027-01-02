import { Component, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { ApiError, UNAUTHORIZED_EVENT, api, errorMessage } from './api/client';
import type { AdminSettingOut, AdminSettingsHistoryOut, AdminSettingsOut, MeOut } from './api/types';
import { SettingCard } from './components/SettingCard';
import { Banner, Spinner } from './components/ui';
import { GROUP_TITLES } from './format';
import { DiagnosticsPage } from './pages/DiagnosticsPage';
import { HistoryPanel } from './pages/HistoryPanel';
import { LoginPage } from './pages/LoginPage';
import { OidcPage } from './pages/OidcPage';
import { StoragePage } from './pages/StoragePage';
import { UserDetailPage } from './pages/UserDetailPage';
import { UsersPage } from './pages/UsersPage';
import { MixDetailPage, WaveDetailPage } from './pages/insights/Recs';
import { TasteMatrixPage } from './pages/insights/Matrix';
import { InsightsOverviewPage } from './pages/insights/Overview';
import { TrackWeightPage } from './pages/insights/Track';
import { navigateHash, useRoute } from './router';

function matchesSearch(setting: AdminSettingOut, needle: string, sectionTitle: string): boolean {
  return [setting.title, setting.description, setting.key, setting.group, setting.section, sectionTitle].some((value) =>
    (value ?? '').toLocaleLowerCase('ru').includes(needle),
  );
}

function AppInner() {
  const route = useRoute();
  const [me, setMe] = useState<MeOut | null | undefined>(undefined);
  const [bootError, setBootError] = useState<string>();
  const [settings, setSettings] = useState<AdminSettingsOut>();
  const [history, setHistory] = useState<AdminSettingsHistoryOut[]>([]);
  const [historyHasMore, setHistoryHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [comment, setComment] = useState('');
  const [search, setSearch] = useState('');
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

  useEffect(() => {
    const onUnauthorized = () => setMe(null);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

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

  const sections = settings?.sections ?? [];
  const sectionTitles = useMemo(() => new Map(sections.map((section) => [section.id, section.title])), [sections]);
  const firstSection = sections[0]?.id ?? 'sources';

  useEffect(() => {
    if (!me || !me.is_admin || me.must_change_password) return;
    if (route.screen !== 'settings' || route.history || !settings) return;
    const ids = sections.map((section) => section.id);
    if (!route.section || !ids.includes(route.section)) {
      navigateHash(`#/settings/${firstSection}`, true);
    }
  }, [me, route, settings, sections, firstSection]);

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
    setSearch('');
    navigateHash('#/settings/sources', true);
  }, []);

  const activeSection = route.screen === 'settings' && !route.history ? (route.section ?? firstSection) : firstSection;

  const sectionCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const setting of settings?.settings ?? []) {
      counts.set(setting.section, (counts.get(setting.section) ?? 0) + 1);
    }
    return counts;
  }, [settings]);

  const needle = search.trim().toLocaleLowerCase('ru');

  const sectionGroups = useMemo(() => {
    const items = (settings?.settings ?? []).filter((setting) => setting.section === activeSection);
    const map = new Map<string, AdminSettingOut[]>();
    for (const setting of items) {
      const group = map.get(setting.group);
      if (group) group.push(setting);
      else map.set(setting.group, [setting]);
    }
    return [...map.entries()];
  }, [settings, activeSection]);

  const searchGroups = useMemo(() => {
    if (!needle) return [];
    const grouped = new Map<string, AdminSettingOut[]>();
    for (const setting of settings?.settings ?? []) {
      const sectionTitle = sectionTitles.get(setting.section) ?? setting.section;
      if (!matchesSearch(setting, needle, sectionTitle)) continue;
      const items = grouped.get(setting.section);
      if (items) items.push(setting);
      else grouped.set(setting.section, [setting]);
    }
    const ordered: Array<{ section: string; title: string; items: AdminSettingOut[] }> = [];
    for (const section of sections) {
      const items = grouped.get(section.id);
      if (items?.length) ordered.push({ section: section.id, title: section.title, items });
    }
    return ordered;
  }, [settings, sections, sectionTitles, needle]);

  const searchCount = useMemo(
    () => searchGroups.reduce((total, group) => total + group.items.length, 0),
    [searchGroups],
  );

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
              Открыть Weaver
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
            Для доступа к настройкам инстанса нужно сменить временный пароль в Weaver.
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

  const navLinkClass = (active: boolean) =>
    `inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors ${
      active ? 'bg-accent text-on-accent' : 'text-muted hover:bg-raised hover:text-fg'
    }`;

  const isSettings = route.screen === 'settings';
  const historyOpen = route.screen === 'settings' && route.history;

  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-10 border-b border-line bg-bg/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="min-w-0">
            <div className="flex items-baseline gap-2">
              <h1 className="text-lg font-bold">Панель управления</h1>
              {settings ? (
                <span className="badge bg-raised font-mono text-muted">ревизия {settings.revision}</span>
              ) : null}
            </div>
            <p className="text-xs text-dim">Администратор: {me.username}</p>
          </div>
          <div className="flex items-center gap-2">
            <a className="btn-secondary" href="/">
              Weaver
            </a>
            <button type="button" className="btn-secondary" onClick={logout}>
              Выйти
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-6xl grid-cols-1 gap-6 px-4 py-6 lg:grid-cols-[240px_minmax(0,1fr)]">
        <aside className="min-w-0 space-y-4">
          <nav
            className="flex gap-2 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0"
            aria-label="Разделы админки"
          >
            <a
              href={`#/settings/${activeSection}`}
              className={navLinkClass(isSettings)}
              onClick={() => setSearch('')}
            >
              Настройки
            </a>
            <a href="#/users" className={navLinkClass(route.screen === 'users' || route.screen === 'user')}>
              Пользователи
            </a>
            <a href="#/insights" className={navLinkClass(route.screen === 'insights')}>
              Аналитика
            </a>
            <a href="#/taste" className={navLinkClass(route.screen === 'taste' || route.screen === 'track')}>
              Веса песен
            </a>
            <a href="#/storage" className={navLinkClass(route.screen === 'storage')}>
              Хранилище
            </a>
            <a href="#/diagnostics" className={navLinkClass(route.screen === 'diagnostics')}>
              Диагностика
            </a>
            <a href="#/oidc" className={navLinkClass(route.screen === 'oidc')}>
              OIDC-провайдеры
            </a>
          </nav>

          {isSettings ? (
            <nav
              className="flex gap-2 overflow-x-auto border-t border-line pt-3 lg:flex-col lg:overflow-visible"
              aria-label="Разделы настроек"
            >
              {sections.map((section) => (
                <a
                  key={section.id}
                  href={`#/settings/${section.id}`}
                  className={`flex shrink-0 items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm transition-colors ${
                    !historyOpen && activeSection === section.id
                      ? 'bg-raised font-semibold text-fg'
                      : 'text-muted hover:bg-raised hover:text-fg'
                  }`}
                  onClick={() => setSearch('')}
                >
                  <span className="whitespace-nowrap">{section.title}</span>
                  <span className="badge bg-bg font-mono text-dim">{sectionCounts.get(section.id) ?? 0}</span>
                </a>
              ))}
              <a
                href="#/settings/history"
                className={`flex shrink-0 items-center rounded-lg px-3 py-2 text-sm transition-colors ${
                  historyOpen ? 'bg-raised font-semibold text-fg' : 'text-muted hover:bg-raised hover:text-fg'
                }`}
              >
                История и откат
              </a>
            </nav>
          ) : null}
        </aside>

        <section className="min-w-0">
          {route.screen === 'users' ? <UsersPage onUnauthorized={() => setMe(null)} /> : null}
          {route.screen === 'user' ? (
            <UserDetailPage
              id={route.id}
              tab={route.tab}
              onUnauthorized={() => setMe(null)}
            />
          ) : null}
          {route.screen === 'oidc' ? (
            <OidcPage onUnauthorized={() => setMe(null)} publicHubUrl={me.public_hub_url ?? ''} />
          ) : null}
          {route.screen === 'insights' ? <InsightsOverviewPage /> : null}
          {route.screen === 'taste' ? <TasteMatrixPage /> : null}
          {route.screen === 'track' ? (
            <TrackWeightPage key={`${route.id}:${route.query.get('key') ?? ''}`} userId={route.id} />
          ) : null}
          {route.screen === 'mix' ? <MixDetailPage key={route.id} id={route.id} /> : null}
          {route.screen === 'wave' ? <WaveDetailPage key={route.sid} sid={route.sid} /> : null}
          {route.screen === 'storage' ? (
            <StoragePage query={route.query} onUnauthorized={() => setMe(null)} />
          ) : null}
          {route.screen === 'diagnostics' ? <DiagnosticsPage onUnauthorized={() => setMe(null)} /> : null}

          {isSettings ? (
            <div className="space-y-4">
              {loadError ? (
                <Banner kind="error">
                  {loadError}
                  <button type="button" className="ml-2 underline" onClick={() => void loadAll()}>
                    Повторить
                  </button>
                </Banner>
              ) : null}
              {mutationError ? <Banner kind="error">{mutationError}</Banner> : null}
              {notice ? <Banner kind="notice">{notice}</Banner> : null}

              {loading && !settings ? (
                <div className="flex justify-center py-10">
                  <Spinner />
                </div>
              ) : null}

              {settings ? (
                <>
                  {!historyOpen ? (
                    <div className="space-y-3">
                      <div>
                        <h2 className="text-xl font-bold">
                          {sectionTitles.get(activeSection) ?? activeSection}
                        </h2>
                        <p className="text-sm text-muted">
                          Настройки раздела применяются по правилам пометки «после перезапуска».
                        </p>
                      </div>
                      <label className="block">
                        <span className="mb-1 block text-sm text-muted">Поиск по настройкам</span>
                        <div className="flex gap-2">
                          <input
                            className="input min-w-0 flex-1"
                            type="search"
                            value={search}
                            onChange={(event) => setSearch(event.target.value)}
                            placeholder="Название, описание, ключ, группа или раздел"
                            aria-label="Поиск по настройкам"
                          />
                          {search.trim() ? (
                            <button type="button" className="btn-secondary shrink-0" onClick={() => setSearch('')}>
                              Очистить
                            </button>
                          ) : null}
                        </div>
                      </label>
                    </div>
                  ) : (
                    <div>
                      <h2 className="text-xl font-bold">История и откат</h2>
                      <p className="text-sm text-muted">Аудит изменений настроек и возврат к предыдущей ревизии.</p>
                    </div>
                  )}

                  <div className="rounded-xl border border-line bg-surface p-4">
                    <label className="block">
                      <span className="mb-1 block text-sm text-muted">Комментарий к изменению (необязательно)</span>
                      <input
                        className="input"
                        maxLength={500}
                        value={comment}
                        onChange={(event) => setComment(event.target.value)}
                        placeholder="Зачем меняются настройки"
                        disabled={busy}
                      />
                    </label>
                    <p className="mt-2 text-xs text-dim">
                      Комментарий попадёт в историю изменений. Значения применяются сразу; настройки с пометкой
                      «после перезапуска Hub» начнут действовать после перезапуска.
                    </p>
                  </div>

                  {historyOpen ? (
                    <HistoryPanel
                      history={history}
                      revision={settings.revision}
                      busy={busy}
                      hasMore={historyHasMore}
                      loadingMore={loadingMore}
                      onRollback={(toRevision) => void rollback(toRevision)}
                      onLoadMore={() => void loadMore()}
                    />
                  ) : needle ? (
                    <div className="space-y-5">
                      <p className="text-sm text-muted">Найдено {searchCount}</p>
                      {searchGroups.length === 0 ? (
                        <p className="rounded-xl border border-line bg-surface p-4 text-sm text-muted">
                          Ничего не найдено. Измените запрос или очистите поиск, чтобы вернуться к разделу.
                        </p>
                      ) : (
                        searchGroups.map((group) => (
                          <div key={group.section} className="space-y-3">
                            <h3 className="text-lg font-bold">
                              {group.title}{' '}
                              <span className="text-sm font-normal text-muted">({group.items.length})</span>
                            </h3>
                            {group.items.map((setting) => (
                              <SettingCard
                                key={setting.key}
                                setting={setting}
                                busy={busy}
                                onSave={(key, value, reset) => void saveSetting(key, value, reset)}
                              />
                            ))}
                          </div>
                        ))
                      )}
                    </div>
                  ) : (
                    <div className="space-y-6">
                      {sectionGroups.length === 0 ? (
                        <p className="text-sm text-dim">В этом разделе пока нет настроек.</p>
                      ) : null}
                      {sectionGroups.map(([group, items]) => (
                        <section key={group}>
                          <h3 className="mb-2 text-base font-bold">{GROUP_TITLES[group] ?? group}</h3>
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
                  )}
                </>
              ) : null}
            </div>
          ) : null}
        </section>
      </main>
    </div>
  );
}


class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return (
        <div style={{ maxWidth: 520, margin: '4rem auto', padding: '0 1rem', textAlign: 'center' }}>
          <h1 style={{ fontSize: '1.25rem', marginBottom: '0.75rem' }}>Не удалось открыть раздел</h1>
          <p style={{ marginBottom: '1rem', opacity: 0.8 }}>
            Произошла ошибка при отображении страницы. Вернитесь к настройкам и попробуйте снова.
          </p>
          <button
            type="button"
            onClick={() => {
              window.location.hash = '#/settings';
              this.setState({ failed: false });
            }}
          >
            Вернуться к настройкам
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export function App() {
  return (
    <ErrorBoundary>
      <AppInner />
    </ErrorBoundary>
  );
}
