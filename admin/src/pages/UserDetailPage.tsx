import { useCallback, useEffect, useState } from 'react';
import { ApiError, api, errorMessage } from '../api/client';
import type {
  AdminUserDetailOut,
  InsightsListeningOut,
  InsightsMapOut,
  InsightsMixOut,
  InsightsMixRow,
  InsightsTasteOut,
  InsightsTasteTracksOut,
  InsightsWaveOut,
  InsightsWavesOut,
} from '../api/types';
import { Banner, Spinner } from '../components/ui';
import { fmtDate, fmtNum, fmtUsd, fmtWhen, mapReasonLabel, plural } from '../format';
import { USER_TABS, userHash, type UserTab } from '../router';

interface Props {
  id: number;
  tab: UserTab;
  onUnauthorized: () => void;
}

function useAuthError(onUnauthorized: () => void) {
  return useCallback(
    (err: unknown): string => {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return 'Требуется вход';
      }
      return errorMessage(err);
    },
    [onUnauthorized],
  );
}

export function UserDetailPage({ id, tab, onUnauthorized }: Props) {
  const [user, setUser] = useState<AdminUserDetailOut>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const messageOf = useAuthError(onUnauthorized);

  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      setUser(await api.adminUser(id));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      if (err instanceof ApiError && err.status === 404) {
        setError('Нет такого пользователя');
        return;
      }
      setError(messageOf(err));
    } finally {
      setLoading(false);
    }
  }, [id, onUnauthorized, messageOf]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-5">
      <div>
        <a href="#/users" className="text-sm text-muted hover:text-fg">
          ← Все пользователи
        </a>
        <h2 className="mt-1 text-xl font-bold">{user?.username ?? 'Пользователь'}</h2>
        {user?.name && user.name !== user.username ? <p className="text-sm text-muted">{user.name}</p> : null}
      </div>

      <nav className="flex gap-1 overflow-x-auto border-b border-line pb-2" aria-label="Вкладки пользователя">
        {USER_TABS.map((item) => (
          <a
            key={item.value}
            href={userHash(id, item.value)}
            className={`shrink-0 rounded-lg px-3 py-1.5 text-sm transition-colors ${
              tab === item.value ? 'bg-accent text-on-accent' : 'bg-raised text-muted hover:text-fg'
            }`}
          >
            {item.label}
          </a>
        ))}
      </nav>

      {tab === 'overview' ? (
        <>
          {error ? (
            <Banner kind="error">
              {error}
              <button type="button" className="ml-2 underline" onClick={() => void load()}>
                Повторить
              </button>
            </Banner>
          ) : null}
          {loading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : user ? (
            <Overview user={user} />
          ) : null}
        </>
      ) : tab === 'listening' ? (
        <ListeningTab id={id} messageOf={messageOf} />
      ) : tab === 'taste' ? (
        <TasteTab id={id} messageOf={messageOf} />
      ) : tab === 'map' ? (
        <MapTab id={id} messageOf={messageOf} />
      ) : tab === 'mixes' ? (
        <MixesTab id={id} messageOf={messageOf} />
      ) : (
        <WavesTab id={id} messageOf={messageOf} />
      )}
    </div>
  );
}

function Overview({ user }: { user: AdminUserDetailOut }) {
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="ИИ за 30 дней" value={fmtUsd(user.ai_cost_30d_usd)} />
        <Stat label="ИИ всего" value={fmtUsd(user.ai_cost_usd)} />
        <Stat label="Запросов к ИИ" value={fmtNum(user.ai_requests)} />
        <Stat label="Скачано" value={fmtNum(user.downloads_done)} />
        <Stat label="В библиотеке" value={fmtNum(user.tracks_added)} />
        <Stat label="Своих файлов" value={fmtNum(user.uploads)} />
        <Stat label="♥ понравилось" value={user.starred_songs == null ? '—' : fmtNum(user.starred_songs)} />
        <Stat label="Плейлистов" value={user.playlists == null ? '—' : fmtNum(user.playlists)} />
      </div>

      <section>
        <h3 className="mb-2 text-lg font-bold">Аккаунт</h3>
        <dl className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
          <Row k="Роль" v={user.is_admin ? 'Администратор' : 'Пользователь'} />
          <Row k="Приглашение" v={user.invite_note ?? (user.email ? 'нет, по почте' : '—')} />
          {user.email ? <Row k="Почта" v={user.email} /> : null}
          <Row k="Аккаунт в Хабе с" v={fmtDate(user.created_at)} />
          <Row k="Последний раз в Хабе" v={fmtWhen(user.last_seen_at) || '—'} />
          <Row k="Google" v={user.google_email || 'не привязан'} />
          <Row k="Последний запрос к ИИ" v={fmtWhen(user.ai_last_at) || '—'} />
        </dl>
      </section>

      {user.ai_months.length > 0 ? (
        <section>
          <h3 className="mb-2 text-lg font-bold">ИИ по месяцам</h3>
          <dl className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
            {user.ai_months.map((month) => (
              <Row
                key={month.month}
                k={month.month}
                v={`${fmtUsd(month.cost_usd)} · ${month.requests} ${plural(month.requests, ['запрос', 'запроса', 'запросов'])}`}
              />
            ))}
          </dl>
        </section>
      ) : null}

      {user.ai_recent.length > 0 ? (
        <section>
          <h3 className="mb-2 text-lg font-bold">Последние запросы к ИИ</h3>
          <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
            {user.ai_recent.map((row, index) => (
              <li key={index} className="flex items-center gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                <span className="min-w-0 flex-1">
                  <span className="block">{row.kind}</span>
                  <span className="block text-xs text-muted">
                    {fmtWhen(row.created_at)} · {fmtNum(row.tokens_in + row.tokens_out)} токенов
                  </span>
                </span>
                <span className="shrink-0 font-semibold">{fmtUsd(row.cost_usd)}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {user.recent_downloads.length > 0 ? (
        <section>
          <h3 className="mb-2 text-lg font-bold">Последние загрузки</h3>
          <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
            {user.recent_downloads.map((row, index) => (
              <li key={index} className="flex items-center gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{row.title || '—'}</span>
                  <span className="block truncate text-xs text-muted">
                    {row.artist} · {fmtWhen(row.created_at)}
                  </span>
                </span>
                <span className="shrink-0 text-xs text-muted">{row.status}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-surface px-3 py-2">
      <div className="truncate font-semibold">{value}</div>
      <div className="truncate text-xs text-muted">{label}</div>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex min-h-10 items-center gap-3 border-b border-line/60 px-4 py-2 last:border-0">
      <dt className="flex-1 text-muted">{k}</dt>
      <dd className="min-w-0 truncate text-right">{v}</dd>
    </div>
  );
}

function DataState({
  loading,
  error,
  onRetry,
  children,
}: {
  loading: boolean;
  error?: string;
  onRetry: () => void;
  children: React.ReactNode;
}) {
  if (loading) {
    return (
      <div className="flex justify-center py-8">
        <Spinner />
      </div>
    );
  }
  if (error) {
    return (
      <Banner kind="error">
        {error}
        <button type="button" className="ml-2 underline" onClick={onRetry}>
          Повторить
        </button>
      </Banner>
    );
  }
  return <>{children}</>;
}

function ListeningTab({ id, messageOf }: { id: number; messageOf: (err: unknown) => string }) {
  const [data, setData] = useState<InsightsListeningOut>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      setData(await api.getUserListening(id));
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setLoading(false);
    }
  }, [id, messageOf]);
  useEffect(() => {
    void load();
  }, [load]);

  return (
    <DataState loading={loading} error={error} onRetry={() => void load()}>
      {data ? (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Прослушиваний" value={fmtNum(data.totals.counted_listens)} />
            <Stat label="Начато" value={fmtNum(data.totals.starts)} />
            <Stat label="Дослушано" value={fmtNum(data.totals.finished)} />
            <Stat label="Активных дней" value={fmtNum(data.totals.active_days)} />
          </div>
          <section>
            <h3 className="mb-2 text-lg font-bold">Топ песен</h3>
            {data.top_tracks.length === 0 ? (
              <p className="text-sm text-dim">Данных нет.</p>
            ) : (
              <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
                {data.top_tracks.map((track, index) => (
                  <li key={track.key ?? index} className="flex gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                    <span className="min-w-0 flex-1 truncate">
                      {track.artist} — {track.title}
                    </span>
                    <span className="shrink-0 text-muted">{fmtNum(track.heard)}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section>
            <h3 className="mb-2 text-lg font-bold">Топ исполнителей</h3>
            {data.top_artists.length === 0 ? (
              <p className="text-sm text-dim">Данных нет.</p>
            ) : (
              <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
                {data.top_artists.map((artist) => (
                  <li key={artist.artist} className="flex gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                    <span className="min-w-0 flex-1 truncate">{artist.artist}</span>
                    <span className="shrink-0 text-muted">{fmtNum(artist.heard)}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section>
            <h3 className="mb-2 text-lg font-bold">Источники</h3>
            <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
              {data.by_source.map((source) => (
                <li key={source.source} className="flex gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                  <span className="min-w-0 flex-1">{source.source}</span>
                  <span className="shrink-0 text-muted">
                    {fmtNum(source.heard)} из {fmtNum(source.starts)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      ) : null}
    </DataState>
  );
}

function TasteTab({ id, messageOf }: { id: number; messageOf: (err: unknown) => string }) {
  const [data, setData] = useState<InsightsTasteOut>();
  const [tracks, setTracks] = useState<InsightsTasteTracksOut>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      const [taste, rows] = await Promise.all([
        api.getUserTaste(id, 'v2'),
        api.getUserTasteTracks(id, { model: 'v2', limit: 50, sort: 's' }),
      ]);
      setData(taste);
      setTracks(rows);
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setLoading(false);
    }
  }, [id, messageOf]);
  useEffect(() => {
    void load();
  }, [load]);

  return (
    <DataState loading={loading} error={error} onRetry={() => void load()}>
      {data ? (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Модель" value={data.model} />
            <Stat label="Треков" value={fmtNum(data.counts.total)} />
            <Stat label="Положительных" value={fmtNum(data.counts.positive)} />
            <Stat label="Отрицательных" value={fmtNum(data.counts.negative)} />
          </div>
          {data.model_note ? <Banner kind="notice">{data.model_note}</Banner> : null}
          {data.facets == null ? (
            <Banner kind="warning">Грани вкуса недоступны: звуковой признак выключен или недоступен.</Banner>
          ) : (
            <section>
              <h3 className="mb-2 text-lg font-bold">Грани вкуса</h3>
              <ul className="space-y-1 rounded-xl border border-line bg-surface p-4 text-sm">
                {data.facets.map((facet) => (
                  <li key={facet.id} className="flex gap-3">
                    <span className="w-12 shrink-0 tabular-nums">{Math.round(facet.weight * 100)} %</span>
                    <span className="min-w-0 flex-1 truncate">{facet.artists.join(', ') || 'без имени'}</span>
                    <span className="shrink-0 text-muted">{facet.size}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section>
            <h3 className="mb-2 text-lg font-bold">Топ исполнителей</h3>
            <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
              {data.top_artists.slice(0, 20).map((artist) => (
                <li key={artist.key} className="flex gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                  <span className="min-w-0 flex-1 truncate">{artist.name}</span>
                  <span className="shrink-0 text-muted">{artist.score.toFixed(2)}</span>
                </li>
              ))}
            </ul>
          </section>
          {tracks && tracks.rows.length > 0 ? (
            <section>
              <h3 className="mb-2 text-lg font-bold">Треки ({tracks.total})</h3>
              <ul className="overflow-hidden rounded-xl border border-line bg-surface text-sm">
                {tracks.rows.map((row, index) => (
                  <li key={row.key ?? index} className="flex gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                    <span className="min-w-0 flex-1 truncate">
                      {row.artist} — {row.title}
                    </span>
                    <span className="shrink-0 tabular-nums text-muted">{row.s.toFixed(2)}</span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {data.limitations.length > 0 ? <Banner kind="notice">Ограничения расчёта: {data.limitations.join('; ')}</Banner> : null}
        </div>
      ) : null}
    </DataState>
  );
}

function MapTab({ id, messageOf }: { id: number; messageOf: (err: unknown) => string }) {
  const [data, setData] = useState<InsightsMapOut>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      setData(await api.getUserMap(id));
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setLoading(false);
    }
  }, [id, messageOf]);
  useEffect(() => {
    void load();
  }, [load]);

  return (
    <DataState loading={loading} error={error} onRetry={() => void load()}>
      {data ? (
        !data.available ? (
          <Banner kind="warning">{mapReasonLabel(data.reason)}</Banner>
        ) : (
          <div className="space-y-4">
            <p className="text-xs text-muted">
              Точек: {data.points.length} · без звука: {data.missing.length}
              {data.truncated ? ' · показаны не все песни профиля' : ''}
            </p>
            <TasteMapSvg data={data} />
            <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
              {data.facets.map((facet) => (
                <li key={facet.id}>
                  {Math.round(facet.weight * 100)} % {facet.artists.join(', ') || 'грань'}
                </li>
              ))}
            </ul>
            {data.missing.length > 0 ? (
              <details className="rounded-xl border border-line bg-surface p-3 text-sm">
                <summary className="cursor-pointer font-semibold">Без звукового вектора: {data.missing.length}</summary>
                <ul className="mt-2 space-y-1 text-muted">
                  {data.missing.map((item) => (
                    <li key={item.key} className="truncate">
                      {item.artist} — {item.title}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </div>
        )
      ) : null}
    </DataState>
  );
}

function TasteMapSvg({ data }: { data: InsightsMapOut }) {
  const width = 640;
  const height = 420;
  const pad = 24;
  const points = data.points;
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  const minX = Math.min(...xs, -1);
  const maxX = Math.max(...xs, 1);
  const minY = Math.min(...ys, -1);
  const maxY = Math.max(...ys, 1);
  const sx = (x: number) => pad + ((x - minX) / (maxX - minX || 1)) * (width - pad * 2);
  const sy = (y: number) => height - pad - ((y - minY) / (maxY - minY || 1)) * (height - pad * 2);
  const color = (index: number) => `hsl(${(index * 67) % 360} 65% 58%)`;
  const facetRank = new Map(data.facets.map((facet, index) => [facet.id, facet.color_index ?? index]));
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="h-auto w-full rounded-xl border border-line bg-surface"
      role="img"
      aria-label="Карта вкуса"
    >
      {points.map((point) => {
        const rank = point.facet_id ? facetRank.get(point.facet_id) : undefined;
        const radius = point.s == null ? 3 : Math.min(10, 3 + 2.2 * Math.sqrt(Math.abs(point.s)));
        return (
          <circle
            key={point.key}
            cx={sx(point.x)}
            cy={sy(point.y)}
            r={radius}
            fill={rank == null ? '#6e6e6e' : color(rank)}
            fillOpacity={0.8}
            stroke={point.disliked ? '#f26b63' : point.seed ? '#f2b84b' : 'none'}
            strokeWidth={point.disliked || point.seed ? 1.5 : 0}
          >
            <title>
              {point.artist} — {point.title}
              {point.s == null ? '' : ` · вес ${point.s.toFixed(2)}`}
            </title>
          </circle>
        );
      })}
    </svg>
  );
}

function MixesTab({ id, messageOf }: { id: number; messageOf: (err: unknown) => string }) {
  const [rows, setRows] = useState<InsightsMixRow[]>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [selected, setSelected] = useState<InsightsMixOut>();
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string>();
  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      setRows(await api.getUserMixes(id));
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setLoading(false);
    }
  }, [id, messageOf]);
  useEffect(() => {
    void load();
  }, [load]);

  const openMix = async (mixId: number) => {
    setDetailLoading(true);
    setDetailError(undefined);
    setSelected(undefined);
    try {
      setSelected(await api.getMix(mixId));
    } catch (err) {
      setDetailError(messageOf(err));
    } finally {
      setDetailLoading(false);
    }
  };

  return (
    <DataState loading={loading} error={error} onRetry={() => void load()}>
      {rows ? (
        <div className="space-y-4">
          {rows.length === 0 ? <p className="text-sm text-dim">Миксов ещё не было.</p> : null}
          <ul className="space-y-2">
            {rows.map((row) => (
              <li key={row.id}>
                <button
                  type="button"
                  className="block w-full rounded-xl border border-line bg-surface p-3 text-left hover:bg-hover/40"
                  onClick={() => void openMix(row.id)}
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="min-w-0 truncate font-semibold">{row.title}</span>
                    <span className="shrink-0 text-xs text-muted">{fmtDate(row.created_at)}</span>
                  </span>
                  <span className="block truncate text-xs text-muted">
                    {row.mode_title} · {row.status === 'active' ? 'действует' : 'закрыт'} · запусков {row.launches} · прослушано {row.heard} из {row.size}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {detailLoading ? (
            <div className="flex justify-center py-4">
              <Spinner />
            </div>
          ) : null}
          {detailError ? <Banner kind="error">{detailError}</Banner> : null}
          {selected ? (
            <section className="rounded-xl border border-line bg-surface p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-lg font-bold">{selected.title}</h3>
                  {selected.description ? <p className="mt-1 text-sm text-muted">{selected.description}</p> : null}
                </div>
                <button type="button" className="btn-secondary" onClick={() => setSelected(undefined)}>
                  Закрыть
                </button>
              </div>
              <p className="mt-2 text-sm text-muted">
                {fmtWhen(selected.created_at)} · {selected.mode_title} · {selected.status}
                {selected.taste_model ? ` · вкус ${selected.taste_model}` : ''} · артистов {selected.artists}
              </p>
              <h4 className="mt-4 font-semibold">Песни ({selected.items.length})</h4>
              <ul className="mt-2 divide-y divide-line/60 text-sm">
                {selected.items.slice(0, 100).map((item, index) => (
                  <li key={index} className="flex gap-3 py-1.5">
                    <span className="w-6 shrink-0 text-muted">{String(item.position ?? index + 1)}</span>
                    <span className="min-w-0 flex-1 truncate">
                      {item.artist} — {item.title}
                    </span>
                    <span className="shrink-0 text-xs text-muted">
                      {String(item.outcome ?? item.state ?? '')}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      ) : null}
    </DataState>
  );
}

function WavesTab({ id, messageOf }: { id: number; messageOf: (err: unknown) => string }) {
  const [data, setData] = useState<InsightsWavesOut>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [selected, setSelected] = useState<InsightsWaveOut>();
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string>();
  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      setData(await api.getUserWaves(id, { limit: 50 }));
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setLoading(false);
    }
  }, [id, messageOf]);
  useEffect(() => {
    void load();
  }, [load]);

  const openWave = async (sessionId: string) => {
    setDetailLoading(true);
    setDetailError(undefined);
    setSelected(undefined);
    try {
      setSelected(await api.getWave(sessionId));
    } catch (err) {
      setDetailError(messageOf(err));
    } finally {
      setDetailLoading(false);
    }
  };

  return (
    <DataState loading={loading} error={error} onRetry={() => void load()}>
      {data ? (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Запусков" value={fmtNum(data.launches)} />
            <Stat label="Перезапусков" value={fmtNum(data.restarts)} />
            <Stat label="Сессий" value={fmtNum(data.total)} />
          </div>
          {data.rows.length === 0 ? <p className="text-sm text-dim">Волну не запускали.</p> : null}
          <ul className="space-y-2">
            {data.rows.map((row) => (
              <li key={row.session_id}>
                <button
                  type="button"
                  className="block w-full rounded-xl border border-line bg-surface p-3 text-left hover:bg-hover/40"
                  onClick={() => void openWave(row.session_id)}
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="min-w-0 truncate font-semibold">
                      {fmtWhen(row.created_at)} · {row.restart ? 'перезапуск' : row.origin ?? 'запуск'}
                    </span>
                    <span className="shrink-0 text-xs text-muted">{row.seed_kind}</span>
                  </span>
                  <span className="block truncate text-xs text-muted">
                    начато {row.started} · прослушано {row.heard} · ранних пропусков {row.early_skips}
                    {row.likes ? ` · ♥${row.likes}` : ''}
                    {row.dislikes ? ` · 👎${row.dislikes}` : ''}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {detailLoading ? (
            <div className="flex justify-center py-4">
              <Spinner />
            </div>
          ) : null}
          {detailError ? <Banner kind="error">{detailError}</Banner> : null}
          {selected ? (
            <section className="rounded-xl border border-line bg-surface p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-lg font-bold">Сессия волны</h3>
                  <p className="mt-1 text-sm text-muted">
                    {fmtWhen(selected.created_at)} · {selected.seed_kind}
                    {selected.client ? ` · ${selected.client}` : ''}
                  </p>
                </div>
                <button type="button" className="btn-secondary" onClick={() => setSelected(undefined)}>
                  Закрыть
                </button>
              </div>
              <p className="mt-2 text-sm text-muted">
                выдано {selected.handed ?? '—'} · начато {selected.started} · прослушано {selected.heard} · дослушано{' '}
                {selected.finished} · ранних пропусков {selected.early_skips}
              </p>
              <h4 className="mt-4 font-semibold">Выданные треки ({selected.items.length})</h4>
              <ul className="mt-2 divide-y divide-line/60 text-sm">
                {selected.items.slice(0, 100).map((item, index) => (
                  <li key={index} className="flex gap-3 py-1.5">
                    <span className="w-6 shrink-0 text-muted">{String(item.position ?? index + 1)}</span>
                    <span className="min-w-0 flex-1 truncate">
                      {item.artist} — {item.title}
                    </span>
                    <span className="shrink-0 text-xs text-muted">{String(item.outcome ?? '')}</span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      ) : null}
    </DataState>
  );
}
