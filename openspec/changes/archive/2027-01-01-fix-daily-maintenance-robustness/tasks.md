## 1. Реализация

- [x] 1.1 Выделить `_run_daily_safely()` в `hub/app/housekeeping.py`.
- [x] 1.2 Ловить `Exception`, но не `CancelledError`.
- [x] 1.3 Вызывать helper из `scheduler_loop`.

## 2. Тесты

- [x] 2.1 Тест: исключение из `run_daily` логируется и не пробрасывается.
- [x] 2.2 Тест: после ошибки helper можно вызвать снова.
- [x] 2.3 Тест: отмена задачи не превращается в обычную ошибку.

## 3. Проверка

- [x] 3.1 `pytest` по housekeeping.
- [x] 3.2 `ruff` по изменённым файлам.

## Меморандум council-validate

**Вердикт: PASS** (2/2 советника, без блокеров).

**Проверено:** коммит `ee03789` — `_run_daily_safely()` в `hub/app/housekeeping.py` ловит `Exception`, логирует через `log.exception("daily maintenance failed")` и не пробрасывает; `CancelledError` (BaseException в 3.12) не перехватывается — тест отмены подтверждает проброс и `task.cancelled()`; `scheduler_loop` сохраняет sleep-цикл и вызывает helper; `run_daily` и остальные функции не изменены. 4 новых теста: проглатывание/логирование, повторный вызов после ошибки, проброс отмены, продолжение `scheduler_loop` — не тавтологичны, используют Event-синхронизацию. Все 8 задач отмечены; других изменений нет.

**P2 (принято):** `scheduler_loop` при мгновенных ошибках может крутиться без задержки только если `run_daily` упадёт до `sleep`; текущий цикл сохраняет прежний sleep — риск не блокирующий.

**Доказательства:** pyright 0, ruff чисто, pytest 1206 passed / 74 skipped (1188 + 4 + 14 из contracts); task ids: `task_d4d92876d604`, `task_e1422e004674`.
