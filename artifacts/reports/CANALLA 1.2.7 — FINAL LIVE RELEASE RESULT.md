# CANALLA 1.2.7 — FINAL LIVE RELEASE RESULT

**Продукт:** Canalla LLM Desktop 1.2.7
**Ветка:** `feature/canalla-1.2.7-overnight`
**Отчёт составлен:** 26 ноября 2026, 07:30 UTC (последнее чтение баланса `07:28:59Z`)
**Тип:** фактическое состояние после исправления двух первопричин, пересборки артефакта и попытки финального LIVE

---

## 1. Вердикт

**`RELEASE_BLOCKED_AUTHORIZATION`**

Обязательный критерий `LEVEL7_LIVE` не доказан. Две настоящие первопричины прошлого провала найдены, исправлены, покрыты тестами и проверены бесплатным воспроизведением; установщик пересобран, подписан и проверен; production не тронута; ни один Pod не работает. Но оплаченный финальный прогон не состоялся: из разрешённых владельцем `$2.00` израсходовано `$1.564145`, осталось `$0.435855`, а одно 20-минутное окно A100 с одним повтором требует `$1.045`. Гейт отказал (`NO-GO`, `budget_below_working_minimum`), и второй Pod не создавался.

`RELEASE_CANDIDATE_READY` запрещён: он требует доказанного `LEVEL7_LIVE`, а не «вероятно исправленного».

| Обязательный критерий | Статус |
|---|---|
| Desktop LIVE с настоящей Qwen | **PASS** (task `6598661b`, 21 tool call, 3 файла, pytest exit 0, одно `COMPLETED`) |
| LEVEL 7 offline (механизм) | **PASS для механизма**: новые `MODEL_RESPONSE`/`tool_call_id`/`TOOL_RESULT` после restart |
| LEVEL 7 LIVE | **FAIL** (последний измеренный, до исправления lease) → **NOT_TESTED** после исправлений |
| Новые реальные tool calls после restart | **NOT_TESTED** |
| Independent verifier | **PASS** для `6598661b`; для post-restart инструмента — **NOT_TESTED** |
| Recovery / always-ready | **PASS** |
| Installer (пересобранный) | **PASS**: подпись, hash, содержимое, чистая установка в VM |
| Release gate | **22/22 PASS**, 0 FAIL, 0 BLOCKED |
| Production 1.2.6 | **не изменена** (read-only проверка) |
| Активные Pod | **0**, подтверждено API |

---

## 2. Восстановленное состояние

| Параметр | Значение |
|---|---|
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на входе в сессию | `479b1bd` (после исправлений предыдущей сессии) |
| Финальный продуктовый HEAD | `479b1bd42928e922070294056f6ad427c175e1f1` |
| Финальный HEAD репозитория | `78a525b` + коммит этого отчёта |
| Версия | `1.2.7` |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, 95 291 567 B, sha256 `393d396d…` |
| Production | 1.2.6, не тронута |

Ориентиры из задания (`7230355`, `1617b62`, `9987689`, `644b2bd`) — исторические; фактический HEAD проверен через `git rev-parse` и совпал с `479b1bd`.

---

## 3. Две первопричины 50-секундного restart loop

### 3.1 `/health` ждал модель

`apps/backend/app/main.py` отдавал `/health` через `await provider.health()`, а тот делал свежий probe `/v1/models` с таймаутом 5 с. Desktop опрашивает `/health` с бюджетом **400 мс**. Пока модель грузилась (или просто отвечала медленнее 400 мс), каждая проба выглядела как «backend мёртв» → супервизор убивал здоровый процесс → `wait_ready` не успевал за 45 с → новый spawn → цикл.

**Исправление** (`e3cf421`, `apps/backend/app/providers.py`): `LlamaCppProvider.health()` отдаёт кэшированный `_ready` и обновляет его в фоне (`READY_TTL_SECONDS = 2.0`, single-flight, никогда не бросает); `status()` остаётся свежим probe. Тесты: `apps/backend/tests/test_127_health_liveness.py` — 4.

### 3.2 Мёртвый процесс держал compute-lease

После жёсткого kill строка lease живого процесса жила ещё 120 с. Первый же запрос возобновлённой генерации получал `generation_failed type=ComputeBusy`, задача парковалась в `READY`, и новых обращений к модели уже не было.

**Исправление** (`7956b44`, `apps/backend/app/compute/controller.py`): `initialize()` один раз на экземпляр контроллера освобождает lease, которым не может владеть (`_lease_reclaimed`). Тесты: `apps/backend/tests/test_127_compute_lease_reclaim.py` — 4; сквозная проверка: засеянный `dead-process-abc123` → после restart `(None, None)`, health за 6 с.

### 3.3 Доказательство, что цикла больше нет

| Источник | Наблюдение |
|---|---|
| `artifacts/acceptance-127/live/repro-loop.json` | один kill → **ровно один** restart → **330 с** стабильной работы, `verdict: NO_LOOP` |
| `artifacts/acceptance-127/live/supervisor-trace.json` | в живом окне backend жил **1098 с (18,3 мин)** с активной генерацией; оба `watchdog_restart` — реальные выходы процесса (kill harness в `04:08:28Z` и конец прогона в `04:26:52Z`) |
| тот же trace, сессия `20872` | **2743 с (45,7 мин)** без перезапуска |
| `apps/desktop/src-tauri/src/backend.rs` | `watchdog_restart` пишется только после `try_wait() == Some(_)`, то есть после реального выхода child, а не по вердикту health |

Отдельно добавлена диагностика, которой раньше не было: `apps/desktop/src-tauri/src/diag.rs` пишет JSONL в `<data_root>/logs/supervisor.jsonl` — pid, child pid, mode, seq, elapsed, restarts, attempts, origin; без секретов.

---

## 4. Деньги и RunPod (только наблюдённые данные)

Замер: `2026-11-26T07:28:59Z`, read-only, `artifacts/finance-state.json`.

| Параметр | Значение |
|---|---|
| Баланс | **`$7.4139288445`** |
| Резерв `$8.50` | **отменён владельцем** на эту приёмку (`RESERVE_WAIVED_BY_OWNER = true`) |
| Разрешено на задание | **`$2.00`** |
| Израсходовано за задание | **`$1.564145`** (GPU `$1.506517` + хранение `$0.0576`) |
| Остаток разрешения | **`$0.435855`** |
| Требуется на окно 20 мин + 1 повтор | **`$1.045`** (при `$2.09/ч`) |
| Дефицит разрешения | **`$0.609145`** |
| Серия `d516f71c…` | **`$5.3673535`** из `$7.00` |
| Network Volumes | `uwgeaie5b0` (US-TX-3) и `y92bt25ru8` (US-MO-1), по 50 GB, STANDARD |
| Стоимость хранения | **`$0.009722/ч`** = **`$0.2333/сутки`** (измерено по биллингу) |
| GPU за сутки | **`$1.506517`** — все три финальных прогона, после них не менялся |
| Активные Pod | **`0`** (`GET /v2/pods` → `pods: []`) |

### 4.1 Хранение как единственный текущий расход

Три последовательных чтения показали ровно по одному часу хранения и ничего кроме:

| Время (UTC) | Баланс | Δ |
|---|---|---|
| `05:55:46` | `7.4333732889` | — |
| `06:55:20` | `7.4236510667` | `−0.009722` |
| `07:28:59` | `7.4139288445` | `−0.009722` |

При `$0.435855` разрешённого остатка и `$0.009722/ч` хранение не является риском для этого остатка; при текущем балансе до нуля `763,6` ч ≈ **31,8 суток**.

### 4.2 Экономические варианты (без действий)

| Вариант | Стоимость в сутки | Последствия | LIVE-тесты |
|---|---|---|---|
| **A. Оставить оба тома** | `$0.2333` | модель доступна в обоих дата-центрах; ничего не пересоздаётся | возможны при пополнении |
| **B. Оставить один том** | `$0.1167` | экономия `$0.1166/сутки`, но содержимое второго тома без монтирования **не подтверждено**; риск потерять модель | возможны только после доказательства, что нужная модель на оставшемся томе |
| **C. Пополнить баланс** | `$0.2333` + пополнение | единственный вариант, сохраняющий оба тома и покупающий окно | возможны |

Ничего не удалялось, не пополнялось и не покупалось.

### 4.3 Сессии GPU этой серии

| Session | Pod | GPU | Цена | Биллинг | Стоимость | Конец |
|---|---|---|---|---|---|---|
| `304b7ebb` | `7q52wg3bjsb033` | A100-SXM4-80GB | `$2.19/ч` | 372 с | `$0.2263` | вручную |
| `9fce13bb` | `gq4lzn4dyj4dui` | A100 80GB PCIe | `$2.09/ч` | 946 с | `$0.549206` | `idle_timeout` |
| `8b9e9165` | `j9v5zewedqfzir` | A100-SXM4-80GB | `$2.19/ч` | 1208 с | `$0.734867` | вручную после зависания |

Все Pod остановлены и подтверждены через API; GPU-биллинг с тех пор не растёт.

---

## 5. Финансовая политика приведена к одному источнику

`artifacts/acceptance-127/live/finance_policy.py` — единственный модуль с пределами: `$2.19/ч`, `$2.00` на задание (с вычитанием уже потраченного), `$7.00` на серию, отменённый резерв, один Pod, рабочий минимум `max($1.00, окно × 1.5)`.

В этой сессии найдено и исправлено расхождение: `finance_now.py` держал **свою** копию `RESERVE = 8.50` и считал GPU-часы по ставке A40 `$1.09`, из-за чего отчёт проецировал уже отменённую линию и занижал стоимость окна вдвое.

- теперь `RESERVE` и `MAX_HOURLY_PRICE_USD` импортируются из `finance_policy`;
- проекция честно называется «часы до нулевого баланса», а не «до резерва»;
- регрессионный тест запрещает возврат второй копии: `apps/backend/tests/test_127_finance_now.py` — 4 (было 3).

Коммит `8a1eb38`.

---

## 6. LEVEL 7 LIVE — критерий за критерием

Последний платный прогон: task `80cfced5-e5ae-43d0-856c-86139159c484`, Pod `j9v5zewedqfzir`, `04:04–04:26Z`.

| № | Критерий | Результат | Доказательство |
|---|---|---|---|
| 1 | Задача создана в настоящем окне | **PASS** | `level7-live.json`: `task_id` |
| 2 | Два реальных tool call | **PASS** | `TOOL_RESULT: 2`, `tool_call_ids` `1NIOAm…`, `Olf5XQ…` |
| 3 | План не завершён | **PASS** | `before_kill.status = INSPECTING` |
| 4 | Checkpoint | **PASS** | `CHECKPOINT_CREATED: 2` |
| 5 | Backend убит | **PASS** | `killed_pid 19612`, `old_pid_gone true` |
| 6 | Старый PID исчез | **PASS** | `backend_dead_instant true` |
| 7 | Новый PID | **PASS** | `new_pid 22020`, `different_process true` |
| 8 | Тот же Pod | **PASS** | `pod_before_kill == pod_after_restart == j9v5zewedqfzir` |
| 9 | Тот же `task_id` | **PASS** | `same_task true` |
| 10 | Resume из GUI | **PASS** | `resumed_from_window true`, `RESUMED` |
| 11 | Новый `MODEL_RESPONSE` | **FAIL** | `after_resume.model_responses = 0` |
| 12 | Новый `tool_call_id` | **FAIL** | `new_tool_call_ids = []` |
| 13 | Новый реальный tool call | **FAIL** | — |
| 14 | Новый `TOOL_RESULT` | **FAIL** | `tool_results = 0` |
| 15 | Нет replay старого действия | **NOT TESTED** | нечего было проверять: новых вызовов нет |
| 16 | pytest | **FAIL** | не дошло |
| 17 | `verify_result` | **FAIL** | `verification.tests = null` |
| 18 | Independent verifier | **FAIL** | `evidence_ok = null` |
| 19 | Ровно одно `COMPLETED` | **FAIL** | `completed_events = 0` |

**Почему:** этот прогон содержит исправление `/health` (`e3cf421`, 03:51Z), но **предшествует** исправлению lease (`7956b44`, 04:35Z), а прогон закончился в 04:26Z. Цепочка отказа зафиксирована: мёртвый lease → `ComputeBusy` → `generation_failed` → задача `READY`. Это ровно тот дефект, который устраняет `7956b44`.

Более ранний прогон `c7a30f1f` / `gq4lzn4dyj4dui` (PID `396 → 6340`, тот же Pod, тот же task, Resume принят) дал те же нули, но там присутствовал и цикл из 10 стартов `11:04:59–11:12:29` — то есть **оба** дефекта. Ни один из них не воспроизводится после исправлений (см. §3.3).

---

## 7. Бесплатная проверка механизма (offline)

`artifacts/acceptance-127/live/level7-harness-offline.json`:

| Метрика после restart | Значение |
|---|---|
| Новые `MODEL_RESPONSE` | **7** |
| Новые `tool_call_id` | **6** (`call_32004`, `call_626`, `call_84533`, `call_61832`, `call_31157`, `call_12472`) |
| Новые `TOOL_RESULT` | **6** |
| Новые checkpoint | 6 |
| `verify_passed` | 1 |

Это доказывает **механизм** (kill → resume → новые инструменты), но не является PASS сценария: fake inference не может выполнить настоящий pytest и завершиться `COMPLETED`, поэтому итоговый вердикт файла — `FAIL`, и он не подменяет LIVE.

---

## 8. Тесты — точные числа

| Набор | Результат |
|---|---|
| Backend `pytest` | **1281 passed, 4 skipped**, 12 warnings, 761,38 с |
| Gateway `pytest` | **262 passed**, 104,90 с |
| Rust `cargo test` | **137 passed, 2 ignored** (40 host-loop + 81 main + 16 updater) |
| Vitest | **328 passed** в **29** файлах, 10,32 с |
| Playwright | **25 тестов** в 11 файлах — PASS в составе гейта |
| Ruff / ruff format / tsc / prettier / vite build | PASS |
| Targeted новые | `test_127_health_liveness` 4, `test_127_compute_lease_reclaim` 4, `test_127_finance_now` 4 |

Первый прогон гейта в этой сессии дал `1 failed` — `test_live_web_smoke.py::test_free_search_returns_arxiv_papers_for_a_research_query`. Модуль затем прошёл **три раза подряд** (5/5), и два последующих полных прогона гейта были чистыми: это транзиентный ответ arXiv, а не регрессия продукта. Тест не отключался и не ослаблялся.

---

## 9. Release gate и артефакт

`artifacts/release-gate-1.2.7-479b1bd.txt`:

```
22 steps · 0 FAIL · 0 BLOCKED
RELEASE GATE: PASS
```

| Проверка | Значение |
|---|---|
| `artifact.sha256` | `393d396d7daa2c28601bb20a0637c18b03fc396c368288b04f96d98840c3fa66` |
| `artifact.key_identity` | `9B328EFF111D1FB2` |
| `artifact.signature_verifies` | Ed25519 over BLAKE2b-512 (minisign ED) |
| `artifact.gateway_url` | `https://gateway.12testers.store` зашит в `alex-llm.exe` |
| `packaged.gateway_url` | PASS |
| `sidecar.stamp` | PASS |
| `artifact.commit` | SKIP (не передан `--expect-commit`) |

`verify-artifact` — **8/8 PASS**. Authenticode — `WAIVED_BY_OWNER`, сертификат не покупался.

Коммит `479b1bd` добавил `cargo:rerun-if-env-changed=ALEX_GATEWAY_URL`, чтобы дефект 1.2.0 (EXE без Gateway URL при кэшированной сборке) не мог повториться незаметно.

---

## 10. Чистая установка пересобранного артефакта

Ранее чистая установка доказывалась для первой сборки 1.2.7 (`273dd25e…`). Пересобранный артефакт в той проверке не участвовал, поэтому она проведена заново в существующей изолированной VM `Canalla-127-Acceptance` (VirtualBox, Windows 11 Enterprise Evaluation 26100, headless).

| Шаг | Результат |
|---|---|
| Удаление оставленной предыдущей сборки | **PASS**: uninstall exit 0, каталог программы удалён, записей реестра 0, процессов 0, data root сохранён, прежнее значение `Run` удалено |
| Установка `393d396d…` | **PASS**: exit 0; `alex-llm.exe` 6 046 208 B, версия 1.2.7; sidecar sha256 `91fcc90d…` (тот, что проверял гейт); build-stamp `product_version 1.2.7`, `source_digest 3c6d5713…`; `alex-host-loop.exe` и Tor на месте; реестр `Canalla LLM 1.2.7`; ярлык и один пункт Start Menu |
| Gateway URL в установленном EXE | **PASS**: байты содержат `https://gateway.12testers.store` |
| Автозапуск | установщик **не создаёт** значение `Run`; после установки в `HKCU\…\Run` только OneDrive |
| Первый запуск | **PASS**: `/health` → `status ok product=alex-llm version=1.2.7`; окно `Canalla LLM` |
| Закрытие и повторный запуск | **PASS**: порт 8000 освобождён, второй `/health` ok, база сохранена, процессов `alex-llm` нет |
| Удаление | **PASS**: exit 0, каталог удалён, реестр 0, процессов 0, data root сохранён |

**Честное ограничение:** data root существовал до прогона (предыдущая приёмка его сохранила), поэтому этот прогон доказывает install/launch/restart/uninstall пересобранного артефакта на чистой Windows, но не создание data root с нуля. Этот путь доказан ранее на той же VM для первой сборки (`clean-install-result.json`). Модель в VM не запускалась.

Установленный EXE (`5468dd8a…`) — вторая сборка того же коммита (тот же размер и версия, другие байты): бандл собран одним прогоном, дерево пересобрано другим. Источник связывает build-stamp sidecar'а, а Gateway URL проверен прямо в установленных байтах. Это записано в `artifacts/SHA256SUMS-1.2.7.txt`.

---

## 11. Desktop LIVE, verifier, recovery, always-ready

| Проверка | Статус | Доказательство |
|---|---|---|
| Desktop LIVE, настоящая Qwen | **PASS** | task `6598661b`: L40S, `llamacpp`, `orcarouter-qwen38-27b-q5km`, 21 tool call, 3 файла, `verification.tests = passed` (реальный `pytest` exit 0), 1 `COMPLETED` |
| Independent verifier | **PASS** (для `6598661b`) | отдельные `file_exists` и `command` проверки с observed-полями; одна команда `pytest` вернула exit 2 на постороннем вложенном проекте — это записано как есть, а не скрыто |
| Recovery через GUI | **PASS** | `gui-recovery.json`: PID убит, панель сама показала «Прервано» + Resume, тот же `task_id`, генерация продолжилась |
| Always-ready | **PASS** | `boot-race.json`: kill во время загрузки → честная ошибка с «Повторить запуск» → самостоятельная загрузка, composer за 64,7 с |
| Compute 409 | **PASS** (закрыт ранее) | bounded `operation(wait_seconds)`; `tests/test_127_compute_lease.py` |
| Пустой ответ ассистента | **PASS** (закрыт ранее) | типизированный текст ошибки; 4 теста |
| `files_changed` | **PASS** (закрыт ранее) | `workspace_diff`; 11 тестов |

---

## 12. Возможности: offline против model-driven

| Возможность | Offline | Реальная модель | Desktop | Verifier | Итог |
|---|---|---|---|---|---|
| Coding + pytest | PASS | PASS (`6598661b`) | PASS | PASS | **PASS** |
| Recovery / Resume | PASS | PASS (`76294f9e`) | PASS | PASS | **PASS** |
| Computer Use | PASS (48 тестов) | **NOT_TESTED** | NOT_TESTED | — | **NOT_TESTED** |
| Web Research | PASS (offline-цепочка + live web smoke) | частично (`6598661b` использовал web-инструменты в общем цикле) | PASS | PASS | **PARTIAL** |
| Autonomous Repair | PASS (offline) | **NOT_TESTED** | NOT_TESTED | — | **NOT_TESTED** |
| Memory после restart | PASS (offline) | **NOT_TESTED** | NOT_TESTED | — | **NOT_TESTED** |
| Security (локальная инспекция) | PASS | **NOT_TESTED** | NOT_TESTED | — | **NOT_TESTED** |
| Long-running: crash / timeout / повторное открытие | PASS | crash — PASS; timeout — исправлен, LIVE не повторён | PASS | PASS | **PARTIAL** |

Model-driven возможности не проверялись на настоящей модели из-за исчерпанного разрешения; они остаются `NOT_TESTED`, а не «вероятно работают».

---

## 13. Production 1.2.6 — read-only

| Параметр | Значение |
|---|---|
| Установленная версия | 1.2.6 |
| `alex-llm.exe` sha256 | `21b50e462156b9f109303623e4c67225d4e44daad981d8f439a83d16c8cafaf1` (6 002 176 B) |
| users / chats / messages | **2 / 54 / 120** |
| `PRAGMA integrity_check` | `ok` |
| `PRAGMA foreign_key_check` | **0** нарушений |
| Alembic | `0016` |

База открывалась только в режиме `mode=ro`. Установка 1.2.7 поверх production не выполнялась, миграций не было, пользовательские данные не менялись, чужие службы не останавливались.

---

## 14. Git

- force-push, destructive reset и перезапись чужих коммитов не выполнялись;
- `main` не менялся, публикация не выполнялась;
- коммиты этой сессии: `e3cf421` (health), `7956b44` (lease), `479b1bd` (build.rs), `8a1eb38` (единая финансовая политика), `e8113b7` (атрибуция рестартов), `78a525b` (чистая установка пересобранного артефакта) и коммит этого отчёта;
- рабочее дерево чистое, кроме PNG-шума, который пересоздают e2e-снимки (`docs/screenshots/0.4`, `artifacts/acceptance-agent-status`); он не коммитился в соответствии с правилом проекта.

**Remote CI: `NOT_RUN`.** Токен имеет scopes `gist, read:org, repo` — без `workflow`; ветка не пушилась. Ограничения доступа не обходились. Локальный эквивалент (release gate) выполнен полностью.

---

## 15. Дефекты

**Исправлены и проверены:**

1. `/health` блокировался на модели → 50-секундный restart loop (`e3cf421`).
2. Мёртвый lease блокировал возобновлённую генерацию → `ComputeBusy` → `READY` (`7956b44`).
3. Кэшированная сборка могла дать EXE без Gateway URL (`479b1bd`).
4. Второй набор финансовых пределов в `finance_now.py` (`8a1eb38`).
5. Ранее закрытые в этой ветке: compute 409, пустой ответ ассистента, неверный `files_changed`, эскалация recovery, финансы при пустом дне.

**Открытых доказанных продуктовых дефектов нет.**

**Неподтверждённая гипотеза (не дефект):** возможный случай «Pod существует, но inference endpoint недоступен (пустой `connection_target`)» по коду прямого режима приводит к ожиданию до `startup_timeout` с типизированной ошибкой, а не к молчаливому зависанию; в shared-режиме запрос идёт через Gateway. Отдельным тестом не подтверждено и в дефекты не записано.

---

## 16. Блокеры

| Тип | Что | Доказательство |
|---|---|---|
| **BLOCKED_AUTHORIZATION** | `LEVEL7_LIVE`: разрешение `$2.00` исчерпано (`1.564145`), остаток `0.435855` < требуемых `1.045`; гейт `NO-GO` | `golive.json`, `preflight-both.json`, `ARMED-manifest.json` (`armed: false`) |
| **NOT_TESTED** | новые реальные tool calls после restart (исправления есть, прогон не оплачен) | `level7-live.json` |
| **NOT_TESTED** | model-driven Computer Use / Research / Memory / Repair / Security | offline-наборы |
| **BLOCKED_EXTERNAL** | US-TX-3: `gpu_unavailable` на всех потолках (`0.52`, `1.20`, `2.19`, `5.00`) | `preflight-both.json` |
| **NOT_RUN** | remote CI | scopes токена |

---

## 17. Что осталось и почему

1. **Один оплаченный LIVE-прогон.** Нужно добавить к разрешению не менее **`$0.66`** (или выдать новое разрешение). Тогда: `golive.py` → GO → watchdog → `level7_gui.py` (kill по tool-ledger, обязательный новый `tool_call_id`) → `verify_chain.py`. Окно 20 минут, один Pod, `$2.19/ч` максимум — всё уже настроено, манифест пересоздаётся штатным `make_armed.py`.
2. **Model-driven возможности (§12)** — в том же окне, без второго Pod.
3. **Remote CI** — требует `workflow` scope у токена; обход запрещён.
4. **Authenticode** — `WAIVED_BY_OWNER`, не блокер.

Фонового продолжения после закрытия сессии нет: Zed CLI не запускает агента headless, `.zed/tasks.json` выполняет только shell-команды. Утверждать обратное было бы ложью; состояние сохранено в `artifacts/agent-state.json` для следующей сессии.

---

## 18. Следующий исполняемый шаг

```powershell
# 1) владелец добавляет >= $0.66 к разрешению на прогон
# 2) preflight и арминги (read-only + запись манифеста)
python artifacts/acceptance-127/live/finance_now.py
python artifacts/acceptance-127/live/preflight-both.py
python artifacts/acceptance-127/live/make_armed.py     # должен напечатать armed: true
python artifacts/acceptance-127/live/golive.py         # должен напечатать GO
# 3) оплаченное окно: один Pod, watchdog, сценарий
python artifacts/acceptance-127/live/watchdog_arm.py
python artifacts/acceptance-127/live/level7_gui.py
python artifacts/acceptance-127/live/verify_chain.py
# 4) остановка и подтверждение
#    GET /v2/pods == []  и  обновление artifacts/finance-state.json
```

---

## 19. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/release-gate-1.2.7-479b1bd.txt` | гейт 22/22 PASS, хеш, подпись, Gateway URL |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши артефактов и установленного payload |
| `artifacts/finance-state.json` | баланс, тома, хранение, ноль Pod |
| `artifacts/acceptance-127/live/preflight-both.json` | оба дата-центра, оба тома, бюджет NO-GO |
| `artifacts/acceptance-127/live/ARMED-manifest.json` | `armed: false` + `budget_below_working_minimum` |
| `artifacts/acceptance-127/live/golive.json` | итоговый NO-GO |
| `artifacts/acceptance-127/live/level7-live.json` | платный LIVE: kill/restart/same pod/same task/Resume и нули после |
| `artifacts/acceptance-127/live/level7-harness-offline.json` | новые tool call после restart (механизм) |
| `artifacts/acceptance-127/live/repro-loop.json` | один kill → один restart → 330 с |
| `artifacts/acceptance-127/live/supervisor-trace.json` | 1098 с и 2743 с без перезапуска; рестарты = реальные выходы |
| `artifacts/acceptance-127/clean-install/clean2-result.json` + `clean2.log` | установка/запуск/перезапуск/удаление пересобранного артефакта |
| `artifacts/acceptance-127/clean-install/clean-install-result.json` | чистая Windows + чистый data root (первая сборка) |
| `artifacts/acceptance-127/staging/gui-recovery.json` | recovery через GUI |
| `artifacts/acceptance-127/staging/boot-race.json` | always-ready |
| `artifacts/acceptance-127/live/live-final.json` | Desktop LIVE `6598661b` и verifier |
| `artifacts/agent-state.json` | полный checkpoint состояния и блокеров |

---

## 20. Правило отчётности

Значения `PASS` в этом отчёте означают только то, что было измерено и записано в перечисленных файлах. `FAIL`, `NOT_TESTED`, `NOT_RUN`, `BLOCKED_AUTHORIZATION` и `BLOCKED_EXTERNAL` не повышались и не сглаживались. Платный прогон не выдавался за успешный, offline-результат не выдавался за LIVE, а отсутствие второго Pod подтверждено через API, а не предположено.
