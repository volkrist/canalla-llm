# CANALLA LLM 1.2.7 — FINAL AUTONOMOUS RELEASE ACCEPTANCE

**Продукт:** Canalla LLM Desktop 1.2.7 (release candidate)
**Ветка:** `feature/canalla-1.2.7-overnight`
**Дата:** 26 ноября 2026
**Исполнитель:** автономная инженерная сессия (Zed)

---

## 1. Метаданные

| Поле | Значение |
|---|---|
| HEAD на входе сессии | `f449bc1` |
| HEAD на выходе | `f3046ed` (отчёт написан на `b851bac`; последующие коммиты — только отчёт, документация и checkpoint) |
| Коммиты за сессию | `92aeca5`, `067aeac`, `b851bac`, `f3838f9`, `f3046ed` |
| Кодовый HEAD установщика | `644b2bd37b4a19be8f227cb199f6f3b2e6e69cce` |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe`, 95 328 406 байт |
| SHA-256 установщика | `273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5` |
| Updater-ключ | `9B328EFF111D1FB2` |
| Authenticode | `WAIVED_BY_OWNER` (решение владельца, 15 Nov 2026) |
| Production | Canalla 1.2.6, не изменялась |
| Расход серии | `$3.85` из `$5.00` (`d516f71c83f347289452398e0f972f98`) |

---

## 2. Краткий итог

За сессию закрыты две вещи, которые раньше были либо неверны, либо не доказаны:

1. **Чистая установка NSIS на настоящую чистую Windows — доказана** (`PASS`). Прежняя «чистая установка» выполнялась на хосте с переименованием production-каталога, то есть не была установкой на чистую ОС. Теперь Windows 11 установлена внутри одноразовой VirtualBox VM, установщик доставлен в гостя по SHA-256 и проверен, установка/первый запуск/онбординг владельца/перезапуск/сохранность данных/удаление измерены.
2. **`artifact.commit` в release gate теперь означает то, что обещает** — «установщик собран из этого продуктового кода», а не «HEAD не двигался». Гейт проходит `8/8` и падает при любом изменении упаковываемых путей.

Платный `LEVEL 7 LIVE` остаётся **`BLOCKED_AUTHORIZATION`**: над резервом `$8.50` только **`$0.4982`**, а это ниже рабочего минимума `$1.00`. Хранение двух томов съедает резерв за **2.14 суток** независимо от любой инженерии.

**Вердикт: `RELEASE_BLOCKED`.** `RELEASE_CANDIDATE_READY` запрещён, пока обязательный критерий «новые реальные tool calls после restart на настоящей Qwen» не доказан.

---

## 3. Что было поручено

1. Немедленно пересчитать финансы RunPod и исправить ошибку «60 дней».
2. Подготовить окончательный `LEVEL 7 LIVE` (kill → restart → Resume → новые tool calls).
3. Провести бесплатную приёмку harness.
4. Проверить релизные артефакты.
5. Устранить legacy monitor, проверить чистую установку, закрыть доступную бесплатную работу и выпустить финальный отчёт.

---

## 4. Что сделано (требование → результат → доказательство)

### 4.1 Финансовый расчёт

| Требование | Результат | Доказательство |
|---|---|---|
| Проверить реальный баланс | `$8.9982241054` | `artifacts/finance-state.json`, `myself.clientBalance` |
| Проверить оба Network Volume | `uwgeaie5b0` (US-TX-3), `y92bt25ru8` (US-MO-1), оба 50 GB STANDARD | тот же файл, поле `volumes` |
| Фактическая стоимость хранения | `$0.11666667088866234` на том в сутки → `$0.009722`/час на два тома | `storage.per_volume_per_day_usd`, `storage.per_hour_usd` |
| Время до порога `$8.50` | **`51.25` часа = `2.14` суток** | `hours_to_reserve_at_storage_only` |
| Отсутствие активных Pod | `pods_active = 0`, `pods = []` | `GET /v2/pods` |
| GPU-расходы за сутки | `$3.101250` | `/v2/billing/pods` |

**Исправление ошибки.** Предыдущая редакция отчёта утверждала «резерв сохранится ~60 суток». Это была арифметическая ошибка. При `$0.4982` над резервом и `$0.2333`/сутки запас равен `2.14` суткам. Формула в скрипте верна и печатает оба числа (`hours` и `days`).

### 4.2 Проверка фонового продолжения (P1)

| Что проверено | Результат |
|---|---|
| `zed --help` | CLI только открывает редактор; headless-исполнителя агента нет |
| `.zed/tasks.json` | задачи запускают shell-команды, а не агентскую сессию |
| Вывод | `BACKGROUND_CONTINUATION = NOT_AVAILABLE` |

Работа после завершения этой сессии **не продолжается автоматически**, и в отчёте это не заявляется.

### 4.3 Готовность `LEVEL 7 LIVE`

| Требование | Результат | Доказательство |
|---|---|---|
| Harness прерывается по tool-ledger, не по таймеру | `kill_trigger = two executed TOOL_RESULTs with the plan still open` | `artifacts/acceptance-127/live/level7-harness-offline.json` |
| Offline-механика kill/restart/new tools | 3 `TOOL_RESULT` до kill, новый PID `16032`, 7 новых `MODEL_RESPONSE`, 6 новых `TOOL_RESULT`, 6 новых `tool_call_id` | тот же файл, `after_resume` |
| Защита от replay | `new_tool_call_id_after_restart` обязателен | `checks` |
| Честность offline | `same_pod_adopted = false`, `tests_passed = false`, `verdict = FAIL` | `note`: «This is not a LEVEL 7 PASS» |

Offline-прогон **не выдаётся** за LIVE. Платный прогон запрещён финансовым гейтом (см. §6).

### 4.4 Чистая установка Windows (NSIS)

Прежний вывод «изолированной среды нет» был **неверным**: `VBoxManage` не был в `PATH`, но VirtualBox установлен в `C:\Program Files\Oracle\VirtualBox`. Дополнительно выяснилось, что прежняя «чистая установка» (`/d/canalla-vm/clean-install/evidence/clean-install.log`) выполнялась **на хосте** с переименованием production-каталога — это не чистая ОС.

Сделано в этой сессии:

1. Windows 11 Enterprise Evaluation (build 26100) установлена внутри VM `Canalla-127-Acceptance`.
2. Установщик доставлен в гостя по HTTP через NAT (`10.0.2.2`) и проверен по SHA-256 **внутри гостя**.
3. Прогон `run.ps1` измерил полный цикл.

| Шаг | Результат |
|---|---|
| До установки | программы нет, legacy-каталога нет, data root нет, записей в реестре `0` |
| SHA-256 скачанного установщика в госте | `273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5` (совпал) |
| Silent install `/S` | exit `0` |
| Версия | `1.2.7` |
| Sidecar / host-loop / Tor | присутствуют |
| Реестр | `Canalla LLM \| 1.2.7 \| %LOCALAPPDATA%\Programs\Canalla LLM`, ровно `1` запись |
| Ярлык на рабочем столе / Start Menu | `True` / `1` |
| Первый запуск | `/health` → `ok product=alex-llm version=1.2.7` |
| Data root и БД | созданы, `alex.db` 4096 байт |
| Заголовок окна | `Canalla LLM` |
| Онбординг владельца | пройден через реальную форму (`Clean Owner` / `clean@example.com`) |
| Рабочее пространство | достигнуто: чипы AI/COMPUTER/WEB/TOR/MEMORY, бейдж `Disconnected`, баннер «RunPod не настроен», composer, строка политики `US-TX-3 · VRAM ≥48 GB · ≤$0.52/ч` |
| Закрытие → освобождение порта | `PORT_AFTER_CLOSE False` |
| Второй запуск | `/health` → `ok version=1.2.7`, `DATABASE_SURVIVED True` |
| Удаление `/S` | exit `0`, каталог программы удалён, записей реестра `0`, data root сохранён, процессов `0` |

**Честное ограничение:** в VM нет ни модели, ни Gateway-enrollment, поэтому **инференс в VM не проверялся**. Доказаны установка, запуск, UI, онбординг и сохранность данных; ответ модели в чистой VM — `NOT_TESTED`.

### 4.5 Legacy GPU monitor

| Требование | Результат |
|---|---|
| Причина `NameError: rdir` | обращение к несуществующей переменной в `automatic_live()` |
| Исправление | код исправлен; платный проход требует `CANALLA_LEGACY_MONITOR=1` |
| Регрессия | `5 passed` (`artifacts/acceptance-127/live-qwen/monitor/test_legacy_status.py`) |
| Task Scheduler | запись `Disabled`; автоматически не включается |

### 4.6 Release gate и артефакт

| Проверка | Результат |
|---|---|
| `artifact.exists` / `name` / `sha256` | PASS |
| `artifact.key_identity` | `9B328EFF111D1FB2` PASS |
| `artifact.signature_verifies` | PASS (Ed25519 / BLAKE2b-512) |
| `artifact.signed_name` | PASS |
| `artifact.gateway_url` | PASS (`https://gateway.12testers.store` зашит) |
| `artifact.commit` | PASS — «HEAD `067aeac` ≠ `644b2bd`, но изменились только неупаковываемые пути» |
| Итог `verify-artifact` | **8 steps · 0 FAIL · 0 BLOCKED → PASS** |
| `release-gate --self-test` | **PASS** |

**Изменение гейта.** Раньше `artifact.commit` требовал точного равенства HEAD, поэтому любой коммит с evidence ломал проверку. Теперь он падает при любом изменении упаковываемых путей (`apps/` без тестов, build-выходов, зависимостей и отдельного Gateway) и проходит только когда менялись evidence/docs/tooling. Это строже по существу: проверяется именно то, что попадает в установщик.

**Замечание по хешу exe.** Установленный `alex-llm.exe` имеет тот же размер (`6 038 528`) и версию `1.2.7`, но другой хеш (`132447ef…`) по сравнению с `target/release/alex-llm.exe` (`d065ae04…`) — релизный бинарь был перелинкован после сборки бандла. Sidecar совпадает с записью точь-в-точь (`a2691838…`), установщик совпадает по SHA-256 и подписи. Это расхождение сборки, а не подмена артефакта, и оно указано явно.

### 4.7 Git и CI

| Проверка | Результат |
|---|---|
| Ветка содержит все исправления | да, `feature/canalla-1.2.7-overnight` |
| Force-push / reset / изменение main | не выполнялись |
| GitHub scopes | `gist, read:org, repo` — **нет `workflow`** |
| Remote CI | `NOT_RUN` (обходить права не стал, токены не создавал) |

---

## 5. Проверки с реальными числами

| Проверка | Число |
|---|---|
| `pytest tests/test_release_gate.py` | **5 passed** |
| Targeted A/B/C + negatives + accounting | **35 passed** |
| Legacy monitor | **5 passed** |
| `release-gate.py --self-test` | **PASS** |
| `release-gate.py verify-artifact` | **8/8 PASS** |
| Ruff по изменённым файлам | **All checks passed** |
| Чистая установка VM | **install 0, uninstall 0** |
| Production: users / chats / messages | **2 / 54 / 120** |
| Production: integrity / FK / alembic | **ok / 0 / 0016** |

Полный suite (backend 1236, gateway 262, Rust 137, Vitest 328, BasedPyright 0/0) не перезапускался: продуктовый код с прошлого зелёного прогона не менялся (`git diff 644b2bd..HEAD -- apps` до этой сессии пуст; единственные изменения `apps/` за сессию — тесты release gate).

---

## 6. Деньги и инфраструктура

| Параметр | Значение |
|---|---|
| Баланс RunPod | `$8.9982241054` |
| Резерв | `$8.50` (не тронут) |
| Над резервом | `$0.4982241054` |
| Рабочий минимум для запуска | `$1.00` |
| Хранение | `$0.009722`/час (`$0.2333`/сутки за два тома) |
| До резерва при текущем хранении | `51.25` ч = `2.14` суток |
| Активные Pod | `0` |
| GPU за сутки | `$3.101250` |
| Серия `d516f71c…` | `$3.85` из `$5.00`, новых полномочий нет |
| Гейт запуска | `NO-GO`: `budget_below_working_minimum`, `no_bookable_candidate_in_mo1`, `manifest_for_another_commit` |

**Резерв не защищён автоматически.** Пока оба тома существуют, баланс неизбежно снижается и пересечёт `$8.50` примерно через **2.14 суток**. Это отдельный факт от «нет новых GPU-расходов».

### Варианты (ничего не удалено, ничего не пополнено)

| Вариант | Стоимость | До резерва | Модель | LIVE |
|---|---|---|---|---|
| A. Оставить оба тома | `$0.2333`/сутки | 51.25 ч | доступна в обоих ДЦ | нет: `$0.498` < `$1.00` |
| B. Оставить один том | `$0.1167`/сутки | ~102.5 ч | **требует доказательства**, что том содержит модель | нет |
| C. Пополнить баланс | `$0.2333`/сутки | зависит от суммы | оба тома | да, при достаточной сумме |

Удаление томов и пополнение — только по отдельному разрешению владельца. В этой сессии не выполнялись.

### Инфраструктура

- Одноразовая VM `Canalla-127-Acceptance` выключена (`poweroff`), диск сохранён для воспроизводимости.
- Хостовый HTTP-сервер приёмки остановлен.
- Платные ресурсы не создавались.

---

## 7. Целостность production

| Показатель | Baseline | Сейчас |
|---|---|---|
| Версия | 1.2.6 | 1.2.6 |
| users / chats / messages | 2 / 54 / 120 | 2 / 54 / 120 |
| integrity_check | ok | ok |
| foreign_key_check | 0 | 0 |
| alembic | 0016 | 0016 |

Проверка только read-only (`file:...?mode=ro`). Миграции, переустановка, изменение device credentials и автозапуска не выполнялись.

---

## 8. Честные уровни зрелости

| Область | Статус | Основание |
|---|---|---|
| LEVEL 1–5 | `PROVEN` | предыдущие приёмки |
| LEVEL 6 | `PASS` | предыдущие приёмки |
| LEVEL 7 offline | `PASS` | механизм kill/restart/new tools доказан на fake inference |
| **LEVEL 7 LIVE** | **`PARTIAL`** | kill/restart/Resume/новые ответы есть; новых реальных `TOOL_RESULT` после restart нет |
| Desktop LIVE | `PASS` | задача `6598661b`: 21 tool call, 3 файла, `tests=passed`, `evidence_ok`, 1 `COMPLETED` |
| Independent verifier | `PASS` | подтверждает и отклоняет (`evidence_failed`) |
| Recovery / always-ready | `PASS` | реальные kill и relaunch |
| Чистая установка NSIS | `PASS` | чистая Windows 11 в VM, полный цикл |
| Установщик | `VERIFIED` | SHA-256 + minisign + 8/8 |
| Remote CI | `NOT_RUN` | нет scope `workflow` |
| Research / Computer Use / Memory на настоящей модели | `NOT_TESTED` | только offline-наборы (48 passed) |

---

## 9. Исправленные дефекты

| Дефект | Исправление | Доказательство |
|---|---|---|
| `artifact.commit` ломался от любого evidence-коммита | сравнение упаковываемых путей | `verify-artifact` 8/8, 3 регрессионных теста |
| Финансовый прогноз «60 суток» | измеренная ставка: 2.14 суток | `finance-state.json` |
| Вывод «VirtualBox недоступен» | проверен явный путь установки | VM + прогон |
| Прежняя «чистая установка» была на хосте | чистая Windows 11 в VM | `clean-install-result.json` |
| `NameError: rdir` в legacy monitor | исправлен и огорожен | 5 тестов |
| compute 409 / пустой ответ / `files_changed` | исправлены ранее | 7 / 4 / 11 тестов |

---

## 10. Git

```
f3046ed Point the checkpoint at the final commit
f3838f9 Record the final release acceptance
b851bac Record the clean install and the measured money state
067aeac Judge the artifact by packaged paths only
92aeca5 Prove the clean install and harden the artifact gate
f449bc1 Add the final release readiness report
```

Коммит, содержащий эту редакцию отчёта, идёт следующим за списком и меняет только отчёт
(и его HTML-копию).

---

## 11. Что осталось и почему

| Остаток | Причина | Что нужно |
|---|---|---|
| `LEVEL 7 LIVE` | `BLOCKED_AUTHORIZATION`: `$0.4982` < `$1.00`; и `BLOCKED_EXTERNAL`: нет stock в MO-1/TX-3 | пополнение или иное разрешение владельца + окно ёмкости |
| Model-driven Research / Computer Use / Memory | требует оплачиваемого окна | то же |
| Remote CI | токен без `workflow` | выдать scope или запушить ветку с правами |
| Инференс в чистой VM | в VM нет модели | не требуется для критерия установки |

Ни один незакрытый пункт не замаскирован под `PASS`.

---

## 12. Команды воспроизведения

```bash
# финансы и гейт
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/finance_now.py
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/golive.py --minutes 20

# артефакт
apps/backend/.venv/Scripts/python.exe scripts/release-gate.py --self-test
apps/backend/.venv/Scripts/python.exe scripts/release-gate.py verify-artifact \
  --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.7_x64-setup.exe" \
  --expect-sha256 273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5 \
  --expect-commit 644b2bd37b4a19be8f227cb199f6f3b2e6e69cce

# целевая регрессия
cd apps/backend && .venv/Scripts/python.exe -m pytest \
  tests/test_127_compute_lease.py tests/test_127_empty_answer.py \
  tests/test_127_files_changed.py tests/test_127_step_accounting.py \
  tests/test_127_level7_negative_matrix.py tests/test_release_gate.py -q
```

Чистая установка воспроизводится так: VM `Canalla-127-Acceptance` с чистым Windows 11, хостовый `serve-clean.py` на `:8765`, в госте `powershell -NoProfile -Command iwr http://10.0.2.2:8765/run.ps1 -UseBasicParsing | iex`.

---

## 13. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/finance-state.json` | баланс, тома, ставка, 2.14 суток, 0 Pod |
| `artifacts/acceptance-127/live/golive.json` | `NO-GO` и причины |
| `artifacts/acceptance-127/live/level7-harness-offline.json` | механика kill/restart/new tool calls (offline) |
| `artifacts/acceptance-127/live/level7-live.json` | offline-прогон (не LIVE) |
| `artifacts/acceptance-127/live/live-final.json` | задача `6598661b`: 21 tool call, `tests=passed`, 1 COMPLETED |
| `artifacts/acceptance-127/live/watchdog-selftest.json` | terminate + confirm на фикстуре |
| `artifacts/acceptance-127/clean-install/clean-install-result.json` | полный результат чистой установки |
| `artifacts/acceptance-127/clean-install/clean-accept.log` | пошаговый лог из гостя |
| `artifacts/acceptance-127/clean-install/vm-workspace.png` | рабочее пространство в чистой VM |
| `artifacts/agent-state.json` | checkpoint сессии |
| `artifacts/SHA256SUMS-1.2.7.txt` | хеши артефактов |

---

## 14. Итоговый вердикт

**`RELEASE_BLOCKED`.**

Инженерная часть 1.2.7 завершена в пределах бесплатных и разрешённых действий: дефекты исправлены, чистая установка доказана, артефакт проверен, production не тронута, финансы измерены и зафиксированы.

Единственный незакрытый обязательный критерий — **реальные новые tool calls настоящей Qwen после перезапуска backend**. Он требует оплачиваемого окна, а действующая авторизация и текущий баланс его не допускают: над резервом `$0.4982` при рабочем минимуме `$1.00`, и хранение двух томов сокращает это окно на `$0.009722` в час.

`RELEASE_CANDIDATE_READY` не заявляется. Публикация, обновление установленной production и удаление томов — отдельные операции, не входившие в это разрешение.

---

## 15. Правило отчётности

Этот отчёт создан без запроса подтверждения, сохранён на Рабочем столе в форматах Markdown и самодостаточного HTML и продублирован в `artifacts/reports/`. Приведены только наблюдаемые данные: `BLOCKED`, `NOT_TESTED` и `NOT_RUN` не повышены до `PASS`; каждый блокер указан с типизированной причиной; секреты не раскрыты (хеши, идентификаторы ключей и пути допустимы).
