import { useEffect } from 'react';
import { api } from '../api/client';
import type { AdminUserDetailOut } from '../api/types';
import { Banner, Loading, PageHeader, Segmented } from '../components/ui';
import { fmtDate, fmtNum, fmtUsd, fmtWhen, plural } from '../format';
import { setQuery } from '../lib/insights';
import { useAsync } from '../lib/hooks';
import { Link, USER_TABS, useRoute, type UserTab } from '../router';
import { ListeningTab } from './insights/Listening';
import { MapTab } from './insights/MapTab';
import { MixesTab, WavesTab } from './insights/Recs';
import { TasteTab } from './insights/Taste';

interface Props {
  id: number;
  tab: UserTab;
  onUnauthorized: () => void;
}

export function UserDetailPage({ id, tab, onUnauthorized }: Props) {
  const res = useAsync((s) => api.adminUser(id, s), [id]);
  const u = res.data;
  const active = useRoute().query.get('tab');
  const current: UserTab = USER_TABS.find((item) => item.value === active)?.value ?? tab;

  useEffect(() => {
    if (res.error) {
      const err = res.error;
      if (err.includes('Требуется вход')) onUnauthorized();
    }
  }, [res.error, onUnauthorized]);

  return (
    <div className="space-y-4">
      <PageHeader
        title={u?.username ?? 'Пользователь'}
        back="/users"
        sub={u?.name && u.name !== u.username ? u.name : undefined}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented<UserTab>
          label="Разделы пользователя"
          value={current}
          options={[...USER_TABS]}
          onChange={(v) => setQuery({ tab: v === 'overview' ? null : v })}
        />
        <div className="flex gap-3 text-sm">
          <Link to="/insights" className="text-accent hover:underline">Аналитика</Link>
          <Link to="/taste" className="text-accent hover:underline">Веса песен</Link>
        </div>
      </div>

      {res.error && current === 'overview' ? (
        <Banner kind="error">
          {res.error}
          <button type="button" className="ml-2 underline" onClick={() => res.reload()}>
            Повторить
          </button>
        </Banner>
      ) : null}

      {current === 'listening' ? (
        <ListeningTab userId={id} />
      ) : current === 'taste' ? (
        <TasteTab userId={id} />
      ) : current === 'map' ? (
        <MapTab userId={id} />
      ) : current === 'mixes' ? (
        <MixesTab userId={id} />
      ) : current === 'waves' ? (
        <WavesTab userId={id} />
      ) : res.loading ? (
        <Loading />
      ) : u ? (
        <Overview user={u} />
      ) : null}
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
