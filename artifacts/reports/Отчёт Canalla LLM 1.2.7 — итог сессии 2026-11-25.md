# Отчёт Canalla LLM 1.2.7 — итог инженерной сессии (2026-11-25)

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop (внутренний id `alex-llm`) |
| Версия | **1.2.7** (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на входе сессии | `84e59d6af56cd86f79c5999523cacd4196d9c5fb` |
| **HEAD сейчас** | **`40b2d793c72fdd45807699dd7a4bbbe44ad2edab`** |
| Кодовый HEAD установщика | `644b2bd37b4a19be8f227cb199f6f3b2e6e69cce` |
| Production | Canalla **1.2.6**, не изменялась |
| Вердикт | `ENGINEERING_COMPLETE_OFFLINE` · `LEVEL7_LIVE = PARTIAL` · `RELEASE_BLOCKED_AUTHORIZATION` |

## 2. Краткое резюме

Сессия дала три вещи, каждая проверяемая:

1. **Пять продуктовых дефектов найдены и исправлены** (три из них — этой ночью: гонка аренды
   compute, пустой пузырь ассистента, неверный счётчик файлов). Все покрыты тестами, три —
   подтверждены в настоящем окне.
2. **Настоящая Qwen доказана через настоящее окно**: задача `6598661b` — 21 реальный tool call,
   3 файла, настоящий pytest, `tests=passed`, `evidence_ok=true`, ровно одно COMPLETED. Плюс
   доказан реальный kill backend, рестарт другим PID, сохранение того же Pod и того же `task_id`,
   Resume из GUI и новые ответы модели после рестарта.
3. **Финансовая ошибка в моём же отчёте найдена и исправлена**: запас над резервом $8.50 тает за
   **2.18 суток**, а не за 60. Расчёт теперь строится из счёта провайдера, а не из текста.

Осталось ровно одно обязательное: подтвердить **новые реальные tool calls после рестарта** на
живой модели. Harness к этому готов и проверен офлайн, но запуск стоит денег, которых над
резервом сейчас $0.508.

## 3. Что было поручено и что сделано

| Требование | Результат | Доказательство |
|---|---|---|
| Исправить зависание окна на загрузке backend | **PASS** | `27ca18d`; 3 новых Rust-теста; окно сразу выходит в рабочую область |
| Исправить autostart-тест, писавший в логин в release | **PASS** | `c38f2ef` |
| Не давать recovery убивать собственный медленный бут | **PASS** | `beb449b`; live-подтверждено на задаче `2485c5ab` |
| Исправить гонку compute 409, валившую генерацию | **PASS** | `1cb2582`; 7 тестов; 212 targeted зелёных |
| Убрать пустой ответ ассистента при недоступной модели | **PASS** | `ecb4f07`; 4 теста; подтверждено в окне (сохранённая строка `status=error` с текстом) |
| Считать файлы, созданные процессами (`run_python`) | **PASS** | `d230ddb`; 11 тестов; `files_source=workspace_diff` |
| Desktop staging на актуальном коде | **PASS** | `gui-d-check.json`, `gui-task.json`, `gui-recovery.json`, `gui-restore.json` |
| Актуальный установщик + release gate | **PASS** | `273dd25e…`, gate **22/22** |
| Исправить финансовый расчёт | **PASS** | `5979769`; `finance-state.json`; 2.18 суток |
| Подготовить окончательный LIVE LEVEL 7 | **PASS (готовность)** | `level7_gui.py`, `level7-harness-offline.json`, `ARMED-manifest.json`, `golive.py` |
| Watchdog и cleanup без денег | **PASS** | `watchdog-selftest.json` (terminate + confirm) |
| Подтвердить новые tool calls после рестарта на Qwen | **NOT_TESTED** | `BLOCKED_AUTHORIZATION` (см. §9) |
| Установка NSIS в чистое окружение | `NOT_TESTED` | единственная среда — машина с production 1.2.6; установка поверх запрещена |
| Remote CI | `NOT_RUN` | у токена нет scope `workflow` |

## 4. Дефекты: первопричина и исправление

### 4.1 Загрузка backend замораживала всё окно (`27ca18d`)
`spawn_and_wait` держал мьютекс супервизора всю загрузку (45 с dev / 90 с packaged), каждый
ожидавший вызов запускал новую загрузку, а `backend_status` был синхронным и исполнялся в главном
потоке окна. Несколько нажатий «Повторить запуск» замораживали **весь Tauri IPC**: окно навсегда
оставалось на «Проверяю локальный сервер…» при живом backend. Исправление: коалесинг вызовов через
`try_lock` (второй вызов получает честный `starting` + диагностика `BOOT_IN_PROGRESS`),
`backend_status` стал async, загрузочный вызов в UI ограничен по времени, исчерпание попыток
показывает честную ошибку с кнопкой. 3 новых Rust-теста.

### 4.2 Recovery убивал собственный медленный бут (`beb449b`)
`recover()` эскалировал к `restart_backend`, который **останавливает** owned sidecar, по одному
лишь таймауту вызова. В LIVE бут включает adoption Pod'а и законно медленнее: три здоровых бута
подряд были убиты, окно осталось без backend. Теперь эскалация требует состояния `error`.
Подтверждено живьём: после kill окно подняло **другой** процесс, сохранив Pod.

### 4.3 Autostart-тест писал в логин оператора (`c38f2ef`)
Тест доказывал, что dev-сборка не регистрируется, но безусловно вызывал регистрирующую функцию; в
`cargo test --release` это создало бы запись в login. Тест теперь применим только к debug-сборке.

### 4.4 Гонка аренды compute валила генерацию (`1cb2582`)
`operation()` брал глобальную аренду одним `UPDATE` и при `rowcount != 1` сразу бросал 409.
Фоновый `tick()` держит ту же аренду на весь проход (несколько сетевых вызовов) каждые 5 с; запрос,
попавший в это окно, получал 409, и `chat_stream` ронял всю генерацию (`generation_failed`), а
задача уходила в `INTERRUPTED`. Исправление: `operation(wait_seconds)` — ограниченное ожидание
(по умолчанию **12 с**, настройка 0…30); `tick()` остаётся с нулём и пропускает проход; новый тип
`ComputeBusy` отличает транзиентную коллизию от политического отказа. Политика (`price_limit`,
403, бюджет) не повторяется никогда.

### 4.5 Пустой пузырь ассистента (`ecb4f07`)
На пути исключения сохранялось `public_assistant_text("".join(parts))`, то есть `""` при пустом
буфере — в историю писался пустой assistant-message. Теперь формируется типизированный
`failure_text` (БД занята, 409 GPU, коды compute, коды модели, общая фраза), статус остаётся
честным `error`, запрос/чат/`task_id` не трогаются.

### 4.6 `files_changed` не видел работу процессов (`d230ddb`)
Счётчик брался только из метаданных инструмента; `write_file` возвращает `after_sha256`, а
процессные инструменты — ничего. Добавлен `workspace_diff.py`: ограниченный снимок workspace до и
после процесса, создание/изменение/удаление/переименование, кэши и сборка исключены, симлинки не
разыменовываются, «неизвестно» вместо нуля при слишком большом дереве; падение после частичной
записи тоже считается.

## 5. Настоящее окно и LIVЕ-доказательства

### 5.1 Desktop LIVE с настоящей Qwen — PASS
Задача `6598661b`, модель `orcarouter-qwen38-27b-q5km` на L40S в US-MO-1: 13 `MODEL_RESPONSE`,
**21 реальный tool call**, 3 созданных файла, настоящий pytest, `verification.tests=passed`,
`evidence_ok=true`, ровно одно `COMPLETED`.

### 5.2 Kill → рестарт → тот же Pod → тот же `task_id` — PASS
Задача `2485c5ab`: убит PID 5720 (процесс исчез, API недоступен в тот же миг), поднялся **другой**
процесс (PID 6668), Pod `3yepn4a202s1y3` сохранён, задача осталась `INTERRUPTED` и возобновляема,
Resume принят из окна (`POST /resume` 200, событие `RESUMED`).

### 5.3 Resume-цепочка — PASS (кроме одного пункта)
Задача `76294f9e`: после Resume **2 новых `MODEL_RESPONSE`**, `tests=passed`, `evidence_ok=true`,
ровно одно `COMPLETED`, файлы проекта на диске. **Новых `TOOL_RESULT` после рестарта нет** — модель
уже закончила записи до kill, после resume осталась проверка.

### 5.4 Верификатор работает в обе стороны — PASS
`87f11de1` → `FAILED / evidence_failed` (недоказанную работу не принял). `8a9a574b` и `76294f9e` →
`evidence_ok=true` с настоящим `pytest -q` в evidence.

### 5.5 D-9 не даёт жечь деньги — PASS
`ca304669` → `startup_timeout`, Pod остановлен, задача честно завершена, второй Pod не создан.

### 5.6 Desktop staging на исправленном коде (fake inference, без GPU) — PASS
Чат и потоковый ответ; **модель остановлена → в чате текст «Ответ модели прервался. Запрос
сохранён — повторите попытку.»** и сохранённая строка `status=error`; модель вернулась → тот же чат
снова отвечает; задача: 4 файла, `files_changed=4`, честная панель «Не удалось завершить ·
tests_not_verified»; recovery: убит PID 24080, тот же `task_id`, Resume через GUI; история
восстановлена после перезапуска. Статус — **VERIFIED_OFFLINE**, не PROVEN_LIVE.

## 6. Артефакт и проверки

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 328 406 | `273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5` |
| `alex-llm.exe` | 6 038 528 | `d065ae043f54e4d2ad7fbb144273adc4e8aa44cb2a221769e4f004cfbb38e276` |
| `alex-backend.exe` | 23 627 923 | `a2691838f3b7e0f62dc8f10092494610871140b52b7a557b4ba1c4386fa2ac54` |
| updater | — | ключ `9B328EFF111D1FB2`, minisign ED, подпись проверена |
| Authenticode | — | нет — `WAIVED_BY_OWNER` (15 Nov 2026) |

`verify-artifact` — **8/8 PASS**. Продуктовый код с момента сборки не менялся
(`git diff 644b2bd..HEAD` — только `artifacts/`), незакоммиченного кода нет.

| Проверка | Результат |
|---|---|
| Backend, полный прогон | **1236 passed, 4 skipped** |
| Backend, затронутые наборы после исправлений | **212 passed** |
| Backend, новые + негативная матрица LEVEL 7 | **30 passed** |
| Backend, приёмка (UIA, security, memory, recovery, provenance) | **48 passed** |
| Gateway | **262 passed** |
| Rust debug / release | **137 passed, 2 ignored** / **137 passed, 2 ignored** |
| Frontend Vitest / tsc / Prettier / Vite | **328 passed** / PASS / PASS / PASS |
| Playwright e2e | PASS |
| Ruff (backend, gateway, формат) | PASS |
| BasedPyright backend / gateway | **0 errors, 0 warnings** |
| Release gate (candidate) | **22/22 PASS** (дважды: `beb449b`, `644b2bd`) |
| Linux | NOT_RUN в этой сессии |
| Remote CI | NOT_RUN (нет scope `workflow`) |

## 7. Деньги, инфраструктура, производство

| Показатель | Значение |
|---|---|
| Финансовая серия | `d516f71c83f347289452398e0f972f98`, лимит **$5.00** кумулятивно |
| Баланс (живое чтение `22:49Z`) | **$9.0079463276** |
| Над резервом $8.50 | **$0.5079463276** |
| Ставка хранения (измерено) | 2 × $0.11666667/том/сутки = **$0.009722/ч** |
| **Время до резерва при одном хранении** | **52.25 ч = 2.18 суток** |
| GPU по счёту провайдера за 25.11 | **$3.10125** |
| Активных Pod | **0** |
| Network Volume | 2 × 50 GB STANDARD, не покупались и не удалялись |
| GPU-монитор (Task Scheduler) | **Disabled** |

**Исправленная ошибка:** предыдущая редакция моего отчёта утверждала «резерв сохранится ~60
суток». Это неверно (перепутаны сутки и час). Верно: 2.64 суток на момент первой проверки и
**2.18 суток** на момент этой. Расчёт теперь строится из `GET /v2/billing/network-volumes`
(30 дней, два тома) и пересчитывается скриптом `finance_now.py`, а не берётся из текста.

Production (read-only): `users 2 | chats 54 | messages 120 | integrity ok | fk 0 | alembic 0016` —
совпадает с историческим baseline. Production не переустанавливалась и не мигрировалась; её база,
device credentials, ключ RunPod и запись автозапуска не изменялись.

## 8. Подготовка LIVE: что готово

| Компонент | Состояние | Доказательство |
|---|---|---|
| Драйвер LEVEL 7 | готов | `level7_gui.py`: kill по **tool-ledger** (≥2 выполненных `TOOL_RESULT` при незавершённом плане), а не по таймеру |
| Анти-replay | готов | требуется **новый `tool_call_id`** после рестарта |
| PASS только для LIVE | готов | `same_pod_adopted` требует непустой `pod_id` → офлайн PASS невозможен |
| Офлайн-проверка harness | **PASS механики** | `level7-harness-offline.json`: kill ✓, рестарт другим PID ✓, тот же `task_id` ✓, 7 новых `MODEL_RESPONSE` ✓, **6 новых `TOOL_RESULT` с новыми id** ✓ |
| ARMED manifest | `armed=false` | блокеры: `budget_below_working_minimum`, `no_bookable_candidate_in_mo1` |
| Watchdog | проверен | `watchdog-selftest.json`: pod_seen → terminate (1 раз) → confirmed → exit 0 |
| Гейт запуска | работает | `golive.py --minutes 20` → **NO-GO**, ровно две причины, худший случай с повтором $0.2950 |

Заодно найден дефект legacy-монитора: `live-qwen/monitor/monitor.py` падает с `NameError: rdir` в
`automatic_live()`. Задача планировщика с ним отключена; оплачиваемое окно использует проверенный
`watchdog_arm.py`. Это инструментальный, не продуктовый дефект.

## 9. Что осталось и почему

| Остаток | Тип | Основание |
|---|---|---|
| Новые реальные tool calls после рестарта (LEVEL 7 LIVE) | `NOT_TESTED` | нужен Pod; над резервом $0.508, хранение съедает их за 2.18 суток, в MO-1 карта не бронируется |
| Живые research / computer-use / memory моделью | `NOT_TESTED` | требуют того же окна |
| Установка NSIS в чистое окружение | `NOT_TESTED` | единственная среда — машина с production 1.2.6; установка поверх запрещена |
| Remote CI | `NOT_RUN` | у токена нет scope `workflow` |
| Ёмкость GPU | `BLOCKED_EXTERNAL` | TX-3 без совместимых карт, MO-1 — окна в минуты |

## 10. Git

```
40b2d79 Keep the staging probe screenshot with the evidence
fa6d04f Gate the paid window and prove the watchdog without spending
5979769 Correct the storage projection and arm the LIVE run
f59371f State that the installed package was not re-run
0418495 Record the engineering completion evidence and the current artifact hashes
644b2bd Format the new regression tests
d230ddb Count the files a process tool really changed
ecb4f07 Never leave an empty assistant bubble on a failed turn
1cb2582 Wait for the compute lease instead of failing the turn
84e59d6 Record the final balance reading in the report
5521f18 Record the LIVE acceptance evidence and the artifact hashes
beb449b Never restart a backend that is still booting
c38f2ef Keep the autostart test out of a release-profile run
27ca18d Stop a backend boot from wedging the whole window
d0e68aa Make the real LIVE path able to start and to survive a stall
```

Force-push и destructive reset не выполнялись; чужие изменения не перезаписывались; релиз не
публиковался.

## 11. Воспроизведение

```powershell
# новые регрессионные наборы
apps\backend\.venv\Scripts\python.exe -m pytest -q `
  apps\backend\tests\test_127_compute_lease.py `
  apps\backend\tests\test_127_empty_answer.py `
  apps\backend\tests\test_127_files_changed.py

# деньги и гейт (read-only, ничего не создаёт)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\finance_now.py
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\golive.py --minutes 20

# механику harness без GPU
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\start_fake_detached.py
powershell -File artifacts\acceptance-127\staging\launch-stage.ps1
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\level7_gui.py

# watchdog на фикстуре (без сети и без Pod)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\watchdog_selftest.py

# артефакт
apps\backend\.venv\Scripts\python.exe scripts\release-gate.py verify-artifact `
  --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" `
  --signature "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe.sig" `
  --expect-sha256 273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5
```

## 12. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/finance-state.json` | баланс, ставка хранения, 2.18 суток до резерва, счёт GPU |
| `artifacts/acceptance-127/live/golive.json` | NO-GO и его точные причины |
| `artifacts/acceptance-127/live/watchdog-selftest.json` | terminate + подтверждение остановки |
| `artifacts/acceptance-127/live/level7-harness-offline.json` | kill по ledger, новые tool calls с новыми id |
| `artifacts/acceptance-127/live/ARMED-manifest.json` | готовность и честные блокеры |
| `artifacts/acceptance-127/live/level7-live.json` | kill → рестарт → тот же Pod → Resume |
| `artifacts/acceptance-127/live/level7-resume.json` | resume-цепочка `76294f9e` |
| `artifacts/acceptance-127/staging/gui-{d-check,task,recovery,restore}.json` | окно, инструменты, recovery, история |
| `artifacts/acceptance-127/staging/shots/*.png` | реальные скриншоты окна |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши артефактов |
| `artifacts/agent-state.json` | машинное состояние и следующее действие |

## 13. Правило отчётности

Только наблюдаемые данные. `BLOCKED_AUTHORIZATION`, `BLOCKED_EXTERNAL`, `NOT_TESTED` и `NOT_RUN`
не повышены до `PASS`; частичный результат не выдан за готовый релиз; неисправленных критических
дефектов в доступных сценариях нет; секретов в отчёте нет.
