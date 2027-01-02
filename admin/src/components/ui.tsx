import { useEffect, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Icon, type IconName } from './Icon';
import { navigate } from '../router';

const cx = (...xs: Array<string | false | null | undefined>) => xs.filter(Boolean).join(' ');
export { cx };

export function Spinner({ size = 20, className }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" className={cx('animate-spin', className)} aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path d="M21 12a9 9 0 0 0-9-9" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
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

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger';

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-accent text-on-accent hover:bg-accent-strong active:scale-[0.98] font-semibold disabled:bg-raised disabled:text-dim disabled:opacity-100',
  secondary: 'bg-raised text-fg border border-line hover:bg-hover active:scale-[0.98]',
  ghost: 'text-fg hover:bg-fg/5',
  danger: 'bg-danger/15 text-danger border border-danger/30 hover:bg-danger/25',
};

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  icon?: IconName;
  busy?: boolean;
  small?: boolean;
  block?: boolean;
};

export function Button({ variant = 'secondary', icon, busy, small, block, className, children, disabled, ...rest }: BtnProps) {
  return (
    <button
      type="button"
      className={cx(
        'inline-flex select-none items-center justify-center gap-2 rounded-full transition disabled:pointer-events-none disabled:opacity-50',
        small ? 'min-h-9 px-3.5 text-sm' : 'min-h-11 px-4 text-sm',
        block && 'w-full',
        VARIANTS[variant],
        className,
      )}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {busy ? <Spinner size={small ? 16 : 18} /> : icon ? <Icon name={icon} size={small ? 18 : 20} /> : null}
      {children}
    </button>
  );
}

type IconBtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { icon: IconName; label: string; busy?: boolean; size?: number; filled?: boolean };

export function IconButton({ icon, label, busy, size = 22, filled, className, disabled, ...rest }: IconBtnProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cx(
        'inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-fg transition hover:bg-fg/10 active:scale-95 disabled:opacity-40',
        className,
      )}
      disabled={disabled || busy}
      {...rest}
    >
      {busy ? <Spinner size={18} /> : <Icon name={icon} size={size} filled={filled} />}
    </button>
  );
}

export function Loading({ text = 'Загрузка…' }: { text?: string }) {
  return (
    <div className="flex items-center justify-center gap-3 py-12 text-muted" role="status">
      <Spinner />
      <span>{text}</span>
    </div>
  );
}

export function ErrorState({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div className="flex flex-col items-center gap-4 px-6 py-10 text-center" role="alert">
      <Icon name="alert" size={36} className="text-danger" />
      <p className="text-muted">{text}</p>
      {onRetry && (
        <Button small icon="refresh" onClick={onRetry}>
          Повторить
        </Button>
      )}
    </div>
  );
}

export function Empty({ icon = 'note', title, text, children }: { icon?: IconName; title: string; text?: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <div className="flex h-16 w-16 items-center justify-center rounded-full bg-surface text-dim">
        <Icon name={icon} size={30} />
      </div>
      <p className="font-semibold">{title}</p>
      {text && <p className="max-w-xs text-sm text-muted">{text}</p>}
      {children}
    </div>
  );
}

export function PageHeader({ title, back, right, sub }: { title: ReactNode; back?: string; right?: ReactNode; sub?: ReactNode }) {
  return (
    <header className="border-b border-line pb-2">
      <div className="flex min-h-12 items-center gap-1">
        {back !== undefined ? (
          <IconButton icon="back" label="Назад" onClick={() => navigate(back)} />
        ) : (
          <span className="w-2" />
        )}
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-lg font-bold">{title}</h1>
          {sub && <div className="truncate text-xs text-muted">{sub}</div>}
        </div>
        {right}
      </div>
    </header>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="tablist" aria-label={label} className="no-scrollbar flex gap-2 overflow-x-auto">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="tab"
          aria-selected={value === o.value}
          onClick={() => onChange(o.value)}
          className={cx(
            'min-h-9 shrink-0 rounded-full px-4 text-sm transition',
            value === o.value ? 'bg-accent font-semibold text-on-accent' : 'bg-raised text-fg hover:bg-hover',
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Sheet({ open, onClose, title, children, footer }: { open: boolean; onClose: () => void; title: string; children: ReactNode; footer?: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = prev;
    };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center sm:items-center" role="dialog" aria-modal="true" aria-label={title}>
      <button type="button" aria-label="Закрыть" className="absolute inset-0 bg-black/70" onClick={onClose} />
      <div className="relative flex max-h-[88dvh] w-full max-w-lg flex-col rounded-t-2xl bg-surface sm:rounded-2xl">
        <div className="flex items-center gap-2 border-b border-line px-4 py-2">
          <h2 className="flex-1 truncate text-base font-bold">{title}</h2>
          <IconButton icon="x" label="Закрыть" onClick={onClose} />
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">{children}</div>
        {footer && <div className="border-t border-line px-4 py-3">{footer}</div>}
      </div>
    </div>
  );
}

export function Notice({ kind = 'warn', children }: { kind?: 'warn' | 'error' | 'info'; children: ReactNode }) {
  const color = kind === 'error' ? 'text-danger bg-danger/10' : kind === 'info' ? 'text-info bg-info/10' : 'text-warn bg-warn/10';
  return (
    <div className={cx('flex items-start gap-2 rounded-lg px-3 py-2 text-sm', color)}>
      <Icon name="alert" size={18} className="mt-0.5 shrink-0" />
      <div className="min-w-0">{children}</div>
    </div>
  );
}
