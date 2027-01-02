import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { ApiError, api, errorMessage } from '../api/client';
import type {
  AdminOidcProviderHistoryOut,
  AdminOidcProviderIn,
  AdminOidcProviderOut,
  OidcProvidersOut,
} from '../api/types';
import { Banner, SourceBadge, Spinner } from '../components/ui';
import { fmtWhen, formatDate, formatValue, oidcActionLabel, secretActionLabel } from '../format';
import { AUTHENTIK_PRESET, buildAuthentikPreset } from '../lib/oidcPresets';

interface Props {
  onUnauthorized: () => void;
  publicHubUrl?: string;
}

interface FormState {
  editing: string | null;
  name: string;
  title: string;
  issuer: string;
  client_id: string;
  scopes: string;
  discovery_url: string;
  enabled: boolean;
  client_secret: string;
  clear_secret: boolean;
  comment: string;
  preset: 'authentik' | null;
  presetBaseUrl: string;
  presetSlug: string;
  presetIssuerManual: boolean;
  presetDiscoveryManual: boolean;
}

const EMPTY_FORM: FormState = {
  editing: null,
  name: '',
  title: '',
  issuer: '',
  client_id: '',
  scopes: 'openid email profile',
  discovery_url: '',
  enabled: true,
  client_secret: '',
  clear_secret: false,
  comment: '',
  preset: null,
  presetBaseUrl: '',
  presetSlug: '',
  presetIssuerManual: false,
  presetDiscoveryManual: false,
};

function formFrom(provider: AdminOidcProviderOut): FormState {
  return {
    editing: provider.name,
    name: provider.name,
    title: provider.title,
    issuer: provider.issuer,
    client_id: provider.client_id,
    scopes: provider.scopes.join(' '),
    discovery_url: provider.discovery_url,
    enabled: provider.enabled,
    client_secret: '',
    clear_secret: false,
    comment: '',
    preset: null,
    presetBaseUrl: '',
    presetSlug: '',
    presetIssuerManual: false,
    presetDiscoveryManual: false,
  };
}

export function OidcPage({ onUnauthorized, publicHubUrl = '' }: Props) {
  const [data, setData] = useState<OidcProvidersOut>();
  const [history, setHistory] = useState<AdminOidcProviderHistoryOut[]>([]);
  const [historyMore, setHistoryMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [mutationError, setMutationError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<FormState>();
  const [presetError, setPresetError] = useState<string>();
  const [presetNotice, setPresetNotice] = useState<string>();
  const [copied, setCopied] = useState<'idle' | 'success' | 'error'>('idle');

  const handleError = useCallback(
    (err: unknown): boolean => {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return true;
      }
      return false;
    },
    [onUnauthorized],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      const [nextData, nextHistory] = await Promise.all([api.getOidcProviders(), api.getOidcHistory(50)]);
      setData(nextData);
      setHistory(nextHistory);
      setHistoryMore(nextHistory.length >= 50);
    } catch (err) {
      if (handleError(err)) return;
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [handleError]);

  useEffect(() => {
    void load();
  }, [load]);

  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const presetResult = useMemo(() => {
    if (!form || form.preset !== 'authentik') return null;
    return buildAuthentikPreset({
      baseUrl: form.presetBaseUrl,
      slug: form.presetSlug,
      providerName: form.name.trim() || AUTHENTIK_PRESET.defaultName,
      publicHubUrl,
      origin,
    });
  }, [form, publicHubUrl, origin]);

  const closeForm = () => {
    setForm(undefined);
    setPresetError(undefined);
    setPresetNotice(undefined);
    setCopied('idle');
  };

  const openNewForm = () => {
    setPresetError(undefined);
    setPresetNotice(undefined);
    setCopied('idle');
    setForm({ ...EMPTY_FORM });
  };

  const openAuthentikPreset = () => {
    setPresetError(undefined);
    setPresetNotice(undefined);
    setCopied('idle');
    setForm({
      ...EMPTY_FORM,
      name: AUTHENTIK_PRESET.defaultName,
      title: AUTHENTIK_PRESET.title,
      scopes: AUTHENTIK_PRESET.scopes.join(' '),
      preset: 'authentik',
    });
  };

  const openEditForm = (provider: AdminOidcProviderOut) => {
    setPresetError(undefined);
    setPresetNotice(undefined);
    setCopied('idle');
    setForm(formFrom(provider));
  };

  const reloadAfterConflict = useCallback(async () => {
    try {
      const [nextData, nextHistory] = await Promise.all([api.getOidcProviders(), api.getOidcHistory(50)]);
      setData(nextData);
      setHistory(nextHistory);
      setHistoryMore(nextHistory.length >= 50);
    } catch (err) {
      if (!handleError(err)) setError(errorMessage(err));
    }
  }, [handleError]);

  const loadMoreHistory = async () => {
    if (!history.length) return;
    setBusy(true);
    setMutationError(undefined);
    try {
      const older = await api.getOidcHistory(50, history[history.length - 1].revision);
      setHistory((current) => {
        const seen = new Set(current.map((entry) => entry.revision));
        return [...current, ...older.filter((entry) => !seen.has(entry.revision))];
      });
      setHistoryMore(older.length >= 50);
    } catch (err) {
      if (handleError(err)) return;
      setMutationError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!form || !data) return;
    if (form.clear_secret && !window.confirm(`Очистить сохранённый секрет провайдера «${form.name}»?`)) return;
    setBusy(true);
    setMutationError(undefined);
    setNotice(undefined);
    const scopes = form.scopes
      .split(/[\s,]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    const body: AdminOidcProviderIn = {
      revision: data.revision,
      title: form.title,
      issuer: form.issuer,
      client_id: form.client_id,
      scopes,
      enabled: form.enabled,
      discovery_url: form.discovery_url,
      client_secret: form.client_secret.trim() ? form.client_secret : null,
      clear_secret: form.clear_secret,
      comment: form.comment.trim() || null,
    };
    try {
      const updated = await api.putOidcProvider(form.name.trim(), body);
      setData(updated);
      setForm(undefined);
      setPresetError(undefined);
      setPresetNotice(undefined);
      setCopied('idle');
      setNotice(
        form.editing ? `Провайдер «${form.name}» сохранён` : `Провайдер «${form.name}» создан`,
      );
      const nextHistory = await api.getOidcHistory(50);
      setHistory(nextHistory);
      setHistoryMore(nextHistory.length >= 50);
    } catch (err) {
      if (handleError(err)) return;
      if (err instanceof ApiError && err.status === 409) {
        await reloadAfterConflict();
        setMutationError(`${errorMessage(err)}. Список обновлён.`);
        return;
      }
      setMutationError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const toggle = async (provider: AdminOidcProviderOut) => {
    if (!data) return;
    setBusy(true);
    setMutationError(undefined);
    setNotice(undefined);
    try {
      const updated = await api.putOidcProvider(provider.name, {
        revision: data.revision,
        title: provider.title,
        issuer: provider.issuer,
        client_id: provider.client_id,
        scopes: provider.scopes,
        enabled: !provider.enabled,
        discovery_url: provider.discovery_url,
        client_secret: null,
        clear_secret: false,
        comment: null,
      });
      setData(updated);
      setNotice(`Провайдер «${provider.name}» ${provider.enabled ? 'выключен' : 'включён'}`);
      const nextHistory = await api.getOidcHistory(50);
      setHistory(nextHistory);
      setHistoryMore(nextHistory.length >= 50);
    } catch (err) {
      if (handleError(err)) return;
      if (err instanceof ApiError && err.status === 409) {
        await reloadAfterConflict();
        setMutationError(`${errorMessage(err)}. Список обновлён.`);
        return;
      }
      setMutationError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (provider: AdminOidcProviderOut) => {
    if (!data) return;
    const message =
      `Удалить override провайдера «${provider.name}»? ` +
      'Если он также задан в config.yaml, вернётся конфигурация из config.yaml; иначе провайдер исчезнет из входа.';
    if (!window.confirm(message)) return;
    setBusy(true);
    setMutationError(undefined);
    setNotice(undefined);
    try {
      const updated = await api.deleteOidcProvider(provider.name, { revision: data.revision, comment: null });
      setData(updated);
      if (form?.editing === provider.name) closeForm();
      setNotice(`Override провайдера «${provider.name}» удалён`);
      const nextHistory = await api.getOidcHistory(50);
      setHistory(nextHistory);
      setHistoryMore(nextHistory.length >= 50);
    } catch (err) {
      if (handleError(err)) return;
      if (err instanceof ApiError && (err.status === 409 || err.status === 404)) {
        await reloadAfterConflict();
        setMutationError(`${errorMessage(err)}. Список обновлён.`);
        return;
      }
      setMutationError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const updateField = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => {
      if (!current) return current;
      const next = { ...current, [key]: value };
      if (current.preset === 'authentik') {
        if (key === 'issuer') next.presetIssuerManual = true;
        if (key === 'discovery_url') next.presetDiscoveryManual = true;
      }
      return next;
    });
  };

  const updatePresetBaseUrl = (value: string) => {
    setPresetError(undefined);
    setPresetNotice(undefined);
    setForm((current) => {
      if (!current) return current;
      const next = { ...current, presetBaseUrl: value };
      if (current.preset !== 'authentik') return next;
      const result = buildAuthentikPreset({
        baseUrl: value,
        slug: current.presetSlug,
        providerName: current.name.trim() || AUTHENTIK_PRESET.defaultName,
        publicHubUrl,
        origin,
      });
      if (result.issuer && !current.presetIssuerManual) next.issuer = result.issuer;
      if (result.discovery_url && !current.presetDiscoveryManual) next.discovery_url = result.discovery_url;
      return next;
    });
  };

  const updatePresetSlug = (value: string) => {
    setPresetError(undefined);
    setPresetNotice(undefined);
    setForm((current) => {
      if (!current) return current;
      const next = { ...current, presetSlug: value };
      if (current.preset !== 'authentik') return next;
      const result = buildAuthentikPreset({
        baseUrl: current.presetBaseUrl,
        slug: value,
        providerName: current.name.trim() || AUTHENTIK_PRESET.defaultName,
        publicHubUrl,
        origin,
      });
      if (result.issuer && !current.presetIssuerManual) next.issuer = result.issuer;
      if (result.discovery_url && !current.presetDiscoveryManual) next.discovery_url = result.discovery_url;
      return next;
    });
  };

  const activateAuthentikPreset = () => {
    setPresetError(undefined);
    setPresetNotice(undefined);
    setForm((current) => {
      if (!current) return current;
      return {
        ...current,
        preset: 'authentik',
        name: current.editing || current.name.trim() ? current.name : AUTHENTIK_PRESET.defaultName,
        title: AUTHENTIK_PRESET.title,
        scopes: AUTHENTIK_PRESET.scopes.join(' '),
        presetIssuerManual: false,
        presetDiscoveryManual: false,
      };
    });
  };

  const applyAuthentikPreset = () => {
    if (!form) return;
    const result = buildAuthentikPreset({
      baseUrl: form.presetBaseUrl,
      slug: form.presetSlug,
      providerName: form.name.trim() || AUTHENTIK_PRESET.defaultName,
      publicHubUrl,
      origin,
    });
    if (result.errors.length > 0) {
      setPresetError(result.errors.join(' '));
      setPresetNotice(undefined);
      return;
    }
    if (!result.base_url || !result.slug) {
      setPresetError('Укажите адрес Authentik и slug приложения Authentik.');
      setPresetNotice(undefined);
      return;
    }
    setPresetError(undefined);
    setPresetNotice('Поля заполнены по пресету Authentik.');
    setForm((current) => {
      if (!current) return current;
      return {
        ...current,
        preset: 'authentik',
        name: current.editing || current.name.trim() ? current.name : AUTHENTIK_PRESET.defaultName,
        title: result.title,
        scopes: result.scopes.join(' '),
        issuer: result.issuer,
        discovery_url: result.discovery_url,
        presetIssuerManual: false,
        presetDiscoveryManual: false,
      };
    });
  };

  const copyRedirectUri = async (text: string) => {
    if (!text) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.appendChild(area);
        area.select();
        const ok = document.execCommand('copy');
        document.body.removeChild(area);
        if (!ok) throw new Error('copy failed');
      }
      setCopied('success');
    } catch {
      try {
        const area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.appendChild(area);
        area.select();
        const ok = document.execCommand('copy');
        document.body.removeChild(area);
        setCopied(ok ? 'success' : 'error');
      } catch {
        setCopied('error');
      }
    }
    window.setTimeout(() => setCopied('idle'), 2500);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xl font-bold">OIDC-провайдеры</h2>
          <p className="text-sm text-muted">
            Провайдеры из админки перекрывают одноимённых из config.yaml и применяются без перезапуска Hub.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {data ? <span className="badge bg-raised font-mono text-muted">ревизия {data.revision}</span> : null}
          <button type="button" className="btn-secondary" onClick={() => void load()} disabled={loading || busy}>
            Обновить
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={openAuthentikPreset}
            disabled={!data || busy}
          >
            Пресет Authentik
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={openNewForm}
            disabled={!data || busy}
          >
            Добавить провайдера
          </button>
        </div>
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

      {loading && !data ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : null}

      {form ? (
        <form className="space-y-3 rounded-xl border border-line bg-surface p-4" onSubmit={submit}>
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-lg font-bold">{form.editing ? `Изменить «${form.editing}»` : 'Новый OIDC-провайдер'}</h3>
            <button type="button" className="btn-secondary" onClick={closeForm} disabled={busy}>
              Отмена
            </button>
          </div>
          {form.preset === 'authentik' && presetResult ? (
            <section
              className="space-y-3 rounded-xl border border-accent/30 bg-accent/5 p-3"
              aria-label="Пресет Authentik"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h4 className="text-sm font-bold">Пресет Authentik</h4>
                  <p className="text-xs text-muted">
                    Заполняет issuer, discovery URL, scopes и title по адресу Authentik и Application slug. Client ID и
                    Client Secret пресет не подставляет — их нужно скопировать из Authentik.
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setPresetError(undefined);
                    setPresetNotice(undefined);
                    updateField('preset', null);
                  }}
                  disabled={busy}
                >
                  Скрыть пресет
                </button>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="mb-1 block text-xs text-muted">Адрес Authentik (Base URL)</span>
                  <input
                    className="input font-mono"
                    value={form.presetBaseUrl}
                    onChange={(event) => updatePresetBaseUrl(event.target.value)}
                    disabled={busy}
                    placeholder={AUTHENTIK_PRESET.baseUrlPlaceholder}
                    inputMode="url"
                    aria-label="Адрес Authentik"
                  />
                  <span className="mt-1 block text-xs text-dim">Например, https://authentik.example.com</span>
                </label>
                <label className="block">
                  <span className="mb-1 block text-xs text-muted">Slug приложения Authentik</span>
                  <input
                    className="input font-mono"
                    value={form.presetSlug}
                    onChange={(event) => updatePresetSlug(event.target.value)}
                    disabled={busy}
                    placeholder={AUTHENTIK_PRESET.slugPlaceholder}
                    aria-label="Slug приложения Authentik"
                  />
                  <span className="mt-1 block text-xs text-dim">Application slug из Authentik</span>
                </label>
              </div>
              {!form.presetBaseUrl.trim() || !form.presetSlug.trim() ? (
                <p className="text-xs text-dim">
                  Укажите адрес Authentik и Application slug — issuer и discovery URL заполнятся автоматически.
                </p>
              ) : null}
              {presetResult.errors.length > 0 ? (
                <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-danger">
                  {presetResult.errors.join(' ')}
                </p>
              ) : null}
              {presetError ? (
                <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-danger">
                  {presetError}
                </p>
              ) : null}
              {presetNotice ? (
                <p role="status" className="rounded-lg border border-accent/40 bg-accent/10 px-3 py-2 text-sm text-accent">
                  {presetNotice}
                </p>
              ) : null}
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className="btn-secondary" onClick={applyAuthentikPreset} disabled={busy}>
                  Заполнить по пресету
                </button>
                <span className="text-xs text-dim">
                  Поля ниже остаются редактируемыми; ручные правки issuer/discovery не перезаписываются автоматически.
                  {form.presetIssuerManual ? ' Issuer изменён вручную.' : ''}
                  {form.presetDiscoveryManual ? ' Discovery URL изменён вручную.' : ''}
                </span>
              </div>
              <div className="rounded-lg border border-line bg-surface p-3">
                <div className="text-xs text-muted">Redirect URI для Authentik</div>
                <div className="mt-1 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <code className="min-w-0 break-all rounded bg-bg px-2 py-1 font-mono text-xs text-fg">
                    {presetResult.redirect_uri || 'Укажите имя провайдера'}
                  </code>
                  <button
                    type="button"
                    className="btn-secondary shrink-0"
                    onClick={() => void copyRedirectUri(presetResult.redirect_uri)}
                    disabled={!presetResult.redirect_uri || busy}
                  >
                    Копировать
                  </button>
                </div>
                {copied === 'success' ? (
                  <p role="status" className="mt-1 text-xs text-accent">
                    Redirect URI скопирован в буфер обмена.
                  </p>
                ) : null}
                {copied === 'error' ? (
                  <p role="alert" className="mt-1 text-xs text-danger">
                    Не удалось скопировать автоматически — выделите и скопируйте Redirect URI вручную.
                  </p>
                ) : null}
              </div>
              <div className="space-y-1">
                <div className="text-xs font-semibold text-muted">Краткая инструкция Authentik</div>
                <ol className="list-decimal space-y-1 pl-5 text-xs text-muted">
                  <li>Authentik → Applications → Create Application; задайте имя и slug приложения.</li>
                  <li>
                    Provider type: <span className="font-mono text-fg">OAuth2/OpenID Provider</span>; Client type:{' '}
                    <span className="font-mono text-fg">Confidential</span>.
                  </li>
                  <li>
                    Redirect URI: вставьте{' '}
                    <code className="break-all font-mono text-fg">{presetResult.redirect_uri || '…'}</code>.
                  </li>
                  <li>
                    Scopes: <code className="font-mono text-fg">openid email profile</code>.
                  </li>
                  <li>
                    После создания Provider скопируйте Client ID и Client Secret в поля «Client ID» и «Client secret»
                    ниже.
                  </li>
                  <li>Signing Key: выберите ключ подписи провайдера (например, из Certificates → Signing Keys).</li>
                </ol>
              </div>
              {form.editing ? (
                <p className="text-xs text-dim">
                  При изменении issuer или discovery URL сохранённый секрет не переносится: введите новый Client secret
                  из Authentik или явно отметьте «Очистить сохранённый секрет».
                </p>
              ) : null}
            </section>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed border-line bg-bg/50 px-3 py-2">
              <span className="text-sm text-muted">
                Готовый пресет Authentik заполнит issuer, discovery URL и scopes по Base URL и Application slug.
              </span>
              <button type="button" className="btn-secondary" onClick={activateAuthentikPreset} disabled={busy}>
                Применить пресет Authentik
              </button>
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-xs text-muted">Имя (slug)</span>
              <input
                className="input font-mono"
                value={form.name}
                onChange={(event) => updateField('name', event.target.value)}
                disabled={busy || form.editing !== null}
                placeholder="corp"
                required
              />
              <span className="mt-1 block text-xs text-dim">Строчные латинские буквы, цифры, «_», «-»; имя google зарезервировано.</span>
            </label>
            <label className="block">
              <span className="mb-1 block text-xs text-muted">Название</span>
              <input
                className="input"
                value={form.title}
                onChange={(event) => updateField('title', event.target.value)}
                disabled={busy}
                maxLength={128}
                placeholder="Название на экране входа"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs text-muted">Issuer (URL)</span>
              <input
                className="input font-mono"
                value={form.issuer}
                onChange={(event) => updateField('issuer', event.target.value)}
                disabled={busy}
                placeholder="https://idp.example.com"
                required
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs text-muted">Client ID</span>
              <input
                className="input font-mono"
                value={form.client_id}
                onChange={(event) => updateField('client_id', event.target.value)}
                disabled={busy}
                required
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs text-muted">Scopes (через пробел/запятую)</span>
              <input
                className="input font-mono"
                value={form.scopes}
                onChange={(event) => updateField('scopes', event.target.value)}
                disabled={busy}
                placeholder="openid email profile"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs text-muted">Discovery URL (необязательно)</span>
              <input
                className="input font-mono"
                value={form.discovery_url}
                onChange={(event) => updateField('discovery_url', event.target.value)}
                disabled={busy}
                placeholder="https://idp.example.com/.well-known/openid-configuration"
              />
            </label>
            <label className="block sm:col-span-2">
              <span className="mb-1 block text-xs text-muted">
                Client secret (write-only{form.editing ? '; оставьте пустым, чтобы сохранить текущий' : ''})
              </span>
              <input
                className="input font-mono"
                type="password"
                autoComplete="new-password"
                value={form.client_secret}
                onChange={(event) => updateField('client_secret', event.target.value)}
                disabled={busy}
                placeholder="Новый секрет"
              />
              <span className="mt-1 block text-xs text-dim">
                Секрет шифруется и никогда не возвращается в списке, истории и логах.
              </span>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(event) => updateField('enabled', event.target.checked)}
                disabled={busy}
              />
              Провайдер включён
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={form.clear_secret}
                onChange={(event) => updateField('clear_secret', event.target.checked)}
                disabled={busy || Boolean(form.client_secret.trim())}
              />
              Очистить сохранённый секрет
            </label>
            <label className="block sm:col-span-2">
              <span className="mb-1 block text-xs text-muted">Комментарий к изменению (необязательно)</span>
              <input
                className="input"
                maxLength={500}
                value={form.comment}
                onChange={(event) => updateField('comment', event.target.value)}
                disabled={busy}
              />
            </label>
          </div>
          <div className="flex gap-2">
            <button type="submit" className="btn-primary" disabled={busy}>
              {busy ? 'Сохранение…' : 'Сохранить'}
            </button>
            <button type="button" className="btn-secondary" onClick={closeForm} disabled={busy}>
              Отмена
            </button>
          </div>
        </form>
      ) : null}

      <section className="space-y-3">
        {data && data.providers.length === 0 ? (
          <p className="text-sm text-dim">Провайдеры не настроены ни в config.yaml, ни в админке.</p>
        ) : null}
        {data?.providers.map((provider) => (
          <article key={provider.name} className="rounded-xl border border-line bg-surface p-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-semibold">{provider.title || provider.name}</h3>
                  <span className="font-mono text-xs text-dim">{provider.name}</span>
                  <SourceBadge source={provider.source} />
                  <span className={`badge ${provider.enabled ? 'bg-accent/15 text-accent' : 'bg-raised text-muted'}`}>
                    {provider.enabled ? 'включён' : 'выключен'}
                  </span>
                  <span className={`badge ${provider.has_secret ? 'bg-info/15 text-info' : 'bg-raised text-muted'}`}>
                    {provider.has_secret ? 'секрет задан' : 'без секрета'}
                  </span>
                  {!provider.valid ? <span className="badge bg-danger/15 text-danger">невалиден</span> : null}
                </div>
                <dl className="mt-2 space-y-0.5 break-words text-xs text-muted">
                  <div>Issuer: <span className="font-mono text-fg">{provider.issuer}</span></div>
                  <div>Client ID: <span className="font-mono text-fg">{provider.client_id}</span></div>
                  <div>Scopes: <span className="font-mono text-fg">{provider.scopes.join(' ')}</span></div>
                  {provider.discovery_url ? (
                    <div>Discovery: <span className="font-mono text-fg">{provider.discovery_url}</span></div>
                  ) : null}
                  {provider.updated_at ? (
                    <div>
                      Изменено {fmtWhen(provider.updated_at)}
                      {provider.updated_by ? ` — ${provider.updated_by}` : ''}
                    </div>
                  ) : null}
                </dl>
                {!provider.valid && provider.error ? (
                  <p className="mt-2 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-danger">
                    {provider.error}
                  </p>
                ) : null}
              </div>
              <div className="flex shrink-0 flex-wrap gap-2">
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => void toggle(provider)}
                  disabled={busy}
                  title="Создаёт override поверх config.yaml при необходимости"
                >
                  {provider.enabled ? 'Выключить' : 'Включить'}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => openEditForm(provider)}
                  disabled={busy}
                >
                  Изменить
                </button>
                {provider.source === 'override' ? (
                  <button type="button" className="btn-danger" onClick={() => void remove(provider)} disabled={busy}>
                    Удалить
                  </button>
                ) : null}
              </div>
            </div>
          </article>
        ))}
      </section>

      <section>
        <h3 className="mb-2 text-lg font-bold">История изменений</h3>
        <p className="mb-3 text-xs text-muted">
          Append-only аудит без секретов: сохраняются только несекретные поля и факт работы с секретом.
        </p>
        {history.length === 0 ? (
          <p className="text-sm text-dim">Изменений ещё не было.</p>
        ) : (
          <div className="space-y-2">
            {history.map((entry) => (
              <article key={entry.revision} className="rounded-xl border border-line bg-surface p-4">
                <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold">Ревизия {entry.revision}</span>
                      <span className="badge bg-raised text-muted">{oidcActionLabel(entry.action)}</span>
                      <span className="font-mono text-xs text-muted">{entry.provider_name}</span>
                      <span className="badge bg-raised text-muted">{secretActionLabel(entry.secret_action)}</span>
                    </div>
                    <div className="mt-1 text-xs text-dim">
                      {formatDate(entry.created_at)} — {entry.actor.username}
                    </div>
                    {entry.comment ? <p className="mt-2 text-sm">{entry.comment}</p> : null}
                  </div>
                </div>
                {Object.keys(entry.changes).length > 0 ? (
                  <ul className="mt-3 space-y-1 border-t border-line pt-3 text-xs">
                    {Object.entries(entry.changes).map(([field, value]) => {
                      const change = value as { old?: unknown; new?: unknown } | unknown;
                      const text =
                        change && typeof change === 'object' && 'old' in change && 'new' in change
                          ? `${formatValue((change as { old?: unknown }).old)} → ${formatValue((change as { new?: unknown }).new)}`
                          : formatValue(value);
                      return (
                        <li key={field} className="break-words">
                          <span className="font-mono text-muted">{field}</span>: <span className="font-mono">{text}</span>
                        </li>
                      );
                    })}
                  </ul>
                ) : null}
              </article>
            ))}
            {historyMore ? (
              <button type="button" className="btn-secondary" onClick={() => void loadMoreHistory()} disabled={busy}>
                Показать ещё
              </button>
            ) : null}
          </div>
        )}
      </section>
    </div>
  );
}
