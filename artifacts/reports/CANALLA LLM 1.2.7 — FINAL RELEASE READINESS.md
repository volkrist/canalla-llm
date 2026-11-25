# CANALLA LLM 1.2.7 — FINAL RELEASE READINESS

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop (`alex-llm`) |
| Версия | **1.2.7** (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на входе задания | `40b2d793c72fdd45807699dd7a4bbbe44ad2edab` |
| **HEAD сейчас** | **`ceac89a`** |
| Кодовый HEAD установщика | `644b2bd37b4a19be8f227cb199f6f3b2e6e69cce` |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, sha256 `273dd25e…` |
| Production | Canalla **1.2.6**, read-only, не изменялась |
| **Вердикт** | **`RELEASE_BLOCKED_AUTHORIZATION`** (уровень продукта — `ENGINEERING_COMPLETE_OFFLINE`) |

## 2. Резюме

Всё, что можно было сделать без денег, закрыто. Единственный невыполненный обязательный
критерий — **новые реальные tool calls после рестарта backend на настоящей Qwen** — требует
оплачиваемого GPU-окна, а над резервом сейчас **$0.4982**, и эта сумма тает на **$0.009722 каждый
час** сама по себе (хранение двух томов).

Дополнительно в этой сессии: **исправлен реальный дефект legacy GPU-монитора** (он не мог
записать собственный статус вообще) и этот монитор **закрыт от случайного платного запуска**;
подтверждено отсутствие изолированной среды для чистой установки; проверены живой Research и
набор функций (Computer Use, Memory, Security, Recovery) — 53 зелёных теста.

## 3. Финансы (P0) — измерено, не выведено из текста

| Показатель | Значение | Источник |
|---|---|---|
| Баланс | **$8.9982241054** | `myself.clientBalance`, `2026-11-25T23:07Z` |
| Резерв | **$8.50** | политика владельца |
| **Над резервом** | **$0.4982241054** | расчёт |
| Хранение, 1 том | $0.11666667/сутки | `GET /v2/billing/network-volumes` (30 дней) |
| Хранение, 2 тома | **$0.009722/час = $0.2333/сутки** | расчёт; совпадает с `currentSpendPerHr = 0.01` |
| **До порога $8.50** | **51.25 ч = 2.14 суток** | $0.4982 / $0.009722 |
| GPU по счёту за 25.11 | **$3.101250** | `GET /v2/billing/pods` |
| Активных Pod | **0** | `GET /v2/pods` → `[]` |
| GPU Monitor (Task Scheduler) | **Disabled** | `Get-ScheduledTask` |

**Тома (оба на месте, ничего не удалялось):**

| id | Имя | Размер | Тип | ДЦ |
|---|---|---|---|---|
| `uwgeaie5b0` | `orcarouter-storage` | 50 GB | STANDARD | US-TX-3 |
| `y92bt25ru8` | `orcarouter-storage-mo1` | 50 GB | STANDARD | US-MO-1 |

### Честная формулировка про резерв

`RESERVE_PROTECTED` **не заявляется**. Новых GPU-расходов нет (0 Pod), но **хранение продолжает
списываться**, поэтому баланс неизбежно снижается и пересечёт $8.50 примерно через **2.14 суток**,
если ничего не изменить. Это три разных факта: нет GPU-расходов ≠ нет расходов вообще ≠ резерв в
безопасности.

### Экономические варианты (посчитано, ничего не выполнено)

| Вариант | Стоимость | До резерва | Модель | LIVE-тесты |
|---|---|---|---|---|
| **A. Оставить оба тома** | $0.2333/сутки | 51.25 ч | доступна в обоих ДЦ | невозможны: над резервом $0.498 < рабочего минимума $1.00 |
| **B. Оставить один том** | $0.1167/сутки | 102.5 ч | **не подтверждено без монтирования**, какой том держит GGUF | тот же блок по деньгам; удаление необратимо и без разрешения недопустимо |
| **C. Пополнить баланс** | $0.2333/сутки | зависит от суммы | оба тома сохраняются | **единственный вариант**, открывающий LIVE |

Тома не удалялись, счёт не пополнялся, новых ресурсов не покупалось.

## 4. LEVEL 7 LIVE — состояние

### Доказано (настоящая Qwen, настоящее окно)
Desktop LIVE `6598661b` (21 tool call, 3 файла, pytest, `tests=passed`, 1 COMPLETED) · kill backend
PID 5720 → новый PID 6668 · тот же Pod `3yepn4a202s1y3` · тот же `task_id` · Resume из GUI
(`POST /resume` 200, `RESUMED`) · 2 новых `MODEL_RESPONSE` после рестарта (`76294f9e`) ·
independent verifier в обе стороны (`evidence_ok=true`, `evidence_failed`).

### Не доказано
**Новый `TOOL_RESULT` после рестарта на настоящей Qwen.** В `76294f9e` модель закончила записи до
kill; в `2485c5ab` после `RESUMED` исчезла ёмкость GPU.

### Готовность harness — `READY_FOR_LIVE`
Код `level7_gui.py` не менялся после последней бесплатной проверки (git: `5979769`, дерево чистое).

- Kill триггерится **состоянием tool-ledger** (≥2 выполненных `TOOL_RESULT` при незавершённом
  плане), а не таймером.
- Требуется **новый `tool_call_id`** после рестарта — replay не пройдёт.
- `same_pod_adopted` требует непустой `pod_id` → **офлайн PASS недостижим**.
- Офлайн-прогон (`level7-harness-offline.json`): kill ✓, рестарт другим PID ✓, тот же `task_id` ✓,
  7 новых `MODEL_RESPONSE` ✓, **6 новых `TOOL_RESULT` с 6 новыми id** ✓, `evidence_ok` ✓.
  Не проходят только LIVE-пункты (нет Pod; fake-проект не проходит pytest) → **VERIFIED_OFFLINE**.

## 5. Legacy GPU monitor — исправлен и закрыт

**Дефект:** `automatic_live()` обращался к `rdir`, которого нет в области видимости, поэтому
`build_status()` падал с `NameError` **на каждом не-терминальном проходе**. Монитор физически не мог
записать собственный статус.

**Исправление:** пауза стала параметром (`automatic_live(state, paused)`), вызывающие передают
`is_paused(rdir)`. Добавлен тест — **5 passed** (статус без ошибки, `ARMED`, `PAUSED_BY_OPERATOR`,
запрет платного прохода без opt-in, read-only `--status`).

**Закрытие от случайного запуска:** монитор помечен deprecated в пользу
`artifacts/acceptance-127/live/watchdog_arm.py`; платный проход (`--once` / обычный) требует
`CANALLA_LEGACY_MONITOR=1`, иначе выход 2 с объяснением. `--status` и `--self-test` остаются
бесплатными. Task Scheduler остаётся **Disabled**, я его не включал.

**Известное ограничение (честно):** собственный `--self-test` монитора доходит до проверки журнала
расходов и падает на отсутствующем `batch-spend.jsonl`: функция `batch.append_journal` **не
вызывается ни из одного пути** — это дормантная возможность, а не действующий учёт. Авторитет
расходов — счёт провайдера. Монитор не используется в текущем процессе.

## 6. Чистая установка Windows — `NOT_TESTED`

Проверено read-only, без изменения конфигурации системы:

| Среда | Наличие |
|---|---|
| Windows Sandbox (`WindowsSandbox.exe`) | **отсутствует** |
| Hyper-V (`vmms`) | **отсутствует** |
| VirtualBox / VMware / QEMU | **отсутствуют** |

Включать компоненты Windows (риск перезагрузки/поломки рабочей машины) и покупать облачную VM
запрещено заданием. Установка 1.2.7 поверх production 1.2.6 запрещена. Поэтому
`NSIS_CLEAN_INSTALL = NOT_TESTED`; сам установщик проверен гейтом (имя, версия, подпись, URL,
sha256).

## 7. GitHub CI — `NOT_RUN`

`gh auth status`: аккаунт `volkrist`, scopes **`gist`, `read:org`, `repo`** — **нет `workflow`**.
Workflow-файлы в репозитории есть (`ci.yml`, `linux-gate.yml`, `release-candidate.yml`,
`updater-e2e.yml`), всего на remote 248 прогонов, последние Linux gate на
`feature/canalla-1.2.7-autonomous-agent` — успешны. Наша ветка **не публиковалась**, поэтому
прогонов для её коммитов нет; запустить их без `workflow` scope нельзя. Права не обходились, токены
не создавались.

## 8. Остальные функции — что реально проверено

| Проверка | Результат |
|---|---|
| **Research (живой, сеть)** | **5 passed**: чтение реальной публичной страницы, `deep_research` с записью источника, бесплатный поиск через публичный API, arXiv-выдача, `web_fetch` без ключа |
| **Computer Use (scripted UIA)** | PASS в составе группы |
| **Memory / Resume** | PASS в составе группы |
| **Security (workspace, path, symlink, redaction)** | PASS в составе группы |
| **Recovery matrix / stall sweep / provenance / agent core** | PASS в составе группы |
| Группа целиком | **48 passed** (47.9 s) |
| Модельные LIVE-прогоны Research / Computer Use / Memory | **NOT_TESTED** — требуют настоящей Qwen и GPU-окна |

## 9. Артефакт, гейт, production

| Проверка | Результат |
|---|---|
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 328 406 B, `273dd25e…`, собран из `644b2bd` |
| `verify-artifact` | **8/8 PASS** (имя, sha256, ключ `9B328EFF111D1FB2`, подпись, baked Gateway URL) |
| Release gate (candidate) | **22/22 PASS** на `644b2bd` |
| Продуктовый код после сборки | **не менялся** (`git diff 644b2bd..HEAD` — только `artifacts/`) |
| Пересборка | **не выполнялась** — причины не было |
| Authenticode | отсутствует — `WAIVED_BY_OWNER` |
| Production 1.2.6 | `users 2 · chats 54 · messages 120 · integrity ok · fk 0 · alembic 0016` |

## 10. Итоговая матрица

| Критерий | Статус |
|---|---|
| Настоящее Desktop-приложение работает | **PASS** |
| Настоящая Qwen выполняет инструменты | **PASS** |
| Desktop LIVE | **PASS** |
| LEVEL 7 offline | **PASS** |
| LEVEL 7 LIVE (полностью) | **PARTIAL** → `BLOCKED_AUTHORIZATION` |
| Independent verifier | **PASS** |
| Recovery через GUI | **PASS** |
| Compute 409 / пустой ответ / files_changed | **PASS** (исправлено и покрыто) |
| Legacy monitor | **FIXED_AND_DEPRECATED** |
| Research (живой) | **PASS** (5 тестов) |
| Computer Use / Memory / Security (scripted) | **PASS** (48 тестов) |
| Research / Computer Use / Memory моделью | **NOT_TESTED** |
| Remote CI | **NOT_RUN** (`not_run_missing_workflow_scope`) |
| Чистая установка NSIS | **NOT_TESTED** (нет изолированной среды) |
| Ёмкость GPU в MO-1 | **BLOCKED_EXTERNAL** |
| Установщик соответствует коду | **PASS** |
| Release gate | **PASS** |
| Production сохранена | **PASS** |
| Резерв $8.50 | **не защищён автоматически**: хранение съедает его за 2.14 суток |

## 11. Оставшиеся блокеры и условия снятия

1. **Деньги.** Нужно пополнение (вариант C) или явное согласие владельца на одну попытку без
   повтора. Без этого `golive.py` остаётся **NO-GO** по `budget_below_working_minimum`.
2. **Ёмкость.** В US-MO-1 карта доступна короткими окнами, в US-TX-3 — нет; второй блокер
   `no_bookable_candidate_in_mo1`.
3. **Модель на томе.** Для варианта B нельзя достоверно подтвердить, какой том держит GGUF, без
   монтирования (это платно). Удаление тома необратимо — без разрешения недопустимо.
4. **Remote CI** — только при появлении `workflow` scope или при разрешённой публикации ветки.
5. **Чистая установка** — только при появлении изолированной среды.

## 12. Точное основание вердикта

`ENGINEERING_COMPLETE_OFFLINE` — три дефекта исправлены и покрыты 22 тестами, legacy-монитор
исправлен и закрыт, 53 живых/скриптовых проверки зелёные, установщик соответствует коду, гейт
22/22, production не тронута.
`RELEASE_BLOCKED_AUTHORIZATION` — единственный невыполненный обязательный критерий (новые реальные
tool calls после рестарта) требует оплачиваемого окна, а над резервом $0.4982 при расходе
$0.2333/сутки. Offline-результат за LIVE не выдаётся.

## 13. Воспроизведение

```powershell
# финансы и гейт (read-only, ничего не создаёт)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\finance_now.py
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\make_armed.py
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\golive.py --minutes 20

# legacy monitor: регрессия и статус (бесплатно)
apps\backend\.venv\Scripts\python.exe -m pytest -q artifacts\acceptance-127\live-qwen\monitor\test_legacy_status.py
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live-qwen\monitor\monitor.py --status

# живой research без GPU
$env:ALEX_LIVE_WEB="1"
apps\backend\.venv\Scripts\python.exe -m pytest -q apps\backend\tests\test_live_web_smoke.py

# артефакт
apps\backend\.venv\Scripts\python.exe scripts\release-gate.py verify-artifact `
  --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" `
  --signature "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe.sig" `
  --expect-sha256 273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5
```

## 14. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/finance-state.json` | баланс, оба тома, ставка, 2.14 суток, варианты A/B/C |
| `artifacts/acceptance-127/live/golive.json` | NO-GO и ровно две причины |
| `artifacts/acceptance-127/live/watchdog-selftest.json` | terminate + подтверждение |
| `artifacts/acceptance-127/live/level7-harness-offline.json` | kill по ledger, новые tool calls с новыми id |
| `artifacts/acceptance-127/live-qwen/monitor/test_legacy_status.py` | 5 регрессионных тестов монитора |
| `artifacts/acceptance-127/live/ARMED-manifest.json` | `armed=false`, блокеры, хеши сценария |
| `artifacts/acceptance-127/staging/gui-*.json` | окно, инструменты, recovery, история |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши артефактов |
| `artifacts/agent-state.json` | машинное состояние и следующее действие |

## 15. Правило отчётности

Только наблюдаемые данные. `BLOCKED_AUTHORIZATION`, `BLOCKED_EXTERNAL`, `NOT_TESTED` и `NOT_RUN` не
повышены до `PASS`. `RESERVE_PROTECTED` не заявлен. Неисправленных критических дефектов продукта в
доступных сценариях нет; секретов в отчёте нет.
