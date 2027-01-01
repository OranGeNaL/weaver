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
export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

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

export function parseEditor(text: string, kind: EditorKind): JsonValue {
  if (kind === 'boolean') return text === 'true';
  if (kind === 'number') {
    if (!text.trim()) throw new Error('Введите число');
    const parsed = Number(text);
    if (!Number.isFinite(parsed)) throw new Error('Некорректное число');
    return parsed;
  }
  if (kind === 'string') return text;
  try {
    return JSON.parse(text) as JsonValue;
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

export function fmtUsd(value: number | null | undefined): string {
  if (value == null) return '—';
  return `$${value.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')}`;
}

export function fmtNum(value: number | null | undefined): string {
  if (value == null) return '—';
  return value.toLocaleString('ru-RU');
}

export function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const diff = (Date.now() - date.getTime()) / 1000;
  if (diff >= 0 && diff < 60) return 'только что';
  if (diff >= 0 && diff < 3600) return `${Math.floor(diff / 60)} мин назад`;
  if (diff >= 0 && diff < 86400) return `${Math.floor(diff / 3600)} ч назад`;
  return date.toLocaleString('ru-RU');
}

export function plural(n: number, forms: [string, string, string]): string {
  const abs = Math.abs(n) % 100;
  const last = abs % 10;
  if (abs > 10 && abs < 20) return forms[2];
  if (last > 1 && last < 5) return forms[1];
  if (last === 1) return forms[0];
  return forms[2];
}

export function mapReasonLabel(reason: string | null | undefined): string {
  switch (reason) {
    case 'model_v1':
      return 'Карта недоступна: профиль считается на локальной модели v1.';
    case 'embedder_off':
      return 'Карта недоступна: звуковой признак отключён (embedder_off).';
    case 'embedder_down':
      return 'Карта недоступна: embedder не отвечает (embedder_down).';
    case 'embedder_timeout':
      return 'Карта недоступна: embedder не успел ответить (embedder_timeout).';
    case 'embedder_stale_space':
      return 'Карта недоступна: устаревшее пространство звуковых векторов (embedder_stale_space).';
    case 'pgvector_unavailable':
      return 'Карта недоступна: расширение pgvector недоступно (pgvector_unavailable).';
    default:
      return reason ? `Карта недоступна: ${reason}` : 'Карта недоступна.';
  }
}

export function secretActionLabel(action: string): string {
  if (action === 'set') return 'секрет задан';
  if (action === 'cleared') return 'секрет очищен';
  return 'секрет сохранён';
}

export function oidcActionLabel(action: string): string {
  if (action === 'create') return 'создание';
  if (action === 'delete') return 'удаление';
  return 'изменение';
}

export function inviteStatusLabel(status: string): string {
  if (status === 'active') return 'активно';
  if (status === 'used') return 'использовано';
  return 'истекло';
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString('ru-RU');
}
