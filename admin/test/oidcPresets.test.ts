import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  AUTHENTIK_PRESET,
  authentikDiscoveryUrl,
  authentikIssuer,
  buildAuthentikPreset,
  normalizeAuthentikBaseUrl,
  normalizeAuthentikSlug,
  oidcRedirectUri,
} from '../src/lib/oidcPresets.ts';

test('normalizeAuthentikBaseUrl: trims, adds https, strips trailing slashes', () => {
  assert.equal(normalizeAuthentikBaseUrl('  authentik.example.com///  '), 'https://authentik.example.com');
  assert.equal(normalizeAuthentikBaseUrl('https://authentik.example.com/'), 'https://authentik.example.com');
  assert.equal(normalizeAuthentikBaseUrl('https://authentik.example.com/identity/'), 'https://authentik.example.com/identity');
  assert.equal(normalizeAuthentikBaseUrl('http://localhost:9000/'), 'http://localhost:9000');
  assert.equal(normalizeAuthentikBaseUrl('https://auth.example.com:8443/path?x=1#frag'), 'https://auth.example.com:8443/path');
});

test('normalizeAuthentikBaseUrl: empty and invalid inputs do not throw', () => {
  assert.equal(normalizeAuthentikBaseUrl(''), '');
  assert.equal(normalizeAuthentikBaseUrl('   '), '');
  assert.equal(normalizeAuthentikBaseUrl(undefined), '');
  assert.equal(normalizeAuthentikBaseUrl('ftp://authentik.example.com'), '');
  assert.equal(normalizeAuthentikBaseUrl('not a url'), '');
  assert.equal(normalizeAuthentikBaseUrl('https://user:pass@authentik.example.com'), '');
});

test('normalizeAuthentikSlug: trims and strips edge slashes, rejects unsafe values', () => {
  assert.equal(normalizeAuthentikSlug('  weaver  '), 'weaver');
  assert.equal(normalizeAuthentikSlug('/weaver/'), 'weaver');
  assert.equal(normalizeAuthentikSlug('///weaver.app_1///'), 'weaver.app_1');
  assert.equal(normalizeAuthentikSlug(''), '');
  assert.equal(normalizeAuthentikSlug('   '), '');
  assert.equal(normalizeAuthentikSlug('///'), '');
  assert.equal(normalizeAuthentikSlug('a/b'), '');
  assert.equal(normalizeAuthentikSlug('..'), '');
  assert.equal(normalizeAuthentikSlug('приложение'), '');
  assert.equal(normalizeAuthentikSlug('my app'), '');
});

test('authentikIssuer and authentikDiscoveryUrl', () => {
  assert.equal(authentikIssuer('https://auth.example.com/', 'weaver'), 'https://auth.example.com/application/o/weaver/');
  assert.equal(
    authentikDiscoveryUrl('https://auth.example.com/', 'weaver'),
    'https://auth.example.com/application/o/weaver/.well-known/openid-configuration',
  );
  assert.equal(authentikIssuer('', 'weaver'), '');
  assert.equal(authentikDiscoveryUrl('https://auth.example.com', ''), '');
  assert.equal(authentikIssuer('auth.example.com', '/weaver/'), 'https://auth.example.com/application/o/weaver/');
});

test('oidcRedirectUri uses public_hub_url and falls back to origin', () => {
  assert.equal(
    oidcRedirectUri('https://weaver.example.com/', 'http://localhost:8080', 'authentik'),
    'https://weaver.example.com/api/auth/oidc/authentik/callback',
  );
  assert.equal(
    oidcRedirectUri('', 'http://localhost:8080', 'authentik'),
    'http://localhost:8080/api/auth/oidc/authentik/callback',
  );
  assert.equal(
    oidcRedirectUri('   ', '  http://localhost:8080/  ', 'my-app'),
    'http://localhost:8080/api/auth/oidc/my-app/callback',
  );
  assert.equal(oidcRedirectUri('https://weaver.example.com', 'http://localhost:8080', ''), '');
  assert.equal(oidcRedirectUri('', '', 'authentik'), '');
});

test('buildAuthentikPreset fills fields from base URL and slug', () => {
  const result = buildAuthentikPreset({
    baseUrl: '  auth.example.com/  ',
    slug: '/weaver/ ',
    providerName: 'authentik',
    publicHubUrl: 'https://weaver.example.com',
    origin: 'http://localhost:8080',
  });
  assert.equal(result.base_url, 'https://auth.example.com');
  assert.equal(result.slug, 'weaver');
  assert.equal(result.issuer, 'https://auth.example.com/application/o/weaver/');
  assert.equal(result.discovery_url, 'https://auth.example.com/application/o/weaver/.well-known/openid-configuration');
  assert.equal(result.redirect_uri, 'https://weaver.example.com/api/auth/oidc/authentik/callback');
  assert.deepEqual(result.scopes, ['openid', 'email', 'profile']);
  assert.equal(result.title, 'Authentik');
  assert.equal(result.provider_name, 'authentik');
  assert.deepEqual(result.errors, []);
});

test('buildAuthentikPreset keeps provided provider name and defaults to authentik', () => {
  const custom = buildAuthentikPreset({ baseUrl: 'https://auth.example.com', slug: 'app', providerName: 'corp' });
  assert.equal(custom.provider_name, 'corp');
  assert.equal(custom.redirect_uri, '');
  const fallback = buildAuthentikPreset({ baseUrl: 'https://auth.example.com', slug: 'app', origin: 'http://localhost:8080' });
  assert.equal(fallback.provider_name, AUTHENTIK_PRESET.defaultName);
  assert.equal(fallback.redirect_uri, 'http://localhost:8080/api/auth/oidc/authentik/callback');
});

test('buildAuthentikPreset handles empty and invalid input safely', () => {
  const empty = buildAuthentikPreset();
  assert.equal(empty.issuer, '');
  assert.equal(empty.discovery_url, '');
  assert.equal(empty.redirect_uri, '');
  assert.deepEqual(empty.scopes, ['openid', 'email', 'profile']);
  assert.equal(empty.title, 'Authentik');
  assert.deepEqual(empty.errors, []);

  const invalid = buildAuthentikPreset({
    baseUrl: 'ftp://bad.example.com',
    slug: 'кириллица',
    origin: 'http://localhost:8080',
  });
  assert.equal(invalid.issuer, '');
  assert.equal(invalid.discovery_url, '');
  assert.equal(invalid.errors.length, 2);
  assert.match(invalid.errors[0], /адрес Authentik/i);
  assert.match(invalid.errors[1], /slug/i);

  const onlySlug = buildAuthentikPreset({ slug: 'weaver', origin: 'http://localhost:8080' });
  assert.equal(onlySlug.issuer, '');
  assert.equal(onlySlug.discovery_url, '');
  assert.equal(onlySlug.redirect_uri, 'http://localhost:8080/api/auth/oidc/authentik/callback');
});
