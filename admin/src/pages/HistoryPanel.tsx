import type { AdminSettingsHistoryOut } from '../api/types';
import { ACTION_TITLES, formatDate, formatValue } from '../format';

interface Props {
  history: AdminSettingsHistoryOut[];
  revision: number;
  busy: boolean;
  hasMore: boolean;
  loadingMore: boolean;
  onRollback: (toRevision: number) => void;
  onLoadMore: () => void;
}

export function HistoryPanel({ history, revision, busy, hasMore, loadingMore, onRollback, onLoadMore }: Props) {
  const rollback = (entry: AdminSettingsHistoryOut) => {
    const label = `Откатить настройки к состоянию после ревизии ${entry.revision}? Все изменения новее неё будут отменены новой ревизией.`;
    if (!window.confirm(label)) return;
    onRollback(entry.revision);
  };

  return (
    <section className="mt-10" id="history">
      <h2 className="text-xl font-bold">История изменений</h2>
      <p className="mt-1 text-sm text-muted">
        Записи аудита не удаляются и не переписываются. Откат создаёт новую ревизию.
      </p>
      {history.length === 0 ? (
        <p className="mt-4 text-sm text-dim">Изменений ещё не было.</p>
      ) : (
        <div className="mt-4 space-y-3">
          {history.map((entry) => {
            const canRollback = entry.revision < revision;
            return (
              <article key={entry.revision} className="rounded-xl border border-line bg-surface p-4">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold">Ревизия {entry.revision}</span>
                      <span className="badge bg-raised text-muted">{ACTION_TITLES[entry.action] ?? entry.action}</span>
                    </div>
                    <div className="mt-1 text-xs text-dim">
                      {formatDate(entry.created_at)} — {entry.actor.username}
                    </div>
                    {entry.comment ? <p className="mt-2 text-sm text-fg">{entry.comment}</p> : null}
                  </div>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={busy || !canRollback}
                    title={canRollback ? undefined : 'Нельзя откатиться к текущей ревизии'}
                    onClick={() => rollback(entry)}
                  >
                    Откатиться
                  </button>
                </div>
                {entry.changes.length > 0 ? (
                  <ul className="mt-3 space-y-1 border-t border-line pt-3 text-xs">
                    {entry.changes.map((change) => (
                      <li key={change.key} className="break-words">
                        <span className="font-mono text-muted">{change.key}</span>:{' '}
                        <span className="font-mono text-fg">{formatValue(change.old_value)}</span>
                        {' → '}
                        <span className="font-mono text-accent">{formatValue(change.new_value)}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </article>
            );
          })}
          {hasMore ? (
            <button type="button" className="btn-secondary" onClick={onLoadMore} disabled={loadingMore}>
              {loadingMore ? 'Загрузка…' : 'Показать ещё'}
            </button>
          ) : null}
        </div>
      )}
    </section>
  );
}
