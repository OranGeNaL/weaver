import type { ReactNode } from 'react';

export function Spinner() {
  return (
    <span
      className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-line border-t-accent"
      aria-label="Загрузка"
    />
  );
}

export function Banner({ kind, children }: { kind: 'error' | 'notice' | 'warning'; children: ReactNode }) {
  const styles =
    kind === 'error'
      ? 'border-danger/40 bg-danger/10 text-danger'
      : kind === 'warning'
        ? 'border-warn/40 bg-warn/10 text-warn'
        : 'border-accent/40 bg-accent/10 text-accent';
  return <div className={`rounded-xl border px-4 py-3 text-sm ${styles}`}>{children}</div>;
}

export function SourceBadge({ source }: { source: string }) {
  const style =
    source === 'override'
      ? 'bg-accent/15 text-accent'
      : source === 'config'
        ? 'bg-info/15 text-info'
        : 'bg-raised text-muted';
  return <span className={`badge ${style}`}>{sourceLabel(source)}</span>;
}

function sourceLabel(source: string): string {
  if (source === 'override') return 'изменено';
  if (source === 'config') return 'config.yaml';
  return 'по умолчанию';
}

export function AppliesBadge({ applies }: { applies: string }) {
  if (applies !== 'restart') return null;
  return <span className="badge bg-warn/15 text-warn">после перезапуска Hub</span>;
}
