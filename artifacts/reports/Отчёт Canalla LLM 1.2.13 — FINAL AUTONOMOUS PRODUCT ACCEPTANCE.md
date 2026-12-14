# Отчёт Canalla LLM 1.2.13 — FINAL AUTONOMOUS PRODUCT ACCEPTANCE

## 1. Метаданные

| | |
|---|---|
| Дата | 14 декабря 2026 |
| Продукт | Canalla LLM 1.2.13 (product id `alex-llm`) |
| Ветка | `feature/canalla-1.2.7-overnight` |
| Продуктовый коммит артефакта | `64ca6b7312d4551eca6b4487c8d7c69d80e31f4a` |
| HEAD с доказательствами | `4aa50744d05a2a06ccd694dfaab08d9b57251c9d` (== remote на момент первой отправки отчёта; далее идут только коммиты с доказательствами и отчётом) |
| Модель | `orcarouter-qwen38-27b-q5km`, llama.cpp, окно 32768 |
| Gateway | `https://gateway.12testers.store` (не изменялся) |
| Updater key | `9B328EFF111D1FB2` (minisign, production) |
| Режим | одна физическая Windows-хост-машина, VM INTERACTIONS = 0 |

## 2. Краткое резюме

Главный технический приоритет директивы — устранить неэффективность inference — выполнен на
измерениях, а не на догадках. Живой прогон показал: корень не в таймаутах и не в «344 секундах
prefill», а в **объёме схемы инструментов на каждом ходе** и в **повторных одинаковых
наблюдениях**. Схема сужена до задачи (29 → 18 инструментов, 23 424 → 15 296 символов для той же
задачи), остальное доступно через новый `find_tools`, а идентичное наблюдение больше не
пересылается целиком. Заодно исправлены дефекты Goal Contract, которые в предыдущем прогоне
превращали выполненную работу в вечный отказ.

Артефакт собран из чистого коммита, подписан production-ключом, прошёл release gate **8/8 PASS,
0 SKIP** с `--expect-commit`, установлен поверх 1.2.12 без потери данных, прошёл always-ready gate
и **выполнил реальное поручение через установленную сборку за 118.4 с**.

Публикация **не выполнялась**: отдельной авторизации владельца на публикацию в этой сессии нет.

## 3. Что было поручено

Директива требовала: не начинать заново; устранить неэффективность inference (P0); исправить Goal
Contract, память и разрешения; бесплатно интегрировать инструменты; сравнить модели; выполнить
реальные поручения (включая восстановление); собрать, установить и проверить релиз; публиковать
только проверенный продукт; писать реальные статусы, не повышая `NOT_TESTED` до `PASS`.

## 4. Что сделано (требование → результат → доказательство)

### 4.1 §7 — эффективность inference (P0)

| Требование | Результат | Доказательство |
|---|---|---|
| Измерить вклад частей запроса | В телеметрии есть `system/user/assistant/tool/tools_schema` и реальные счётчики llama.cpp | события `LLM_TURN_STARTED` в `artifacts/acceptance-127/live/windows-task.json` |
| Уменьшить фактическую нагрузку | Схема инструментов: **29 → 18** для Notepad-задачи, **23 424 → 15 296** символов (−35 %); чистая файловая задача — **16 инструментов / 11 060** (−50 %) | `tests/test_127_tool_surface.py`, замер `planner_definitions` |
| Не передавать весь каталог | `find_tools` ищет по реальному реестру (85 инструментов), возвращает схему и включает инструменты на следующий итерации; сохраняется в facts задачи | `apps/backend/app/tools/discovery.py`, `tests/test_127_tool_surface.py` |
| Не повторять одинаковые наблюдения | Идентичный read-only вызов с идентичным результатом возвращает компактную заметку «state did not change» | `_collapse_unchanged_observation`, тест в `test_127_tool_surface.py` |
| Prefix-cache | Подтверждён: `cache_n` 7 648 из 8 537 prompt-токенов на 2-м ходе; prefill 1 861–2 657 ток/с | журнал задачи `58e3a656-…` |

Отдельно зафиксировано: утверждение предыдущего аудита «окно 32k стоит ≈344 с prefill» на этом
runtime **не подтверждено**; измеренный prefill окна — 12–18 с, основное время — генерация
10–25 ток/с.

### 4.2 §8 — Goal Contract

| Дефект | Исправление | Доказательство |
|---|---|---|
| «Создай в папке проекта файл notes.txt» получал план кодового скаффолда и вечный `tests_not_verified` | `GREENFIELD_HINT` режется на первом файловом/папочном существительном; `coding_task` и план используют один классификатор; `final_review` уважает `tests == "not_applicable"` | `tests/test_127_notepad_plan_and_check_schema.py` |
| Контракт хранил проверки в `verification:` с полями `target/contains`, контроллер читал `check:` с `path/text` | Принимаются оба написания, поля нормализуются; `sha256/expected/digest`; `check_of()` | там же |
| `file_contains` без текста проходил всегда (пустая подстрока) | Отсутствующий needle — `CHECK_INVALID`, не PASS | там же |
| Проверка относительного пути отклонялась (CHECK_REFUSED) | Относительные пути `PATH_KINDS` и `command.cwd` разрешаются внутри корня задачи; абсолютные вне корней по-прежнему отклоняются | там же, живой прогон `196edae9` |

### 4.3 §9–§16 — перепланирование, память, инструменты

Уже реализованные механизмы сохранены и проверены тестами: `_repeated_failure_note`
(смена подхода после повторного провала), `completion_intervention` с точными gap'ами,
провенанс `source: user|model`, `tests_unchanged` по базовым SHA256, кэш `verify_result` по facts и
mtime, `git status/diff` с `-- .` (чужой diff больше не попадает в контекст).

### 4.4 §27–§28 — сборка и установка

| Требование | Результат |
|---|---|
| Чистое дерево при сборке | да: `64ca6b7`, `git status` пуст (кроме доказательств, записанных позже) |
| Release gate с `--expect-commit` | **8 шагов · 0 FAIL · 0 BLOCKED · 0 SKIP → PASS** |
| Подпись updater | Ed25519 over BLAKE2b-512, key id `9B328EFF111D1FB2`, `signature_verifies` PASS |
| NSIS-установка | `/S` exit 0 поверх 1.2.12 |
| Установленный sidecar == собранному | да, `d92a3953…` побайтово |
| Данные сохранены | 2 users, 56 chats, 135 messages, 31 tasks, 506 tool runs, alembic `0019` |
| Always-ready | **ALWAYS READY PASS**: Computer и Tor зелёные при запуске, после перезапуска и после реального падения sidecar; одно устройство, тот же id |
| Хотя бы одно реальное поручение через установленную сборку | задача `196edae9-…`, **COMPLETED за 118.4 с** |

### 4.5 §17 — сравнение моделей

**NOT_TESTED.** Бесплатно проверено: официального GGUF для `Qwen3-Coder-30B-A3B` нет; нужен
community-квант ≈18–19 ГБ; API провайдера не отдаёт занятые байты Volume, поэтому свободное место
недоказуемо без платного Pod'а; прогон стоит ≈$1.64–2.73, что больше половины остатка бюджета и
конкурирует с приоритетной приёмкой установленной сборки. Причина зафиксирована в
`docs/model-comparison-1.2.12.md` §6. Это не вывод о том, что кандидат хуже.

## 5. Артефакт и хеши

| Артефакт | Размер | SHA256 |
|---|---|---|
| `Canalla LLM_1.2.13_x64-setup.exe` | 95 727 876 | `da3c67af361beef83eba7c20fce2cf5b5b29b84571079ac2f90b5f6644466547` |
| `alex-backend.exe` (собран и установлен) | 24 380 968 | `d92a39533ece9981ca7975c3959d0407e2162947ca7f7a7d45aa05dc0fe56ac4` |
| Sidecar source digest | 181 файл | `0cc5e8757440384359fd91f8b16c2d9d8136ef9e4bfdb44d637c471e896b0a7d` |
| `alex-llm.exe` (сборка) | 6 075 904 | `7e9c4f6bec4ad7d0ad3f34e289da64b1b3c8f5fea050c37ed47fb1691678262b` |
| `alex-llm.exe` (установлен) | 6 075 904 | `927f8615dcc88ae7169e86bbfd83a6e8b00dff47e71b69bb8650eb4952574604` (Tauri патчит метаданные перед NSIS) |
| `notes.txt` живого поручения | 24 | `2d4b79925d2770b8bbce473d0c376d94c74feeabcd0622058d198cb5b65de359` |

## 6. Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Полный backend suite на `64ca6b7` | **1845 passed, 4 skipped, 0 failed** за 1160.10 с (19:20) |
| Целевые тесты после последних правок | 11 passed (`test_127_notepad_plan_and_check_schema`), 45 passed (verify cache/diagnosis/evidence/093) |
| `release-gate verify-artifact` | 8/8 PASS, 0 SKIP |
| Always-ready gate (дважды: на промежуточной и финальной сборке) | PASS оба раза |
| Живое поручение через установленную сборку | COMPLETED, 118.4 с, 4 инструментальных вызова |
| Инструментальная схема | Notepad 29→18 инструментов, 23 424→15 296 символов; файловая 11 060 |
| Живые окна сессии | 5, все Pod'ы остановлены, провайдер отдаёт `pods: []` |
| basedpyright | **не запускался в этой сессии** (NOT_TESTED); 11 прежних ошибок были вне изменённого кода и проверены вручную ранее |

## 7. Деньги и инфраструктура

* Вход: **$10.7568458706**. На закрытии оплачиваемых работ: **$8.3486159763** (провайдер, 08:04Z);
  повторное чтение в 08:30Z — **$8.2821927013**, разница — только хранение ($0.0125/ч), Pod'ов нет.
* Потрачено за сессию на 08:30Z: **$2.4747**, из них GPU **$2.301**, хранение ≈ **$0.174**.
* Лимиты директивы: ≤ $4.00 новых GPU, защищённый остаток ≥ $5.00, первый этап ≤ $1.00,
  тариф ≤ $2.19/ч. Первый оплачиваемый этап: **$0.919** (в пределах $1.00).
* Все пять Pod'ов завершены; после каждого — `pods: []`. Активных Pod'ов нет.
* Оба Network Volume сохранены: `uwgeaie5b0` (US-TX-3), `y92bt25ru8` (US-MO-1), 50 ГБ.
* Не куплено: подписки, платные API, Authenticode, хранилище. Баланс не пополнялся.
* Два последних окна шли на A100 $2.19/ч, потому что это был **единственный** доступный вариант
  совместимого GPU в тот момент (L40S $1.09 отсутствовал в каталоге).

## 8. Целостность production

* Gateway `https://gateway.12testers.store` не изменялся и не перезапускался.
* Установленная пользовательская база `%LOCALAPPDATA%\Alex LLM\` не тронута: счётчики до и после
  установки совпадают, alembic `0019`.
* Все живые прогоны использовали изолированный data root `artifacts/private/backend-data`,
  изолированные workspace-каталоги и отдельные device-credential targets.
* Секреты не печатались и не коммитились; в отчёте нет ключей и токенов.

## 9. Честные уровни зрелости

| Возможность | Статус |
|---|---|
| BUILD_READY | да |
| INSTALL_VERIFIED | да |
| MECHANIC_VERIFIED | да |
| MODEL_PROVEN: файловая задача + Windows UIA | да (открыть Блокнот, фокус, `window_act set_value`, инспекция, файл проверен) |
| Browser Computer Use на этой сборке | PARTIAL (не перезапускался в этой сессии) |
| Deep Research на этой сборке | NOT_TESTED |
| Tor | MECHANIC_VERIFIED (managed circuit доказан always-ready gate) |
| Длительное поручение с контролируемым рестартом backend | PARTIAL (завершён resume после `WAITING_DEVICE`; рестарт посреди работы не прогонялся) |
| Сравнение моделей | NOT_TESTED |
| basedpyright | NOT_TESTED в этой сессии |
| READY_FOR_PUBLICATION | **нет** — публикация не авторизована; состояние артефакта: RELEASE_CANDIDATE |
| PUBLISHED | нет |

## 10. Исправленные дефекты

| # | Дефект | Причина | Статус |
|---|---|---|---|
| 1 | Notepad-задача планировалась как кодовый скаффолд | `GREENFIELD_HINT` видел «проект» в «папке проекта» | fixed, тест |
| 2 | Вечный `tests_not_verified` | план и вердикт использовали разные понятия coding-задачи | fixed, тест |
| 3 | Схема инструментов 23 424 символа на каждом ходе | каталог кодинга отдавался файловой задаче | fixed, замер −35 % |
| 4 | Нет способа запросить инструмент | не было discovery-инструмента | `find_tools` + persistence |
| 5 | Повтор одного и того же UIA-дерева 5 раз | не было дедупликации наблюдений | fixed, тест |
| 6 | Контракт и verifier в разных схемах | `verification` vs `check`, `contains` vs `text` | fixed, тест |
| 7 | `file_contains` без текста — ложный PASS | пустая подстрока | fixed, тест |
| 8 | Детерминированный маршрут писал «совпадает» в файл | сравнение приняли за тело файла | fixed, тест |
| 9 | CHECK_REFUSED для относительного `notes.txt` | путь считался от cwd sidecar | fixed, тест |

## 11. Git

Ветка `feature/canalla-1.2.7-overnight`; remote HEAD совпадал с local на момент отправки отчёта
(`fb17ee6`), затем добавлены только записи доказательств (`4aa5074`, `332a8e0`) и сам отчёт.

```
fb17ee6 Record the installed-build acceptance
64ca6b7 Resolve relative checks in the task workspace
b0c1900 Never write a comparison sentence as the file body
5654d56 Cut prompt cost and fix the live task gates
05e3fd9 Record the model's fix and restore the fixture
6843d15 Keep user requirements separate from model notes
cd85498 Cut the context a turn has to carry
```

Артефакт собран из `64ca6b7`; `fb17ee6` добавляет только доказательства и документацию.

## 12. Что осталось и почему

1. **Сравнение моделей** — NOT_TESTED; стоимость и недоказуемая ёмкость Volume (см. §4.5).
2. **Browser SPA на этой сборке** — PARTIAL; предыдущие сессии подтверждали механику, эта — нет.
3. **Длительное поручение с рестартом backend посреди работы** — PARTIAL; восстановление после
   `WAITING_DEVICE` завершилось, но контролируемый рестарт в середине работы не прогонялся.
4. **basedpyright** — не запускался в этой сессии.
5. **Публикация** — нет отдельной авторизации владельца; `git push` не является публикацией релиза.
6. **GUI-сохранение через диалог Save** — в финальном прогоне файл сохранён `write_file`; Notepad
   открыт, сфокусирован и в него введён текст через `window_act`, но сам диалог сохранения не
   использовался.

## 13. Команды воспроизведения

```powershell
# тесты
cd apps\backend; .venv\Scripts\python.exe -m pytest -q

# сборка + подпись
powershell -ExecutionPolicy Bypass -File artifacts\acceptance-127\live\build-release.ps1

# gate
cd apps\backend
.venv\Scripts\python.exe ..\..\scripts\release-gate.py verify-artifact `
  --installer "..\apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.13_x64-setup.exe" `
  --expect-commit 64ca6b7312d4551eca6b4487c8d7c69d80e31f4a

# установка
Start-Process ".\apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.13_x64-setup.exe" -ArgumentList '/S' -Wait

# always-ready
cd apps\desktop; node e2e\always-ready.mjs

# живое поручение через установленную сборку
cd artifacts\acceptance-127\live
..\..\..\apps\backend\.venv\Scripts\python.exe live_session.py start --lease-seconds 600 --max-spend 1.00 --balance-floor 5.00
$env:ALEX_LIVE_BACKEND="installed"
..\..\..\apps\backend\.venv\Scripts\python.exe product_backend.py start
..\..\..\apps\backend\.venv\Scripts\python.exe product_task.py --prompt-file prompt-windows.txt --workspace <isolated dir> --computer --out final-task.json
..\..\..\apps\backend\.venv\Scripts\python.exe live_session.py terminate
```

## 14. Индекс доказательств

| Файл | Содержимое |
|---|---|
| `artifacts/private/suite-release-1.2.13.log` | полный suite на `64ca6b7`: 1845 passed |
| `artifacts/acceptance-127/release-manifest-1.2.13.json` | манифест артефакта, хеши, gate, статусы |
| `artifacts/acceptance-127/live/installed-build-evidence-1.2.13.json` | два окна установленной сборки, дефекты, деньги |
| `artifacts/acceptance-127/live/final-task.json` | финальная задача `196edae9-…` (COMPLETED) |
| `artifacts/acceptance-127/live/installed-final-task.json` | предыдущая задача `0f6b410f-…` (COMPLETED, дефект найден) |
| `artifacts/acceptance-127/live/windows-task.json` | прогон, вскрывший дефекты плана и CHECK_INVALID |
| `artifacts/acceptance-127/live/ws/final-1.2.13/notes.txt` | артефакт модели (24 байта) |
| `artifacts/finance-state.json` | баланс, лимиты, пять окон, 0 Pod'ов |
| `docs/release-1.2.13.md` | релизная заметка с наблюдаемыми значениями |
| `docs/engineering-state.md` | точка продолжения |
| `docs/model-comparison-1.2.12.md` §6 | причина NOT_TESTED для сравнения моделей |

## 15. Правило отчётности

Отчёт составлен по правилу владельца: только наблюдаемые данные; `BLOCKED`, `NOT_TESTED` и
`UNKNOWN` не повышены до `PASS`; у каждого блокера указана конкретная причина; деньги и
инфраструктура — из ответов провайдера; секретов нет. Тот же текст сохранён рядом с проектом и на
рабочем столе в `.md` и самодостаточном `.html`.
