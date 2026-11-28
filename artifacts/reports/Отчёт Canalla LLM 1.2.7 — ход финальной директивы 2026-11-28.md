# Отчёт Canalla LLM 1.2.7 — ход финальной директивы (нативная приёмка)

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop |
| Версия | 1.2.7 (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на момент отчёта | `4825785da9332f96321574c8a90b42338ed8b37d` |
| Продуктовый коммит | `e40c3737b8d9bb3e9d110f8318837bb6107a2fbf` («Pin down startup phases and the sidecar kill-on-close guarantee») |
| Артефакт | `Canalla LLM_1.2.7_x64-setup.exe`, 95 317 323 B |
| SHA-256 артефакта | `94ce9ddfdd3c321df184867645b4545f96af8a99c6648e2a41bd270d26de5bc1` |
| Sidecar | `alex-backend.exe`, sha256 `717702a5a2ec646506eb7b177e2e8f5ed8c773557fab0e1f763685d773095e10` |
| Desktop EXE сборки | `target/release/alex-llm.exe`, sha256 `294f157e93d55264ce99696002f4fc2232aa55c059b4b4da69bdc2de241bbb06` |
| Updater key | `9B328EFF111D1FB2` (minisign, проверен) |
| Authenticode | `WAIVED_BY_OWNER` |
| Дата отчёта | 2026-11-28, 22:56 (+09:00) / 13:56 UTC |
| Статус директивы | **В РАБОТЕ**: `RELEASE_CANDIDATE_READY` не заявлен, production не изменена |
| VM | `VM INTERACTIONS DURING THIS DIRECTIVE = 0`, `VM TESTING = EXCLUDED BY OWNER` |

## 2. Краткое резюме

С момента последнего отчёта работа шла по двум направлениям: **бесплатная инженерная
приёмка** и **подготовка к платному LIVE**, при жёстком запрете на любые виртуальные машины
(ни одного обращения к VirtualBox/Hyper-V/VMware за директиву).

Закрыто и подтверждено фактическими прогонами:

- полный **release gate на отгружаемом установщике — 22/22 PASS, 0 FAIL, 0 BLOCKED**;
- **Playwright 28/28** на текущем дереве;
- **нативная (не VM) приёмка force-kill → relaunch: `HOST_RELAUNCH_PASS`** с освобождением
  порта, завершением sidecar за 0.1 с и повторным запуском за 7 с;
- **репетиция миграции на копии production: `PASS`** — `0016 → 0018`, 120 сообщений и
  54 чата совпали построчно, integrity ok, FK 0, повторный старт не мигрирует повторно;
- **точка отката 1.2.6 создана и проверена** (данные + программа + manifest с хэшами);
- восстановлен и перепроверен **read-only baseline production**: 2 пользователя, 54 чата,
  120 сообщений, 30 задач, integrity ok, FK 0, alembic **0016** — production не тронута;
- **RunPod: 0 Pod, расход GPU за сутки $0.000000**, баланс $6.3083564382 (историческая
  величина на 11:21 UTC), действующие Network Volumes не изменялись.

Не закрыто и честно остаётся открытым:

- **LEVEL 7 LIVE на финальном коде — NOT_TESTED** (внешний блокер ёмкости GPU + открытый
  дефект запуска live-staging);
- **model-driven приёмка возможностей (Computer Use, Research, Repair, Memory, Security) —
  NOT_TESTED** по той же причине;
- **нативная приёмка разрешений в реальном окне — IN_PROGRESS**: найден и локализован разрыв
  (панель не показывает run, созданный вне текущего stream-турна);
- **чистая установка финального установщика на этом же хосте — NOT_TESTED осознанно**:
  установщик использует общий HKCU application id, поэтому вторая установка в том же
  пользовательском контексте перезаписала бы production-запись; проверка перенесена на
  контролируемый rollout с готовым откатом (VM исключена владельцем);
- **production rollout не выполнялся** — предусловия GO не выполнены;
- **публикация — NOT_RUN** (нет workflow-scope у токена; локальная сборка за публикацию не
  выдаётся).

## 3. Что было поручено

Единая директива владельца: довести существующий продукт до реально установленного,
работающего и проверенного релиза 1.2.7 с сохранением всех пользовательских данных, при
абсолютном запрете на виртуализацию, с обязательным контролируемым обновлением production
после выполнения всех условий GO. Конечная цель — `RELEASED_VERIFIED` либо разделение
статусов на `LOCAL_RELEASE_VERIFIED` + `PUBLICATION_BLOCKED_EXTERNAL`, но только после
фактического результата.

Отдельно в текущем сообщении: «создай полный отчёт того, что успел сделать по прошлому
промпту, на рабочем столе» и «продолжай то, что делал».

## 4. Что сделано (требование → результат → доказательство)

### 4.1 Восстановление фактического состояния

| Требование | Результат | Доказательство |
|---|---|---|
| Не доверять старым HEAD | Подтверждены ветка, HEAD `4825785`, продуктовый `e40c373` | `git rev-parse`, `git log --oneline -12` |
| Проверить артефакт | Установщик 95 317 323 B, sha256 `94ce9ddf…` — совпал с директивой | пересчёт SHA-256 |
| Проверить sidecar | `717702a5…` | пересчёт SHA-256 |
| Проверить EXE сборки | `294f157e…` (обе сборки 19:27, один build) | mtime + SHA-256 |
| Production baseline | 2 users / 54 chats / 120 messages / 30 tasks / alembic 0016 / integrity ok / FK 0 | `artifacts/acceptance-127/production-baseline.py` (read-only `mode=ro`) |
| Процессы | В момент проверки работали только staging-процессы из `%TEMP%\canalla-127-stage` | `process-paths.ps1`: pid 6460 (stage `alex-llm.exe`), pid 7416/9060 (`app.runtime_entry`), pid 11856 (`alex-host-loop`) |

### 4.2 Полный release gate на отгружаемом установщике

Требование: полный набор проверок на финальном артефакте, без отключения тестов.

Результат: **22 шага, 0 FAIL, 0 BLOCKED, `RELEASE GATE: PASS`**.

Доказательство: `artifacts/release-gate-1.2.7-e40c373.txt`. Все шаги PASS:

- `ruff.backend`, `ruff.format.backend`, `pytest.backend`;
- `ruff.gateway`, `pytest.gateway`;
- `frontend.vitest`, `frontend.tsc`, `frontend.prettier`, `frontend.vite`;
- `rust.check`, `rust.test`, `frontend.playwright`;
- `sidecar.stamp`, `packaged.gateway_url`;
- `artifact.exists`, `.name`, `.sha256` = `94ce9ddf…`, `.key_identity` = `9B328EFF111D1FB2`,
  `.signature_verifies` (Ed25519 over BLAKE2b-512), `.signed_name`, `.gateway_url`
  (`https://gateway.12testers.store` найден в `alex-llm.exe`), `.commit`.

Шаг `artifact.commit` сообщает: `HEAD 4825785 != e40c373`, но с момента сборки изменились
только непакетируемые пути (артефакт, evidence, скриншоты) — это ожидаемое и корректное
поведение проверки, она сравнивает упакованные пути, а не сырой HEAD.

### 4.3 Playwright на текущем дереве

Требование: актуальный браузерный прогон, а не исторический.

Результат: **28/28 passed** (отдельный `npx playwright test` в `apps/desktop`, ~3.9 мин),
и повторно внутри release gate (`frontend.playwright` PASS).

### 4.4 Нативная приёмка force-kill → relaunch (без VM)

Требование: закрыть `VM force-kill relaunch = NOT_PROVEN` заменой на релевантную
native-host приёмку, не объявляя неисполненный тест успешным.

Результат: **`HOST_RELAUNCH_PASS`**. На реальном Windows-хосте, с отдельным staging
data root и отдельной идентичностью устройства:

- база на `0017`, запуск → `/health` здоровый за ~10 с;
- принудительное завершение Desktop: sidecar исчез за **0.1 с**, порт освободился;
- повторный запуск → `/health` за **7 с**, миграция только один раз (`0017 → 0018`,
  pre-upgrade backup создан);
- третий запуск → **7 с**, повторной миграции нет;
- в data root остались 4 файла резервных копий.

Доказательство: `artifacts/acceptance-127/clean-install/host-relaunch.log` (маркеры
`startup_phase=…`, `migration_ok`, `HOST_RELAUNCH_PASS`), harness
`artifacts/acceptance-127/clean-install/host-relaunch.ps1`.

### 4.5 Репетиция миграции `0016 → 0018` на копии production

Требование: проверить миграцию и сохранность данных на копии, не трогая оригинал.

Результат: **PASS**, `artifacts/acceptance-127/migration-rehearsal.json`:

- исходник: `%LOCALAPPDATA%\Alex LLM\data\alex.db`, 5 939 200 B, sha256 снимка
  `5a4c3e7fefe5e1e4ac2461e8c793c527f5ce65515fe700426a576fc046eebcac`;
- baseline: users 2, chats 54, messages 120, projects 1, memories 2, tasks 30,
  integrity ok, FK 0, alembic 0016, 31 таблица;
- после старта sidecar `717702a5…`: alembic **0018**, 32 таблицы, те же counts,
  **120 сообщений и 54 чата идентичны построчно**;
- `migration record`: `0016 → 0018`, `result: ok`, pre-upgrade backup
  `20261128T104928Z-pre_upgrade`;
- второй старт: повторной миграции нет, данные те же.

### 4.6 Точка отката 1.2.6

Требование: подготовить и проверить откат.

Результат: создана **локально (не в Git)**: `%LOCALAPPDATA%\Alex LLM\rollback-1.2.6\20261128T105003Z\`:

- `data/alex.db` — 5 939 200 B, sha256 `5a4c3e7f…`, проверенные counts 2/54/120/30,
  integrity ok, FK 0, alembic 0016;
- `program/` — копия установленной 1.2.6, `exe_sha256 = 21b50e46…`;
- `manifest.json` — с пометкой `contains_secrets: false` (credentials в Credential Manager
  сознательно не экспортируются) и запретом коммитить каталог в Git.

### 4.7 Финансы RunPod и ёмкость GPU

Требование: свежий баланс, 0 Pod, соблюдение политики ≤ $2.19/ч, один Pod, только
существующие тома, без пополнений.

Результат (`artifacts/finance-state.json`, read-only):

- баланс **$6.3083564382** (11:21 UTC), резерв отменён владельцем (`0.00`);
- **`pods_active: 0`, `pods: []`**, расход GPU за сутки **$0.000000**;
- storage: 2 тома по 50 GB, ~$0.009722/ч (~$0.2333/сутки), 30-дневные записи $7.1069;
- максимум часов при разрешённом потолке: 2.88 ч при $2.19/ч.

Ёмкость (исторические замеры этой сессии, read-only):

- US-TX-3 (`uwgeaie5b0`) — `gpu_unavailable`;
- US-MO-1 (`y92bt25ru8`) — L40S **$1.09/ч** появлялась короткими окнами
  (11:18:48Z, 11:21:38Z), между окнами доступна только H100 $4.39/ч — выше потолка;
- ни одного Pod не создано, деньги не тратились.

### 4.8 Ремонт harness-скриптов (найдено и исправлено)

| Дефект | Исправление | Файл |
|---|---|---|
| `-Live` переиспользовал старый dev-backend: фильтр остановки не ловил `app.runtime_entry`, порт 8000 оставался за прежним процессом | `Stop-Stage` теперь останавливает и `python.exe` с `app\.runtime_entry`; `$repo` вычисляется из `$PSScriptRoot`; абсолютный путь к venv | `artifacts/acceptance-127/staging/launch-stage.ps1` |
| `auto_live.py` запускал staging с неверным `cwd`, из-за чего venv не находился и backend не поднимался | запуск с `cwd=str(REPO)` | `artifacts/acceptance-127/live/auto_live.py` |
| Не было детерминированной остановки staging | новый `stop-all.ps1` + печать `PORT8000_LISTENING` | `artifacts/acceptance-127/staging/stop-all.ps1` |
| Не было детерминированного подъёма device host для проверки разрешений | новый `start-e2e-host.ps1` (изолированные `ALEX_DEVICE_DIR`, `ALEX_DEVICE_CREDENTIAL_TARGET='Canalla LLM/staging/127'`) | `artifacts/acceptance-127/staging/start-e2e-host.ps1` |
| Не было нативного E2E-сценария цепочки разрешений в реальном окне | новый `permissions_e2e_host.py` (Playwright over CDP на настоящем Tauri-окне) | `artifacts/acceptance-127/live/permissions_e2e_host.py` |

Проверено: device host действительно онлайн (`aa53014a-afd2-4816-892f-7e129f2c337c`).

### 4.9 Что показала нативная проверка разрешений (открытый пункт)

Сценарий `permissions_e2e_host.py` (allow-once → remember → no-dialog → revoke → cancel)
**не дошёл до PASS**. Диагностировано два разных дефекта:

1. **Исправлено в harness**: гонка загрузки окна — проверка формы логина выполнялась до
   того, как окно восстанавливало сессию. Теперь ожидание `ai-connection` и уникальный
   заголовок чата. После исправления чат корректно выбирается в окне.
2. **Локализовано, не исправлено**: после `POST /tools/execute`, созданного вне текущего
   stream-турна, run существует по API (`wait_run()` находит `waiting_confirmation`), но
   **диалог в окне не появляется**. Причина по коду: `ToolActivity` опрашивает
   `/tools/runs` только когда `open.length > 0` (т.е. диалог уже показан) либо идёт
   подтверждение — `apps/desktop/src/components/ToolActivity.tsx:342`. Если run создан
   backend-ом (авто-продолжение припаркованной задачи, восстановление после restartа),
   окно о нём не узнает, пока пользователь не пере-откроет чат (`select()` перечитывает
   runs). Это реальный продуктовый разрыв: задача может остаться в `WAITING_CONFIRMATION`
   без видимого запроса.

Скриншот состояния: `artifacts/acceptance-127/live/permissions-e2e-host.png`.

### 4.10 Дефект запуска live-staging (открытый)

`artifacts/acceptance-127/live/auto-live.log`: два окна GO (L40S $1.09/ч, 11:18:48Z и
11:21:38Z) → `stage relaunch rc=0 launched mode=live` → **`staging never became healthy;
backing off`** (по 2 минуты ожидания). Pod при этом **не создавался** (деньги не тратились),
но окно ёмкости было упущено. Причина не доказана; наиболее вероятные факторы — гонка с
прежним dev-backend на порту 8000 и запуск с неверным `cwd` (оба исправлены в 4.8, но
исправление после этого запуска **не перепроверено**).

## 5. Факты об артефактах и хэши

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 317 323 B | `94ce9ddfdd3c321df184867645b4545f96af8a99c6648e2a41bd270d26de5bc1` |
| `apps/desktop/src-tauri/sidecar/alex-backend/alex-backend.exe` | — | `717702a5a2ec646506eb7b177e2e8f5ed8c773557fab0e1f763685d773095e10` |
| `apps/desktop/src-tauri/target/release/alex-llm.exe` | 6 050 816 B | `294f157e93d55264ce99696002f4fc2232aa55c059b4b4da69bdc2de241bbb06` |
| staged `%TEMP%\canalla-127-stage\alex-llm.exe` | 6 050 816 B | `294f157e…` (тот же build 19:27) |
| Установленная 1.2.6 `alex-llm.exe` | — | `21b50e462156b9f109303623e4c67225d4e44daad981d8f439a83d16c8cafaf1` |
| Снимок production DB (rollback/rehearsal) | 5 939 200 B | `5a4c3e7fefe5e1e4ac2461e8c793c527f5ce65515fe700426a576fc046eebcac` |

Установщик подписан minisign ключом `9B328EFF111D1FB2`; подпись проверена gate-шагом
`artifact.signature_verifies`. Authenticode отсутствует по решению владельца
(`WAIVED_BY_OWNER`) и релиз не блокирует.

## 6. Проверки с реальными числами

| Проверка | Число / результат | Источник |
|---|---|---|
| Release gate (установщик) | **22 шага, 0 FAIL, 0 BLOCKED** | `artifacts/release-gate-1.2.7-e40c373.txt` |
| Playwright | **28/28 passed** | отдельный прогон + gate |
| Host force-kill / relaunch | sidecar −0.1 с, порт свободен, relaunch 7 с, 3 запуска | `clean-install/host-relaunch.log` |
| Миграция на копии | 0016→0018, 120/120 сообщений и 54/54 чатов идентичны, FK 0 | `migration-rehearsal.json` |
| Повторный старт после миграции | миграция не повторяется, данные не меняются | там же |
| Production baseline (read-only) | 2 users / 54 chats / 120 messages / 30 tasks / alembic 0016 / integrity ok / FK 0 / 31 таблица | `production-baseline.py` |
| Rollback point | данные + программа 1.2.6 (`21b50e46…`) + manifest | `rollback-1.2.6\…\manifest.json` |
| RunPod Pods | **0**, `GET /v2/pods == []` | `finance-state.json` |
| GPU-расход за сутки | **$0.000000** | `finance-state.json` |
| Баланс | $6.3083564382 (11:21 UTC, историческая величина) | `finance-state.json` |
| Backend pytest | PASS в gate; количество из журнала сессии — 1311 passed / 4 skipped | gate log + `agent-state.json` |
| Gateway pytest | PASS в gate; 262 passed (журнал сессии) | gate log + `agent-state.json` |
| Rust | PASS в gate; 139 passed, 2 ignored (журнал сессии) | gate log + `agent-state.json` |
| Vitest | PASS в gate; 334 passed (журнал сессии) | gate log + `agent-state.json` |
| Ruff / format / tsc / prettier / vite | PASS | gate log |
| VM-взаимодействия | **0** | по факту работы |

Замечание о честности: в таблице явно разделены результаты, полученные **прогоном в этой
директивe** (gate, Playwright, host-relaunch, миграция, baseline, финансы), и числа из
журнала предыдущей сессии, которые в этот раз повторно не пересчитывались.

## 7. Деньги и инфраструктура

- Действующая политика владельца соблюдена: резерв $8.50 и лимиты $2.00/$5.00/$7.00
  **не восстанавливались**; учтён `reserve_waived_by_owner: true`.
- Жёсткие правила соблюдены: ≤ $2.19/ч, максимум один Pod, только существующие тома
  (`uwgeaie5b0`, `y92bt25ru8`), без пополнения счёта, без отрицательного баланса.
- За директиву **не создано ни одного GPU Pod**, `GET /v2/pods == []`, расход GPU $0.
- Тома не создавались, не удалялись и не изменялись; storage продолжает списываться
  (~$0.0097/ч) — это не расход GPU.
- Watchdog и `golive`/`make_armed` не запускались в платном режиме: не было валидного
  окна ёмкости с подходящей ценой.
- `auto-live` (read-only цикл) запускался, дважды зафиксировал GO по L40S $1.09/ч, но
  staging не поднялся; Pod не создавался. Лог: `artifacts/acceptance-127/live/auto-live.log`.

## 8. Целостность production

Production **не изменялась**:

- установленная версия — 1.2.6, `alembic 0016`;
- 2 пользователя, 54 чата, 120 сообщений, 30 задач, 1 проект, 2 memory;
- `integrity_check = ok`, `foreign_key_check = 0` нарушений;
- приложение 1.2.6 не переустанавливалось, миграции на оригинала не выполнялись;
- ни один секрет не выгружался и не коммитился; Credential Manager не читался в этой
  части работы.

Работающие сейчас процессы относятся только к staging (`%TEMP%\canalla-127-stage`) и не
затрагивают каталог данных production (у staging отдельный `ALEX_DATA_DIR`).

## 9. Честные уровни готовности

| Пункт директивы | Уровень | Причина / блокер |
|---|---|---|
| Release gate на установщике | **PASS** | 22/22, 0 FAIL |
| Playwright | **PASS** | 28/28 |
| Native-host force-kill/relaunch | **PASS** | `HOST_RELAUNCH_PASS` |
| Migration rehearsal на копии | **PASS** | 0016→0018, данные идентичны |
| Rollback point | **PASS** | создан и проверен |
| Целостность production | **PASS (read-only)** | 2/54/120/30, integrity ok, FK 0 |
| Отсутствие платных Pod | **PASS** | 0 Pod, $0 GPU |
| Разрешения в реальном окне | **IN_PROGRESS** | разрыв: run вне stream-турна не виден окну |
| Live-staging запуск | **FAIL (локализован)** | «staging never became healthy» на двух GO |
| LEVEL 7 LIVE на финальном коде | **NOT_TESTED** | `gpu_capacity_unavailable` + дефект live-staging |
| Model-driven возможности (5 сценариев) | **NOT_TESTED** | нет доступной GPU ≤ $2.19/ч |
| Чистая установка финального установщика | **NOT_TESTED (осознанно)** | общий HKCU app id перезаписал бы production; VM исключена |
| Обновление production до 1.2.7 | **NOT_STARTED** | предусловия GO не выполнены |
| Публикация релиза | **NOT_RUN** | нет workflow-scope; локальная сборка не выдаётся за публикацию |
| Итоговый статус | **RELEASE_CANDIDATE_READY (не заявлен)** | до закрытия LIVE и разрешений |

## 10. Найденные и исправленные дефекты (в этой директиве)

1. `launch-stage.ps1`: `Stop-Stage` не останавливал dev-backend (`python -m app.runtime_entry`),
   из-за чего `-Live` мог принять старый backend за свой и не поднять новый.
   **Исправлено**, добавлена печать владельца порта 8000.
2. `auto_live.py`: запуск staging с `cwd=live/` ломал путь к venv → backend не стартовал.
   **Исправлено** (`cwd=str(REPO)`).
3. Отсутствие детерминированного управления staging-процессами и device host.
   **Добавлено**: `stop-all.ps1`, `start-e2e-host.ps1`.
4. Harness разрешений: гонка восстановления UI-сессии после reload.
   **Исправлено** в `permissions_e2e_host.py`.

Продуктовый код в этой части работы **не изменялся** — все перечисленные правки относятся
к acceptance-harness.

## 11. Открытые дефекты и блокеры

| # | Дефект / блокер | Тип | План |
|---|---|---|---|
| 1 | Run, созданный вне stream-турна (авто-продолжение / восстановление), не появляется в окне до повторного открытия чата → возможен «вечный» `WAITING_CONFIRMATION` | **продуктовый** | ограниченный опрос `/tools/runs` для выбранного чата, пока задача нетерминальна и нет активного stream; Vitest + Playwright регрессии; пересборка и повторный gate |
| 2 | `-Live` staging не поднялся в двух окнах GO | harness/среда, причина не доказана | проверить запуск `-Live` **без создания Pod** (health при `llm_ready:false`), с логированием фаз; правки 4.8 уже внесены |
| 3 | Нет доступной GPU ≤ $2.19/ч | **внешний** | read-only мониторинг обоих ДЦ; Pod только в валидном окне |
| 4 | Чистая установка установщика на этом хосте невозможна без риска для production | процедурный | контролируемый rollout с backup и откатом; VM запрещена владельцем |
| 5 | Публикация релиза | внешний | только через авторизованный механизм; иначе `PUBLICATION_BLOCKED_EXTERNAL` |

## 12. Git

Состояние на момент отчёта:

```
4825785 (HEAD -> feature/canalla-1.2.7-overnight) Record the master-directive progress and its evidence
e40c373 Pin down startup phases and the sidecar kill-on-close guarantee   <- продуктовый код артефакта
cb62e47 Point the agent state at the report commit
1ae52b7 Report the final UX and autonomous acceptance
```

Незакоммиченные изменения — только acceptance-harness, evidence и регенерированные
скриншоты Playwright (`docs/screenshots/0.4/*`, `artifacts/acceptance-agent-status/*`),
которые будут откачены перед коммитом. Продуктовый код чистый относительно `e40c373`:
`git status` не содержит изменений в `apps/`.

Секреты и пользовательские данные не добавлены в Git; каталог
`rollback-1.2.6` находится вне репозитория и коммиту не подлежит.

## 13. Что осталось и почему

1. **Закрыть дефект видимости run** (п. 11.1) с регрессиями — это предпосылка и для
   разрешений, и для корректного продолжения припаркованных задач.
2. **Перепроверить `-Live` staging без Pod** и подтвердить `HOST`-путь до LEVEL 7.
3. **Дождаться валидного окна ёмкости** (L40S/A40/A100 ≤ $2.19/ч в US-MO-1 или US-TX-3),
   затем один Pod: LEVEL 7 LIVE на финальном коде и пять model-driven сценариев на том же
   Pod; после — остановка и `GET /v2/pods == []`.
4. **Заморозить код, пересобрать** sidecar/frontend/Rust/NSIS с
   `ALEX_GATEWAY_URL=https://gateway.12testers.store`, подписать, `verify-artifact`,
   полный gate (новый sha256 установщика).
5. **Повторить** read-only baseline + свежий backup + проверка восстановления (если данные
   изменились), репетиция миграции на актуальной копии.
6. **Выполнить контролируемый rollout** только при полном наборе GO-условий, затем
   пост-релизная проверка установленной 1.2.7.
7. **Тег, release notes, SHA256SUMS, minisign**, публикация через авторизованный механизм
   либо `PUBLICATION_BLOCKED_EXTERNAL`.
8. **Один итоговый отчёт** `CANALLA LLM 1.2.7 — FINAL NATIVE RELEASE ACCEPTANCE` (md + html).

Причина остановки именно здесь: два обязательных GO-условия (LIVE на финальном коде и
нативная приёмка разрешений) объективно не выполнены; production при этом не тронута, а
внешний блокер ёмкости GPU зафиксирован типизированно, без имитации PASS.

## 14. Команды воспроизведения

```powershell
# baseline production (read-only)
python artifacts\acceptance-127\production-baseline.py

# процессы и владелец порта 8000
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\process-now.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\process-paths.ps1

# release gate на текущем установщике
python scripts\release-gate.py candidate --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" --expect-commit e40c3737b8d9bb3e9d110f8318837bb6107a2fbf

# нативная приёмка force-kill / relaunch
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\clean-install\host-relaunch.ps1

# репетиция миграции на копии production
python artifacts\acceptance-127\migration-rehearsal.py

# staging: остановить всё, поднять заново, device host
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\staging\stop-all.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\staging\launch-stage.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\staging\start-e2e-host.ps1

# разрешения в реальном окне (нативный хост, без VM)
python artifacts\acceptance-127\live\permissions_e2e_host.py
```

## 15. Индекс доказательств

| Файл | Содержание |
|---|---|
| `artifacts/release-gate-1.2.7-e40c373.txt` | release gate 22/22, хэши и подпись |
| `artifacts/acceptance-127/clean-install/host-relaunch.log` | native-host force-kill / relaunch, `HOST_RELAUNCH_PASS` |
| `artifacts/acceptance-127/clean-install/host-relaunch.ps1` | harness этой проверки |
| `artifacts/acceptance-127/clean-install/clean2-result.json` | историческая VM-приёмка (только как исторический документ; новых VM-взаимодействий не было) |
| `artifacts/acceptance-127/migration-rehearsal.json` | 0016→0018, построчное сравнение, backup, второй старт |
| `artifacts/acceptance-127/production-baseline.py` | read-only baseline production |
| `%LOCALAPPDATA%\Alex LLM\rollback-1.2.6\20261128T105003Z\manifest.json` | точка отката (вне Git) |
| `artifacts/finance-state.json` | баланс, 0 Pod, расход GPU $0, тома |
| `artifacts/acceptance-127/live/auto-live.log` / `auto-live.json` | read-only цикл ёмкости, окна GO и отказ staging |
| `artifacts/acceptance-127/live/permissions-e2e-host.png` | состояние окна на моменте открытого пункта |
| `artifacts/acceptance-127/live/permissions_e2e_host.py` | сценарий нативной приёмки разрешений |
| `artifacts/acceptance-127/staging/launch-stage.ps1` | staging c изолированным data root и CDP |
| `artifacts/acceptance-127/staging/stop-all.ps1` | остановка staging и проверка порта |
| `artifacts/acceptance-127/staging/start-e2e-host.ps1` | device host с изолированной идентичностью |
| `artifacts/acceptance-127/process-now.ps1`, `process-paths.ps1` | процессы и владелец порта |
| `artifacts/agent-state.json` | состояние и история шагов директивы |

## 16. Виртуализация

`VM INTERACTIONS DURING THIS DIRECTIVE = 0`

`VM TESTING = EXCLUDED BY OWNER`

За директиву не запускалась, не открывалась, не опрашивалась и не исправлялась ни одна
виртуальная машина; `VBoxManage`, `clean2.ps1`, `clean6.ps1` не выполнялись. Файлы
`clean2-result.json` и скриншоты `vm-*.png` присутствуют в репозитории как **исторические
документы** прошлых сессий, новых данных из них не извлекалось.

## 17. Правило отчётности

Отчёт составлен по наблюдаемым данным. Ни один `BLOCKED`, `NOT_TESTED` или `UNKNOWN` не
повышен до `PASS`. Секреты, ключи и пользовательские данные в отчёт не включены: только
хэши, идентификаторы, пути и числа. Отчёт положен на Рабочий стол и в
`artifacts/reports/` в форматах Markdown и автономного HTML; копии коммитятся вместе с
остальными evidence.
