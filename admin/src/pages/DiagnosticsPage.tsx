import { useCallback, useEffect, useState } from 'react';
import { ApiError, api, errorMessage } from '../api/client';
import type { HealthzOut, SoulseekStatusOut, SystemHealthOut } from '../api/types';
import { Banner, Button, Loading, PageHeader } from '../components/ui';
import { fmtNum, fmtWhen } from '../format';

const SOULSEEK_STATE: Record<SoulseekStatusOut['state'], string> = {
  disabled: 'Источник выключен',
  unreachable: 'slskd недоступен',
  auth_error: 'Ошибка ключа API',
  connecting: 'Вход в сеть Soulseek',
  disconnected: 'Нет подключения к сети Soulseek',
  ready: 'Подключён к сети Soulseek',
};

function formatBytes(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (value < 1024) return `${value} Б`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1).replace('.', ',')} КБ`;
  if (value < 1024 ** 3) return `${(value / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`;
  return `${(value / 1024 ** 3).toFixed(2).replace('.', ',')} ГБ`;
}

function storageValue(value: unknown): string {
  if (value === true) return 'да';
  if (value === false) return 'нет';
  if (value == null) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return String(value);
  return JSON.stringify(value);
}

interface Props {
  onUnauthorized: () => void;
}

export function DiagnosticsPage({ onUnauthorized }: Props) {
  const [soulseek, setSoulseek] = useState<SoulseekStatusOut>();
  const [soulseekError, setSoulseekError] = useState<string>();
  const [soulseekBusy, setSoulseekBusy] = useState(false);
  const [healthz, setHealthz] = useState<HealthzOut>();
  const [healthzError, setHealthzError] = useState<string>();
  const [healthzLoading, setHealthzLoading] = useState(true);
  const [systemHealth, setSystemHealth] = useState<SystemHealthOut>();
  const [systemError, setSystemError] = useState<string>();
  const [systemBusy, setSystemBusy] = useState(false);
  const [mixBusy, setMixBusy] = useState(false);
  const [mixError, setMixError] = useState<string>();
  const [mixNotice, setMixNotice] = useState<string>();
  const [checkedAt, setCheckedAt] = useState<string>();

  const handleError = useCallback(
    (err: unknown): string => {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return 'Требуется вход';
      }
      return errorMessage(err);
    },
    [onUnauthorized],
  );

  const loadHealthz = useCallback(async () => {
    setHealthzLoading(true);
    setHealthzError(undefined);
    try {
      setHealthz(await api.healthz());
      setCheckedAt(new Date().toISOString());
    } catch (err) {
      setHealthzError(handleError(err));
    } finally {
      setHealthzLoading(false);
    }
  }, [handleError]);

  const loadSoulseek = useCallback(async () => {
    setSoulseekError(undefined);
    try {
      setSoulseek(await api.soulseekStatus(false));
    } catch (err) {
      setSoulseekError(handleError(err));
    }
  }, [handleError]);

  useEffect(() => {
    void loadHealthz();
    void loadSoulseek();
  }, [loadHealthz, loadSoulseek]);

  const probeSoulseek = async () => {
    if (soulseekBusy) return;
    setSoulseekBusy(true);
    setSoulseekError(undefined);
    try {
      setSoulseek(await api.soulseekStatus(true));
      setCheckedAt(new Date().toISOString());
    } catch (err) {
      setSoulseekError(handleError(err));
    } finally {
      setSoulseekBusy(false);
    }
  };

  const probeProviders = async () => {
    if (systemBusy) return;
    setSystemBusy(true);
    setSystemError(undefined);
    try {
      setSystemHealth(await api.health());
      setCheckedAt(new Date().toISOString());
    } catch (err) {
      setSystemError(handleError(err));
    } finally {
      setSystemBusy(false);
    }
  };

  const rebuildMix = async () => {
    if (mixBusy) return;
    if (
      !window.confirm(
        'Пересобрать микс дня сейчас? Текущий микс будет заменён, когда новая сборка будет готова.',
      )
    ) {
      return;
    }
    setMixBusy(true);
    setMixError(undefined);
    setMixNotice(undefined);
    try {
      const result = await api.rebuildMix();
      setMixNotice(
        result.queued
          ? 'Микс дня поставлен в очередь на пересборку.'
          : 'Сборка микса дня уже идёт или пересборка не требуется.',
      );
    } catch (err) {
      setMixError(handleError(err));
    } finally {
      setMixBusy(false);
    }
  };

  const storage = healthz?.storage ?? systemHealth?.storage ?? {};
  const storageRows: Array<[string, unknown]> = [
    ['Бэкенд хранилища', storage.backend],
    ['Доступно', storage.available],
    ['Занято кэшем', storage.cache_bytes != null ? formatBytes(storage.cache_bytes) : undefined],
    ['Максимум кэша', storage.cache_max_bytes != null ? formatBytes(storage.cache_max_bytes) : undefined],
    ['Библиотека', storage.library_bytes != null ? formatBytes(storage.library_bytes) : undefined],
  ];

  const soulseekSummary = soulseek
    ? soulseek.search_error
      ? 'Пробный поиск не ответил'
      : soulseek.search_matches != null
        ? `Поиск ответил: ${fmtNum(soulseek.search_matches)} файлов`
        : SOULSEEK_STATE[soulseek.state]
    : 'Проверить подключение и поиск';

  return (
    <div className="space-y-6">
      <PageHeader
        title="Диагностика"
        right={
          <Button small onClick={() => { void loadHealthz(); void loadSoulseek(); }} disabled={healthzLoading || soulseekBusy}>
            Обновить
          </Button>
        }
      />
      <p className="text-sm text-muted">
        Проверка Soulseek, провайдеров и хранилища. Все запросы выполняются только из админ-панели.
        {checkedAt ? ` Последняя проверка: ${fmtWhen(checkedAt)}.` : ''}
      </p>

      <section className="rounded-xl border border-line bg-surface p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold">Soulseek</h2>
            <p className="mt-1 text-sm text-muted">{soulseekSummary}</p>
          </div>
          <Button small variant="primary" busy={soulseekBusy} onClick={() => void probeSoulseek()}>
            Проверить Soulseek
          </Button>
        </div>
        {soulseekError ? <div className="mt-3"><Banner kind="error">{soulseekError}</Banner></div> : null}
        {soulseek ? (
          <dl className="mt-3 space-y-1 rounded-lg bg-raised/50 p-3 text-sm">
            <div className="flex justify-between gap-3"><dt className="text-muted">Состояние</dt><dd>{soulseek.state} — {SOULSEEK_STATE[soulseek.state]}</dd></div>
            <div className="flex justify-between gap-3"><dt className="text-muted">Совпадений в пробном поиске</dt><dd>{soulseek.search_matches == null ? '—' : fmtNum(soulseek.search_matches)}</dd></div>
            <div className="flex justify-between gap-3"><dt className="text-muted">Ошибка поиска</dt><dd>{soulseek.search_error ? 'да' : 'нет'}</dd></div>
          </dl>
        ) : null}
      </section>

      <section className="rounded-xl border border-line bg-surface p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold">Микс дня</h2>
            <p className="mt-1 text-sm text-muted">
              Пересобрать персональный микс дня администратора сейчас (отладочная операция). Новая сборка заменит
              текущий микс, когда будет готова.
            </p>
          </div>
          <Button small variant="primary" busy={mixBusy} onClick={() => void rebuildMix()}>
            Пересобрать микс дня
          </Button>
        </div>
        {mixError ? (
          <div className="mt-3">
            <Banner kind="error">{mixError}</Banner>
          </div>
        ) : null}
        {mixNotice ? (
          <div className="mt-3">
            <Banner kind="notice">{mixNotice}</Banner>
          </div>
        ) : null}
      </section>

      <section className="rounded-xl border border-line bg-surface p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold">Хранилище и ядро</h2>
            <p className="mt-1 text-sm text-muted">Ответ <code className="font-mono text-xs">GET /healthz</code>.</p>
          </div>
          <Button small onClick={() => void loadHealthz()} busy={healthzLoading}>Обновить /healthz</Button>
        </div>
        {healthzError ? <div className="mt-3"><Banner kind="error">{healthzError}</Banner></div> : null}
        {healthzLoading && !healthz ? (
          <Loading />
        ) : healthz ? (
          <div className="mt-3 space-y-3">
            <dl className="overflow-hidden rounded-lg border border-line text-sm">
              <Row k="Ядро доступно" v={healthz.ok ? 'да' : 'нет'} />
              {healthz.version ? <Row k="Версия" v={healthz.version} /> : null}
              {healthz.capabilities?.length ? <Row k="Возможности" v={healthz.capabilities.join(', ')} /> : null}
              {storageRows.map(([label, value]) => (
                <Row key={label} k={label} v={storageValue(value)} />
              ))}
            </dl>
          </div>
        ) : null}
      </section>

      <section className="rounded-xl border border-line bg-surface p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold">Провайдеры (smoke search)</h2>
            <p className="mt-1 text-sm text-muted">
              Проверка домена hitmoz и поисковых источников через <code className="font-mono text-xs">GET /api/system/health</code>.
            </p>
          </div>
          <Button small variant="primary" busy={systemBusy} onClick={() => void probeProviders()}>
            Проверить провайдеров
          </Button>
        </div>
        {systemError ? <div className="mt-3"><Banner kind="error">{systemError}</Banner></div> : null}
        {systemHealth ? (
          <div className="mt-3 space-y-3">
            <dl className="overflow-hidden rounded-lg border border-line text-sm">
              <Row k="Ядро доступно" v={systemHealth.ok ? 'да' : 'нет'} />
              <Row k="Сборка PWA" v={systemHealth.web_build || '—'} />
              <Row k="Хранилище: бэкенд" v={storageValue(systemHealth.storage?.backend)} />
              <Row k="Хранилище: доступно" v={storageValue(systemHealth.storage?.available)} />
              <Row k="Хранилище: занято библиотекой" v={systemHealth.storage?.library_bytes != null ? formatBytes(systemHealth.storage.library_bytes) : '—'} />
              <Row k="Хранилище: кэш / максимум" v={`${systemHealth.storage?.cache_bytes != null ? formatBytes(systemHealth.storage.cache_bytes) : '—'} / ${systemHealth.storage?.cache_max_bytes != null ? formatBytes(systemHealth.storage.cache_max_bytes) : '—'}`} />
            </dl>
            <details className="rounded-lg border border-line bg-raised/40 p-3 text-sm">
              <summary className="cursor-pointer font-semibold">Подробный ответ провайдеров</summary>
              <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-words text-xs text-muted">
                {JSON.stringify(systemHealth.providers, null, 2)}
              </pre>
            </details>
          </div>
        ) : null}
      </section>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-line/60 px-4 py-2 last:border-0">
      <dt className="min-w-32 flex-1 text-muted">{k}</dt>
      <dd className="min-w-0 break-words text-right font-mono text-xs">{v}</dd>
    </div>
  );
}
