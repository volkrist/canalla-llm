# Canalla LLM 1.2.12 — автономное выполнение и продуктовая приёмка

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM (внутренний id `alex-llm`) |
| Версия | **1.2.12** (release candidate; не опубликована) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на момент отчёта | `96a4c43` |
| Установленная сборка | 1.2.12, source digest `8ee102b48c3794f557178753a33b4b2bde335c03e15cecdb261393e7f335c0af`, sidecar `0b1cacc3…` |
| Кандидат в этом отчёте | commit `96a4c43fae0ddb86d7dc4996af5cfbdee2d64a18`, source digest `9e5dcf21d127b2cddbfbee22d53a8e27a0dcbe15033963811eff1d31d7f4f0b5`, installer `70db041e…`, sidecar `1c2114e5…` |
| Модель | `orcarouter-qwen38-27b-q5km`, llama.cpp, окно 32768 |
| Дата | 2026-12-10 |

## 2. Краткое резюме

Главная продуктовая цель достигнута и проверена независимо: **реальная модель на реальном Pod
выполнила многофайловое поручение с 26 входными файлами и создала правильные `index.md` и
`totals.json`**, а затем выполнила **другое, заранее неизвестное многоэтапное поручение** (CSV,
арифметика по файлам и регионам) — тоже с независимой проверкой. Короткая LIVE-регрессия
проектной памяти с двумя проектами прошла.

Одновременно закрыты архитектурные причины прежних провалов: рабочий набор переживает compaction,
застой обнаруживается и превращается в консолидированное сообщение, обязательства проверяются по
содержимому (не только по существованию), правила спецификации не теряются, JSON-карта обязана
покрывать все входные файлы и содержать верные числа, кеш чтения проверяется по digest, а память
изолирована по проекту.

Финансовая защита доведена: **allocation intent регистрируется до provider create**, развёрнутый
контроллер отказал аренде без intent (422), закрыл просроченный intent как `abandoned`, а в реальном
окне intent был зарегистрирован в 12:42:00, Pod создан в 12:42:02, аренда подтверждена в 12:42:03.
После остановки — 0 Pods, аренда `terminated`/`ABSENT 404`, оба Network Volume целы.

Не всё закрыто: **A25 (LEVEL 7) остаётся PARTIAL** — механика restart/resume доказана, но реальная
модель не довела исправленный результат до конца в рамках бюджета; **A31 заблокирован** отсутствующим
паролем production-ключа обновлений; A15/A16 не закрыты искусственной нагрузкой.

## 3. Что было поручено

Единая директива требовала: устранить архитектурные причины, по которым Canalla выполняет короткие
задачи, но не завершает сложные; закрыть финансовые дефекты аренды, изоляцию памяти, проверку
результата, управление состоянием, восстановление, установку и обновление; провести одну экономически
обоснованную LIVE-приёмку; не заменять продуктовую работу отчётами и правкой матрицы; ни одного
действия в VM.

## 4. Что сделано

### 4.1. Многоэтапное выполнение (главный приоритет)

| Требование | Результат | Доказательство |
|---|---|---|
| Не терять рабочий набор при compaction | Рабочий набор хранится в `facts` (путь, sha256, excerpt), 64 входа, сообщение до 12k символов | `apps/backend/app/tools/local/task.py`, `obligations.py`, `tests/test_127_working_set.py` |
| Обнаруживать застой (повторные чтения) | Два хода без нового входа → одно консолидированное сообщение `STALL_INTERVENTION` с данными модели | `apps/backend/app/tools/orchestrator.py` |
| Завершать 26-файловую задачу | **LIVE PASS**: 21 вызов, 406.9 с; index — все 20 строк, totals — все 4 ключа и значения | `live-multistep-1.2.12e.json` |
| Обобщение на новую задачу | **LIVE PASS**: 12 CSV, суммы по файлам/регионам, 20 вызовов, 181.3 с | `generalise-1.2.12e.json` |
| Не объявлять успех без содержания | `unmet()` проверяет pre-existing, пересказ инструкции, ключи JSON, покрытие файлов, пересчёт строк | `tests/test_127_obligations_adversarial.py` |

### 4.2. Финансовая защита (A26)

| Требование | Результат | Доказательство |
|---|---|---|
| Intent до provider create | Клиент отказывается создавать Pod без подтверждённого intent | `lease_remote.intent`, `controller._start_compute_locked`, `tests/test_127_allocation_intent.py` |
| Reconciliation потерянного create | Просроченный intent ищется по имени Pod; найденный — немедленно останавливается, ненайденный — `abandoned` | `scripts/canalla-lease-watchdog.py`, self-test |
| Принадлежность аренды | `session_id` обязателен (422), intent обязателен (422), имя Pod проверяется у провайдера (409), закрытая аренда не переоткрывается | `test_127_lease_controller.py` |
| Keeper lifecycle | 404/410 завершает heartbeat; `finish_stopped` и отсутствие сессии останавливают keeper | `app/compute/lease.py`, тесты |
| Серверный финансовый предел | Бюджет сессии и предсозданный снимок баланса с terminate-grace | watchdog self-test |
| Развёртывание | Файл на Gateway идентичен репозиторию (`efb08db1…`), self-test на сервере PASS, `/lease/ready` 200 | `a26-deployment.json` |
| Бесплатный контроль развёрнутого API | Аренда без intent → 422; intent закрыт `abandoned` через 73.8 с; 0 аренд | `a26-controller-free.json` |
| Реальное окно | intent 12:42:00 → Pod 12:42:02 → lease 12:42:03; после окна 0 Pods | `live-window-1.2.12e.json` |

### 4.3. Память

| Требование | Результат | Доказательство |
|---|---|---|
| Изоляция по проекту (запись, forget, dedupe, retrieval) | Одинаковая тема в двух проектах — две активные записи; обновление одного не трогает другое | `tests/test_127_memory_scope.py` |
| `ChatCreate` не теряет `project_id` | Найденный дефект: API принимал `project_id` и молча отбрасывал; исправлено, чужой проект → 404 | `apps/backend/app/chats.py`, `test_chat_management.py` |
| LIVE-регрессия | SIGMA-201 и SIGMA-202 активны в разных проектах; новый чат проекта A вспомнил SIGMA-201 и не назвал SIGMA-202 | `memory-two-projects-1.2.12.json` |

### 4.4. Проверка результата и кеш

| Требование | Результат | Доказательство |
|---|---|---|
| Pre-existing файл не является результатом | Без содержательного правила требуется изменение digest | `test_127_obligations_adversarial.py` |
| Пересказ инструкции не является документом | `restates_request` | там же |
| JSON: ключи, покрытие, числа | `json_keys`, `json_coverage`, `json_values` (пересчёт строк) | `obligations.py` |
| Правила спецификации не теряются | Слияние detail при совпадении цели с промптом | там же, `test_spec_rules_merge…` |
| Кеш чтения не отдаёт устаревшее | Повторное чтение разрешено, если digest на диске изменился; проверка «verify» не блокируется | `tests/test_127_read_cache.py` |

### 4.5. Native / packaged

| Требование | Результат | Доказательство |
|---|---|---|
| A28 настоящий rollback между версиями | Извлечены реальные payload 1.2.11 и 1.2.12; 1.2.11 → состояние → backup → 1.2.12 → мутация → restore бинарником 1.2.11 → 1.2.11 снова → повторный upgrade. Все проверки PASS | `a28-cross-version-rollback.json` |
| A19 packaged permissions | Правило видно, переживает restart, отзывается через API и остаётся отозванным после второго restart | `a19-permission-restart.json` |
| A27 данные по содержанию | 1.2.11-backup: 2 users, 1 project, 56 chats, 135 messages, 2 memories, 1 preferences — все строки совпадают по стабильным полям; `integrity_check=ok`, FK=0 | `a27-data-integrity.json` |
| A24 полный журнал Pause/Resume | 3 PAUSED, 2 RESUMED, 0 инструментов внутри паузы, VERIFY_PASSED того же task_id, COMPLETED, тесты 8 passed | `pause-resume-journal-1.2.12.json` |
| A21 QR | PNG декодирован независимым zxing-cpp: `CANALLA-A21-7D42`; sha256 `7b2ff203…` | `qr-a21-decode-1.2.12.json` |

### 4.6. Приёмка и состояние

`scripts/acceptance-matrix.py` больше не превращает `VERIFIED` в PASS по факту наличия файла:
проверяются тип доказательства, отсутствие FAILED/STOPPED/false, соответствие сборки, а
ENGINEERING_READY требует зелёного полного suite. `agent-state.json`, `gate-current.json`,
`execution-queue.json`, манифест и `finance-state.json` синхронизированы из одного набора фактов.

## 5. Факты об артефактах и хэши

| Артефакт | Размер | SHA-256 |
|---|---:|---|
| `Canalla LLM_1.2.12_x64-setup.exe` (кандидат) | 95 643 483 | `70db041eb453444f1a42e548987b716038bebb86206077a02db289e82552c4c1` |
| `alex-llm.exe` (кандидат) | 6 075 392 | `fc0444bef4c7172b5436d06feb7d778c82b8c2990392e71b9379926ba1b94ab2` |
| `alex-backend.exe` (staged) | 24 268 719 | `1c2114e5a6fa5d36ba9ae487684ee7e112ab458981ede9e4f0f0a698939e1e7a` |
| Установленный sidecar 1.2.12 | — | `0b1cacc3afd8c9511bcb57e65e8828068cf4893993f3bb3f72ea1edbe4f3f6d5` |
| Развёрнутый lease-watchdog | — | `efb08db174c141b8aa74a7f155718c76a5c163dabb51f980fc95dc4aacfe6beb` |
| QR `qr-a21.png` | 458 | `7b2ff203ee2e2ca14d6b73fc649f04e92b049602d9dc93e351477f294a3925b7` |

Подпись кандидата: minisign, **ключ `B79FF90B52D00F24` (тестовый)**; `release-gate.py verify-artifact`
дал 6 PASS / 2 FAIL (key identity и проверка подписи), поэтому вердикт — **FAIL**, а не PASS.
Production-ключ `9B328EFF111D1FB2` защищён паролем, которого нет в этой сессии, поэтому кандидат
**не опубликован** и не выдан клиентам. Authenticode по-прежнему waived by owner.

## 6. Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Полный backend suite (после исправлений) | **1731 passed, 4 skipped, 0 failed; 853.88 s (14:13)** |
| `tests/test_sidecar_stamp.py` против пересобранного sidecar | 11 passed |
| `ruff check app tests` | All checks passed |
| Lease controller self-test (локально и на Gateway) | PASS: typed-read, fail-closed, ttl=clamped, terminate=verified, blind=kept, risk=flagged, intent=precreate, reconcile=by-name, closed=terminal |
| Новые тесты многоэтапности и обязательств | 49 passed (deliverables, obligations, adversarial, working-set) |
| Allocation intent | 5 passed |
| Lease controller | 49 passed |
| Memory scope | 27 passed (scope + capture) |
| Read cache | 11 passed |
| A28 cross-version | 12/12 checks PASS |
| A19 packaged permissions | 6/6 checks PASS |
| A27 data integrity | 8/8 tables preserved, integrity ok, FK 0 |
| 26-file verifier | index 20/20, totals match, inbox/legacy unchanged |
| Generalisation verifier | summary 12/12, report match, inputs unchanged |

Приёмка: **23 PASS / 8 PARTIAL / 2 BLOCKED** (33 критерия, `agent_state.py --validate` без
ошибок). Высшая достигнутая стадия: **NATIVE_READY**.

Кандидат пересобран уже после последних двух исправлений обязательств; `test_sidecar_stamp.py`
подтвердил, что stamp соответствует HEAD, а полный suite прошёл без падений. Поэтому прежний
единственный FAIL (`test_sidecar_stamp.py` на старом sidecar) больше не воспроизводится.

## 7. Деньги и инфраструктура

| Показатель | Значение |
|---|---|
| Баланс до окна (12:42 UTC) | `$4.5042725897` |
| Баланс после окна (14:50 UTC) | `$2.1832296674` |
| Изменение баланса | `$2.3210429223` |
| Pod | `fl29rpce19bt9f`, NVIDIA L40S, **$1.09/ч**, US-MO-1, volume `y92bt25ru8` |
| Время Pod | 12:42:02 → 14:49:18 UTC = **7636 с (2.1211 ч)** |
| Расчёт GPU по ставке | `$2.3121` |
| Расчёт storage | `$0.0265` |
| Ledger провайдера (после stop) | `$1.2787362207` — отстаёт, не равен дельте |
| Диагностическая потеря | ~`$0.82`: первый запуск 26-файловой задачи без host ждал 45 минут в WAITING_DEVICE |
| После окна | **0 Pods**, аренда `terminated`, провайдер `ABSENT 404`, оба тома целы |
| Контрольный read-only запрос (15:57:21 UTC) | баланс `$2.1369887174`, **0 Pods**, оба тома `uwgeaie5b0` / `y92bt25ru8` на месте |
| Остаточное хранение | `$0.025/ч` за два тома; при простое баланса хватает на **170.96 ч** |
| Host / backend / keeper | остановлены; процессов не осталось |

Подпись кандидата не оплачивалась; никаких дополнительных серверов не создавалось; volume не
удалялся и не пересоздавался. Разница между балансом 14:50 и 15:57 (`$0.04624`) объясняется
остаточным хранением двух томов (`$0.025/ч`) и запаздывающими записями ledger после остановки;
нового Pod не было — провайдер вернул пустой список.

## 8. Целостность production

* Установленная 1.2.12 не заменялась: PRE_ROLLOUT_READY не достигнут, поэтому новая сборка не
  устанавливалась поверх пользовательских данных.
* Данные установленного продукта: `integrity_check=ok`, `foreign_key_check=0`, 56 чатов и 135
  сообщений совпадают с backup 1.2.11 по содержанию.
* Кандидат собран, но не установлен и не опубликован.
* Gateway: `/health` 200, база ok; развёрнутый lease controller обновлён и проверен.

## 9. Честные уровни зрелости

| Уровень | Состояние |
|---|---|
| ENGINEERING_READY | PASS (полный suite + unit/simulator строки) |
| NATIVE_READY | PASS (A19, A20, A22, A27, A28, A29) |
| LIVE_READY | **НЕ достигнут**: A03, A06, A08, A12, A15, A16, A23, A25 |
| PRE_ROLLOUT_READY | **НЕ достигнут** |
| PRODUCTION_VERIFIED | **НЕ достигнут** (новый кандидат не установлен) |
| PUBLICATION_VERIFIED | **НЕ достигнут** (ключ обновлений) |

## 10. Исправленные дефекты

1. Задача читала 26 файлов и не производила результат → рабочий набор + `STALL_INTERVENTION`.
2. `PROMISE_PENDING` не срабатывал, потому что модель всегда предлагала вызов → застой по двум ходам.
3. Правила спецификации отбрасывались, если промпт уже назвал файл → слияние detail.
4. JSON-карта не обязана была покрывать все файлы и не пересчитывала строки → `json_coverage` / `json_values`.
5. Пустой JSON, pre-existing файл, пересказ инструкции проходили проверку → семантические проверки.
6. Кеш чтения мог отдать устаревшее содержимое → проверка digest.
7. Память не изолировалась по проекту при supersede/forget/dedupe/retrieval → scope по `project_id`.
8. `POST /chats` молча терял `project_id` → валидация и сохранение.
9. Окно между create и registration оплачиваемого Pod → allocation intent + reconciliation.
10. Аренда без session identity, переоткрытие закрытой аренды, поднятие потолка → отклонено.
11. Keeper продолжал heartbeat после остановки Pod → 404/410 и остановка по lifecycle.
12. Матрица принимала наличие файла за PASS и не проверяла сборку → строгие evidence-правила.
13. `agent_state.py` не видел installer в манифесте 1.2.12 (схема `artifact` вместо `installer`) →
    манифест приведён к канонической схеме, кандидат снова имеет installer/sidecar identity.

## 11. Git

````
96a4c43 Record the paid window, the state sync and the updater blocker
95c550c Complete the 26-file and generalisation tasks on the real model
5bdc0c3 Prove permissions across a packaged restart and data by content
ad0dfa4 Rollback across real versions, not within one binary
b6c1c24 Prove the 26-file shape end to end at the orchestrator
9b59de5 Require evidence to prove what a PASS claims
361701e Publish the pause journal and decode the A21 QR
65ee467 Judge the result by its content, not by its existence
0287c28 Announce a paid Pod before it can exist
b809fa3 Keep the working set when a task stops making progress
````

## 12. Что осталось и почему

| Пункт | Состояние | Причина |
|---|---|---|
| A03 Deep Research | PARTIAL | не перезапускался на текущем source; историческое доказательство относится к другому коммиту |
| A06 Tor Search | PARTIAL | модельный Tor-поиск не завершён в этом окне |
| A08 Browser CU | BLOCKED | браузерный сценарий с реальным UI не выполнен |
| A12 аудит 12testers.store | PARTIAL | в этой рабочей копии нет авторизованной локальной копии проекта; операторский аудит не заменяет модельный |
| A15 >30 мин | PARTIAL | 26-файловая задача заняла 407 с, обобщение 181 с; искусственная нагрузка не добавлялась |
| A16 >50 действий | PARTIAL | 21 и 20 необходимых вызовов; повторения не добавлялись |
| A17 >20 файлов | PARTIAL | живой прогон обработал 26 файлов, но evidence записан на `dcd27530`, до последних двух исправлений обязательств; строгая матрица не переносит MODEL_DRIVEN на текущий source без `historical_applicable` |
| A23 вложения | PARTIAL | обязательства проверены, полная LIVE-регрессия вложений не повторялась |
| A25 LEVEL 7 | PARTIAL | restart/resume работает (тот же task_id, новые ответы и вызовы, checkpoint), но итоговый артефакт был неверным, а исправленный прогон исчерпал бюджет |
| A31 Updater | BLOCKED | production-ключ обновлений защищён паролем, которого нет в сессии; публиковать тестовую подпись нельзя |
| Установка кандидата | НЕ ВЫПОЛНЕНА | PRE_ROLLOUT_READY не достигнут; директива запрещает промежуточную установку поверх данных |

## 13. Воспроизведение

```powershell
# tests and lint
cd apps/backend
.venv\Scripts\python.exe -m pytest -q tests
.venv\Scripts\python.exe -m ruff check app tests

# lease controller
python scripts/canalla-lease-watchdog.py --self-test

# deployed control (free)
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/a26-controller-free.py

# independent verifiers
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/verify_workspaces.py long
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/record_live_round.py
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/record_level7_1_2_12.py

# matrix and state
apps/backend/.venv/Scripts/python.exe scripts/sync-state.py
apps/backend/.venv/Scripts/python.exe scripts/acceptance-matrix.py
apps/backend/.venv/Scripts/python.exe scripts/agent_state.py --write
```

## 14. Индекс доказательств

* `artifacts/acceptance-127/live/live-multistep-1.2.12e.json` — 26 файлов + обобщение + verifier.
* `artifacts/acceptance-127/live/generalise-1.2.12e.json` — второй сценарий.
* `artifacts/acceptance-127/live/memory-two-projects-1.2.12.json` — LIVE память.
* `artifacts/acceptance-127/live/level7-restart-1.2.12e.json` — restart/resume.
* `artifacts/acceptance-127/live/live-window-1.2.12e.json` — деньги, Pod, cleanup.
* `artifacts/acceptance-127/live/a26-deployment.json`, `a26-controller-free.json` — развёрнутый guard.
* `artifacts/acceptance-127/live/a28-cross-version-rollback.json` — реальный rollback.
* `artifacts/acceptance-127/live/a19-permission-restart.json` — packaged permissions.
* `artifacts/acceptance-127/live/a27-data-integrity.json` — данные по содержанию.
* `artifacts/acceptance-127/live/pause-resume-journal-1.2.12.json`, `qr-a21-decode-1.2.12.json`.
* `artifacts/acceptance-127/live/updater-signing-blocker-1.2.12.json` — A31.
* `artifacts/acceptance-127/live/gate-current.json`, `matrix.md`, `artifacts/agent-state.json`.
* Скриншот установленного продукта: `artifacts/reports/screenshots/installed-1.2.12.png`
  (установленная сборка `8ee102b4`, не новый кандидат).

![Установленный Canalla LLM 1.2.12](screenshots/installed-1.2.12.png)

## 15. Правило отчётности

Отчёт составлен только из наблюдаемых данных. `BLOCKED`, `NOT_TESTED` и `UNKNOWN` не повышены до
`PASS`. Неудачные попытки (45 минут WAITING_DEVICE, неверные totals, пустой ответ OpenCV на QR)
сохранены и названы. Копии отчёта находятся на Desktop и в `artifacts/reports/` вместе с HTML.
