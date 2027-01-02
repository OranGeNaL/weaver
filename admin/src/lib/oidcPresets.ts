export const AUTHENTIK_PRESET = {
  id: 'authentik',
  title: 'Authentik',
  defaultName: 'authentik',
  scopes: ['openid', 'email', 'profile'],
  baseUrlPlaceholder: 'https://authentik.example.com',
  slugPlaceholder: 'weaver',
} as const;

export interface AuthentikPresetInput {
  baseUrl?: string;
  slug?: string;
  providerName?: string;
  publicHubUrl?: string;
  origin?: string;
}

export interface AuthentikPresetResult {
  provider_name: string;
  base_url: string;
  slug: string;
  issuer: string;
  discovery_url: string;
  redirect_uri: string;
  scopes: string[];
  title: string;
  errors: string[];
}

function stripTrailingSlashes(value: string): string {
  return value.replace(/\/+$/, '');
}

/**
 * Normalizes an Authentik base URL: trims input, adds https:// when the scheme
 * is missing, accepts only http/https, removes query/hash and trailing slashes.
 * Returns '' for empty or invalid input instead of throwing.
 */
export function normalizeAuthentikBaseUrl(raw: string | null | undefined): string {
  const value = (raw ?? '').trim();
  if (!value) return '';
  const withScheme = value.includes('://') ? value : `https://${value}`;
  let url: URL;
  try {
    url = new URL(withScheme);
  } catch {
    return '';
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
  if (!url.hostname) return '';
  if (url.username || url.password) return '';
  url.search = '';
  url.hash = '';
  const path = stripTrailingSlashes(url.pathname);
  return `${url.protocol}//${url.host}${path}`;
}

/**
 * Normalizes an Authentik Application slug: trims input and strips leading and
 * trailing slashes. Only a safe single path segment is accepted; empty or
 * unsafe values (spaces, inner slashes, Cyrillic, etc.) return ''.
 */
export function normalizeAuthentikSlug(raw: string | null | undefined): string {
  const value = (raw ?? '').trim().replace(/^\/+|\/+$/g, '');
  if (!value) return '';
  if (!/^[A-Za-z0-9_-][A-Za-z0-9._~-]*$/.test(value)) return '';
  return value;
}

export function authentikIssuer(baseUrl: string | null | undefined, slug: string | null | undefined): string {
  const base = normalizeAuthentikBaseUrl(baseUrl);
  const normalizedSlug = normalizeAuthentikSlug(slug);
  if (!base || !normalizedSlug) return '';
  return `${base}/application/o/${encodeURIComponent(normalizedSlug)}/`;
}

export function authentikDiscoveryUrl(baseUrl: string | null | undefined, slug: string | null | undefined): string {
  const base = normalizeAuthentikBaseUrl(baseUrl);
  const normalizedSlug = normalizeAuthentikSlug(slug);
  if (!base || !normalizedSlug) return '';
  return `${base}/application/o/${encodeURIComponent(normalizedSlug)}/.well-known/openid-configuration`;
}

/**
 * Builds the OIDC callback URL for a provider name using PUBLIC_HUB_URL when
 * set and the provided origin (normally window.location.origin) as fallback.
 */
export function oidcRedirectUri(
  hubUrl: string | null | undefined,
  fallbackOrigin: string | null | undefined,
  providerName: string | null | undefined,
): string {
  const name = (providerName ?? '').trim();
  if (!name) return '';
  const base =
    normalizeAuthentikBaseUrl(hubUrl) ||
    normalizeAuthentikBaseUrl(fallbackOrigin);
  if (!base) return '';
  return `${base}/api/auth/oidc/${encodeURIComponent(name)}/callback`;
}

/**
 * Builds Authentik preset field values without side effects. Never throws on
 * empty or invalid input: missing base/slug produce empty issuer/discovery and
 * human-readable Russian errors.
 */
export function buildAuthentikPreset(input: AuthentikPresetInput = {}): AuthentikPresetResult {
  const rawBase = (input.baseUrl ?? '').trim();
  const rawSlug = (input.slug ?? '').trim();
  const base = normalizeAuthentikBaseUrl(rawBase);
  const slug = normalizeAuthentikSlug(rawSlug);
  const errors: string[] = [];
  if (rawBase && !base) {
    errors.push('Некорректный адрес Authentik. Укажите URL вида https://authentik.example.com');
  }
  if (rawSlug && !slug) {
    errors.push('Некорректный slug приложения. Допустимы латинские буквы, цифры, «_», «-», «.», «~» без пробелов и «/».');
  }
  const providerName = (input.providerName ?? '').trim() || AUTHENTIK_PRESET.defaultName;
  return {
    provider_name: providerName,
    base_url: base,
    slug,
    issuer: authentikIssuer(base, slug),
    discovery_url: authentikDiscoveryUrl(base, slug),
    redirect_uri: oidcRedirectUri(input.publicHubUrl, input.origin, providerName),
    scopes: [...AUTHENTIK_PRESET.scopes],
    title: AUTHENTIK_PRESET.title,
    errors,
  };
}
