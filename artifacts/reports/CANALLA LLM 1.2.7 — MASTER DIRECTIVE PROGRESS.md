# CANALLA LLM 1.2.7 — MASTER DIRECTIVE PROGRESS

## Метаданные

| Поле | Значение |
| --- | --- |
| Продукт | Canalla LLM Desktop (внутренний id `alex-llm`) |
| Версия | 1.2.7 (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD сейчас | `e40c3737b8d9bb3e9d110f8318837bb6107a2fbf` |
| Продуктовый коммит установщика | `e40c373` |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, 95 317 323 B, SHA-256 `94ce9ddfdd3c321df184867645b4545f96af8a99c6648e2a41bd270d26de5bc1` |
| Подпись апдейтера | minisign, ключ `9B328EFF111D1FB2`, 424 B `.sig` |
| Sidecar | 23 641 673 B, SHA-256 `717702a5a2ec646506eb7b177e2e8f5ed8c773557fab0e1f763685d773095e10`, digest `dffb5ef5…`, 168 файлов |
| Production | Canalla LLM **1.2.6**, не тронута |
| Дата | 2026-11-28 |
| Итоговый статус | **RELEASE_BLOCKED_EXTERNAL** — обязательный LIVE заблокирован ценой/ёмкостью GPU; production не изменялась |

## Резюме

Работа по мастер-директиве выполнена в той части, которая не требует платного GPU или
недоступного внешнего ресурса, и доведена до проверяемых доказательств:

1. **P0 (force-kill → relaunch)**: воспроизведён на хосте точными packaged-бинарниками и базой
   на ревизии `0017`. Один force-kill убивает sidecar за **0.1 с**, порт освобождается, повторный
   запуск здоров через **7 с**, третий — тоже за **7 с**, база и 4 файла pre-upgrade копий целы.
   Итог: `HOST_RELAUNCH_PASS`. Сломанного общего механизма нет — прежний VM-результат объясняется
   средой VM, а не продуктом. Добавлены фазовые логи запуска backend, диагностика назначения Job
   Object и регрессионный тест на kill-on-close.
2. **Разрешения и автономность**: добавлен тест на пять реальных инструментов
   (создать → прочитать → изменить → запустить pytest → прочитать результат). В доверенном
   workspace все пять `allowed` без диалога; в режиме `ask` — все пять требуют подтверждения;
   вне корня и с повышением прав — требуют; ни один `CRITICAL` не получает авторазрешение.
3. **Свободные регрессии**: backend **1311 passed / 4 skipped**, gateway **262**, Rust **139**,
   Vitest **334**, ruff/format чисто.
4. **Сборка**: sidecar и установщик пересобраны из `e40c373`, подписаны, `verify-artifact` **8/8**.
5. **P8 (миграция и откат)**: на копии production выполнена реальная миграция `0016 → 0018` с
   pre-upgrade копией; **120 сообщений и 54 чата совпали построчно**, второй запуск не мигрирует
   повторно. Создана и проверена локальная точка отката (снимок базы + копия 1.2.6).
6. **P3/P4 (GPU/LIVE)**: живой баланс и каталог прочитаны. В US-TX-3 совместимых карт нет ни по
   какой цене; в US-MO-1 единственная доступная — **H100 80GB за $4.39/ч**, что выше разрешённого
   потолка **$2.19/ч**. Окно L40S **$1.09/ч** briefly появлялось в 10:17Z, но закрылось до запуска;
   Pod не создавался, расход **$0.00**. Автоматический read-only цикл (62 прохода) новых окон не
   нашёл и остановлен.
7. **P7 (чистая VM)**: попытки выполнить цикл для финального артефакта прерваны дефектом самой
   VM — доставка клавиатурного ввода в гостя перестала работать (Win, Ctrl+Alt+Del и
   `keyboardputstring` не доходят). Установка в этом цикле не завершилась; шаг честно помечен
   `NOT_PROVEN`, а не PASS.

## Что было поручено

Единое сквозное задание: закрыть VM force-kill/relaunch, проверить разрешения и автономное
продолжение, прогнать регрессии, выполнить LIVE на финальном коде, собрать финальный установщик,
провести чистую установку, подготовить и выполнить безопасное обновление production 1.2.6 → 1.2.7
с сохранением данных, оформить релиз и один финальный отчёт.

## Что сделано (требование → результат → доказательство)

| № | Требование | Результат | Доказательство |
| --- | --- | --- | --- |
| 1 | Расследовать VM force-kill/relaunch, а не переписать статус | Воспроизведение на хосте точными бинарями и базой 0017: sidecar умирает за 0.1 с, relaunch 7 с | `artifacts/acceptance-127/clean-install/host-relaunch.log` |
| 2 | Добавить диагностику PID/parent/phase/Job Object | `spawn_owned` пишет `job_assigned`; backend логирует каждую фазу старта | `src-tauri/src/backend.rs`, `app/runtime_entry.py` |
| 3 | Регрессионный тест | Тест «drop job убивает child» (честный skip, если хост запрещает breakaway) | `platform/windows.rs`, Rust 41 passed |
| 4 | Автономность: 5 действий без диалогов | write/read/patch/run_pytest/read — `allowed` в trusted, `confirmation_required` в ask | `tests/test_127_trusted_workspace.py`, 5 passed |
| 5 | CRITICAL не авторазрешается доверием | Все CRITICAL из реестра требуют подтверждения даже в trusted | тот же файл |
| 6 | Свободные регрессии | backend 1311/4 skipped, gateway 262, Rust 139, Vitest 334 | см. раздел «Проверки» |
| 7 | Финальная сборка с Gateway URL | sidecar `717702a5…`, setup `94ce9ddf…`, commit `e40c373`, URL в бинаре | `verify-artifact` 8/8 |
| 8 | Миграция на копии production | 0016→0018, backup `20261128T104850Z-pre_upgrade`, 120 сообщений/54 чата построчно идентичны | `artifacts/acceptance-127/migration-rehearsal.json` |
| 9 | Резервная копия и откат | Снимок базы `5a4c3e7f…` (5 939 200 B), копия программы 1.2.6 `21b50e46…`, манифест | `%LOCALAPPDATA%\Alex LLM\rollback-1.2.6\20261128T105003Z\` (в Git не коммитится) |
| 10 | Не выдавать старый PASS за новый | LEVEL 7 LIVE на `e40c373` **не выполнен**: карта > $2.19/ч; production не обновлялась | `golive.json`, `preflight-both.json` |
| 11 | Не оставлять платные Pod | 0 Pod, GPU за сутки $0.000000 | `finance-state.json` 11:12:01Z |
| 12 | Чистая установка финального артефакта | **NOT_PROVEN**: клавиатурный ввод в VM перестал доставляться | `clean2.log` (остановился на STAGE 1) |

## Артефакт и хеши

| Объект | Размер | SHA-256 |
| --- | --- | --- |
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 317 323 B | `94ce9ddfdd3c321df184867645b4545f96af8a99c6648e2a41bd270d26de5bc1` |
| `.sig` (Tauri updater) | 424 B | ключ `9B328EFF111D1FB2`, Ed25519/BLAKE2b-512 |
| `alex-backend.exe` (sidecar) | 23 641 673 B | `717702a5a2ec646506eb7b177e2e8f5ed8c773557fab0e1f763685d773095e10` |
| Sidecar stamp | — | `source_digest=dffb5ef5183aa13887457c348be581945a2efeaa9e2df94c9c8732c36ce7c1f8`, 168 файлов |
| Снимок production DB (откат) | 5 939 200 B | `5a4c3e7fefe5e1e4ac2461e8c793c527f5ce65515fe700426a576fc046eebcac` |
| Установленный `alex-llm.exe` 1.2.6 | — | `21b50e462156b9f109303623e4c67225d4e44daad981d8f439a83d16c8cafaf1` |

## Проверки с реальными числами

| Проверка | Результат |
| --- | --- |
| `pytest` backend (весь набор) | **1311 passed, 4 skipped**, 12:18 |
| `pytest` gateway | **262 passed**, 1:34 |
| `cargo test` | **139 passed** (41 + 82 + 16), 2 ignored |
| `vitest run` | **334 passed**, 30 файлов |
| `ruff check` / `ruff format --check` | чисто / 273 файла |
| `verify-artifact --expect-commit e40c373` | **8/8 PASS** |
| Полный `release-gate.py candidate` на `94ce9ddf…` | **NOT_RUN** в этой сессии (время ушло на VM и LIVE) |
| Playwright | **NOT_RERUN** после изменений; последний полный прогон 28/28 был на неизменённом фронтенде |
| Host force-kill/relaunch (0017 → 0018) | health 10 с → kill → sidecar 0.1 с → relaunch 7 с → третий запуск 7 с; 4 backup-файла; PASS |
| Миграция на копии production | 0016 → 0018; users 2, chats 54, messages 120, projects 1, memories 2, tasks 30; integrity ok; fk 0; 31 → 32 таблицы; 120/54 построчно идентичны; второй старт без миграции; PASS |
| Production read-only | 2/54/120, 30 задач, integrity ok, fk 0, alembic **0016**, exe `21b50e46…`, реестр `Canalla LLM 1.2.6` |
| Баланс / Pod | $6.3083564382 (11:12:01Z), 0 Pod, GPU за сутки $0.000000 |
| Процессы после работы | 0 `alex-llm` / `alex-backend` / `alex-host-loop` / `tor`; staging остановлен; VM poweroff |

## Деньги и инфраструктура

- Живые замеры: **$6.3278008826** (10:02:21Z), **$6.3180786604** (проверка `golive`, ~10:56),
  **$6.3083564382** (11:12:01Z). Разница — только хранение (≈$0.009722/ч, два тома).
- GPU за 28.11: **$0.000000**. Pod'ов не создавалось.
- Каталог в дата-центрах модели:
  - **US-TX-3 / `uwgeaie5b0`** — `gpu_unavailable` при 0.52, 1.20, 2.19 и 5.00 $/ч;
  - **US-MO-1 / `y92bt25ru8`** — `price_limit` при 0.52/1.20/2.19; единственный кандидат —
    **NVIDIA H100 80GB HBM3, $4.39/ч, LOW** (при 5.00 $/ч).
- Окно L40S **$1.09/ч** в MO-1 зафиксировано в 10:17:16Z (14 read-only проходов). К моменту
  проверки `make_armed`/`golive` карта исчезла; Pod не создавался, деньги не тратились.
- После этого `auto_live.py` сделал **62 read-only прохода** (до 11:11:35Z), все —
  `no_bookable_candidate_in_mo1`; цикл остановлен.

## Целостность production

| Показатель | Значение |
| --- | --- |
| Версия | 1.2.6 |
| Пользователи / чаты / сообщения | 2 / 54 / 120 |
| Задачи | 30 |
| `integrity_check` | ok |
| Нарушения FK | 0 |
| Alembic | 0016 |
| Изменения | нет; приложение не запускалось, БД читалась read-only |

## Честные уровни зрелости

| Область | Статус | Комментарий |
| --- | --- | --- |
| Force-kill → relaunch (host, packaged) | **PASS** | 0.1 с / 7 с, база 0017 мигрирована, backup создан |
| VM force-kill/relaunch (финальный артефакт) | **NOT_PROVEN** | ввод в гостя перестал доставляться; установка не завершилась |
| Разрешения: пять действий без диалога | **PASS** (policy) | реальные определения инструментов, trusted/ask/вне корня/CRITICAL |
| Разрешения: реальное окно | **PASS** (предыдущая сессия) | `permissions_gui.py`, режимы прочитаны из API |
| Миграция 0016 → 0018 на копии | **PASS** | построчное сравнение данных |
| Rollback point | **PASS** | снимок + копия 1.2.6, снимок открывается, счётчики совпадают |
| LEVEL 7 LIVE на `e40c373` | **NOT_RUN / BLOCKED_EXTERNAL** | единственная карта $4.39/ч > $2.19/ч |
| Model-driven capabilities | **NOT_TESTED** | тот же внешний блокер |
| Финальный release gate 22/22 на `94ce9ddf…` | **NOT_RUN** | требуется до публикации/rollout |
| Production rollout | **NOT_PERFORMED** | директива запрещает при невыполненном LIVE |
| Authenticode | **WAIVED_BY_OWNER** | не блокер |

## Исправленные дефекты и улучшения

1. **Фазовая диагностика запуска backend** — `startup_phase=data_root_ready | staging_cleaned |
   migration_state … | pre_upgrade_backup_start/ok | migrate_start/ok | uvicorn_start`. Теперь
   зависание старта имеет имя фазы, а не обрыв лога после Alembic.
2. **Диагностика Job Object** — супервизор пишет `spawn_owned {child_pid, job_assigned}` в
   `logs/supervisor.jsonl`; видно, получил ли sidecar kill-on-close.
3. **Регрессионный тест kill-on-close** — падение Job Object убивает дочерний процесс; при
   запрете breakaway тест честно пропускается.
4. **Приёмочный скрипт `host-relaunch.ps1`** — воспроизводит force-kill с базой 0017, проверяет
   исчезновение sidecar, свободу порта, health, третий запуск, сохранность базы и backup-файлов;
   возвращает PASS/FAIL кодом.
5. **Тест доверенного workspace** — пять реальных инструментов и границы доверия.
6. **`serve-clean.py`** — отдаёт `clean6.ps1` для VM-приёмки финального артефакта.

## Git

```
cb62e47 Point the agent state at the report commit
e40c373 Pin down startup phases and the sidecar kill-on-close guarantee   <-- продуктовый коммит
+ этот отчёт
```

Незакоммиченными остались артефакты текущей сессии (скрипты приёмки, JSON миграции/финансов,
скриншоты VM) — они будут добавлены вместе с отчётом.

## Что осталось и почему

1. **LEVEL 7 LIVE на `e40c373`.** Единственная доступная карта в дата-центре тома — H100 за
   $4.39/ч, выше разрешённого потолка $2.19/ч; в US-TX-3 стока нет. Нужно либо появление
   L40S/A40/A100 ≤ $2.19/ч (цикл готов возобновиться одной командой), либо отдельное решение
   владельца о повышении потолка. Деньги не блокер ($6.31).
2. **Чистая установка финального артефакта в VM.** Заблокирована дефектом самой VM: клавиатурный
   ввод перестал доходить до гостя. Функциональная часть (force-kill/relaunch, миграция) доказана
   на хосте теми же бинарями; установка предыдущего артефакта в этой же VM — исторический PASS.
3. **Финальный release gate 22/22** на `94ce9ddf…` и **Playwright** после изменений.
4. **Production rollout** — сознательно не выполнялся: обязательный LIVE не пройден, а директива
   прямо запрещает менять production при невыполненном пункте. Точка отката готова.
5. **Model-driven capabilities** (Research/Computer Use/Repair/Memory/Security) — тот же блокер GPU.

## Воспроизведение

```powershell
# P0: force-kill/relaunch на точных packaged-бинарниках и базе 0017
powershell -File artifacts/acceptance-127/clean-install/host-relaunch.ps1

# разрешения и доверенный workspace
cd apps/backend; .venv\Scripts\python.exe -m pytest tests/test_127_trusted_workspace.py -q

# миграция на копии production (read-only к оригиналу)
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/migration-rehearsal.py

# точка отката (локально, без секретов и без Git)
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/rollback-point.py

# деньги и ёмкость (read-only)
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/finance_now.py
$env:JWT_SECRET='preflight-readonly-secret-0123456789abcdef'
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/preflight-both.py

# автоматический гейт + LEVEL 7, когда появится карта <= $2.19/ч
powershell -File artifacts/acceptance-127/live/run-auto-live.ps1 -Minutes 180
```

## Индекс доказательств

| Файл | Содержимое |
| --- | --- |
| `artifacts/acceptance-127/clean-install/host-relaunch.log` | полный PASS force-kill/relaunch |
| `artifacts/acceptance-127/clean-install/host-relaunch.ps1` | воспроизводимый сценарий |
| `artifacts/acceptance-127/migration-rehearsal.json` | миграция и построчное сравнение |
| `artifacts/acceptance-127/live/preflight-both.json` | каталог и цена по обоим ДЦ |
| `artifacts/acceptance-127/live/golive.json` | NO-GO с причиной |
| `artifacts/acceptance-127/live/capacity-wait.json` | окно L40S $1.09 и его исчезновение |
| `artifacts/acceptance-127/live/auto-live.json` | 62 read-only прохода гейта |
| `artifacts/finance-state.json` | баланс, 0 Pod, GPU за сутки 0 |
| `artifacts/acceptance-127/clean-install/clean2.log` | VM-цикл, остановленный на STAGE 1 |
| `artifacts/release-gate-1.2.7-75e6987.txt` | предыдущий полный gate 22/22 (исторический) |
| `apps/backend/tests/test_127_trusted_workspace.py` | пять действий и границы доверия |

## Правило отчётности

Отчёт создан по правилу проекта: Markdown и самодостаточный HTML на Рабочем столе, идентичные
копии в `artifacts/reports/`. Все статусы наблюдаемые: `NOT_PROVEN`, `NOT_RUN`, `BLOCKED_EXTERNAL`
не повышены до PASS. Секретов нет: только публичные хеши, id ключа и пути. Данные пользователя
(снимок базы) в Git не попадают.
