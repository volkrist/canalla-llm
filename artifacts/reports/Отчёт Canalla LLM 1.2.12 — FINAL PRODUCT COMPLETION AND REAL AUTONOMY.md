# CANALLA LLM — FINAL PRODUCT COMPLETION AND REAL AUTONOMY

## Метаданные

| | |
|---|---|
| Продукт | **Canalla LLM 1.2.12** |
| Ветка | `feature/canalla-1.2.7-overnight` |
| Коммит кода | **`f34d2b0`** (родитель `cfd840b`) |
| Дата | 12–13 декабря 2026 |
| Модель | `orcarouter-qwen38-27b-q5km`, llama.cpp, окно 32768 |
| Gateway | `https://gateway.12testers.store` — `ready:true`, version 1.2.3, protocol 1, database ok |
| Production updater key | `9B328EFF111D1FB2` (подпись проверена) |
| Баланс RunPod на конец работы | **$2.8862604484** (16:12 UTC; хранение продолжается), Pod'ов **0** |
| VM-взаимодействий в этой сессии | **0** |

---

## 1. Что фактически изменилось в интеллекте и автономности

Главное изменение — **цель поручения теперь является объектом, который строит модель, а проверяет
контроллер**, а не фразой «Original request is addressed».

1. **Goal Contract.** Продуктовая LLM один раз за задачу вызывает инструмент
   `declare_goal_contract` и возвращает структуру `{goal, constraints, deliverables,
   required_outcomes, verification_requirements, subtasks}`. Она сохраняется в
   `facts["goal_contract"]` (переживает compaction), попадает в состояние каждого хода и
   проверяется контроллером по реальным файлам и живому состоянию браузера. Модуль:
   `apps/backend/app/tools/local/goal_contract.py`.
2. **Завершение больше не принимается на слово.** `LocalTaskController.conclude` пропускает
   проверку только для действительно тривиального хода (`_trivial`: нет инструментов, фактов,
   контракта и обязательств). Всё остальное проходит `final_review`. Незакрытые пункты
   возвращаются модели **конкретным списком действий**, а не общим напоминанием.
3. **Конец ложного COMPLETED.** Если бюджет подсказок исчерпан, не-кодовая задача паркуется в
   `WAITING_USER` с сохранением task_id, фактов, браузерной сессии и точного списка недостающего;
   кодовая задача по-прежнему честно падает с реальной причиной (`tests_not_verified`).
   `resume` теперь принимает и `FAILED`, и `WAITING_USER`.
4. **Браузерное исполнение стало доказательным.** Submit подтверждается реальным событием
   страницы (`submit`), POST-запросом с form-data или навигацией; значения полей сверяются с
   живым снимком (`BROWSER_STATE`), а не с историей вызовов; `press` сам по себе больше не
   считается submit; `my-text` не совпадает с `my-textarea`; значения сравниваются с учётом
   регистра; обязательные клики проверяются независимо от submit.
5. **Контроллер разрывает бесполезный цикл.** После двух раундов «open/read/snapshot без записи»
   он отправляет точный следующий вызов, выведенный из контракта модели и живого снимка
   (`BROWSER_NO_PROGRESS`). Для явной браузерной задачи конкурирующий высокоуровневый
   `browser_gui` больше не предлагается — остаётся типизированный `web_browser`.
6. **Зависания inference устранены на уровне архитектуры.** Живое состояние задачи больше не
   дописывается в system prompt (это ломало prefix-cache llama.cpp); оно добавляется к последнему
   сообщению только на один запрос и вычищается из сохранённого транскрипта.

---

## 2. Первопричина зависаний модели и её устранение

**Причина.** `LocalTaskController.context_prompt()` (2–4k символов) дописывался в system-сообщение
**на каждом ходу**. Первые токены запроса менялись → llama.cpp терял самый длинный общий префикс →
каждый ход заново предзаполнял весь растущий транскрипт. На 20–70 вызовах это давало
`llm_timeout`/`llm_stalled`/`stream_interrupted`, а не «медленную модель».

**Что сделано:**

| Механизм | Файл | Результат |
|---|---|---|
| Стабильный system prompt | `orchestrator.py` | политика больше не содержит меняющегося состояния |
| Состояние как хвост последнего сообщения | `_state_tail` / `_state_scope` | меняется только новый суффикс, префикс кэшируется |
| Чистка транскрипта | `task.save_transcript` | эфемерное состояние не замерзает в resume |
| Телеметрия хода | `providers.py`, `provenance.py` | `prompt_tokens`, `completion_tokens`, `finish_reason`, `truncated`, `tool_calls`, `request_chars`, `estimated_prompt_tokens`, `context_window`, `elapsed_ms` |
| Типизированная диагностика | `LLM_DIAGNOSTIC` в journal | `request_too_large`, `no_first_token`, `prefill_too_large`, `mid_stream_stall`, `stream_closed_early`, `tool_schema_refused`, `adapter_parse_failed`, transport |
| Автовосстановление | `continue_task.py`, `main.queue_monitor` | WAITING_LLM повторяется с backoff; `WAITING_CONFIRMATION` без живого подтверждения разблокируется; `resume` принимает `FAILED` |

**Живое наблюдение.** В оплачиваемом окне задача дошла до **68 инструментальных вызовов** и
несколько раз прошла compaction, **без единого `llm_stalled`/`llm_timeout` inference**. Она
остановилась из-за таймаутов браузерного подтверждения, а не из-за потери потока модели. Это
подтверждает устранение исходного класса зависаний, но не отменяет оставшуюся проблему
планирования (раздел 7).

---

## 3. Состояние исполнительного контроллера

Реализован цикл **UNDERSTAND → PLAN → ACT → OBSERVE → EVALUATE → REPLAN → VERIFY → COMPLETE**:

| Этап | Где живёт | Статус |
|---|---|---|
| UNDERSTAND | `goal_contract.build` (модельный tool call), детерминированный seed | **IMPLEMENTED**, живая модель построила контракт (`source: model`, 6 deliverables) |
| PLAN | `default_plan`, `maybe_revise_plan` | **IMPLEMENTED** (план может добавлять шаги после падений тестов) |
| ACT | `ToolOrchestrator`, `ToolExecutor` | **MECHANIC_VERIFIED** |
| OBSERVE | `facts`, `BROWSER_STATE`, `journal` | **MECHANIC_VERIFIED** |
| EVALUATE | `final_review`, `goal_contract.unmet`, `browser_goal.unmet` | **MECHANIC_VERIFIED** |
| REPLAN | `completion_intervention`, `_gap_actions`, `browser_next_action` | **MECHANIC_VERIFIED** |
| VERIFY | `verify_result`, независимый verifier | **MECHANIC_VERIFIED** |
| COMPLETE | `conclude` + `_trivial` | **MECHANIC_VERIFIED** |

Ограничение: **модель всё ещё может зациклиться на неверном инструменте**. В живом прогоне она
выбрала `browser_gui` и повторяла `open/read/snapshot`. Это исправлено (конкурирующий инструмент
скрыт, добавлен точный следующий вызов), но исправление **не проверено повторным оплачиваемым
прогоном** из-за отсутствия GPU.

---

## 4. Состояние долговременной памяти

- Goal Contract, обязательства, факты, незакрытые пункты и recovery-состояние живут в
  `facts` задачи и в journal, а не только в транскрипте.
- `save_transcript` сохраняет реальные сообщения (без эфемерного состояния) и переживает
  `llm_unavailable`, перезапуск backend и compaction.
- `BROWSER_STATE` хранит живые значения элементов; `BROWSER_ACTION` — доказательства действий.
- `workset`/`STALL_INTERVENTION` возвращают модели её собственные прочитанные данные, а не
  только имена файлов.
- Проверено тестами `test_127_working_set.py`, `test_127_compaction*.py`, `test_long_autonomy.py`.
  Живая задача пережила переход `WAITING_CONFIRMATION → INTERRUPTED → resume` с тем же task_id.

---

## 5. Состояние модели и результаты сравнения

**Сравнение не выполнено. Статус: `NOT_TESTED`.** Причина — остаток бюджета и отсутствие
подходящего GPU; выдавать план за измерение нельзя.

Официальные факты (model cards, не наши измерения):

| | Текущая | Кандидат |
|---|---|---|
| ID | `orcarouter-qwen38-27b-q5km` | `Qwen/Qwen3-Coder-30B-A3B-Instruct` |
| Параметры | 27B плотная | 30.5B всего / **3.3B активных** (MoE) |
| Контекст | 32768 (продукт) | 262144 нативно |
| Tool calling | да | да, отдельный function-call format |
| Заявлено | — | Agentic Coding, **Agentic Browser-Use** |
| VRAM на 32k | ~16 GB | ~20–24 GB (Q4_K_M) |

План сравнения (4 сценария: браузер, код, диагностика, продолжение после compaction) и расчёт
стоимости лежат в `docs/model-comparison-1.2.12.md` и
`artifacts/acceptance-127/live/model-comparison-plan-1.2.12.json`. Адаптер уже конфигурируемый:
модель выбирается через `LLM_MODEL`, отдельных сборок не нужно.

---

## 6. Работоспособность Windows Computer Use

- Tauri host теперь объявляет `ui` и `screenshot` в capability negotiation; фактическая
  реализация `uia.ps1` уже существовала. Живая проверка через `/tools/devices` показала
  `["fs","process","registry","credential","system","ui","screenshot"]` у online-устройства.
- **Свободная нативная проверка:** `native_gui_check.py` открыл Notepad, нашёл документ через
  UIA, записал строку, сохранил, закрыл, переоткрыл и прочитал текст — `ok: true`
  (`artifacts/acceptance-127/live/native-gui.json`).
- **Установленный продукт:** `apps/desktop/e2e/always-ready.mjs` — **PASS**: Computer и Tor
  становятся зелёными сами, без кнопки; pairing переживает перезапуск, не дублируется; sidecar
  crash recovery возвращает оба чипа; credential изолирован.
- **Model-driven UIA-задача не выполнена** (`NOT_TESTED`): для неё нужен оплачиваемый Pod,
  которого не было в наличии.

---

## 7. Работоспособность Browser Computer Use

**Механика — `MECHANIC_VERIFIED`:**

- локальный Chromium получил тот же route/WebSocket guard, что и облачный браузер (redirects,
  subresources, iframes, private-адреса, неразрешённые методы);
- snapshot → стабильные селекторы → type/select/click/press/scroll/download/upload;
- `BROWSER_ACTION` теперь несёт `url_before`, `navigated`, `submit_event`, `document_requests`,
  `submit_requests`, `form_method`, `form_action`, `in_form`;
- `BROWSER_STATE` фиксирует живые значения полей;
- поддержана авторизованная сессия через `ALEX_BROWSER_STORAGE_STATE` (Playwright storage
  state; модель никогда не читает файл, секреты не логируются);
- свободные проверки `browser_local_free.py` (Example Domain), `browser_snapshot_free.py` и
  `browser_contract_free.py` прошли.

**Живая модель — `PARTIAL / FAILED`.** Новая SPA-форма `https://demoqa.com/text-box` (4 поля +
submit), task `3efae0dd-e682-49c4-a09f-808bff023c71`:

| Наблюдение | Значение |
|---|---|
| Goal Contract | построен моделью: 6 deliverables, 4 поля с точными значениями |
| Первое окно | 27 tool calls, `WAITING_CONFIRMATION` → `FAILED(timeout)` |
| После resume | 68 tool calls, `INTERRUPTED(timeout)` |
| `BROWSER_ACTION` фактов | **0** |
| Значения полей в снимках | пустые |
| Причина | модель зациклилась на `open/read/snapshot` + `browser_gui`; `web_browser type` было SENSITIVE и ждало подтверждения |

**Исправлено после прогона (свободные тесты зелёные, live-повтор не выполнен):**

1. `web_browser type/select/click/...` → `NORMAL_CHANGE`; явная браузерная задача в trusted-режиме
   является авторизацией; пароли/токены по-прежнему отклоняются адаптером.
2. `browser_gui` не предлагается для явной внешней браузерной задачи.
3. После двух раундов без записи контроллер присылает точный `selector`+`value` из контракта и
   живого снимка.
4. `WAITING_CONFIRMATION` без живого подтверждения разблокируется; `resume` принимает `FAILED`.

Повторный оплачиваемый прогон **`BLOCKED`**: провайдер ответил «нет совместимого GPU», Pod не
создавался, повторных циклов не было.

---

## 8. Самостоятельный поиск инструментов

Механизм остаётся прежним: `run_process`, `run_powershell`, `list_installed_software`,
`get_known_folders`, `search_files`, `search_code`, web/Tor tools, `verify_result`. Модель может
читать `--help`, находить установленные CLI и менять подход. В этой сессии новых
инструментальных возможностей не добавлялось; **отдельный сценарий tool discovery не выполнен**
(`NOT_TESTED`).

---

## 9. Автономное программирование

Ранее подтверждённый цикл (task `282748e4-21dd-4887-81c3-dedc3b41fbac`: 23 вызова, 4 модуля,
9/9 тестов) остаётся историческим доказательством. В этой сессии новый проект не
программировался: бюджет ушёл на inference/браузер. Статус: **PARTIAL** (механизм и прошлое
доказательство есть, новое доказательство в этой сессии отсутствует).

---

## 10. Аудит безопасности разрешённого проекта

Не выполнялся в этой сессии. Механизм `SecurityAssessment` (scope, advisories, findings, retest,
verdict) покрыт тестами `test_security_assessment.py` — 22 passed. Аудит 12testers.store
**`NOT_TESTED`**: авторизованная рабочая копия не предоставлена, а без неё аудит был бы
незаконным или фиктивным. Это честный блокер, а не «сделано».

---

## 11. Deep Research и Tor

- **Tor — `MODEL_PROVEN` (инфраструктура):** установленный продукт поднял управляемый Tor
  0.4.9.16, SOCKS5h `127.0.0.1:9050`, цепь проверена (`verified_chain: true`), proof TTL 900 s;
  after killing the daemon it recovered and turned green again. Это подтверждено всегда-готовым
  gate дважды.
- **Deep Research — `NOT_TESTED`** в этой сессии: оплачиваемый прогон не проводился. Механизм
  SEARCH → READ → ANALYZE → GAP → RESEARCH → VERIFY → DELIVER реализован в
  `_bounded_research_reads`, `search`, `fetch`, `research`, `verify`.

---

## 12. Комплексное поручение

**`NOT_TESTED`.** Единое сквозное поручение (проект + документация + код + запуск + браузер/GUI +
отчёт + контролируемое прерывание) не проводилось. Причина: сначала нужно было устранить
ложное завершение и браузерный цикл; после исправлений GPU не был доступен. Это следующий
шаг, а не заявленный результат.

---

## 13. Восстановление после прерывания

| Проверка | Результат |
|---|---|
| `WAITING_CONFIRMATION` без живого run | разблокируется `sweep_stalled` (новое) |
| `resume` из `FAILED` | работает (новое) |
| `resume` из `INTERRUPTED` | работает |
| Тот же task_id | да: `3efae0dd-…` прошёл `WAITING_CONFIRMATION → INTERRUPTED → resume` |
| Повторное применение изменений | не наблюдалось; транскрипт очищается от эфемерного состояния |
| Inference stall | в живом окне не возникал после исправления prefix-cache |

Ограничение: живая задача после resume **не завершилась** из-за браузерного цикла; это
зафиксировано, а не замаскировано.

---

## 14. Реальные расходы

| | |
|---|---|
| Баланс до live-окна | $4.7004764066 |
| Баланс после | **$2.8862604484** на 16:12 UTC (после live-окна было $2.8987604484; разница — хранение) |
| Израсходовано | **$1.8142** (GPU + хранение) |
| GPU | NVIDIA A100-SXM4-80GB, $2.19/ч, US-MO-1 |
| Pod'ов в конце | **0** |
| Пополнений | нет |
| Второй live-запуск | `BLOCKED` провайдером (нет GPU), $0 |

Окно было ограничено lease и завершено вручную; Pod подтверждённо terminated.

---

## 15. Результат очистки собственных VM-артефактов

Историческая VM `Canalla-127-Acceptance` действительно существовала. Удалено 15 целей общим
размером **26 334 820 306 байт**; на `D:` освобождено **26 336 382 976 байт (24.53 ГиБ)**,
ошибок 0. Оставлены осознанно host-side бэкапы `D:\canalla-vm\{clean-install,host-accept,prod-snapshot}`
(1 046 480 293 байт), не являющиеся дисками. Запрет закреплён в `AGENTS.md` и
`docs/AI-HANDOFF.md`. В этой сессии VM-инструменты не запускались; остаточная запись в глобальном
конфиге VirtualBox не удалялась, потому что для этого нужен запрещённый `VBoxManage`.

Доказательство: `artifacts/acceptance-127/live/vm-cleanup-20261212.json`.

---

## 16. Состояние установленной сборки

| | |
|---|---|
| Версия | **1.2.12** (`ProductVersion`/`FileVersion`) |
| Установщик | `Canalla LLM_1.2.12_x64-setup.exe`, 95 712 204 байт |
| SHA256 установщика | `f3e39e0934b51c620e726fa8270ba3e7340dd200abdf5041cbb5f95cf87958c9` |
| Подпись | minisign, key id **`9B328EFF111D1FB2`**, Ed25519/BLAKE2b-512 |
| SHA256 подписи | `d02999bb390409649aaa7ba6cc207dcc2192176313f1fad5d3ba450c4a85d051` |
| Sidecar | `alex-backend.exe`, 24 339 921 байт, SHA256 `e5d574fb6f4f57f4f33c5f3a5fa97b769b313558b8a1172ccf4f6afcdfd4ed08` |
| Release gate | **8/8 PASS**, 0 FAIL, 0 BLOCKED |
| Установка | выполнена через NSIS `/S`, установленный sidecar побайтово совпадает с собранным |
| Always-ready gate | **PASS** на финальной сборке (запуск, Computer, Tor, перезапуск, sidecar crash, credential cleanup) |
| Изоляция данных | gate использует собственные `ALEX_LLM_DATA_DIR`, `ALEX_DEVICE_DIR`, `ALEX_DEVICE_CREDENTIAL_TARGET` |

Сборка сделана из содержимого коммита `f34d2b0`; `test_sidecar_stamp.py` — **11 passed** после
финальной пересборки.

---

## 17. Состояние публикации

**Не опубликовано.** Установщик собран, подписан production-ключом и установлен локально.
Публикация релиза требует отдельной авторизации владельца; кроме того, живая проверка
исправленного браузерного пути не завершена (нет GPU). Публиковать продукт, ключевой сценарий
которого не подтверждён живой моделью, нельзя. Тег `v1.2.11` остаётся последним опубликованным;
`v1.2.12` не перезаписывает существующие артефакты.

---

## 18. Объективные оставшиеся ограничения

| Возможность | Статус | Причина |
|---|---|---|
| Goal Contract | **PARTIAL** | механизм и модельный контракт подтверждены; завершение по контракту live не доказано |
| Проверка завершения | **MECHANIC_VERIFIED** | тесты; живой прогон не дошёл до COMPLETED |
| Устранение inference-зависаний | **MODEL_PROVEN (наблюдение)** | 68 вызовов без LLM-stall; отдельный повтор не проводился |
| Browser mechanics | **MECHANIC_VERIFIED** | свободные проверки |
| Browser model task | **PARTIAL / FAILED** | живая SPA-форма не завершена; исправления не перепроверены |
| Windows UIA mechanics | **MECHANIC_VERIFIED** | Notepad free check |
| Windows model task | **NOT_TESTED** | нужен GPU |
| Always-ready Computer/Tor | **PASS** | установленный продукт, дважды |
| Model comparison | **NOT_TESTED** | бюджет + отсутствие GPU |
| Autonomous programming | **PARTIAL** | прошлое доказательство, новое не проводилось |
| Security audit | **NOT_TESTED** | нет авторизованной копии |
| Deep research | **NOT_TESTED** | оплачиваемый прогон не проводился |
| Complex assignment | **NOT_TESTED** | после исправлений GPU недоступен |
| Publication | **BLOCKED** | нет авторизации + незавершённая live-проверка |

---

## 19. Воспроизведение

```powershell
# Полный набор тестов backend
apps/backend/.venv/Scripts/python.exe -m pytest -q

# Сборка и подпись установщика
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build-desktop.ps1

# Установка (per-user) и always-ready gate
node apps/desktop/e2e/always-ready.mjs

# Свободная нативная UIA-проверка
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/native_gui_check.py

# Баланс и Pod'ы (ключ читается из Credential Manager, не печатается)
apps/backend/.venv/Scripts/python.exe artifacts/private/read_balance.py
```

---

## 20. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `apps/backend/app/tools/local/goal_contract.py` | модельный контракт и его проверка |
| `apps/backend/tests/test_goal_contract.py` | 8+ тестов контракта |
| `apps/backend/tests/test_127_browser_goal.py` | submit-доказательства, live-значения, точный следующий вызов |
| `apps/backend/tests/test_providers.py` | телеметрия планировщика |
| `artifacts/acceptance-127/live/browser-demoqa-1.2.12.json` | живой SPA-прогон и его честный провал |
| `artifacts/acceptance-127/live/browser-demoqa-resume*.json` | сырые SSE-потоки resume |
| `artifacts/acceptance-127/live/native-gui.json` | UIA Notepad flow |
| `artifacts/acceptance-127/live/vm-cleanup-20261212.json` | удаление VM-артефактов |
| `artifacts/finance-state.json` | баланс $2.8862604484 |
| `docs/model-comparison-1.2.12.md` | официальные model cards и план сравнения |
| `docs/engineering-state.md` | компактная точка продолжения |

---

## 21. Честный итог

Canalla LLM 1.2.12 стала заметно строже к себе: она строит проверяемый контракт, требует
доказательств действий, не закрывает задачу по тексту модели, переживает compaction и
прерывания, а её установленная сборка сама поднимает Computer и Tor. Это реальный прогресс
архитектуры.

При этом **универсальная автономность ещё не доказана**: живая модель не завершила новую
браузерную SPA-форму, а исправления, устраняющие причину (конкурирующий `browser_gui`,
подтверждения на `type`, отсутствие точного следующего вызова), проверены только бесплатными
тестами. Следующий оплачиваемый прогон должен быть один, короткий и направленный именно на
этот сценарий — после появления совместимого GPU и с прежним лимитом $2.19/ч.
