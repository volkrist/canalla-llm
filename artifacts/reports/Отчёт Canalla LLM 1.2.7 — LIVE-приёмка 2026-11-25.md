# Отчёт Canalla LLM 1.2.7 — LIVE-приёмка и финальная сборка (2026-11-25)

## Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop (внутренний id `alex-llm`) |
| Версия | **1.2.7** (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| Git HEAD на момент отчёта | `beb449b295a8c146bc41ab8cbc8cab1a360951d5` |
| Дата | 2026-11-25 |
| Установленная production | **1.2.6** — не изменялась |
| Финансовая серия | `d516f71c83f347289452398e0f972f98`, лимит $5.00 кумулятивно |
| Итоговый вердикт | **RELEASE_BLOCKED** — `BLOCKED_EXTERNAL` (ёмкость GPU) + `NOT_TESTED` (один строгий пункт LEVEL 7 LIVE, живые research/computer-use) + `NOT_RUN` (remote CI) |

## Краткое резюме

За сессию: три продуктовых дефекта найдены и исправлены, два новых класса доказательств
получены, установщик собран на итоговом HEAD и гейт пройден 22/22.

1. **Настоящая Qwen через настоящее окно работает.** Задача `6598661b` (модель
   `orcarouter-qwen38-27b-q5km`, L40S в US-MO-1): COMPLETED, 21 реальный tool call, 3 файла,
   `verification.tests=passed`, `evidence_ok=true`, ровно одно COMPLETED.
2. **Kill → реальный рестарт → тот же Pod → тот же `task_id`** доказано на задаче `2485c5ab`:
   убит PID 5720 (процесс исчез, API недоступен в тот же миг), поднялся **другой** процесс
   (PID 6668), тот же Pod `3yepn4a202s1y3`, задача осталась `INTERRUPTED` и возобновляема.
3. **Resume работает:** нажатие Resume в окне → `POST /tasks/{id}/resume` 200 → событие
   `RESUMED`. На задаче `76294f9e` это дало **2 новых MODEL_RESPONSE после рестарта**,
   `tests=passed`, `evidence_ok=true` и ровно одно COMPLETED.
4. **Не доказан один строгий пункт LEVEL 7:** новых `TOOL_RESULT` **после** рестарта нет.
   На `76294f9e` модель уже закончила записи до kill; на `2485c5ab` после `RESUMED` ёмкость
   GPU исчезла (`price_limit`), и задача осталась ждать ресурс.
5. **Дефекты, исправленные сегодня** (подробно ниже): зависание окна при загрузке backend;
   тест autostart, писавший в логин оператора в release-профиле; recovery, убивавший
   собственный медленный бут (в LIVE он включает adoption Pod'а).

## Что требовалось

- Проверить **оба** дата-центра и оба Network Volume.
- Пройти LEVEL 7 LIVE настоящей моделью через настоящее окно.
- Не тратить деньги без финансовой проверки и не трогать резерв $8.50.
- Не трогать production 1.2.6, не подделывать результаты.
- Пересобрать установщик на итоговом HEAD и пройти release gate.
- Отчёт с честной матрицей и типизированными блокерами.

## Что сделано

| Требование | Результат | Доказательство |
|---|---|---|
| Оба дата-центра и оба тома | **PASS** | `preflight-both.json`: `uwgeaie5b0` (US-TX-3, 50 GB) и `y92bt25ru8` (US-MO-1, 50 GB); TX-3 — нет совместимых карт, MO-1 — L40S $1.09 короткими окнами |
| Продукт видит оба размещения | **PASS** | `GET /compute/status` → `policy.datacenters` содержит оба тома; общая политика `app/compute/candidates.py` |
| Настоящая модель через окно | **PASS** | `6598661b`: 13 MODEL_RESPONSE, 21 tool call, 3 файла, tests=passed, 1 COMPLETED |
| Kill backend | **PASS** | `2485c5ab`: `killed_pid=5720`, `old_pid_gone=true`, `backend_dead_instant=true` |
| Реальный рестарт другим процессом | **PASS** | `new_pid=6668`, `different_process=true`, `backend_back=true` |
| Тот же Pod и тот же `task_id` | **PASS** | `pod_before_kill = pod_after_restart = 3yepn4a202s1y3`, `same_task_id=true` |
| Resume из окна | **PASS** | `resume_visible=1`, `resumed_from_window=true`, `POST /resume` 200, событие `RESUMED` |
| Новые ответы модели после рестарта | **PASS** | `76294f9e`: 2 MODEL_RESPONSE после границы resume |
| Новые tool calls после рестарта | **NOT_TESTED** | `76294f9e` — 0 (работа была закончена до kill); `2485c5ab` — ёмкость исчезла после RESUMED |
| Тесты и независимая проверка | **PASS** | `verification.tests=passed`, `evidence_ok=true`, evidence `pytest -q` → exit 0 |
| Верификатор отклоняет недоказанное | **PASS** | `87f11de1`: `status=FAILED`, `reason=evidence_failed` |
| D-9 не жжёт деньги на зависшем старте | **PASS** | `ca304669`: `startup_timeout`, Pod остановлен, второй Pod не создан |
| Recovery GUI | **PASS (после фикса)** | окно выходит в рабочую область; kill→restart доказан на `2485c5ab` |
| Установщик на HEAD | **PASS** | `Canalla LLM_1.2.7_x64-setup.exe` 95 291 970 B, sha256 `51c8fe1e…`, minisign `.sig` |
| Release gate | **PASS** | 22 шага, 0 FAIL, 0 BLOCKED (повторный прогон после одного сетевого флейка arXiv) |
| Production не тронута | **PASS** | users 2, chats 54, messages 120, `integrity ok`, FK 0, alembic `0016` |
| Платные ресурсы остановлены | **PASS** | `GET /v2/pods` → `[]`; баланс прочитан после остановки |

## Артефакты и хеши

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 291 970 | `51c8fe1e86fd00d297bfc25d659d44173ceedf032e011c73ebafafcc75f59a12` |
| `alex-llm.exe` | 6 038 528 | `395e15770d698326e6b36c95a76aa3a18e047a3ad7f28e19fe4ff4b2a3a464df` |
| `alex-backend.exe` (sidecar) | 23 620 898 | `cb16f6c36d1418b9fac57a9fab2e412529bfcc179c0656b81250d2ac5101d648` |
| updater key id | — | `9B328EFF111D1FB2` (Ed25519 / minisign ED, подпись проверена) |
| Authenticode | — | нет по решению владельца (`WAIVED_BY_OWNER`, 15 Nov 2026) |

## Проверки с реальными числами

| Проверка | Команда | Результат |
|---|---|---|
| Backend | `pytest -q` | **1236 passed, 4 skipped** (682 s) |
| Backend 1.2.7 / LEVEL 7 | `pytest -q tests -k "127 or level7"` | **87 passed** |
| Gateway | `pytest -q` | **262 passed** |
| Rust (debug) | `cargo test` | **137 passed, 2 ignored** |
| Rust (release) | `cargo test --release` | **137 passed, 2 ignored** |
| Frontend unit | `npx vitest run` | **328 passed** (29 файлов) |
| Frontend types | `tsc -b` | PASS |
| Playwright e2e | в составе гейта | PASS |
| Ruff (backend + gateway) | `ruff check .` | All checks passed |
| Ruff format | `ruff format --check app` | 143 files already formatted |
| BasedPyright backend | `basedpyright app` | **0 errors, 0 warnings** |
| BasedPyright gateway | `basedpyright gateway` | **0 errors, 0 warnings** |
| Release gate | `release-gate.py candidate` | **22/22 PASS** |
| Артефакт | `verify-artifact` | **8/8 PASS** |
| Linux | — | **NOT_RUN** в этой сессии (ранее 96 passed) |
| Remote CI | — | **NOT_RUN** (нет scope `workflow`) |

Замечание о гейте: первый прогон на `beb449b` дал 1 FAIL —
`test_live_web_smoke.py::test_free_search_returns_arxiv_papers_for_a_research_query`, сетевой
тест к arXiv. Изолированно он проходит за 1.5 с, повторный полный прогон — 22/22 PASS. Это
внешний флейк, не регрессия; он указан здесь, а не спрятан.

## Деньги и инфраструктура

- Серия одна: `d516f71c83f347289452398e0f972f98`, лимит **$5.00** кумулятивно; история не
  переписывалась, новый batch не создавался.
- Расход серии по фактическим дельтам баланса: 12.9876 → **9.1635** = **$3.824** (включая
  хранение томов ~$0.01/ч).
- Баланс после остановки последнего Pod: **$9.1635018828**; финальное чтение (после закрытия
  окна, с учётом хранения томов ~$0.01/ч): **$9.1537796606**.
- Над резервом **$8.50** остаётся **$0.6538** — это ниже стоимости одного разумного окна, поэтому
  платные попытки **прекращены** (остановка по правилу резерва).
- Активных Pod: **0**. Одновременно больше одного Pod не создавалось ни разу.
- Новых томов не покупалось, существующие не удалялись.
- Фоновый `Canalla LLM GPU Monitor` (Task Scheduler) **отключён**, осиротевший процесс снят.

## Целостность production

```
users 2 | chats 54 | messages 120 | integrity ok | fk_violations 0 | alembic 0016
```

Совпадает с baseline. Production не переустанавливалась и не мигрировалась; её база, device
credentials и ключ RunPod не изменялись. Автозапуск `HKCU\...\Run\Canalla LLM` указывает на
установленный продукт и не тронут.

## Честные уровни зрелости

| Уровень | Статус | Чем подтверждён |
|---|---|---|
| LEVEL 1–5 | **PROVEN** | offline E2E, 1236 backend, 87 level7-тестов |
| LEVEL 6 | **PASS** | ранее — настоящая Qwen создала TaskDesk; сегодня не перезапускался |
| LEVEL 7 offline (fake-LLM) | **PASS** | plan → tools → checkpoint → kill → resume → tests=passed → 1 COMPLETED |
| LEVEL 7 LIVE | **PARTIAL** | kill, реальный рестарт другим PID, тот же Pod, тот же `task_id`, Resume принят, новые ответы модели, tests=passed, 1 COMPLETED; **нет новых tool calls после рестарта** |
| Desktop LIVE (настоящая Qwen) | **PASS** | `6598661b` |
| Independent verifier | **PASS** | принимает доказанное, отклоняет недоказанное (`evidence_failed`) |
| Always-ready / recovery | **PASS** | kill→restart→same pod доказан; D-9 останавливает зависший старт |
| Web research (живой) | **NOT_TESTED** | сеть проверена юнит-тестом arXiv; модельный research-прогон не выполнялся |
| Computer use (model-driven) | **NOT_TESTED (live)** | scripted UIA зелёный |
| Memory / security live | **NOT_TESTED (live)** | offline-тесты зелёные |
| Remote CI | **NOT_RUN** | нет scope `workflow`; локальный эквивалент 22/22 |

## Исправленные дефекты

1. **Загрузка backend замораживала всё окно** (`27ca18d`). Мьютекс супервизора удерживался всю
   загрузку (45/90 с); каждый ожидавший вызов запускал новую загрузку; `backend_status` был
   синхронным и исполнялся в главном потоке окна. Итог — мёртвый Tauri IPC и вечное «Проверяю
   локальный сервер…» при живом backend. Фикс: коалесинг вызовов через `try_lock` (второй вызов
   получает честный `starting` + `BOOT_IN_PROGRESS`), `backend_status` стал async, загрузка в UI
   ограничена по времени, исчерпание попыток показывает честную ошибку с кнопкой. 3 новых
   Rust-теста.
2. **Recovery убивал собственный медленный бут** (`beb449b`). `recover()` эскалировал к
   `restart_backend` — который **останавливает** owned sidecar перед стартом — по одному лишь
   таймауту вызова. В LIVE бут включает adoption Pod'а и законно медленнее: три здоровых бута
   подряд были убиты, окно осталось вообще без backend. Теперь эскалация требует состояния
   `error`. Подтверждено live: после kill окно само подняло **другой** процесс и сохранило Pod.
3. **Autostart-тест писал в логин оператора** (`c38f2ef`). Тест доказывал, что dev-сборка не
   регистрируется, но безусловно вызывал регистрирующую функцию; в release-профиле это создало бы
   запись в login. Теперь тест применим только к debug-сборке.
4. **Прошлые в этой сессии** (`d0e68aa`): размещение только в одном дата-центре; падение backend
   на 409 устаревшей аренды при старте; задача, застрявшая в EXECUTING без драйвера
   (`sweep_stalled`, 6 мин → INTERRUPTED).

## Найденное, но НЕ исправленное (зафиксировано, не выдаётся за исправленное)

1. **Гонка с монитором compute даёт 409 на ensure.** `compute_monitor` тикает каждые 5 с и держит
   глобальную аренду; запрос, пришедший в этот момент, получает `409 «Операция compute уже
   выполняется»`, и генерация падает (`generation_failed type=HTTPException`), а задача
   возвращается в INTERRUPTED. Наблюдалось на `2485c5ab` сразу после Resume. Нужен один
   ограниченный ретрай ensure вместо отказа генерации.
2. **Пустой ответ ассистента**, когда модель поднять не удалось (в задаче ошибка видна корректно:
   `WAITING_LLM` + `price_limit`).
3. **`files_changed` не считает записи через `run_python`** — работа сделана, счётчик 0
   (наблюдаемость, не потеря данных).

## Git

```
beb449b Never restart a backend that is still booting
c38f2ef Keep the autostart test out of a release-profile run
27ca18d Stop a backend boot from wedging the whole window
d0e68aa Make the real LIVE path able to start and to survive a stall   (начало сессии)
```

Force-push и destructive reset не выполнялись. Ветка не слита в `main` и не помечена тегом —
публикация не входит в разрешение.

## Что осталось и почему

| Остаток | Тип | Причина и следующий шаг |
|---|---|---|
| Новые tool calls после рестарта (LEVEL 7 LIVE) | `NOT_TESTED` | kill пришёлся после завершения записей, либо ёмкость исчезла после RESUMED. Нужен прогон `level7_gui.py` при доступной карте: kill после 2 tool call, resume, ожидание новых tool calls |
| Живые research / computer-use / memory | `NOT_TESTED` | требуют оплачиваемого окна; приоритет отдан LEVEL 7 и Desktop LIVE |
| Remote CI | `NOT_RUN` | `gh` без scope `workflow`; локальный эквивалент 22/22 |
| Ёмкость GPU | `BLOCKED_EXTERNAL` | TX-3 без совместимых карт, MO-1 — окна в минуты |
| Резерв $8.50 | `BLOCKED_AUTHORIZATION` | над резервом осталось $0.65 — новые платные окна остановлены по правилу |
| Гонка ensure/monitor (409) | `FAIL_PRODUCT` (P2) | воспроизведена в логе, фикс не проверен |
| Пустой ответ при недоступной модели | `FAIL_PRODUCT` (P3) | воспроизведено, причина не локализована |

## Команды воспроизведения

```powershell
# окно на изолированном data root, LIVE-режим
powershell -File artifacts/acceptance-127/staging/launch-stage.ps1 -Live

# оба дата-центра и оба тома (read-only)
$env:JWT_SECRET='0123456789abcdef0123456789abcdef0123456789abcdef'
$env:DATABASE_URL='sqlite:///:memory:'
apps\backend\.venv\Scripts\python.exe artifacts/acceptance-127/live/preflight-both.py

# LEVEL 7 LIVE (kill после 2 tool call → recovery → resume → verify)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\level7_gui.py

# доказательство конкретной задачи из её же записей (read-only)
$env:LEVEL7_TASK_ID='2485c5ab-f5f0-4525-af09-4b2ed10a55e8'
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\verify_chain.py

# установщик и гейт
powershell -File scripts\build-backend-sidecar.ps1
powershell -File scripts\production-signing.ps1 -Action Build -KeyPath "$env:USERPROFILE\.canalla-updater\production\canalla-updater-production.key"
apps\backend\.venv\Scripts\python.exe scripts\release-gate.py candidate --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" --version 1.2.7 --signature "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe.sig" --expect-sha256 51c8fe1e86fd00d297bfc25d659d44173ceedf032e011c73ebafafcc75f59a12 --expect-commit beb449b295a8c146bc41ab8cbc8cab1a360951d5

# production, только чтение
python -c "import sqlite3,os;db=os.path.join(os.environ['LOCALAPPDATA'],'Alex LLM','data','alex.db');c=sqlite3.connect(f'file:{db}?mode=ro',uri=True);print(c.execute('pragma integrity_check').fetchone())"
```

## Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/acceptance-127/live/preflight-both.json` | оба тома, оба дата-центра, цены, бюджет |
| `artifacts/acceptance-127/live/capacity-watch.json` | окна доступности L40S ($1.09) |
| `artifacts/acceptance-127/live/live-final.json` | Desktop LIVE: `6598661b`, 21 tool call, 3 файла |
| `artifacts/acceptance-127/live/level7-live.json` | kill→restart→same pod→resume на `2485c5ab` |
| `artifacts/acceptance-127/live/level7-resume.json` | resume-цепочка `76294f9e` по событиям |
| `artifacts/acceptance-127/live/shots/*.png` | реальные скриншоты окна (работа, kill, resume, финал) |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши установщика, exe, sidecar |
| `artifacts/agent-state.json` | машинное состояние: HEAD, шаги, деньги, блокеры |
| `artifacts/acceptance-127/live/watchdog-live.json` | монитор Pod'ов (read-only + terminate) |

## Правило отчётности

Отчёт составлен по наблюдаемым данным. `BLOCKED_EXTERNAL`, `BLOCKED_AUTHORIZATION`, `NOT_TESTED`
и `NOT_RUN` не повышены до `PASS`; частичный результат не выдан за готовый релиз; неисправленные
дефекты перечислены отдельным разделом. Секретов нет: только хеши, id ключа и пути.

**Вердикт: RELEASE_BLOCKED.** Код, сборка и гейт готовы; не хватает одного строгого пункта
LEVEL 7 LIVE и живых прогонов research/computer-use, которые упираются во внешнюю ёмкость GPU и
в остаток над резервом ($0.65). Публикация не выполнялась.
