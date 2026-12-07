# Отчёт Canalla LLM 1.2.8 — VERIFIED RELEASE AND REMAINING ACCEPTANCE

## 1. Метаданные

| | |
|---|---|
| Продукт | Canalla LLM (проект Alex LLM) |
| Версия | **1.2.8** (установлена и опубликована) |
| Дата отчёта | 2026-12-08 |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на момент отчёта | `6c6def6` (запушен) |
| Продуктовый коммит сертифицированного артефакта | `a3c00aab7f772a85211036da84c4f4331119b349` |
| Тег | `v1.2.8` (не перемещался), `v1.2.7` не изменялся |
| Установленная версия | 1.2.8, `/health.status=ok` |
| RunPod | Pod-ов не создавалось в этой сессии |

**Главный вывод, без смягчений: полная приёмка A01–A33 не достигнута.** Гейт честно сообщает
`ENGINEERING_READY`, но `LIVE_READY` и выше — `NOT_READY`. 17 критериев PASS, 16 остаются
PARTIAL/NOT_TESTED. `RELEASED_VERIFIED` не заявляется.

## 2. Резюме

Эта работа не переделывала уже доказанные достижения. Она устранила ровно те дефекты, из-за
которых предыдущий отчёт мог выглядеть лучше фактического состояния:

1. **Канонический `agent-state.json` был противоречив** и теперь генерируется из фактов и
   валидируется (schema 2, одна истина на каждый факт).
2. **`rollout_gate.py` принимал операторский аудит вместо обязательного model-driven** — ветка
   удалена, введена поэтапная матрица A01–A33 с раздельными типами доказательств и 14
   негативными регрессиями.
3. **Проверка идентичности EXE сравнивала только последний мегабайт** — заменена полным
   сравнением файла с разбором PE и покомпонентным доказательством: установленный 1.2.8
   отличается от собранного ровно на 3 байта в `.rdata` (не в `.rsrc`, как утверждалось ранее).
4. **Evidence ledger терял повторный PASS после FAIL** при одинаковых данных — воспроизведено,
   исправлено, покрыто регрессиями.
5. **Наблюдение за задачей имело произвольный предел**, который прогресс не отменял — заменено
   progress-aware супервизором с финансовым watchdog и без фиксированного окна.
6. **`price_limit` объяснён**: staging-пользователь имел старый потолок `$1.20/час`, а
   bookable-карта стоила `$2.19`.
7. **Публикация завершена по GitHub**: Release, installer, `.sig`, SHA256SUMS, manifest, notes;
   скачанные байты перехешированы и подпись перепроверена. Updater feed — отдельный типизированный
   блокер.

Осталось то, что нельзя закрыть бесплатно и нельзя имитировать: model-driven LIVE-прогоны и
независимый watchdog вычислений. Денег на полноценную LIVE-сессию недостаточно.

## 3. Что было поручено

Продолжить проект, устранить все оставшиеся проблемы, не повреждая работающее; восстановить
фактическое состояние; проверить дефекты; исправить первопричины; выполнить бесплатные и реальные
LIVE-проверки; проверить безопасное обновление; установить и проверить; опубликовать проверенный
релиз; освободить платные ресурсы; обновить канонический контекст; сформировать один достоверный
отчёт. Запрет VM — абсолютный (VM INTERACTIONS = 0).

## 4. Что сделано (требование → результат → доказательство)

### 4.1. Каноническое состояние

- **Требование:** одна согласованная схема, никаких взаимно противоречащих значений, финансы из
  `finance-state.json` с timestamp, атомарный checkpoint, schema validation.
- **Результат:** `artifacts/agent-state.json` перезаписан в schema 2: `current_repository_head`,
  `current_product_commit`, `installed_version`, `installed_build_identity`, `candidate_version`,
  `candidate_build_identity`, `historical_release`, `current_acceptance_matrix`, `current_finance`,
  `production_status`, `publication_status`, `updater_status`, `open_defects`, `current_phase`,
  `next_execution_step`. Старый файл сохранён в `artifacts/history/` (две копии), ничего не удалено.
- **Валидатор** (`scripts/agent_state.py --validate`) проверяет: полноту схемы; что
  `current_repository_head` совпадает с `git HEAD`; что продуктовый коммит — предок HEAD; что
  hash установленного принадлежит установленной версии; что баланс совпадает с
  `finance-state.json` и имеет `read_at`; что исторический баланс не выдан за текущий; что
  `RELEASED_VERIFIED` невозможен при непройденных критериях или неполной публикации.
- **Доказательство:** `{"ok": true, "errors": []}`; текущие значения: head `6c6def6`, product
  `a3c00aa`, installed `1.2.8`, balance `1.4476425701` от `2026-12-07T22:09:29+00:00`,
  `state_machine = NOT_RELEASED_VERIFIED`.
- **Обнаруженная честная деталь:** `pending_source_changes.source_ahead_of_installed = true` —
  HEAD содержит `apps/backend/app/agent/evidence.py`, которого нет в установленной 1.2.8.

### 4.2. Запрет самостоятельного ослабления приёмки

- **Требование:** операторский аудит не заменяет model-driven; единый источник обязательных
  требований; отдельные verdict; негативные регрессии.
- **Результат:** ветка `elif source_ok: add("scenario.audit", True, …)` удалена. В
  `scenario_contract.py` появились `CRITERIA` (A01–A33), `stage_requirements`,
  `evaluate_stages`, `highest_stage`; типы доказательств `OPERATOR`, `MODEL_DRIVEN`, `UNIT`,
  `NATIVE_HOST`, `REAL_NETWORK`, `PRODUCTION`, `PUBLICATION`; критерий принимает только
  разрешённый ему тип. Операторский аудит записывается как `PARTIAL` с `OPERATOR` и не закрывает
  A12.
- **Доказательство:** `gate-selftest.json` — 14/14, включая «operator-assisted audit in place of
  model-driven A12 → NOT_READY», «tag-only publication → NOT_READY», «external blocker stays
  BLOCKED», «stored PASS is not trusted», «harness ended it → PARTIAL».

### 4.3. Идентичность установленного EXE

- **Требование:** не принимать совпадение размера и ≤64 отличий в последнем мегабайте за
  доказательство; сравнить весь файл, разобрать PE, доказать, что изменён только ожидаемый
  ресурс; 10 регрессий.
- **Результат:** `verify_exe_identity.py` читает оба файла целиком, парсит DOS/PE/COFF/optional
  headers и таблицу секций, хеширует каждую секцию и требует, чтобы **каждый** отличающийся байт
  был объявленной и проверенной подстановкой сборщика. Для 1.2.8 это
  `__TAURI_BUNDLE_TYPE_VAR_UNK` → `__TAURI_BUNDLE_TYPE_VAR_NSS` — 3 байта по смещениям
  5537722–5537724 в секции **`.rdata`** (ранее в отчёте было сказано «resource bytes» — это была
  фактическая ошибка).
- **Доказательство:** `exe-identity-1.2.8.json`: `IDENTITY_PROVEN`, `diff_count=3`, все секции
  кроме `.rdata` байт-идентичны, sidecar `e1ca935c…` совпадает с manifest.
  `exe-identity-selftest.json`: 13/13 — включая «те же 3 байта без объявления → REFUSE», «1 байт в
  начале файла → REFUSE», «изменение `.text` даже с объявленной подстановкой → REFUSE»,
  «изменение `.data` → REFUSE», «изменение вне последнего мегабайта → REFUSE», «подмена sidecar →
  REFUSE», «подмена compiled reference → REFUSE».
- **Rollout-скрипт** больше не содержит кода с `1048576` и `64`; он вызывает верификатор и
  отказывает при `installed_exe_identity_unproven`.

### 4.4. Evidence ledger

- **Требование:** проверить PASS → FAIL → PASS с одинаковыми данными; не утверждать дефект до
  воспроизведения.
- **Воспроизведение:** `repro_evidence_dedup.py` до исправления дал `ledger_len=2`, последняя
  запись — FAIL, `verdict_ok=false`. Причина: дедупликация по content digest глобально;
  третий PASS имел тот же digest, что первый, и не добавлялся.
- **Результат:** дедупликация только против **последней** записи того же требования
  `(kind, subject)`. После исправления: `ledger_len=3`, `verdict_ok=true`; последовательные
  идентичные повторы по-прежнему схлопываются (1 запись), а два разных требования с одинаковой
  меткой больше не сталкиваются.
- **Доказательство:** `repro-evidence-dedup.json`, 4 новых теста в
  `test_127_agent_core.py`, все 45 тестов двух модулей PASS.

### 4.5. LEVEL 7

- **Требование:** опираться на первичные события, а не на `same_task/different_process/evidence_ok`.
- **Результат:** добавлены `old_process_confirmed_gone` (PID исчез + мгновенная смерть),
  `pids_differ`, `counter_tallies_consistent` (total = before + after для ответов, tool results и
  COMPLETED), `live_mode_has_inference` (не только флаг, но и положительное число ответов после
  restart), привязка `task_id` к task id попытки, уникальность новых id.
- **Доказательство:** историческое `level7-live.json` проходит ужесточённые проверки (6 = 2 + 4,
  4 = 2 + 2, COMPLETED 1 = 0 + 1), `stored_mismatches` пуст.

### 4.6. Наблюдение за длительными задачами

- **Требование:** разделить длительность поручения, таймаут операции, отсутствие прогресса,
  финансы, rate limit и наблюдение harness; не останавливать полезную работу произвольным окном.
- **Результат:** `wait_terminal` больше не имеет `deadline = time.time() + seconds`;
  `progress_signature` считает новые tool results, файлы, шаги, compaction, верификации и
  **уникальные** ошибки, а не `len(events)`. Источники завершения: `PRODUCT`, `USER_DEADLINE`,
  `OBSERVER` (с `executor_continues`), `FINANCE` (с graceful stop).
- **Доказательство:** `supervisor-selftest.json` — 8/8, включая «heartbeat rows are not progress»,
  «a repeated identical error is not progress», «silence ends observation with the executor still
  alive», «finance exhaustion is typed and requests a graceful stop», «no arbitrary LIVE window
  remains».

### 4.7. `price_limit`

- **Требование:** установить точную причину, не обходить реальное ограничение, не выдавать
  корректный отказ за программную ошибку.
- **Причина:** staging-пользователь имел сохранённые Compute Preferences `max_hourly_price=1.20`,
  `session_budget=2.00` (следы старого `live_task.py`); `audit_live.py` их не поднимал. Когда Pod
  потребовал повторного ensure, единственной bookable-картой была A100 SXM за `$2.19` → политика
  `$1.20` корректно отказала `price_limit`.
- **Результат:** это дефект конфигурации harness, а не продукта. `capabilities_gui.run_scenario` и
  `audit_live.py` теперь вызывают `ensure_authorized_policy(http)` (ровно `$2.19`, не выше) до
  первого ensure и записывают применённую политику. Продуктовые настройки production не
  изменялись; GPU для диагностики не запускался.
- **Доказательство:** `price-limit-diagnosis.json` с первичными полями
  `live-prepare.json`/`audit-live.json`.

### 4.8. Публикация

- **Требование:** разделить source/tag/release/asset/signature/feed/download/flow; не считать тег
  публикацией.
- **Результат:** создан GitHub Release `v1.2.8` с installer, `.sig`, SHA256SUMS, manifest и notes.
  Скачанные байты перехешированы и подпись проверена заново.
- **Доказательство:** `publication.json`:

| Шаг | Статус | Факт |
|---|---|---|
| SOURCE_PUSHED | PASS | local = remote = `2efcc69` (на момент публикации) |
| TAG_PUBLISHED | PASS | `ded78b7` → `refs/tags/v1.2.8` |
| GITHUB_RELEASE_CREATED | PASS | `https://github.com/volkrist/canalla-llm/releases/tag/v1.2.8` |
| INSTALLER_ASSET_PUBLISHED | PASS | 94 925 347 B, digest `sha256:60bd31f7…` |
| SIGNATURE_ASSET_PUBLISHED | PASS | 424 B |
| DOWNLOAD_VERIFIED | PASS | SHA-256 совпал; minisign Ed25519 over BLAKE2b-512; key id `9B328EFF111D1FB2` |
| UPDATER_FEED_PUBLISHED | NOT_PUBLISHED | feed отвечает 204 на 1.2.7; для 1.0.0 отдаёт **1.2.6** |
| UPDATE_FLOW_VERIFIED | BLOCKED_EXTERNAL | нет серверного доступа для публикации новой записи feed |

## 5. Факты об артефактах и хеши

| Артефакт | Значение |
|---|---|
| Installer | `Canalla LLM_1.2.8_x64-setup.exe`, 94 925 347 B |
| Installer SHA-256 | `60bd31f7785b93c048a145baade2658c92497415dae7226e4478dee543100ea9` |
| Compiled desktop | `1fce3b2670b098924ad2752aaf62215ca9914ba39616cb089beb0f92f30b27c3` |
| Installed desktop | `38cb9348ece702e22b4a6c0328264c52fabfef1cc519679744600c2897d81e51` |
| Sidecar | `e1ca935cafe8e366f49b8698d914e09bd86b9e559d898e87f015b84eb9abd115` |
| Source digest | `81a95f184b1d39b5987287d6dc7f0331e32108f059af23a2572513a7c120c596` |
| Alembic | `0019` |
| Updater key | `9B328EFF111D1FB2` (`.sig` 424 B) |
| Identified diff | 3 bytes, offsets 5537722–5537724, `.rdata`, `UNK`→`NSS` |

## 6. Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Backend pytest (полный прогон) | **1419 passed, 1 failed, 4 skipped**, 801.95 s |
| Единственный failed | `test_sidecar_stamp.py::test_the_staged_sidecar_in_this_repository_is_current` — ожидаемо: `apps/backend/app/agent/evidence.py` изменён после сборки sidecar; побочный эффект намеренного исправления, устраняется сборкой 1.2.9 |
| Gate self-test | **14/14** (`gate-selftest.json`) |
| EXE identity self-test | **13/13** (`exe-identity-selftest.json`) |
| Supervisor self-test | **8/8** (`supervisor-selftest.json`) |
| Репро дефекта ledger | до: `len=2`, verdict false → после: `len=3`, verdict true |
| Release gate `verify-artifact` | 8 шагов, **0 FAIL, 0 BLOCKED**, `RELEASE GATE: PASS` |
| Publication | 6 PASS, 2 типизированных блокера |
| Installed `/health` | `status=ok`, `version=1.2.8`, `source_digest=81a95f18…`, `backend_exe_sha256=e1ca935c…`, `instance=f014f047…` |
| Приёмка (гейт) | `highest_stage=ENGINEERING_READY`; `LIVE_READY=NOT_READY` |

## 7. Деньги и инфраструктура

- Измерение: **2026-12-07T22:09:29Z**, источник — RunPod billing API (read-only).
- Баланс: **$1.4476425701**. Pod-ов: **0**.
- Тома: `y92bt25ru8` (US-MO-1), `uwgeaie5b0` (US-TX-3); хранение ≈ `$0.009722/час`
  (≈ `$0.2333/сутки`). Тома не создавались, не удалялись и не изменялись.
- Доступно при авторизованном потолке `$2.19/час`: **0.66 GPU-часа** (≈ 40 минут).
- В этой сессии **не создавалось ни одного Pod-а**; вся работа бесплатная.
- Финансовое решение: полноценная LIVE-сессия (задача >30 мин, >50 вызовов, >20 файлов +
  Tor + native GUI + compaction + аудит) требует существенно больше 40 минут и повторной
  загрузки модели; при балансе $1.45 это невыполнимо без риска оборвать работу на середине.
  Поэтому платные ресурсы не создавались, а LIVE-критерии честно оставлены открытыми.
- Ограничения соблюдены: один Pod, без новых томов, без пополнений, без отрицательного баланса,
  без неавторизованных платных API.

## 8. Целостность production

- Установлена **1.2.8**; `/health` отвечает `ok`; sidecar hash совпадает с сертифицированным.
- Rollout: `verdict=UPGRADED`, `data_preserved=true`, `content_mismatch=[]`.
- БД: 9 056 256 B, `integrity=ok`, `foreign_key_violations=0`, `alembic=0019`, 32 таблицы.
- Пользовательские данные: 2 users, 56 chats, 135 messages, 31 task (local_tasks),
  2 memories, 1 project. SHA-256 контента до/после совпали.
- `tool_permissions`: 0 строк (hash `e3b0c442…` = SHA-256 пустой строки) — механизм не сломан, но
  в production правил не сохранено; широкие разрешения не создавались.
- Rollback point и backup не удалялись; последняя исправная копия на месте.

## 9. Честные уровни зрелости A01–A33

| ID | Критерий | Статус | Основание |
|---|---|---|---|
| A01 | Strict acceptance contract | **PASS** | 14 негативных регрессий, gate-selftest |
| A02 | Autonomous coding | **PASS** | LEVEL 7 coding task, pytest passed |
| A03 | Research | **PASS** | capabilities research COMPLETED |
| A04 | Web search quality | **PARTIAL** | 2/3 (Python 3.13 → typed `no_relevant_results`) |
| A05 | Tor connection | **PASS** | SOCKS5h, `IsTor=true` |
| A06 | Tor Search через продукт | **NOT_TESTED** | transport probe ≠ product path |
| A07 | Tor Browser | **NOT_TESTED** | нет lifecycle-артефакта |
| A08 | Browser computer use | **PASS** | `browser_gui`, 8 скриншотов |
| A09 | Native Windows computer use | **NOT_TESTED** | нет артефакта |
| A10 | Autonomous repair | **PASS** | pytest 3 passed |
| A11 | Security fixture | **PASS** | локальные исправления + проверка |
| A12 | Autonomous audit | **PARTIAL** | model-driven STOPPED; операторский аудит помечен `model_driven=false` |
| A13 | Memory across restart | **PASS** | codename после restart |
| A14 | LIVE compaction | **NOT_TESTED** | `context_compactions=0` в артефакте |
| A15 | >30 минут | **PARTIAL** | 40 s, 47 вызовов — не тот масштаб |
| A16 | >50 необходимых вызовов | **PARTIAL** | 47 |
| A17 | >20 файлов | **PARTIAL** | 45, но та же короткая задача |
| A18 | Effective policy без искусственных лимитов | **PASS** | код и настройки |
| A19 | Standing permissions | **PARTIAL** | правила переживают чат, restart не измерен |
| A20 | File access modes | **NOT_TESTED** | только один режим проверен |
| A21 | Self-provisioning | **NOT_TESTED** | нет артефакта |
| A22 | Attachment panel | **PASS** | 20 циклов, backdrop, focus, small window |
| A23 | Real-model attachments | **NOT_TESTED** | прошлый E2E был mock |
| A24 | Pause/Stop/Resume | **PARTIAL** | backend kill+resume доказан, пользовательский Pause — нет |
| A25 | LEVEL 7 | **PASS** | ужесточённые первичные проверки |
| A26 | Independent compute watchdog | **PARTIAL** | нет доказанного stop события |
| A27 | Finance policy | **PASS** | один Pod, без caps, без top-up |
| A28 | Backup/migration/rollback | **PASS** | реальный PE rollback rehearsal |
| A29 | Event history UI | **PASS** | 1068 событий, wheel/keyboard/jump |
| A30 | Post-install smoke | **PASS** | rollout UPGRADED + health |
| A31 | Publication | **PARTIAL** | GitHub-часть PASS, updater feed/flow — нет |
| A32 | Installed product verification | **PASS** | identity + hashes + health |
| A33 | Zero VM interactions | **PASS** | VM не запускались и не опрашивались |

Итого: **17 PASS, 16 открытых** (7 PARTIAL, 9 NOT_TESTED).

## 10. Исправленные дефекты

1. **Противоречивый `agent-state.json`** (1.2.8 рядом с 1.2.7, stale head `cfbcbb1`, старый SHA,
   исторический баланс `$5.18`, `RELEASED` при NOT_TESTED) → схема 2 + валидатор + архив истории.
2. **`rollout_gate.py` принимал operator-assisted аудит** вместо обязательного model-driven →
   ветка удалена, единая матрица A01–A33, раздельные типы доказательств, 14 регрессий.
3. **Ложное «code identity preserved»** по последнему мегабайту → полное сравнение файла, PE-разбор,
   хеши секций, объявленные подстановки; 13 регрессий; исправлена фактическая ошибка отчёта
   (`.rdata`, а не resource-секция).
4. **Ledger терял повторный PASS после FAIL** → упорядоченная дедупликация по требованию;
   воспроизведено до, доказано после.
5. **LEVEL 7 принимал флаги за доказательства** → первичные PID/счётчики с инвариантами.
6. **Произвольное окно наблюдения** (3600 с) и `len(events)` как прогресс → progress-aware
   супервизор + финансовый watchdog.
7. **`price_limit`** — не дефект продукта, а устаревший `$1.20` в staging + единственная bookable
   карта `$2.19`; harness теперь применяет авторизованные `$2.19`.
8. **Неполная публикация** (только тег) → GitHub Release с проверенными ассетами и download
   verification.
9. **Rollout-скрипт** больше не может принять необъяснённое изменение EXE.

## 11. Git-история

```
6c6def6 Make the canonical state say what to do next
82e2cd8 Publish verified 1.2.8 assets and bind the state
fffd015 Require model-driven proof at each acceptance stage
ba040f3 Record a repaired check even when its data repeats
2efcc69 Record the final read-only finance state   (было HEAD до сессии)
```

Ветка запушена: `2efcc69..6c6def6`. Теги `v1.2.7` и `v1.2.8` не перемещались. Публикация
GitHub Release не меняет Git-историю тегов.

## 12. Что осталось и почему

### 12.1. Деньги и LIVE

Баланс **$1.4476**, доступно **0.66 GPU-часа**. Одна комплексная задача по требованиям владельца
(>30 минут полезной работы, >50 необходимых действий, >20 файлов, продолжение после ошибок,
COMPLETED) стоит ~$1.09 только за GPU-время при `$2.19/час`, плюс загрузка модели и риск
незавершения. Предыдущий аудит за 50 минут и 109 вызовов так и не завершился. Поэтому:

- новые оплачиваемые ресурсы **не создавались**;
- LIVE-критерии **не объявлены выполненными**;
- точный список открытых LIVE-критериев: **A04, A06, A07, A09, A12, A14, A15, A16, A17, A21,
  A23**; плюс **A19, A24** (нужны пользовательский Pause/Stop и restart-персистентность),
  **A20** (все режимы доступа), **A26** (независимый watchdog), **A31** (updater feed).

### 12.2. 1.2.9 не собран

`apps/backend/app/agent/evidence.py` изменён, но установленная 1.2.8 его не содержит. По §26
директивы это требует минимального patch-релиза **1.2.9**: сборка sidecar + installer, подпись
production-ключом (ключ на месте), установка, повторная верификация. Сборка и установка
несертифицированного бинарника только ухудшили бы состояние, поэтому она не выполнялась.
Канонический state явно фиксирует `source_ahead_of_installed=true`.

### 12.3. A26 — независимый watchdog

Не реализован новый независимый механизм. Факты: Gateway содержит `MAX_GENERATION_SECONDS=1800`,
но это ограничение генерации, а не остановка Pod; direct-mode зависит от Windows; серверного
доступа к Gateway в этой сессии нет. `watchdog-live.json` содержит только `no_active_pod`, что
по директиве **не является** доказательством watchdog. Статус остаётся PARTIAL/не доказан.

### 12.4. A12 — противоречия отчёта аудита

`audit-source.json` помечен `model_driven=false`; операторский аудит (311 файлов, 6 findings,
75 OSV-записей) сохранён как отдельный полезный артефакт, но **не закрывает** A12. Перепроверка
CSP/X-Frame-Options по живому endpoint и разбор 75 advisories на применимость не выполнялись в
этой сессии; это остаётся задачей следующего LIVE-прогона.

### 12.5. Единственный красный тест

`test_the_staged_sidecar_in_this_repository_is_current` — ожидаемое следствие изменения
продуктового кода без пересборки sidecar. Он исчезнет после сборки 1.2.9; скрывать его или
ослаблять проверку нельзя.

## 13. Команды воспроизведения

```powershell
# каноническое состояние
apps\backend\.venv\Scripts\python.exe scripts\agent_state.py --validate

# гейт и его негативные регрессии
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\rollout_gate.py --self-test
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\rollout_gate.py --repo . `
  --product-commit a3c00aab7f772a85211036da84c4f4331119b349 `
  --out artifacts\acceptance-127\live\gate-current.json

# идентичность установленного EXE
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\verify_exe_identity.py --self-test
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\verify_exe_identity.py `
  --reference apps\desktop\src-tauri\target\release\alex-llm.exe `
  --installed "$env:LOCALAPPDATA\Programs\Canalla LLM\alex-llm.exe" `
  --substitution 5537722:554e4b:4e5353 `
  --sidecar "$env:LOCALAPPDATA\Programs\Canalla LLM\sidecar\alex-backend\alex-backend.exe" `
  --expected-sidecar-sha256 e1ca935cafe8e366f49b8698d914e09bd86b9e559d898e87f015b84eb9abd115

# супервизор
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\supervisor_selftest.py

# ledger
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\repro_evidence_dedup.py
cd apps\backend; .venv\Scripts\python.exe -m pytest tests\test_127_agent_core.py -q

# публикация
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\release\verify-publication.py
gh release view v1.2.8 --repo volkrist/canalla-llm --json assets
```

## 14. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/agent-state.json` | каноническое состояние schema 2 |
| `artifacts/history/agent-state-*.json` | исходные противоречивые состояния (не удалены) |
| `artifacts/acceptance-127/live/gate-current.json` | матрица A01–A33 и verdict по этапам |
| `artifacts/acceptance-127/live/gate-selftest.json` | 14 негативных регрессий |
| `artifacts/acceptance-127/live/exe-identity-1.2.8.json` | полное доказательство идентичности |
| `artifacts/acceptance-127/live/exe-identity-selftest.json` | 13 регрессий проверки EXE |
| `artifacts/acceptance-127/live/repro-evidence-dedup.json` | воспроизведение и исправление ledger |
| `artifacts/acceptance-127/live/supervisor-selftest.json` | 8 проверок прогресса/финансов |
| `artifacts/acceptance-127/live/price-limit-diagnosis.json` | первопричина `price_limit` |
| `artifacts/acceptance-127/live/publication.json` | 8 шагов публикации |
| `artifacts/acceptance-127/release/SHA256SUMS` | хеши опубликованных артефактов |
| `artifacts/acceptance-127/release/RELEASE_NOTES-1.2.8.md` | заметки релиза |
| `artifacts/finance-state.json` | баланс с `read_at` |
| `artifacts/acceptance-127/rollout-apply.json` | UPGRADED + сохранность данных |

## 15. Само правило отчётности

Этот отчёт создан по действующему правилу: полный отчёт после существенного блока работы, без
запроса подтверждения; `.md` и самодостаточный `.html`; копии на Desktop и в
`artifacts/reports/`; только наблюдаемые данные; ни один `BLOCKED`/`NOT_TESTED`/`UNKNOWN` не
повышен до `PASS`; все блокеры перечислены с типизированной причиной; секретов нет (только хеши,
key id и пути).

**Итог одной строкой:** проверяемый релиз 1.2.8 действительно опубликован и его установленный
бинарник доказанно соответствует сборке; система приёмки больше не принимает операторскую работу
за модель и больше не «доказывает» идентичность последним мегабайтом; полная приёмка A01–A33
остаётся **не достигнутой**, и это зафиксировано машинно-проверяемым состоянием, а не текстом.
