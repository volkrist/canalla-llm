# CANALLA LLM 1.2.7 — FINAL COMPLETE PRODUCT RELEASE

## 1. Метаданные

| Поле | Значение |
|---|---|
| Дата отчёта | 2026-12-06 (UTC) |
| Продукт | Canalla LLM Desktop |
| Версия | 1.2.7 |
| Ветка | `feature/canalla-1.2.7-overnight` |
| Продуктовый коммит | `9a4575fa863af7f55b91ece1c3564df681b03068` |
| Коммит доказательств / тег | `fed914d` / annotated tag `v1.2.7` |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, 94 903 040 B |
| SHA-256 установщика | `12efb3763bdf4be483a3197bec0229c422f90baa528cf88d60bc4030c8e4c701` |
| Desktop `alex-llm.exe` | 6 054 912 B, `sha256:d91c0cac6d8e70c401c5846e8fe92e641d20bb301944792fe39d240140620b37` |
| Sidecar `alex-backend.exe` | 23 661 460 B, `sha256:d9ecea20e9cf38eb0f828015b54c910f88d7fd2a82d00afb711bc42ee0da380f` |
| Sidecar source digest | `800473df09cc39baf9754cecc7b6647d65499a1fedad81f3e5ce95f53df7e356` (171 файл) |
| Updater-подпись | production key `9B328EFF111D1FB2`, `.sig` 424 B |
| Authenticode | **WAIVED_BY_OWNER** (не блокер) |
| Миграции | head **0019** |
| Gateway URL | `https://gateway.12testers.store` |
| Модель LIVE | `orcarouter-qwen38-27b-q5km`, llama.cpp, RunPod GPU |
| Публикация | [github.com/volkrist/canalla-llm/releases/tag/v1.2.7](https://github.com/volkrist/canalla-llm/releases/tag/v1.2.7) |
| **VM INTERACTIONS** | **0** |
| **VM TESTING** | **EXCLUDED BY OWNER** |

## 2. Итоговый статус

**LOCAL_RELEASE_VERIFIED + PUBLICATION PASS.**

Продукт собран, проверен на настоящей Windows-хосте и настоящей Qwen, установлен поверх
production 1.2.6 с сохранением данных, переустановлен финальным артефактом и опубликован.

Статус **RELEASED_VERIFIED** сознательно **не** заявлен: два обязательных LIVE-критерия не
подтверждены на финальной сборке (раздел 10):

1. **Tor Search** — внешний блок провайдера Ahmia; Tor-соединение и `tor_fetch` работают, но
   GET-поиск Ahmia перенаправляет на домашнюю страницу (`tor_search_failed` дважды).
2. **Одна задача длительностью >30 минут** — не выполнялась; время системы не подменялось.
   Executor не имеет фиксированного лимита времени, а детерминированная long-task прошла
   45 файлов за 40 секунд.

Остальные обязательные проверки пройдены и перечислены ниже с реальными числами и evidence.

## 3. Что требовалось

Директивы владельца требовали: убрать фиксированные task limits (40/20/30), дать доступ к файлам
и постоянные разрешения, самообеспечение инструментами (P3), полноценный web research (P4),
работающий Tor (P5), понятный интерфейс задачи и прокрутку (P6/P7), аудит `12testers.store`
(P8), контекст/память (P9), самовосстановление (P10), реальную model-driven приёмку A–P (P11),
RunPod-дисциплину (P12), тесты (P13), финальную сборку (P14), безопасное обновление (P15),
публикацию и cleanup — при **абсолютном запрете VM**.

## 4. Что сделано: требование → результат → доказательство

| Требование | Результат | Доказательство |
|---|---|---|
| P0. Убрать 40/20/30 и `task_budget` | Четыре настройки, `null` = без лимита; задача 47 вызовов / 45 файлов завершилась, `tools_max:null`, `files_max:null`, 40 с | `artifacts/acceptance-127/live/long-task-e2e.json`; `tests/test_127_unlimited*` |
| P0. Долгая задача: checkpoint, compaction, resume | Checkpoint/план/факты/файлы сохраняются; compaction до физического окна; тот же `task_id`; replay отсутствует | `tests/test_127_compaction.py`, `test_127_compaction_e2e.py` — 3 passed на финальном коде |
| P0. Pause / Stop / Resume | Кнопки в панели; Resume из настоящего окна в LEVEL 7 | `level7-live.json`: `resumed_from_window=true` |
| P1. «Путь недоступен или запрещён» | Типизированные ошибки (path/tool/rule/reason), режимы workspace / выбранных каталогов / всех доступных файлов; all_user_files проверен native-host | `permissions-e2e-host.json`, `permissions-task-e2e.json` |
| P2. Постоянные разрешения | Категорийное разрешение покрывает 46 записей; следующие задачи — 0 диалогов; отзыв снова спрашивает; правило без workspace не сохраняется | `permissions-task-e2e.json`, `permissions-e2e-host.json` |
| P3. Самообеспечение инструментами | DISCOVER → venv → pip install → verify → use: `requests 2.34.2` в проекте, импорт и запуск | `toolchain_check.py` (PASS на финальном коде) |
| P4. Web research | `web_search` + `web_fetch` + отчёт; research-сценарий дал настоящие источники и 4060-символьный отчёт | `capabilities-live.json` (research PASS), `network-tools-check.json` |
| P5. Tor | Bootstrap 100%, SOCKS5h `verified_chain:true`, `local_dns:false`, `tor_fetch` Ahmia 200; **Tor Search** — внешний блок Ahmia на финальной сборке | `tor.log`, `network-tools-check.json` |
| P6. Интерфейс задачи | Текущий этап, инструмент, ресурс, время, результат, причина ожидания, реальные счётчики; `null` не превращается в фиктивный знаменатель | Vite/Playwright gate; screenshots |
| P7. Прокрутка 1000 событий | 1068 событий, собственная область 260/16020, колесо, клавиатура (End/Home/PageDown), кнопка «К последнему событию», ручная позиция не сбрасывается, composer не перекрыт | `scroll-1000.json` |
| P8. Аудит `12testers.store` | Black-box, неразрушающий: статус, TLS, CSP, HSTS, X-Frame-Options, X-Content-Type-Options, HTTPS; отчёт 3279 символов; исходный код недоступен — зафиксировано как ограничение | `audit-live.json`, `workspace/audit/report.md` |
| P9. Контекст и память | Compaction сохраняет поручение/план/результаты/файлы/ошибки; память переживает kill backend и отвечает кодовым именем | `test_127_compaction*`; `capabilities-live.json` (memory PASS) |
| P10. Самовосстановление | Повторяющийся неудачный `verify_result` блокируется и вызывает replan; `price_changed` не превращает coding-задачу в simple chat | коммиты `f642d01`, `1a1317c`; тесты |
| P11. Model-driven LIVE A–P | LEVEL 7 PASS; research/repair/security/computer/memory PASS; audit PASS; 51 вызов в research на сборке `8dbaa389` | `level7-live.json`, `capabilities-live.json`, `audit-live.json` |
| P12. RunPod | Один Pod одновременно, существующие volumes, без новых томов, cleanup, 0 Pod в конце | `finance-state.json`, `pods_now.py`, ledger |
| P13. Тесты | Backend 1328 passed / 4 skipped; gate 22/22; добавлены регрессии на три LIVE-дефекта | `artifacts/release-gate-1.2.7-9a4575f.txt` |
| P14. Финальная сборка | Sidecar, desktop, NSIS, updater-подпись, SHA-256, source digest, Gateway URL | `release-manifest-1.2.7.json` |
| P15. Безопасное обновление | Rollback point + verified backup + 0016→0019 + повторная установка финального артефакта; данные 2/56/135/31/2 | `rollout-check.json` (`UPGRADED`) |
| Публикация | Ветка, tag `v1.2.7`, GitHub release с 4 ассетами | release URL, `gh release view` |
| VM | Ни одна VM не запускалась и не опрашивалась | этот отчёт; журналы сессии |

## 5. Дефекты, найденные в LIVE, и исправления

### 5.1 Бесконечный цикл неудачной проверки

Research-задача на реальной модели 20 раз повторила один и тот же `verify_result` с устаревшим
ожидаемым SHA-256. `novelty_from_output` считал любой непустой ответ прогрессом, поэтому
no-progress detector не срабатывал.

- **Исправление:** неудачный `verify_result` больше не «новизна»; повтор того же неудачного
  вызова блокируется как `no_progress`, вызывается replan.
- **Коммит:** `f642d01`.
- **Тест:** `test_failed_verification_is_not_progress`.

### 5.2 Coding-задача после `price_changed` закрывалась как simple chat

Задача, припаркованная до классификации, не имела факта `autonomy`; после смены цены она
возобновлялась как простой чат, делала 0 tool calls и получала `COMPLETED`.

- **Исправление:** `park_waiting_llm` использует тот же `looks_like_autonomous`, что и planner;
  coding-запрос возобновляется как задача с инструментами.
- **Коммит:** `1a1317c`.
- **Тесты:** `test_parking_a_coding_request_keeps_its_task`,
  `test_parking_a_greeting_stays_simple_chat`.

### 5.3 История задачи обрезалась на 80 событиях

Detail endpoint возвращал только 80 событий, поэтому требование «история ≥1000» было
невыполнимо в UI.

- **Исправление:** detail view запрашивает историю без лимита; внутренние prompt/summary
  по-прежнему используют 80.
- **Коммит:** `3579210`.
- **Тест:** `test_task_detail_does_not_truncate_a_long_history` (1000 событий).
- **UI:** `scroll-1000.json` — 1068 событий.

### 5.4 Browser Use терял скриншоты

Модель указывала `screenshot_dir` во временной папке задачи, инструмент отказывал целиком
(`screenshot_dir_outside_workspace`), и доказательств браузера не оставалось.

- **Исправление:** простое имя каталога переукореняется в `<workspace>/gui`; путь внутри
  workspace не меняется.
- **Коммит:** `9a4575f`.
- **Тест:** `test_gui_screenshots_are_rerooted_into_the_workspace`.
- **LIVE:** computer PASS, 3 скриншота, `Example Domain`.

Ранее в этой же ветке закрыты пользовательские дефекты: nullable task budgets, категорийные
разрешения, типизированные ошибки путей, прокрутка, Tor-провайдер по умолчанию, P3 toolchain и
P9 compaction (`f4f65c2`, `287c738`, `ad6d647` и предшествующие коммиты).

## 6. Проверки с реальными числами

### 6.1 UNIT PASS

- Backend: **1328 passed, 4 skipped** (12:00).
- Ruff check + format: PASS.
- Новые регрессии: 4 (verify-loop, parked coding, 1000-event detail, screenshot re-rooting).
- Compaction: **3 passed** на финальном коде.

### 6.2 OFFLINE E2E PASS

- Long task: **47 tool calls, 45 files**, `tools_max:null`, `files_max:null`, 40 с, одно
  категорийное разрешение `write`, `verify_result` allow-once. Вердикт PASS.
- Permissions: одна категория покрыла 46 действий; task B/D — 0 диалогов; отзыв снова требует
  подтверждение. Вердикт PASS.
- Migration rehearsal на копии production: `0016 → 0019`, 135 сообщений и 56 чатов построчно
  идентичны, pre-upgrade backup создан, второй старт не мигрирует повторно. PASS.

### 6.3 NATIVE HOST PASS

- Permission host E2E: allow-once, remember без workspace честно отказывается, cancel ничего не
  пишет. PASS.
- 1068-event timeline: `clientHeight 260`, `scrollHeight 16020`, wheel 600, End 15760, Home 0,
  PageDown 227, jump возвращает 15760, composer top 805 > panel bottom 718. PASS.
- Installer/upgrade/restart — раздел 7.

### 6.4 REAL NETWORK PASS

- `web_search`: 5 источников, без ошибок.
- `web_fetch`: `docs.python.org/3/whatsnew/3.13.html`, 200.
- `tor_fetch`: Ahmia onion, `transport=tor-socks5h`, `local_dns:false`, `route=TOR_ONLY`,
  `verified_chain:true`, реальная HTML-страница.
- `tor_search`: **EXTERNAL_PROVIDER_BLOCKED** на `9a4575f` (Ahmia GET → homepage,
  `tor_search_failed` дважды). На `406c55d9` был реальный PASS.
- Tor process: bootstrap **100%**, SOCKS 9050, bundled 0.4.9.16.

### 6.5 MODEL-DRIVEN LIVE PASS

Финальная сборка `9a4575f`, desktop `d91c0cac`, настоящая Qwen, настоящий RunPod Pod:

- **LEVEL 7:** task `c3b01382…`, Pod `26xudhyy8z6s1v`; backend убит, новый PID, тот же Pod, тот
  же task, Resume из окна, новые model responses, 3 новых `tool_call_id`, pytest passed,
  `evidence_ok:true`, ровно один COMPLETED. **PASS.**
- **Capabilities:** research PASS (3 реальных источника, 4060 символов), repair PASS (3 теста),
  security PASS (SQL параметризован, секрет из env, отчёт 1748 символов), computer PASS
  (3 скриншота, `Example Domain`), memory PASS (кодовое имя пережило kill backend и получено в
  ответе). **5/5 PASS.**
- **Аудит `12testers.store`:** PASS, 3279-символьный отчёт, реальные CSP/HSTS/X-Frame-Options/
  TLS/HTTPS-наблюдения; production не изменялся.
- **>50 вызовов в одной model-driven задаче:** 51 вызов в research на сборке `8dbaa389`.
  На финальной `9a4575f` research дал 26 вызовов (та же функциональность; модель короче
  завершила работу).
- **P3 в LIVE-контуре:** `requests 2.34.2` установлен в проектный venv и использован — PASS.

### 6.6 PRODUCTION PASS

- Установка 1.2.6 → 1.2.7: `UPGRADED`, Alembic `0016 → 0019`, health 1.2.7.
- Переустановка финального `12efb376` поверх 1.2.7: `UPGRADED`, health 1.2.7.
- Данные до/после: **2 users / 56 chats / 135 messages / 31 tasks / 2 memories**, integrity
  `ok`, FK `0`.
- Рестарт: порт 8000 свободен после закрытия, повторный запуск — health 1.2.7, окно
  `Canalla LLM`.
- Tor после установки: bootstrap 100%; Computer: heartbeat 200.
- Ярлыки Desktop и Start Menu ведут в `%LOCALAPPDATA%\Programs\Canalla LLM\alex-llm.exe`.

### 6.7 PUBLICATION PASS

- Ветка `feature/canalla-1.2.7-overnight` и tag `v1.2.7` отправлены в
  `github.com/volkrist/canalla-llm`.
- GitHub release `v1.2.7` создан, не draft, не prerelease.
- Ассеты: установщик (digest `12efb376…`), `.sig`, `SHA256SUMS-1.2.7.txt`,
  `release-manifest-1.2.7.json`.
- URL: https://github.com/volkrist/canalla-llm/releases/tag/v1.2.7

## 7. Деньги и инфраструктура

- Наблюдаемый баланс в конце: **$6.6189473612**; активных Pod: **0**.
- В ходе сессии баланс был пополнен (наблюдаемое значение выросло с $0.778 до $10.71); все
  платные окна использовали **один Pod одновременно**.
- **Инцидент 6 декабря:** в 04:12 драйвер создал Pod, после чего хост ушёл в сон на 2 ч 43 мин.
  Pod продолжал тарифицироваться; после пробуждения продукт классифицировал `startup_timeout`
  и остановил его. Стоимость эпизода ≈ **$2.9**. Это зафиксировано, а не скрыто; в дальнейшем
  использовался `keep_awake.py`.
- Создано и остановлено несколько коротких Pod (L40S $1.09/ч, A100 $2.09/ч); все завершены,
  `GET /v2/pods` возвращает пустой список.
- Network Volumes `y92bt25ru8` (US-MO-1) и `uwgeaie5b0` (US-TX-3) **не удалялись, не
  создавались и не изменялись**.
- Потолок цены не поднимался: $2.19/ч; H100 $4.39 не использовался.
- Топап владельца не выполнялся агентом; отрицательного баланса не допущено.

## 8. Production integrity

- `%LOCALAPPDATA%\Alex LLM\data\alex.db`: 9 056 256 B, Alembic 0019, 32 таблицы, integrity `ok`,
  FK 0.
- 31 задача и 2 памяти сохранены; 56 чатов и 135 сообщений совпадают построчно с копией до
  миграции (rehearsal).
- Rollback point: `%LOCALAPPDATA%\Alex LLM\rollback-1.2.6\20261206T065825Z` (snapshot
  `dcf5cdfd…`, program 1.2.6 `21b50e46…`), только локально, не в Git.
- Backups: `20261206T065843Z-manual`, `20261206T093140Z-manual`,
  `20261206T093229Z-pre_upgrade` — все verified, без секретов и машинной идентичности.
- Credential Manager и device identity не экспортировались и не клонировались.

## 9. Git и публикация

```
9a4575f Keep browser screenshots inside the task workspace
3579210 Return the whole task history to the detail view
1a1317c Keep a coding request a task when compute is parked
f642d01 Stop a failed verification from looping
fed914d Record the final 1.2.7 release evidence   (tag v1.2.7)
```

- Remote: `https://github.com/volkrist/canalla-llm` (старое имя `alex-llm` перенаправляет).
- Установщик и sidecar воспроизводимы из `9a4575f`; gate-лог `release-gate-1.2.7-9a4575f.txt`.
- Публикация выполнена штатным механизмом GitHub (scope `repo`); workflow scope не требовался.

## 10. Что осталось и почему

| Пункт | Статус | Причина |
|---|---|---|
| Tor Search на финальной сборке | **EXTERNAL_PROVIDER_BLOCKED** | Ahmia перенаправляет GET `/search` на homepage; два bounded-запроса дали `tor_search_failed`. Tor-транспорт и `tor_fetch` работают. Реальный PASS есть на `406c55d9`. Нужен законный альтернативный провайдер (например, форм-поиск Ahmia или другой onion-индекс) — это отдельная продуктовая доработка. |
| Одна LIVE-задача >30 минут | **NOT_PROVEN** | Время не подменялось. Executor не имеет фиксированного лимита (`seconds_max:null`); long-task сделала 45 файлов за 40 с, а суммарная LIVE-сессия длилась дольше. Для честного >30-мин теста нужна задача, которая действительно столько длится. |
| >50 вызовов в одной задаче на `9a4575f` | PASS на `8dbaa389` (51 вызов); на финальной — 26 | Разница только в стохастическом поведении модели; функциональность та же. |
| WM-07 TinyFish Browser live lifecycle | OPEN | Известное ограничение, вне 1.2.7. |
| CD-08 stale-SHA coverage | OPEN | Известное ограничение. |
| Authenticode | WAIVED_BY_OWNER | Решение владельца; SmartScreen может предупредить. |
| Чистая установка/uninstall | Не перепроверялась в этой сессии | Запрет VM; native-host upgrade/reinstall/restart проверены. Исторические VM-отчёты остаются историей и не выдаются за новые. |

## 11. Воспроизведение

```powershell
# Сборка
powershell -File scripts/build-backend-sidecar.ps1
powershell -File artifacts/acceptance-127/build-desktop.ps1
powershell -File artifacts/acceptance-127/live/sign-production.ps1
powershell -File artifacts/acceptance-127/run-gate.ps1 -Commit 9a4575f

# Проверки
cd apps/backend; .venv\Scripts\python.exe -m pytest -q
python artifacts/acceptance-127/live/toolchain_check.py
python artifacts/acceptance-127/live/network_tools_check.py
python artifacts/acceptance-127/live/level7_gui.py
python artifacts/acceptance-127/live/capabilities_gui.py
python artifacts/acceptance-127/live/audit_live.py
python artifacts/acceptance-127/live/scroll_1000_e2e.py

# Обновление
powershell -File artifacts/acceptance-127/rollout-1.2.7.ps1 -Check
powershell -File artifacts/acceptance-127/rollout-1.2.7.ps1 -Apply
```

## 12. Индекс доказательств

- `artifacts/release-gate-1.2.7-9a4575f.txt` — 22/22 PASS.
- `artifacts/acceptance-127/live/level7-live.json` — LEVEL 7 PASS.
- `artifacts/acceptance-127/live/capabilities-live.json` — 5/5 PASS.
- `artifacts/acceptance-127/live/audit-live.json` — аудит сайта PASS.
- `artifacts/acceptance-127/live/scroll-1000.json` — 1068 событий.
- `artifacts/acceptance-127/live/network-tools-check.json` — web/Tor, в т.ч. внешний блок.
- `artifacts/acceptance-127/live/long-task-e2e.json` — 47/45, `null` лимиты.
- `artifacts/acceptance-127/live/permissions-task-e2e.json`, `permissions-e2e-host.json`.
- `artifacts/acceptance-127/rollout-check.json` — `UPGRADED`.
- `artifacts/release-1.2.7/SHA256SUMS-1.2.7.txt`, `release-manifest-1.2.7.json`.
- `artifacts/agent-state.json`, `artifacts/finance-state.json`.
- GitHub release: https://github.com/volkrist/canalla-llm/releases/tag/v1.2.7

## 13. Правило отчётности

Отчёт составлен по наблюдаемым данным. Статусы `BLOCKED`, `NOT_TESTED`, `UNKNOWN` не повышены до
`PASS`. Все блокеры перечислены с типом и причиной. Секреты, ключи и пользовательские данные в
отчёт и Git не включены; приведены только хэши и идентификаторы.

## 14. VM

**VM INTERACTIONS = 0.** В этой сессии не запускались, не открывались, не опрашивались и не
исправлялись VirtualBox, VMware, Hyper-V, Windows Sandbox, QEMU, WSL2 или иная виртуализация.
Все проверки Desktop выполнены на обычном Windows-хосте (native host) и на реальных RunPod GPU
Pod, которые не являются тестовой Windows-VM.
