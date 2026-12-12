# Отчёт Canalla LLM 1.2.12 — автономный исполнительный контроллер, браузер и честное завершение

## Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM (внутренний id `alex-llm`) |
| Версия | 1.2.12 (кандидат) |
| Дата | 2026-12-12 |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD | `a2eea2cd0e685fbae015aa3fe459a99b7dc7ca42` |
| Модель | `orcarouter-qwen38-27b-q5km` (llama.cpp, окно 32 768) |
| Подпись updater | minisign, production key `9B328EFF111D1FB2` |
| Состояние | `CANDIDATE_SIGNED_NOT_INSTALLED_NOT_PUBLISHED` |
| VM-взаимодействия | **0** (не запускались и не проверялись) |

## Краткое резюме

Главный результат сессии — не матрица A01–A33, а три продуктовых изменения, каждое из которых
устраняет причину ложного или преждевременного завершения:

1. **Цель браузерного поручения стала контрактом.** Из фразы пользователя извлекаются именованные
   поля, значения, отправка и нажатия. Завершение и закрытие браузера запрещены, пока действия не
   подтверждены успешными фактами; клик, изменивший URL, распознаётся как отправка формы.
2. **Исполнительный контроллер продолжает работу, а не сдаётся.** Молчащий планировщик получает
   точный список незакрытых обязательств и продолжает; цикл и `conclude` согласованы по проверке
   diff; лимит на один вывод инструмента больше не подменяет окно модели; повтор одной и той же
   команды без нового результата распознаётся как отсутствие прогресса.
3. **Браузер доведён до реального продукта.** Новый сайт (httpbin, не selenium-фикстура),
   заполнение трёх полей, radio/checkbox, отправка, переход на `/post`; плюс кадры (iframe),
   вкладки, контролируемые скачивание и загрузка файлов, проверенные на реальном Chromium
   бесплатно.

Честное ограничение: **сравнение с второй моделью не проводилось** (`NOT_TESTED`: второй runtime
не загружался, бюджет и время ушли на исправление контроллера и браузера). Windows GUI,
исследовательское поручение, аудит безопасности, «неизвестный инструмент» и комбинированное
поручение также `NOT_TESTED` — причины перечислены ниже, они не выдаются за успех.

## Что было поставлено

Владелец потребовал прекратить бесконечную работу над матрицей приёмки и сделать Canalla
самостоятельным исполнителем: понимать произвольную цель, планировать, пользоваться файлами,
терминалом, браузером и компьютером, восстанавливаться после ошибок, проверять результат и **не
выдавать незавершённую работу за выполненную**. Испытания — на новых, незнакомых проектах.

## Что сделано

### 1. Браузерная цель как проверяемый контракт

| Требование | Результат | Доказательство |
|---|---|---|
| Модель не может завершить поручение, заполнив одно поле | Контракт извлекает `fill … named X with "Y"`, submit и click; незаполненное поле — `browser_field:X` | `apps/backend/app/tools/local/browser_goal.py`, 21 тест в `tests/test_127_browser_goal.py` |
| Клик по radio/checkbox не считается отправкой | Отправкой считается явный submit-элемент **или** клик, изменивший URL; опции — нет | живой прогон `3eb7e854` (ложный COMPLETED) → исправление → `6d4a0356` (`submitted=1`, URL `/post`) |
| Браузер не закрывается при незакрытой цели | `web_browser close` возвращает `browser_goal_incomplete`; оркестратор не закрывает сессию, пока задача не терминальна | `executor.py`, `orchestrator.py::_close_tinyfish_browser` |
| Модель видит фактическое состояние | В каждый промпт добавлено `BROWSER GOAL STATE`: заполнено/отправлено/страницы/незакрытые пункты | `task.py::context_prompt` |
| Пользователь получает отчёт о том, что реально видел браузер | Итоговый текст строится из фактов: поля, значения, итоговый URL, фрагмент страницы; при зависании финального текста — тот же отчёт, а не «продолжится автоматически» | `grounding.py::fallback_answer`, `chat_stream.py` |

Наблюдение: снимок страницы теперь содержит текущее значение поля, `required`/`invalid`/
`validation_message`, а также список кадров; снимок сжимается (пустые ключи удаляются, ≤80
элементов), чтобы длинная сессия не раздувала контекст. Добавлены `tabs`, `tab`,
`download` (файл сохраняется в рабочую область, путь и размер возвращаются), `upload`
(только путь внутри разрешённых корней). Облачный и локальный браузер проходят одну проверку URL.

### 2. Исполнительный контроллер

| Требование | Результат | Доказательство |
|---|---|---|
| Модель не решает единолично, что задача завершена | `conclude` проверяет обязательства; при провале задача не получает COMPLETED | `task.py::final_review`, `conclude` |
| Незавершённое поручение продолжается | `completion_intervention` возвращает модели точный список и продолжает; бюджет 3 попытки, сбрасывается при сокращении списка | `task.py`, `orchestrator.py` (`COMPLETION_BLOCKED`) |
| Цикл и финальная проверка не расходятся | `_goal_satisfied` учитывает `git_not_reviewed`, если файлы менялись; при молчании — принудительный `git_diff` | `orchestrator.py`, `task.py::next_forced_action` |
| Контекст не обрывает полезную работу | Лимит `2 × max_chars` больше не применяется при известном окне; компакция — по окну модели | `orchestrator.py` (правка после прогона `51804b6f`) |
| Повтор одной команды — не прогресс | Одинаковый `run_process`/`run_python` без нового вывода блокируется как `no_progress`; повтор после изменения файлов разрешён | `progress.py`, тесты `test_127_replan_context.py` |
| «Не менять существующие тесты» не запрещает добавлять новые | Каталог-ограничение сравнивается по существовавшим файлам; новый файл не считается изменением | `obligations.py`, тесты `test_127_obligations*.py` |
| Долгая модель не теряет ответ | Бюджет тишины потока 120 с (первая строка 45 с); при COMPLETED и зависшем финальном тексте отдаётся отчёт контроллера | `config.py`, `chat_stream.py` |

### 3. Новый проект: складской учёт

Фикстура `artifacts/acceptance-127/warehouse-fixture` — новый проект (не четыре прежних модуля):
`stock/ledger.py`, `store.py`, `report.py`, `cli.py`, `tests/`. Четыре исходных теста падали:

* FIFO списывал лишнее из второго лота;
* `store.load` читал несуществующий ключ и терял данные;
* `as-of` исключал поступление дня отсечки;
* отчёт о закупке не включал SKU ровно на минимуме.

Модель самостоятельно прочитала проект и README, исправила причины, реализовала `--as-of` и
per-SKU `lots` в JSON, добавила тест CLI. Итог в рабочей копии: **7/7 тестов**, исходные
утверждения не удалены (diff только добавляет). Независимый проверяющий
`artifacts/acceptance-127/live/verify_warehouse.py` — **20/20 PASS**: FIFO, round-trip store,
границы `as-of`, reorder на минимуме, CLI `--as-of`, поля лота, полный набор тестов, сохранность
исходных проверок.

**Честно о статусе задачи:** строки задач `2130f321` и `be4740b5` остались `INTERRUPTED`/`FAILED`
(`stalled`) — модель замолчала на длинном контексте до финального `conclude`. Поэтому это
доказательство **корректности результата и отсутствия ложного COMPLETED**, но не доказательство
терминального COMPLETED для этой фикстуры. Ранее в этой же линии задача `282748e4` (git-project,
4 модуля, 9/9 тестов) завершилась COMPLETED — она остаётся положительной регрессией, но не главным
доказательством.

### 4. Бесплатная проверка браузера на реальном Chromium

`artifacts/acceptance-127/live/browser_contract_free.py` поднимает локальный HTTP-сайт и вызывает
тот же `web_execute`, что и модель, без GPU и TinyFish. Результат (`browser-contract-free.json`):
`ok=true`, после отправки `missing_after_submit=[]`, URL результата содержит
`my-text=Canalla&my-textarea=autonomous+browser+check`, загрузка файла дала `files.length=1`,
кадр принял `inside-frame`, вкладки переключаются, скачанный `report.txt` содержит
`report contents`. 20 проверок, 0 провалов.

### 5. Живые браузерные прогоны (оплачены, один Pod)

* `b00fdec8` — **COMPLETED**, 3 поля, radio/checkbox, submit, `/post`; 11 вызовов.
* `3eb7e854` — **ложный COMPLETED**: два клика по опциям, отправки не было. Причина найдена:
  любой клик считался submit. Исправлено.
* `6d4a0356` — **COMPLETED**: `submitted=1`, клик по кнопке изменил URL на
  `https://httpbin.org/post`, `unmet=[]`.
* `44ff075d` — **COMPLETED**, итоговый текст собран из фактов (поля и значения), после того как
  модель не дала финальный текст.

## Артефакты и хеши

| Артефакт | Размер | SHA-256 |
|---|---:|---|
| `Canalla LLM_1.2.12_x64-setup.exe` | 95 693 838 | `76e5c7077c458d1209801f7f61c8b434c1276ca894a81b2c2a6c6cfb6ee17211` |
| `Canalla LLM_1.2.12_x64-setup.exe.sig` | 424 | `9925aee15d051445f7b7dc1f50d401f11cd53341fae802feb15ab9afc6b44cb2` |
| `alex-llm.exe` | 6 075 392 | `f6587ce8e617d2badf5193e6eea624cfb8711beadb0b5adcb4ed5ff5a9932de0` |
| `alex-backend.exe` (в пакете) | 24 304 730 | `51f375d91b82da3d495f73174227e89bce56bced596664b39d2cc89f72ea8daa` |
| `tor.exe` | 10 248 704 | `da22856f95ee24f8ace4ad1ab04acbd818fd6c3042bc3cf8f1d7cc3fa3edcb2b` |

* source digest sidecar: `25912f8578a4dc5a7ebeab4e5fa1d2b221049ad1adb9982e424106e2df195cc7`
* source files: 178
* updater key: `9B328EFF111D1FB2`, minisign ED (Ed25519 над BLAKE2b-512)
* манифест: `artifacts/acceptance-127/release-manifest-1.2.12.json`

## Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Backend suite (`pytest -q --ignore=tests/test_sidecar_stamp.py`) | **1766 passed, 4 skipped**, 873.90 с |
| Sidecar stamp после сборки | **11 passed** |
| Release gate `verify-artifact` с `--expect-commit a2eea2c…` | **8/8 PASS, 0 FAIL, 0 BLOCKED** |
| Free browser contract (real Chromium) | **20/20**, `ok=true` |
| Warehouse independent verifier | **20/20**, `ok=true` |
| Живой браузер, реальная отправка | `submitted=1`, `/post`, `unmet=[]` |
| Ложные COMPLETED после исправления | **0** в проверенных прогонах (до исправления — 1, `3eb7e854`) |

## Деньги и инфраструктура

Баланс на начало оплачиваемой работы: **$9.7025574536**. Баланс после завершения:
**$4.7379764066**. Потрачено: **$4.964581**.

| Pod | GPU | Ставка | Окно | Итог |
|---|---|---:|---|---|
| `er0097dz7bxim8` | NVIDIA L40S 48 GB | $1.09/ч | 06:49:31–06:55:09 | terminated_by_operator |
| `t8fkfppsjweyk2` | NVIDIA L40S 48 GB | $1.09/ч | 07:21:25–08:15:08 | terminated_by_operator |
| `3f0g4dzh75er40` | NVIDIA A100-SXM4 80 GB | $2.19/ч | 08:16:09–10:03:47 | terminated_by_operator |

Сейчас: **0 Pod**. Network Volume не удалялся. Других платных сервисов не покупалось; баланс
пополнялся не нами. У A100 истекал 30-минутный lease (`lease_expired`), поэтому окно было
перезапущено с `--lease-seconds 5400`; это зафиксировано в `session-events.jsonl`.

## Производственная целостность

* Production updater signing работает; приватный ключ не покидал Credential Manager.
* Authenticode не покупался (решение владельца), SmartScreen может предупредить — это политика.
* Секретов в отчёте, git и evidence нет: только id, хеши, ставки и пути.
* Пользовательские данные и Credential Manager не затрагивались; сборка не устанавливалась.
* Публикация не выполнялась: `published=null`.

## Честные уровни готовности

| Способность | Статус | Комментарий |
|---|---|---|
| Executive Controller: запрет ложного COMPLETED | **PROVEN** | живые прогоны до/после, 0 ложных после |
| Браузер: форма, значения, submit, результат | **PROVEN** | новый сайт + бесплатный Chromium |
| Браузер: кадры, вкладки, download/upload | **PROVEN (механика)** | 20/20 в бесплатном прогоне |
| Browser Computer Use моделью на произвольном UI | **PARTIAL** | один новый сайт; сложные динамические интерфейсы не проверялись |
| Новый проект: исправление + фича + тесты | **PARTIAL** | результат 20/20, но задача `INTERRUPTED` из-за зависания модели |
| Восстановление после прерывания | **PARTIAL** | resume не завершился: устаревшая генерация/stream_interrupted |
| Сравнение моделей | **NOT_TESTED** | второй runtime не загружался |
| Windows GUI (незнакомое приложение) | **NOT_TESTED** | host не объявляет UI-возможности; время ушло на стабильность модели |
| Аудит безопасности 12testers.store | **NOT_TESTED** | разрешённая копия не подготовлена в этой сессии |
| Deep research / неизвестный инструмент / комбинированное поручение | **NOT_TESTED** | бюджет и зависания модели |

## Найденные и исправленные дефекты

1. `BROWSER_ACTION` не входил в `ALLOWED_KINDS` — два успешных `type` давали `0/2`.
2. Любой клик считался submit — ложный COMPLETED без отправки.
3. Снимок не содержал значения поля/валидности — модель не видела состояние формы.
4. `close` закрывал браузер при незакрытой цели.
5. Финальный текст браузера был только URL — заменён отчётом из фактов.
6. `looks_like_autonomous` не считал явное браузерное поручение задачей — задача вообще не
   создавалась (`b00fdec8` до исправления не существовал).
7. `_goal_satisfied` и `conclude` расходились по `git_not_reviewed` — терминальный FAILED без
   подсказки.
8. `2 × max_chars` обрывал транскрипт при окне 32k — модель не получала ход на `git diff`.
9. Повтор `run_process` без нового вывода не считался зацикливанием.
10. Каталог-ограничение считал новый тест изменением (`changed:tests`).
11. При COMPLETED и зависшем финальном тексте пользователь видел «продолжится автоматически».

## Git

```
a2eea2c Keep a long task alive and make its blockers truthful
73354b4 Recognise a real submit and report what the page showed
6f29552 Make the browser goal an enforced contract
991b4fd Record the signed capability candidate and the honest browser limit
```

Ветка `feature/canalla-1.2.7-overnight`; push после этого отчёта. История не переписывалась,
force-push не использовался.

## Что осталось и почему

* **Сравнение моделей** — `NOT_TESTED`: второй 27B-подобный runtime не загружался; загрузка весов
  и проверка tool-calling заняли бы больше бюджета, чем остаток после трёх Pod-окон. Никаких
  выводов о превосходстве одной модели над другой не делается.
* **Windows GUI** — `NOT_TESTED`: установленный host объявляет `fs/process/registry/credential/
  system`, но не UI-automation; гонять «GUI через API» и называть это Computer Use было бы
  нечестно. Нужен host с UI-возможностями.
* **Аудит 12testers.store** — `NOT_TESTED`: в этой сессии не была подготовлена разрешённая копия;
  аудит без неё был бы теоретическим.
* **Deep research, неизвестный инструмент, комбинированное поручение** — `NOT_TESTED`: остаток
  времени ушёл на устранение зависаний модели и финальную сборку.
* **Стабильность модели на длинном контексте** — `OPEN`: несколько прогонов закончились
  `stalled` после 20–70 вызовов. Контроллер теперь честно оставляет их `INTERRUPTED`, но
  продуктовое лечение (меньше контекста на вызов, отдельный summarizer, другой runtime) не
  доказано.

## Воспроизведение

```bash
# backend suite
cd apps/backend
.venv/Scripts/python.exe -m pytest -q --ignore=tests/test_sidecar_stamp.py

# free real-browser contract
apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/browser_contract_free.py

# independent warehouse verifier (after the coding run)
python artifacts/acceptance-127/live/verify_warehouse.py C:/Users/Volkr/CanallaLive/warehouse-ledger

# signed artifact
python scripts/release-gate.py verify-artifact \
  --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.12_x64-setup.exe" \
  --signature "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.12_x64-setup.exe.sig" \
  --version 1.2.12 --expect-commit a2eea2cd0e685fbae015aa3fe459a99b7dc7ca42
```

## Индекс доказательств

| Файл | Что доказывает |
|---|---|
| `artifacts/acceptance-127/live/browser-contract-free.json` | бесплатный Chromium: поля, submit, кадр, вкладки, download |
| `artifacts/acceptance-127/live/browser-httpbin-final-1.2.12.json` | живой COMPLETED с реальной отправкой |
| `artifacts/acceptance-127/live/browser-httpbin-submit-1.2.12.json` | прогон, где URL изменился, а контроллер сначала не распознал submit |
| `artifacts/acceptance-127/live/warehouse-verified-1.2.12.txt` | 20/20 независимых проверок нового проекта |
| `artifacts/acceptance-127/live/warehouse-final.diff` | фактический diff проекта после работы модели |
| `artifacts/acceptance-127/live/warehouse-coding-*.json` | журналы четырёх оплаченных попыток и resume |
| `artifacts/acceptance-127/live/release-gate-1.2.12-final.log` | 8/8 PASS с привязкой к коммиту |
| `artifacts/acceptance-127/release-manifest-1.2.12.json` | хеши, ставки, состояние |
| `artifacts/acceptance-127/live/session-events.jsonl` | окна Pod, lease, терминация |

## Правило отчётности

Этот отчёт составлен по наблюдаемым данным. `BLOCKED`, `NOT_TESTED` и `UNKNOWN` не повышены до
`PASS`; каждый блокер назван с типом причины. Отчёт опубликован на Desktop и в
`artifacts/reports/`, HTML собран тем же рендерером, что и предыдущие отчёты.
