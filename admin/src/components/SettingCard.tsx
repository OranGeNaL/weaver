import { useState } from 'react';
import type { AdminSettingOut } from '../api/types';
import { ENUM_OPTIONS, editorKind, editorText, formatDate, formatValue, parseEditor } from '../format';
import { AppliesBadge, SourceBadge } from './ui';

interface Props {
  setting: AdminSettingOut;
  busy: boolean;
  onSave: (key: string, value: unknown, reset: boolean) => void;
}

export function SettingCard({ setting, busy, onSave }: Props) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(() => editorText(setting.value));
  const [localError, setLocalError] = useState<string>();

  const kind = editorKind(setting.value);
  const options = ENUM_OPTIONS[setting.key];

  const startEdit = () => {
    setText(editorText(setting.value));
    setLocalError(undefined);
    setEditing(true);
  };

  const cancel = () => {
    setEditing(false);
    setLocalError(undefined);
  };

  const save = () => {
    try {
      const parsed = parseEditor(text, kind);
      setLocalError(undefined);
      setEditing(false);
      onSave(setting.key, parsed, false);
    } catch (error) {
      setLocalError(error instanceof Error ? error.message : 'Неверное значение');
    }
  };

  const reset = () => {
    if (!window.confirm(`Сбросить настройку «${setting.title}» к значению из config.yaml или по умолчанию?`)) return;
    setLocalError(undefined);
    setEditing(false);
    onSave(setting.key, null, true);
  };

  return (
    <article className="rounded-xl border border-line bg-surface p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold text-fg">{setting.title}</h3>
            <SourceBadge source={setting.source} />
            <AppliesBadge applies={setting.applies} />
          </div>
          <div className="mt-1 font-mono text-xs text-dim">{setting.key}</div>
          {setting.description ? <p className="mt-1 text-sm text-muted">{setting.description}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          {!editing ? (
            <button type="button" className="btn-secondary" onClick={startEdit} disabled={busy}>
              Изменить
            </button>
          ) : null}
          {setting.source === 'override' && !editing ? (
            <button type="button" className="btn-danger" onClick={reset} disabled={busy}>
              Сбросить
            </button>
          ) : null}
        </div>
      </div>

      <div className="mt-3 space-y-2">
        <div className="text-sm">
          <span className="text-muted">Текущее значение: </span>
          <span className="whitespace-pre-wrap break-words font-mono text-fg">{formatValue(setting.value)}</span>
        </div>
        <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-dim">
          <span>По умолчанию: {formatValue(setting.default_value)}</span>
          <span>config.yaml: {formatValue(setting.config_value)}</span>
        </div>
        {setting.applies === 'restart' ? (
          <p className="text-xs text-warn">Применится после перезапуска Hub.</p>
        ) : null}
        {setting.updated_at ? (
          <p className="text-xs text-dim">
            Изменено {formatDate(setting.updated_at)}
            {setting.updated_by ? ` — ${setting.updated_by}` : ''}
          </p>
        ) : null}
      </div>

      {editing ? (
        <div className="mt-4 space-y-3 rounded-lg border border-line bg-raised/50 p-3">
          {options ? (
            <select className="input" value={text} onChange={(e) => setText(e.target.value)} disabled={busy}>
              {options.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          ) : kind === 'boolean' ? (
            <select className="input" value={text} onChange={(e) => setText(e.target.value)} disabled={busy}>
              <option value="true">да</option>
              <option value="false">нет</option>
            </select>
          ) : kind === 'json' ? (
            <textarea
              className="input min-h-32 font-mono text-sm"
              value={text}
              onChange={(e) => setText(e.target.value)}
              spellCheck={false}
              disabled={busy}
              aria-label={`Значение ${setting.key}`}
            />
          ) : (
            <input
              className="input font-mono text-sm"
              type={kind === 'number' ? 'number' : 'text'}
              step={kind === 'number' ? 'any' : undefined}
              value={text}
              onChange={(e) => setText(e.target.value)}
              spellCheck={false}
              disabled={busy}
              aria-label={`Значение ${setting.key}`}
            />
          )}
          {kind === 'json' ? <p className="text-xs text-dim">Значение вводится в формате JSON.</p> : null}
          {localError ? <p className="text-sm text-danger">{localError}</p> : null}
          <div className="flex gap-2">
            <button type="button" className="btn-primary" onClick={save} disabled={busy}>
              Сохранить
            </button>
            <button type="button" className="btn-secondary" onClick={cancel} disabled={busy}>
              Отмена
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}
