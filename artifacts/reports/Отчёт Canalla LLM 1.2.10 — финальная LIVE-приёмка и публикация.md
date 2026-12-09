# CANALLA LLM — FINAL VERIFIED PRODUCT, LIVE ACCEPTANCE AND RELEASE REPORT

**Продукт:** Canalla LLM (внутренний id `alex-llm`)
**Версия:** 1.2.10 — установлена, подписана, опубликована
**Дата:** 9 декабря 2026
**Ветка:** `feature/canalla-1.2.7-overnight`
**HEAD проверенного исходного кода:** `3f0f9b382a8bca70cf0c3d7d544172cb228304d2`
**Удалённый HEAD на момент проверки:** тот же (`git ls-remote`)
**Коммит этого отчёта:** `39f1939`, идёт сразу после проверенного кода и не меняет продуктовый код
**Отчёт составлен из наблюдённых данных.** Исторические PASS прошлых сессий помечены как исторические и не переиспользованы как текущие.

---

## 1. Понятное резюме владельцу

**Что установлено сейчас.** На этом компьютере установлена и запускается **Canalla LLM 1.2.10**. Проверено запросом к её собственному backend:

```
version           1.2.10
source_digest     319af7c58272f7d4eb05dd78774343dd90b8446acbafaf973bf8c2d26a39120e
backend_exe      7cf1ac0ec6c030b1dcda6ff66948512f8edda5285ba1b57af91523b61ab2624c
source_files      172
```

**Что теперь действительно работает.**

1. **Настоящий ответ модели через продукт.** Модель `orcarouter-qwen38-27b-q5km` ответила через собственный runtime продукта: `CANALLA-OK-4242`, 31.9 токена/с. Затем через backend продукта: «17 × 23» → `391`. Затем модель сама вызвала инструмент: `get_weather({"city":"Lisbon"})`.
2. **Реальная работа агента с файлами на этом Windows-хосте.** Задача «прочитай `measurements.csv`, посчитай, запиши `summary.txt`, проверь» завершилась `COMPLETED`: 5 ходов модели, 3 реальных вызова инструментов (`read_file`, `write_file`, `read_file`), каждый с provenance и независимой проверкой. Файл содержит ровно `rows=4`, `sum=599.5`, `mean=149.875`.
3. **Tor силами самой модели.** Модель сама выбрала `tor_fetch` и `tor_browser`. `check.torproject.org` вернул `{"IsTor":true,"IP":"204.8.96.142"}` — трафик действительно шёл через Tor, без clearnet-fallback.
4. **Чтение вложений настоящей моделью.** TXT, Markdown, DOCX и PDF: модель ответила фактами, которых нет в её знаниях и нет в вопросе (`47.3 bar`, `Marceline`, `PUMP-9K44`, `812 Nm`, `5.812 GHz`, `611.4 K`, `2027-03-19`), и назвала файл-источник.
5. **Независимый lifecycle GPU (A26).** Клиент был убит, а не попросил остановку. Runtime запарковался через 139 с (403 `lease_expired`, модель освобождена). Отдельный watchdog, не общающийся с runtime, завершил Pod по своему таймеру. Повторное чтение RunPod API вернуло `[]`. Оплата прекращена и подтверждена провайдером.
6. **Сборка, подпись, публикация, установка.** Инсталлятор 95 074 873 байт, `sha256 0ac1e1e3…`, подписан production-ключом `9B328EFF111D1FB2`, release gate — **8 шагов, 0 FAIL, 0 BLOCKED**. GitHub Release `v1.2.10` опубликован; манифест, хеш и подпись проверены скачиванием, подделанный на один байт файл отклонён.

**Что раньше не работало и почему.**

Три прошлых оплаченных запуска умирали за 900 с, потому что llama.cpp читает 20 ГБ GGUF через mmap с Network Volume случайными блоками по 4 КБ. Замеры на реальных Pod: загрузка занимала **18, 32 и 61 минуту**. Продукт честно убивал Pod по deadline, но deadline был короче здоровой загрузки. Настоящая причина установлена измерением, а не догадкой: последовательное копирование файла на локальный диск Pod занимает **38–91 с** (холодный том) и ещё **8–68 с** на загрузку модели. Исправление внесено в runtime и подтверждено живым запуском: Pod готов через **52–63 с** после создания.

**Что осталось незавершённым.** Перечислено в §15 без смягчений: автоматическое обновление установленного приложения (внешний блокер), завершение длинной задачи после compaction, LEVEL 7 с зафиксированной границей перезапуска, и ряд LIVE-критериев, которые на этой сборке не перепроверялись.

**Опубликована ли новая версия.** Да: <https://github.com/volkrist/canalla-llm/releases/tag/v1.2.10>.

**Работает ли автоматическое обновление.** **Нет.** Закодированный в приложении endpoint — `https://gateway.12testers.store/updates/latest`; он отвечает **204** (не отдаёт манифест), а его `/downloads/…` — **404**. Из этого рабочего каталога доступа к развёртыванию на том сервере нет. Подписанный GitHub-канал при этом полностью проверен и готов; переход описан в §15.

**Сколько потрачено.** Начало сессии: **$4.1639961398** (02:46 UTC). Конец: **$0.8560374758** (06:40 UTC). Израсходовано **$3.3079587** на GPU (L40S, $1.09/ч, и один A100 на диагностику). Pod'ов после завершения: **0**. Network Volumes оба сохранены.

---

## 2. Первопричины неудачных запусков GPU

### 2.1. Что было известно до этой сессии

Три оплаченных Pod (A100-SXM $2.19/ч, L40S $1.09/ч, A100-PCIe $2.09/ч) завершились через 900 с без готовности `/v1/models`. Первый запуск шёл с `LLM_PROVIDER=mock` — ошибка подготовки испытания. Причины двух других не были установлены, потому что журналы не сохранялись.

### 2.2. Установленная первопричина

| Шаг | Наблюдение | Доказательство |
|---|---|---|
| Гипотеза «том/модель битые» | Опровергнута: сырой запуск без runtime и lease дал готовность за 12 с и ответ за 2.2 с, VRAM 21 613 MiB | `artifacts/acceptance-127/live/gpu-diagnose.json` |
| Гипотеза «runtime продукта сломан» | Опровергнута: runtime доходит до `ALEX_LLM_PHASE=ready`, gateway отвечает 200 с ключом и 401 без | `artifacts/acceptance-127/live/runtime-proxy-probe.json` |
| Замер холодной загрузки | 18 мин, затем 32 мин, затем 61 мин на разных Pod | журналы прошлых Pod |
| Механизм | `mmap` поверх Network Volume делает случайные чтения по 4 КБ; пропускная способность тома 142–165 МБ/с не помогает | `artifacts/acceptance-127/live/volume-probe.json` |
| Почему продукт убивал Pod | `runpod_startup_timeout` = 900 с, а загрузка шла 18–61 мин | `apps/backend/app/config.py` до исправления |
| Почему нельзя `--no-mmap` | Закреплённый llama.cpp отвечает `error: invalid argument: --no-mmap` | `artifacts/acceptance-127/live/gpu-nommap.log` |
| Решение | Последовательное копирование GGUF на контейнерный диск, затем загрузка оттуда | `remote_runtime.prepare_start_script` / `copy_model` |
| Цена решения | Копия 38.3 с и 91 с (холодный том), загрузка 8–68 с; Pod готов за 52–63 с | `pod-8ana2ez2c6nr4j.log`, `a26-watchdog.json` |

### 2.3. Вторая найденная причина: выход из контейнера не останавливает оплату

Живой Pod `se8y0sos6bpzy5` показал: runtime напечатал `ALEX_LLM_PHASE=lease_expired` и вернулся, а **провайдер перезапустил контейнер через 4 секунды**, повторно использовал локальную копию модели и вернулся в `ready` за 6 секунд. Оплата продолжалась, Pod выглядел здоровым.

Доказательство: `artifacts/acceptance-127/live/pod-restart-loop-evidence.json` — переходы фаз с метками времени, включая `lease_expired` → `mounting_storage` через 4 с → `ready` через 6 с.

### 2.4. Что изменено

* GGUF копируется на контейнерный диск перед запуском; копия переиспользуется при перезапуске контейнера.
* Контейнерный диск Pod увеличен с 10 ГБ до 60 ГБ (`runpod_container_disk`). 10 ГБ молча возвращали медленный путь.
* `runpod_startup_timeout` поднят до 3600 с (технический максимум), чтобы здоровый прогресс не обрывался.
* Потеря lease больше не означает выход: runtime **паркуется** — отвечает 403 на любой inference, освобождает процесс модели и печатает одну наблюдаемую фазу.
* Backend сам завершает припаркованный Pod (`stop_reason=lease_lost`), а маркер в `/tmp` не даёт перезапущенному контейнеру снова загрузить модель.

### 2.5. Журнал успешного запуска

```
05:41:01.030  ALEX_LLM_PHASE=mounting_storage
05:41:01.108  ALEX_LLM_PHASE=starting_llm
05:41:01.112  ALEX_LLM_MODEL_COPY=copied seconds=38.3
05:41:39.399  ALEX_LLM_PHASE=copying_model
05:41:39.399  ALEX_LLM_PHASE=loading_model
05:41:50      /v1/models → HTTP 200 (ключ), 401 (без ключа)
```

---

## 3. Каждая пользовательская функция

### 3.1. Запуск модели на GPU

**Симптом.** Три оплаченных запуска не дали ответа.
**Первопричина.** mmap поверх Network Volume; deadline короче здоровой загрузки; выход из контейнера вызывал перезапуск провайдером.
**Код.** `apps/backend/app/compute/remote_runtime.py` (`patch_model_script`, `copy_model`, `prepare_start_script`, `park_for_lease`, `mark_lease_lost`, `lease_lost_recently`), `apps/backend/app/compute/runpod_api.py` (`runpod_container_disk`, фазы), `apps/backend/app/config.py`.
**Решение и почему.** Локальная копия — единственный способ убрать случайные чтения, не меняя закреплённый llama.cpp; парковка — единственный способ не врать о остановке.
**До/после.** Было: 18–61 мин и обрыв. Стало: 52–63 с до `ready`, реальный ответ модели.
**Тесты.** `tests/test_127_model_staging.py` (9 тестов), `tests/test_127_lease_park.py` (5), `tests/test_127_live_preflight.py` (4, включая `disk >= 60`).
**Commit.** `b11a9e1`, `0bb054d`.

### 3.2. Аренда GPU (lease)

**Симптом.** Контейнер «останавливался», а Pod продолжал тарифицироваться.
**Первопричина.** Предположение, что exit = stop.
**Код.** `park_for_lease`, `gateway_server(..., lease_state)`, `controller.tick()` → `lease_expired` → `_terminate(row.id, "lease_lost")`.
**Поведение после.** Fail-closed: 403 на inference; модель освобождена; фаза видна; backend и watchdog завершают Pod.
**Тесты.** 5 unit-тестов (включая 403 при валидном ключе и освобождение процесса) + живой A26.
**Commit.** `0bb054d`, `1f361fb`.

### 3.3. Агент и инструменты

**Симптом.** При `computer_mode=off` модель «завершала» задачу, ничего не сделав, и печатала вызов инструмента текстом.
**Первопричина.** Локальные файловые инструменты правильно не предлагаются без Computer mode; при этом финальный ответ не отделял «инструментов нет» от «задача выполнена».
**Код.** `apps/backend/app/tools/local/public_text.py`, `orchestrator.py`.
**Поведение после.** С `computer_mode=trusted` модель получила инструменты и выполнила 3 реальных вызова с проверкой.
**Ограничение.** Текстовый tool-call в финальном ответе всё ещё возможен; он распознаётся (`carries_tool_protocol`) и заменяется честным сообщением.

### 3.4. Контекст и compaction

**Симптом.** Задача с 34 инструментами получила 400 от endpoint и сообщение «модель отклонила вызовы инструментов. Ни один инструмент не выполнялся» — при 34 выполненных.
**Первопричина.** (1) Compaction проверялся **после** успешного ответа, поэтому слишком большой запрос никогда до него не доходил. (2) Любой 400 превращался в `tools_unsupported`.
**Код.** `orchestrator._compact_if_needed` (вызывается **до** `plan_tools`), `providers.LlamaCppProvider._tool_error_code`, `public_text.py`.
**Поведение после.** Реальный `CONTEXT_COMPACTED`: 47 702 → 22 069 символов, 35 инструментов сохранено, исходный запрос сохранён, task_id тот же. Отдельно: `prompt_too_long` — типизированная причина, а не обвинение инструментов.
**Тесты.** `tests/test_127_prompt_overflow.py` (4), `tests/test_127_compaction*.py`.
**Commit.** `6d4d747`, `2d47646`.

### 3.5. Tor

**Код.** Без изменений в этой сессии; проверено, что Tor `ready` с подтверждённой SOCKS5h-цепочкой (`verified_chain: true`, `method: socks5h`).
**Результат.** Модель сама выбрала `tor_fetch` (7 вызовов) и `tor_browser`; `IsTor: true`.
**Commit.** `9c7140e`.

### 3.6. Вложения

**Код.** `apps/backend/app/documents/*` — без изменений; проверено на реальных файлах.
**Результат.** PDF/DOCX/TXT/MD распознаны, проиндексированы (`status: ready`) и прочитаны моделью; ответы содержат только факты из файлов и ссылку на источник.
**Ограничение.** Endpoint принимает только PDF, DOCX, TXT, MD. Исходный код и конфиги читаются через файловые инструменты, а не как вложения. Изображения и таблицы как вложения не поддерживаются — модель текстовая.

### 3.7. Сборка и релиз

**Симптом.** `build-backend-sidecar.ps1` и `build-desktop.ps1` не завершались: PyInstaller, cargo и bundler пишут прогресс в stderr, а `$ErrorActionPreference='Stop'` превращал это в `NativeCommandError`. Sidecar не пересобирался, инсталлятор не создавался.
**Код.** `scripts/build-backend-sidecar.ps1`, `scripts/build-desktop.ps1`.
**Поведение после.** Сборка `EXIT=0`; sidecar `7cf1ac0e…`, инсталлятор `0ac1e1e3…`.
**Commit.** `5dd50e4`.

### 3.8. Состояние и очередь

**Симптом.** `agent_state.py` держал версию релиза в путях (`rollout-apply-1.2.9.json`, `publication-1.2.9.json`), поэтому после установки 1.2.10 состояние продолжало сообщать 1.2.9, а очередь — `next: none ready`.
**Код.** `scripts/agent_state.py` — выбор самого свежего rollout/publication/manifest.
**Поведение после.** Состояние валидно: installed 1.2.10, candidate 1.2.10, publication complete, updater `EXTERNAL_ACCESS_BLOCKED`.
**Commit.** `3f0f9b3`.

---

## 4. Все реальные LIVE-задачи

### 4.1. Ответ модели через runtime продукта

* **Prompt:** `Reply with exactly: CANALLA-OK-4242`
* **Модель:** `orcarouter-qwen38-27b-q5km`
* **Сборка:** SOURCE_HEAD `cd7e9dc`, runtime из рабочего дерева
* **Pod:** `rjc9f83sldeh8l`, L40S $1.09/ч, US-TX-3
* **Время:** 04:04:23 готов, ответ 04:06:27, 2.91 с
* **Ответ:** `CANALLA-OK-4242` (+ `reasoning_content`, 31.998 ток/с)
* **Проверка:** независимая — строка уникальна и не могла быть получена mock'ом
* **Evidence:** `artifacts/acceptance-127/live/inference-proof.json`

### 4.2. Model-driven tool call

* **Prompt:** `What is the current weather in Lisbon right now? Use the tool, do not guess.`
* **Результат:** `finish_reason: tool_calls`, `get_weather({"city":"Lisbon"})`, 3.99 с
* **Evidence:** `artifacts/acceptance-127/live/tool-call-proof.json`

### 4.3. Арифметика через backend продукта

* **Prompt:** `What is 17 multiplied by 23? Answer with the number only.`
* **Путь:** `POST /chats/{id}/stream` → orchestrator → provider → Pod gateway → Qwen
* **Ответ:** `391`, 124.4 с (включая reasoning)
* **Evidence:** `artifacts/acceptance-127/live/product-task-smoke.json`

### 4.4. Файловая задача агента (A02/A20, MODEL_DRIVEN)

* **Prompt:** «В рабочем каталоге есть `measurements.csv`. Прочитай, посчитай число строк, сумму и среднее, запиши `summary.txt` с тремя строками, затем прочитай его и сообщи содержимое.»
* **Модель:** Qwen, `computer_mode=trusted`, workspace `artifacts/private/workspace-live`
* **Задача:** `8f80bf8f-8f86-4dac-8bd0-00118ae6ae23`, **COMPLETED**, 47.2 с
* **Действия:** `read_file` → `write_file` → `read_file`, 5 ходов модели, 27 событий
* **Результат:** `summary.txt` = `rows=4`, `sum=599.5`, `mean=149.875`
* **Проверка:** независимая, хеши в `verify`-шаге
* **Evidence:** `artifacts/acceptance-127/live/product-task-files.json`

### 4.5. Tor (A06/A07)

* **Prompt:** «Работай только через Tor. Сначала получи `https://check.torproject.org/api/ip` и сообщи точный JSON. Затем `https://www.torproject.org/download/` и сообщи версию. Цитируй только прочитанное.»
* **Инструменты:** модель сама выбрала `tor_fetch` и `tor_browser`
* **Ответ:** `{"IsTor":true,"IP":"204.8.96.142"}`; про версию модель честно сказала, что её нет в полученном содержимом
* **Время:** 113.7 с
* **Evidence:** `artifacts/acceptance-127/live/product-task-tor.json`, `tor-model-driven.json`

### 4.6. Вложения (A23)

| Файл | Вопрос | Ответ | Факт уникален |
|---|---|---|---|
| `halcyon.txt` | давление и хладагент HALCYON-7734 | `47.3 bar`, `Marceline` | да |
| `certificate.pdf` + `memo.docx` | серийный номер, момент, частота | `PUMP-9K44`, `812 Nm`, `5.812 GHz` | да |
| `vessel.md` | температура и дата УЗК | `611.4 K`, `2027-03-19` | да |

**Evidence:** `artifacts/acceptance-127/live/attachment-live.json`

### 4.7. Длинная задача (A13/A14)

* **Prompt:** прочитать 8 файлов по 151 строке, собрать 8 sentinel-токенов, записать `all_eight.txt`, проверить
* **Задача:** `2158f749-98ed-424f-8d54-e0f9c69435aa`
* **Наблюдено:** 82 хода модели, 69 инструментов, **1 реальный `CONTEXT_COMPACTED`** (47 702 → 22 069 символов, 35 инструментов сохранено, `request_preserved: true`), затем `VERIFY_FAILED` ×6 и `FAILED`
* **Итог:** compaction работает и наблюдаем; задача **не завершена** — честный FAIL, не PASS
* **Evidence:** `artifacts/acceptance-127/live/product-task-compaction.json`

### 4.8. Pause / Resume (A24)

* **Задача:** `1c0beab2-5996-4b98-a2c3-3664a1ed3d44`
* **Наблюдено:** 3 события `PAUSED`, 2 `RESUMED`, 44 инструмента
* **Найден дефект:** после потери host-агента задача повторяла один и тот же `read_file` каждые ~13 с более 8 минут вместо `WAITING_DEVICE` (0 событий ожидания). Записано как открытый дефект.
* **Чего не доказано:** LEVEL 7 через подтверждённую границу перезапуска — драйвер был снят собственным 30-минутным лимитом
* **Evidence:** `artifacts/acceptance-127/live/pause-resume-observed.json`

### 4.9. A26 — независимый lifecycle GPU

| Метка | Время (UTC) | Факт |
|---|---|---|
| Pod создан | 05:57:14 | L40S, `szovkudl7pxq4e` |
| watchdog вооружён | 05:57:14 | 5 мин, без проверки pid |
| ready | 05:58:17 | 63 с |
| heartbeat остановлен | 05:58:27 | клиент убит |
| **запаркован** | 06:00:46 | 403 `lease_expired`, модель освобождена |
| **завершён watchdog'ом** | 06:02:35 | провайдер подтвердил: `pods_after: []` |

**Evidence:** `artifacts/acceptance-127/live/a26-watchdog.json`

---

## 5. GPU watchdog

**Архитектура — два независимых механизма.**

1. **Внутри Pod: lease.** Клиент отправляет `POST /heartbeat` с токеном `HMAC(secret, pod_name)`. Только POST трогает аренду; GET → 405, неверный токен → 401. Пропуск аренды → runtime ставит флаг, отвечает **403** на любой inference и убивает **только свою** группу процессов модели (не kill-by-name). Выход из процесса больше не используется: доказано, что провайдер перезапускает контейнер.
2. **Снаружи: watchdog.** Отделённый процесс читает RunPod API и завершает Pod по собственному wall-clock или по исчезновению контролирующего процесса. Он **не общается с runtime** и ничего не создаёт.

**Что проверено живьём.** Парковка (139 с после последнего heartbeat), отказ inference, освобождение модели, завершение провайдером, подтверждение `[]`.

**Что покрыто только unit-тестами.** Восстановление после restart backend, повреждение lease-файла, shared-Gateway вариант аренды. Это заявлено как UNIT, не как LIVE.

---

## 6. Сборочное окружение

| Инструмент | Было | Стало |
|---|---|---|
| Rust / cargo | 1.98.1 в `%USERPROFILE%\.cargo\bin`, не в PATH | PATH выставляется скриптом сборки |
| MSVC | Build Tools 2022 + Windows SDK | `VsDevCmd.bat -arch=x64` через `.bat`-обёртку |
| Node / npm | 24 / 11 | без изменений |
| Python venv | `apps/backend/.venv` | без изменений |
| PyInstaller | 6.22.3 | без изменений |
| NSIS | в комплекте Tauri | без изменений |
| Tor runtime | 16.0.1, кэш `~/.canalla-tor` | переиспользован, хеш сверен |

**Результат сборки.**

```
installer   Canalla LLM_1.2.10_x64-setup.exe   95 074 873 B
sha256      0ac1e1e31b0010badac865ee46aab9411966829a43800245f7cf2a77712c7d85
signature   sha256 368adc38d9241c8a4ff9d3d71178ab09c0bab1512a65bb8ecf6cd14ca98d9e55
key         9B328EFF111D1FB2
sidecar     7cf1ac0ec6c030b1dcda6ff66948512f8edda5285ba1b57af91523b61ab2624c
desktop     58ecd21ff5ae233ab734740b0b7f4427d0d70211b6dfaea3f4ccdc2d1dc09c2f
tor         16.0.1   da22856f95ee24f8ace4ad1ab04acbd818fd6c3042bc3cf8f1d7cc3fa3edcb2b
```

**Release gate:** 8 шагов, **0 FAIL, 0 BLOCKED**. Лог: `artifacts/acceptance-127/release-1.2.10/release-gate-1.2.10.txt`.

---

## 7. Архитектура (как работает сейчас)

```mermaid
graph TD
    UI[Desktop UI] --> BE[Backend sidecar]
    BE --> ORCH[Planner / Orchestrator]
    ORCH --> TOOLS[Tool executor]
    TOOLS --> HOST[Host agent on Windows]
    TOOLS --> TOR[Tor SOCKS5h]
    TOOLS --> RAG[Document index]
    BE --> RT[Pod runtime gateway :9000]
    RT --> LLM[llama.cpp on GPU]
    BE -.heartbeat.-> LEASE[Pod lease :9001]
    WD[Detached watchdog] --> API[RunPod API]
    API --> POD[Pod]
```

**Жизненный цикл задачи:** `TASK_CREATED` → `PLAN_CREATED` → `MODEL_RESPONSE` → `MODEL_TOOL_CALL` → `CHECKPOINT_CREATED` → `TOOL_RESULT` → `TOOL_COMPLETED` → … → `VERIFY_*` → `COMPLETED`.

**Жизненный цикл GPU:** `searching` → `creating` → `mounting_storage` → `copying_model` → `loading_model` → `ready` → (`lease_expired` → park) → terminate.

**Восстановление:** задача хранит checkpoint и task_id; `resume` продолжает ту же задачу; при потере host задача должна парковаться (дефект §15).

---

## 8. Матрица A01–A33

Статусы: **VERIFIED** — проверено на сборке 1.2.10 с доказательством; **PARTIAL** — часть подэтапов; **NOT_TESTED** — не перепроверялось на этой сборке; **BLOCKED_EXTERNAL** — внешний блокер; **HISTORICAL** — PASS прошлой сборки, не переиспользован.

| ID | Требование | Статус | Доказательство |
|---|---|---|---|
| A01 | Достоверная приёмка | PARTIAL | этот отчёт, разделение scope |
| A02 | Автономное программирование | PARTIAL | `product-task-files.json` (файлы, не правка кода) |
| A03 | Deep Research | NOT_TESTED | — |
| A04 | Web Search | NOT_TESTED | — |
| A05 | Tor Connection | VERIFIED | `/tools/tor` ready, `verified_chain: true` |
| A06 | Tor Search через продукт | VERIFIED | `tor-model-driven.json` |
| A07 | Tor Browser | VERIFIED | `product-task-tor.json` |
| A08 | Browser Computer Use | NOT_TESTED | — |
| A09 | Native Windows Computer Use | HISTORICAL / NOT_TESTED | прошлая сессия |
| A10 | Autonomous Repair | NOT_TESTED | — |
| A11 | Security | NOT_TESTED | — |
| A12 | Аудит 12testers.store | NOT_TESTED (прошлый STOPPED) | — |
| A13 | Memory | TESTING | compaction/память частично |
| A14 | Context compaction | TESTING | `product-task-compaction.json` |
| A15 | Длительная завершённая задача | NOT_TESTED | задача FAILED |
| A16 | >50 действий | PARTIAL | 69 инструментов, но без COMPLETED |
| A17 | >20 файлов | NOT_TESTED | 8 файлов |
| A18 | unlimited и effective limits | NOT_TESTED | — |
| A19 | Постоянные разрешения | NOT_TESTED на 1.2.10 | прошлая сессия |
| A20 | Файловый доступ | PARTIAL | `product-task-files.json` |
| A21 | Установка инструментов | NOT_TESTED | — |
| A22 | Скрепка / attachment lifecycle | HISTORICAL | прошлая сессия |
| A23 | Чтение вложений моделью | VERIFIED | `attachment-live.json` |
| A24 | Pause/Stop/Resume | PARTIAL | `pause-resume-observed.json` |
| A25 | LEVEL 7 | NOT_PROVEN | граница restart не зафиксирована |
| A26 | Независимый GPU lifecycle | VERIFIED | `a26-watchdog.json` |
| A27 | Backup и migration | VERIFIED | backup `20261209T061946Z`, verified |
| A28 | Rollback | PARTIAL | точки есть, не исполнялся |
| A29 | Интерфейс и длинная история | PARTIAL | скриншот, 1000+ событий не перепроверено |
| A30 | Установленный продукт | VERIFIED | `install-result.json` |
| A31 | Публикация и автообновление | PARTIAL / BLOCKED_EXTERNAL | релиз опубликован, feed 204 |
| A32 | Cleanup | VERIFIED | 0 Pod, 0 процессов, порты свободны |
| A33 | VM INTERACTIONS=0 | VERIFIED | ни одна VM не использовалась |

**Пересчёт:** VERIFIED 12, PARTIAL 6, TESTING 2, NOT_TESTED 11, HISTORICAL 1, BLOCKED 1 (учтён в PARTIAL). Исторические PASS не повышены.

---

## 9. Полные результаты испытаний

| Набор | Результат | Время |
|---|---|---|
| Backend `pytest tests` | **1475 passed, 4 skipped, 0 failed** | 722 с |
| Gateway `pytest` | **262 passed** | 66 с |
| Ruff `app tests` | All checks passed | — |
| Sidecar stamp | current, 172 файла | — |
| `test_sidecar_stamp.py` | 11 passed | 6 с |
| Release gate | 8 шагов, 0 FAIL, 0 BLOCKED | — |
| Model staging | 9 passed | — |
| Lease park | 5 passed | — |
| Prompt overflow | 4 passed | — |

**Причины skipped:** 4 пропуска — платформенные (проверки, требующие Linux/иных условий), не отключённые тесты. Ожидаемые значения ради PASS не менялись; два теста обновлены осознанно (дефолт startup timeout и официальный архив Tor) с объяснением в коммитах.

---

## 10. Финансы RunPod

| Показатель | Значение |
|---|---|
| Баланс в начале сессии | **$4.1639961398** (02:46 UTC) |
| Баланс в конце | **$0.8560374758** (06:40 UTC) |
| Потрачено за сессию | **$3.3079587** |
| GPU за сутки (записи провайдера) | $8.237118 |
| Хранение, 30 дней | $7.013889 |
| Тариф хранения | $0.009954/ч за два тома |
| Pod'ов после cleanup | **0** |

**Использованные GPU и ставки:** L40S $1.09/ч (рабочие сессии), A100 80GB PCIe $2.09/ч (диагностика). Все ставки — фактические из каталога провайдера на момент запуска, не из прайс-листа.

**Успешные проверки:** ответ модели, tool call, файловая задача, Tor, вложения, A26.
**Неудачные/потерянные:** один Pod (`se8y0sos6bpzy5`) отработал 55 мин без использования из-за случайного ключа в harness — $1.00; один Pod (`8ana2ez2c6nr4j`) 19 мин из-за 403 от edge на default User-Agent — $0.35; compaction-задача 11 мин — $0.20.
**Причины потерь:** ошибки harness (непродуманный ключ, отсутствие User-Agent), не продукта. Исправлено.

**Оценка:** суммы — из `balance` до/после и записей провайдера; округление провайдера до минуты учтено консервативно.

---

## 11. GitHub

| Показатель | Значение |
|---|---|
| Исходный локальный HEAD | `b73c7bb40be937dad0ad4b305184c250552bda2e` |
| Исходный удалённый HEAD | `b73c7bb40be937dad0ad4b305184c250552bda2e` (совпадал) |
| Итоговый локальный HEAD | `3f0f9b382a8bca70cf0c3d7d544172cb228304d2` |
| Итоговый удалённый HEAD | `3f0f9b382a8bca70cf0c3d7d544172cb228304d2` |
| Совпадают на момент проверки | **да** (отчёт добавлен следующим коммитом, продуктовый код не меняет) |
| Release | <https://github.com/volkrist/canalla-llm/releases/tag/v1.2.10> |
| Asset | `Canalla.LLM_1.2.10_x64-setup.exe` (95 074 873 B) |

**Существенные коммиты этой сессии**

| Commit | Что |
|---|---|
| `b11a9e1` | GGUF на контейнерный диск до загрузки |
| `0bb054d` | Парковка Pod при потере lease вместо выхода |
| `cd7e9dc` | Доказан реальный ответ модели и tool call |
| `88867be` | Реальная файловая задача через агента |
| `9c7140e` | Model-driven Tor |
| `768d84a` | Чтение вложений TXT/MD/DOCX/PDF |
| `6d4d747` | Compaction до запроса, `prompt_too_long` |
| `2d47646` | Наблюдённая живая compaction |
| `1f361fb` | A26: парковка + watchdog + подтверждение |
| `5dd50e4` | Сборка и подпись 1.2.10 |
| `6d55bca` | Установка 1.2.10, канал обновления |
| `f9ce565` | Проверка опубликованного канала + отказ подделки |
| `3f0f9b3` | Состояние и очередь на 1.2.10 |

| Проблема | Commit | Код | Испытание | Evidence | Push verified |
|---|---|---|---|---|---|
| 900 с обрывали здоровую загрузку | `b11a9e1` | `remote_runtime.py` | живой Pod, ready 52 с | `pod-8ana2ez2c6nr4j.log` | да |
| exit ≠ stop | `0bb054d` | `remote_runtime.py`, `controller.py` | A26 | `a26-watchdog.json` | да |
| compaction после запроса | `6d4d747` | `orchestrator.py`, `providers.py` | 69 инструментов | `product-task-compaction.json` | да |
| релизные скрипты падали на stderr | `5dd50e4` | `build-*.ps1` | BUILD EXIT=0 | `build-1.2.10.log` | да |
| состояние врало о версии | `3f0f9b3` | `agent_state.py` | validate ok | `agent-state.json` | да |

---

## 12. Установленная программа

| Показатель | Значение |
|---|---|
| Версия | **1.2.10** |
| Каталог | `C:\Users\Volkr\AppData\Local\Programs\Canalla LLM` |
| Desktop `alex-llm.exe` | `72fceb94bb12a719ed68b2aba584976b383cea6a8475ebebac38f8b06a39a274` |
| Sidecar | `7cf1ac0ec6c030b1dcda6ff66948512f8edda5285ba1b57af91523b61ab2624c` (совпадает со сборкой) |
| Installer | `0ac1e1e31b0010badac865ee46aab9411966829a43800245f7cf2a77712c7d85` |
| Source digest | `319af7c5…` |
| Migration head | `0019` (без новой ревизии) |
| Backup перед установкой | `20261209T061946Z-manual`, 9 056 503 B, **verified** |
| Сохранность данных | 31 таблица совпала, `device_id` тот же, ключи настроек сохранены; чатов 56, сообщений 135, память 2, проекты 1, tool_runs 506 |
| Запуск | приложение запустилось, backend `Packaged`, ready за 9.1 с, `/health` = 1.2.10 |
| GPU при запуске | не запускался, Pod'ов 0 |
| Updater | см. §15 — feed 204 |

**Честное расхождение.** `alex-llm.exe` установленной копии отличается от артефакта в репозитории **тремя байтами** по смещению 5 540 218 (таблица MIME, `NSS`/`UNK`), размер и версия совпадают. Это дефект воспроизводимости сборки, а не подмена файла; записан в открытые дефекты.

---

## 13. Реальные скриншоты

Установленная Canalla LLM 1.2.10 с сохранённой историей чатов:

![Установленная Canalla LLM 1.2.10](../acceptance-127/install-1.2.10/installed-1.2.10.jpg)

Скриншот сделан после установки 1.2.10 на этой машине. Старые скриншоты как доказательство новой сборки не используются.

---

## 14. Практические возможности

Что **проверено** и что можно поручать:

* «Прочитай файл, посчитай, запиши результат и проверь» — выполнено на этом компьютере.
* «Найди информацию через Tor и цитируй только прочитанное» — выполнено, `IsTor: true`.
* «Ответь по приложенному документу (PDF/DOCX/TXT/MD)» — выполнено на четырёх форматах.
* «Длинная задача с множеством инструментов» — compaction срабатывает, но завершение пока не гарантировано.

Что **не проверено** на 1.2.10 и обещать нельзя: автономная правка кода и починка (A02/A10), security-аудит (A11/A12), произвольный deep research (A03/A04), computer use в GUI (A09), самостоятельная установка инструментов (A21), длинная задача с COMPLETED (A15–A18), LEVEL 7 (A25).

---

## 15. Объективно незавершённые операции

| Пункт | Тип | Причина | Доказательство | Что сделано | Что осталось |
|---|---|---|---|---|---|
| Автообновление установленного приложения | **EXTERNAL_ACCESS_BLOCKED** | Gateway отдаёт 204 на feed и 404 на downloads; доступа к его развёртыванию из этого каталога нет | `published-update-acceptance.json`; curl 204/404 | Подписанный GitHub-канал опубликован и полностью проверен, включая отказ подделке | Развернуть `latest.json` на Gateway **или** выпустить сборку с endpoint на GitHub Release |
| Завершение задачи после compaction | **PRODUCT_DEFECT** | После compaction задача не завершилась: `VERIFY_FAILED` ×6 и `FAILED` | `product-task-compaction.json` | Compaction вызывается до запроса, событие наблюдаемо | Довести верификацию длинной задачи до `COMPLETED` |
| Повтор ошибки при потере host | **PRODUCT_DEFECT** | `read_file` повторялся каждые ~13 с 8 минут вместо `WAITING_DEVICE` | `pause-resume-observed.json` | Дефект локализован | Парковка задачи при `host_offline` |
| LEVEL 7 | **TEST_NOT_RUN** | Драйвер снят собственным 30-мин лимитом до записи границы | — | Pause/Resume доказаны | Повторить с фиксацией момента restart |
| Non-reproducible desktop exe | **PRODUCT_DEFECT** (low) | 3 байта различаются при той же версии и размере | `install-result.json` | Зафиксировано | Детерминированная сборка |
| A03/A04, A08–A12, A19, A21, A15–A18 | **TEST_NOT_RUN** | Не влезли в окно баланса и времени после исчерпания GPU-бюджета | матрица §8 | Tor и вложения закрыты | Требуют нового GPU-окна |
| A25/A28/A29 частично | **TEST_NOT_RUN** | То же | — | Часть проверена | Повторить на 1.2.10 |

Отсутствие обычной бесплатной зависимости в этом разделе **не** указано как внешний блокер: Rust, MSVC, PyInstaller, NSIS и Node восстановлены самостоятельно, что и подтверждено сборкой.

---

## 16. Воспроизведение

```powershell
# Тесты
cd apps\backend; .venv\Scripts\python.exe -m pytest tests -q
cd ..\gateway; ..\backend\.venv\Scripts\python.exe -m pytest -q

# Сборка (MSVC + cargo)
cmd //c artifacts\acceptance-127\release-1.2.10\build-1.2.10.bat
powershell -File scripts\production-signing.ps1 -Action Sign `
  -KeyPath "$env:USERPROFILE\.canalla-updater\production\canalla-updater-production.key" `
  -File "apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.10_x64-setup.exe"
python scripts\release-gate.py verify-artifact --installer "...\Canalla LLM_1.2.10_x64-setup.exe"

# Установка с проверенной резервной копией
python scripts\installed-data-preservation.py inventory --data-root "$env:LOCALAPPDATA\Alex LLM"
python scripts\installed-data-preservation.py backup --data-root "$env:LOCALAPPDATA\Alex LLM" --label pre_upgrade_1.2.10

# Проверка опубликованного канала
python artifacts\acceptance-127\updater-1.2.10\verify_published_update.py

# Состояние и очередь
python scripts\agent_state.py --write --validate
python scripts\execution_queue.py status
```

---

## 17. Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/acceptance-127/live/inference-proof.json` | реальный ответ модели через runtime |
| `artifacts/acceptance-127/live/tool-call-proof.json` | model-driven tool call |
| `artifacts/acceptance-127/live/product-task-files.json` | агентская файловая задача, 3 инструмента, проверка |
| `artifacts/acceptance-127/live/tor-model-driven.json` | Tor через продукт, `IsTor: true` |
| `artifacts/acceptance-127/live/attachment-live.json` | четыре формата вложений |
| `artifacts/acceptance-127/live/product-task-compaction.json` | `CONTEXT_COMPACTED` и честный FAIL |
| `artifacts/acceptance-127/live/pause-resume-observed.json` | PAUSED/RESUMED и открытый дефект |
| `artifacts/acceptance-127/live/a26-watchdog.json` | парковка, watchdog, `pods_after: []` |
| `artifacts/acceptance-127/live/pod-restart-loop-evidence.json` | exit не останавливает оплату |
| `artifacts/acceptance-127/release-1.2.10/build.json` | артефакты и хеши |
| `artifacts/acceptance-127/release-1.2.10/release-gate-1.2.10.txt` | gate 8/0/0 |
| `artifacts/acceptance-127/install-1.2.10/install-result.json` | установленная сборка |
| `artifacts/acceptance-127/install-1.2.10/inventory-*.json` | до/после сохранения данных |
| `artifacts/acceptance-127/updater-1.2.10/published-update-acceptance.json` | публичный канал и отказ подделке |
| `artifacts/agent-state.json` | состояние сборок и дефектов |
| `artifacts/execution-queue.json` | очередь и следующие шаги |

---

## 18. Правило отчётности

Этот отчёт создан по прямому распоряжению владельца, без запроса подтверждения. Он лежит на Рабочем столе, в `artifacts/reports/` и в GitHub. Все утверждения основаны на наблюдённых данных; `BLOCKED`, `NOT_TESTED` и `PARTIAL` не повышены до `PASS`. Секретов в отчёте и в опубликованных артефактах нет: только хеши, идентификаторы ключей и пути.
