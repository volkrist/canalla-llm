# CANALLA 1.2.7 — FINAL UX AND AUTONOMOUS ACCEPTANCE

## Метаданные

| Поле | Значение |
| --- | --- |
| Продукт | Canalla LLM Desktop (внутренний id `alex-llm`) |
| Версия | **1.2.7** (release candidate) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на момент отчёта | `334121eac115a4439e2a7e3ca4b52d9345cdceb5` (+ коммит этого отчёта) |
| Продуктовый код установщика | `75e6987` (`fc5168f` — backend разрешений, `ebf287c` — диалог и настройки) |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, 95 313 307 B, SHA-256 `7ece3315d2b5d4e92442ce46b7c967ad9ae166af6904f0434b663dd6dee0bb2c` |
| Состояние | **RC готов для публикации по техническим критериям**; публикация и установка поверх 1.2.6 в это поручение не входили |
| Дата | 2026-11-28 |
| Окружение | Windows 11 Pro 26100 (хост), VirtualBox 7 / Windows 11 Enterprise Evaluation 26100 (чистая VM) |
| Платные ресурсы | **0 Pod, $0.00 нового расхода** |

## Резюме

Пользовательский дефект «нажимаю *Разрешить один раз* и ничего не происходит» закрыт в двух
слоях. В интерфейсе решение теперь отображается из **ответа сервера**, а не из следующего опроса:
панель закрывается в момент ответа, строка помечается «Разрешено. Продолжаю…», повторный клик
идемпотентен. В backend разрешение стало **сущностью со сроком и областью действия**: правило
(user + рабочее пространство + точный инструмент + целевой хост) можно перечислить и отозвать,
одобренный payload выдаётся задаче ровно один раз, а задача, «припаркованная» на подтверждении,
сама продолжается, если живой запрос до неё не дошёл.

Добавлен раздел **Настройки → Автономность и разрешения**: три реально сохраняемых режима
(`спрашивать каждый раз` / `запоминать` / `доверенное пространство`), список правил с отзывом и
блок запуска GPU («автоматически разрешать в пределах моих настроек», цена, бюджет сессии,
автоостановка, только существующие тома).

Всё проверено бесплатно и воспроизводимо: backend **1306 passed / 4 skipped**, gateway **262**,
Rust **137**, Vitest **334**, Playwright **28**, `ruff` и `prettier` чисто; пересобранный установщик
прошёл `verify-artifact` **8/8** и release gate **22/22 (0 FAIL, 0 BLOCKED)**; чистая Windows 11
установила его и запустила (**первый запуск PASS**), реальное окно Tauri показало новый раздел
настроек и сохранило режимы через настоящий API.

Два честных ограничения не выданы за PASS:

1. **LEVEL 7 LIVE** остаётся историческим PASS на `c169c0d` и **не покрывает изменённый бинарник**.
   Платного прогона в этой сессии не было: изменение — UI/разрешения, оно доказано бесплатно, а
   последние проверки ёмкости в US-MO-1/US-TX-3 давали `NO_CAPACITY`.
2. В чистой VM шаг «закрыть и запустить снова» **после принудительного kill** остался
   `NOT_PROVEN`: harness не увидел `/health` в своём окне, лог гостя обрывается на инициализации
   Alembic. Причина не доказана и не выдана за успех. Контр-доказательства: packaged backend после
   force-kill поднимается за **4 с** (`relaunch-diag.ps1`), а поддерживаемый путь перезапуска
   установленного приложения проверяет `always-ready.mjs`, который входит в gate (**PASS**).

## Что было поручено

1. Исправить кнопку «Разрешить один раз»: найти первопричину, а не закрыть панель косметически.
2. Реализовать постоянные разрешения с галочкой «Запомнить мой выбор» и область действия
   (пользователь, доверенное рабочее пространство, тип действия, существенные параметры).
3. Добавить **Настройки → Автономность и разрешения** с тремя режимами, управлением правилами и
   отдельным разрешением на автозапуск GPU в пределах настроек пользователя.
4. Проверить автономное продолжение задач во всех состояниях, очередь и workspace-lock.
5. Убрать зависания и лишние Pod'ы, дать понятные статусы ожидания.
6. Покрыть поведение автотестами, включая настоящий GUI.
7. Пересобрать установщик, выполнить verify-artifact, release gate, проверку в чистой VM и
   read-only проверку production 1.2.6.
8. Не повторять уже закрытую разработку, не выдавать offline за LIVE, не трогать production.

## Что сделано (требование → результат → доказательство)

| № | Требование | Результат | Доказательство |
| --- | --- | --- | --- |
| 1 | Клик «Разрешить один раз» действительно разрешает | Панель закрывается из ответа POST; строка показывает «Разрешено. Продолжаю…»; задача обновляется опросом 2.5 с | `e2e/permissions.spec.ts` (2 сценария в реальном браузере, включая худший случай: список прогонов продолжает отдавать `waiting_confirmation`) |
| 2 | Повторный клик идемпотентен | Второй allow → `200 {"already":true}`, deny→allow по-прежнему `409`; в UI защита `busy` | `tests/test_093_confirmation.py`, `tests/test_tools_core.py`, `apps/desktop/src/lib/permissions.test.tsx` |
| 3 | Понятная ошибка вместо «HTTP 409» | `Api` достаёт типизированный `detail.code`; диалог показывает русский текст или код | `src/lib/api.ts`, `ToolActivity.confirmFailure`, Vitest на контракт |
| 4 | «Запомнить мой выбор» не расширяет разрешение сам по себе | Галочка действует только вместе с allow; правило = (пользователь, нормализованное workspace, точный инструмент, хост); `CRITICAL` не предлагает галочку | `permissions.py`, `test_127_permissions.py` (19 тестов: область, чужое workspace, чужой хост, CRITICAL, отзыв) |
| 5 | Разрешение переживает restart и отзывается | Правила в таблице `tool_permissions` (миграция `0018`), отзыв фиксируется `revoked_at`, список включает отозванные | `app/tools/models.py`, `alembic/versions/0018_tool_permissions.py`, `GET/DELETE /tools/permissions` |
| 6 | Задача продолжается после разрешения | Если живой ход не потребил approval за 3 с, задача → `READY + auto_continue`, payload выдаётся ей один раз (15 мин), queue monitor доводит работу | `routes.resume_if_unconsumed` + таймер вне пути ответа; `test_a_parked_task_is_resumed_after_the_click`, `test_the_resume_leaves_a_live_task_alone` |
| 7 | Призрачные диалоги не остаются | `expire_stale` закрывает просроченные одобрения до чтения списка | `confirmation.expire_stale`, тест на истечение и на неприкосновенность approved |
| 8 | Три режима автономности | `autonomy_mode` в `tool_preferences`; `ask` немедленно перестаёт применять правила, `remember` — по умолчанию, `trusted` дополнительно включает `computer_mode=trusted` | `policy.py`, `executor.py` (создание и повторная проверка), `test_ask_mode_keeps_the_rule_but_never_applies_it`, `test_switching_back_to_remember_applies_the_kept_rule` |
| 9 | Настройки → Автономность и разрешения | Раздел с режимами, списком правил, отзывом одного/всех, блоком GPU и read-only списком томов | `PermissionsSettings.tsx`, `e2e/settings-permissions.spec.ts`, реальное окно: `permissions_gui.py` |
| 10 | Автозапуск GPU в пределах настроек | `ComputePreferences.auto_start`; пропускает клик, но пишет тот же аудит `last_confirmed_*`; цена ≤ $2.19/ч, один Pod, только существующие тома | `compute/schemas.py`, `controller.py`, `test_auto_start_skips_the_click_inside_the_users_own_settings` |
| 11 | Сохранение после перезапуска | Режим и правила читаются из БД при каждом открытии; проверено закрытием/открытием раздела и повторным чтением API | `e2e/settings-permissions.spec.ts`, `permissions_gui.py` (`remember → ask → remember` подтверждён `GET /tools/preferences`) |
| 12 | Очередь и workspace-lock | Регрессии не выявлено; ранее исправленный reclaim покрыт существующими тестами, полный backend suite зелёный | backend 1306 passed / 4 skipped |
| 13 | Пересборка и приёмка артефакта | Sidecar и установщик пересобраны из `75e6987`, подписаны production ключом апдейтера | `verify-artifact` 8/8, gate 22/22 |
| 14 | Production не тронута | Read-only проверка: те же 2/54/120, integrity ok, fk 0, alembic 0016, установленный exe `21B50E46…`, запись `Canalla LLM 1.2.6` | команды в разделе «Воспроизведение» |

## Артефакт: факты и хеши

| Объект | Размер | SHA-256 |
| --- | --- | --- |
| `Canalla LLM_1.2.7_x64-setup.exe` | 95 313 307 B | `7ece3315d2b5d4e92442ce46b7c967ad9ae166af6904f0434b663dd6dee0bb2c` |
| Обновление `.sig` | 424 B | minisign, ключ `9B328EFF111D1FB2`, `Ed25519 over BLAKE2b-512` |
| `alex-backend.exe` (sidecar) | 23 641 398 B | `bfa25f00c218f4959b14c898f2baf2a50d6b127bd8ec659267b162684a5d08ba` |
| Sidecar stamp | — | `source_digest=9199732ae50acb68218d1f54918214864646464cfd21250e7adfe449f7e74c78`, 168 файлов |
| `alex-llm.exe` (до упаковки) | — | `71467131c7de4f706e831ce2e80bc56f9a31513017b577657c4888a18167c24c` |
| `alex-llm.exe` (установленный в VM) | 6 050 304 B | `f58c2cde141ed9ea31d6d6fd4a9bf6f7a14b70702563ad36317b0e0862d0ec93`, версия 1.2.7 |
| Gateway URL в бинарнике | — | `https://gateway.12testers.store` (проверено в установленном файле) |
| Authenticode | — | `WAIVED_BY_OWNER` (сознательное решение владельца, не блокер) |

## Проверки с реальными числами

| Проверка | Результат |
| --- | --- |
| `pytest` backend (весь `apps/backend/tests`) | **1306 passed, 4 skipped**, 11:42 |
| `pytest` gateway | **262 passed**, 1:06 |
| `cargo test` | **137 passed** (40 + 81 + 16), 2 ignored |
| `vitest run` | **334 passed** в 30 файлах |
| `playwright test` (полный набор) | **28 passed**, 4.2 мин |
| `ruff check` + `ruff format --check` (backend incl. alembic) | чисто, 272 файла отформатированы |
| `prettier --check`, `tsc --noEmit`, `vite build` | чисто / чисто / собрано |
| `release-gate.py verify-artifact --expect-commit 75e6987` | **8/8 PASS**, 0 FAIL, 0 BLOCKED |
| `release-gate.py candidate --expect-commit 75e6987` | **22/22 PASS**, 0 FAIL, 0 BLOCKED (включая `rust.check`, `rust.test`, `sidecar.stamp`, `artifact.*`) |
| Чистая VM: скачивание и хеш | 95 313 307 B, sha256 совпал с хостом |
| Чистая VM: установка | exit 0, запись `Canalla LLM 1.2.7`, ярлык на рабочем столе, 1 ссылка в меню «Пуск», sidecar и host-loop на месте, tor на месте |
| Чистая VM: первый запуск | `/health` = `ok`, `product=alex-llm`, `version=1.2.7`, окно `Canalla LLM`, БД создана, реальная миграция `0017 → 0018` с проверенной pre-upgrade копией |
| Чистая VM: удаление | exit 0, каталог программы удалён, 0 записей в реестре, 0 процессов, data root сохранён |
| Чистая VM: перезапуск после force-kill | **NOT_PROVEN** (см. ниже) |
| Реальное окно: раздел настроек | режим `remember → ask → remember` подтверждён API; GPU `auto_start False → True` подтверждён API; том `uwgeaie5b0 · US-TX-3` прочитан из политики развёртывания |
| Production read-only | 2 users / 54 chats / 120 messages, `integrity_check=ok`, `foreign_key_check=0`, alembic `0016`, exe `21B50E46…`, запись `Canalla LLM 1.2.6` |
| Процессы после работы | 0 `alex-llm` / `alex-backend` / `alex-host-loop` / `tor`; staging остановлен; VM выключена |

### Честный статус шага «перезапуск в чистой VM»

Наблюдалось: `PORT_8000_AFTER_CLOSE False`, второй процесс запустился (`APP_PID_2 7808`), БД
сохранилась, но `/health` не ответил в пределах окна harness. Собственный `backend.log` гостя
заканчивается сразу после `startup` второго процесса и инициализации плагинов Alembic — второй
backend не дошёл до `migration_ok`, пока harness его не остановил. Отличие от нормального закрытия
— принудительный kill, после которого Windows не убивает дочерний sidecar, если Job Object не был
назначен. Причина не доказана. Шаг помечен `NOT_PROVEN`, а не PASS.

Контр-доказательства (отдельные, не заменяют результат VM):
- `relaunch-diag.ps1`: packaged `alex-backend.exe` с изолированным data root — `/health` за 5 с,
  force-kill, повторный старт — `/health` за **4 с**, `migration_ok` за 0.5 с. Замка после
  force-kill нет.
- `apps/desktop/e2e/always-ready.mjs` (входит в release gate): установленное приложение
  запускается и **перезапускается** штатно, Computer и Tor зелёные без кнопок — PASS.

## Деньги и инфраструктура

- В этой сессии **не создавалось ни одного Pod**; баланс RunPod не перечитывался, потому что
  платных операций не было. Последний зафиксированный замер: **$6.6583564374** (2026-11-26
  23:36:33Z), резерв отменён владельцем, искусственные лимиты `$2 / $5 / $7 / $8.50` не являются
  действующими ограничениями.
- Историческая серия `d516f71c83f347289452398e0f972f98`: суммарно израсходовано **$5.3673535**,
  из них GPU за 26.11 — **$1.506517**. Хранение: **$0.009722/ч** за два тома
  (`uwgeaie5b0` US-TX-3, `y92bt25ru8` US-MO-1).
- Активных Pod: **0**. Новых томов не создавалось, существующие не удалялись.
- Стоимость этой сессии: **$0.00**.
- Внешний блокер прошлых сессий не изменился: ёмкость ≥48 ГБ в US-MO-1/US-TX-3 в последних двух
  охотах (477 и 575 проб) давала `NO_CAPACITY`; поэтому model-driven проверки на новом бинарнике
  остаются неповторёнными.

## Целостность production

| Показатель | Значение |
| --- | --- |
| Установленная версия | 1.2.6 |
| Установленный `alex-llm.exe` | `21b50e462156b9f109303623e4c67225d4e44daad981d8f439a83d16c8cafaf1` |
| Пользователи / чаты / сообщения | 2 / 54 / 120 |
| `PRAGMA integrity_check` | `ok` |
| Нарушения внешних ключей | 0 |
| Alembic | `0016` |
| База (байт) | 5 939 200 |
| Изменения | нет (проверка read-only, приложение не запускалось) |

## Честные уровни зрелости

| Область | Статус | Комментарий |
| --- | --- | --- |
| Диалог подтверждения (клик → закрытие → продолжение) | **PASS** | браузерные сценарии + реальное окно |
| Постоянные разрешения и отзыв | **PASS** | 19 backend-тестов + реальный API из окна |
| Три режима автономности | **PASS** | сохраняются, читаются executor'ом и повторной проверкой |
| Автозапуск GPU в пределах настроек | **PASS** | тест controller'а + реальный PUT из окна |
| Установщик и release gate | **PASS** | 8/8 и 22/22 на `75e6987` |
| Чистая установка Windows 11 | **PASS** | установка, первый запуск, удаление |
| Перезапуск в чистой VM после force-kill | **NOT_PROVEN** | причина не доказана; контр-доказательства выше |
| LEVEL 7 LIVE на текущем бинарнике | **NOT_RUN** (исторический PASS на `c169c0d`) | нет платного прогона в этой сессии |
| Model-driven Research / Computer Use / Repair / Memory | **NOT_TESTED** | внешний блокер ёмкости |
| Remote CI | **NOT_RUN** | у токена нет scope `workflow` |
| Authenticode | **WAIVED_BY_OWNER** | не блокер по решению владельца |

## Исправленные дефекты

1. **Панель не закрывалась после разрешения.** `ToolActivity.confirm` отправлял POST и не менял
   состояние; панель ждала следующего чтения списка прогонов. Теперь решение берётся из ответа,
   отвеченная строка скрывается сразу, показывается «Разрешено. Продолжаю…», а открытые диалоги
   опрашиваются каждые 2.5 с.
2. **Повторный клик выглядел ошибкой.** Backend отвечал `409 confirmation_already_used`; теперь
   отвеченный allow идемпотентен (`200 already:true`), deny→allow остаётся отказом.
3. **Призрачные диалоги.** Просроченные `waiting_confirmation` не истекали; добавлен
   `expire_stale`, вызываемый перед чтением списка, с очисткой `ComputeControl.confirmation_run_id`.
4. **«Нажал — ничего не произошло» после обрыва хода.** Одобрение записывалось, но потребителя не
   было; теперь припаркованная задача поднимается в `READY + auto_continue` вне пути ответа, а
   ответ не ждёт трёх секунд (иначе клиент решил бы, что клик не сработал).
5. **Нет постоянных разрешений.** Добавлены правила с областью действия, включая хост для внешних
   действий, и их отзыв.
6. **Нет режимов и настроек разрешений.** Добавлен раздел с тремя режимами и блоком GPU.
7. **Нет разрешения на автозапуск GPU.** `auto_start` пишет тот же аудит, что и клик, и не
   расширяет денежную политику.
8. **Типизированные отказы терялись в UI.** `Api` теперь достаёт `detail.code`, диалог показывает
   причину, а не «Ошибка запроса (409)».

Побочно исправлено в тестах: 12 проверок, прибивавших голову миграций к `0017`, обновлены на
`0018`; `alembic check` подтверждает соответствие моделей и миграции (nullable у `created_at`).

## Git

```
73c08a3  Close the capacity hunts and refresh the money state
fc5168f  Add revocable workspace-scoped tool permissions
ebf287c  Close the approval dialog on the answer it got
75e6987  Format the permission code with ruff          <-- продукт, из которого собран установщик
9e4a094  Record the permission acceptance evidence
334121e  Record the permission slice in the agent state
+ этот отчёт
```

Тег не ставился, публикация не выполнялась, force-push и destructive reset не применялись.

## Что осталось и почему

1. **Повторить LEVEL 7 LIVE на этом бинарнике**, когда появится ёмкость ≥48 ГБ в US-MO-1 или
   US-TX-3. Это единственная причина, по которой `RELEASE_CANDIDATE_READY` нельзя расширить до
   «LIVE на текущем артефакте». Деньги не блокер: $6.658 на счету (последний замер), резерв
   отменён.
2. **Доказать или устранить VM-перезапуск после force-kill.** Нужен либо Job Object, который
   гарантированно назначен (и это видно в `supervisor.jsonl`), либо graceful-close сценарий в
   harness. Сейчас шаг `NOT_PROVEN`; поддерживаемый путь перезапуска покрыт gate.
3. **Автоматические model-driven проверки Research / Computer Use / Repair / Memory** — тот же
   внешний блокер ёмкости.
4. **Remote CI** — `NOT_RUN`: у токена нет scope `workflow`.
5. **Authenticode** — `WAIVED_BY_OWNER`.
6. **Публикация 1.2.7 и установка поверх production 1.2.6** — в поручение не входили.

## Воспроизведение

```powershell
# backend / gateway / rust / frontend
cd apps/backend; .venv\Scripts\python.exe -m pytest tests -q
cd apps/gateway; ..\backend\.venv\Scripts\python.exe -m pytest tests -q
cd apps/desktop/src-tauri; cargo test
cd apps/desktop; npx vitest run; npx playwright test

# артефакт
python scripts/release-gate.py verify-artifact --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe" --expect-commit 75e6987
python scripts/release-gate.py candidate --installer "..." --expect-commit 75e6987

# реальное окно (изолированный data root, dev backend, CDP 9243)
powershell -File artifacts/acceptance-127/staging/launch-stage.ps1
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/permissions_gui.py

# перезапуск packaged backend после force-kill
powershell -File artifacts/acceptance-127/clean-install/relaunch-diag.ps1

# чистая VM (гость скачивает скрипт и установщик с 10.0.2.2:8765)
# host:
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/clean-install/serve-clean.py
# guest:  powershell -ep bypass -c "iwr http://10.0.2.2:8765/clean2.ps1 -OutFile $env:TEMP/c2.ps1; & $env:TEMP/c2.ps1"

# production read-only
apps/backend/.venv/Scripts/python.exe -c "import sqlite3,pathlib; p=pathlib.Path.home()/'AppData/Local/Alex LLM/data/alex.db'; c=sqlite3.connect('file:'+p.as_posix()+'?mode=ro',uri=True); print(c.execute('pragma integrity_check').fetchone(), c.execute('select version_num from alembic_version').fetchone())"
```

## Индекс доказательств

| Файл | Содержимое |
| --- | --- |
| `artifacts/release-gate-1.2.7-75e6987.txt` | финальный gate 22/22 |
| `artifacts/release-gate-1.2.7-ebf287c.txt` | промежуточный FAIL по `ruff.format` (честная история) |
| `artifacts/acceptance-127/clean-install/clean2.log` | полный лог чистой VM |
| `artifacts/acceptance-127/clean-install/clean2-result.json` | вердикт по шагам, включая `NOT_PROVEN` |
| `artifacts/acceptance-127/clean-install/{fresh-desktop,installing,running,after-done}.png` | экраны VM |
| `artifacts/acceptance-127/clean-install/relaunch-diag.ps1` | контр-доказательство перезапуска backend |
| `artifacts/acceptance-127/live/permissions-gui-result.png` | новый раздел в реальном окне |
| `artifacts/acceptance-127/live/permissions-gui-result.json` | шаги и ответы API |
| `artifacts/acceptance-127/live/permissions_gui.py` | воспроизводимый GUI-сценарий |
| `apps/backend/tests/test_127_permissions.py` | 19 тестов модели разрешений |
| `apps/desktop/e2e/{permissions,settings-permissions}.spec.ts` | 3 браузерных сценария |
| `docs/permissions.md` | описание модели, режимов и API |
| `artifacts/agent-state.json` | состояние сессии (34 шага) |

## Правило отчётности

Этот отчёт создан без запроса подтверждения, по правилу проекта: `Отчёт <product> <version> —
<subject>.md` и самодостаточный `.html` на рабочем столе, идентичные копии в `artifacts/reports/`,
коммит вместе с evidence. Все статусы — наблюдаемые; `BLOCKED`, `NOT_PROVEN`, `NOT_RUN` и
`NOT_TESTED` не повышены до PASS. Секретов в отчёте нет: только публичные хеши, id ключа и пути.
