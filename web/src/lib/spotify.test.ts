import { describe, expect, it } from 'vitest';

import { isSpotifyLink } from './spotify';

describe('isSpotifyLink', () => {
  it('recognizes links, intl/embed prefixes, query strings and URIs', () => {
    expect(
      isSpotifyLink(
        'https://open.spotify.com/track/2hhGjYncdykHxnxuqMURnN?si=e1pnO-XUSrOPeUWA_5hFLQ&utm_source=copy-link&context=spotify%3Aplaylist%3A37i9dQZF1E8OQNWfeaKLtN&rowId=61323361366431343038373630636533',
      ),
    ).toBe(true);
    expect(isSpotifyLink('https://open.spotify.com/intl-de/album/2noRn2Aes5aoNVsU6iWThc?si=1')).toBe(true);
    expect(isSpotifyLink('https://open.spotify.com/embed/playlist/37i9dQZF1E8OQNWfeaKLtN')).toBe(true);
    expect(isSpotifyLink('spotify:track:2hhGjYncdykHxnxuqMURnN')).toBe(true);
    expect(isSpotifyLink('https://spotify.link/abc123')).toBe(true);
    expect(isSpotifyLink('https://spotify.app.link/abc123')).toBe(true);
  });

  it('rejects ordinary queries, artist URIs and foreign hosts', () => {
    expect(isSpotifyLink('кино группа крови')).toBe(false);
    expect(isSpotifyLink('spotify:artist:2noRn2Aes5aoNVsU6iWThc')).toBe(false);
    expect(isSpotifyLink('https://open.spotify.com/artist/2noRn2Aes5aoNVsU6iWThc')).toBe(false);
    expect(isSpotifyLink('https://example.com/track/2hhGjYncdykHxnxuqMURnN')).toBe(false);
    expect(isSpotifyLink('javascript:alert(1)')).toBe(false);
    expect(isSpotifyLink('')).toBe(false);
  });
});
