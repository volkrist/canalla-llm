# CANALLA 1.2.7 — FINAL LIVE RELEASE RESULT

**Продукт:** Canalla LLM Desktop 1.2.7
**Ветка:** `feature/canalla-1.2.7-overnight`
**Дата:** 26 ноября 2026
**Тип отчёта:** завершающая LIVE-приёмка (реальный запуск не состоялся — финансовый и ценовой гейт)

---

## 1. Итоговый вердикт

**`RELEASE_BLOCKED_AUTHORIZATION`.**

Обязательный критерий `LEVEL 7 LIVE` **не выполнялся в этой сессии**, потому что действующие финансовые и ценовые условия его не допускают:

| Условие | Факт | Требование | Итог |
|---|---|---|---|
| Свободно над резервом `$8.50` | **`$0.478779661`** | рабочий минимум **`$1.00`** | **FAIL** |
| GPU в US-MO-1 внутри политики пользователя (`≤ $1.20/ч`) | **нет** (`price_limit`) | нужна карта в пределах политики | **FAIL** |
| GPU в US-TX-3 | **нет** (`gpu_unavailable` при любом потолке) | нужна карта | **FAIL** |
| Активные Pod | `0` | `0` | OK |

`golive.py` вернул **`NO-GO`** (`exit 3`) с текущим манифестом. GPU не запускался, Pod не создавался, деньги не расходовались. `RELEASE_CANDIDATE_READY` не заявляется.

---

## 2. Что проверено в этой сессии

### 2.1 Финансовый preflight (RunPod API, read-only)

| Параметр | Значение | Источник |
|---|---|---|
| Баланс | **`$8.978779661`** | `myself.clientBalance`, `2026-11-26T01:10:37Z` |
| Резерв (не расходуется) | `$8.50` | политика |
| Над резервом | **`$0.478779661`** | расчёт |
| Хранение, два тома | `$0.11666667088866234` на том в сутки → **`$0.009722/ч`** | `/v2/billing/network-volumes` |
| До пересечения резерва | **`49.25` ч = `2.05` суток** | `$0.4788 / $0.009722` |
| GPU-расходы за текущие UTC-сутки | **`$0.000000`** | `/v2/billing/pods` |
| Активные Pod | **`0`** | `/v2/pods` |
| Серия `d516f71c83f347289452398e0f972f98` | израсходовано **`$3.85`** из **`$5.00`**, остаток серии `$1.15` | `artifacts/finance-state.json` |

Баланс снизился с `$8.9982241054` (прошлая сессия) до `$8.978779661` — это **только хранение**, `$0.0194` за ~1.5 часа.

### 2.2 Доступность GPU (оба дата-центра, read-only)

Профиль размещения: US-TX-3/`uwgeaie5b0` и US-MO-1/`y92bt25ru8`, оба 50 GB `STANDARD`, оба подтверждены в своих ДЦ.

| Размещение | Потолок $0.52 | Потолок $1.20 | Потолок $5.00 |
|---|---|---|---|
| US-TX-3 / `uwgeaie5b0` | `gpu_unavailable` | `gpu_unavailable` | `gpu_unavailable` |
| US-MO-1 / `y92bt25ru8` | `price_limit` | `price_limit` | кандидаты есть |

В US-MO-1 при потолке `$5.00` доступны только:

| GPU | VRAM | Цена | Доступность |
|---|---|---|---|
| NVIDIA A100-SXM4-80GB | 80 GB | **`$2.19/ч`** | `LOW` |
| NVIDIA H100 80GB HBM3 | 80 GB | **`$4.39/ч`** | `LOW` |

**Почему это не разрешает запуск:**

1. Обе карты **дороже собственной политики пользователя** (`max_hourly_price = $1.20`). Поднять политику до `$2.19+` значило бы изменить денежную политику ради получения GO — это прямо запрещено.
2. Даже если бы политика позволяла: окно 20 минут на A100 = `$0.73`, с коэффициентом повтора `1.5` = **`$1.095`**, что больше доступных **`$0.4788`**. H100 при `$4.39/ч` исчерпал бы весь остаток за ~6.5 минут.
3. `make_armed.py` фиксирует `MIN_AFFORDABLE_USD = 1.00`; `affordable = min(5.00 − 3.85, 8.978779661 − 8.50) = 0.478779661` → `budget_below_working_minimum`.

### 2.3 Гейты

| Гейт | Результат |
|---|---|
| `preflight-both.py` | выполнен, `pods_active = 0`, оба тома подтверждены |
| `make_armed.py` | `armed = false`, блокеры `budget_below_working_minimum`, `no_bookable_candidate_in_mo1`, `affordable_usd = 0.478779661` |
| `golive.py --minutes 20` | **`NO-GO`**, причины: `manifest_not_armed:budget_below_working_minimum,no_bookable_candidate_in_mo1`; `manifest_head == head == 7230355` (манифест не устарел) |
| `verify-artifact` | **8/8 PASS** |
| Production (read-only) | `users 2 / chats 54 / messages 120`, `integrity ok`, `fk 0`, `alembic 0016` |

---

## 3. LEVEL 7 LIVE: состояние критериев

Платный прогон **не запускался**. Ниже — точное состояние каждого критерия.

| Критерий | Статус | Значение |
|---|---|---|
| Задача создана в настоящем Desktop | `NOT_RUN` (эта сессия) | — |
| Два реальных `TOOL_RESULT` до kill | `NOT_RUN` (эта сессия) | — |
| Принудительное завершение backend | `NOT_RUN` (эта сессия) | — |
| PID до / после | `NOT_RUN` (эта сессия) | — |
| Тот же Pod | `NOT_RUN` (эта сессия) | — |
| Тот же `task_id` | `NOT_RUN` (эта сессия) | — |
| Resume через GUI | `NOT_RUN` (эта сессия) | — |
| Новый `MODEL_RESPONSE` после restart | `NOT_RUN` (эта сессия) | — |
| **Новый `tool_call_id` после restart** | **`NOT_PROVEN`** | — |
| **Новый `TOOL_RESULT` после restart** | **`NOT_PROVEN`** | — |
| Настоящий pytest | `NOT_RUN` (эта сессия) | — |
| Independent verifier | `NOT_RUN` (эта сессия) | — |
| `evidence_ok = true` | `NOT_RUN` (эта сессия) | — |
| Ровно одно `COMPLETED` | `NOT_RUN` (эта сессия) | — |

### Исторически доказанное (не этой сессией)

| Факт | Значение | Где |
|---|---|---|
| Desktop LIVE с настоящей Qwen | task `6598661b-0165-4246-bad9-184f4110048f`: `COMPLETED`, 21 tool call, 3 файла, `verification.tests = passed`, `evidence_ok = true`, `completed_events = 1` | `artifacts/acceptance-127/live/live-final.json` |
| Модель | `orcarouter-qwen38-27b-q5km`, llama.cpp | тот же файл |
| Pod того запуска | `dovjhzrvlg0ff1`, NVIDIA L40S, `$1.09/ч`, US-MO-1 | тот же файл |
| Kill → restart | PID **5720 → 6668**, тот же Pod `3yepn4a202s1y3`, тот же task `2485c5ab`, Resume принят (`RESUMED`) | `artifacts/agent-state.json`, `artifacts/reports/…LIVE-приёмка…md` |
| Новые ответы после restart | задача `76294f9e`: 2 новых `MODEL_RESPONSE`, `tests = passed`, `evidence_ok = true`, 1 `COMPLETED` | те же |
| Новые реальные tool calls после restart | **0** — модель завершила работу до kill | те же |

**Именно этот последний пункт и остаётся незакрытым.** Offline-harness доказывает механику (6 новых `tool_call_id`, 6 новых `TOOL_RESULT` после restart на fake inference), но это не LIVE.

---

## 4. Дефект, найденный и исправленный в этой сессии

| Дефект | Причина | Исправление | Доказательство |
|---|---|---|---|
| `finance_now.py` падал с `AttributeError: 'int' object has no attribute 'quantize'` | `sum()` без начального значения возвращает `int 0`, если за сутки нет строк GPU-биллинга — то есть ровно в первый день без расходов | выделен `day_total(records, day) -> Decimal` с явным `Decimal("0")` | `apps/backend/tests/test_127_finance_now.py` — **3 passed**, Ruff clean |

Это реальный отказ наблюдаемости: финансовый отчёт ломался именно тогда, когда оператору нужен прогноз по хранению. Исправление закоммичено.

---

## 5. Проверки с числами (эта сессия)

| Проверка | Результат |
|---|---|
| `pytest tests/test_127_finance_now.py` | **3 passed** |
| Ruff (изменённый файл + тест) | **All checks passed**, format clean |
| `verify-artifact` | **8 steps · 0 FAIL · 0 BLOCKED → PASS** |
| `golive.py` | **NO-GO** (exit 3) |
| `make_armed.py` | `armed = false` (exit 3) |
| Production read-only | `2 / 54 / 120`, `ok`, `0`, `0016` |

Ранее уже пройденные наборы (backend 1236, gateway 262, Rust 137, Vitest 328, BasedPyright 0/0, release gate 22/22, чистая установка в VirtualBox) **не перезапускались**: продуктовый код с тех прогонов не менялся, а единственные изменения `apps/` — новый тест.

---

## 6. Артефакт и Git

| Поле | Значение |
|---|---|
| Git HEAD | **`2cce2e1`** |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe` |
| Размер | `95 328 406` байт |
| SHA-256 | **`273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5`** |
| Updater-подпись | валидна, ключ `9B328EFF111D1FB2` |
| Authenticode | `WAIVED_BY_OWNER` |
| Собран из | `644b2bd37b4a19be8f227cb199f6f3b2e6e69cce` |
| `artifact.commit` | PASS — изменились только неупаковываемые пути |
| Пересборка | **не выполнялась** (продуктовый код не менялся) |

---

## 7. Деньги и инфраструктура

| Параметр | Значение |
|---|---|
| Итоговый баланс | **`$8.978779661`** |
| Израсходовано за сессию | **`$0.0194`** (только хранение Network Volumes) |
| GPU-расходы за сессию | **`$0.000000`** |
| Серия `d516f71c…` | `$3.85` из `$5.00`, новых полномочий нет |
| Резерв | не тронут |
| Pod | не создавался; активных `0` |
| Тома | `uwgeaie5b0` (US-TX-3), `y92bt25ru8` (US-MO-1) — не изменялись, не удалялись |
| VM приёмки | выключена (`poweroff`), платных ресурсов не держит |

---

## 8. Production

| Показатель | Значение |
|---|---|
| Версия | `1.2.6` (не переустанавливалась) |
| users / chats / messages | `2 / 54 / 120` |
| integrity / FK / alembic | `ok / 0 / 0016` |
| Миграции, device credentials, автозапуск | не изменялись |

---

## 9. Что нужно, чтобы закрыть последний критерий

Один из двух вариантов, и оба — решение владельца, а не инженерное:

1. **Пополнить баланс** так, чтобы над `$8.50` было не меньше `$1.00` **и** хватало на окно по фактической цене MO-1: минимум `$0.73` на 20 минут A100 плюс запас на повтор и остановку. Практически: **пополнение на $2–3** даёт безопасное окно на A100 (`$2.19/ч`).
2. **Дождаться дешёвой карты в US-MO-1** (L40S `$1.09/ч`, A40 `$0.59/ч`): тогда окно укладывается в политику `$1.20/ч`, но всё равно требует, чтобы над резервом было ≥ `$1.00`.

Порядок после появления средств: `finance_now.py` → `preflight-both.py` → `make_armed.py` (пока `armed = true`) → `golive.py` (GO) → `watchdog_arm.py --max-minutes 40` → `level7_gui.py` → остановка Pod с подтверждением через API → обновление ledger.

Снижать `MIN_AFFORDABLE_USD`, поднимать `max_hourly_price` или расходовать резерв ради GO **нельзя** — этого не делалось.

---

## 10. Честные статусы

| Область | Статус |
|---|---|
| LEVEL 1–5 | `PROVEN` |
| LEVEL 6 | `PASS` |
| LEVEL 7 offline | `PASS` |
| **LEVEL 7 LIVE** | **`BLOCKED_AUTHORIZATION`** (+`BLOCKED_EXTERNAL` по цене/ёмкости) |
| Desktop LIVE (исторический) | `PASS` |
| Independent verifier (исторический) | `PASS` |
| Compute 409 / пустой ответ / `files_changed` | `FIXED_AND_VERIFIED` |
| Чистая установка Windows | `PASS` |
| Installer verification | `PASS` (8/8) |
| Release gate | `PASS` (22/22 исторический; verify-artifact 8/8 сейчас) |
| Финансовый отчёт без расходов | `FIXED_AND_VERIFIED` (3 теста) |
| Model-driven Research / Computer Use / Memory LIVE | `NOT_TESTED` |
| Remote CI | `NOT_RUN` (нет scope `workflow`) |
| Publication | не выполнялась |

`RELEASE_CANDIDATE_READY` запрещён, пока `LEVEL7_LIVE ≠ PASS`.

---

## 11. Правило отчётности

Отчёт создан без запроса подтверждения, сохранён на Рабочем столе в Markdown и самодостаточном HTML и продублирован в `artifacts/reports/`. Приведены только наблюдаемые данные: `NOT_RUN`, `NOT_PROVEN` и `BLOCKED_*` не повышены до `PASS`; платные ресурсы не создавались; секреты не раскрыты (хеши, идентификаторы ключей и пути допустимы).
