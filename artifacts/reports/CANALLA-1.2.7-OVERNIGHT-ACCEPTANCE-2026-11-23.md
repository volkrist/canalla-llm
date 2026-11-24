# Отчёт Canalla LLM 1.2.7 — ночная приёмка 2026-11-23

| | |
|---|---|
| Продукт | Canalla LLM Desktop |
| Версия | **1.2.7** (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` (от `feature/canalla-1.2.7-autonomous-agent`, `8428fc7`) |
| HEAD кода | **`a4af41f4d64b7615682d2e7311e739f3e5c92e14`** (этот отчёт добавлен следующим коммитом) |
| Дата | 23 ноября 2026 |
| Установленный продукт | Canalla LLM **1.2.6**, не тронут |
| Баланс RunPod | **$12.5598385918** (последнее чтение), Pod **0**, новых GPU-списаний **$0.00** |
| Серия | $0.4298 из $5.00 (не менялась), резерв $8.50 цел |
| Release gate | **PASS — 22 шага, 0 FAIL, 0 BLOCKED** |
| Итоговый вердикт | **RELEASE_BLOCKED** — единственный блокер: LIVE на реальной модели невозможен из-за отсутствия GPU в дата-центре тома |

---

## 1. Что было поставлено

Задание: довести Canalla LLM Desktop 1.2.7 до проверенного релизного кандидата без участия
владельца — прогнать отрицательные сценарии LEVEL 7, проверить **настоящее окно** Canalla (чат,
инструменты, recovery), выполнить LIVE на реальной Qwen в пределах разрешённого бюджета, собрать
актуальный установщик и дать честный вердикт.

## 2. Что сделано (требование → результат → доказательство)

| Требование | Результат | Доказательство |
|---|---|---|
| Восстановить реальное состояние | Рабочее дерево `ozone-daisy` стояло на v1.2.0; переведено на `8428fc7`, создана ветка `feature/canalla-1.2.7-overnight` | `git log`, `artifacts/agent-state.json` |
| Собрать toolchain из HEAD | venv Python 3.12.9 из `requirements.lock`, sidecar PyInstaller собран заново | `apps/desktop/src-tauri/sidecar/alex-backend/build-stamp.json` (source 165 файлов) |
| Отрицательные сценарии LEVEL 7 (18) | Матрица 18/18 сопоставлена с тестами; 8 новых тестов закрыли пробелы (повреждённый checkpoint, двойной resume, resume завершённой задачи, вспомогательный поиск) | `tests/test_127_step_accounting.py`, `tests/test_127_level7_negative_matrix.py` |
| Настоящее окно Canalla | Реальный release-бинарник, изолированные data root / device / credential / порты / workspace; регистрация владельца, стриминг, markdown, копирование кода | `artifacts/acceptance-127/staging/gui-chat.json`, `shots/02-streamed-markdown.png` |
| Полная задача через GUI | TaskDesk: 4 реальных файла, **настоящий pytest** (`.pytest_cache`), независимая проверка, панель «Завершено» | task `35e037cd…`, `gui-task.json`, `shots/05-task-finished.png` |
| Recovery через интерфейс | backend убит посреди задачи; панель **сама** показала «Прервано» + Resume; resume → тот же task_id → COMPLETED, тесты прошли | task `40022d76…`, `gui-recovery.json` (`auto_resume_visible=1`, `manual_reselect=false`) |
| Always-ready при падении во время старта | backend убит во время загрузки; окно показало честную ошибку с кнопкой «Повторить запуск» и **само** дошло до чата | `boot-race.json` (`composer_ready=true`, 64.7 с) |
| LIVE на реальной Qwen | **Не выполнено** — см. §7 | `artifacts/acceptance-127/live/preflight.json` |
| Собрать установщик 1.2.7 | Собран из HEAD, подписан production-ключом updater, gateway URL вшит | §5 |
| Проверить артефакт | `release-gate.py candidate`: 22/22 PASS | `artifacts/release-gate-1.2.7-final.txt` |

## 3. Найденные и исправленные дефекты

Все — из реального прогона, не из чтения кода.

1. **Вспомогательный `web_search` валил сборку.** Политика контроллера сама искала стартовый URL;
   пустой результат бесплатного поиска записывался в текущий шаг «Inspect the workspace», три
   таких — и задача FAILED, хотя локальная работа не начиналась. Теперь провал инструмента
   закрывает только тот шаг, которому он принадлежит (`app/tools/local/task.py`).
2. **Завершённая задача не сообщала о завершении.** `conclude()` менял статус на COMPLETED, но
   терминальное `task`-событие не отправлялось: панель показывала «Работает · 0/8» с замершим
   таймером, а история уже говорила «Завершено» (`app/chat_stream.py`).
3. **Панель задачи застревала после смерти потока.** Если backend умирал вместе с SSE, окно
   сохраняло последний снимок. Теперь снимок перечитывается и ждёт **устоявшегося** вердикта:
   первый ответ может прийти до реконсиляции и ещё говорить EXECUTING (`useChat.ts`).
4. **Повреждённый checkpoint ронял resume.** Читатели делали `row.checkpoint or {}`, что безопасно
   только для `None`; строка или список проходили дальше и падали на `.get`. Введён
   `checkpoint_of()` — не-объект читается как «ничего не сохранено».
5. **Ложный RESUMED.** Resume уже завершённой или уже готовой задачи писал событие RESUMED о
   работе, которая не перезапускалась. Теперь событие пишется только при реальном переходе.
6. **Тупик при медленном старте.** «Локальный сервер не ответил вовремя» — и ни одной кнопки,
   хотя backend поднимался через секунды. Добавлены ограниченный backoff и кнопка «Повторить запуск».
7. **`starting` никто не перепроверял.** `ensure_backend` мог вернуть `starting`, и здоровый
   процесс навсегда оставался за экраном «Запуск Canalla…». Успешный health-ответ теперь
   завершает загрузку окна (runtime + сессия).
8. **Recovery не возвращал состояние в окно.** После успешного перезапуска backend обновлялся
   только health-снимок. Теперь runtime передаётся в окно, а вход повторяется 2 раза при
   временной недоступности маршрутов авторизации.

## 4. Проверки — реальные числа

| Проверка | Результат |
|---|---|
| Backend pytest (Windows, Python 3.12.9) | **1229 passed, 4 skipped** (собрано 1233) |
| Gateway pytest | **262 passed** |
| Ruff (backend + tests + alembic, gateway) | **чисто** |
| BasedPyright (`apps/backend/app`, `apps/gateway/gateway`) | **0 errors, 0 warnings, 0 notes** |
| Vitest | **328 passed** (29 файлов) |
| TypeScript `tsc -b` | PASS |
| Prettier `--check` | PASS |
| Vite build | PASS |
| Playwright E2E | **25 passed** |
| `cargo check --all-targets` | PASS |
| `cargo test` | **134 passed** (40 host-loop, 78 desktop, 16 updater; 2 ignored) |
| Linux: pytest на WSL Ubuntu 24.04 (Python 3.12.3) | **96 passed** (целевой набор 127/*, autonomous, coding, agent-core) |
| Release gate `candidate` | **22 шага · 0 FAIL · 0 BLOCKED** |
| `verify-artifact` | **8/8 PASS** (имя, SHA-256, key id, Ed25519, имя в подписи, gateway URL, коммит) |
| Packaged sidecar standalone | **PROOF_PASS**: `/health` 1.2.7, без Python, без репозитория, чистая остановка |
| Desktop staging | чат 1 ответ + markdown + Copy code; задача COMPLETED; recovery COMPLETED; boot race восстановился |

## 5. Артефакт и хеши

| Файл | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.7_x64-setup.exe` | 92 473 617 | `4bba1feb58cc0a5e574ef1a5581e692f1e14f59619b2bba160ad78a7c3e23061` |
| `alex-llm.exe` | 6 034 432 | `8f2e54a1a6ffcac38f69c5a050904d33c5f583317a13fc8ea8873edd66b13d4f` |
| `alex-backend.exe` (sidecar) | 23 450 040 | `40ca318debc9ed626758e6958c0dc652ce5c0872112c5981437bb6a7fb2ae8ff` |

- Updater-подпись: minisign, production key **`9B328EFF111D1FB2`**, `Ed25519 over BLAKE2b-512`;
  trusted comment называет именно этот артефакт.
- Authenticode: **WAIVED_BY_OWNER** (решение владельца 15 Nov 2026), установщик не подписан.
- PE-метаданные: `FileVersion 1.2.7`, `ProductVersion 1.2.7`, `ProductName Canalla LLM`.
- Gateway URL вшит: `https://gateway.12testers.store` (проверено по бинарнику).
- Сборщик отказался бы бандлить устаревший sidecar: stamp сверен (`source_digest 9dda6876…`).

## 6. Деньги и инфраструктура

- Разрешённая серия: **$5.00** суммарно; израсходовано **$0.4298** (не менялось).
- Баланс при первой проверке (23 Nov): **$12.9876163686**; последнее чтение (24 Nov):
  **$12.5598385918**.
- Разница **$0.4277777768** — это фоновое хранение Network Volume 50 ГБ за прошедшее
  календарное время (порядка $0.01/ч, что согласуется с примерно 46 часами между первым и
  последним чтением). Pod'ов не создавалось, GPU-тарификации нет.
- Резерв **$8.50** не тронут; доступно по политике на последнем чтении: **$4.0598385918**.
- Pod'ы: **0 активных**, созданных в этой сессии **0**. Network Volume не изменялся и не удалялся.

## 7. Почему LIVE не выполнен (внешний блокер, а не отказ от работы)

Preflight (read-only) и **собственная политика размещения продукта** дали один ответ:

- Network Volume `uwgeaie5b0` — 50 ГБ, дата-центр **US-TX-3**; региональный том монтируется только там.
- `build_plan(..., placements=US-TX-3, tiers=SECURE)` при потолках **$0.52**, **$1.20** и **$5.00**
  вернул **`gpu_unavailable`** и **0 кандидатов**: ни одна карта ≥48 ГБ не имеет остатка в US-TX-3.
- Доступные дешёвые карты (например, A40 $0.59/ч) отчитываются только по другим дата-центрам;
  H100 в US-MO-1 ($4.39/ч) не может смонтировать том из US-TX-3.

Правила требуют: при `gpu_unavailable` сообщить типизированный блокер, подтвердить очистку и
остановиться, не ожидая железо. Покупать новый том и переносить модель задание запрещает.
Итог: **Pod не создавался, $0.00 GPU-расходов, LEVEL 7 LIVE = NOT_PROVEN (BLOCKED_EXTERNAL)**.

## 8. Production

Проверено read-only, без единой записи:

- 2 users / 54 chats / 120 messages / 63 paired devices / 30 local tasks;
- `PRAGMA integrity_check` = **ok**, `foreign_key_check` = **0**;
- alembic **0016**;
- установленный `alex-llm.exe` 1.2.6, SHA-256 `21b50e46…` — совпадает с baseline.

Staging использовал только `%TEMP%\canalla-127-stage` (data root, device dir, credential target
`Canalla LLM/staging/127`, порты 8000/9243/18081, workspace). Production-приложение за сессию не
запускалось.

## 9. Честные уровни зрелости

| Уровень | Статус этой сессии |
|---|---|
| LEVEL 1–4 | Подтверждены ранее; в этой сессии перепроверены backend, инструменты, verifier |
| LEVEL 5 | Доказан внутри прогона ранее; заново на реальной модели не проверялся |
| LEVEL 6 | Ранее **PASS** на реальной Qwen; в этой сессии **NOT_RE_TESTED** (нет GPU) |
| LEVEL 7 | Механика: offline **PASS** + **GUI PASS**; реальная модель **NOT_PROVEN** |
| Desktop (уровень C) | Механика **PASS** через настоящее окно; реальная модель **NOT_TESTED** |
| Computer Use | Цикл инструментов через окно **PASS** (файлы, pytest); модельное управление GUI **NOT_TESTED** |
| Research | Бесплатный поиск/чтение ранее проверены вживую; модельный прогон **NOT_TESTED** |
| Memory | Кросс-процессный тест ранее **PASS**; на реальной модели **NOT_TESTED** |
| Security | Движок find→fix→recheck ранее **PASS**; модельный прогон **NOT_TESTED** |
| Recovery | **PASS** — backend и через GUI, тот же task_id |
| Always-ready | **PASS** — падение при старте восстанавливается без клика |

## 10. Git

```
a4af41f Finish booting when the backend is slow, not dead
ed1bcfa Re-read the task even when the other reads fail
e8fb5f3 Fix what the desktop staging run exposed
8428fc7 (base) Record the overnight acceptance verdict as RELEASE_BLOCKED
```

Ветка **локальная**: публикация и push требуют отдельного разрешения; CI-dispatch невозможен —
токен `gh` без scope `workflow` (проверено `gh auth status`).

## 11. Что осталось и почему

1. **LIVE LEVEL 6/7 и Desktop LIVE** — ждут появления совместимой карты в US-TX-3 (внешняя
   ёмкость). Всё бесплатное для этого готово: сценарии, ARMED-подход, watchdog, preflight, ledger.
2. **Windows/Linux CI на GitHub** — нет scope `workflow`; вместо него прогнаны полный локальный
   gate (Windows) и 96 тестов backend на Ubuntu (WSL).
3. **Установка на чистую VM** — не выполнялась; production не затрагивался.
4. **Публикация** — отдельное разрешение владельца.

## 12. Воспроизведение

```powershell
# backend + gateway
apps\backend\.venv\Scripts\python.exe -m pytest -q                     # 1229 passed, 4 skipped
cd apps\gateway; ..\backend\.venv\Scripts\python.exe -m pytest -q      # 262 passed

# линтеры и типы
apps\backend\.venv\Scripts\python.exe -m ruff check app tests alembic
apps\backend\.venv\Scripts\python.exe -m basedpyright app ..\gateway\gateway

# frontend + Rust
cd apps\desktop; npm test; npx tsc -b; npm run test:e2e
cd src-tauri; cargo test

# установщик и гейт
powershell -File scripts\production-signing.ps1 -Action Build -KeyPath <production.key>
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
apps\backend\.venv\Scripts\python.exe scripts\release-gate.py candidate `
  --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" `
  --expect-commit a4af41f4d64b7615682d2e7311e739f3e5c92e14

# staging-окно (изолированный data root, staging-модель)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\start_fake.py
powershell -File artifacts\acceptance-127\staging\launch-stage.ps1
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\gui_accept.py chat
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\gui_accept.py task
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\gui_accept.py recovery
powershell -File artifacts\acceptance-127\staging\launch-stage.ps1 -Stop

# финансы и ёмкость (read-only)
$env:JWT_SECRET="preflight-only-secret-that-is-long-enough-1234"
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\preflight.py
```

## 13. Индекс доказательств

| Файл | Содержание |
|---|---|
| `artifacts/release-gate-1.2.7-final.txt` | 22/22 PASS на `a4af41f` |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши установщика, exe, sidecar |
| `artifacts/acceptance-127/staging/gui-chat.json` | стриминг, markdown, Copy code |
| `artifacts/acceptance-127/staging/gui-task.json` | TaskDesk COMPLETED, pytest, verification |
| `artifacts/acceptance-127/staging/gui-recovery.json` | kill → «Прервано» → Resume → тот же task_id |
| `artifacts/acceptance-127/staging/boot-race.json` | падение при старте → самостоятельное восстановление |
| `artifacts/acceptance-127/staging/shots/*.png` | скриншоты настоящего окна |
| `artifacts/acceptance-127/live/preflight.json` | баланс, 0 Pod, бюджет, каталог GPU |
| `artifacts/agent-state.json` | машинное состояние сессии |
| `docs/agent-capabilities.md` | матрица возможностей (обновляется отдельно) |

## 14. Правило отчётности

Отчёт создан по правилу проекта: Markdown и самодостаточный HTML с одинаковым содержимым лежат
на Рабочем столе и в `artifacts/reports/`; данные только наблюдаемые, `BLOCKED` / `NOT_TESTED` /
`UNKNOWN` не повышены до `PASS`. Секретов в отчёте нет: только хеши, идентификаторы ключа и пути.

## 15. Итог

Инженерная часть 1.2.7 закрыта и проверена: настоящее окно работает, инструменты выполняются,
задача доходит до независимой проверки, recovery и always-ready подтверждены, установщик собран
из текущего HEAD и прошёл полный релизный гейт. **Релизным кандидатом продукт не объявлен**,
потому что обязательный LIVE на реальной модели объективно невозможен без GPU в дата-центре
модельного тома. Вердикт: **RELEASE_BLOCKED** по одному внешнему блокеру, всё остальное — PASS.
