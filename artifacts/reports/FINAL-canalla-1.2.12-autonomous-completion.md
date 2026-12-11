# CANALLA LLM 1.2.12 — FINAL AUTONOMOUS PRODUCT COMPLETION AND VERIFIED RELEASE

## 1. Итоговый вердикт

Продукт **не является полностью готовым к публикации**. Достигнутая стадия — **ENGINEERING_READY**.
Матрица: **20 PASS / 12 PARTIAL / 1 BLOCKED**; `FULL_ACCEPTANCE_VERIFIED` не достигнут.

Главный продуктовый результат этой сессии: устранены архитектурные причины, из-за которых
проверка объявляла успешной незавершённую работу. Реальный платный прогон 11 Dec 2026 показал,
что `verify_result` возвращал 10/10 при `index.md` 12/20 и отсутствующих `totals.json`/`REPORT.md`.
Исправлены три независимые причины: проверка обязательств, ложное изменение `tests/` из-за
`__pycache__`, и перенос правила «одна строка на файл» на `REPORT.md`. Все три закрыты тестами.

Production updater signing восстановлен: installer подписан ключом `9B328EFF111D1FB2`,
`release-gate.py verify-artifact` — **8/8 PASS**. Кандидат собран, но не установлен и не
опубликован: PRE_ROLLOUT_READY не достигнут.

## 2. Начальное и финальное состояние

| Параметр | Начало | Финал |
|---|---|---|
| HEAD | `b581eb1` | `8f495c0` + коммит отчёта |
| Установленная сборка | 1.2.12, digest `8ee102b4` | та же, не заменялась |
| Кандидат | 1.2.12, installer `70db041e`, тестовая подпись | 1.2.12, installer `f6d03219`, production-подпись |
| Artifact gate | 6 PASS / 2 FAIL | **8/8 PASS** |
| Матрица | 23 PASS / 8 PARTIAL / 2 BLOCKED | **20 PASS / 12 PARTIAL / 1 BLOCKED** |
| Баланс RunPod | `$1.8869887174` | `$0.6378973897` |
| Pod | 0 | 0 |
| Тома | 2 | 2 (`uwgeaie5b0`, `y92bt25ru8`) |

Матрица стала строже, а не зеленее: A26, A28, A30, A31 переведены в PARTIAL, потому что их
прежние доказательства не покрывали заявленное требование.

## 3. Архитектурные исправления

### 3.1. Проверка результата больше не зелёная при незакрытых обязательствах

`apps/backend/app/tools/agent_tools.py`: `verify_result` теперь читает `facts["obligations"]`
той же задачи и вызывает `unmet()`. Любой незакрытый пункт делает проверку `ok=false` и
возвращает `obligations_missing` с конкретным списком. Модель больше не получает 10/10 за
проверку пяти удобных ей файлов, пока `totals.json` и `REPORT.md` не существуют.

### 3.2. CSV считается настоящим парсером

`apps/backend/app/tools/local/obligations.py`: вместо подсчёта непустых физических строк —
`csv.reader` с `utf-8-sig` и `newline=""`. Кавычки, перевод строки внутри поля, BOM и CRLF
больше не искажают количество записей. Некорректный файл даёт `None` и явную ошибку.

### 3.3. Рабочий набор и правила спецификации

- `digest_path` игнорирует `__pycache__`, `.pytest_cache`, `*.pyc`: собственный тестовый прогон
  задачи больше не выглядит изменением защищённого `tests/`.
- Правило «одна строка на файл в `inbox/`» привязано к строке, где назван конкретный артефакт.
  `REPORT.md` больше не требует 20 строк.
- Правило покрытия `legacy_rows` использует отдельное окно, потому что оно стоит на строку выше
  JSON-формы.

### 3.4. Финансовая защита

- Просроченный allocation intent переходит в `reconciling` на 900 секунд и закрывается только
  после двух успешных пустых ответов провайдера. Один пустой ответ не считается доказательством.
- Старый `alex-llm-` Pod без lease/intent старше 300 секунд останавливается как orphan.
- `WAITING_DEVICE` при активном оплачиваемом Pod ограничен 60 секундами: задача останавливается,
  сессия получает `pending_stop` и `waiting_device_timeout`.
- Исправленный контроллер развёрнут на Gateway: sha256 `cd40e1f2…` совпадает с репозиторием,
  self-test PASS, `/lease/ready` — 200.

### 3.5. Production signing

`scripts/build-desktop.ps1` больше не откатывается на тестовый ключ. Релизная сборка:
- по умолчанию берёт только production-ключ;
- подписывает installer через `production-signing.ps1` (пароль из Credential Manager
  `CanallaLLM/UpdaterSigning/Production`, никогда не печатается);
- падает при отсутствии ключа или подписи;
- запускает artifact gate до завершения сборки.

Корневая причина: скрипт вообще не читал пароль из Credential Manager и молча использовал
`canalla-updater-test.key`.

## 4. Исправленные продуктовые дефекты

1. `verify_result` подтверждал только собственные проверки модели — теперь и обязательства.
2. Физический подсчёт строк CSV — заменён CSV-парсером.
3. `__pycache__` менял digest защищённого каталога `tests/`.
4. Правило `index.md` применялось к `REPORT.md`.
5. `WAITING_DEVICE` мог ждать хост десятки минут при работающем Pod.
6. Поздний Pod после `abandoned` intent оставался без надзора.
7. Сборка молча подписывалась тестовым ключом.
8. Задача внутри родительского git-checkout требовала `git_diff` для не-git поручения
   (обнаружено, воспроизведено; решение — изолированный workspace вне репозитория).
9. `agent_state` не видел installer в манифесте 1.2.12 (схема `artifact` вместо `installer`).

## 5. Тесты

| Проверка | Результат |
|---|---|
| Backend suite | **1745 passed, 4 skipped, 0 failed** (917.33 s) |
| Gateway suite | **262 passed** |
| Ruff | All checks passed |
| Новые тесты обязательств/CSV/digest/scope | 24 passed |
| Lease controller + reconciliation | 55 passed |
| `test_sidecar_stamp` | passed в составе suite |

Честно: первый полный прогон дал 1 FAIL в `test_live_web_smoke` (arXiv, внешняя сеть); тест
прошёл сразу при отдельном запуске, затем полный suite прошёл чисто. Оба лога сохранены.

## 6. LIVE-окно 11 Dec 2026

Один Pod `eu0f0ge00i8arn`, A100-SXM4-80GB, **$2.19/ч**, US-MO-1, volume `y92bt25ru8`.
Pod создан 12:13:47, модель готова ~12:17, остановлен 12:49:43. Аренда `terminated`,
провайдер подтвердил отсутствие, 0 Pod.

| Задача | Результат |
|---|---|
| `9e29c27a…` | контролируемый restart backend (listener 20912 → 26212), 41 вызов; workspace внутри git-checkout, финализация потребовала `git_diff`, FAILED |
| `5a01ad18…` | restart 29460 → 28244, 48 вызовов; `index.md` 20/20 и `totals.json` полностью верны; обнаружены три дефекта проверки; REPORT.md не создан |
| `59b064c3…` | restart 20284 → 23068, 25 вызовов после restart; остановлена из-за отсутствия прогресса |

**A25 остаётся PARTIAL**: restart/resume и новые модельные ответы реальны, но ни один прогон не
создал все требуемые артефакты. **A17 PARTIAL**: 26 файлов обработаны в прогоне, source которого
предшествует последним исправлениям. **A15/A16 PARTIAL**: 48 необходимых вызовов — максимум одной
задачи; 36 минут Pod включают startup, диагностику и ремонт harness.

## 7. Финансовый отчёт

| Показатель | Значение |
|---|---|
| Баланс до | `$1.8869887174` |
| Баланс после | `$0.6378973897` |
| Фактическая дельта | **`$1.2490913277`** |
| GPU расчёт (`2.19 × 35.93 мин`) | `$1.3116` |
| Хранение (2 тома, ~0.0125 $/ч) | `$0.0270` |
| Несведённая разница | ~`$0.09` (округление провайдера и задержка ledger) |
| Pod | 1, `eu0f0ge00i8arn` |
| Полезная работа | 3 задачи, 114 tool calls суммарно |
| Простой/диагностика | ~14 минут (startup, три перезапуска backend, две паузы на исправления) |
| Финал | 0 Pod, аренда terminated, оба тома целы |

Платный запуск не повторялся после остановки: при остатке `$0.64` новый Pod не создавался.

## 8. Production signing, installer и updater

| Артефакт | Размер | SHA-256 |
|---|---:|---|
| `Canalla LLM_1.2.12_x64-setup.exe` | 95 619 707 | `f6d0321926b2184e17528fa3621f15ebf8f1cf732a5390998ff0cf7baf8109a4` |
| `…setup.exe.sig` | — | `1ea19d7ef3ce043f85562ed83de28a551baf97a5fffbb27d778a4b86ca5f2502` |
| `alex-llm.exe` | 6 075 392 | `28d3c994dbf70afb79115210d1d3cfd9ab7057eef4ef3916fd0ec6ccef18533f` |
| `alex-backend.exe` | 24 272 368 | `5762685a4945bd15175264d9daadf2a882105473d3747b8ad68b14d5fab3d8fc` |
| source digest | 177 файлов | `e9c07a68d2a78f0d6ed4a25bb73761e67fcfcbccecf025545b1d33b646db4037` |

- Production key: `9B328EFF111D1FB2`; `TestRecovery` подписал пробный файл успешно.
- `release-gate.py verify-artifact`: **8/8 PASS**.
- Staging manifest: 13/13 проверок Gateway, 1.2.11 → 200, 1.2.12 → 204, 1.2.13 → 204.
- **Не опубликовано**: feed не изменялся, реальный клиент 1.2.11 не провёл download → signature →
  install. A31 остаётся PARTIAL.

## 9. Installer lifecycle и сохранность данных

- A28 остаётся PARTIAL: реальные payload 1.2.11/1.2.12, backup, restore и повторный upgrade
  пройдены, но Windows installers не исполнялись. Это честно отражено в матрице.
- A27 PASS: содержимое таблиц, `integrity_check=ok`, `foreign_key_check=0`; количество строк не
  подменяет сравнение содержимого.
- A30 PARTIAL: установленная сборка `8ee102b4` проверена, но новый кандидат `8f495c0` не установлен.
- Кандидат поверх пользовательских данных не устанавливался, потому что PRE_ROLLOUT_READY не
  достигнут.

## 10. Полная матрица A01–A33

| ID | Статус | Тип | Причина/доказательство |
|---|---|---|---|
| A01 | PASS | UNIT | строгая матрица и state |
| A02 | PASS | MODEL_DRIVEN | автономный ремонт |
| A03 | PARTIAL | MODEL_DRIVEN | evidence на `f216d89`, не на текущем source |
| A04 | PASS | REAL_NETWORK | web search |
| A05 | PASS | REAL_NETWORK | Tor-маршрутизация |
| A06 | PARTIAL | REAL_NETWORK | модельный Tor-поиск не завершён |
| A07 | PASS | REAL_NETWORK | Tor Browser |
| A08 | BLOCKED | MODEL_DRIVEN | Browser CU не выполнен на этом source |
| A09 | PASS | MODEL_DRIVEN | Windows GUI |
| A10 | PASS | MODEL_DRIVEN | autonomous repair |
| A11 | PASS | MODEL_DRIVEN | security audit |
| A12 | PARTIAL | OPERATOR | полный модельный аудит 12testers.store не выполнен |
| A13 | PASS | MODEL_DRIVEN | память и проектная изоляция |
| A14 | PASS | MODEL_DRIVEN | compaction |
| A15 | PARTIAL | SCRIPTED | нет 30 минут чистой полезной работы |
| A16 | PARTIAL | SCRIPTED | максимум 48 необходимых вызовов |
| A17 | PARTIAL | MODEL_DRIVEN | 26 файлов, но source предшествует фиксам |
| A18 | PASS | UNIT | отсутствие произвольных лимитов |
| A19 | PASS | NATIVE_HOST | постоянные разрешения |
| A20 | PASS | NATIVE_HOST | файловый доступ |
| A21 | PASS | MODEL_DRIVEN | QR `CANALLA-A21-7D42` |
| A22 | PASS | NATIVE_HOST | скрепка |
| A23 | PARTIAL | MODEL_DRIVEN | evidence на другом source |
| A24 | PASS | MODEL_DRIVEN | Pause/Stop/Resume |
| A25 | PARTIAL | MODEL_DRIVEN | restart/resume есть, корректный финал — нет |
| A26 | PARTIAL | REAL_NETWORK | intent/ownership live; 60-секундный guard — только free-тесты |
| A27 | PASS | UNIT | данные по содержанию |
| A28 | PARTIAL | NATIVE_HOST | binary rollback, не installer lifecycle |
| A29 | PASS | NATIVE_HOST | UI и >1000 событий |
| A30 | PARTIAL | PRODUCTION | кандидат не установлен |
| A31 | PARTIAL | PUBLICATION | подпись и manifest PASS, публикация не выполнена |
| A32 | PASS | REAL_NETWORK | cleanup |
| A33 | PASS | ATTESTATION | VM INTERACTIONS = 0 |

## 11. Git

Коммиты сессии:

```
8f495c0 Stop verification from passing what the task did not do
f7ad030 Sign release builds with the production identity
3158add Count CSV rows with a real parser
9880c7c Keep paying only while work can actually continue
e36b658 Record the recovered signing identity and the honest gate
```

Remote: `feature/canalla-1.2.7-overnight`; force-push, reset и удаление пользовательских данных не
выполнялись.

## 12. Что осталось и почему

| Пункт | Причина |
|---|---|
| A08 Browser CU | платное окно исчерпано; браузерный runtime есть, сценарий не исполнен |
| A12 аудит 12testers.store | требуется отдельный длительный модельный прогон |
| A15/A16/A17/A25 | нужен один длинный корректный прогон; бюджет `$0.64`, новый Pod не создавался |
| A28 | требуется реальный installer lifecycle в изолированной области |
| A30 | PRE_ROLLOUT_READY не достигнут |
| A31 | feed не развёрнут и реальный updater-клиент не проверен |

## 13. Воспроизведение

```powershell
cd apps/backend
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check app tests

cd ..\..
python scripts\canalla-lease-watchdog.py --self-test
python artifacts\acceptance-127\live\capacity_probe.py --rounds 1 --interval 1
python scripts\release-gate.py verify-artifact --installer "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.12_x64-setup.exe"
python scripts\updates-manifest.py check --manifest artifacts\acceptance-127\live\updates-manifest-1.2.12-staging.json --previous 1.2.11 --next-version 1.2.13
python scripts\sync-state.py
python scripts\acceptance-matrix.py
python scripts\agent_state.py --write --validate
```

## 14. Индекс доказательств

- `artifacts/acceptance-127/live/live-window-1.2.12f.json` — окно, деньги, задачи, дефекты.
- `artifacts/acceptance-127/live/long-project-1.2.12-resume*.json` — реальные журналы.
- `artifacts/acceptance-127/live/long-project-1.2.12-partial-verdict.json` — независимый verifier.
- `artifacts/acceptance-127/live/a26-deployment.json` — развёрнутый guard `cd40e1f2…`.
- `artifacts/build-1.2.12-production-final.log` — сборка и artifact gate.
- `artifacts/full-suite-1.2.12-final3.log` — 1745 passed.
- `artifacts/acceptance-127/release-manifest-1.2.12.json` — финальные хэши.
- `artifacts/acceptance-127/live/gate-current.json`, `matrix.md`, `artifacts/agent-state.json`.

## 15. Правило отчётности

Только наблюдаемые данные. `BLOCKED`, `PARTIAL` и `NOT_TESTED` не повышены до `PASS`.
Неудачные прогоны, лишние перезапуски, задержка `WAITING_DEVICE` и незавершённые артефакты
сохранены и названы. Новых скриншотов актуальной сборки нет; старый скриншот установленной
`8ee102b4` не используется как доказательство нового кандидата.
