# Отчёт Canalla LLM 1.2.7 — исправление пользовательских дефектов и новый артефакт

## 1. Метаданные

| Поле | Значение |
|---|---|
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на старте блока | `b40889c` |
| HEAD после блока | `b494e9d` (+ этот отчёт) |
| Продуктовые коммиты блока | `f4f65c2` (лимиты, категории, пути, прокрутка), `287c738` (Tor Search по умолчанию) |
| Артефакт | `Canalla LLM_1.2.7_x64-setup.exe`, **94 881 054 B** |
| SHA-256 | `9d094a46479726f22a2e224f0031850001ba41f400ecfe0633c7c151dfba5b62` |
| Sidecar | `alex-backend.exe` sha256 `03038da2d3bc76c53c0023ec0a768d6cd613cfaeb360b55fa000d5b5d6e9c566` |
| Миграции | head **0019** (было 0018) |
| Updater key | `9B328EFF111D1FB2`, подпись проверена |
| Установленная production | **1.2.6**, exe от 12 Nov 2026 — **не изменялась** |
| Release gate | **22/22, 0 FAIL, 0 BLOCKED** на этом установщике |
| VM | `VM INTERACTIONS = 0`, `VM TESTING = EXCLUDED BY OWNER` |

## 2. Главное

Владелец запускал **установленную 1.2.6**, поэтому не видел ни разрешений 1.2.7, ни
исправлений — это первая причина расхождения со «успешной приёмкой». Второй причиной были
реальные дефекты, которые этот блок исправил в коде:

1. **Задача останавливалась на 40 вызовах / 20 файлах / 30 минутах.** Бюджеты теперь
   nullable: `NULL` = «без фиксированного лимита», и исполнитель не имеет с чем сравнивать.
   В реальном окне задача выполнила **47 вызовов и записала 45 файлов** — `COMPLETED`, все три
   максимума `null`, без `task_budget`. Resume больше не пересоздаёт лимит 40.
2. **«Разрешить один раз» на каждое действие.** Появилось разрешение **категории** действий в
   рабочем пространстве. Один клик «запись файлов» покрыл **46** вызовов write/create; диалог
   больше не появлялся. Необратимые, credential- и системные действия категорией не покрываются.
3. **«Путь недоступен или запрещён».** Отказ теперь типизирован (`path_not_absolute`,
   `path_parent_traversal`, `path_unc`, `path_invalid`, `access_denied`, `secret_path`) и
   показывает путь и причину; добавлены режимы доступа: только workspace, workspace + выбранные
   каталоги, все файлы пользователя Windows (явный выбор, ACL остаются главными).
4. **«Tor search не настроен».** Вместо пустого списка поставляется законный провайдер по
   умолчанию (Ahmia, только через SOCKS5h); оператор по-прежнему может задать свой файл.
5. **Интерфейс задачи.** Строка бюджета печатает фактические числа и «без лимита» вместо
   выдуманного знаменателя; история событий получила собственную прокрутку, клавиатурный фокус
   и кнопку «К последнему событию», автоскролл не сбивает читающего старые события.

Backend: **1318 passed, 4 skipped**. Gateway 262. Rust 139. Vitest 334. Playwright 29/29.
Ruff/format/tsc/prettier/vite чисто. Миграция `0016 → 0019` проверена на копии production:
135 сообщений и 56 чатов совпали построчно, integrity ok, FK 0, повторный старт не мигрирует.

## 3. Что сделано (требование → результат → доказательство)

| Требование | Результат | Доказательство |
|---|---|---|
| Убрать фиксированные task limits | nullable-бюджеты, настройки, «без лимита» | `0019_unlimited_task_budgets.py`, `long-task-e2e.json` |
| Задача > 40 вызовов | 47 вызовов, COMPLETED | тот же JSON |
| Задача > 20 файлов | 45 файлов | там же |
| Не заменять 40 на другое число | `null`, UI «без лимита», статус без знаменателя | `status.py`, `TaskPanel.tsx` |
| Категорийные разрешения | write/command/python/test/git/install/browser/network/gui/security/gpu | `permissions.py`, диалог, `permissions-task-e2e.json` |
| 50 последовательных действий | 47 вызовов при одном разрешении категории | `long-task-e2e.json` |
| Сохранение правил после restart | правила в `tool_permissions`, переживают restart | backend-тесты, E2E |
| Отзыв | `DELETE /tools/permissions`, диалог возвращается | `permissions-task-e2e.json` |
| Понятные ошибки пути | 6 типизированных кодов + путь в UI | `test_127_unlimited_limits.py` |
| Режимы доступа к файлам | workspace / selected / all_user_files | `policy.py`, `PermissionsSettings.tsx`, тест |
| Tor Search | дефолтный провайдер Ahmia через SOCKS5h | `config.py`, `test_127_tor_search_default.py` |
| Прокрутка истории | свой scrollbar, pinned-автоскролл, кнопка вниз | `TaskPanel.tsx`, `styles.css` |
| Новый артефакт | 9d094a46…, gate 22/22 | `release-gate-1.2.7-287c738.txt` |
| Миграция на копии | 0016→0019, данные идентичны | `migration-rehearsal.json` |

## 4. Артефакт и проверки

- Установщик `9d094a46…`, 94 881 054 B, собран из `287c738` с
  `ALEX_GATEWAY_URL=https://gateway.12testers.store`, подписан `9B328EFF111D1FB2`.
- Gate: 22 шага, **0 FAIL, 0 BLOCKED**. `pytest.backend`, `pytest.gateway`, `rust.check`,
  `rust.test`, `frontend.vitest`, `tsc`, `prettier`, `vite`, `playwright`, `sidecar.stamp`,
  `packaged.gateway_url`, все artifact-шаги — PASS.
- Backend: 1318 passed / 4 skipped. Gateway: 262. Rust: 41+82+16. Vitest: 334.
- Нативные harness-ы на **собранном бинарнике**: `permissions_e2e_host` PASS,
  `permissions_task_e2e` PASS, `long_task_e2e` PASS (47/45/null).
- Production **не тронута**: 1.2.6, alembic 0016; baseline перед блоком — 2 пользователя,
  56 чатов, 135 сообщений, 31 задача, integrity ok, FK 0.

## 5. Деньги и инфраструктура

- Баланс RunPod: **$3.8417960309**, `pods_active = 0`, `GET /v2/pods = []`.
- Записи провайдера за сутки: GPU **$0.804060**. Это не расход этого блока: монитор ёмкости
  завершился 28.11 в 18:30Z без GO, ни один Pod этим блоком не создавался; трата относится к
  использованию продукта владельцем.
- Тома `y92bt25ru8` (US-MO-1) и `uwgeaie5b0` (US-TX-3) не изменялись, новых не создавалось.
- Политика: ≤ $2.19/ч по умолчанию; один Pod; без пополнений и отрицательного баланса.

## 6. Честные уровни готовности

| Пункт | Уровень | Причина |
|---|---|---|
| P0 лимиты задач | **PASS** | 47 вызовов / 45 файлов / `null`, COMPLETED |
| P1 пути и режимы доступа | **PASS (unit+policy), E2E частично** | типизированные ошибки и режимы; E2E на all_user_files не прогонялся |
| P2 постоянные разрешения | **PASS** | одна категория покрыла 46 действий, отзыв проверен |
| P5 Tor Search | **PASS (unit) / NOT_TESTED (live)** | провайдер поставляется; живой запрос через Tor не выполнялся |
| P6 статус задачи | **PASS (частично)** | фактические счётчики и «без лимита»; расширенный список фаз уже был |
| P7 прокрутка | **PASS** | собственная прокрутка, pinned-автоскролл, кнопка |
| P3 самообеспечение инструментами | **NOT_STARTED** | отдельный сценарий установки зависимостей не реализован |
| P4 полный web research | **NOT_TESTED** | требует реальной модели и сети |
| P8 аудит 12testers.store | **NOT_TESTED** | требует реальной модели; budget-блокер устранён |
| P9 сжатие контекста | **NOT_VERIFIED** | существующий механизм не перепроверялся этим блоком |
| P11 model-driven приёмка | **NOT_TESTED** | GPU-прогон в этом блоке не выполнялся |
| Обновление production | **НЕ ВЫПОЛНЕНО** | нет LIVE-приёмки финального кода; production не тронута |
| Публикация | **NOT_RUN** | нет workflow-scope |

## 7. Что осталось и почему

1. **Model-driven приёмка на реальной Qwen** (P4/P8/P11): длинная разработка, аудит
   `https://12testers.store/`, Tor-поиск, установка зависимости. Нужен один Pod ≤ $2.19/ч
   (баланс $3.84 допускает короткую сессию); harness-ы готовы, блокеров в коде больше нет.
2. **P3 самообеспечение инструментами** — отдельная реализация (package manager + проверка).
3. **P9** — подтвердить сжатие контекста на длинной задаче.
4. **Обновление production** — только после LIVE и при свежем backup; `rollout-1.2.7.ps1`
   уже отказывает без LIVE-доказательства для конкретного бинарника.

## 8. Воспроизведение

```powershell
# backend и фронтенд
cd apps\backend; .venv\Scripts\python.exe -m pytest -q
cd ..\desktop; npx vitest run; npx playwright test

# длинная задача и разрешения на собранном бинарнике
powershell -File artifacts\acceptance-127\staging\refresh-stage.ps1
python artifacts\acceptance-127\staging\start_fake_detached.py
python artifacts\acceptance-127\live\long_task_e2e.py
python artifacts\acceptance-127\live\permissions_task_e2e.py

# миграция на копии production
python artifacts\acceptance-127\migration-rehearsal.py

# артефакт
powershell -File artifacts\acceptance-127\run-gate.ps1 -Commit 287c738
```

## 9. Правило отчётности

Данные только наблюдаемые. `NOT_STARTED`/`NOT_TESTED` не повышены до `PASS`; production не
изменялась; секретов и пользовательских данных в отчёте нет. Виртуализация не использовалась:
`VM INTERACTIONS DURING THIS DIRECTIVE = 0`.
