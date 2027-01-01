export const GROUP_TITLES: Record<string, string> = {
  sources: 'Источники',
  hitmoz: 'Hitmoz',
  hitmos_fm: 'Hitmos.fm',
  soulseek: 'Soulseek',
  ytdlp: 'YouTube (yt-dlp)',
  matching: 'Сопоставление',
  postcheck: 'Проверка загрузок',
  catalog: 'Каталог',
  jobs: 'Очередь задач',
  uploads: 'Загрузки',
  library: 'Библиотека',
  mixes: 'Миксы',
  analytics: 'Аналитика',
};

export const SOURCE_TITLES: Record<string, string> = {
  default: 'по умолчанию',
  config: 'config.yaml',
  override: 'изменено',
};

export const ACTION_TITLES: Record<string, string> = {
  set: 'изменение',
  reset: 'сброс',
  rollback: 'откат',
};

export const ENUM_OPTIONS: Record<string, { value: string; label: string }[]> = {
  'mixes.taste_model': [
    { value: 'v1', label: 'v1' },
    { value: 'v2', label: 'v2' },
  ],
  'soulseek.format': [
    { value: 'any', label: 'любой' },
    { value: 'flac', label: 'FLAC' },
    { value: 'mp3', label: 'MP3' },
  ],
};

export type EditorKind = 'boolean' | 'number' | 'string' | 'json';

export function editorKind(value: unknown): EditorKind {
  if (typeof value === 'boolean') return 'boolean';
  if (typeof value === 'number') return 'number';
  if (typeof value === 'string') return 'string';
  return 'json';
}

export function editorText(value: unknown): string {
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') return String(value);
  if (typeof value === 'string') return value;
  return JSON.stringify(value, null, 2) ?? '';
}

export function parseEditor(text: string, kind: EditorKind): unknown {
  if (kind === 'boolean') return text === 'true';
  if (kind === 'number') {
    if (!text.trim()) throw new Error('Введите число');
    const parsed = Number(text);
    if (!Number.isFinite(parsed)) throw new Error('Некорректное число');
    return parsed;
  }
  if (kind === 'string') return text;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    throw new Error('Некорректный JSON');
  }
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'boolean') return value ? 'да' : 'нет';
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return String(value);
  return JSON.stringify(value);
}

export function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('ru-RU');
}
