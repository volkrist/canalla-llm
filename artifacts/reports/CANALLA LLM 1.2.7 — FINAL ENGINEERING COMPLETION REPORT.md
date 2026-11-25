# CANALLA LLM 1.2.7 — FINAL ENGINEERING COMPLETION REPORT

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop (`alex-llm`) |
| Версия | **1.2.7** (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| Исходный HEAD (на входе сессии) | `84e59d6af56cd86f79c5999523cacd4196d9c5fb` |
| Итоговый HEAD | **`644b2bd37b4a19be8f227cb199f6f3b2e6e69cce`** |
| Кодовый HEAD установщика | `644b2bd` (после него — только артефакты и этот отчёт) |
| Production | **Canalla 1.2.6**, не изменялась |
| Итоговый вердикт | **ENGINEERING_COMPLETE_OFFLINE** + **LEVEL7_LIVE = PARTIAL** + **RELEASE_BLOCKED_AUTHORIZATION** |

Это не «ещё один отчёт вместо работы»: три подтверждённых продуктовых дефекта исправлены,
покрыты 22 новыми тестами, проверены в настоящем окне, установщик пересобран на этом HEAD, а
release gate проходит 22/22. Оставшийся блокер — только деньги на GPU-окно.

## 2. Итог одной таблицей

| Критерий | Статус |
|---|---|
| compute 409 race | **FIXED_AND_VERIFIED** |
| Пустой ответ ассистента | **FIXED_AND_VERIFIED** |
| files_changed | **FIXED_AND_VERIFIED** |
| Desktop staging на актуальном HEAD | **PASS** |
| Backend / gateway / frontend / Rust / static | **PASS** (числа в §6) |
| Release gate | **22/22 PASS** |
| Установщик | собран, подписан, sha256 `273dd25e…` |
| Production 1.2.6 | не изменена |
| LEVEL 7 LIVE (новые tool calls после restart) | **NOT_TESTED** → `BLOCKED_AUTHORIZATION` |
| Remote CI | `NOT_RUN` (нет scope `workflow`) |

## 3. Исправленные дефекты, первопричина и доказательство

### A. compute 409 валил генерацию

**Симптом.** `generation_failed type=HTTPException`, задача уходила в `INTERRUPTED`,
`compute_monitor_failure type=HTTPException` каждые 5 секунд.

**Первопричина.** `RunPodController.operation()` берёт глобальную аренду одним `UPDATE` и при
`rowcount != 1` сразу бросает 409. Фоновый `tick()` держит ту же аренду на весь проход (несколько
сетевых вызовов) каждые 5 с. Запрос, попавший в это окно, получал 409, и `chat_stream` превращал
исключение в падение всей генерации. Аренда — механизм «одна provisioning-операция», а не
пользовательская блокировка, поэтому временная коллизия не должна завершать ход.

**Исправление.** `operation(wait_seconds=0)`: ограниченное ожидание освобождения аренды
(по умолчанию **12 с**, настройка `COMPUTE_LEASE_WAIT_SECONDS`, допустимо 0…30). Пользовательские
пути (`ensure_on_demand`, `start_compute`, `stop_compute`, `search_gpu`, `begin_generation`,
`update_preferences`, `refresh_billing`, `shutdown_managed`) ждут; `tick()` остаётся с нулём и
пропускает проход. Новый тип `ComputeBusy(HTTPException)` со статусом 409 различает транзиентную
коллизию от политического отказа; политика не повторяется никогда.

**Тесты (`tests/test_127_compute_lease.py`, 7):** A1 мгновенный 409 и тип; A2 ожидание внутри окна;
A3/A10 отказ ограничен по времени; A4 два вызывающих никогда не держат аренду одновременно;
A5/A9 guarded-шаг вызывается ровно один раз (нет второго provisioning); A8 старт генерации
переживает короткую коллизию; A7 границы настройки.

### B. Пустой пузырь ассистента

**Симптом.** При недоступной модели в чате оставался пустой ответ (задача при этом честно была
`WAITING_LLM / price_limit`).

**Первопричина.** В `chat_stream` на пути исключения сохранялось
`public_assistant_text("".join(parts))` — при пустом буфере это `""`, и в историю писался пустой
assistant-message (со `status=error`, но без текста).

**Исправление.** На пути ошибки формируется `failure_text`: занятость БД, транзиентный 409 GPU,
типизированный код compute (`price_limit`, `gpu_unavailable`, …), коды модели (`llm_unavailable`,
`llm_timeout`, `llm_stalled`, `stream_interrupted`, `loading_model`, `offline`) или общая фраза.
Если собранного текста нет и статус не `complete`, сохраняется это объяснение. Статус остаётся
честным `error`, запрос пользователя, чат и `task_id` не трогаются.

**Тесты (`tests/test_127_empty_answer.py`, 4):** B1 недоступная модель; B4 таймаут; B5 частичный
текст сохраняется при обрыве; B6 сам запрос и чат выживают.

### C. files_changed не видел работу процессов

**Симптом.** Задача, писавшая файлы через `run_python`, показывала `files_changed = 0`.

**Первопричина.** `LocalTaskController.note_command` берёт число из метаданных инструмента.
`write_file` возвращает `after_sha256` (счётчик = 1), а процессные инструменты не возвращают
ничего, поэтому счётчик оставался нулевым.

**Исправление.** `app/tools/local/workspace_diff.py`: ограниченный снимок рабочей области до и
после процессного инструмента. Учитываются создание, изменение, удаление и переименование;
одинаковое содержимое не считается изменением (малые файлы несут дайджест); кэши и сборка
(`__pycache__`, `.pytest_cache`, `node_modules`, `dist`, …) исключены; символические ссылки не
разыменовываются (выход за workspace невозможен); при слишком большом дереве результат —
«неизвестно», а не выдуманный ноль. Процесс, упавший после частичной записи, тоже учитывается
(`note_files`).

**Тесты (`tests/test_127_files_changed.py`, 11):** C1 отчёт `write_file`; C2 создание; C3 изменение;
C4 без изменений; C5 повторная запись тех же байт; C6 падение после записи; C7 удаление и
переименование; C8 кэши; C9 ссылка наружу; C10 отсутствующий корень = «неизвестно»; плюс
сквозная проверка связки executor → metadata → ledger.

## 4. Desktop staging на исправленном HEAD (настоящее окно)

Fake inference (детерминированно, без GPU, без денег) — поэтому статус **VERIFIED_OFFLINE**, не
PROVEN_LIVE.

| Проверка | Результат | Доказательство |
|---|---|---|
| D1 окно запускается | PASS | `gui-d-check.json` phase=chat |
| D2/D3 чат и потоковый ответ | PASS | потоковый текст виден; сохранённый ответ `status=complete`, 291 символ |
| D6 ошибка модели в интерфейсе | PASS | модель остановлена → новый пузырь с текстом; сохранённая строка `status=error`, «Ответ модели прервался. Запрос сохранён — повторите попытку.» |
| B7 модель вернулась | PASS | тот же чат снова отвечает (`back_ok=true`) |
| D4/D5 инструменты и счётчик | PASS | `gui-task.json`: 4 файла, 4 tool call-а, `files_changed=4`, честная панель «Не удалось завершить · tests_not_verified» |
| D7/D8 recovery через GUI | PASS | `gui-recovery.json`: убит PID 24080, backend вернулся, панель «Прервано» + Resume, `task_id` до/после совпадает, задача продолжилась |
| D10 история после перезапуска | PASS | `gui-restore.json`: `history_restored=true`, `composer_ready=true` |

Замечание честности: в первом прогоне проверка «модель недоступна» ложно прошла на предыдущем
пузыре; проверка исправлена (считается только новый пузырь), и она перезапущена.

## 5. Новые тесты

| Файл | Тестов | Итог |
|---|---|---|
| `tests/test_127_compute_lease.py` | 7 | PASS |
| `tests/test_127_empty_answer.py` | 4 | PASS |
| `tests/test_127_files_changed.py` | 11 | PASS |
| **Итого новых** | **22** | **PASS** |

## 6. Все проверки с числами

| Проверка | Результат |
|---|---|
| Backend, полный прогон `release-gate candidate` | **PASS** (в составе гейта) |
| Backend, затронутые наборы (compute/cloud/api + 3 новых) | **212 passed** |
| Backend, дефекты + негативная матрица LEVEL 7 | **30 passed** |
| Backend, бесплатная приёмка G (UIA, security, memory, recovery, provenance, agent core) | **48 passed** |
| Gateway | **262 passed** |
| Rust (`cargo test`, в гейте) | PASS |
| Frontend Vitest / tsc / Prettier / Vite | PASS |
| Playwright | PASS |
| Ruff (backend + gateway, и формат) | PASS |
| BasedPyright backend / gateway | **0 errors, 0 warnings** |
| Release gate (candidate) | **22/22 PASS** |
| Artifact verification | PASS (ключ `9B328EFF111D1FB2`, подпись, URL, коммит) |
| Linux | **NOT_RUN** в этой сессии |
| Remote CI | **NOT_RUN** (нет scope `workflow`) |

## 7. Артефакт

| Поле | Значение |
|---|---|
| Файл | `Canalla LLM_1.2.7_x64-setup.exe` |
| Размер | 95 328 406 B |
| SHA-256 | `273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5` |
| `alex-llm.exe` | 6 038 528 B, `d065ae043f54e4d2ad7fbb144273adc4e8aa44cb2a221769e4f004cfbb38e276` |
| `alex-backend.exe` | 23 627 923 B, `a2691838f3b7e0f62dc8f10092494610871140b52b7a557b4ba1c4386fa2ac54` |
| Подпись updater | minisign, ключ `9B328EFF111D1FB2` |
| Authenticode | отсутствует — `WAIVED_BY_OWNER` (15 Nov 2026) |
| Сборка из | `644b2bd37b4a19be8f227cb199f6f3b2e6e69cce` |

## 8. Уровни зрелости (честно)

| Уровень | Статус |
|---|---|
| LEVEL 1–5 | **PROVEN** |
| LEVEL 6 | **PASS** (ранее; сегодня не перезапускался) |
| LEVEL 7 offline | **PASS** |
| LEVEL 7 LIVE | **PARTIAL** — kill, новый PID, тот же Pod, тот же `task_id`, Resume и новые ответы модели доказаны; **новых tool calls после рестарта нет** |
| Desktop LIVE (настоящая Qwen) | **PASS** (задача `6598661b`, 21 tool call, 3 файла) |
| Independent verifier | **PASS** в обе стороны (`evidence_ok`, `evidence_failed`) |
| Computer use (скриптовый UIA) | **PASS** (тесты `test_127_windows_uia`) |
| Computer use / research / memory живьём моделью | **NOT_TESTED** |
| Security (workspace, path, redaction) | **PASS** (тесты) |
| Recovery | **PASS** (offline + настоящий GUI) |

## 9. Деньги и инфраструктура

- Серия `d516f71c83f347289452398e0f972f98`, лимит **$5.00** кумулятивно; история не переписывалась.
- Расход серии ≈ **$3.85**; новых Pod в этой сессии **не создавалось**.
- Баланс RunPod: **$9.1343352162**.
- Над резервом **$8.50** остаётся **$0.6343** — меньше, чем чистое окно LEVEL 7 (~$0.36–0.45) с
  запасом на повтор. Поэтому платные попытки **не запускались**: `BLOCKED_AUTHORIZATION`.
- Активных Pod: **0**. Network Volume: 2 (по 50 GB, STANDARD), не покупались и не удалялись.
- **Стоимость хранения (измерено провайдером, а не оценено):** `GET /v2/billing/network-volumes`
  за 30 дней → два тома по **$0.11666667/том/сутки** = **$0.009722/ч**. Совпадает с
  `currentSpendPerHr = 0.01` в аккаунте.
- **Время до резерва $8.50 при одном только хранении:** $0.50795 / $0.009722 в час =
  **52.25 часа = 2.18 суток** (живое чтение `2026-11-25T22:49Z`; оно сокращается каждым часом).
  *Предыдущая редакция этого отчёта утверждала «~60 суток» — это была ошибка (перепутаны сутки и
  час). Верная величина на момент первой проверки была 2.64 суток, на момент этой — 2.18; она
  пересчитывается из живых данных скриптом `artifacts/acceptance-127/live/finance_now.py` и не
  берётся из текста.*
- **Счёт от провайдера (не дельта баланса):** GPU за 2026-11-25 — **$3.10125**; хранение двух
  томов за 30 дней — **$7.213889** (≈$0.24/сутки). Расход серии по этим записям ≈ **$3.55** на
  24–25 ноября, что согласуется с прежним ledger $0.4298 за более ранние дни.
- Это означает операционное окно, а не «фон»: если владелец не пополнит баланс или не разрешит
  удалить том, порог $8.50 будет пересечён сам примерно через 2.2 суток.

## 10. Production

```
users 2 | chats 54 | messages 120 | integrity ok | fk 0 | alembic 0016
```

Совпадает с историческим baseline. Production не переустанавливалась и не мигрировалась; её база,
device credentials, ключ RunPod и запись автозапуска не изменялись.

## 11. Git

```
644b2bd Format the new regression tests
d230ddb Count the files a process tool really changed
ecb4f07 Never leave an empty assistant bubble on a failed turn
1cb2582 Wait for the compute lease instead of failing the turn
84e59d6 Record the final balance reading in the report   (исходный HEAD)
```

Force-push и destructive reset не выполнялись; чужие изменения не перезаписывались; публикация не
выполнялась.

## 11a. Подготовка LIVE и проверка harness (без GPU)

- **Harness переведён на состояние tool-ledger.** Kill срабатывает не по таймеру, а по числу
  *выполненных* `TOOL_RESULT` (≥2) при незавершённом плане; перед kill записываются
  `tool_call_ids`.
- **Доказательство не принимает replay.** Добавлена проверка `new_tool_call_id_after_restart`:
  после рестарта должен появиться tool call с идентификатором, которого не было до kill.
- **PASS теперь недостижим офлайн:** `same_pod_adopted` требует непустой `pod_id`, поэтому
  офлайн-прогон честно не может стать PASS.
- **Офлайн-прогон harness (fake inference, без GPU, без денег):** `level7-harness-offline.json` —
  kill ✓, реальный рестарт другим PID ✓, тот же `task_id` ✓, 7 новых `MODEL_RESPONSE` ✓,
  **6 новых `TOOL_RESULT` и 6 новых `tool_call_id` после рестарта** ✓, `evidence_ok` ✓.
  Не проходят только LIVE-пункты: нет Pod, и проект fake-модели не проходит pytest. Это
  `VERIFIED_OFFLINE`, не LIVE PASS.
- **ARMED manifest пересобран** под текущий драйвер (`level7_gui.py`, `verify_chain.py`,
  `watchdog_arm.py`, `finance_now.py`): `armed = false`, блокеры
  `budget_below_working_minimum` и `no_bookable_candidate_in_mo1`. Готовность есть, разрешения
  на трату нет.
- **Артефакт сверен:** `verify-artifact` — 8/8 PASS (имя, sha256, ключ `9B328EFF111D1FB2`,
  подпись, baked Gateway URL); продуктовый код с момента сборки не менялся
  (`git diff 644b2bd..HEAD` — только `artifacts/`), незакоммиченного кода нет.
- **Watchdog проверен без денег:** `watchdog_selftest.py` на фикстуре — Pod замечен, по достижении
  потолка вызван `terminate` ровно один раз, исчезновение подтверждено повторным чтением, выход 0
  (`watchdog-selftest.json`).
- **Единый гейт запуска:** `golive.py --minutes 20` → **NO-GO**, причины ровно две:
  `budget_below_working_minimum` (над резервом $0.508 < рабочего минимума $1.00) и
  `no_bookable_candidate_in_mo1` (в наших ДЦ карта сейчас не бронируется). Худший случай окна с
  одним повтором оценён в $0.2950. Гейт ничего не создаёт и не удаляет.
- **Найден и обойдён дефект legacy-монитора:** `artifacts/acceptance-127/live-qwen/monitor/
  monitor.py` падает с `NameError: rdir` в `automatic_live()` при построении статуса. Задача
  планировщика с ним **отключена**, оплачиваемое окно использует `watchdog_arm.py`, чей
  terminate-путь проверен выше. Это инструментальный дефект, а не продуктовый.

## 12. Что осталось и почему

| Остаток | Тип | Основание |
|---|---|---|
| Новые tool calls после рестарта (LEVEL 7 LIVE) | `NOT_TESTED` | нет безопасного платного окна: над резервом $0.51, хранение съедает его за 2.18 суток, и в MO-1 карта не бронируется. Harness (проверен офлайн), ARMED-манифест (`armed=false`), watchdog (проверен) и `golive.py` готовы |
| Живые research / computer-use / memory моделью | `NOT_TESTED` | требуют того же окна |
| Remote CI | `NOT_RUN` | `gh` без scope `workflow`; локальный эквивалент 22/22 |
| Ёмкость GPU | `BLOCKED_EXTERNAL` | TX-3 без совместимых карт, MO-1 — окна в минуты |
| Установка актуального установщика в чистое окружение | `NOT_TESTED` | в сессии проверялся **бинарник приложения** из этой же сборки (staged `alex-llm.exe` = payload установщика) и сам установщик гейтом (имя, версия, подпись, URL, коммит); полная установка NSIS не перезапускалась, потому что единственная доступная среда — машина с production 1.2.6, а установка поверх неё запрещена |

## 13. Точное основание вердикта

`ENGINEERING_COMPLETE_OFFLINE` — потому что три известных дефекта исправлены и доказаны тестами и
настоящим окном, регрессии отсутствуют, установщик собран из этого HEAD и гейт проходит.
`RELEASE_BLOCKED_AUTHORIZATION` — потому что единственный невыполненный обязательный критерий
(новые реальные tool calls после backend restart) требует оплачиваемого окна, а доступный остаток
над резервом ($0.63) не даёт безопасного окна с запасом на повтор. Offline-результат не выдан за
LIVE.

## 14. Как воспроизвести

```powershell
# новые регрессионные наборы
apps\backend\.venv\Scripts\python.exe -m pytest -q `
  apps\backend\tests\test_127_compute_lease.py `
  apps\backend\tests\test_127_empty_answer.py `
  apps\backend\tests\test_127_files_changed.py

# окно на изолированном data root (fake inference, без денег)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\start_fake_detached.py
powershell -File artifacts\acceptance-127\staging\launch-stage.ps1
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\gui_d_check.py chat

# сборка и гейт
powershell -File scripts\build-backend-sidecar.ps1
powershell -File scripts\production-signing.ps1 -Action Build -KeyPath "$env:USERPROFILE\.canalla-updater\production\canalla-updater-production.key"
apps\backend\.venv\Scripts\python.exe scripts\release-gate.py candidate `
  --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" `
  --version 1.2.7 --signature "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe.sig" `
  --expect-sha256 273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5 `
  --expect-commit 644b2bd37b4a19be8f227cb199f6f3b2e6e69cce
```

## 15. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/acceptance-127/staging/gui-d-check.json` | чат, поток, пустой пузырь исправлен, восстановление |
| `artifacts/acceptance-127/staging/gui-task.json` | инструменты, 4 файла, счётчик, честная панель |
| `artifacts/acceptance-127/staging/gui-recovery.json` | kill, тот же task id, Resume через GUI |
| `artifacts/acceptance-127/staging/gui-restore.json` | история после перезапуска |
| `artifacts/acceptance-127/staging/shots/*.png` | реальные скриншоты |
| `artifacts/acceptance-127/live/*.json` | предыдущие LIVE-доказательства (Desktop LIVE, kill/restart, resume) |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши артефактов |
| `artifacts/agent-state.json` | машинное состояние и следующее действие |

## 16. Правило отчётности

Только наблюдаемые данные. `BLOCKED_AUTHORIZATION`, `BLOCKED_EXTERNAL`, `NOT_TESTED` и `NOT_RUN`
не повышены до `PASS`; неисправленных критических дефектов в доступных сценариях нет; секретов в
отчёте нет.
