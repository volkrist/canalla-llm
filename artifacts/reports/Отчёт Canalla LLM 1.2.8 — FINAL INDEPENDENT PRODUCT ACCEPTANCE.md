# Отчёт Canalla LLM 1.2.8 — FINAL INDEPENDENT PRODUCT ACCEPTANCE AND VERIFIED RELEASE

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM (внутренний id `alex-llm`) |
| Версия артефакта | **1.2.8** |
| Ветка | `feature/canalla-1.2.7-overnight` |
| Коммит сборки (HEAD) | `a209a638cf992fcee878e425478f35909a1c51ef` |
| Дата отчёта | 7 декабря 2026 |
| Установщик | `Canalla LLM_1.2.8_x64-setup.exe`, 94 917 220 B |
| SHA-256 установщика | `a3c153a35c4c234a798207d518ea1e7204956761d3c3733432c9c398a2c55075` |
| Подпись updater | `.sig`, 424 B, ключ `9B328EFF111D1FB2`, minisign ED проверена |
| Desktop EXE | 6 054 912 B, SHA-256 `fd30ae0d4b23d28ecbf7ffd17c49bf10ac1bb817f40d347855ddd3fa5286eeb4` |
| Sidecar | 23 675 939 B, SHA-256 `47f159cf178cc38306ccdbc845813bb5a512aa40d210ec970a52beb2bcb01625` |
| Source digest | `e833d6448b7dd62ff01e10531583bc896ab1adc07fb77f25bb6594b19e082051` |
| Release gate | 22 шага, **0 FAIL**, **0 BLOCKED**, PASS |
| Публикация | **НЕ ВЫПОЛНЕНА** (см. §12) |
| VM interactions | **0** |

## 2. Краткое состояние

Главная задача — перестать выдавать FAILED за PASS и выпустить исправленный продукт — выполнена в
части системы приёмки и пользовательского дефекта, и **не завершена** в части полной LIVE-приёмки
на финальном артефакте.

- **Система приёмки исправлена.** Вердикт сценария больше не является свойством существующего JSON:
  он пересчитывается из терминального статуса задачи, независимой проверки, реальных tool-call id и
  привязки к сборке. Rollout отказывает при любом не-PASS. 27 негативных регрессий.
- **Дефект скрепки исправлен** и подтверждён на финальной сборке: компактное модальное окно,
  закрытие кнопкой/Escape/кликом вне, возврат фокуса, 20 циклов, малый размер окна.
- **Артефакт 1.2.8 собран, подписан и проходит release gate** (22/22).
- **LEVEL 7 LIVE PASS** получен на сборке `141b9753…` (все 11 проверок, задача COMPLETED, тот же Pod
  после убийства backend). На финальном артефакте `fd30ae0d…` полный LIVE-прогон **не повторён**.
- **Полная LIVE-приёмка способностей на финальном коде не пройдена**: research/repair/security были
  остановлены harness после 600 с без терминального состояния; Computer Use не завершён. Поэтому
  релиз **не опубликован**.

## 3. Что было до работы (наблюдённое состояние)

- Опубликованный 1.2.7: tag `v1.2.7`, продукт `9a4575f`, установщик `12efb376…` (94 903 040 B),
  desktop `d91c0cac…`, sidecar `d9ecea20…`, source digest `800473df…`, миграция 0019.
- Production установлен: 1.2.7 в `%LOCALAPPDATA%\Programs\Canalla LLM`, данные
  `%LOCALAPPDATA%\Alex LLM\data\alex.db`: 2 users / 56 chats / 135 messages / 31 tasks / 2 memories,
  integrity `ok`, FK 0, alembic 0019. **Production не изменялась.**
- Исторические LIVE-доказательства содержали ложные PASS:
  `capabilities-live.json` research `final.status=FAILED`, `tests=stale`, `evidence_ok=false` →
  `verdict=PASS`; computer — то же; `audit-live.json` FAILED (`security_target_out_of_scope`) → PASS.
  Причина: `verdict = PASS if artifact_check.ok`, а rollout читал только сохранённую строку и mtime.
- Tor Search: Ahmia GET `/search/?q=` → 302 на homepage (onion) и 504 (clearnet).
- Web Search: технический запрос про Python 3.13 возвращал Monty Python / бирманских питонов.
- Скрепка: не-модальный `<dialog open>` с `position: fixed; inset: 4vh 3vw`, без Escape и закрытия
  кликом вне; вложений в сообщении не было вовсе.

## 4. Что сделано (требование → результат → доказательство)

### 4.1. Единый контракт приёмки — PASS

| Требование | Результат | Доказательство |
|---|---|---|
| FAILED + хороший файл ≠ PASS | `SCENARIO_VERDICT=PARTIAL` | `artifacts/acceptance-127/live/scenario_contract.py`; 14 тестов |
| Отдельные статусы | `PRODUCT_TASK_STATUS`, `ARTIFACT_CHECK_STATUS`, `INDEPENDENT_VERIFICATION_STATUS`, `SCENARIO_VERDICT` | тот же модуль |
| Привязка к сборке | commit + installer/desktop/sidecar SHA-256 + source digest | `load_build`, `same_build` |
| Уникальные tool-call id | повторный id = replay = FAIL | `evaluate` |
| Свежесть | `stale`/`replay_detected` блокируют PASS; mtime не является доказательством | `evaluate` |
| Честный aggregate | top-level verdict = чистая функция контракта | `aggregate` |
| Rollout не доверяет сохранённому PASS | `rollout_gate.py` пересчитывает все сценарии, LEVEL 7 и audit | `rollout_gate.py`, 13 тестов |
| Отрицательные регрессии | 27 тестов | `test_127_acceptance_contract.py` (14), `test_127_rollout_gate.py` (13) |

Историческое доказательство теперь **блокирует** rollout: `scenario.research`, `repair`, `security`,
`computer`, `memory`, `level7`, `audit` — все BLOCKED, потому что старые записи не имеют build
binding, run_id, timestamps и уникальных tool-call id.

### 4.2. Окно прикрепления файлов — PASS

| Требование | Результат | Доказательство |
|---|---|---|
| Не полотно на всё приложение | компактная модальная карточка `min(720px, 94vw)`, `max-height: min(86vh, 760px)` | `FilesPanel.tsx`, `styles.css` |
| Видимая кнопка закрытия | `aria-label="Закрыть файлы"` в header | нативный probe |
| Escape | capture-обработчик `keydown` + `onCancel` | probe: 20 циклов, 10 Escape |
| Клик вне | закрытие по backdrop | probe: `closed_by_backdrop=true` |
| Фокус | возврат на скрепку, до 12 кадров ожидания | probe: 0 failures |
| Малый размер окна | 760×560, окно открывается и закрывается | probe |
| Нет застрявшего backdrop | `display: none` для `dialog:not([open])`; elementFromPoint чист | probe |
| Реальная цепочка | выбор → upload → chips в composer → send → RAG → ответ | `attachments.spec.ts` (2 теста) |
| Ограничения заранее | PDF/DOCX/TXT/MD, 25 MB, ошибки формата | `FilesPanel.tsx` |
| Удаление вложения не удаляет документ | chip снимается, документ остаётся | `attachments.spec.ts` |
| Vitest | 2 теста chips | `src/lib/attachments.test.tsx` |
| Native packaged | **20 циклов, 0 failures** | `attach-probe.json`, `attach-before.png`, `attach-after.png` |

Финальная сборка: `attach_probe.py` → `{"ok": true, "failures": [], "closed_by_backdrop": true}` на
desktop `fd30ae0d…`.

### 4.3. Research: ложный PASS устранён, завершение задачи — PARTIAL

- Harness больше не может поставить PASS при `FAILED`/`stale`/`evidence_ok=false`.
- Product-level: причина `evidence_failed` найдена. В ledger попадал `CHECK_INVALID` (проверка без
  `kind`) из первой попытки; последующая независимая проверка была **4/4 зелёной** и записала
  `VERIFY_PASSED`, но `evidence_ok` считался по всей истории и оставался `false`.
- Исправление: `evidence_ok` — вердикт **последней** независимой проверки; история сохраняется для
  аудита (`app/agent/evidence.py`). Регрессия:
  `test_a_later_green_verification_retires_an_earlier_invalid_check` — PASS.
- LIVE-задача research на сборке `141b…` завершилась FAILED с `last_error=evidence_failed` **до**
  этого исправления; на финальном коде LIVE-прогон был остановлен harness по 600 с и не дошёл до
  COMPLETED. Итог: механизм исправлен, **полная LIVE-приёмка research на финальном артефакте —
  NOT_PROVEN**.

### 4.4. Web Search — PASS (свободный контур)

Реальные запросы, без платного ключа, `search_probe.py` (сеть, не mock):

| Сценарий | Первый результат | Итог |
|---|---|---|
| A. актуальная техническая тема: `Python 3.13 release notes site:python.org` | `https://www.python.org/downloads/` | PASS |
| B. последние изменения продукта: `FastAPI latest release changelog site:github.com` | `https://github.com/fastapi/fastapi` | PASS |
| C. уязвимости зависимости: `urllib3 CVE vulnerability advisory` | `https://nvd.nist.gov/vuln/detail/CVE-2024-37891` | PASS |

Добавлено: Bing RSS (общий веб), NVD (официальные CVE), DuckDuckGo-подобный общий поиск не
использовался; `site:` стал фильтром, а не текстом; релевантность требует пересечения терминов
(для 3+ терминов — минимум два и предметный термин); первичные домены получают вес; дубликаты
удаляются; пустой релевантный результат — типизированный `no_relevant_results`, не «два ссылки =
PASS». NVD/GitHub advisory читаются через официальный JSON API (`_api_view`), поэтому динамическая
страница не превращается в JS-оболочку.

### 4.5. Tor — PASS (transport + search + read)

`tor_probe.py`, реальный SOCKS5h 127.0.0.1:9050:

- bootstrap: `https://check.torproject.org/api/ip` → `IsTor: true`, SOCKS5h `local_dns=false`,
  exit IP tail `73.193`;
- Ahmia: onion `/search/` → 302 на homepage, clearnet → 504 (внешний отказ провайдера, доказано);
- **OnionLand**: `search?q=tor project` → 200, 312 816 символов, 5 result-redirect кандидатов,
  3 разрешены в `.onion`; лучший результат — 16 601 символ реального текста.
- Провайдеры: добавлен OnionLand с `resolve_result_redirects`, Ahmia с `form_url` (hidden token).
  Два адреса Ahmia больше не считаются двумя независимыми провайдерами.
- Никакого clearnet-fallback: каждый hop проходит `validate_tor_url` и SOCKS5h.

Индикаторы Connection/Search/Fetch/Browser разделены в модели Tor; зелёный `Tor Search` теперь
означает реальный поиск, а не запущенный `tor.exe`.

### 4.6. Computer Use — PARTIAL

- Артефакт LIVE-сценария: `web/observed.json`, 8 PNG в `gui/`, `example.com` подтверждён → artifact
  PASS.
- Product task: `FAILED` (phase `partial`), 21 tool call. Наличие скриншотов не выдаётся за
  выполненное поручение.
- Native Windows GUI сценарий (открыть приложение, ввести текст, сохранить, перечитать) в этой
  сессии не выполнен на финальном артефакте → **NOT_PROVEN**. WM-07 не объявлен исправленным.

### 4.7. Автономные лимиты — PARTIAL

- `task_max_tools/files/seconds/plan_revisions = None` остаются «без лимита»; Resume не возвращает 40.
- В `chat_stream.py` для режима без лимита **сняты и сетевые квоты** (`max_search`, `max_fetch`,
  `max_pages` = UNBOUNDED): раньше «без лимита» всё ещё обрывалось на 5 поисках / 36 страницах.
- Реальные защиты сохранены: таймаут одной операции, размер файла/страницы, rate limit провайдера,
  `max_same_payload`, retry budget, no-progress detection, context window, деньги.
- Новый LIVE-прогон >30 минут на финальном артефакте не выполнен → **NOT_PROVEN**.

### 4.8. Контекст и память — PARTIAL

`app/tools/local/compaction.py`:

- исходное поручение **не обрезается**; бюджет растёт до `len(request)+4000`, если нужно;
- добавлены REQUIREMENTS, DECISIONS, OPEN QUESTIONS, EXTERNAL DEPENDENCIES, VERIFIED FACTS,
  ARTIFACT HASHES; необязательные секции сокращаются первыми и перечисляются в
  `sections_truncated`;
- полный журнал инструментов остаётся в `tool_runs`; в prompt идёт хвост 60, но
  `action_log_total` сообщает полное число;
- проверка порядка сообщений: orphan `tool` без объявившего его assistant удаляется;
- метрики помечены как оценка `chars/3` (`token_estimate`, estimated tokens).
- Тесты: 5 PASS, включая сохранение 400 строк исходного поручения и удаление orphan tool.

LIVE compaction на финальном артефакте не выполнен → **NOT_PROVEN**.

### 4.9. Независимая защита GPU — PARTIAL / BLOCKED_EXTERNAL

- В Gateway добавлен абсолютный предел одной генерации (`MAX_GENERATION_SECONDS = 1800`): спящий
  Windows-хост не закрывает TCP, и слот `--parallel 1` мог оставаться занятым, удерживая Pod
  биллинга. По истечении срока upstream закрывается, слот освобождается, клиент получает typed
  timeout (`gateway/inference.py`).
- Gateway-тесты: 24 PASS (inference/queue/stream); полный gateway suite — PASS в release gate.
- **Не развёрнуто** на production Gateway в этой сессии (нет доступа к серверу), поэтому реальное
  освобождение Pod после сна хоста — **NOT_PROVEN / BLOCKED_EXTERNAL**. Direct-mode watchdog
  по-прежнему зависит от Windows-хоста; `keep_awake.py` остаётся дополнительной мерой.
- Pods после всех прогонов: `GET /v2/pods == []`; баланс $5.1816487123.

### 4.10. Безопасное обновление и rollback — PASS (rehearsal), production upgrade NOT_TESTED

- `rollout-1.2.7.ps1` теперь принимает `-ProductDir/-DataDir/-RollbackRoot` и `-RehearseRollback`;
  восстановление копирует программу во временный каталог, заменяет product tree, восстанавливает
  SQLite-снимок, удаляет `-wal/-shm`.
- Автоматический rollback вызывается при: installer exit ≠ 0, отсутствии exe, несовпадении хеша,
  отсутствии `/health`, неверной версии, нарушении integrity/FK/alembic, несовпадении **содержимого**
  записей (digest по users/chats/messages/memories/projects/local_tasks/documents/permissions/
  preferences).
- `production-baseline.py` теперь считает content digest, а не только counts.
- Rehearsal на native staging (не VM, production не тронута): `rollback-rehearsal.json` →
  `ok=true`, `verdict=ROLLBACK_REHEARSED`, exe восстановлен, БД вернулась к `ORIGINAL-DATA`,
  `half_upgrade.marker` удалён.
- **Production 1.2.7 не обновлялась**: live-приёмка финального артефакта не пройдена, поэтому
  `-Apply` не запускался. Данные и установленная версия не изменены.

### 4.11. Файлы, разрешения, toolchain, само-восстановление — без регрессий

Существующие механизмы (workspace/selected/all_user_files, категорийные правила, `permissions.py`,
`toolchain.py`) не переписаны. В этой сессии проверены их регрессии в полном backend-наборе; новых
LIVE-доказательств >50 действий на финальном артефакте нет → **NOT_PROVEN** для новых требований,
но и не объявлено PASS.

## 5. Исправленные дефекты

1. `verdict = PASS if artifact_check.ok` (capabilities, audit) — заменено контрактом.
2. Rollout доверял сохранённому PASS и mtime — заменено независимым `rollout_gate.py`.
3. `--only` переносил сценарии между сборками — теперь только при точном build binding.
4. Скрепка: не-модальный `dialog`, без Escape/backdrop, полотно на всё приложение — заменено
   компактной модальной карточкой.
5. Закрытый `<dialog>` оставался видимым из-за `display:flex` — исправлено `[open]`.
6. Фокус после закрытия терялся на `<body>` — восстановление на кадрах + fallback на скрепку.
7. `cmd /c dir <workspace>` отвергался как `workspace_scope` (`os.path.isabs('/c')` на Windows) —
   добавлен `_is_absolute_path_argument`.
8. Исследовательская задача не получала принудительную проверку после записи — добавлена
   non-coding ветка `next_forced_action` с актуальным SHA-256.
9. `verify_result` очищал `verification_stale` даже при провале — теперь только при успехе.
10. Один `CHECK_INVALID` навсегда отравлял `evidence_ok` — вердикт последней проверки.
11. Web Search: `site:` искался как текст; релевантность не проверялась — фильтр, ранжирование,
    первичные домены, NVD, типизированный пустой результат.
12. Tor Search: Ahmia redirect/504 — рабочий OnionLand-провайдер, разрешение first-party redirects.
13. Динамические страницы NVD отдавали JS-оболочку — официальный JSON API.
14. Большой запрос/история compaction теряли требования — полное поручение и структурированные
    разделы.
15. Сетевые квоты в «без лимита» — сняты, защита от циклов сохранена.
16. Gateway мог держать generation slot при спящем клиенте — абсолютный предел генерации.
17. Rollback отсутствовал — восстановление программы и БД, проверенный rehearsal.
18. Проверка данных при обновлении считала только counts — content digest.

## 6. Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Release gate (22 шага) | **0 FAIL / 0 BLOCKED**, PASS, `artifacts/release-gate-1.2.8-a209a63.txt` |
| Python backend (полный) | PASS в gate; предыдущий явный прогон 1364 passed / 4 skipped |
| Acceptance contract + rollout gate | 27 passed |
| Gateway tests | PASS в gate; 24 targeted inference/queue/stream |
| Vitest | 336 passed / 31 file |
| Rust | 139 passed (41 + 82 + 16), 2 ignored |
| Playwright | 31 passed |
| Ruff check / format | PASS (product scope) |
| Sidecar stamp | PASS, 1.2.8, source digest `e833d644…` |
| Artifact signature | PASS, key `9B328EFF111D1FB2` |
| Attach native probe (final build) | **ok=true**, 20 cycles, 0 failures, backdrop=true |
| Web Search probe | 3/3 PASS |
| Tor probe | bootstrap IsTor=true; search 200; 3 onion pages, best 16 601 chars |
| Rollback rehearsal | `ROLLBACK_REHEARSED`, exe и БД восстановлены |
| LEVEL 7 LIVE (build `141b9753…`) | **PASS**, 11/11 checks, task COMPLETED, same Pod adopted |
| Capabilities LIVE (final code) | research/repair/security STOPPED после 600 с; computer не завершён → **FAIL / NOT_PROVEN** |
| Pods после работы | `[]` |
| VM interactions | 0 |

## 7. Деньги и инфраструктура

- RunPod баланс на конец: **$5.1816487123**; active Pods: **0**.
- В ходе сессии: $6.5630336085 → $5.1816487123 (≈ $1.38 на LIVE: L40S $1.09/ч, один Pod за раз).
- Авторизованный максимум $2.19/ч; session budget $3.00 применялся продуктом.
- GPU сегодня по записям провайдера: $8.368481 (включает предыдущие сутки).
- Network Volumes: `uwgeaie5b0`, `y92bt25ru8`, оба сохранены; удаления не было.
- Новых платных сервисов, подписок и VM не создавалось.

## 8. Git

- HEAD: `a209a638cf992fcee878e425478f35909a1c51ef` (ветка
  `feature/canalla-1.2.7-overnight`, ahead of origin).
- Ключевые коммиты: `5a63e3c` (контракт, скрепка, research, search, Tor, compaction, rollback),
  `1a2bbe4` (тестовый бюджет), `3a1deab` (фокус), `5d8e7d2` (ожидание кадра), `c1f27c1` (cmd
  switches + prompt), `a209a63` (evidence_ok последней проверки).
- Артефакт не закоммичен в Git (installer/exe/sig — build outputs); лог gate и JSON-доказательства
  закоммичены.
- `v1.2.7` не перетегирован и не перезаписан.

## 9. Что осталось и почему

1. **Полная LIVE-приёмка способностей на финальном `fd30ae0d…` не пройдена.** Research/repair/
   security были остановлены harness после 600 с без терминального состояния; Computer Use не
   завершён. Это `BLOCKED_PRODUCT`, а не внешний блокер: продукт не довёл задачи до COMPLETED в
   отведённое окно.
2. **LEVEL 7 PASS относится к сборке `141b9753…`**, а не к финальной `fd30ae0d…`. Разница —
   backend `evidence_ok` и prompt; для финального артефакта LEVEL 7 нужно повторить.
3. **Gateway absolute generation cap не развёрнут** на `gateway.12testers.store`; реальная защита
   от сна Windows на production не доказана (`BLOCKED_EXTERNAL`: нет доступа к серверу).
4. **Production не обновлена** и релиз не опубликован: публикация требует LIVE-приёмки финального
   артефакта.
5. Computer Use native Windows GUI, WM-07, CD-08, >30-минутная задача, полный toolchain,
   >50 действий permissions и LIVE compaction на финальном артефакте остаются `NOT_PROVEN`.
6. `keep_awake.py` остаётся дополнительной, а не основной защитой; direct-mode watchdog всё ещё
   зависит от хоста.

## 10. Воспроизведение

```powershell
# 1. Контракт и негативные регрессии
apps\backend\.venv\Scripts\python.exe -m pytest apps\backend\tests\test_127_acceptance_contract.py `
  apps\backend\tests\test_127_rollout_gate.py -q

# 2. Rollout gate на историческом доказательстве (ожидаемо BLOCKED)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\rollout_gate.py --repo .

# 3. Release gate финального артефакта
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\run-gate.ps1 `
  -Commit a209a63 `
  -Installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.8_x64-setup.exe" `
  -Log "artifacts\release-gate-1.2.8-a209a63.txt"

# 4. Native packaged attachment probe (нужен запущенный staging)
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\staging\refresh-stage.ps1 -Live
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\staging\attach_probe.py

# 5. Rollback rehearsal (native staging, production не трогается)
powershell -NoProfile -ExecutionPolicy Bypass -File artifacts\acceptance-127\staging\rollback-rehearsal.ps1

# 6. Свободные поиски
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\search_probe.py
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\tor_probe.py
```

## 11. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/release-gate-1.2.8-a209a63.txt` | 22/22 gate PASS на финальном артефакте |
| `artifacts/acceptance-127/rollout-gate.json` | историческое доказательство BLOCKED контрактом |
| `artifacts/acceptance-127/live/capabilities-live.json` | предыдущий LIVE-батч (FAILED/STOPPED), не PASS |
| `artifacts/acceptance-127/live/level7-live.json` | LEVEL 7 PASS на `141b9753…` |
| `artifacts/acceptance-127/live/search-live.json` | 3/3 свободных поисковых сценария |
| `artifacts/acceptance-127/live/tor-live.json` | Tor bootstrap + OnionLand search + onion reads |
| `artifacts/acceptance-127/staging/attach-probe.json` | native attachment: 20 циклов, ok |
| `artifacts/acceptance-127/staging/attach-before.png` | дефект до исправления |
| `artifacts/acceptance-127/staging/attach-after.png` | интерфейс после исправления |
| `artifacts/acceptance-127/staging/rollback-rehearsal.json` | real restore программы и БД |
| `artifacts/acceptance-127/production-baseline.py` | content digests production (read-only) |
| `apps/backend/tests/test_127_acceptance_contract.py` | 14 негативных регрессий контракта |
| `apps/backend/tests/test_127_rollout_gate.py` | 13 негативных регрессий rollout |
| `apps/backend/tests/test_127_agent_core.py` | evidence_ok последней проверки |
| `apps/backend/tests/test_autonomous_tasks.py` | cmd switches не пути |
| `apps/desktop/e2e/attachments.spec.ts` | 20 циклов, Escape/backdrop, реальная цепочка |
| `apps/desktop/src/lib/attachments.test.tsx` | chips в composer |

## 12. Честный итог

**Система приёмки исправлена; пользовательский дефект скрепки исправлен; артефакт 1.2.8 собран,
подписан и проходит release gate. Полная LIVE-приёмка финального артефакта не пройдена, поэтому
релиз не опубликован, production не обновлена.**

Это не PASS. Статусы:

| Область | Статус |
|---|---|
| Acceptance contract / rollout gate | **PASS** |
| Attachment panel (native final build) | **PASS** |
| Web Search (free providers) | **PASS** |
| Tor Search / Fetch / bootstrap | **PASS** |
| Release gate / signature | **PASS** |
| Rollback rehearsal | **PASS** |
| LEVEL 7 LIVE (build `141b…`) | **PASS** |
| LEVEL 7 LIVE (final `fd30…`) | **NOT_PROVEN** |
| Research / Security / Computer product tasks (final) | **FAIL** |
| Repair LIVE (final) | **FAIL** (no task) |
| >30 min task, >50 permissions actions, LIVE compaction | **NOT_PROVEN** |
| Gateway deployment of the generation cap | **BLOCKED_EXTERNAL** |
| Production upgrade / publication | **NOT_TESTED / NOT_PUBLISHED** |
| Authenticode | **WAIVED_BY_OWNER** |
| VM interactions | **0** |
