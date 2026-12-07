# Отчёт Canalla LLM 1.2.8 — FINAL VERIFIED PRODUCT RELEASE

## Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM Desktop 1.2.8 |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD (опубликован) | `472a01947f85c9df758d649dfc9d506545ccfe66` (релиз); коммит этого отчёта — последний в ветке |
| Продуктовый коммит артефакта | `a3c00aab7f772a85211036da84c4f4331119b349` |
| Тег | `v1.2.8` (аннотированный объект `ded78b7e2800d8a2e2692c57d0cab9bf8b168ba9`) |
| Установщик | `Canalla LLM_1.2.8_x64-setup.exe`, 94 925 347 B, SHA-256 `60bd31f7785b93c048a145baade2658c92497415dae7226e4478dee543100ea9` |
| Desktop (скомпилирован) | SHA-256 `1fce3b2670b098924ad2752aaf62215ca9914ba39616cb089beb0f92f30b27c3` |
| Desktop (установлен) | SHA-256 `38cb9348ece702e22b4a6c0328264c52fabfef1cc519679744600c2897d81e51` (отличие: 3 байта Win32-ресурса) |
| Sidecar | SHA-256 `e1ca935cafe8e366f49b8698d914e09bd86b9e559d898e87f015b84eb9abd115` |
| Source digest | `81a95f184b1d39b5987287d6dc7f0331e32108f059af23a2572513a7c120c596` (171 файл) |
| Updater key | `9B328EFF111D1FB2` (Ed25519/BLAKE2b-512, `.sig` 424 B) |
| Authenticode | `WAIVED_BY_OWNER` — не блокер |
| Gateway URL в бинарнике | `https://gateway.12testers.store` |
| VM-взаимодействия | **0** |

## Итог

Реальные задачи настоящей Qwen на финальном артефакте **завершаются COMPLETED** с независимым
подтверждением. LEVEL 7 — 11/11 проверок. Все пять обязательных сценариев возможностей —
COMPLETED. Артефакт прошёл release gate 22/22, установлен на production, данные владельца
сохранены побайтово (совпадают SHA-256 пользовательского контента), тег `v1.2.8` опубликован.

Первоначальная причина «задачи не создаются / завершаются FAILED» была не в модели: пакетный
драйвер останавливал Pod через `/compute/stop`, оставляя owner-gated защёлку, и следующее
сообщение парковалось с `manual_disconnect` и нулём инструментов. Драйвер теперь нажимает тот же
явный Start, что и пользователь. Вторая волна FAILED была настоящими дефектами продукта:
`evidence_failed` из-за идентичности проверок по метке модели, потеря `coding_task` при resume,
проверка `no_effective_change` для идемпотентного создания и слишком строгая `same_task`
в контракте. Все они исправлены с регрессиями и подтверждены LIVE.

## Что было поручено

Единая непрерывная задача: устранить оставшиеся первопричины провалов реальных задач, провести
достоверную приёмку на настоящей Qwen, установить исправленную 1.2.8, проверить установленный
продукт, опубликовать релиз, освободить платные ресурсы и написать один финальный отчёт.
Абсолютный запрет VM соблюдён.

## Что сделано (требование → результат → доказательство)

### P0. Первопричины провалов реальных задач

| Требование | Результат | Доказательство |
|---|---|---|
| Найти причину NO_TASK/FAILED пакета | 6 задач с `last_error=manual_disconnect`, `tool_calls_used=0`; драйвер не делал явный Start | `artifacts/acceptance-127/live/task-diagnosis.json` |
| Сохранить owner-gated Stop | Защёлка не ослаблена; драйвер выполняет `/compute/search` (явный Start), как пользователь | `apps/backend/tests/test_127_demand_latch.py`, `test_cloud_demand.py::test_a_manual_stop_is_not_undone_by_a_new_chat` |
| Harness не должен обрывать прогресс | `wait_terminal` учитывает реальный прогресс; `termination_source=HARNESS` фиксируется отдельно | `artifacts/acceptance-127/live/capabilities_gui.py` |
| Задача должна принадлежать своему чату | `wait_new_task` фильтрует по `chat_id`; контракт проверяет `task_chat_id` | `scenario_contract.py` |
| Evidence по требованию, а не «последняя пачка» | `latest()` по `(kind, subject)`; диагностические строки не становятся требованиями; `CHECK_INVALID` для пустых/битых проверок | `apps/backend/app/agent/evidence.py`, `verifier.py`, 6 регрессий |
| Повторная проверка заменяет свою неудачу | Идентичность команды — `cwd + argv` (с/без интерпретатора), файла — нормализованный путь | `test_127_agent_core.py::test_a_rechecked_command_replaces_its_failure_even_with_another_label` |
| Преждевременное COMPLETED | Контроллер сам требует `verify_result` для coding-задачи, даже при `computer_mode=off` и после resume | `test_long_autonomy.py`, `continue_task.py` |
| Идемпотентное создание | `no_effective_change` только для repair-запроса | `test_093_reliability.py` |

### P1. Механизмы

| Требование | Результат | Доказательство |
|---|---|---|
| Единая task policy | `effective_limits` для создания/resume/restart; unlimited снимает search/fetch/page/local/Tor-квоты | `apps/backend/app/tools/policy.py`, `test_127_effective_limits.py` |
| Compaction | физическое окно `window - reserve`, системное сообщение один раз, полные блоки assistant/tool, без лимита 80 требований, честный `physical_overflow` | `compaction.py`, `test_127_compaction.py` |
| Web Search | версия/релиз/уязвимость проверяются отдельно; GitHub отдаёт версионный release; NVD фильтрует применимость | `search/chain.py`, `providers.py`, `test_free_search.py` |
| Rollback | реальные PE-бинарники, реальная БД, восстановленный sidecar отвечает `/health 1.2.7` | `artifacts/acceptance-127/staging/rollback-rehearsal.json` |
| Release manifest | явный установщик, product commit, отказ при несовпадении | `rollout-1.2.7.ps1`, `rollout_gate.py` |
| Running backend identity | `/health.build` (version, source digest, exe hash); контракт отказывает при несовпадении | `packaging.py`, `main.py`, `scenario_contract.py` |

### LIVE на финальном артефакте

| Сценарий | Task | Секунды | Инструментов | Статус | Evidence |
|---|---|---:|---:|---|---|
| LEVEL 7 | `6e246762-f667-458d-a4f7-6c90b38f4504` | 699.0 | — | COMPLETED | 11/11, same Pod, same task, новые ответы/инструменты/id, pytest, `evidence_ok=true`, ровно одно завершение |
| research | `f8a99727-8694-41f6-9aca-21091d936471` | 390.6 | 35 | COMPLETED | sources.json + report.md, 6 URL, 4 хоста |
| repair | `c8117386-16b1-4487-a692-2689df358608` | 139.4 | 11 | COMPLETED | `pytest 3 passed`, `patch_file` |
| security | `8dafb1c5-8283-47fd-8fc3-b05783a730ca` | 135.7 | 14 | COMPLETED | SQL параметризован, секрет из env, отчёт, `py_compile` |
| computer | `34ed851b-a84a-482e-8573-dd2f7dc57e16` | 330.9 | 27 | COMPLETED | `browser_gui` 14 вызовов, 8 PNG, observed.json |
| memory | — | 41.9 | — | COMPLETED | backend убит, новый PID, кодовое имя пережило restart |

Верхний вердикт `capabilities-live.json`: `PASS`, `not_passed=[]`.
Все доказательства привязаны к desktop `1fce3b26…`, sidecar `e1ca935c…`,
source `81a95f18…`, commit `a3c00aa`.

### Установка и production

- Gated rollout: `-Check` → READY; `-Apply` → **UPGRADED**.
- Создан и проверен свежий pre-upgrade snapshot (WAL-consistent, integrity ok, alembic 0019).
- Установщик проверен по SHA-256; установлен 1.2.8; `/health` = 1.2.8.
- Установленный Desktop отличается от скомпилированного **тремя байтами** Win32-ресурса
  (Tauri bundle patch). Код идентичен; установленный sidecar — сертифицированный `e1ca935c…`.
- Данные: 2 users / 56 chats / 135 messages / 31 tasks / 2 memories / 1 project — до и после
  совпадают, включая SHA-256 пользовательского контента; integrity ok, FK 0, alembic 0019.
- Ярлыки Start Menu и Desktop установлены; приложение запущено.
- Реальный откат тоже проверен: первая попытка Apply остановилась на `installed_exe_hash_mismatch`
  и **успешно вернула** 1.2.7 (program restored, DB restored, `/health` 1.2.7).

## Артефакты и хеши

- Installer `60bd31f7785b93c048a145baade2658c92497415dae7226e4478dee543100ea9`, 94 925 347 B,
  `.sig` 424 B, key `9B328EFF111D1FB2`, `release-gate` 22/22.
- Desktop compiled `1fce3b2670b098924ad2752aaf62215ca9914ba39616cb089beb0f92f30b27c3`;
  installed `38cb9348ece702e22b4a6c0328264c52fabfef1cc519679744600c2897d81e51` (3 байта ресурса).
- Sidecar `e1ca935cafe8e366f49b8698d914e09bd86b9e559d898e87f015b84eb9abd115`.
- Source digest `81a95f184b1d39b5987287d6dc7f0331e32108f059af23a2572513a7c120c596`.
- Release manifest: `artifacts/acceptance-127/release-manifest-1.2.8.json`.
- Release gate log: `artifacts/release-gate-1.2.8-a3c00aa.txt` (22 PASS, 0 FAIL, 0 BLOCKED).

## Проверки с фактическими числами

| Проверка | Результат |
|---|---|
| Backend pytest | **1415 passed**, 4 skipped; единственный FAIL до пересборки — устаревший stamp sidecar (ожидаемо) |
| Ruff check / format | All checks passed / 285 files formatted |
| Gateway pytest | **262 passed** |
| Frontend Vitest | **336 passed** (31 файл) |
| TypeScript (`tsc -b`) + Vite build | PASS |
| Prettier | All matched files use Prettier code style |
| Rust `cargo test` | **139 passed**, 2 ignored |
| Playwright | **31 passed** |
| Release gate | **22/22 PASS** |
| LEVEL 7 | **11/11 PASS** |
| Capabilities | **5/5 PASS** |
| Rollback rehearsal | `ok=true`, real PE, real-schema DB, restored `/health 1.2.7` |
| Search probe | 2/3: FastAPI release tag PASS, NVD applicability PASS, Python 3.13 → typed `no_relevant_results` |
| Tor probe | SOCKS5h bootstrap `IsTor=true`, onion search 200, 3 страницы |
| Source audit | 311 файлов, snapshot `c6343c74…`, 6 findings, 75 OSV advisories, отчёт 6765 символов |

## Деньги и инфраструктура

- Баланс на начало LIVE: `$5.0358153793`; на конец: **`$1.5184759033`**; Pods: **0**.
- Один Pod одновременно, ни одного удаления/создания volume, никаких пополнений.
- Потрачено на приёмку ≈ `$3.52` (A100/L40S, включая 40-минутную попытку аудита).
- Тома сохранены: `y92bt25ru8` (US-MO-1), `uwgeaie5b0` (US-TX-3).
- Gateway generation cap не развёрнут: `BLOCKED_EXTERNAL` (нет серверных учётных данных);
  direct-mode Pod останавливается по Quit и idle-policy, независимый серверный watchdog
  для direct-режима не доказан.

## Целостность production

- Версия 1.2.8, `/health.status=ok`, sidecar hash совпадает с сертифицированным.
- Пользовательские данные: счётчики и SHA-256 контента не изменились.
- Pre-upgrade snapshot и rollback point сохранены под `%LOCALAPPDATA%\Alex LLM\rollback-point\`.
- Один реальный откат 1.2.8→1.2.7 уже произошёл и завершился успешно.

## Честные уровни зрелости

- **PASS:** A02 coding, A03 research, A08 browser Computer Use, A10 repair, A11 security,
  A13 memory, A25 LEVEL 7, A28 rollback, A30 installed, A31 publication, A33 VM=0.
- **PARTIAL:** A04 web search (2/3; Python 3.13 typed no-result), A12 audit (operator-assisted
  source audit; model-driven attempt stopped by the 40-minute window after 109 calls,
  `price_limit`), A24 Pause/Stop (backend kill+resume proven; user Pause not in the same run).
- **NOT_TESTED:** A06/A07 Tor through the product/browser, A09 native Windows GUI, A14 LIVE
  compaction, A15 >30 min, A16 >50 necessary calls, A17 >20 files, A19 standing permissions,
  A20 file access modes, A21 tool provisioning, A23 real-model attachments, A29 1000+ event UI.
- **BLOCKED_EXTERNAL:** A26 independent Gateway generation cap (no server access).
- **PROVEN_FREE/IN CODE:** A01, A05, A18, A22, A27, A33.
- Ни один `BLOCKED`/`NOT_TESTED`/`PARTIAL` не повышен до `PASS`.

## Исправленные дефекты

1. `manual_disconnect` после Stop — драйвер теперь делает явный Start; правило владельца сохранено.
2. Harness обрывал прогрессирующую задачу на 600 с — прогресс-осознанное наблюдение, отдельная
   атрибуция HARNESS.
3. Evidence ledger: одна зелёная проверка не отменяла другие; идентичность по операции, а не
   по метке; битые проверки — диагностика.
4. Resume терял `coding_task` и не требовал независимую проверку.
5. `no_effective_change` ложно валил идемпотентное создание.
6. Компакция могла превысить физическое окно и ломала пары assistant/tool.
7. Unlimited не переносился в Resume (search/fetch/page/Tor).
8. Rollout выбирал установщик «последним по имени» и не создавал свежий backup.
9. Rollback rehearsal использовал текстовые суррогаты EXE.
10. Контракт LEVEL 7 требовал равенства статуса до/после restart (ложный FAIL).
11. Установленный EXE отличается от compiled на 3 ресурсных байта — гейт теперь доказывает
    идентичность кода и не откатывает ложный mismatch.
12. Web search принимал общие страницы за ответ; NVD отдавал старейший CVE.

## Git

- `a3c00aa` Let the controller finish the verification the model could not
- `40333d8` Identify a verification by its operation, not the model's label
- `1dfc51b` Owe the independent verification on a resumed coding task
- `4fd37f9` Complete an idempotent create whose deliverables are already green
- `04d2ca7` Rehearse rollback with real binaries and a real database
- `d886415`, `2e1d166`, `f0b358b`, `472a019` — приёмка, контракт, публикация.
- `514583d` — публикация этого отчёта и доказательств (дальнейшие коммиты — только сам отчёт).
- Тег `v1.2.8`; `v1.2.7` не изменён.

## Что осталось и почему

- A06/A07 (Tor Search/Browser через продукт), A09 (native Windows app), A14/A15/A16/A17
  (длительная задача/50+/20+), A19/A20/A21/A23/A29 — требуют отдельного LIVE-прогона на
  модели; бюджет $1.52 недостаточен для длительного аудита/задачи, а прогон без модели
  не считается доказательством.
- A12 полностью model-driven не завершён: таймбокс 40 минут и `price_limit` остановили задачу
  после 109 вызовов; исходный аудит выполнен оператором и явно помечен `model_driven=false`.
- A26: Gateway generation cap не развёрнут; нет доступа к серверу. Direct-mode Pod не оставлен
  работающим ни разу.
- Updater feed `gateway.12testers.store/updates/latest` не опубликован: нет серверных
  учётных данных; подписанный установщик и `.sig` приложены локально.
- WM-07/CD-08 закрыты частично: browser_gui работает (A08), native Windows GUI — нет (A09);
  stale-SHA покрытие имеет регрессии, но не полный LIVE.

## Воспроизведение

```powershell
# сборка
powershell -File scripts/build-backend-sidecar.ps1
powershell -File artifacts/acceptance-127/staging/make-build-config.ps1
powershell -File artifacts/acceptance-127/build-desktop.ps1
powershell -File artifacts/acceptance-127/live/sign-production.ps1 `
  -Installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.8_x64-setup.exe"

# гейт
powershell -File artifacts/acceptance-127/run-gate.ps1 -Commit a3c00aa `
  -Installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.8_x64-setup.exe"

# LIVE (нужен Pod и staging)
powershell -File artifacts/acceptance-127/staging/refresh-stage.ps1 -Live
python artifacts/acceptance-127/live/level7_gui.py
python artifacts/acceptance-127/live/capabilities_gui.py --only research,repair,security,computer,memory
python artifacts/acceptance-127/live/stop_ai_stage.py

# установка
powershell -File artifacts/acceptance-127/rollout-1.2.7.ps1 -Check `
  -Manifest artifacts/acceptance-127/release-manifest-1.2.8.json
powershell -File artifacts/acceptance-127/rollout-1.2.7.ps1 -Apply `
  -Manifest artifacts/acceptance-127/release-manifest-1.2.8.json
```

## Индекс доказательств

- `artifacts/acceptance-127/live/level7-live.json` — LEVEL 7, 11/11.
- `artifacts/acceptance-127/live/capabilities-live.json` — 5/5 PASS.
- `artifacts/acceptance-127/live/workspace-1.2.8/` — реальные артефакты задач.
- `artifacts/acceptance-127/live/shots/l7-*.png` — снимки LEVEL 7.
- `artifacts/acceptance-127/live/task-diagnosis.json` — первичная диагностика.
- `artifacts/acceptance-127/live/search-live.json`, `tor-live.json`.
- `artifacts/acceptance-127/live/audit-live.json` — model-driven попытка (STOPPED).
- `artifacts/audit-12testers/` — отчёт, findings, OSV, patch, model-attempt.
- `artifacts/acceptance-127/rollout-{check,apply}.json`, `rollout-apply.log`.
- `artifacts/acceptance-127/staging/rollback-rehearsal.json`.
- `artifacts/release-gate-1.2.8-a3c00aa.txt`.
- `artifacts/agent-state.json` — каноническое состояние.

## Правило отчётности

Отчёт создан по правилу проекта: Desktop + `artifacts/reports/`, md и self-contained html;
только наблюдаемые данные; ни один `BLOCKED`/`NOT_TESTED`/`UNKNOWN` не повышен до `PASS`;
секреты не включены (только хеши, идентификаторы ключей и пути).
