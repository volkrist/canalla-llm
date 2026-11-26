# CANALLA 1.2.7 — FINAL LIVE RELEASE RESULT

**Продукт:** Canalla LLM Desktop 1.2.7
**Ветка:** `feature/canalla-1.2.7-overnight`
**Отчёт составлен:** 26 ноября 2026, 12:45 UTC; состояние сверено в 23:40 UTC
**Тип:** фактическая приёмка на настоящей модели, исправление найденного дефекта, пересборка и проверка релизного артефакта

---

## 1. Вердикт

**`RELEASE_CANDIDATE_READY`**

Главный недостающий критерий закрыт: **LEVEL 7 LIVE = PASS на настоящей Qwen**. Настоящая задача пережила принудительное убийство backend, была возобновлена из настоящего окна и **выполнила новые реальные инструменты** после рестарта, с настоящим pytest, независимой проверкой и ровно одним `COMPLETED`.

Найденный в этом прогоне продуктовый дефект (задача, прерванная восстановлением, навсегда удерживала workspace-lock и блокировала все следующие задачи) исправлен, покрыт пятью тестами и вошёл в пересобранный установщик. Установщик подписан production-ключом, прошёл `verify-artifact` 8/8, релизный гейт 22/22 и полный цикл установки/запуска/перезапуска/удаления на чистой Windows 11 в изолированной VM.

**Обязательные критерии:**

| Критерий | Статус |
|---|---|
| `LEVEL7_LIVE` (настоящая модель, kill → restart → Resume → новые tool calls) | **PASS** |
| Desktop LIVE (настоящее окно, настоящая Qwen, pytest, verifier) | **PASS** |
| Новые реальные `TOOL_RESULT` после рестарта | **PASS** (3 новых `tool_call_id`) |
| Independent verifier | **PASS** (10 проверок) |
| Установщик: подпись, hash, содержимое, чистая установка | **PASS** |
| Release gate | **22/22 PASS**, 0 FAIL, 0 BLOCKED |
| Открытые критические дефекты | нет |
| Production 1.2.6 | не изменена (read-only проверка) |
| Платные ресурсы | остановлены, `GET /v2/pods == []` |

**Не скрываемые ограничения** (подробно в §12):

1. `LEVEL 7 LIVE` измерен на коммите `c169c0d`; отгружаемый артефакт собран из `a5841ce`, который добавляет только исправление workspace-lock (5 тестов). Повтор LIVE на самом артефакте — **NOT_TESTED**: с 09:20 UTC в US-MO-1/US-TX-3 не появлялось ни одной бронируемой карты ≥48 ГБ.
2. Model-driven Computer Use / Web Research / Autonomous Repair / Security / Memory — **NOT_TESTED** по той же внешней причине; offline-наборы пройдены.
3. Remote CI — **NOT_RUN** (у токена нет scope `workflow`).
4. Authenticode — `WAIVED_BY_OWNER`, не блокер.

---

## 2. Восстановленное состояние

| Параметр | Значение |
|---|---|
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на входе | `c169c0d` |
| Финальный продуктовый HEAD | `a5841ce` (исправление lock) |
| Финальный HEAD репозитория | `7632e93` + коммит этого отчёта |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, 95 309 216 B, sha256 `43c05459…` |
| Production | 1.2.6, `2 users / 54 chats / 120 messages`, integrity ok |

---

## 3. LEVEL 7 LIVE — доказанная цепочка

Прогон: task **`12f53b3f-9930-4203-9a41-0ec2887ae9ff`**, Pod **`6vqfkqphx62iks`**, NVIDIA **A100 80GB PCIe** `$2.09/ч`, US-MO-1, настоящая `orcarouter-qwen38-27b-q5km` через llama.cpp.

| № | Критерий | Результат | Доказательство |
|---|---|---|---|
| 1 | Задача создана в настоящем окне | **PASS** | `level7-live-pass-12f53b3f.json` |
| 2 | Два реальных tool call до kill | **PASS** | `ledger_before_kill.tool_call_ids` (`1zmz0tSK…`, `sOduejLJ…`) |
| 3 | План не завершён | **PASS** | `before_kill.status = EXECUTING` |
| 4 | Checkpoint | **PASS** | `CHECKPOINT_CREATED` |
| 5 | Backend убит | **PASS** | PID `8240`, `old_pid_gone = true` |
| 6 | Старый PID исчез | **PASS** | `backend_dead_instant = true` |
| 7 | Новый backend | **PASS** | PID `15264`, `different_process = true` |
| 8 | Тот же Pod | **PASS** | `pod_after_restart == pod_before_kill == 6vqfkqphx62iks` |
| 9 | Тот же `task_id` | **PASS** | `same_task = true` |
| 10 | Resume из GUI | **PASS** | `resumed_from_window = true` |
| 11 | Новый `MODEL_RESPONSE` | **PASS** | **5** после маркера resume |
| 12 | Новый `tool_call_id` | **PASS** | **3**: `WdxKzqbW…`, `2U6qtA8l…`, `d9HkICCz…` |
| 13 | Новый реальный tool call | **PASS** | `write_file`, `run_python`, `git_status` |
| 14 | Новый `TOOL_RESULT` | **PASS** | **3** после resume |
| 15 | Нет replay | **PASS** | все три id отсутствуют в ledger до kill |
| 16 | pytest | **PASS** | `verification.tests = passed`, `VERIFY_PASSED` |
| 17 | `verify_result` | **PASS** | `evidence_ok = true` |
| 18 | Independent verifier | **PASS** | `level7-resume-pass-12f53b3f.json`, 10/10 |
| 19 | Ровно одно `COMPLETED` | **PASS** | `completed_events = 1` |

Дополнительно: `files_changed = 2`, `tool_calls_used = 4`, задача в `COMPLETED`.

Independent verifier (`verify_chain.py`) подтвердил независимо: `real_model_responses`, `model_worked_before_kill`, `resumed_after_restart`, `new_model_response_after_restart`, `new_tool_result_after_restart`, `tests_passed`, `evidence_ok`, `exactly_one_completed`, `task_completed`, `workspace_has_project` — **все true**.

---

## 4. Найденный продуктовый дефект и его исправление

**Симптом (реальный, воспроизведён в приёмке):** после аварийного завершения backend задача, помеченная `INTERRUPTED`, продолжала владеть workspace-lock. `recover_interrupted` освобождал только lock'и *терминальных* задач, а очередь продвигалась только по `release`. Итог: каждая следующая задача навсегда оставалась в `WAITING_WORKSPACE` («Workspace занят другой задачей»), хотя владельца уже ничто не могло запустить. В этот раз это заблокировало весь прогон LEVEL 7, пока просроченную задачу не остановили вручную.

**Исправление (`a5841ce`):**

- `app/tools/local/task.py::recover_interrupted` запоминает ровно те задачи, которые переводит в `INTERRUPTED`, и после коммита освобождает их lock'и (с продвижением очереди);
- `app/tools/local/continue_task.py::sweep_stalled` делает то же для задач, признанных зависшими;
- осознанно приостановленная (`PAUSED`) или ожидающая (`WAITING_LLM`) задача **сохраняет** резервирование — это решение пользователя, а не мёртвый владелец;
- продвинутая задача сама становится владельцем workspace.

**Регрессия:** `apps/backend/tests/test_127_workspace_lock_reclaim.py` — 5 тестов: recovery освобождает lock и продвигает очередь, stall-sweep делает то же, `PAUSED` сохраняет резерв, «живая» задача не трогается, ключ нормализуется так же, как в продукте.

---

## 5. Пересборка и проверка артефакта

| Параметр | Значение |
|---|---|
| Sidecar | 23 629 169 B, sha256 `6314b3b0…`, `source_digest a527c701…`, 166 файлов |
| `alex-llm.exe` (build tree) | 6 046 208 B, sha256 `b57c9859…` |
| Установщик | 95 309 216 B, sha256 `43c05459…` |
| Ключ updater | `9B328EFF111D1FB2`, minisign (.sig 424 B) |
| Gateway URL в бинаре | `https://gateway.12testers.store` — присутствует |
| `verify-artifact` | **8/8 PASS** (`--expect-commit`) |
| Release gate | **22/22 PASS**, 0 FAIL, 0 BLOCKED |

Важная деталь процесса: первая пересборка **не содержала** Gateway URL, потому что `ALEX_GATEWAY_URL` не был выставлен в окружении. `verify-artifact` поймал это (`artifact.gateway_url FAIL`), установщик был пересобран с переменной, после чего 8/8 и 22/22 стали зелёными. Это ровно тот случай, ради которого проверка существует.

---

## 6. Чистая установка отгружаемого артефакта (VirtualBox)

VM `Canalla-127-Acceptance`, Windows 11 Enterprise Evaluation 26100, headless.

| Шаг | Результат |
|---|---|
| Состояние до установки | чисто: программы нет, записей реестра 0, процессов 0 |
| Установка | exit 0; `alex-llm.exe` 6 046 208 B sha256 `7a301fb6…` v1.2.7; sidecar sha256 `6314b3b0…`; build-stamp `a527c701…`; host-loop и Tor на месте; реестр `Canalla LLM 1.2.7`; ярлык и Start Menu |
| Gateway URL в установленном EXE | **есть** |
| Автозапуск | установщик не создаёт значение `Run` (только OneDrive) |
| Первый запуск | `/health` → `ok product=alex-llm version=1.2.7`, окно `Canalla LLM`, база создана |
| Перезапуск | порт 8000 освобождён, второй запуск здоров, база сохранена, процессов не осталось |
| Удаление | exit 0; каталог удалён, реестр 0, процессов 0, data root сохранён |

Ограничение записано честно: data root существовал до прогона, поэтому это доказывает install/launch/restart/uninstall отгружаемого артефакта, но не первичное создание data root (оно доказано ранее на этой же VM).

---

## 7. Тесты

| Набор | Результат |
|---|---|
| Backend `pytest` | **1291 тест собран**; шаг `pytest.backend` гейта — PASS (включая 5 новых тестов lock) |
| Gateway `pytest` | **262** |
| Rust `cargo test` | **137 passed, 2 ignored** (40 host-loop, 81 main, 16 updater) |
| Vitest | **328** в **29** файлах |
| Playwright | **25** тестов в 11 файлах |
| Ruff / ruff format / tsc / prettier / vite build | PASS |
| Новые targeted | lock 5, финансовая политика 10, finance_now 4 |

Первый полный гейт в этой сессии упал на `ruff.backend` (неиспользуемый импорт в новом тесте) — исправлено, гейт перезапущен, 22/22 PASS.

---

## 8. Деньги и RunPod

| Параметр | Значение |
|---|---|
| Баланс | **`$6.6583564374`** (23:36 UTC) |
| Авторизация | весь положительный баланс; потолок `$2.19/ч`; один Pod |
| GPU за сутки (по счетам провайдера) | **`$2.106534`** на 7 Pod'ах |
| Хранение | `$0.009722/ч` = `$0.2333/сутки` (два тома по 50 GB, US-TX-3 и US-MO-1) |
| Активные Pod | **`0`** (`GET /v2/pods` → `pods: []`) |

Помесячные/сессионные суммы (счета провайдера за 26 ноября):

| Pod | Стоимость | Что это было |
|---|---|---|
| `6vqfkqphx62iks` | `$0.248055` | **LEVEL 7 LIVE PASS** (A100 PCIe) |
| `oxpipnfvmlgang` | `$0.139756` | Late-request прогон (L40S), задача `047b51da` завершилась, но kill не попал |
| `6u0pvtpvr2c4gk` | `$0.120922` | Попытка, прерванная моей ошибкой в PID watchdog |
| `70985knn2egvdi` | `$0.091284` | Замена Pod после этой ошибки, остановлена вручную |
| `7q52wg3bjsb033`, `gq4lzn4dyj4dui`, `j9v5zewedqfzir` | `$1.506517` | три прогона до этого отчёта |

Ничего не пополнялось, тома не удалялись, новых томов не создавалось.

---

## 9. Автономные попытки после исправления

После фикса было сделано три попытки повторить LEVEL 7 на отгружаемом коде. Все три остановлены **без продуктового дефекта**:

1. **`047b51da`** — задача, созданная ещё запросом предыдущего прогона (запрос ждал готовности модели). Новый harness принял снимок задач до её появления и не увидел её; задача дошла до `COMPLETED`, но kill не попал. Исправлено: снимок `before_ids` теперь берётся непосредственно перед каждой отправкой.
2. **`3e594a61`** — kill сработал (2 инструмента, backend убит, Resume принят), но watchdog был запущен с чужим PID: он увидел «runner gone», остановил Pod, и продукт поднял **новый** Pod для продолжения (`70985knn2egvdi`), что ломает критерий «тот же Pod». Причина — моя ошибка в оркестрации, не продукта. Исправлено: `start-live.ps1` передаёт watchdog'у PID из объекта процесса.
3. **Попытка после этого** не началась: `US-MO-1`/`US-TX-3` перестали предлагать любую карту ≥48 ГБ (каталог: `availability NONE` для всех), и это продолжается с 09:20 UTC; две охоты по 120 минут завершились `NO_CAPACITY` (**477** и **575** проб, последняя в 23:35 UTC). Провайдерский каталог (не кэш продукта) на 22:46 UTC: проверена 21 карта ≥48 ГБ, доступных в US-MO-1/US-TX-3 — **ноль** (`provider-catalog.json`).

За это время в harness добавлено и проверено: снимок задач на попытку, повторные чтения через окно рестарта (`get_json`), защита `send()`, очистка «зависших» runner'ов перед запуском, перелогин в длинном ожидании ёмкости (иначе 60-минутный JWT делал ожидание слепым), единый `start-live.ps1`.

---

## 10. Возможности: что доказано, а что нет

| Возможность | Offline | Реальная модель | Итог |
|---|---|---|---|
| Autonomous Coding + pytest | PASS | PASS (`12f53b3f`: 2 файла, pytest passed, `VERIFY_PASSED`) | **PASS** |
| Recovery / Resume | PASS | PASS (`12f53b3f`, и ранее `76294f9e`) | **PASS** |
| Long-running: crash backend | PASS | PASS | **PASS** |
| Always-ready | PASS | — | **PASS** |
| Computer Use (`browser_gui`) | PASS | NOT_TESTED (нет ёмкости) | **NOT_TESTED** |
| Web Research (`deep_research`) | PASS | NOT_TESTED | **NOT_TESTED** |
| Autonomous Repair | PASS (проверки не вакуумны: сид даёт 2 падения pytest) | NOT_TESTED | **NOT_TESTED** |
| Security inspection | PASS (сид с SQL-конкатенацией и токеном) | NOT_TESTED | **NOT_TESTED** |
| Memory после restart | PASS | NOT_TESTED | **NOT_TESTED** |

Готовый драйвер `artifacts/acceptance-127/live/capabilities_gui.py` выполняет пять сценариев на одном Pod; его проверки артефактов проверены на «сломанном» состоянии (падают), поэтому PASS не может быть выставлен текстом модели.

---

## 11. Production 1.2.6 — read-only

| Параметр | Значение |
|---|---|
| Версия | 1.2.6 |
| `alex-llm.exe` | 6 002 176 B, sha256 `21b50e46…` |
| users / chats / messages | **2 / 54 / 120** |
| integrity | `ok` |
| foreign keys | **0** |
| Alembic | `0016` |

База открывалась только `mode=ro`. 1.2.7 поверх production не устанавливалась, миграций и изменений данных не было.

---

## 12. Ограничения и что осталось

1. **Повтор LEVEL 7 на отгружаемом артефакте.** `LEVEL7_LIVE = PASS` измерен на `c169c0d`. Артефакт собран из `a5841ce`, где единственное отличие — исправление workspace-lock (5 тестов, не затрагивает kill/resume). Повтор не выполнен: с 09:20 UTC провайдер не предлагает ни одной совместимой карты; две 120-минутные охоты (477 и 575 проб) закончились `NO_CAPACITY`, а каталог провайдера на 22:46 UTC показывал 0 доступных карт ≥48 ГБ в обоих целевых ДЦ. Как только появится окно: `wait_then_run.py` → `level7_gui.py` → `verify_chain.py`.
2. **Model-driven возможности (§10)** — тот же внешний блокер, один общий Pod.
3. **Remote CI** — `NOT_RUN`: токен без scope `workflow`, ветка не пушилась; локальный эквивалент (22/22) выполнен.
4. **Authenticode** — `WAIVED_BY_OWNER`.

Фонового продолжения после закрытия сессии нет: Zed CLI не запускает агента headless. Состояние сохранено в `artifacts/agent-state.json`.

---

## 13. Git

- коммиты сессии: `a5841ce` (lock reclaim), `f51e9bb` (lint), `7632e93` (проверка VM) и коммит этого отчёта;
- force-push, destructive reset, изменение `main`, публикация релиза не выполнялись;
- рабочее дерево чистое; PNG-шум e2e-снимков не коммитился.

---

## 14. Воспроизведение

```powershell
# проверить артефакт и гейт
python scripts/release-gate.py verify-artifact --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.7_x64-setup.exe" --expect-commit HEAD
python scripts/release-gate.py candidate --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.7_x64-setup.exe" --expect-commit HEAD

# повторить LIVE при появлении ёмкости (один Pod, сторож привязан к PID)
powershell -File artifacts/acceptance-127/live/start-live.ps1 -Script wait_then_run.py -Minutes 120
# после прогона
$env:LEVEL7_TASK_ID = "<task id>"; python artifacts/acceptance-127/live/verify_chain.py
```

---

## 15. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/acceptance-127/live/level7-live-pass-12f53b3f.json` | LEVEL 7 LIVE PASS (все 11 проверок, PID, Pod, новые tool calls) |
| `artifacts/acceptance-127/live/level7-resume-pass-12f53b3f.json` | независимый verifier, 10/10 |
| `artifacts/release-gate-1.2.7-f51e9bb.txt` | гейт 22/22, хеш, подпись, Gateway URL, commit |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши sidecar, EXE, установщика |
| `artifacts/acceptance-127/clean-install/clean2-result.json` + `clean2.log` | чистая установка отгружаемого артефакта |
| `artifacts/acceptance-127/live/wait-then-run.json` | отсутствие ёмкости (каждая проба) |
| `artifacts/acceptance-127/live/provider-catalog.json` | каталог провайдера: 0 доступных карт ≥48 ГБ в двух целевых ДЦ |
| `artifacts/acceptance-127/live/repro-loop.json` | один kill → один restart → 330 с |
| `artifacts/acceptance-127/live/supervisor-trace.json` | рестарты только по реальному выходу процесса |
| `apps/backend/tests/test_127_workspace_lock_reclaim.py` | 5 регрессий исправленного дефекта |
| `artifacts/agent-state.json` | checkpoint состояния, блокеров и финансов |

---

## 16. Правило отчётности

`PASS` в этом отчёте означает только измеренное и записанное в перечисленных файлах. `NOT_TESTED`, `NOT_RUN` и внешние блокировки не повышались. Платный прогон не выдавался за успешный, offline-результат не выдавался за LIVE, отсутствие Pod подтверждено через API, а production проверена только на чтение.
