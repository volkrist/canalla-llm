# CANALLA LLM 1.2.7 — FINAL NATIVE RELEASE ACCEPTANCE

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop |
| Версия | 1.2.7 (release candidate, артефакт собран и подписан) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на старте директивы | `4825785da9332f96321574c8a90b42338ed8b37d` |
| HEAD на момент отчёта | `6f7e1c021db5757c4e4d508c9cb87629db2859e9` (+ этот отчёт) |
| Продуктовые коммиты | `279145f` — видимость run, созданного backend-ом; `e40c373` — фазы старта и kill-on-close |
| Артефакт | `Canalla LLM_1.2.7_x64-setup.exe`, 95 329 374 B |
| SHA-256 артефакта | `42716e4c4b30f0d39f2aecace2749883f0b9399aa5298d786199873d1c476f52` |
| Desktop EXE артефакта | `cd86b0e3c8b956714da51fd479d2ddb37b0b17028b8bf52db6086c0d51e277a3` |
| Sidecar | `alex-backend.exe`, sha256 `717702a5a2ec646506eb7b177e2e8f5ed8c773557fab0e1f763685d773095e10` |
| Updater key | `9B328EFF111D1FB2` (minisign, подпись проверена) |
| Authenticode | `WAIVED_BY_OWNER` |
| Дата | 2026-11-29, 00:52 (+09:00) / 2026-11-28 15:52 UTC |
| Итоговый статус | **`RELEASE_CANDIDATE_READY`** для артефакта; релиз — **`RELEASE_BLOCKED_EXTERNAL`** (нет GPU-ёмкости ≤ $2.19/ч для LIVE) |
| VM | `VM INTERACTIONS DURING THIS DIRECTIVE = 0` · `VM TESTING = EXCLUDED BY OWNER` |

## 2. Резюме

Директива выполнена в той части, которая не требует платной GPU. Продуктовый код
заморожен на `279145f`, установщик `42716e4c…` собран с
`ALEX_GATEWAY_URL=https://gateway.12testers.store`, подписан production-ключом и прошёл
**полный release gate 22/22 (0 FAIL, 0 BLOCKED)**. Все бесплатные наборы пересчитаны на
финальном дереве: backend **1311 passed / 4 skipped**, gateway **262**, Rust **139
passed / 2 ignored**, Vitest **334**, Playwright **29 тестов PASS**, ruff/format/tsc/prettier/
vite — чисто.

В реальном окне Tauri, на изолированном data root, пройдена цепочка разрешений —
**allow-once, remember, отзыв, trusted workspace** — и автономная задача из 12 инструментов
без единого диалога в доверенном режиме. Найдена и исправлена реальная продуктовая дыра:
run, созданный backend-ом вне потока окна, не появлялся в открытом чате (задача могла
навсегда остаться в `WAITING_CONFIRMATION` без кнопки).

Native-host force-kill/relaunch — **PASS**; миграция на копии production `0016 → 0018` —
**PASS** с построчным сравнением; точка отката обновлена и **проверена восстановлением**.

Не выполнено и не заявляется: **LEVEL 7 LIVE на финальном коде** и пять model-driven
сценариев — единственный блокер внешний, отсутствие подходящей GPU-ёмкости в обоих
дата-центрах (в US-MO-1 доступна только H100 $4.39/ч, потолок $2.19/ч; US-TX-3 без
совместимого стока). Production **не изменялась**: обновление до 1.2.7 запрещено
собственным rollout-гейтом, пока LIVE-доказательства для этого бинарника нет.

## 3. Что было поручено

Одна сквозная директива: довести существующий продукт до реально установленного,
работающего и проверенного релиза 1.2.7 с сохранением данных, без виртуализации, с
обязательным контролируемым обновлением production после выполнения условий GO.
Отдельно: «создай полный отчёт того, что успел сделать, на рабочем столе» и «продолжай».

## 4. Что сделано (требование → результат → доказательство)

### 4.1 Восстановление состояния и артефакт

| Требование | Результат | Доказательство |
|---|---|---|
| Не доверять старым HEAD | Ветка и история подтверждены; продуктовый код `e40c373`, затем `279145f` | `git log` |
| Проверить установщик | `94ce9ddf…` на старте → после фикса пересобран в `42716e4c…` | пересчёт SHA-256 |
| Проверить sidecar | `717702a5…`, source_digest `dffb5ef5…`, 168 файлов | `build-stamp.json` |
| Production baseline | 2 users / 54 chats / 120 messages / 30 tasks / 1 project / 2 memories / alembic 0016 / integrity ok / FK 0 | `artifacts/acceptance-127/production-baseline.py` |
| Процессы | Production не запущена; работают только staging-процессы из `%TEMP%\canalla-127-stage` | `process-paths.ps1` |

### 4.2 Release gate и полный набор тестов

Требование: полный набор проверок на финальном артефакте, без отключения тестов.

Результат: **`RELEASE GATE: PASS`, 22 шага, 0 FAIL, 0 BLOCKED** на установщике
`42716e4c…`, собранном из `279145f`. Лог: `artifacts/release-gate-1.2.7-279145f.txt`.

| Проверка | Результат (свежий прогон) |
|---|---|
| Backend pytest | **1311 passed, 4 skipped** (690.57 s) |
| Gateway pytest | **262 passed** (68.32 s) |
| Rust | **41 + 82 + 16 = 139 passed**, 2 ignored |
| Vitest | **334 passed** (30 файлов) |
| Playwright | **29 тестов** в 13 файлах, PASS в gate |
| ruff / ruff format / tsc / prettier / vite | PASS |
| sidecar.stamp | PASS |
| packaged.gateway_url | PASS (`https://gateway.12testers.store` в `alex-llm.exe`) |
| artifact.sha256 / key_identity / signature_verifies / signed_name | PASS (`9B328EFF111D1FB2`, Ed25519 over BLAKE2b-512) |
| artifact.commit | PASS (изменились только непакетируемые пути) |

Замечание: гейт нужно запускать интерпретатором `apps/backend/.venv` (`--python`); системный
Python 3.14 не содержит ruff и несовместим с установленным FastAPI. Первый прогон по этой
причине дал 5 FAIL и был повторён корректно — цифры выше из успешного прогона.

### 4.3 Продуктовый дефект: run, созданный backend-ом, не доходил до окна

**Найдено:** `ToolActivity` опрашивал `/tools/runs` только когда диалог уже на экране.
Задача, возобновлённая backend-ом после approval (или восстановленная после restartа),
создавала следующий run без потока окна — панель о нём не узнавала, задача ждала в
`WAITING_CONFIRMATION` без кнопки. Это ровно тот «вечный WAITING_APPROVAL», который
директива запрещает.

**Исправление:** `useChat` перечитывает `/tools/runs` каждые 5 с для открытого чата
(только видимое окно, не во время живого stream, неизменившийся payload пропускается).
Регрессия: `e2e/permissions.spec.ts` — «a run the backend creates later still reaches the
open chat». Доказательство: `279145f`, Playwright PASS.

### 4.4 Разрешения в реальном окне (native host, без VM)

Два harness-а на **собранном бинарнике артефакта** (`cd86b0e3…`), изолированные data root,
workspace, устройство и credential target.

**`permissions-e2e-host.json` — PASS:**

1. `write_file` паркуется, панель узнаёт о run сама, «Разрешить один раз» закрывает диалог,
   инструмент выполняется, файл реально записан;
2. remember на run без workspace: инструмент выполняется, правило **не** сохраняется, UI
   честно пишет «Правило не сохранено: у действия нет рабочего пространства»;
3. следующий вызов снова спрашивает (никакого незаметного расширения полномочий);
4. «Отмена» ничего не пишет на диск.

**`permissions-task-e2e.json` — PASS** (реальные задачи, настоящие инструменты, настоящий
pytest, детерминированная модель стенда):

| Задача | Что проверено | Результат |
|---|---|---|
| A | первый `create_directory` и первый `write_file` — allow+remember, дальше без диалогов | COMPLETED, по одному диалогу на инструмент |
| Правило | user + workspace + tool | `write_file`, `create_directory` с точным workspace |
| B | новый чат, тот же workspace | COMPLETED, **ни одного** диалога для этих инструментов |
| C | после `DELETE /tools/permissions` | диалоги вернулись, COMPLETED |
| D | trusted workspace + trusted computer mode | COMPLETED, **12 tool calls, 0 диалогов** |

Отмечено честно: один первый `send` после reload был прерван в первые ~450 мс (окно ещё
доигрывало восстановление) — продукт корректно оставил задачу `INTERRUPTED` и resumable;
harness теперь даёт окну устояться и фиксирует такой случай отдельным полем.

### 4.5 Найдено в harness, не в продукте: два исполнителя на одно устройство

`host_result_unknown` возникал потому, что рядом с собственной службой Computer окна
работал второй `alex-host-loop.exe` с **тем же** device credential: два цикла забирали один
job, второй честно отвечал «unknown», настоящий результат терялся. Остановка лишнего цикла
сделала все задачи завершёнными. Это ошибка приёмки, а не продукта; зафиксирована в
`docs/AI-HANDOFF.md`, staging больше не поднимает второй цикл.

### 4.6 Force-kill / relaunch и live-staging

- **Native-host force-kill/relaunch: `HOST_RELAUNCH_PASS`** — healthy ~10 с, sidecar исчез за
  0.1 с, порт свободен, повторный запуск 7 с, третий запуск 7 с, миграция один раз, 4 файла
  backup (`artifacts/acceptance-127/clean-install/host-relaunch.log`).
- **`-Live` staging: PASS за 7.6 с** (`staging/live-start-check.json`), Pod не создавался,
  `pods_active = 0`. Причина прошлых «staging never became healthy» — старый dev-backend на
  порту 8000 и запуск из неверного `cwd`; оба исправлены (`Stop-Stage` теперь останавливает
  и `python -m app.runtime_entry`; `auto_live.py` запускает launcher из корня репозитория).

### 4.7 Миграция, backup, откат

- **Репетиция `0016 → 0018` на копии production: PASS** — 120/120 сообщений и 54/54 чатов
  идентичны построчно, 2 пользователя, 30 задач, 1 проект, 2 memory, integrity ok, FK 0,
  повторный старт не мигрирует
  (`artifacts/acceptance-127/migration-rehearsal.json`).
- **Свежая точка отката** `20261128T153124Z`: снимок через SQLite online backup API,
  sha256 `5ebc948e…`, проверенные counts, копия программы 1.2.6 (`21b50e46…`).
- **Проверка восстановления: PASS** — снимок скопирован в отдельный каталог, открыт, counts
  совпали, integrity ok, FK 0, alembic 0016 (`rollback-restore-check.json`).
- Production не мигрировалась и не переустанавливалась.

### 4.8 Rollout-гейт

`artifacts/acceptance-127/rollout-1.2.7.ps1 -Check` — read-only проверка всех условий GO.
Текущий результат: **BLOCKED**, ровно по трём пунктам:

```
NO live.binary_matches_artifact — stage= artifact=cd86b0e3…
NO live.level7                 — verdict=FAIL fresh=False (это файл прошлой сборки)
NO live.capabilities           — missing
```

Остальные 10 предусловий — OK (хэш установщика, точка отката и копия программы, целостность,
FK, alembic, диск 44.2 GB, 0 Pod). Скрипт `-Apply` откажется запускаться при BLOCKED и
остановит только процессы из каталога продукта (или staging), никогда по имени.

## 5. Артефакты и хэши

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 329 374 B | `42716e4c4b30f0d39f2aecace2749883f0b9399aa5298d786199873d1c476f52` |
| `target/release/alex-llm.exe` | 6 050 816 B | `cd86b0e3c8b956714da51fd479d2ddb37b0b17028b8bf52db6086c0d51e277a3` |
| `sidecar/alex-backend/alex-backend.exe` | — | `717702a5a2ec646506eb7b177e2e8f5ed8c773557fab0e1f763685d773095e10` |
| Установленная 1.2.6 | — | `21b50e462156b9f109303623e4c67225d4e44daad981d8f439a83d16c8cafaf1` |
| Снимок production (новый) | 5 939 200 B | `5ebc948e4f61e4646e880c50c21b89b6a8412559c627b9c4e608333b8660ec56` |
| Снимок production (первый) | 5 939 200 B | `5a4c3e7fefe5e1e4ac2461e8c793c527f5ce65515fe700426a576fc046eebcac` |

Установщик подписан minisign ключом `9B328EFF111D1FB2`; Authenticode отсутствует по решению
владельца и релиз не блокирует.

## 6. Деньги и инфраструктура

- Баланс RunPod на 15:32Z: **$6.2694675494**; `pods_active = 0`; `GET /v2/pods = []`;
  расход GPU за сутки **$0.000000**.
- Политика соблюдена: резерв $8.50 и лимиты $2/$5/$7 **не восстанавливались**; потолок
  **$2.19/ч**, максимум один Pod, только существующие тома (`y92bt25ru8`, `uwgeaie5b0`),
  без пополнения и без отрицательного баланса.
- Ёмкость: в US-MO-1 нет ни одного bookable-кандидата ≤ $2.19/ч (наблюдения до 15:39Z:
  только H100 $4.39/ч; L40S $1.09/ч появлялась короткими окнами в прошлой сессии); US-TX-3 —
  без совместимого стока. Целевой ДЦ — US-MO-1, потому что именно там доказано размещение
  модели `orcarouter-qwen38-27b-q5km` на томе `y92bt25ru8`.
- Read-only монитор `run-auto-live.ps1 -Minutes 180` запущен (pid 6172, лог
  `artifacts/acceptance-127/live/auto-live.log`): опрашивает оба гейта каждые 15 с и при GO
  сам поднимает `-Live` staging и LEVEL 7 с watchdog. На момент отчёта — 38 проходов, GO не было.

## 7. Целостность production

Production **не изменялась**:

- установлена 1.2.6, alembic **0016**;
- 2 пользователя, 54 чата, 120 сообщений, 30 задач, 1 проект, 2 memory;
- последнее сообщение — 2026-11-12; `integrity_check = ok`, `foreign_key_check = 0`;
- приложение 1.2.6 не переустанавливалось, миграции на оригинале не выполнялись;
- секреты не выгружались: Credential Manager не читался в этой части, в отчёт попадают только
  хэши, id и пути.

## 8. Честные уровни готовности

| Пункт директивы | Уровень | Причина |
|---|---|---|
| Инженерная работа, не требующая модели | **PASS** | gate 22/22, все наборы зелёные |
| Артефакт собран, подписан, проверен | **PASS** | `42716e4c…`, verify-artifact 8/8 |
| Native-host force-kill/relaunch | **PASS** | `HOST_RELAUNCH_PASS` |
| Разрешения: allow-once/remember/revoke/trusted | **PASS** | оба harness-а на бинарнике артефакта |
| Автономия: 12 действий без диалогов | **PASS** | задача D |
| Миграция на копии | **PASS** | 0016→0018, построчно |
| Backup и восстановимость отката | **PASS** | новый снимок + restore check |
| Платная LIVE-приёмка на финальном коде | **NOT_TESTED** | `gpu_capacity_unavailable` |
| Computer Use / Research / Repair / Memory / Security (model-driven) | **NOT_TESTED** | та же причина |
| Чистая установка финального установщика на этом хосте | **NOT_TESTED (осознанно)** | общий HKCU app id перезаписал бы production; делается в rollout с откатом |
| Обновление production до 1.2.7 | **NOT_STARTED** | rollout-гейт BLOCKED |
| Публикация релиза | **NOT_RUN** | нет workflow-scope; локальная сборка за публикацию не выдаётся |
| Итог | **`RELEASE_CANDIDATE_READY` + `RELEASE_BLOCKED_EXTERNAL`** | единственный блокер — внешняя ёмкость GPU |

## 9. Дефекты, найденные и исправленные

1. **Продуктовый:** run, созданный backend-ом, не появлялся в открытом чате → возможный
   вечный `WAITING_CONFIRMATION`. Исправлено ограниченным перечитыванием `/tools/runs`;
   регрессия в Playwright.
2. **Harness:** `launch-stage.ps1` не останавливал dev-backend `python -m app.runtime_entry`,
   `auto_live.py` запускал staging из неверного `cwd` → `-Live` не поднимался. Исправлено,
   проверено (`live-start-check.json`).
3. **Harness:** второй `alex-host-loop.exe` на том же device credential → `host_result_unknown`.
   Устранено; правило записано в `docs/AI-HANDOFF.md`.
4. **Harness:** жёсткое ожидание `alertdialog` по accessible name могло не совпасть в момент,
   когда окно ещё доигрывало состояние; добавлен CSS-fallback и диагностический дамп.
5. **Процедурный:** release gate, запущенный системным Python 3.14, даёт ложные FAIL;
   зафиксировано в state и документации.

## 10. Git

```
6f7e1c0 Gate the rollout on LIVE evidence for this binary
e7c8604 Document the run re-read and one executor per device
741d1fd Record the final-binary permission acceptance
279145f Show runs the backend created while a chat is open   <- продуктовый код артефакта
4825785 Record the master-directive progress and its evidence (HEAD на старте)
e40c373 Pin down startup phases and the sidecar kill-on-close guarantee
```

Дерево чистое относительно продуктового кода; регенерируемые скриншоты Playwright
(`docs/screenshots/0.4`, `artifacts/acceptance-agent-status`) откатываются и не коммитятся.
Пользовательские данные и секреты в Git отсутствуют; каталог `rollback-1.2.6` — вне
репозитория.

## 11. Что осталось и почему

1. **LEVEL 7 LIVE на `42716e4c…`** — нужен Pod ≤ $2.19/ч; монитор уже запущен.
2. **Пять model-driven сценариев** — на том же Pod сразу после LEVEL 7
   (`start-live.ps1 -Script capabilities_gui.py`), затем остановка Pod и `GET /v2/pods == []`.
3. **Повторный `rollout-1.2.7.ps1 -Check`** должен стать READY: `live-binary.json` совпадёт с
   `cd86b0e3…`, появятся свежие `level7-live.json` и `capabilities-live.json`.
4. **Контролируемый rollout** (`-Apply`): остановка только процессов продукта/staging,
   установка 1.2.7, миграция 0016→0018, `/health`, проверка данных 2/54/120/30, разрешения,
   Gateway, закрытие/повторный запуск.
5. **Пост-релизная проверка установленной 1.2.7** и финальный независимый verifier.
6. **Тег/notes/SHA256SUMS/minisign** и публикация — только через авторизованный механизм,
   иначе `PUBLICATION_BLOCKED_EXTERNAL`.

Причина остановки: два обязательных условия GO — LIVE на финальном коде и model-driven
сценарии — объективно не выполнены из-за внешней ёмкости; production при этом не тронута,
а невыполненные проверки не повышены до PASS.

## 12. Команды воспроизведения

```powershell
# baseline production (read-only) и процессы
python artifacts\acceptance-127\production-baseline.py
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\process-paths.ps1

# release gate (интерпретатор venv обязателен)
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\run-gate.ps1 -Commit 279145f

# артефакт: verify-artifact и подпись
python scripts\release-gate.py verify-artifact --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.7_x64-setup.exe" --expect-commit 279145f
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\live\sign-production.ps1

# нативное окно: staging, fake-модель, разрешения
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\staging\refresh-stage.ps1
python artifacts\acceptance-127\staging\start_fake_detached.py
python artifacts\acceptance-127\live\permissions_e2e_host.py
python artifacts\acceptance-127\live\permissions_task_e2e.py

# миграция, откат, восстановление
python artifacts\acceptance-127\migration-rehearsal.py
python artifacts\acceptance-127\rollback-point.py
python artifacts\acceptance-127\rollback-restore-check.py

# ёмкость и деньги (read-only)
python artifacts\acceptance-127\live\make_armed.py
python artifacts\acceptance-127\live\finance_now.py
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\live\run-auto-live.ps1 -Minutes 180

# готовность к rollout (read-only)
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\rollout-1.2.7.ps1 -Check
```

## 13. Индекс доказательств

| Файл | Содержание |
|---|---|
| `artifacts/release-gate-1.2.7-279145f.txt` | gate 22/22 на `42716e4c…` |
| `artifacts/acceptance-127/live/permissions-e2e-host.json` | allow-once / честный remember / cancel |
| `artifacts/acceptance-127/live/permissions-task-e2e.json` | remember, автономия B, отзыв C, trusted D |
| `artifacts/acceptance-127/staging/live-start-check.json` | `-Live` healthy 7.6 с, 0 Pod |
| `artifacts/acceptance-127/clean-install/host-relaunch.log` | force-kill / relaunch на хосте |
| `artifacts/acceptance-127/migration-rehearsal.json` | 0016→0018 на копии |
| `artifacts/acceptance-127/rollback-restore-check.json` | восстановление снимка |
| `artifacts/acceptance-127/rollout-check.json` | условия GO и их текущий статус |
| `artifacts/finance-state.json` | баланс, 0 Pod, $0 GPU |
| `artifacts/acceptance-127/live/auto-live.log` | read-only монитор ёмкости |
| `artifacts/agent-state.json` | 46 шагов директивы |
| `docs/permissions.md`, `docs/AI-HANDOFF.md` | контракт видимости run и правило «один исполнитель» |

## 14. Виртуализация

`VM INTERACTIONS DURING THIS DIRECTIVE = 0`

`VM TESTING = EXCLUDED BY OWNER`

Ни одна виртуальная машина не запускалась, не открывалась, не опрашивалась и не
исправлялась; `VBoxManage`, `clean2.ps1`, `clean6.ps1` не выполнялись. Файлы `clean2-result.json`
и скриншоты `vm-*.png` присутствуют как исторические документы прошлых сессий; новых данных
из них не извлекалось.

## 15. Правило отчётности

Отчёт составлен по наблюдаемым данным. Ни один `BLOCKED`, `NOT_TESTED` или `UNKNOWN` не
повышен до `PASS`; исторический LEVEL 7 (`c169c0d`, задача `12f53b3f…`) не выдан за LIVE на
текущем коде. Секретов и пользовательских данных нет — только хэши, идентификаторы, пути и
числа. Отчёт положен на Рабочий стол и в `artifacts/reports/` в Markdown и автономном HTML;
копии закоммичены вместе с evidence.
