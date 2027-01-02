// Admin storage and library management API (`/api/admin/storage/*` and the existing `/api/library/*` edits).
import { request, withQuery } from './client';

export interface StorageTrackCounts {
  total: number;
  active: number;
  trash: number;
  missing: number;
}

export interface StorageAlbumCounts {
  total: number;
}

export interface StorageBlobCounts {
  total: number;
  audio: number;
  cover: number;
  bytes: number;
  committed: number;
  pending: number;
  deleted: number;
  orphans: number;
  orphan_bytes: number;
}

export interface StorageUploadCounts {
  pending: number;
  count: number;
  bytes: number;
}

export interface StorageOverview {
  backend: string;
  available: boolean;
  cache_bytes: number;
  cache_max_bytes: number;
  error: string | null;
  tracks: StorageTrackCounts;
  albums: StorageAlbumCounts;
  blobs: StorageBlobCounts;
  uploads: StorageUploadCounts;
}

export type TrackStatus = 'all' | 'active' | 'trash' | 'missing';
export type BlobKind = 'audio' | 'cover';
export type BlobStatus = 'committed' | 'pending' | 'deleted';

export interface StorageTrack {
  id: number;
  uid: string;
  title: string;
  artist: string;
  album: string | null;
  album_id: number | null;
  album_uid: string | null;
  album_has_cover: boolean;
  track_no: number | null;
  disc_no: number | null;
  genre: string | null;
  path: string | null;
  size: number;
  duration_s: number | null;
  codec: string | null;
  bitrate_kbps: number | null;
  source: string | null;
  source_url: string | null;
  blob_sha256: string | null;
  blob_status: string | null;
  blob_size: number | null;
  deleted_at: string | null;
  missing_blob: boolean;
  locked: boolean;
  explicit: boolean | null;
  warnings: unknown[];
  added_by: number | null;
}

export interface StorageTracksOut {
  total: number;
  items: StorageTrack[];
}

export interface StorageAlbum {
  id: number;
  uid: string;
  title: string;
  album_artist: string;
  year: number | null;
  genre: string | null;
  release_type: string | null;
  has_cover: boolean;
  cover_sha256: string | null;
  tracks_active: number;
  tracks_trash: number;
  bytes: number;
  created_at: string;
  updated_at: string;
}

export interface StorageAlbumsOut {
  total: number;
  items: StorageAlbum[];
}

export interface StorageBlob {
  sha256: string;
  kind: string;
  status: string;
  size: number;
  content_type: string | null;
  created_at: string;
  committed_at: string | null;
  verified_at: string | null;
  object_key: string;
  tracks_refs: number;
  albums_refs: number;
  orphan: boolean;
  manifest_key: string | null;
}

export interface StorageBlobsOut {
  total: number;
  items: StorageBlob[];
}

export interface StorageGcOut {
  ok: boolean;
  objects: number;
  rows: number;
  keys: number;
}

export interface StoragePurgeOut {
  ok: boolean;
  purged: number;
}

export interface TrackPatch {
  title?: string;
  artist?: string;
  track_no?: number | null;
  disc_no?: number | null;
  genre?: string | null;
  explicit?: boolean | null;
}

export interface AlbumPatch {
  title?: string;
  album_artist?: string;
  year?: number | null;
  genre?: string | null;
  release_type?: 'album' | 'single' | 'ep' | 'compilation';
}

export interface TracksMoveIn {
  track_ids: number[];
  album_id: number;
}

export interface AlbumMergeIn {
  source_ids: number[];
  target_id: number;
}

export interface LibraryAlbumOut {
  uid: string;
  id: number | null;
  title: string;
  album_artist: string;
  track_count: number;
  has_cover: boolean;
}

export interface LibraryTrackOut {
  uid: string;
  id: number | null;
  title: string;
  artist: string;
  album: string | null;
  album_id: number | null;
}

export interface AlbumQuery extends Record<string, string | number | boolean | null | undefined> {
  q?: string;
  limit?: number;
  offset?: number;
}

export interface TrackQuery extends AlbumQuery {
  status?: TrackStatus;
  album_id?: number;
}

export interface BlobQuery extends AlbumQuery {
  kind?: BlobKind;
  status?: BlobStatus;
  orphan?: boolean;
}

export const storageApi = {
  overview: () => request<StorageOverview>('GET', '/api/admin/storage/overview'),
  tracks: (params: TrackQuery = {}) => request<StorageTracksOut>('GET', withQuery('/api/admin/storage/tracks', params)),
  albums: (params: AlbumQuery = {}) => request<StorageAlbumsOut>('GET', withQuery('/api/admin/storage/albums', params)),
  blobs: (params: BlobQuery = {}) => request<StorageBlobsOut>('GET', withQuery('/api/admin/storage/blobs', params)),
  gc: () => request<StorageGcOut>('POST', '/api/admin/storage/gc'),
  purgeTrash: () => request<StoragePurgeOut>('POST', '/api/admin/storage/trash/purge'),
  deleteTrackPermanent: (ref: number | string) =>
    request<{ ok: boolean }>('DELETE', `/api/admin/storage/tracks/${encodeURIComponent(String(ref))}`),
  blobContentUrl: (sha256: string, download = false) =>
    `/api/admin/storage/blobs/${encodeURIComponent(sha256)}/content${download ? '?download=1' : ''}`,
  albumCoverUrl: (uid: string, size?: number) =>
    `/api/library/albums/${encodeURIComponent(uid)}/cover${size ? `?size=${size}` : ''}`,
  patchTrack: (ref: number | string, body: TrackPatch) =>
    request<LibraryTrackOut>('PATCH', `/api/library/tracks/${encodeURIComponent(String(ref))}`, { body }),
  patchAlbum: (ref: number | string, body: AlbumPatch) =>
    request<LibraryAlbumOut>('PATCH', `/api/library/albums/${encodeURIComponent(String(ref))}`, { body }),
  uploadAlbumCover: (ref: number | string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<LibraryAlbumOut>('PUT', `/api/library/albums/${encodeURIComponent(String(ref))}/cover`, {
      body: form,
    });
  },
  moveTracks: (body: TracksMoveIn) => request<LibraryAlbumOut>('POST', '/api/library/tracks/move', { body }),
  mergeAlbums: (body: AlbumMergeIn) => request<LibraryAlbumOut>('POST', '/api/library/albums/merge', { body }),
  trashTrack: (ref: number | string) =>
    request<{ ok: boolean }>('DELETE', `/api/library/tracks/${encodeURIComponent(String(ref))}`),
  restoreTrack: (ref: number | string) =>
    request<{ ok: boolean }>('POST', `/api/library/tracks/${encodeURIComponent(String(ref))}/restore`),
};
