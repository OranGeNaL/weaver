import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError, api, errorMessage } from '../api/client';
import type { AdminUserOut, AdminUsersOut, InviteOut } from '../api/types';
import { Banner, Spinner } from '../components/ui';
import { fmtDate, fmtUsd, fmtWhen, inviteStatusLabel, plural } from '../format';
import { userHash } from '../router';

const DAYS = [
  { value: '1', label: '1 день' },
  { value: '7', label: '7 дней' },
  { value: '30', label: '30 дней' },
];

interface Props {
  onUnauthorized: () => void;
}

export function UsersPage({ onUnauthorized }: Props) {
  const [users, setUsers] = useState<AdminUsersOut>();
  const [invites, setInvites] = useState<InviteOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [mutationError, setMutationError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [days, setDays] = useState('7');
  const [created, setCreated] = useState<InviteOut>();

  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      const [nextUsers, nextInvites] = await Promise.all([api.adminUsers(), api.invites()]);
      setUsers(nextUsers);
      setInvites(nextInvites);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized]);

  useEffect(() => {
    void load();
  }, [load]);

  const createInvite = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setMutationError(undefined);
    setNotice(undefined);
    try {
      const invite = await api.createInvite({ note: note.trim(), days: Number(days) });
      setInvites((current) => [invite, ...current]);
      setCreated(invite);
      setNote('');
      setNotice(`Приглашение ${invite.code} создано`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setMutationError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const copyCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setNotice(`Код ${code} скопирован`);
    } catch {
      setNotice(`Код ${code}: скопируйте вручную`);
    }
  };

  const revoke = async (invite: InviteOut) => {
    if (!window.confirm(`Отозвать приглашение ${invite.code}? Код перестанет действовать.`)) return;
    setBusy(true);
    setMutationError(undefined);
    setNotice(undefined);
    try {
      await api.deleteInvite(invite.id);
      setInvites((current) => current.filter((item) => item.id !== invite.id));
      if (created?.id === invite.id) setCreated(undefined);
      setNotice(`Приглашение ${invite.code} отозвано`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      if (err instanceof ApiError && err.status === 409) {
        setMutationError('Приглашение уже использовано');
        void load();
        return;
      }
      setMutationError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const activeInvites = invites.filter((invite) => invite.status === 'active');
  const pastInvites = invites.filter((invite) => invite.status !== 'active');

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xl font-bold">Пользователи</h2>
          <p className="text-sm text-muted">Список аккаунтов, приглашения и сводная статистика.</p>
        </div>
        <button type="button" className="btn-secondary" onClick={() => void load()} disabled={loading}>
          Обновить
        </button>
      </div>

      {error ? (
        <Banner kind="error">
          {error}
          <button type="button" className="ml-2 underline" onClick={() => void load()}>
            Повторить
          </button>
        </Banner>
      ) : null}
      {mutationError ? <Banner kind="error">{mutationError}</Banner> : null}
      {notice ? <Banner kind="notice">{notice}</Banner> : null}

      {loading && !users ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : null}

      {users ? (
        <div className="grid grid-cols-3 gap-2">
          <Tile label="ИИ за 30 дней" value={fmtUsd(users.ai_cost_30d_usd)} />
          <Tile label="ИИ всего" value={fmtUsd(users.ai_cost_usd)} />
          <Tile label="Песен в библиотеке" value={String(users.library_tracks)} />
        </div>
      ) : null}

      <section className="rounded-xl border border-line bg-surface p-4">
        <h3 className="text-lg font-bold">Приглашения</h3>
        <p className="mt-1 text-xs text-muted">
          Новый пользователь входит по одноразовому коду приглашения. Коды используются для регистрации.
        </p>
        <form className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end" onSubmit={createInvite}>
          <label className="min-w-0 flex-1">
            <span className="mb-1 block text-xs text-muted">Заметка</span>
            <input
              className="input"
              maxLength={128}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Кому выдан код"
              disabled={busy}
            />
          </label>
          <label className="sm:w-36">
            <span className="mb-1 block text-xs text-muted">Срок действия</span>
            <select className="input" value={days} onChange={(event) => setDays(event.target.value)} disabled={busy}>
              {DAYS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" className="btn-primary" disabled={busy}>
            Создать приглашение
          </button>
        </form>

        {created ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-accent/40 bg-accent/10 p-3">
            <span className="text-sm text-muted">Код приглашения:</span>
            <span className="font-mono text-lg font-bold tracking-wider">{created.code}</span>
            <button type="button" className="btn-secondary" onClick={() => void copyCode(created.code)}>
              Копировать
            </button>
            <button type="button" className="btn-secondary" onClick={() => setCreated(undefined)}>
              Скрыть
            </button>
          </div>
        ) : null}

        <div className="mt-4 space-y-4">
          <div>
            <h4 className="text-sm font-semibold text-muted">Активные ({activeInvites.length})</h4>
            {activeInvites.length === 0 ? (
              <p className="mt-1 text-sm text-dim">Активных приглашений нет.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {activeInvites.map((invite) => (
                  <li
                    key={invite.id}
                    className="flex flex-col gap-2 rounded-lg border border-line bg-raised/40 p-3 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0">
                      <button
                        type="button"
                        className="font-mono text-base font-semibold tracking-wider hover:text-accent"
                        onClick={() => setCreated(invite)}
                        title="Показать и скопировать код"
                      >
                        {invite.code}
                      </button>
                      <div className="truncate text-xs text-muted">
                        {invite.note || 'без заметки'} · до {fmtDate(invite.expires_at)}
                      </div>
                    </div>
                    <div className="flex shrink-0 gap-2">
                      <button type="button" className="btn-secondary" onClick={() => setCreated(invite)}>
                        Показать
                      </button>
                      <button type="button" className="btn-danger" onClick={() => void revoke(invite)} disabled={busy}>
                        Отозвать
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h4 className="text-sm font-semibold text-muted">Прошлые ({pastInvites.length})</h4>
            {pastInvites.length === 0 ? (
              <p className="mt-1 text-sm text-dim">Прошлых приглашений нет.</p>
            ) : (
              <ul className="mt-2 space-y-1 text-sm">
                {pastInvites.map((invite) => (
                  <li key={invite.id} className="flex flex-wrap items-baseline gap-x-2 text-muted">
                    <span className="font-mono line-through">{invite.code}</span>
                    <span className="badge bg-raised text-muted">{inviteStatusLabel(invite.status)}</span>
                    <span className="text-xs">
                      {invite.note ? `${invite.note} · ` : ''}
                      {invite.status === 'used'
                        ? `аккаунт ${invite.used_by ?? '—'} создан ${fmtWhen(invite.used_at)}`
                        : `истёк ${fmtDate(invite.expires_at)}`}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-lg font-bold">Аккаунты ({users?.users.length ?? 0})</h3>
        {users && users.users.length === 0 ? <p className="text-sm text-dim">Пользователей нет.</p> : null}
        <div className="space-y-2">
          {users?.users.map((user) => <UserCard key={user.id ?? user.username} user={user} />)}
        </div>
      </section>
    </div>
  );
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-surface px-3 py-2.5">
      <div className="truncate text-lg font-bold">{value}</div>
      <div className="truncate text-xs text-muted">{label}</div>
    </div>
  );
}

function Badge({ children }: { children: string }) {
  return <span className="badge shrink-0 bg-raised text-muted">{children}</span>;
}

function UserCard({ user }: { user: AdminUserOut }) {
  const badges: string[] = [];
  if (user.is_admin) badges.push('Админ');
  if (user.google_email) badges.push('Google');
  if (user.email) badges.push('почта');
  if (!user.in_hub) badges.push('только плеер');
  const body = (
    <>
      <div className="flex min-w-0 items-center gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent font-bold uppercase text-on-accent">
          {user.username.slice(0, 1)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-1.5">
            <span className="truncate font-semibold">{user.username}</span>
            {badges.map((badge) => (
              <Badge key={badge}>{badge}</Badge>
            ))}
          </span>
          <span className="block truncate text-xs text-muted">
            {[user.name && user.name !== user.username ? user.name : null, user.last_seen_at ? `был(а) ${fmtWhen(user.last_seen_at)}` : 'ещё не заходил(а)']
              .filter(Boolean)
              .join(' · ')}
          </span>
        </span>
        {user.id != null ? <span className="shrink-0 text-dim">→</span> : null}
      </div>
      <div className="mt-3 grid grid-cols-3 gap-2 text-center text-xs">
        <div className="rounded-lg bg-raised px-2 py-2">
          <div className="truncate font-semibold text-fg">{fmtUsd(user.ai_cost_usd)}</div>
          <div className="truncate text-muted">ИИ · {user.ai_requests} {plural(user.ai_requests, ['запрос', 'запроса', 'запросов'])}</div>
        </div>
        <div className="rounded-lg bg-raised px-2 py-2">
          <div className="truncate font-semibold text-fg">{user.downloads_done}</div>
          <div className="truncate text-muted">скачано песен</div>
        </div>
        <div className="rounded-lg bg-raised px-2 py-2">
          <div className="truncate font-semibold text-fg">{user.tracks_added}</div>
          <div className="truncate text-muted">в библиотеке</div>
        </div>
      </div>
    </>
  );
  return user.id != null ? (
    <a className="block rounded-xl border border-line bg-surface p-3 hover:bg-hover/40" href={userHash(user.id)}>
      {body}
    </a>
  ) : (
    <div className="rounded-xl border border-line bg-surface p-3">{body}</div>
  );
}
