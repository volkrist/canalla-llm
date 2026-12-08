# CANALLA LLM — COMPLETE ENGINEERING AND PRODUCT ACCEPTANCE REPORT

## 0. Краткое резюме для владельца

1. **Какая версия реально установлена?** **1.2.9**. Она собрана из коммита
   `760c15720df536cc8e1e4caac5fd817f358c6ba3`, установлена штатным обновлением с резервной
   точкой, `/health` отвечает `1.2.9`.
2. **Что пользователь теперь может делать?** Работать в уже проверенных сценариях (кодирование,
   research, браузерный computer use, память, LEVEL 7) и получить исправленную логику независимой
   проверки: повторная успешная проверка больше не «застревает» в старом FAIL.
3. **Какие прежние ошибки исправлены?** Противоречивый `agent-state.json`; операторский аудит,
   закрывавший model-driven критерий; «доказательство идентичности» по последнему мегабайту;
   потеря повторного PASS в evidence ledger; произвольное окно наблюдения; необъяснённый
   `price_limit`; неполная публикация.
4. **Что работает полностью?** Сборка/подпись/установка/публикация; целостность данных;
   backup/restore/migration; rollback; cleanup; ограничение политики задач; панель вложений;
   длинная история событий; identity установленного EXE.
5. **Что работает частично?** Web search (2/3 в историческом прогоне), аудит сайта (операторский),
   Pause/Stop/Resume (backend kill+resume доказан), независимый GPU-watchdog (не доказан stop),
   publication (updater feed не обновлён).
6. **Что ещё не реализовано?** Полноценный серверный watchdog жизненного цикла Pod; публикация
   updater feed.
7. **Что реализовано, но не проверено настоящей моделью на 1.2.9?** Все model-driven сценарии:
   research, repair, security, computer, memory, LEVEL 7, Tor через продукт, native GUI,
   compaction, длинная задача, tool provisioning, вложения. Их исторические PASS относятся к
   1.2.8 и сохранены с исходной build identity, но для 1.2.9 это `NOT_TESTED`.
8. **Что произошло с деньгами?** Новых Pod-ов в этой сессии **не создавалось**. Баланс на
   `2026-12-08T10:44:33Z`: **$1.3198647925**, Pod-ов 0, томов 2, хранение ≈ `$0.009722/час`.
9. **Опубликовано ли обновление?** GitHub Release `v1.2.9` опубликован с installer, `.sig`,
   SHA256SUMS, manifest и notes; скачанные байты перехешированы и подпись проверена. **Updater
   feed — нет** (`NOT_PUBLISHED`, `BLOCKED_EXTERNAL`).
10. **Готов ли продукт к полноценному использованию?** Как инженерно-проверенный десктоп — да.
    Как **полностью принятый** автономный агент — **нет**: 14 критериев не проверены на этой
    сборке, 9 частичны. `RELEASED_VERIFIED` не присваивается.

## 1. Что именно изменено в этой сессии

### 1.1. Безусловные PASS в гейте

**Симптом:** гейт показывал PASS там, где ничего не измерялось.
**До:** `A18`, `A27`, `A33` помечались PASS по строке пути (`policy.py`, `finance-state.json`,
`docs/AI-HANDOFF.md`) — причём `apps/backend/app/agent/policy.py` вообще не существует.
**Причина:** заглушки вместо обработчиков доказательств.
**После:**

| Критерий | Реальное доказательство |
|---|---|
| A18 | `WebSettings()` на этом хосте: `task_max_tools/files/seconds = None`; 5 тестов `test_127_effective_limits.py` прошли |
| A27 | 26 тестов `test_backup.py` + `test_migrations.py` прошли (backup/restore/migration) |
| A28 | реальный PE rollback rehearsal |
| A32 (Cleanup) | provider API: `pods=[]`, тома 2 сохранены, staging-процессов 0, staging-порты свободны |
| A33 | явная **attestation** с `interactions=0`; измерять запрещено директивой |

**Доказательства:** `effective-limits-evidence.json`, `backup-migration-evidence.json`,
`cleanup.json`, `vm-attestation.json`.

### 1.2. PASS без типа доказательства

**До:** `satisfied = status == PASS and (not evidence_type or evidence_type in accepts)` — пустой
тип проходил как «любой».
**После:** тип обязателен; пустой тип даёт `MISSING_EVIDENCE_TYPE` и блокирует этап. Добавлена
регрессия «PASS without an evidence type → NOT_READY» (гейт self-test теперь 15/15).

### 1.3. Scripted ≠ model-driven

**До:** `long-task-e2e.json` (детерминированный harness, 40 с, 47 вызовов) классифицировался как
`MODEL_DRIVEN`.
**После:** для MODEL_DRIVEN обязательны `model_driven: true`, непустая `model`, non-mock
`inference_provider` и совпадение `build`. Иначе тип `SCRIPTED`, статус PARTIAL. Исторический
артефакт теперь честно `SCRIPTED`.

### 1.4. Обработчики критериев

Добавлены обработчики реальных артефактов для A06 (`tor-product.json`), A07 (`tor-browser.json`),
A09 (`native-gui.json`), A20 (`file-access.json`), A21 (`provisioning.json`), A23
(`attachments-live.json`). Если артефакт описывает настоящую модель и совпадает сборка — критерий
может закрыться; если модель не указана — PARTIAL, а не PASS.

### 1.5. Возвращены исходные смыслы идентификаторов

- **A27 — Backup и migration** (реальные тесты);
- **A28 — Rollback** (реальный rehearsal);
- **A32 — Cleanup** (provider API + staging);
- финансовая политика и identity установленного EXE перенесены в **условия этапов**
  (`finance.policy`, `installed.identity`), а не в подменённые критерии.

### 1.6. Watchdog A26

**До:** PASS при наличии события `action=stop`.
**После:** обязательны `independent_of_windows`, конкретный `pod_id`, время остановки heartbeat,
причина, `compute_stopped`, подтверждение provider API и принадлежность сессии. Текущий артефакт
содержит только `no_active_pod`, поэтому A26 — **PARTIAL**, не PASS.

### 1.7. Progress signature

**До:** новый tool-call id без результата, повтор той же ошибки с новым id, повторный
`VERIFY_FAILED` и рост `tool_calls_used` считались прогрессом.
**После:** сигнатура двигается только на новый успешный результат, изменение файла, шаг,
compaction, успешную проверку и **новый тип** ошибки. Повторы не продлевают наблюдение.
Самотест — 11/11, включая «tool call без результата — не прогресс» и «повторный failed
verification — не прогресс».

### 1.8. Наблюдение и исполнитель

`run_scenario` теперь корректно обрабатывает `OBSERVER`/`USER_DEADLINE`, а не только `HARNESS`:
наблюдатель прекращает своё ожидание, задача останавливается штатно, checkpoint сохраняется,
атрибуция не выдаётся за завершение продукта.

### 1.9. Подпись релиза

**Симптом:** `tauri signer` падал с `Os code 123 InvalidFilename`.
**Причины (две):** аргументы собирались через `cmd /c` с ручным квотированием, а путь к ключу
передавался из bash, где `$env` раскрывался в пустую строку. **После:** аргументы передаются
массивом, путь к артефакту резолвится абсолютно, пароль передаётся документированным `-p`.
Подпись production-ключом `9B328EFF111D1FB2` проверена.

### 1.10. Tor runtime при сборке

Закреплённый URL Tor Project вернул HTML-страницу вместо архива. Вместо ослабления проверки
добавлено повторное использование **уже staged** runtime только если каждый файл совпадает с
пином (SHA-256). Сборка продолжилась без сети и без доверия к кэшу «на слово».

## 2. Реальные пользовательские сценарии (исторические, 1.2.8)

Эти прогоны **не повторялись** в этой сессии и относятся к сборке `a3c00aa` (1.2.8). Они
сохранены как доказательства именно той сборки.

| Сценарий | Модель | Задача | Длительность | Итог |
|---|---|---|---|---|
| Research | Qwen3.8-27B (llama.cpp) | `a3c00aa` build | 390.6 с, 35 вызовов | COMPLETED, 6 URL / 4 хоста |
| Repair | та же | `a3c00aa` | 139.4 с, 11 вызовов | COMPLETED, `pytest 3 passed` |
| Security | та же | `a3c00aa` | 135.7 с, 14 вызовов | COMPLETED, локальные исправления |
| Computer (browser) | та же | `a3c00aa` | 330.9 с, 27 вызовов, 14 GUI | COMPLETED, 8 PNG |
| Memory | та же | `a3c00aa` | restart | COMPLETED, codename сохранён |
| LEVEL 7 | та же | `6e246762…`, Pod `mhenf45vui6d1k` | 699 с | COMPLETED, 4 новых ответа, 2 TOOL_RESULT, pytest PASS |

**Почему это не закрывает 1.2.9:** артефакты привязаны к `a3c00aa`/`81a95f18…`; гейт 1.2.9
корректно показывает их как `NOT_TESTED` для новой сборки. Это разделение, а не потеря
доказательств.

## 3. Подробности LIVE

- Новых Pod-ов в этой сессии **не создавалось**; inference не запускался.
- Причина: баланс `$1.3198647925` = **0.60 GPU-часа** при `$2.19/час`. Одна задача с
  требованиями >30 мин / >50 действий / >20 файлов стоит ≈ `$1.09–1.31` только за GPU-время,
  плюс загрузка модели; на Tor + native GUI + compaction + аудит средств нет.
- Предыдущий аудит: 109 вызовов, 2400 с, `STOPPED`, `last_error=price_limit`; причина
  установлена (старый staging-потолок `$1.20`, единственная bookable карта `$2.19`).
- `last_error` и `termination` сохранены в `audit-live.json`; неудачный прогон не скрыт.

## 4. Архитектура (как это работает сейчас)

```
Desktop (Tauri) ──HTTP──> backend (FastAPI, packaged sidecar)
      │                        │
      │                        ├─ orchestrator/planner/executor
      │                        ├─ evidence ledger + verifier
      │                        ├─ tools: files, python, git, web, tor, gui
      │                        ├─ compaction + memory
      │                        └─ compute lifecycle (direct | gateway)
      │
      └─ host-loop (native Windows computer use, device credential)

Gateway (server) ──> RunPod (one Pod, lease, budget, startup deadline)
```

Жизненный цикл задачи: `CREATED → PLANNING → EXECUTING → VERIFYING → COMPLETED`, с
`INTERRUPTED` при restart backend и `PAUSED/STOPPED` по воле владельца. Evidence ledger хранит
историю и вычисляет вердикт по **последней** записи каждого требования.

## 5. Матрица A01–A33 для установленной 1.2.9

**10 PASS, 9 PARTIAL, 14 NOT_TESTED.** Числа совпадают с `gate-current.json`.

| ID | Требование | Статус 1.2.9 | Тип доказательства |
|---|---|---|---|
| A01 | Строгая приёмка | PASS | UNIT (15 регрессий) |
| A02 | Autonomous coding | NOT_TESTED | evidence 1.2.8 |
| A03 | Research | NOT_TESTED | evidence 1.2.8 |
| A04 | Web Search | PARTIAL | REAL_NETWORK (2/3) |
| A05 | Tor Connection | PASS | REAL_NETWORK |
| A06 | Tor Search через продукт | NOT_TESTED | — |
| A07 | Tor Browser | NOT_TESTED | — |
| A08 | Browser Computer Use | NOT_TESTED | evidence 1.2.8 |
| A09 | Native Windows GUI | NOT_TESTED | — |
| A10 | Autonomous Repair | NOT_TESTED | evidence 1.2.8 |
| A11 | Security | NOT_TESTED | evidence 1.2.8 |
| A12 | Аудит 12testers.store | PARTIAL | OPERATOR |
| A13 | Memory | NOT_TESTED | evidence 1.2.8 |
| A14 | LIVE compaction | NOT_TESTED | — |
| A15 | >30 минут | PARTIAL | SCRIPTED |
| A16 | >50 действий | PARTIAL | SCRIPTED |
| A17 | >20 файлов | PARTIAL | SCRIPTED |
| A18 | Unlimited policy | PASS | UNIT |
| A19 | Постоянные разрешения | PARTIAL | NATIVE_HOST |
| A20 | Файловый доступ | NOT_TESTED | — |
| A21 | Tool provisioning | NOT_TESTED | — |
| A22 | Скрепка/вложения | PASS | NATIVE_HOST |
| A23 | Вложения моделью | NOT_TESTED | — |
| A24 | Pause/Stop/Resume | PARTIAL | NATIVE_HOST |
| A25 | LEVEL 7 | NOT_TESTED | evidence 1.2.8 |
| A26 | Независимый GPU lifecycle | PARTIAL | REAL_NETWORK |
| A27 | Backup и migration | PASS | UNIT |
| A28 | Rollback | PASS | NATIVE_HOST |
| A29 | Интерфейс/история | PASS | NATIVE_HOST |
| A30 | Установленный продукт | PASS | PRODUCTION |
| A31 | Публикация и обновления | PARTIAL | PUBLICATION |
| A32 | Cleanup | PASS | REAL_NETWORK |
| A33 | VM = 0 | PASS | ATTESTATION |

## 6. Git

| | |
|---|---|
| Исходный HEAD | `b7ad14b34a8ea3ed470e427fe269997352b62681` |
| Продуктовый коммит 1.2.9 | `760c15720df536cc8e1e4caac5fd817f358c6ba3` |
| Evidence-коммит | `081b612` (установка и публикация 1.2.9) |
| Ветка | `feature/canalla-1.2.7-overnight`, запушена |
| Теги | `v1.2.7`, `v1.2.8` не изменены; создан `v1.2.9` |
| В установщик вошло | `apps/backend` (sidecar) + `apps/desktop` (Tauri) из `760c157` |
| В установщик **не** вошло | `artifacts/`, `scripts/`, `docs/` — только доказательства и tooling |

## 7. Испытания (реальные числа)

| Набор | Результат |
|---|---|
| Backend pytest | **1420 passed, 0 failed, 4 skipped**, 695.52 s |
| Gateway pytest | **262 passed**, 65.35 s |
| Gate self-test | **15/15** |
| Supervisor self-test | **11/11** |
| EXE identity self-test | **13/13** |
| Release gate `verify-artifact` | 8 шагов, **0 FAIL**, PASS |
| Publication download | SHA-256 + minisign + key id — PASS |
| Backup/migration tests | **26 passed** |
| Effective-limits tests | **5 passed** |
| Sidecar stamp | **11 passed** (был красным до пересборки) |

Rust/Vitest/Playwright в этой сессии не перезапускались: desktop-код не менялся, изменилась
только версия; предыдущие результаты (139 rust, 336 vitest, 31 playwright) относятся к той же
кодовой базе.

## 8. Финансы RunPod

| | |
|---|---|
| Баланс до сессии | `$1.4476425701` (2026-12-07T22:09:29Z) |
| Баланс после | **`$1.3198647925`** (2026-12-08T10:44:33Z) |
| Разница | `$0.1277777776` — хранение двух томов и хвост предыдущих расчётов; GPU в сессии не запускался |
| Pod-ы | 0 до и после (`cleanup.json`) |
| Тома | `y92bt25ru8`, `uwgeaie5b0` — сохранены |
| Стоимость хранения | ≈ `$0.009722/час` |
| Доступно GPU-часов | 0.60 при `$2.19/час` |

## 9. Установленная версия и публикация

- Версия: **1.2.9**; путь `%LOCALAPPDATA%\Programs\Canalla LLM\`.
- Desktop SHA-256: `1db9e6177874ed320ac4a6ed74451acfb72e2746ddb864bf6c701078bd80a3e9`.
- Sidecar: `d6e2896e38825a1d331d5466652542fbc81484de6dfde5d3d96a2755287ec55d`.
- Installer: `47d7e3db…`, 94 938 659 B, подпись production-ключом.
- Health: `ok`, `source_digest=6e265adf…`, `instance=3623e223…`.
- Данные: сохранены (`data_preserved=true`, `content_mismatch=[]`), integrity ok, FK 0, alembic 0019.
- Release: https://github.com/volkrist/canalla-llm/releases/tag/v1.2.9
- Updater feed: **не содержит 1.2.9**; для 1.2.7 отвечает 204, для 1.0.0 отдаёт 1.2.6.

### Как пользоваться

Запустите **Canalla LLM** из меню «Пуск». Приложение уже 1.2.9 и использует существующие данные.
В «Настройки → Разрешения» выдайте постоянные правила для рабочей папки — после этого обычные
операции в этой области не должны спрашивать подтверждение. Необратимые и системные действия
по-прежнему требуют подтверждения.

## 10. Что осталось незавершённым (типизировано)

| Пункт | Тип | Что сделано | Что мешает | Следующий шаг |
|---|---|---|---|---|
| A02/A03/A08/A10/A11/A13/A25 на 1.2.9 | `TEST_NOT_RUN` | сборка собрана и установлена; evidence 1.2.8 сохранён | нужен model-driven прогон на 1.2.9 | один Pod, 5 сценариев, ~$1.1 |
| A06/A07 Tor через продукт | `IMPLEMENTATION_MISSING` | transport probe работает | нет product-path и browser-lifecycle артефакта | harness + 1 LIVE |
| A09 native GUI | `IMPLEMENTATION_MISSING` | browser computer use работает | нет native-host GUI артефакта | host-loop harness + 1 LIVE |
| A14/A15/A16/A17 | `TEST_NOT_RUN` | supervisor исправлен; старый артефакт SCRIPTED | нет длинной model-driven задачи | один длинный прогон (~$1.3) |
| A20/A21/A23 | `IMPLEMENTATION_MISSING` | обработчики готовы | нет артефактов испытаний | бесплатные harness + LIVE |
| A24 | `TEST_NOT_RUN` | kill+resume доказан | пользовательский Pause/Stop не проверен | native harness |
| A26 | `IMPLEMENTATION_MISSING` | строгий критерий | нет независимого контроллера | серверный lease/watchdog |
| A31 updater | `EXTERNAL_ACCESS_BLOCKED` | GitHub Release опубликован | feed на Gateway, нет серверного доступа | деплой записи feed |
| A04 | `PRODUCT_DEFECT` (частично) | 2/3, типизированный отказ | Python 3.13 источник не найден | доработка search chain |

Оценка полной LIVE-сессии: **0.55–0.65 GPU-часа ≈ $1.20–1.42** при текущих ценах, без гарантии
завершения длинной задачи. Баланса `$1.32` хватает впритык и не покрывает Tor + GUI + аудит.

## 11. Независимая воспроизводимость

- `artifacts/acceptance-127/live/gate-current.json` — матрица и вердикты.
- `artifacts/acceptance-127/live/gate-selftest.json` — негативные регрессии.
- `artifacts/acceptance-127/live/exe-identity-1.2.9.json` — идентичность установленного EXE.
- `artifacts/acceptance-127/rollout-apply-1.2.9.json` — реальное обновление и сохранность данных.
- `artifacts/acceptance-127/live/cleanup.json` — Pod=0, тома сохранены.
- `artifacts/acceptance-127/live/publication-1.2.9.json` — проверка скачанных артефактов.
- `artifacts/acceptance-127/release-1.2.9/SHA256SUMS` — хеши.
- `artifacts/agent-state.json` — каноническое состояние, `scripts/agent_state.py --validate`.

## 12. Правило отчётности

Отчёт создан по действующему правилу: без запроса подтверждения, с копиями на Desktop и в
`artifacts/reports/`, только наблюдаемые данные, ни один `BLOCKED`/`NOT_TESTED` не повышен до
`PASS`, секретов нет. Полная приёмка не заявляется.
