# CANALLA 1.2.7 — FINAL LIVE RELEASE RESULT

**Продукт:** Canalla LLM Desktop 1.2.7
**Ветка:** `feature/canalla-1.2.7-overnight`
**Версия отчёта:** 26 ноября 2026, 01:30 UTC (заменяет предыдущую редакцию: добавлена новая финансовая авторизация и свежий preflight)
**Тип:** завершающая LIVE-приёмка

---

## 1. Вердикт

**`RELEASE_BLOCKED_AUTHORIZATION`.**

Владелец расширил *полномочия* (до `$2.19/ч`, A100, `$2.00` дополнительно, серия `$7.00`), но **баланс счёта не пополнялся**:

| Условие | Факт | Требование | Итог |
|---|---|---|---|
| Свободно над резервом `$8.50` | **`$0.478779661`** | **`$1.095`** (окно 20 мин на A100 `$2.19/ч` + один повтор) | **FAIL** |
| Дефицит | **`$0.616220339`** | — | — |
| GPU в US-MO-1 в пределах авторизации | **есть**: A100-SXM4-80GB, `$2.19/ч` | `≤ $2.19/ч` | OK |
| GPU в US-TX-3 | нет (`gpu_unavailable`) | — | не требуется |
| Активные Pod | `0` | `0` | OK |

GPU **не запускался**, Pod **не создавался**, деньги **не расходовались**, резерв **не тронут**. `RELEASE_CANDIDATE_READY` не заявляется.

---

## 2. Новая финансовая авторизация применена

Полномочия от 26 ноября 2026 зафиксированы в одном модуле `artifacts/acceptance-127/live/finance_policy.py`, который импортируют `preflight-both.py`, `make_armed.py` и `golive.py`. До этого три компонента использовали разные пороги (`$0.60`, `$1.00`, свой коэффициент повтора) — это был дефект, теперь он устранён.

| Предел | Значение | Где |
|---|---|---|
| Максимальная цена GPU | `$2.19/ч` | `MAX_HOURLY_PRICE_USD` |
| Дополнительный GPU-расход в задаче | `$2.00` | `PER_TASK_CAP_USD` |
| Накопленный расход серии | `$7.00` | `SERIES_CAP_USD` |
| Защищённый резерв | `$8.50` | `RESERVE_USD` |
| Одновременно Pod | `1` | `MAX_PODS` |
| Рабочий минимум | `max($1.00, окно × 1.5)` | `required_usd()` |

Рабочий минимум **не снижен**: для A100 он *вырос* до `$1.095`. Тесты: **7 passed** (`apps/backend/tests/test_127_finance_policy.py`), включая проверку точного дефицита и отказа при цене выше авторизации (H100 `$4.39`).

Дополнительно: `level7_gui.py` перед любой бронью выставляет политику приложения через штатный `PUT /compute/preferences` в `max_hourly_price = 2.19`, `session_budget = 2.00` и **падает закрыто**, если приложение не подтвердило значение. Раньше окно могло уйти в `price_limit` из-за старого потолка `$1.20`.

---

## 3. Финансовый preflight (RunPod API, read-only, `2026-11-26T01:28:27Z`)

| Параметр | Значение |
|---|---|
| Баланс | **`$8.978779661`** |
| Резерв | `$8.50` |
| Над резервом | **`$0.478779661`** |
| Хранение двух томов | `$0.009722/ч` (`$0.2333`/сутки) |
| До пересечения резерва | `49.25` ч = `2.05` суток |
| GPU-расходы за UTC-сутки | `$0.000000` |
| Активные Pod | **`0`** |
| Серия `d516f71c83f347289452398e0f972f98` | `$3.85` из `$7.00`, остаток серии `$3.15` |

Баланс не менялся между двумя чтениями (`01:23:35Z` и `01:28:27Z`) — пополнения не было.

---

## 4. Доступность GPU при авторизованном потолке `$2.19`

| Размещение | $0.52 | $1.20 | **$2.19** | $5.00 |
|---|---|---|---|---|
| US-TX-3 / `uwgeaie5b0` | gpu_unavailable | gpu_unavailable | **gpu_unavailable** | gpu_unavailable |
| US-MO-1 / `y92bt25ru8` | price_limit | price_limit | **кандидат есть** | кандидат есть |

Кандидат в US-MO-1 (том модели):

| GPU | VRAM | Цена | Cloud | Доступность | Том |
|---|---|---|---|---|---|
| **NVIDIA A100-SXM4-80GB** | 80 GB | **`$2.19/ч`** | SECURE | `LOW` | `y92bt25ru8` |

Ровно та карта, которую авторизовал владелец. H100 (`$4.39/ч`) в расчёт не берётся: он выше потолка и запрещён заданием.

---

## 5. Гейты

| Гейт | Результат |
|---|---|
| `preflight-both.py` | `verdict = NO-GO`, `shortfall_usd = 0.616220339` |
| `make_armed.py` | `armed = false`, блокер ровно один: `budget_below_working_minimum` |
| `golive.py --minutes 20` | **`NO-GO`** (exit 3): `manifest_not_armed:budget_below_working_minimum`, `budget_insufficient:0.4788<1.0950 shortfall=0.616220339` |
| `verify-artifact` | **8/8 PASS** |
| Production (read-only) | `2 / 54 / 120`, `integrity ok`, `fk 0`, `alembic 0016` |

Манифест пересоздан на текущем HEAD; его хеши соответствуют скриптам, `manifest_head == head`. Дефицит в `golive.py` теперь считается по **фактической** карте из манифеста (A100 `$2.19`), а не по каталожной строке A40, которая в MO-1 не бронируется — раньше гейт занижал стоимость окна.

---

## 6. LEVEL 7 LIVE: состояние критериев

Платный прогон **не запускался**. Ни один критерий не засчитан.

| Критерий | Статус |
|---|---|
| Задача через реальный GUI Canalla | `NOT_RUN` |
| Два реальных `TOOL_RESULT` до kill | `NOT_RUN` |
| Checkpoint до завершения | `NOT_RUN` |
| Принудительное завершение backend | `NOT_RUN` |
| PID исчез / новый PID | `NOT_RUN` |
| Тот же Pod / тот же `task_id` | `NOT_RUN` |
| Resume через GUI | `NOT_RUN` |
| Новый `MODEL_RESPONSE` после restart | `NOT_RUN` |
| **Новый `tool_call_id` после restart** | **`NOT_PROVEN`** |
| **Новый реальный `TOOL_RESULT` после restart** | **`NOT_PROVEN`** |
| Отсутствие replay | `NOT_RUN` |
| Настоящий pytest | `NOT_RUN` |
| `verify_result` / independent verifier | `NOT_RUN` |
| `evidence_ok = true` | `NOT_RUN` |
| Ровно одно `COMPLETED` | `NOT_RUN` |

### Исторически доказанное (не этой сессией)

- Desktop LIVE `6598661b-0165-4246-bad9-184f4110048f`: `COMPLETED`, 21 tool call, 3 файла, `tests = passed`, `evidence_ok = true`, `completed_events = 1`; модель `orcarouter-qwen38-27b-q5km`, Pod `dovjhzrvlg0ff1`, L40S `$1.09/ч`, US-MO-1.
- Kill → restart: PID **5720 → 6668**, тот же Pod `3yepn4a202s1y3`, тот же task `2485c5ab`, Resume принят.
- `76294f9e`: 2 новых `MODEL_RESPONSE` после restart, `tests = passed`, 1 `COMPLETED`, **0 новых tool call**.

Незакрытым остаётся **именно** новый реальный tool call после restart.

---

## 7. Что сделано в этой сессии

| Работа | Результат | Доказательство |
|---|---|---|
| Единая финансовая политика вместо трёх разных | `finance_policy.py` + импорт в трёх скриптах | `preflight-both.py`, `make_armed.py`, `golive.py` |
| Тесты политики | **7 passed** | `apps/backend/tests/test_127_finance_policy.py` |
| Preflight на авторизованном потолке | A100 `$2.19` найден в MO-1 | `artifacts/acceptance-127/live/preflight-both.json` |
| Манифест на текущем HEAD | `armed = false`, один блокер | `ARMED-manifest.json` |
| Политика применяется харнессом до брони | `PUT /compute/preferences` = 2.19 / 2.00, fail-closed | `level7_gui.py` |
| Гейт считает фактическую карту | `$1.095` вместо каталожных `$1.00` | `golive.json` |
| Дефект `import sys` в `make_armed.py` | поймал ruff, исправлен | `ruff check` — clean |
| Отчёт без GPU-расходов | `day_total()` → `Decimal` | `test_127_finance_now.py` — 3 passed |

Проверки: Ruff по изменённым скриптам — **All checks passed**; `pytest` целевых файлов — **15 passed**.

---

## 8. Артефакт и Git

| Поле | Значение |
|---|---|
| Git HEAD | **`3d1e119`** — последний коммит с кодом и финансовой политикой; последующие коммиты меняют только отчёт, checkpoint и снимок баланса |
| Установщик | `Canalla LLM_1.2.7_x64-setup.exe` |
| Размер | `95 328 406` байт |
| SHA-256 | **`273dd25ec07d9900388bc6bf04c9ffc986222c6035eecb40ebb94c7c280d99c5`** |
| Updater-подпись | валидна, ключ `9B328EFF111D1FB2` |
| Authenticode | `WAIVED_BY_OWNER` |
| Собран из | `644b2bd37b4a19be8f227cb199f6f3b2e6e69cce` |
| Пересборка | не выполнялась (продуктовый код не менялся) |

---

## 9. Production

`Canalla 1.2.6`: версия не менялась, `users 2 / chats 54 / messages 120`, `integrity ok`, `fk 0`, `alembic 0016`. Миграции, device credentials, автозапуск и пользовательские данные не затрагивались.

---

## 10. Точный блокер и следующий шаг

**Запрет:** нельзя начинать окно, пока над `$8.50` нет `$1.095`. Дефицит — **`$0.616220339`**. Это не вопрос политики (политика теперь позволяет A100 `$2.19`), а вопрос **средств на счёте**.

**Минимально необходимое пополнение:** `+$0.62` → баланс `≥ $9.595`.
**Чтобы использовать всю авторизацию `$2.00`:** баланс `≥ $10.50` (`+$1.52`).

После пополнения весь путь — четыре команды, без правок кода:

```
python artifacts/acceptance-127/live/finance_now.py
python artifacts/acceptance-127/live/preflight-both.py        # JWT_SECRET обязателен для Settings
python artifacts/acceptance-127/live/make_armed.py            # ждём armed = true
python artifacts/acceptance-127/live/golive.py --minutes 20   # ждём GO
```

Затем: `watchdog_arm.py --max-minutes 40` (detached) → `level7_gui.py` (он сам выставит политику 2.19) → остановка Pod → `GET /v2/pods == []` → обновление ledger.

Ожидаемая стоимость окна: 20 мин × `$2.19` = `$0.73`; с одним повтором — `$1.095`; в пределах авторизованных `$2.00` и серии `$7.00`.

Пополнение, удаление томов, повышение потолка выше `$2.19` и расход резерва — только по решению владельца; в этой сессии ничего из этого не выполнялось.

---

## 11. Честные статусы

| Область | Статус |
|---|---|
| LEVEL 1–5 | `PROVEN` |
| LEVEL 6 | `PASS` |
| LEVEL 7 offline | `PASS` |
| **LEVEL 7 LIVE** | **`BLOCKED_AUTHORIZATION`** |
| Desktop LIVE (исторический) | `PASS` |
| Independent verifier (исторический) | `PASS` |
| Recovery / always-ready | `PASS` |
| Чистая установка Windows | `PASS` |
| Installer verification | `PASS` (8/8) |
| Release gate | `PASS` (22/22 исторический; 8/8 сейчас) |
| Production 1.2.6 | сохранена |
| Model-driven Research / Computer Use / Memory LIVE | `NOT_TESTED` |
| Remote CI | `NOT_RUN` (нет scope `workflow`) |
| Публикация | не выполнялась |

`RELEASE_CANDIDATE_READY` запрещён, пока `LEVEL7_LIVE ≠ PASS`.

---

## 12. Правило отчётности

Отчёт создан без запроса подтверждения, сохранён на Рабочем столе в Markdown и самодостаточном HTML и продублирован в `artifacts/reports/`. Приведены только наблюдаемые данные: `NOT_RUN`, `NOT_PROVEN` и `BLOCKED_*` не повышены до `PASS`; платные ресурсы не создавались; секреты не раскрыты.
