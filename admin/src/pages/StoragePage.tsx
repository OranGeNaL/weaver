import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError, errorMessage } from '../api/client';
import {
  storageApi,
  type AlbumPatch,
  type BlobKind,
  type BlobStatus,
  type StorageAlbum,
  type StorageBlob,
  type StorageOverview,
  type StorageTrack,
  type TrackPatch,
  type TrackStatus,
} from '../api/storage';
import { Icon } from '../components/Icon';
import { Banner, Button, Empty, Loading, PageHeader, Segmented, Sheet, Spinner } from '../components/ui';
import { fmtDate, fmtNum, fmtWhen, plural } from '../format';

type Tab = 'tracks' | 'albums' | 'blobs';
type OrphanFilter = '' | 'true' | 'false';

const PAGE = 50;

const TRACK_STATUSES: Array<{ value: TrackStatus; label: string }> = [
  { value: 'all', label: 'Все' },
  { value: 'active', label: 'Активные' },
  { value: 'trash', label: 'В корзине' },
  { value: 'missing', label: 'Битые' },
];

const RELEASE_TYPES = [
  { value: '', label: '—' },
  { value: 'album', label: 'Альбом' },
  { value: 'single', label: 'Сингл' },
  { value: 'ep', label: 'EP' },
  { value: 'compilation', label: 'Сборник' },
];

const BLOB_KINDS: Record<string, string> = { audio: 'аудио', cover: 'обложка' };
const BLOB_STATUSES: Record<string, string> = {
  committed: 'подтверждён',
  pending: 'ожидает',
  deleted: 'удалён',
};

function fmtBytes(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  if (value < 1024) return `${value} Б`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1).replace('.', ',')} КБ`;
  if (value < 1024 ** 3) return `${(value / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`;
  return `${(value / 1024 ** 3).toFixed(2).replace('.', ',')} ГБ`;
}

function fmtDuration(seconds: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  const total = Math.max(0, Math.round(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function parseTab(value: string | null): Tab {
  return value === 'albums' || value === 'blobs' ? value : 'tracks';
}

function parseTrackStatus(value: string | null): TrackStatus {
  return TRACK_STATUSES.some((option) => option.value === value) ? (value as TrackStatus) : 'all';
}

function parseAlbumId(value: string | null): number | undefined {
  if (!value) return undefined;
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : undefined;
}

function authError(err: unknown, onUnauthorized: () => void): string {
  if (err instanceof ApiError && err.status === 401) {
    onUnauthorized();
    return 'Требуется вход';
  }
  return errorMessage(err);
}

interface PageProps {
  query: URLSearchParams;
  onUnauthorized: () => void;
}

export function StoragePage({ query, onUnauthorized }: PageProps) {
  const [initial] = useState(() => ({
    tab: parseTab(query.get('tab')),
    q: query.get('q') ?? '',
    status: parseTrackStatus(query.get('status')),
    albumId: parseAlbumId(query.get('album_id')),
  }));
  const [overview, setOverview] = useState<StorageOverview>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [mutationError, setMutationError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [toolBusy, setToolBusy] = useState<'gc' | 'purge' | null>(null);
  const [tab, setTab] = useState<Tab>(initial.tab);
  const [refreshToken, setRefreshToken] = useState(0);
  const [trackAlbumId, setTrackAlbumId] = useState<number | undefined>(initial.albumId);

  const loadOverview = useCallback(async () => {
    setError(undefined);
    try {
      setOverview(await storageApi.overview());
    } catch (err) {
      setError(authError(err, onUnauthorized));
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const refreshAll = () => {
    void loadOverview();
    setRefreshToken((value) => value + 1);
  };

  const runGc = async () => {
    if (
      !window.confirm(
        'Запустить сборку мусора? Будут удалены только объекты без ссылок старше срока TTL; свежие объекты останутся до следующего запуска.',
      )
    ) {
      return;
    }
    setToolBusy('gc');
    setMutationError(undefined);
    setNotice(undefined);
    try {
      const result = await storageApi.gc();
      setNotice(
        `Очистка завершена: удалено объектов ${result.objects}, строк ${result.rows}, лишних ключей ${result.keys}.`,
      );
      refreshAll();
    } catch (err) {
      setMutationError(authError(err, onUnauthorized));
    } finally {
      setToolBusy(null);
    }
  };

  const purgeTrash = async () => {
    const count = overview?.tracks.trash ?? 0;
    if (
      !window.confirm(
        `Удалить ${count} ${plural(count, ['трек', 'трека', 'треков'])} из корзины навсегда? Альбомы без треков также будут удалены; blob-объекты освободит очистка.`,
      )
    ) {
      return;
    }
    setToolBusy('purge');
    setMutationError(undefined);
    setNotice(undefined);
    try {
      const result = await storageApi.purgeTrash();
      setNotice(`Корзина очищена: удалено ${result.purged} ${plural(result.purged, ['трек', 'трека', 'треков'])}.`);
      refreshAll();
    } catch (err) {
      setMutationError(authError(err, onUnauthorized));
    } finally {
      setToolBusy(null);
    }
  };

  const trashCount = overview?.tracks.trash ?? 0;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Хранилище"
        right={
          <Button small onClick={refreshAll} disabled={loading}>
            Обновить
          </Button>
        }
      />
      <p className="text-sm text-muted">
        Просмотр файлов, альбомов и blob-объектов библиотеки и управление ими. Метаданные и обложки меняются через
        библиотеку, физические объекты неизменяемы и освобождаются только сборкой мусора.
      </p>

      {error ? (
        <Banner kind="error">
          {error}
          <button type="button" className="ml-2 underline" onClick={() => void loadOverview()}>
            Повторить
          </button>
        </Banner>
      ) : null}
      {mutationError ? <Banner kind="error">{mutationError}</Banner> : null}
      {notice ? <Banner kind="notice">{notice}</Banner> : null}
      {overview?.error ? <Banner kind="warning">{overview.error}</Banner> : null}
      {overview && !overview.available ? (
        <Banner kind="warning">Хранилище сейчас недоступно: просмотр списков работает, скачивание может не отвечать.</Banner>
      ) : null}

      {loading && !overview ? (
        <Loading />
      ) : overview ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
            <Tile
              label="Хранилище"
              value={`${overview.backend} · ${overview.available ? 'доступно' : 'недоступно'}`}
              hint={`Кэш: ${fmtBytes(overview.cache_bytes)} из ${fmtBytes(overview.cache_max_bytes)}`}
            />
            <Tile
              label="Файлы (треки)"
              value={`${fmtNum(overview.tracks.active)} активных`}
              hint={`Всего ${fmtNum(overview.tracks.total)} · в корзине ${fmtNum(overview.tracks.trash)} · битых ${fmtNum(overview.tracks.missing)}`}
            />
            <Tile label="Альбомы" value={fmtNum(overview.albums.total)} hint="Включая пустые и с корзиной" />
            <Tile
              label="Объекты"
              value={`${fmtNum(overview.blobs.total)} · ${fmtBytes(overview.blobs.bytes)}`}
              hint={`Аудио ${fmtNum(overview.blobs.audio)} · обложки ${fmtNum(overview.blobs.cover)}`}
            />
            <Tile
              label="Сироты"
              value={`${fmtNum(overview.blobs.orphans)} · ${fmtBytes(overview.blobs.orphan_bytes)}`}
              hint="Без ссылок треков и альбомов"
            />
            <Tile
              label="Статусы blob"
              value={`${fmtNum(overview.blobs.committed)} подтверждено`}
              hint={`Ожидает ${fmtNum(overview.blobs.pending)} · удалено ${fmtNum(overview.blobs.deleted)}`}
            />
            <Tile
              label="Загрузки"
              value={`${fmtNum(overview.uploads.pending)} ожидает`}
              hint={`Всего ${fmtNum(overview.uploads.count)} · ${fmtBytes(overview.uploads.bytes)} в ожидании`}
            />
          </div>

          <section className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0 text-xs text-dim">
              «Запустить очистку» вызывает GC: удаляет blob-объекты без ссылок и строки после TTL, а также лишние
              ключи в бакете. «Очистить корзину» удаляет строки треков из корзины навсегда; объекты освободит GC.
            </div>
            <div className="flex shrink-0 flex-wrap gap-2">
              <Button small busy={toolBusy === 'gc'} onClick={() => void runGc()} disabled={toolBusy !== null}>
                Запустить очистку
              </Button>
              <Button
                small
                variant="danger"
                busy={toolBusy === 'purge'}
                onClick={() => void purgeTrash()}
                disabled={toolBusy !== null || trashCount === 0}
                title={trashCount === 0 ? 'Корзина пуста' : undefined}
              >
                Очистить корзину ({fmtNum(trashCount)})
              </Button>
            </div>
          </section>

          <Segmented
            value={tab}
            onChange={setTab}
            label="Разделы хранилища"
            options={[
              { value: 'tracks', label: 'Файлы' },
              { value: 'albums', label: 'Альбомы' },
              { value: 'blobs', label: 'Объекты' },
            ]}
          />

          {tab === 'tracks' ? (
            <TracksTab
              refreshToken={refreshToken}
              initialQ={initial.q}
              initialStatus={initial.status}
              albumId={trackAlbumId}
              onClearAlbum={() => setTrackAlbumId(undefined)}
              onChanged={() => void loadOverview()}
              onUnauthorized={onUnauthorized}
            />
          ) : null}
          {tab === 'albums' ? (
            <AlbumsTab
              refreshToken={refreshToken}
              initialQ={initial.q}
              onChanged={() => void loadOverview()}
              onShowTracks={(album) => {
                setTrackAlbumId(album.id);
                setTab('tracks');
              }}
              onUnauthorized={onUnauthorized}
            />
          ) : null}
          {tab === 'blobs' ? (
            <BlobsTab refreshToken={refreshToken} initialQ={initial.q} onUnauthorized={onUnauthorized} />
          ) : null}
          <p className="text-xs text-dim">
            Предпросмотр и скачивание идут только через Hub и тот же origin (CSP админки разрешает media-src
            &apos;self&apos;); прямые ссылки на бакет и файловую систему не используются.
          </p>
        </>
      ) : null}
    </div>
  );
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-surface p-3">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-0.5 break-words text-sm font-semibold">{value}</div>
      {hint ? <div className="mt-0.5 break-words text-xs text-dim">{hint}</div> : null}
    </div>
  );
}

// --- tracks -------------------------------------------------------------------------------

interface TracksTabProps {
  refreshToken: number;
  initialQ: string;
  initialStatus: TrackStatus;
  albumId: number | undefined;
  onClearAlbum: () => void;
  onChanged: () => void;
  onUnauthorized: () => void;
}

function TracksTab({ refreshToken, initialQ, initialStatus, albumId, onClearAlbum, onChanged, onUnauthorized }: TracksTabProps) {
  const [qInput, setQInput] = useState(initialQ);
  const [q, setQ] = useState(initialQ);
  const [status, setStatus] = useState<TrackStatus>(initialStatus);
  const [items, setItems] = useState<StorageTrack[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [actionError, setActionError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<StorageTrack>();
  const [moving, setMoving] = useState<StorageTrack>();

  const load = useCallback(
    async (offset: number, append: boolean) => {
      if (append) setLoadingMore(true);
      else setLoading(true);
      setError(undefined);
      try {
        const res = await storageApi.tracks({
          q: q || undefined,
          status,
          album_id: albumId,
          limit: PAGE,
          offset,
        });
        setItems((current) => (append ? [...current, ...res.items] : res.items));
        setTotal(res.total);
      } catch (err) {
        setError(authError(err, onUnauthorized));
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [q, status, albumId, onUnauthorized],
  );

  useEffect(() => {
    void load(0, false);
  }, [load, refreshToken]);

  const reload = useCallback(async () => {
    await load(0, false);
    onChanged();
  }, [load, onChanged]);

  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    if (qInput.trim() === q) void load(0, false);
    else setQ(qInput.trim());
  };

  const trash = async (track: StorageTrack) => {
    if (!window.confirm(`Переместить «${track.title}» в корзину? Трек можно восстановить до истечения срока хранения.`)) {
      return;
    }
    setBusy(true);
    setActionError(undefined);
    setNotice(undefined);
    try {
      await storageApi.trashTrack(track.uid);
      setNotice(`Трек «${track.title}» перемещён в корзину`);
      await reload();
    } catch (err) {
      setActionError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  const restore = async (track: StorageTrack) => {
    setBusy(true);
    setActionError(undefined);
    setNotice(undefined);
    try {
      await storageApi.restoreTrack(track.uid);
      setNotice(`Трек «${track.title}» восстановлен`);
      await reload();
    } catch (err) {
      setActionError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  const permanentDelete = async (track: StorageTrack) => {
    if (
      !window.confirm(
        `Удалить трек «${track.title}» навсегда? Строка трека и опустевший альбом будут удалены без возможности восстановления.`,
      )
    ) {
      return;
    }
    setBusy(true);
    setActionError(undefined);
    setNotice(undefined);
    try {
      await storageApi.deleteTrackPermanent(track.uid);
      setNotice(`Трек «${track.title}» удалён навсегда`);
      await reload();
    } catch (err) {
      setActionError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <form className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-3 sm:flex-row sm:items-end" onSubmit={submitSearch}>
        <label className="min-w-0 flex-1">
          <span className="mb-1 block text-xs text-muted">Поиск по файлам</span>
          <input
            className="input"
            type="search"
            value={qInput}
            onChange={(event) => setQInput(event.target.value)}
            placeholder="Название, исполнитель, альбом, путь или sha256"
            aria-label="Поиск по файлам"
          />
        </label>
        <label className="sm:w-44">
          <span className="mb-1 block text-xs text-muted">Статус</span>
          <select
            className="input"
            value={status}
            onChange={(event) => setStatus(event.target.value as TrackStatus)}
            aria-label="Статус треков"
          >
            {TRACK_STATUSES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <Button small variant="primary" type="submit">
          Найти
        </Button>
      </form>

      {albumId !== undefined ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="badge bg-info/15 text-info">Фильтр по альбому #{albumId}</span>
          <button type="button" className="text-xs text-muted underline hover:text-fg" onClick={onClearAlbum}>
            Сбросить фильтр альбома
          </button>
        </div>
      ) : null}

      {error ? (
        <Banner kind="error">
          {error}
          <button type="button" className="ml-2 underline" onClick={() => void load(0, false)}>
            Повторить
          </button>
        </Banner>
      ) : null}
      {actionError ? <Banner kind="error">{actionError}</Banner> : null}
      {notice ? <Banner kind="notice">{notice}</Banner> : null}

      <p className="text-xs text-dim">Найдено: {fmtNum(total)}</p>

      {loading && items.length === 0 ? <Loading /> : null}
      {!loading && items.length === 0 ? (
        <Empty icon="note" title="Файлы не найдены" text="Измените поисковый запрос или фильтр статуса." />
      ) : null}

      <ul className="space-y-3">
        {items.map((track) => (
          <li key={track.uid} className="rounded-xl border border-line bg-surface p-3 sm:p-4">
            <div className="flex min-w-0 items-start gap-3">
              <div className="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-raised text-dim">
                {track.album_uid && track.album_has_cover ? (
                  <img
                    src={storageApi.albumCoverUrl(track.album_uid, 64)}
                    alt=""
                    className="h-full w-full object-cover"
                    loading="lazy"
                  />
                ) : (
                  <Icon name="note" size={22} />
                )}
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="break-words font-semibold">{track.title}</h3>
                  {track.deleted_at ? <span className="badge bg-danger/15 text-danger">в корзине</span> : null}
                  {track.missing_blob ? <span className="badge bg-warn/15 text-warn">нет blob</span> : null}
                  {track.explicit ? <span className="badge bg-raised text-muted">18+</span> : null}
                </div>
                <p className="break-words text-sm text-muted">
                  {track.artist}
                  {track.album ? ` — ${track.album}` : ''}
                </p>
                <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 text-xs text-dim sm:grid-cols-2">
                  <Meta label="Путь" value={track.path ?? '—'} mono />
                  <Meta label="Размер" value={fmtBytes(track.size)} />
                  <Meta label="Длительность" value={fmtDuration(track.duration_s)} />
                  <Meta
                    label="Кодек / битрейт"
                    value={[track.codec, track.bitrate_kbps ? `${track.bitrate_kbps} кбит/с` : null].filter(Boolean).join(' · ') || '—'}
                  />
                  <Meta label="Источник" value={track.source ?? '—'} />
                  <Meta
                    label="Blob"
                    value={
                      track.blob_sha256
                        ? `${track.blob_sha256.slice(0, 12)}… · ${track.blob_status ?? '—'}`
                        : '—'
                    }
                    mono
                    title={track.blob_sha256 ?? undefined}
                  />
                  <Meta label="Обновлён" value={track.deleted_at ? `в корзине ${fmtWhen(track.deleted_at)}` : '—'} />
                  {track.added_by != null ? <Meta label="Добавил пользователь" value={`#${track.added_by}`} /> : null}
                </dl>
                {track.warnings.length > 0 ? (
                  <p className="mt-2 break-words text-xs text-warn">Предупреждения: {JSON.stringify(track.warnings)}</p>
                ) : null}
              </div>
            </div>

            {track.blob_sha256 && track.blob_status !== 'deleted' ? (
              <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
                <audio
                  controls
                  preload="none"
                  src={storageApi.blobContentUrl(track.blob_sha256)}
                  aria-label={`Предпросмотр ${track.title}`}
                  className="w-full sm:max-w-md"
                />
                <a className="btn-secondary" href={storageApi.blobContentUrl(track.blob_sha256, true)}>
                  Скачать
                </a>
              </div>
            ) : null}

            <div className="mt-3 flex flex-wrap gap-2">
              <Button small onClick={() => setEditing(track)} disabled={busy}>
                Изменить
              </Button>
              <Button small onClick={() => setMoving(track)} disabled={busy}>
                Переместить
              </Button>
              {track.deleted_at ? (
                <Button small onClick={() => void restore(track)} disabled={busy}>
                  Восстановить
                </Button>
              ) : (
                <Button small variant="danger" onClick={() => void trash(track)} disabled={busy}>
                  В корзину
                </Button>
              )}
              {track.deleted_at ? (
                <Button small variant="danger" onClick={() => void permanentDelete(track)} disabled={busy}>
                  Удалить навсегда
                </Button>
              ) : null}
            </div>
          </li>
        ))}
      </ul>

      {items.length < total ? (
        <div className="flex justify-center">
          <Button small busy={loadingMore} onClick={() => void load(items.length, true)}>
            Показать ещё ({fmtNum(items.length)} из {fmtNum(total)})
          </Button>
        </div>
      ) : null}

      {editing ? (
        <TrackEditSheet
          track={editing}
          onClose={() => setEditing(undefined)}
          onSaved={reload}
          onUnauthorized={onUnauthorized}
        />
      ) : null}
      {moving ? (
        <MoveTrackSheet
          track={moving}
          onClose={() => setMoving(undefined)}
          onMoved={async () => {
            setNotice(`Трек «${moving.title}» перемещён`);
            await reload();
          }}
          onUnauthorized={onUnauthorized}
        />
      ) : null}
    </div>
  );
}

function Meta({ label, value, mono, title }: { label: string; value: string; mono?: boolean; title?: string }) {
  return (
    <div className="flex min-w-0 flex-wrap gap-x-1">
      <dt>{label}:</dt>
      <dd className={`min-w-0 break-words text-muted ${mono ? 'font-mono' : ''}`} title={title}>
        {value}
      </dd>
    </div>
  );
}

interface TrackEditSheetProps {
  track: StorageTrack;
  onClose: () => void;
  onSaved: () => Promise<void>;
  onUnauthorized: () => void;
}

function TrackEditSheet({ track, onClose, onSaved, onUnauthorized }: TrackEditSheetProps) {
  const [title, setTitle] = useState(track.title);
  const [artist, setArtist] = useState(track.artist);
  const [trackNo, setTrackNo] = useState(track.track_no != null ? String(track.track_no) : '');
  const [discNo, setDiscNo] = useState(track.disc_no != null ? String(track.disc_no) : '');
  const [genre, setGenre] = useState(track.genre ?? '');
  const [explicit, setExplicit] = useState(track.explicit == null ? '' : String(track.explicit));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim() || !artist.trim()) {
      setError('Название и исполнитель обязательны');
      return;
    }
    const parseIntOrNull = (value: string, label: string): number | null | undefined => {
      if (!value.trim()) return null;
      const n = Number(value);
      if (!Number.isInteger(n) || n < 0) {
        setError(`${label}: введите целое неотрицательное число`);
        return undefined;
      }
      return n;
    };
    const parsedTrackNo = parseIntOrNull(trackNo, 'Номер трека');
    const parsedDiscNo = parseIntOrNull(discNo, 'Номер диска');
    if (parsedTrackNo === undefined || parsedDiscNo === undefined) return;
    const body: TrackPatch = {
      title: title.trim(),
      artist: artist.trim(),
      track_no: parsedTrackNo,
      disc_no: parsedDiscNo,
      genre: genre.trim() || null,
      explicit: explicit === '' ? null : explicit === 'true',
    };
    setBusy(true);
    setError(undefined);
    try {
      await storageApi.patchTrack(track.uid, body);
      await onSaved();
      onClose();
    } catch (err) {
      setError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Sheet open onClose={onClose} title="Изменить трек">
      <form className="space-y-3" onSubmit={submit}>
        {error ? <Banner kind="error">{error}</Banner> : null}
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Название</span>
          <input className="input" value={title} maxLength={512} onChange={(e) => setTitle(e.target.value)} disabled={busy} />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Исполнитель</span>
          <input className="input" value={artist} maxLength={512} onChange={(e) => setArtist(e.target.value)} disabled={busy} />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Номер трека</span>
            <input className="input" inputMode="numeric" value={trackNo} onChange={(e) => setTrackNo(e.target.value)} disabled={busy} />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Номер диска</span>
            <input className="input" inputMode="numeric" value={discNo} onChange={(e) => setDiscNo(e.target.value)} disabled={busy} />
          </label>
        </div>
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Жанр</span>
          <input className="input" value={genre} maxLength={128} onChange={(e) => setGenre(e.target.value)} disabled={busy} />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Explicit</span>
          <select className="input" value={explicit} onChange={(e) => setExplicit(e.target.value)} disabled={busy}>
            <option value="">не указано</option>
            <option value="true">да</option>
            <option value="false">нет</option>
          </select>
        </label>
        <p className="text-xs text-dim">Меняются только метаданные и логический путь; аудиофайл не перезаписывается.</p>
        <div className="flex justify-end gap-2 pt-1">
          <Button small onClick={onClose} disabled={busy}>
            Отмена
          </Button>
          <Button small variant="primary" type="submit" busy={busy}>
            Сохранить
          </Button>
        </div>
      </form>
    </Sheet>
  );
}

interface MoveTrackSheetProps {
  track: StorageTrack;
  onClose: () => void;
  onMoved: () => Promise<void>;
  onUnauthorized: () => void;
}

function MoveTrackSheet({ track, onClose, onMoved, onUnauthorized }: MoveTrackSheetProps) {
  const [qInput, setQInput] = useState('');
  const [q, setQ] = useState('');
  const [albums, setAlbums] = useState<StorageAlbum[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    storageApi
      .albums({ q: q || undefined, limit: 100 })
      .then((res) => {
        if (!cancelled) setAlbums(res.items);
      })
      .catch((err) => {
        if (!cancelled) setError(authError(err, onUnauthorized));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [q, onUnauthorized]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (selectedId == null) return;
    setBusy(true);
    setError(undefined);
    try {
      await storageApi.moveTracks({ track_ids: [track.id], album_id: selectedId });
      await onMoved();
      onClose();
    } catch (err) {
      setError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Sheet open onClose={onClose} title="Переместить трек">
      <form className="space-y-3" onSubmit={submit}>
        {error ? <Banner kind="error">{error}</Banner> : null}
        <p className="text-sm text-muted">
          Трек «{track.title}» → выберите целевой альбом. Файл остаётся неизменным, меняется привязка и логический путь.
        </p>
        <div className="flex gap-2">
          <label className="min-w-0 flex-1">
            <span className="mb-1 block text-xs text-muted">Поиск альбома</span>
            <input
              className="input"
              type="search"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
              placeholder="Название или исполнитель"
              aria-label="Поиск целевого альбома"
            />
          </label>
          <Button small type="button" onClick={() => setQ(qInput.trim())}>
            Найти
          </Button>
        </div>
        {loading ? (
          <div className="flex justify-center py-4">
            <Spinner />
          </div>
        ) : albums.length === 0 ? (
          <p className="text-sm text-muted">Альбомы не найдены.</p>
        ) : (
          <ul className="max-h-64 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
            {albums.map((album) => (
              <li key={album.id}>
                <label className="flex cursor-pointer items-start gap-2 rounded-md p-2 text-sm hover:bg-raised">
                  <input
                    type="radio"
                    name="move-target"
                    className="mt-1"
                    checked={selectedId === album.id}
                    onChange={() => setSelectedId(album.id)}
                    disabled={busy}
                  />
                  <span className="min-w-0">
                    <span className="block break-words font-medium">{album.title}</span>
                    <span className="block break-words text-xs text-muted">
                      {album.album_artist} · активных {album.tracks_active} · в корзине {album.tracks_trash}
                      {album.id === track.album_id ? ' · текущий альбом' : ''}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        )}
        <div className="flex justify-end gap-2 pt-1">
          <Button small onClick={onClose} disabled={busy}>
            Отмена
          </Button>
          <Button small variant="primary" type="submit" busy={busy} disabled={selectedId == null}>
            Переместить
          </Button>
        </div>
      </form>
    </Sheet>
  );
}

// --- albums -------------------------------------------------------------------------------

interface AlbumsTabProps {
  refreshToken: number;
  initialQ: string;
  onChanged: () => void;
  onShowTracks: (album: StorageAlbum) => void;
  onUnauthorized: () => void;
}

function AlbumsTab({ refreshToken, initialQ, onChanged, onShowTracks, onUnauthorized }: AlbumsTabProps) {
  const [qInput, setQInput] = useState(initialQ);
  const [q, setQ] = useState(initialQ);
  const [items, setItems] = useState<StorageAlbum[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [editing, setEditing] = useState<StorageAlbum>();
  const [merging, setMerging] = useState<StorageAlbum>();

  const load = useCallback(
    async (offset: number, append: boolean) => {
      if (append) setLoadingMore(true);
      else setLoading(true);
      setError(undefined);
      try {
        const res = await storageApi.albums({ q: q || undefined, limit: PAGE, offset });
        setItems((current) => (append ? [...current, ...res.items] : res.items));
        setTotal(res.total);
      } catch (err) {
        setError(authError(err, onUnauthorized));
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [q, onUnauthorized],
  );

  useEffect(() => {
    void load(0, false);
  }, [load, refreshToken]);

  const reload = useCallback(async () => {
    await load(0, false);
    onChanged();
  }, [load, onChanged]);

  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    if (qInput.trim() === q) void load(0, false);
    else setQ(qInput.trim());
  };

  return (
    <div className="space-y-4">
      <form className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-3 sm:flex-row sm:items-end" onSubmit={submitSearch}>
        <label className="min-w-0 flex-1">
          <span className="mb-1 block text-xs text-muted">Поиск по альбомам</span>
          <input
            className="input"
            type="search"
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
            placeholder="Название или исполнитель альбома"
            aria-label="Поиск по альбомам"
          />
        </label>
        <Button small variant="primary" type="submit">
          Найти
        </Button>
      </form>

      {error ? (
        <Banner kind="error">
          {error}
          <button type="button" className="ml-2 underline" onClick={() => void load(0, false)}>
            Повторить
          </button>
        </Banner>
      ) : null}
      {notice ? <Banner kind="notice">{notice}</Banner> : null}
      <p className="text-xs text-dim">Альбомов: {fmtNum(total)}</p>

      {loading && items.length === 0 ? <Loading /> : null}
      {!loading && items.length === 0 ? (
        <Empty icon="disc" title="Альбомы не найдены" text="Измените поисковый запрос." />
      ) : null}

      <ul className="space-y-3">
        {items.map((album) => (
          <li key={album.uid} className="rounded-xl border border-line bg-surface p-3 sm:p-4">
            <div className="flex min-w-0 items-start gap-3">
              <div className="flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-raised text-dim">
                {album.has_cover ? (
                  <img
                    src={storageApi.albumCoverUrl(album.uid, 128)}
                    alt={`Обложка ${album.title}`}
                    className="h-full w-full object-cover"
                    loading="lazy"
                  />
                ) : (
                  <Icon name="disc" size={24} />
                )}
              </div>
              <div className="min-w-0 flex-1">
                <h3 className="break-words font-semibold">{album.title}</h3>
                <p className="break-words text-sm text-muted">{album.album_artist}</p>
                <div className="mt-1 flex flex-wrap gap-2 text-xs text-dim">
                  <span>{album.year ?? 'год не указан'}</span>
                  {album.release_type ? <span>{album.release_type}</span> : null}
                  {album.genre ? <span>{album.genre}</span> : null}
                  <span className="badge bg-raised text-muted">активных {album.tracks_active}</span>
                  <span className="badge bg-raised text-muted">в корзине {album.tracks_trash}</span>
                  <span className="badge bg-raised text-muted">{fmtBytes(album.bytes)}</span>
                  {album.cover_sha256 ? (
                    <span className="font-mono" title={album.cover_sha256}>
                      cover {album.cover_sha256.slice(0, 12)}…
                    </span>
                  ) : (
                    <span>без обложки</span>
                  )}
                </div>
                <p className="mt-1 text-xs text-dim">
                  обновлён {fmtWhen(album.updated_at)} · создан {fmtDate(album.created_at)}
                </p>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button small onClick={() => setEditing(album)}>
                Редактировать
              </Button>
              <Button small onClick={() => setMerging(album)}>
                Объединить
              </Button>
              <Button small onClick={() => onShowTracks(album)}>
                Файлы альбома
              </Button>
            </div>
          </li>
        ))}
      </ul>

      {items.length < total ? (
        <div className="flex justify-center">
          <Button small busy={loadingMore} onClick={() => void load(items.length, true)}>
            Показать ещё ({fmtNum(items.length)} из {fmtNum(total)})
          </Button>
        </div>
      ) : null}

      {editing ? (
        <AlbumEditSheet
          album={editing}
          onClose={() => setEditing(undefined)}
          onSaved={async () => {
            setNotice(`Альбом «${editing.title}» сохранён`);
            await reload();
          }}
          onUnauthorized={onUnauthorized}
        />
      ) : null}
      {merging ? (
        <MergeAlbumsSheet
          source={merging}
          onClose={() => setMerging(undefined)}
          onMerged={async () => {
            setNotice(`Альбом «${merging.title}» объединён с целевым`);
            await reload();
          }}
          onUnauthorized={onUnauthorized}
        />
      ) : null}
    </div>
  );
}

interface AlbumEditSheetProps {
  album: StorageAlbum;
  onClose: () => void;
  onSaved: () => Promise<void>;
  onUnauthorized: () => void;
}

function AlbumEditSheet({ album, onClose, onSaved, onUnauthorized }: AlbumEditSheetProps) {
  const [title, setTitle] = useState(album.title);
  const [artist, setArtist] = useState(album.album_artist);
  const [year, setYear] = useState(album.year != null ? String(album.year) : '');
  const [genre, setGenre] = useState(album.genre ?? '');
  const [releaseType, setReleaseType] = useState(album.release_type ?? '');
  const [coverFile, setCoverFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim() || !artist.trim()) {
      setError('Название и исполнитель альбома обязательны');
      return;
    }
    let parsedYear: number | null = null;
    if (year.trim()) {
      const n = Number(year);
      if (!Number.isInteger(n) || n < 1000 || n > 9999) {
        setError('Год: введите целое число от 1000 до 9999');
        return;
      }
      parsedYear = n;
    }
    const body: AlbumPatch = {
      title: title.trim(),
      album_artist: artist.trim(),
      year: parsedYear,
    };
    if (genre.trim()) body.genre = genre.trim();
    if (releaseType) body.release_type = releaseType as NonNullable<AlbumPatch['release_type']>;
    setBusy(true);
    setError(undefined);
    try {
      await storageApi.patchAlbum(album.uid, body);
      if (coverFile) await storageApi.uploadAlbumCover(album.uid, coverFile);
      await onSaved();
      onClose();
    } catch (err) {
      setError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Sheet open onClose={onClose} title="Редактировать альбом">
      <form className="space-y-3" onSubmit={submit}>
        {error ? <Banner kind="error">{error}</Banner> : null}
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Название альбома</span>
          <input className="input" value={title} maxLength={512} onChange={(e) => setTitle(e.target.value)} disabled={busy} />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Исполнитель альбома</span>
          <input className="input" value={artist} maxLength={512} onChange={(e) => setArtist(e.target.value)} disabled={busy} />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Год</span>
            <input className="input" inputMode="numeric" value={year} onChange={(e) => setYear(e.target.value)} disabled={busy} />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Тип релиза</span>
            <select className="input" value={releaseType} onChange={(e) => setReleaseType(e.target.value)} disabled={busy}>
              {RELEASE_TYPES.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Жанр</span>
          <input className="input" value={genre} maxLength={128} onChange={(e) => setGenre(e.target.value)} disabled={busy} />
        </label>
        <div className="space-y-2 rounded-lg border border-line bg-raised/40 p-3">
          <span className="block text-xs text-muted">Обложка</span>
          {album.has_cover ? (
            <img
              src={storageApi.albumCoverUrl(album.uid, 128)}
              alt={`Текущая обложка ${album.title}`}
              className="h-20 w-20 rounded-lg object-cover"
            />
          ) : (
            <p className="text-xs text-dim">Обложки пока нет.</p>
          )}
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Новый файл обложки (изображение)</span>
            <input
              type="file"
              accept="image/*"
              className="block w-full text-sm text-muted"
              onChange={(e) => setCoverFile(e.target.files?.[0] ?? null)}
              disabled={busy}
            />
          </label>
        </div>
        <div className="flex justify-end gap-2 pt-1">
          <Button small onClick={onClose} disabled={busy}>
            Отмена
          </Button>
          <Button small variant="primary" type="submit" busy={busy}>
            Сохранить
          </Button>
        </div>
      </form>
    </Sheet>
  );
}

interface MergeAlbumsSheetProps {
  source: StorageAlbum;
  onClose: () => void;
  onMerged: () => Promise<void>;
  onUnauthorized: () => void;
}

function MergeAlbumsSheet({ source, onClose, onMerged, onUnauthorized }: MergeAlbumsSheetProps) {
  const [qInput, setQInput] = useState('');
  const [q, setQ] = useState('');
  const [albums, setAlbums] = useState<StorageAlbum[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<StorageAlbum | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    storageApi
      .albums({ q: q || undefined, limit: 100 })
      .then((res) => {
        if (!cancelled) {
          const list = res.items.filter((album) => album.id !== source.id);
          setAlbums(list);
          if (selected && !list.some((album) => album.id === selected.id)) setSelected(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(authError(err, onUnauthorized));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // `selected` is only compared to clear a vanished option; keeping it out avoids reloading the list on selection
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, onUnauthorized]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected) return;
    if (
      !window.confirm(
        `Объединить альбом «${source.title}» в «${selected.title}»? Все треки перейдут в «${selected.title}», пустой исходный альбом будет удалён.`,
      )
    ) {
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      await storageApi.mergeAlbums({ source_ids: [source.id], target_id: selected.id });
      await onMerged();
      onClose();
    } catch (err) {
      setError(authError(err, onUnauthorized));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Sheet open onClose={onClose} title="Объединить альбомы">
      <form className="space-y-3" onSubmit={submit}>
        {error ? <Banner kind="error">{error}</Banner> : null}
        <p className="text-sm text-muted">
          Исходный альбом: «{source.title}» ({source.album_artist}). Выберите целевой альбом — треки исходного перейдут в
          него.
        </p>
        <div className="flex gap-2">
          <label className="min-w-0 flex-1">
            <span className="mb-1 block text-xs text-muted">Поиск целевого альбома</span>
            <input
              className="input"
              type="search"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
              placeholder="Название или исполнитель"
              aria-label="Поиск целевого альбома"
            />
          </label>
          <Button small type="button" onClick={() => setQ(qInput.trim())}>
            Найти
          </Button>
        </div>
        {loading ? (
          <div className="flex justify-center py-4">
            <Spinner />
          </div>
        ) : albums.length === 0 ? (
          <p className="text-sm text-muted">Другие альбомы не найдены.</p>
        ) : (
          <ul className="max-h-64 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
            {albums.map((album) => (
              <li key={album.uid}>
                <label className="flex cursor-pointer items-start gap-2 rounded-md p-2 text-sm hover:bg-raised">
                  <input
                    type="radio"
                    name="merge-target"
                    className="mt-1"
                    checked={selected?.id === album.id}
                    onChange={() => setSelected(album)}
                    disabled={busy}
                  />
                  <span className="min-w-0">
                    <span className="block break-words font-medium">{album.title}</span>
                    <span className="block break-words text-xs text-muted">
                      {album.album_artist} · активных {album.tracks_active} · в корзине {album.tracks_trash}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        )}
        <div className="flex justify-end gap-2 pt-1">
          <Button small onClick={onClose} disabled={busy}>
            Отмена
          </Button>
          <Button small variant="danger" type="submit" busy={busy} disabled={!selected}>
            Объединить
          </Button>
        </div>
      </form>
    </Sheet>
  );
}

// --- blobs --------------------------------------------------------------------------------

interface BlobsTabProps {
  refreshToken: number;
  initialQ: string;
  onUnauthorized: () => void;
}

function BlobsTab({ refreshToken, initialQ, onUnauthorized }: BlobsTabProps) {
  const [qInput, setQInput] = useState(initialQ);
  const [q, setQ] = useState(initialQ);
  const [kind, setKind] = useState<'' | BlobKind>('');
  const [status, setStatus] = useState<'' | BlobStatus>('');
  const [orphan, setOrphan] = useState<OrphanFilter>('');
  const [items, setItems] = useState<StorageBlob[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string>();

  const load = useCallback(
    async (offset: number, append: boolean) => {
      if (append) setLoadingMore(true);
      else setLoading(true);
      setError(undefined);
      try {
        const res = await storageApi.blobs({
          q: q || undefined,
          kind: kind || undefined,
          status: status || undefined,
          orphan: orphan === '' ? undefined : orphan === 'true',
          limit: PAGE,
          offset,
        });
        setItems((current) => (append ? [...current, ...res.items] : res.items));
        setTotal(res.total);
      } catch (err) {
        setError(authError(err, onUnauthorized));
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [q, kind, status, orphan, onUnauthorized],
  );

  useEffect(() => {
    void load(0, false);
  }, [load, refreshToken]);

  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    if (qInput.trim() === q) void load(0, false);
    else setQ(qInput.trim());
  };

  return (
    <div className="space-y-4">
      <form className="space-y-3 rounded-xl border border-line bg-surface p-3" onSubmit={submitSearch}>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <label className="min-w-0 flex-1">
            <span className="mb-1 block text-xs text-muted">Поиск по sha256</span>
            <input
              className="input"
              type="search"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
              placeholder="Начало или часть хеша"
              aria-label="Поиск по sha256"
            />
          </label>
          <Button small variant="primary" type="submit">
            Найти
          </Button>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Тип</span>
            <select className="input" value={kind} onChange={(e) => setKind(e.target.value as '' | BlobKind)} aria-label="Тип объекта">
              <option value="">Все</option>
              <option value="audio">Аудио</option>
              <option value="cover">Обложка</option>
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Статус</span>
            <select
              className="input"
              value={status}
              onChange={(e) => setStatus(e.target.value as '' | BlobStatus)}
              aria-label="Статус объекта"
            >
              <option value="">Все</option>
              <option value="committed">Подтверждён</option>
              <option value="pending">Ожидает</option>
              <option value="deleted">Удалён</option>
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-muted">Сирота</span>
            <select
              className="input"
              value={orphan}
              onChange={(e) => setOrphan(e.target.value as OrphanFilter)}
              aria-label="Фильтр сирот"
            >
              <option value="">Все</option>
              <option value="true">Только сироты</option>
              <option value="false">Только со ссылками</option>
            </select>
          </label>
        </div>
      </form>

      {error ? (
        <Banner kind="error">
          {error}
          <button type="button" className="ml-2 underline" onClick={() => void load(0, false)}>
            Повторить
          </button>
        </Banner>
      ) : null}
      <p className="text-xs text-dim">Объектов: {fmtNum(total)}</p>

      {loading && items.length === 0 ? <Loading /> : null}
      {!loading && items.length === 0 ? (
        <Empty icon="library" title="Объекты не найдены" text="Измените фильтры или поисковый запрос." />
      ) : null}

      <ul className="space-y-3">
        {items.map((blob) => (
          <li key={blob.sha256} className="rounded-xl border border-line bg-surface p-3 sm:p-4">
            <div className="flex flex-wrap items-center gap-2">
              <span className="break-all font-mono text-xs font-semibold" title={blob.sha256}>
                {blob.sha256}
              </span>
              <span className="badge bg-raised text-muted">{BLOB_KINDS[blob.kind] ?? blob.kind}</span>
              <span className={`badge ${blob.status === 'deleted' ? 'bg-danger/15 text-danger' : blob.status === 'pending' ? 'bg-warn/15 text-warn' : 'bg-accent/15 text-accent'}`}>
                {BLOB_STATUSES[blob.status] ?? blob.status}
              </span>
              {blob.orphan ? <span className="badge bg-warn/15 text-warn">сирота</span> : null}
            </div>
            <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 text-xs text-dim sm:grid-cols-2">
              <Meta label="Размер" value={fmtBytes(blob.size)} />
              <Meta label="Тип содержимого" value={blob.content_type ?? '—'} />
              <Meta label="Ключ объекта" value={blob.object_key} mono />
              <Meta label="Ссылки" value={`треки ${blob.tracks_refs} · альбомы ${blob.albums_refs}`} />
              <Meta label="Создан" value={`${fmtDate(blob.created_at)} (${fmtWhen(blob.created_at)})`} />
              <Meta label="Подтверждён" value={blob.committed_at ? `${fmtDate(blob.committed_at)} (${fmtWhen(blob.committed_at)})` : '—'} />
              {blob.verified_at ? <Meta label="Проверен" value={fmtDate(blob.verified_at)} /> : null}
              {blob.manifest_key ? <Meta label="Манифест" value={blob.manifest_key} mono /> : null}
            </dl>

            {blob.status !== 'deleted' ? (
              <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
                {blob.kind === 'cover' && blob.status === 'committed' ? (
                  <img
                    src={storageApi.blobContentUrl(blob.sha256)}
                    alt={`Предпросмотр обложки ${blob.sha256.slice(0, 12)}`}
                    className="h-20 w-20 rounded-lg object-cover"
                    loading="lazy"
                  />
                ) : null}
                {blob.kind === 'audio' && blob.status === 'committed' ? (
                  <audio
                    controls
                    preload="none"
                    src={storageApi.blobContentUrl(blob.sha256)}
                    aria-label={`Предпросмотр аудио ${blob.sha256.slice(0, 12)}`}
                    className="w-full sm:max-w-md"
                  />
                ) : null}
                <a className="btn-secondary" href={storageApi.blobContentUrl(blob.sha256, true)}>
                  Скачать
                </a>
              </div>
            ) : (
              <p className="mt-2 text-xs text-dim">Объект удалён из хранилища; строка остаётся для истории и аудита.</p>
            )}
          </li>
        ))}
      </ul>

      {items.length < total ? (
        <div className="flex justify-center">
          <Button small busy={loadingMore} onClick={() => void load(items.length, true)}>
            Показать ещё ({fmtNum(items.length)} из {fmtNum(total)})
          </Button>
        </div>
      ) : null}

      <p className="text-xs text-dim">
        Объекты неизменяемы: здесь нет прямого редактирования или удаления файла. Освободить место можно только через
        «Запустить очистку» (GC учитывает TTL и общие ссылки треков/альбомов).
      </p>
    </div>
  );
}
