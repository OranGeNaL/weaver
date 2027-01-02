export function fmtDuration(s?: number | null): string {
  if (s == null || !Number.isFinite(s) || s <= 0) return '';
  const total = Math.round(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  const ss = String(sec).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** Total length like "1 ч 12 мин" / "42 мин". */
export function fmtLength(s: number): string {
  const m = Math.round(s / 60);
  if (m < 60) return `${m} мин`;
  return `${Math.floor(m / 60)} ч ${m % 60} мин`;
}

/** The Hub's times are UTC without a zone ("2026-10-20T08:15:00"); JS would read them as local time. */
export function parseTime(iso: string): Date {
  return new Date(/T[\d:.]+$/.test(iso) ? iso + 'Z' : iso);
}

export function fmtDate(iso?: string | null): string {
  if (!iso) return '';
  const d = iso.length === 10 ? new Date(iso + 'T00:00:00') : parseTime(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

export function todayRu(): string {
  return new Date().toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

export function fmtWhen(iso?: string | null): string {
  if (!iso) return '';
  const d = parseTime(iso);
  if (Number.isNaN(d.getTime())) return '';
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 60) return 'только что';
  if (diff < 3600) return `${Math.floor(diff / 60)} мин назад`;
  const time = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  const today = new Date();
  const yest = new Date(Date.now() - 86400000);
  if (d.toDateString() === today.toDateString()) return `сегодня в ${time}`;
  if (d.toDateString() === yest.toDateString()) return `вчера в ${time}`;
  return `${d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' })} в ${time}`;
}

export function plural(n: number, forms: [string, string, string]): string {
  const a = Math.abs(n) % 100;
  const b = a % 10;
  if (a > 10 && a < 20) return forms[2];
  if (b > 1 && b < 5) return forms[1];
  if (b === 1) return forms[0];
  return forms[2];
}

export const tracksWord = (n: number) => `${n} ${plural(n, ['трек', 'трека', 'треков'])}`;

export function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} КБ`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`;
  return `${(bytes / 1024 ** 3).toFixed(1).replace('.', ',')} ГБ`;
}

export function recordTypeLabel(t?: string | null): string {
  switch (t) {
    case 'album':
      return 'Альбом';
    case 'single':
      return 'Сингл';
    case 'ep':
      return 'EP';
    case 'compile':
    case 'compilation':
      return 'Сборник';
    default:
      return t ? t : '';
  }
}

export function yearOf(a: { year?: number | null; release_date?: string | null }): number | null {
  if (a.year) return a.year;
  if (a.release_date) return Number(a.release_date.slice(0, 4)) || null;
  return null;
}

export function providerLabel(p?: string | null): string {
  switch (p) {
    case 'soulseek':
      return 'Soulseek';
    case 'hitmoz':
      return 'hitmoz';
    case 'hitmos_fm':
      return 'hitmos.fm';
    case 'ytdlp':
      return 'YouTube';
    case 'yt_reupload':
      return 'YouTube · перезалив';
    case 'soundcloud':
      return 'SoundCloud';
    case 'slskd':
      return 'Soulseek';
    case 'upload':
      return 'Загрузка';
    default:
      return p ?? '';
  }
}

const WARNING_TEXT: Record<string, string> = {
  possibly_censored: 'Возможно, запикано',
  censored: 'Возможно, запикано',
  silence: 'Возможно, запикано',
  beeped: 'Возможно, запикано',
  low_bitrate: 'Низкий битрейт',
  duration_mismatch: 'Длительность отличается от каталога',
  clean_version: 'Возможно, цензурная версия',
  not_explicit: 'Не помечен как Explicit',
};

/** Warnings are free-form on the backend: a code string, a Russian message, or {code, message}. */
export function warningText(w: unknown): string {
  if (typeof w === 'string') return WARNING_TEXT[w] ?? w;
  if (w && typeof w === 'object') {
    const o = w as Record<string, unknown>;
    for (const k of ['message', 'text', 'msg']) if (typeof o[k] === 'string') return o[k] as string;
    for (const k of ['code', 'kind', 'type']) {
      if (typeof o[k] === 'string') return WARNING_TEXT[o[k] as string] ?? (o[k] as string);
    }
  }
  return String(w);
}

/** progress is 0..1 (or 0..100 — both tolerated). */
export function percent(progress: number): number {
  if (!Number.isFinite(progress)) return 0;
  const p = progress <= 1 ? progress * 100 : progress;
  return Math.max(0, Math.min(100, Math.round(p)));
}

export const DOWNLOAD_ACTIVE = ['queued', 'searching', 'downloading', 'tagging', 'importing'];

export function downloadStatusLabel(status: string, progress = 0): string {
  switch (status) {
    case 'queued':
      return 'В очереди';
    case 'searching':
      return 'Поиск';
    case 'downloading':
      return `Скачивание ${percent(progress)}%`;
    case 'tagging':
      return 'Теги';
    case 'importing':
      return 'Импорт';
    case 'done':
      return 'Готово';
    case 'failed':
      return 'Ошибка';
    case 'needs_review':
      return 'Нужен выбор';
    case 'cancelled':
      return 'Отменено';
    default:
      return status;
  }
}

export function assistantStatusLabel(status: string): string {
  switch (status) {
    case 'queued':
      return 'В очереди';
    case 'extracting':
      return 'Распознаю';
    case 'resolving':
      return 'Ищу в каталоге';
    case 'awaiting_confirmation':
      return 'Ждёт подтверждения';
    case 'confirmed':
      return 'Скачивается';
    case 'done':
      return 'Готово';
    case 'failed':
      return 'Ошибка';
    default:
      return status;
  }
}

export function inputKindLabel(kind: string): string {
  switch (kind) {
    case 'images':
      return 'Скриншоты';
    case 'link':
      return 'Ссылка';
    case 'text':
      return 'Текст';
    case 'chat':
      return 'Чат';
    default:
      return kind;
  }
}

export function stripExt(name: string): string {
  return name.replace(/\.[a-z0-9]{2,5}$/i, '');
}

export function toIntOrNull(v: string): number | null {
  const n = parseInt(v, 10);
  return Number.isFinite(n) ? n : null;
}

export const URL_RE = /https?:\/\/[^\s<>"']+/i;
