// Insights formatting helpers, ported from the PWA (kept separate from the panel's own format.ts).
export function parseTime(iso: string): Date {
  return new Date(/T[\d:.]+$/.test(iso) ? iso + 'Z' : iso);
}

export function fmtDate(iso?: string | null): string {
  if (!iso) return '';
  const d = iso.length === 10 ? new Date(iso + 'T00:00:00') : parseTime(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' });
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

export const fmtNum = (n?: number | null): string => (n == null ? '—' : Math.round(n).toLocaleString('ru-RU'));

export function fmtDec(n?: number | null, digits = 2): string {
  if (n == null || !Number.isFinite(n)) return '—';
  return n.toLocaleString('ru-RU', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function fmtPct(part: number, whole: number): string {
  if (!whole) return '—';
  return `${Math.round((part / whole) * 100)} %`;
}

export function fmtListened(ms?: number | null): string {
  if (!ms) return '0 мин';
  const m = Math.round(ms / 60000);
  if (m < 60) return `${m} мин`;
  const h = Math.floor(m / 60);
  return h >= 10 ? `${h} ч` : `${h} ч ${m % 60} мин`;
}

export function fmtStamp(iso?: string | null): string {
  if (!iso) return '—';
  const d = parseTime(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return `${d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' })} ${d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`;
}

export function fmtDay(iso?: string | null): string {
  if (!iso) return '—';
  const d = iso.length === 10 ? new Date(iso + 'T00:00:00') : parseTime(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
}

const codeLabel = (map: Record<string, string>, fallback?: string) => (code?: string | null): string =>
  code == null ? fallback ?? '—' : map[code] ?? code;

export const sourceLabel = codeLabel({
  mix: 'Микс дня', wave: 'Моя волна', smart: 'Умное перемешивание', playlist: 'Плейлист', album: 'Альбом', artist: 'Исполнитель', liked: 'Понравившиеся',
  search: 'Поиск', queue: 'Очередь', continuous: 'Продолжение похожими', library: 'Библиотека', other: 'Другое',
  unknown: 'Без контекста', scrobble: 'История прослушиваний',
}, 'Без контекста');

export const waveOriginLabel = codeLabel({
  home_card: 'Главная', catalog_card: 'Каталог', track_menu: 'Меню трека', artist_menu: 'Меню: по исполнителю',
  player: 'Плеер', artist_page: 'Страница исполнителя', radio: 'Радиостанции', search_file: 'Файл из поиска',
  restart: 'Перезапуск', not_recorded: 'не записано',
}, 'не записано');

export const launchOriginLabel = codeLabel({
  mix_page: 'Страница микса', mix_page_track: 'Трек на странице микса', mix_card: 'Карточка микса', nd_playlist: 'Плейлист микса',
  album: 'Альбом', artist: 'Исполнитель', playlist: 'Плейлист', liked: 'Понравившиеся', search: 'Поиск', queue: 'Очередь',
  library: 'Библиотека', wave: 'Волна',
}, 'не записано');

export const seedKindLabel = codeLabel({
  own: 'Своя волна', track: 'По треку', track_artist: 'По исполнителю трека', artist: 'По исполнителю',
  library_artist: 'Радиостанция', file: 'По файлу', unknown: 'неизвестно',
});

export const attributionLabel = codeLabel({
  launch_id: 'точно (id запуска)', wave_session: 'точно (сессия волны)', reconstructed: 'восстановлено по событиям',
  inferred: 'приблизительно', context: 'по контексту микса', playlist_id: 'по плейлисту микса',
  inferred_playlist: 'приблизительно (плейлист)',
});

export function outcomeLabel(outcome?: string | null, earlyAt?: number | null): string {
  switch (outcome) {
    case 'not_played': return 'не сыгран';
    case 'started': return 'начат';
    case 'heard': return 'прослушан';
    case 'finished': return 'дослушан';
    case 'early_skip': return earlyAt != null ? `пропуск на ${Math.round(earlyAt)} с` : 'ранний пропуск';
    case 'liked': return '♥';
    case 'disliked': return '👎';
    default: return outcome ?? '—';
  }
}

export function contributionLabel(kind: string, positionS?: number | null): string {
  switch (kind) {
    case 'finish': return 'дослушал';
    case 'skip': return positionS != null ? `пропуск на ${Math.round(positionS)} с` : 'пропуск';
    case 'start': return 'начал';
    case 'like': return '♥';
    case 'dislike': return '👎 «Не нравится»';
    case 'dislike_legacy': return '👎 (старый список)';
    case 'download': return 'скачал';
    case 'album_like': return '♥ альбома';
    default: return kind;
  }
}

export const mapReasonLabel = codeLabel({
  model_v1: 'Модель v1 не знает граней и звукового пространства — переключитесь на v2.',
  embedder_off: 'Сервис embedder не настроен: карты звука нет.',
  embedder_down: 'Сервис embedder не отвечает: карта недоступна.',
  embedder_timeout: 'Сервис embedder не ответил вовремя: карта недоступна.',
  embedder_stale_space: 'Звуковое пространство обновилось во время запроса: откройте карту ещё раз.',
  pgvector_unavailable: 'Расширение pgvector недоступно: карта вкуса не построена.',
}, 'Карта недоступна.');

export function embedderLabel(state: unknown): string {
  if (state && typeof state === 'object') return 'работает';
  const known: Record<string, string> = { off: 'не настроен', down: 'не отвечает', timeout: 'не ответил вовремя', v1: 'не нужен (v1)' };
  return known[String(state)] ?? String(state ?? '—');
}

export const rejectLabel = codeLabel({
  disliked: '👎', version: 'версии (live, ремиксы…)', duration: 'длительность', recent: 'давно/недавно звучали',
  negative_score: 'отрицательная оценка',
});

export function cleanupLabel(v?: string | null): string {
  if (!v) return '';
  if (v === 'trashed') return 'удалён после микса';
  if (v === 'nothing') return 'не скачался';
  if (v.startsWith('kept: ')) return `оставлен: ${v.slice(6)}`;
  return v;
}

export const mixStateLabel = codeLabel({ active: 'в миксе', reserve: 'запас', failed: 'не скачался' });

export const WEEKDAYS_SHORT = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс'];
