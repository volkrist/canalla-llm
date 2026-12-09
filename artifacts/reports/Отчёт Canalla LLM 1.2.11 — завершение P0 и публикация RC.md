# Отчёт Canalla LLM 1.2.11 — исправление P0, установка 1.2.11 и публикация RC

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM (внутренний id `alex-llm`) |
| Версия | **1.2.11** — release candidate, опубликован как **pre-release** |
| Дата | 2026-12-09 (UTC) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на старте сессии | `0f5a50bca6295edec546db9bb9f4fd5996e64155` |
| Финальный HEAD | `4c7f6f1` на момент составления; затем только `artifacts/`: `49eee24` (отчёт), `7281ed7` (синхронизация состояния) |
| Удалённый HEAD | совпадает с локальным на каждом этапе (`git ls-remote` после каждого push) |
| Установленная версия | **1.2.11** (`/health` = 1.2.11) |
| Модель | `orcarouter-qwen38-27b-q5km`, Q5_K_M |
| Gateway | `https://gateway.12testers.store`, версия 1.2.3, `/health` 200, database ok |
| Production updater key | `9B328EFF111D1FB2` |
| Authenticode | WAIVED_BY_OWNER — не блокер (решение 15 Nov 2026) |
| Network Volumes | `uwgeaie5b0` (US-TX-3), `y92bt25ru8` (US-MO-1) — сохранены |
| GPU Pod после работы | **0** |

## 2. Краткое резюме

Сессия закрыла инженерную часть трёх P0-дефектов и довела продукт до установленного и
опубликованного релиз-кандидата 1.2.11:

- **host loss**: контроллер парковки и возобновления той же задачи реализован и покрыт
  детерминированными тестами; оркестратор останавливает цикл, а не просит модель «попробовать
  ещё раз».
- **context compaction**: размер считается по всему запросу (system prompt + tool schema + резерв),
  `force` больше не гейтится локальной оценкой, несжимающаяся сводка отклоняется.
- **verification**: отклонённая проверка возвращает структурированный диагноз (какое поле, какие
  виды поддерживаются, пример), а ledger не теряет новую успешную проверку после неудачи.
- **staging модели**: локальная копия GGUF переиспользуется только по manifest с head/middle/tail
  дайджестами и полным sha256; тихий откат на mmap теперь логируется как `ALEX_LLM_FALLBACK`.
- **сборка и установка**: 1.2.11 собран, подписан production-ключом, установлен поверх 1.2.10,
  `/health` и хеши установленных файлов совпали с предсказанными, пользовательские данные и
  `device_id` сохранены.
- **публикация**: GitHub pre-release `v1.2.11` с установщиком, подписью и манифестом; скачанные
  байты совпадают с подписанными, подделанная копия отклоняется.

Чего **нет** и что нельзя выдавать за PASS: платная live-приёмка P0 на реальной Qwen в этой сборке
**не выполнена** (capacity и остаток баланса), независимость A26 от Windows **не доказана**,
updater feed на Gateway **не развёрнут**.

## 3. Что было поручено

Продолжить существующую разработку и довести Canalla до полноценного автономного агента:
устранить P0-дефекты (host_offline, compaction, verification), исправить привязку evidence,
защиту RunPod, целостность копии модели, identity сборки, правдивость состояния и очереди,
провести реальную приёмку, собрать/установить/опубликовать 1.2.11 и выпустить отчёт.
Жёсткие условия: commit → push → проверка remote после каждого этапа; без VM; без Authenticode;
без force-push и перемещения тегов; один платный Pod за раз; без auto top-up; без секретов.

## 4. Что сделано (требование → результат → доказательство)

### 4.1 P0 host_offline (§7)

| Требование | Результат | Доказательство |
|---|---|---|
| Парковка при потере host из любого состояния | `LocalTaskController.observe_tool` переводит READY/INSPECTING/EXECUTING/VERIFYING/RETRYING в `WAITING_DEVICE`, пишет событие, не пишет RETRY | `apps/backend/tests/test_127_host_offline.py` — 3 теста |
| Остановка цикла, а не «объяснение модели» | `context.task_halt = "host_offline"`, `skip_final_stream = True`, `blocked()` прерывает planner | `app/tools/orchestrator.py:2017-2022`, `:524` |
| Возобновление той же задачи | `revive_waiting_device` по свежему heartbeat, `task_id` сохраняется, Stop/Pause побеждают | `apps/backend/tests/test_127_host_revive.py` — 3 теста |
| E2E на реальной Qwen | **NOT_TESTED** — см. §7 | `artifacts/acceptance-127/live/live-run-1.2.11.json` |

### 4.2 P0 compaction (§8)

| Требование | Результат | Доказательство |
|---|---|---|
| Учитывать весь запрос | `estimate_prompt_tokens` считает все сообщения, `tool_calls` и JSON tool schema; измеренный `prompt_tokens` используется как нижняя граница | `app/providers.py:487-506` |
| `force` не зависит от локальной оценки | `if not force and not (over and grown): return False` | `app/tools/orchestrator.py:174` |
| Несжимающаяся сводка не применяется | `COMPACTION_REFUSED` + возврат False | `app/tools/orchestrator.py:200-211` |
| Диагностика частей запроса | `overflow_diagnostic` с system/tools/messages/estimate | `test_127_compaction_force.py` — 4 теста |
| Live-задача с восемью файлами | **NOT_TESTED** — см. §7 | — |

### 4.3 P0 verification (§9)

- Диагноз отклонённой проверки: неизвестное поле называется, отсутствующий `kind` перечисляет все
  поддерживаемые виды и пример, относительный target принимается (`test_127_verify_diagnosis.py`, 6 тестов).
- Ledger: PASS → FAIL → PASS заканчивается на новом PASS; unrelated green evidence не закрывает
  открытую ошибку; диагностическая строка не становится требованием
  (`test_127_evidence_ledger.py`, 4 теста).
- Scratch-файлы исключены из повторной проверки (`22eb391`).

### 4.4 Evidence привязан к запуску (§13)

- `select_task` возвращает задачу только своего `chat_id`, начавшуюся не раньше старта прогона, с
  допуском 30 с на дрейф часов; иначе `None`.
- Добавлен regression на **naive** timestamp из SQLite (реальный краш оплаченного прогона):
  `test_a_naive_task_timestamp_is_read_as_utc`.
- Файлы `product-task-*.json` с чужим `task_id` сохранены как история, не переписаны.

### 4.5 Целостность копии модели и startup (§12)

- `copy_model` переиспользует копию только если размер совпал **и** manifest рядом содержит
  совпадающие head/middle/tail дайджесты; полный sha256 считается за один последовательный проход.
- Обрезанная копия, копия без manifest и повреждённый manifest **не** переиспользуются
  (`test_127_model_staging.py`, 11 тестов).
- Осознанный fallback печатает `ALEX_LLM_FALLBACK=mmap_over_volume reason=…` и переводит фазу в
  `starting_llm_slow`, чтобы 61-минутная загрузка не выглядела нормальной.

### 4.6 Защита RunPod и watchdog (§11)

- Watchdog привязан к точной identity Pod: id, имя, volume и время создания; поиск по префиксу
  имени удалён.
- Маркер потери lease пишется атомарно; `lease_lost_recently()` больше не «истекает» по таймеру.
- Остановка модели подтверждается, а не предполагается.
- **Независимость от Windows не доказана**: по `https://api.runpod.io/v2/openapi.json`
  `CreatePodRequest` не имеет полей terminate-after/TTL/idle-timeout/max-runtime, а `PodAction` —
  только `start/stop/restart/terminate`. Хост-контроллера вне Windows нет. Это записано как
  `OPEN` в `artifacts/agent-state.json`, а не как VERIFIED.
- Доказательство API: `artifacts/acceptance-127/live/a26-provider-api.json`.

### 4.7 Identity сборки и установка (§14, A30)

- `scripts/desktop-exe-identity.py` доказывает, что установленный EXE отличается от компилированного
  ровно одним объявленным NSS-байтом.
- 1.2.11: compiled `b04d0acf…`, предсказанный installed `0c805ae2…`, фактический installed
  `0c805ae2…` — совпало; sidecar `b051ef28…` — совпал.
- `/health`: `version=1.2.11`, `source_digest=d3e9c2c1…`, 172 файла, `provider=llamacpp`.
- Alembic остался **0019**, миграций не запускалось.

### 4.8 Правдивость состояния и очереди (§13, §15)

- `agent_state.py` привязывает публикацию к своей версии, читает новейший манифест и больше не
  подставляет `v1.2.8`.
- Убраны преждевременные `VERIFIED`: A06, A26, A23, A19, A28 переведены в `TESTING` с причиной.
- GPU-зависимые критерии (A02, A03, A08, A10, A11, A21, A25) — `BLOCKED_EXTERNAL` по живому
  capacity-probe; A31 — `EXTERNAL_ACCESS_BLOCKED` по собственному probe.
- `agent_state.py --validate`: `{"ok": true, "errors": []}`.

### 4.9 Публикация

- GitHub pre-release: `https://github.com/volkrist/canalla-llm/releases/tag/v1.2.11`
  (тег на product-commit `b682313`).
- Активы: установщик 95 069 280 байт, подпись 424 байта, манифест.
- Скачанные байты установщика и подписи совпадают с локальными; копия с одним перевёрнутым байтом
  даёт `artifact.signature_verifies FAIL`.
- GitHub хранит пробел в имени как точку (`Canalla.LLM_…`), как и в релизе 1.2.10; подписанный
  trusted comment сохраняет исходное имя.

## 5. Факты об артефактах и хеши

| Артефакт | Размер | SHA-256 |
|---|---|---|
| Установщик `Canalla LLM_1.2.11_x64-setup.exe` | 95 069 280 | `8d7514750adc553f43860406ad2f0420dbdee79d2c1794927b6808c09083afcc` |
| Подпись `.sig` | 424 | `830d5f0ae03793f119dcff92ed610e2a655b126dfeef72f8efd69dd93cb5a359` |
| Скомпилированный `alex-llm.exe` | 6 054 912 | `b04d0acf69a2b6f5c7cae69b1207b753cf756f3035aa53d02d33506c93e32e35` |
| Ожидаемый установленный EXE | — | `0c805ae2aefce0f661f865fea4204d9f80856bcec760de22924955fe8e31c533` |
| Фактический установленный EXE | 6 054 912 | `0c805ae2aefce0f661f865fea4204d9f80856bcec760de22924955fe8e31c533` |
| Sidecar `alex-backend.exe` | 23 726 213 | `b051ef285e01d177bef719b5a73261c31a3d39549212553534b20b63b0c08b81` |
| Tor runtime | 10 248 704 | `da22856f95ee24f8ace4ad1ab04acbd818fd6c3042bc3cf8f1d7cc3fa3edcb2b` |

Правило Tauri bundler: ровно одна замена `__TAURI_BUNDLE_TYPE_VAR_UNK` → `_NSS` по смещению
5 540 218; недекларированных отличий — 0.

## 6. Все проверки с реальными числами

| Проверка | Результат | Где |
|---|---|---|
| Backend pytest | **1529 passed, 4 skipped**, 0 failed (731 с) | `apps/backend` |
| Gateway pytest | **262 passed** (69 с) | `apps/gateway` |
| ruff (app, tests, alembic) | **All checks passed** | `apps/backend` |
| Sidecar stamp | **11 passed** после пересборки | `test_sidecar_stamp.py` |
| `acceptance-live-rc-final.py --self-test` | **28/28** lifecycle cases PASS | без GPU и сети |
| `acceptance-post-release-1.1.0.py --self-test` | **16/16** cases PASS | без GPU и сети |
| `release-gate.py verify-artifact` | **8/8 PASS** (name, sha256, key, Ed25519, signed name, URL, commit) | установщик 1.2.11 |
| Подделанный установщик | **1 FAIL** — `signature does not verify` | отрицательный тест |
| Установка | `/health` = 1.2.11, установленные хеши = предсказанные | `install-1.2.11/install-result.json` |
| Сохранность данных | user rows сохранены, `device_id` `6413489d…` не изменился | `inventory-before/after.json` |
| Backup | `20261209T102435Z-manual`, 9 056 503 байта, verified | `installed-data-preservation.py` |
| `agent_state.py --validate` | `ok: true`, `errors: []` | `artifacts/agent-state.json` |

## 7. Платная live-приёмка: что реально произошло

Окно capacity открылось в 10:29 UTC (US-MO-1: L40S $1.09/ч и A100 $2.09/ч). Был создан **один**
Pod — A100 80GB PCIe по **$2.09/ч** (`7zxnloyc80rtkq`), готов в 10:34:32 (203 с). Баланс до
`0.7993457841`, после `0.402960148`; потрачено около **$0.396**. Pod остановлен оператором в
10:42:46, активных Pod — 0.

Сценарий host-loss был запущен дважды и **не дал доказательства**:

1. host убит после двух tool results — задача уже была `COMPLETED` с 6 результатами;
2. host убит до отправки prompt — задача всё равно `COMPLETED` с 6 результатами.

После прогона найдены **три живых** `alex-host-loop.exe`. Причина: бинарь запускает worker того же
образа, а запустивший процесс завершается, поэтому `Popen.kill()` убивал только launcher. Драйвер
исправлен: убивается дерево процессов, проверяется отсутствие host-бинаря этого репозитория и
ожидается, что продукт сам перестанет считать устройство online, и только потом отправляется prompt.

Исправленный сценарий **не выполнен**: capacity снова закрылся (selectable = 0), остаток баланса
$0.40 недостаточен для ещё одного Pod со загрузкой модели. Сценарий compaction на 8 файлов также
**не запускался**.

Поэтому:

- P0 host_offline: **детерминированные тесты PASS, E2E NOT_TESTED**;
- P0 compaction: **детерминированные тесты PASS, live NOT_TESTED**.

Это не понижение уже полученного результата: в этой сборке live-результата не было.

## 8. Деньги и инфраструктура

| Показатель | Значение |
|---|---|
| Баланс до прогона | $0.7993457841 |
| Баланс после | $0.402960148 |
| Потрачено на GPU | ≈ $0.396 |
| Ставка Pod | $2.09/ч (A100 80GB, US-MO-1) |
| Длительность Pod | 11 мин 37 с |
| Хранение | $0.009954/ч, два Network Volume сохранены |
| Активных Pod сейчас | 0 |
| Auto top-up | не выполнялся |
| Authenticode | не покупался (waived) |

Отдельно: capacity-probe 10:05 UTC — selectable 0; 10:29 UTC — selectable 2; после прогона — снова 0.

## 9. Целостность production

- Установленный продукт: 1.2.11, sidecar совпадает с собранным, stamp = 1.2.11.
- Пользовательская база не мигрировала: alembic **0019**.
- `device_id` и install/session identity сохранены; Credential Manager не читался и не менялся.
- Один manual backup удалён — это документированная retention (10 manual), а не потеря: новый
  pre-upgrade backup создан и проверен, самый новый и последний verified не удаляются.
- `presence_tickets` 5 → 3 — истёкшие TTL-записи, не пользовательские данные.
- Gateway не менялся; production сайт не трогался.

## 10. Честные уровни зрелости

| Область | Уровень | Почему |
|---|---|---|
| Инженерный код P0 | **ВЫСОКИЙ** | код + 1529 backend тестов + 262 gateway |
| Установленный артефакт | **ПРОВЕРЕН** | health, identity, preservation, release gate |
| Публикация | **ПРОВЕРЕНА** | pre-release, байты и подпись, отрицательный тест |
| Live-автономность на 1.2.11 | **НЕ ПРОВЕРЕНА** | платные сценарии не выполнены |
| Независимость A26 от Windows | **НЕ ДОКАЗАНА** | нет provider TTL и внешнего контроллера |
| Автообновление | **ВНЕШНЕ ЗАБЛОКИРОВАНО** | feed 204, downloads 403 |
| Модель | **РЕАЛЬНАЯ** | Qwen 27B, 31.9 tok/s в предыдущих прогонах; в этой сессии модель поднялась и ответила readiness 200 |

## 11. Исправленные дефекты

1. Повтор host-dependent инструментов при `host_offline` → парковка и остановка цикла.
2. Оценка контекста по `planning[2:]` → весь запрос, включая tool schema.
3. `force=True`, заблокированный локальной оценкой → безусловное сжатие.
4. Несжимающаяся сводка применялась → `COMPACTION_REFUSED`.
5. Непонятный отказ verification → структурированный диагноз.
6. Borrowed `task_id` в evidence → привязка к чату и старту прогона.
7. Наивный timestamp SQLite ронял драйвер → читается как UTC.
8. Переиспользование копии GGUF по размеру → manifest + дайджесты + полный sha256.
9. Тихий откат на mmap → `ALEX_LLM_FALLBACK` и `starting_llm_slow`.
10. `tasklist` для liveness → `OpenProcess`.
11. Watchdog по префиксу имени → точная identity Pod.
12. Публикация «заимствовалась» из прошлого релиза → привязка к версии.
13. Сравнение установки считало retention потерей → правила продукта.
14. Keeper выбирал не самый дешёвый GPU → глобальный минимум по всем placements.
15. `host.kill()` убивал launcher, а не worker → tree-kill + проверка + ожидание offline.
16. arXiv timeout без повтора → один повтор (`0f5a50b`).

## 12. Git

```
0f5a50b  Start of this session (remote identical)
c2a9694  Prove model-copy identity before reuse
28ef91f  Ask the kernel whether a process is alive
b682313  Set the 1.2.11 release version
d92c865  Record the signed 1.2.11 release candidate
ca4d3e3  Distinguish retention from data loss in install evidence
40202de  Report 1.2.11 state without borrowed history
9129476  Read naive task times and compare every GPU placement
e37bc98  Kill the host worker, not its launcher
4c7f6f1  Publish 1.2.11 as a pre-release and record the provider API
49eee24  Report the 1.2.11 session with measured results
7281ed7  Sync the state to the final head
```

Каждый этап: commit → push → `git ls-remote` = локальный HEAD. Force-push не использовался,
опубликованные теги не перемещались. Тег `v1.2.11` указывает на `b682313` — коммит, из которого
собран артефакт; последующие коммиты меняют только scripts/tests/artifacts и не входят в пакет.

## 13. Что осталось и почему

| Пункт | Причина |
|---|---|
| Live host-loss E2E | capacity закрылся; исправленный драйвер ещё не запускался |
| Live compaction 8 файлов | остаток баланса $0.40; нужен новый Pod и загрузка модели |
| A26 независимость от Windows | в RunPod REST нет TTL/terminate-after; нет внешнего контроллера |
| A31 updater feed | Gateway отдаёт 204/403; развёртывание feed не авторизовано |
| A02/A03/A08/A10/A11/A21/A25 | требуют реальную модель на GPU |
| A06/A23/A19/A28/A26 | частично доказаны, полный сценарий не закрыт |
| A12/A13/A14/A15/A16/A17/A20/A24 | ожидают live-прогона |

## 14. Команды воспроизведения

```text
# Backend
cd apps/backend
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check app tests alembic

# Gateway
cd apps/gateway
../../apps/backend/.venv/Scripts/python.exe -m pytest -q

# Deterministic lifecycle proofs
apps/backend/.venv/Scripts/python.exe scripts/acceptance-live-rc-final.py --self-test
apps/backend/.venv/Scripts/python.exe scripts/acceptance-post-release-1.1.0.py --self-test

# Release gate
apps/backend/.venv/Scripts/python.exe scripts/release-gate.py verify-artifact \
  --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.11_x64-setup.exe" \
  --version 1.2.11 \
  --expect-sha256 8d7514750adc553f43860406ad2f0420dbdee79d2c1794927b6808c09083afcc \
  --expect-commit b6823138a6e26bb0829a4296ccc81d814bc3ef7e

# Capacity (read-only, no Pod)
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/capacity_probe.py

# State
apps/backend/.venv/Scripts/python.exe scripts/agent_state.py --validate
```

## 15. Индекс доказательств

| Доказательство | Путь |
|---|---|
| Manifest 1.2.11 | `artifacts/acceptance-127/release-manifest-1.2.11.json` |
| Build record + release gate | `artifacts/acceptance-127/release-1.2.11/build.json`, `release-gate-1.2.11.txt` |
| Установка и сохранность | `artifacts/acceptance-127/install-1.2.11/` |
| Скриншот установленного продукта (обезличен) | `artifacts/acceptance-127/install-1.2.11/installed-1.2.11.png` |
| Live-прогон 1.2.11 | `artifacts/acceptance-127/live/live-run-1.2.11.json` |
| Keeper log и события сессии | `artifacts/acceptance-127/live/keeper.log`, `session-events.jsonl` |
| Watchdog | `artifacts/acceptance-127/live/watchdog-live.json` |
| Capacity probe | `artifacts/acceptance-127/live/capacity-probe.json` |
| Updater probe | `artifacts/acceptance-127/live/updater-probe-1.2.11.json` |
| RunPod API (A26) | `artifacts/acceptance-127/live/a26-provider-api.json` |
| Публикация | `artifacts/acceptance-127/live/publication-1.2.11.json` |
| Состояние проекта | `artifacts/agent-state.json` |
| Очередь | `artifacts/execution-queue.json`, `execution-journal.jsonl` |
| Gate-матрица | `artifacts/acceptance-127/live/gate-current.json` |

![Установленный Canalla LLM 1.2.11](../acceptance-127/install-1.2.11/installed-1.2.11.jpg)

## 16. Правило отчётности

Этот отчёт создан по правилу проекта: полный отчёт без запроса подтверждения, в Markdown и
self-contained HTML, на Desktop и в `artifacts/reports/`, только наблюдаемые данные. Ни один
`BLOCKED`, `NOT_TESTED` или `UNKNOWN` не повышен до `PASS`. Секреты, ключи, токены и пароли не
включены; скриншот обезличен (учётная запись закрыта).
