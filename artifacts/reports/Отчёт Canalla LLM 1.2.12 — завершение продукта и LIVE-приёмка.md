# Отчёт Canalla LLM 1.2.12 — завершение продукта, LIVE-приёмка и финансовый аудит

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM (внутренний id `alex-llm`) |
| Версия в исходниках | **1.2.12** (все семь литеральных мест согласованы, `test_version_consistency` 9/9) |
| Установленная версия | **1.2.11** — намеренно не заменена, см. §9 |
| Опубликованный релиз | **v1.2.11** (pre-release); 1.2.12 **не опубликован** |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD на момент отчёта | `97ed5b714b155c07ecb2a673623c6028f76a80aa` |
| Начало сессии | HEAD = remote = `e686ffcaaf3753129d6f32c9cce366b5e980ed79` |
| Дата отчёта | 2026-12-09, 16:50 UTC |
| Баланс RunPod на момент отчёта | **$7.4591249871** (0 Pod) |
| VM INTERACTIONS | **0** |
| Authenticode | WAIVED_BY_OWNER (политика не менялась) |
| Подпись updater | production key `9B328EFF111D1FB2`, проверена |

## 2. Краткое изложение

За сессию закрыты **все бесплатные P0-дефекты**, о которых шла речь в распоряжении, и найдены
четыре новых — два из них ломали саму приёмку (мутация общего `Settings` в тестах давала 100
ложных падений; модель отдавала tool calls в собственном XML-диалекте, из-за чего кодинг-задачи
завершались `tests_not_verified`). Все четыре исправлены и покрыты тестами.

Построен и подписан артефакт **1.2.12** (`release-gate.py verify-artifact` — **8/8 PASS**),
прогнаны оба набора тестов: **backend 1598 passed / 4 skipped / 0 failed**, **gateway 262 passed**.

Для A26 («независимая защита GPU») реализован, развёрнут на хосте шлюза и **проверен на живом
provider API** независимый lease-контроллер: аренда, которую никто не продлевает, закрывается
терминированием Pod и подтверждением через RunPod — за 74 секунды, без единого цента GPU.

LIVE-часть приёмки осталась **незавершённой по внешней причине**: в оба момента, когда GPU была
доступна, сессия начиналась, но рынок 48 ГБ+ карт закрывался. Проведено две живые сессии: в первой
доказан реальный inference (PASS) и реальное управление Windows через Computer Use (PARTIAL), во
второй найден и воспроизведён детерминированный дефект планировщика. Остальные model-driven
критерии остаются `BLOCKED_EXTERNAL` с типизированной причиной (§9), а не «PASS по аналогии».

## 3. Что было поручено

1. Устранить известные продуктовые дефекты (§8–§13 распоряжения).
2. Завершить бесплатную инженерную работу (§25–§27).
3. Подготовить надёжные LIVE-сценарии и не тратить деньги на неподготовленные драйверы.
4. Провести максимально полную реальную приёмку.
5. Не выпускать промежуточные версии, не устанавливать непроверенную сборку.
6. Опубликовать безопасные исходники и доказательства.

## 4. Что сделано

### 4.1. P0-дефекты продукта

| Требование | Результат | Доказательство |
|---|---|---|
| §8 host-loss: привязка resume к своему устройству | **СДЕЛАНО**: `revive_waiting_device` требует устройство задачи либо явный re-pair с переносом; harness различает ONLINE/OFFLINE/UNKNOWN, UNKNOWN не считается OFFLINE; бесплатный `preflight_host_loss.py` доказывает ONLINE → OFFLINE (42 с) → ONLINE | `f6b0d81`, `artifacts/acceptance-127/live/preflight-host-loss.json`, `test_127_host_revive.py` |
| §8 host-loss LIVE | **ДОКАЗАНО** (сессия 12:xx): задача `067c4ad5…`, host убит до промпта, продукт дал OFFLINE через 44 с, `WAITING_DEVICE` ×2, тихое окно 45 с без новых model call, host поднят, `RESUMED` ×2, **тот же task_id**, COMPLETED, артефакт верный | `host-loss-completed-1.2.12.json` |
| §9 compaction: оценка токенов не залипает | **СДЕЛАНО**: калибровка по измеренному отношению токен/символ, без абсолютного пола; двухуровневое сжатие с проверкой `fits`; при неэффективности — `COMPACTION_REFUSED reason=does_not_fit` | `bc8eb36`, `test_127_prompt_estimate.py` |
| §9 compaction LIVE | **ДОКАЗАНО**: задача `253f7fe0…`, 37 tool call, 88 ответов модели, **5 CONTEXT_COMPACTED**, 3 `VERIFY_FAILED` (CHECK_INVALID) исправлены моделью, 1 `VERIFY_PASSED`, артефакт `all_eight.txt` = 8/8 sentinel, COMPLETED | `compaction-completed-1.2.12.json` |
| §9 новый дефект: переполнение **планировщика** | **НАЙДЕНО И ИСПРАВЛЕНО**: первый planner-запрос задачи уходил на 33 014 токенов при окне 32 768; оценка считала, что влезает; llama.cpp отвечал 400, ход оплачивался впустую. Теперь некалиброванная оценка = 2 символа/токен, и запрос, который не влезает, **не отправляется** — отказ локальный | `138a1f3`, `test_127_prompt_estimate.py` (10 тестов), лог `model_plan_failed … n_prompt_tokens=33014` |
| §10 диагностика verification | **СОХРАНЕНО И ПРОВЕРЕНО**: CHECK_INVALID/CHECK_REFUSED приходят модели, регрессия PASS → FAIL → PASS; в живой задаче compaction модель исправила 3 неверных проверки сама | `compaction-completed-1.2.12.json` (3 `VERIFY_FAILED` → `VERIFY_PASSED`) |
| §11 A26 независимая защита GPU | **РЕАЛИЗОВАНО, РАЗВЁРНУТО, ПРОВЕРЕНО** (см. 4.2) | `f510778`, `deploy/canalla-lease/`, `a26-controller-free.json` |
| §12 целостность GGUF | **СДЕЛАНО**: переиспользование копии требует полного SHA-256 локального файла + неизменности источника (размер, mtime, сэмплы) | `7668e67`, `test_127_model_replicas.py` |
| §13 привязка доказательств | **СДЕЛАНО**: `generation_id` из `meta.assistant.id`, `select_task(generation_id=…)`, драйвер пишет `request_id` | `fa24154`, `test_127_evidence_scope.py` |
| §25 backup по содержимому, не по строкам | **СДЕЛАНО**: канонические digest пользовательских строк + integrity + FK + alembic + настройки | `9b11312`; живой инвентарь установленного 1.2.11: 32 таблицы, integrity ok, FK 0 |
| §26 updater | **СДЕЛАНО (инженерная часть)**: манифест 1.2.12 собран и **провалидирован парсером самого шлюза**; загрузка не выполнялась (см. §9) | `2783889`, `updater-manifest-dryrun.json` |
| §27 состояние проекта и очередь | **СДЕЛАНО**: версии выводятся из installed stamp / release manifest / publication, а не вписаны руками | `8019862`; очередь теперь показывает `INSTALLED_BUILD 1.2.11`, `SOURCE_HEAD = HEAD`, `PUBLISHED_RELEASE v1.2.11` |

### 4.2. A26 — независимая остановка оплаченного Pod

Что было измерено и почему прежние меры не годились:

- выход контейнера приводит к его перезапуску провайдером, тарификация продолжается;
- «парковка» runtime (стоп модели + отказ inference) **не останавливает биллинг**;
- локальный detached watchdog умирает вместе с Windows;
- в `CreatePodRequest` RunPod **нет** terminate-after/TTL/max-runtime — подтверждено разбором
  `openapi.json` (`a26-provider-api.json`).

Реализовано: `scripts/canalla-lease-watchdog.py` — контроллер аренды на хосте шлюза.

- принимает `POST /lease` (регистрация/продление), `DELETE /lease/<pod>`, `GET /lease`, `GET /health`;
- TTL ограничен **на сервере** (60…3600 с), клиент не может попросить бесконечную аренду;
- терминирует **только** явно зарегистрированный pod_id, никогда по префиксу имени;
- при истечении — terminate через provider API и **повторное чтение** для подтверждения;
- отдельно останавливает Pod, если провайдер сообщает цену выше объявленного потолка;
- состояние и аудит персистентны (JSON + JSONL), сервис systemd с `ProtectSystem=strict`.

Развёртывание: `canalla-lease-watchdog.service` (active), nginx-локация `/lease` на
`gateway.12testers.store` (проверено: неавторизованный POST → 401, `/lease/health` → 200).

**Живая проверка без GPU** (`a26-controller-free.json`): аренда зарегистрирована, не продлевалась,
через 60 с истекла, контроллер вызвал terminate (провайдер ответил `404 pod not found` — Pod не
существовал), проверил отсутствие и закрыл аренду как `terminated`. Итог: **PASS за 74.3 с, $0.00**.

Честная граница: это доказывает управляющий контур и учёт, но не остановку реального биллингового
Pod. Разрушительная половина (убить локальный контур при живом Pod) требует GPU и в эту сессию не
выполнена — A26 остаётся `TESTING`, не `VERIFIED`.

### 4.3. Приёмка: что реально проверено на модели

| Сценарий | Вердикт | Основание |
|---|---|---|
| Реальный inference | **PASS** | «17 * 23 = ?» → `391`, 51 с, без инструментов (`stage-s1-smoke.json`) |
| Compaction, 8 файлов | **PASS** | 37 tool call, 5 compaction, COMPLETED, 8/8 sentinel |
| Host-loss → WAITING_DEVICE → reconnect | **PASS** | OFFLINE 44 с, тишина 45 с, тот же task_id, COMPLETED |
| Web research | **PASS** | версия 0.29.0, BSD-3-Clause, реальные страницы pypi/python-httpx, независимо подтверждено PyPI JSON |
| Вложения (6 форматов) | **PASS** | PDF/DOCX/XLSX/CSV/JSON/MD, все шесть sentinel извлечены моделью |
| Native Windows Computer Use | **PARTIAL** | 44 `window_inspect` + 13 `window_act` на живом окне Блокнота; диалог сохранения не завершён, файл не создан (`stage-s2-computer.json`) |
| Tor Search | **PARTIAL** | модель сама выбрала `tor_search`, дошла до официального onion-индекса; целевая страница 404, ответ выдумывать отказалась |
| Автономный ремонт (A02/A10) | **НЕ ПОДТВЕРЖДЁН** | первая попытка: 100+ tool call без результата (причина найдена — XML-диалект, исправлено); вторая попытка после первого фикса упала на переполнении планировщика (исправлено). Третья не выполнена: GPU стала недоступна |

## 5. Артефакты и хэши

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.12_x64-setup.exe` | 95 581 804 | `18126bb302d86472a067141e9ffa50d638b2f7e34dfd8b60d1134825ae1e4138` |
| `alex-backend.exe` (sidecar) | 24 224 975 | `a7b950a227b465984a9d5669b953ae9bd3450a0f56bcd7178bd260d13ec27700` |
| sidecar `source_digest` | — | `94c568dbc80782c1621b5774c50056dcc7fc0554d4a67de7720b606da791a1cc` (174 файла) |
| updater signature | 424 B | Ed25519/BLAKE2b-512, key id `9B328EFF111D1FB2` |
| установленный 1.2.11 backend | 23 726 213 | `b051ef285e01d177bef719b5a73261c31a3d39549212553534b20b63b0c08b81` |

`release-gate.py verify-artifact --expect-commit 138a1f3` → **8/8 PASS** (exists, name, sha256,
key identity, signature, signed name, gateway URL, commit binding).

## 6. Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Backend suite | **1598 passed, 4 skipped, 0 failed** (764 с) |
| Gateway suite | **262 passed** (95 с) |
| Ruff (app + tests + линтер контроллера) | **All checks passed** |
| `test_version_consistency` | 9/9 |
| `canalla-lease-watchdog --self-test` | PASS (ttl clamp, expired→terminate once, price guard, gone closed) |
| `test_127_lease_controller.py` | 16 passed |
| `test_127_native_tool_calls.py` | 10 passed |
| Release gate | 8/8 PASS |
| Updater manifest | validated by the Gateway parser, nothing uploaded |
| Free preflights | `preflight_inference` ok (payload построен, 0 проблем), `preflight_host_loss` PASS, `preflight_permissions` PASS, `file-access` PASS |
| Native file access | Desktop/Documents/Downloads, Unicode, путь 420 символов, symlink, secret-denylist — PASS |
| Установленный продукт | `/health` 1.2.11, integrity ok, 32 таблицы, FK 0, 135 сообщений, 56 чатов, device `6413489d…` |

Расхождение с прошлым отчётом (было «1529 passed»): набор вырос на новые регрессии
(`test_127_lease_controller`, `test_127_native_tool_calls`, ещё несколько), и ушли 100 ложных
падений.

## 7. Деньги и инфраструктура

Баланс по показаниям провайдера:

| Время (UTC) | Баланс | Событие |
|---|---|---|
| 12:27 | 10.3674567369 | после пополнения владельцем |
| 12:47–13:46 | −2.0413 | Pod `cgkzyzs37qf979` (A100, $2.19/ч, 58.9 мин) — **оставлен прошлой сессией без присмотра**, терминирован первым действием этой сессии |
| 15:19 | 8.1717241286 | только storage |
| 15:34–16:12 | −0.6241 | Pod `mavemkdgle9j5h` (**L40S, $1.09/ч**, 38 мин) — живая приёмка |
| 16:46 | **7.4591249871** | 0 Pod |

Billing-леджер провайдера (9 декабря, 15 Pod): **$11.253889** GPU за сутки — это не «стоимость этой
сессии»; в прошлом отчёте фигурировало $8.682076, потому что сутки ещё начислялись. Проверять
диапазоны обязательно, суммы за разные окна не складывать.

Отдельно: запись по `mavemkdgle9j5h` в леджере пока показывает **13.4 мин / $0.244772**, тогда как
Pod жил 38 минут; списание догоняет с задержкой, поэтому баланс — источник истины, а леджер —
отчётность. Это расхождение зафиксировано, а не спрятано.

Storage: **$0.10 на том в сутки**, два тома → $0.20/сутки; 30-дневный итог **$7.126389**
(к текущему пополнению не относится).

Инфраструктура: уже существующий хост шлюза (`gateway.12testers.store`), новая платная
инфраструктура **не создавалась**. Секретов в репозитории нет: токен контроллера лежит в
`/etc/canalla-lease/env` (0600) и в `artifacts/private/` (gitignored).

Правило выбора: перед каждым созданием Pod читался каталог обоих размещений; 12:47 — единственная
доступная совместимая карта была A100 $2.19 (L40S отсутствовала), 15:34 — L40S $1.09, что и было
выбрано (`allocation` в `session-events.jsonl`). Ни разу не выбрана более дорогая карта при
наличии дешёвой.

## 8. Целостность продукта

- Установленная 1.2.11 не тронута: `/health`, stamp, alembic 0019, пользовательские данные и
  device identity на месте.
- 1.2.12 **не установлена** — намеренно (§9).
- Network Volumes `uwgeaie5b0`, `y92bt25ru8` не создавались и не удалялись.
- Модель, `LLM_CONTEXT_WINDOW=32768`, OrcaRouter и Tor-runtime не менялись.
- Тэг `v1.2.11` не перемещался; новых тэгов нет.
- В репозиторий не попали: `artifacts/private/*`, ключи, Credential Manager, БД, дампы.

## 9. Честные уровни зрелости

| Уровень | Статус | Почему |
|---|---|---|
| ENGINEERING_READY | **ПОДТВЕРЖДЁН** | 1598+262 зелёных, ruff чист, release gate 8/8, все P0-дефекты закрыты и покрыты тестами |
| NATIVE_READY | **НЕ ПОДТВЕРЖДЁН** | native-проверки, которые не требуют модели, пройдены (file access, permissions, host, backup), но Computer Use завершился PARTIAL |
| LIVE_READY | **НЕ ПОДТВЕРЖДЁН** | 4 сценария PASS, 2 PARTIAL, ключевые (repair, security, provisioning, long task, LEVEL 7, A26-destructive) не выполнены: GPU вне авторизованного потолка |
| PRE_ROLLOUT_READY | **НЕ ДОСТИГНУТ** | ⇒ 1.2.12 не установлена поверх 1.2.11 и не опубликована |
| NOT_RELEASED_VERIFIED | **СОХРАНЯЕТСЯ** | релиз не выпущен; это осознанное состояние, а не забывчивость |

Типизированный блокер: `gpu_capacity_unavailable`. В оба окна проверки единственной картой в
наличии был H100 80GB по **$4.39/ч** (secure) / $2.69 (community) — выше разрешённых $2.19, поэтому
не арендовалась. Community Cloud не включалась: это отдельное решение владельца, и включать её
молча ради дешёвого PASS запрещено политикой продукта.

## 10. Исправленные дефекты

1. **Планировщик не понимал родной диалект модели.** `<tool_call><function=…>` приходил в
   `message.content`; продукт считал 0 вызовов, отдавал разметку как ответ и завершал
   `tests_not_verified`. Теперь диалект парсится в настоящие tool calls (10 тестов + провайдерный
   тест через `MockTransport`).
2. **Переполнение planner-запроса.** 33 014 токенов при окне 32 768; оценка считала, что влезает.
   Теперь некалиброванная оценка консервативна (2 символа/токен), и запрос, который не влезает,
   отклоняется локально — без оплаченного 400.
3. **XLSX-вложение не читалось** (у сохранённого файла нет расширения, openpyxl угадывал формат по
   имени). Читается из файлового объекта; ошибка парсера теперь логируется с stderr.
4. **100 ложных падений тестов.** `test_127_pod_preflight` мутировал lru_cached `Settings`
   (`llm_provider=llamacpp` навсегда), и все последующие чат-ходы шли в реальный RunPod. Ожидания
   копируются; окружение, которое пишет packaging-тест, восстанавливается вокруг каждого теста.
5. **Host revive игнорировал устройство** (см. §4.1).
6. **Очередь сообщала 1.2.9** при установленной 1.2.11 — версии выводятся из источников.
7. **Драйвер терял оплаченную задачу** при обрыве SSE (`WinError 10054`): теперь обрыв потока не
   является вердиктом задачи, а задача дочитывается по своему id.
8. **Отсутствовала независимая остановка Pod** (A26) — реализована и развёрнута.

## 11. Git

Ветка `feature/canalla-1.2.7-overnight`, 19 коммитов за сессию, каждый запушен и сверен с remote
через `git ls-remote`:

```
97ed5b7 Record the 1.2.12 build, its signature and the updater manifest
138a1f3 Understand the model's native tool-call dialect and size the planner
fb59991 Stop a test from mutating the shared settings singleton
158b1a4 Isolate the process-wide environment a packaging test writes
f510778 Stop a Pod whose client is gone, from outside the desktop
273d6c4 Record the LIVE evidence from the first 1.2.12 session
02457f2 Read stored XLSX attachments from a file object
f216d89 Read CSV, JSON, YAML, source and XLSX attachments
7ca486d Re-run the native file-access policy on this host
4d74ec2 Prove a saved permission across a real restart
fbb8852 Make the create-Pod payload provable for free
2783889 Add a validated Gateway update publisher
8019862 Derive the queue's build scopes from their sources
9b11312 Hash user content, not only row counts
7668e67 Prove the staged model, not just its size
fa24154 Bind evidence to the request that created the task
bc8eb36 Let the token estimate follow the request
f6b0d81 Bind host revive to the task's own device
e686ffc State the exact head chain in the report   (старт сессии)
```

Исторические неверные доказательства (Tor/PDF с чужим task_id) сохранены как история и не
переписаны под PASS.

## 12. Что осталось и почему

| Осталось | Причина | Что нужно |
|---|---|---|
| A02/A10 repair, A11 security | `gpu_capacity_unavailable` | окно с 48 ГБ+ картой ≤ $2.19/ч |
| A15–A17 длинная задача (26 файлов подготовлены) | то же | то же |
| A21 provisioning | то же | то же |
| A24/A25 Pause/Stop/Resume, LEVEL 7 | то же | то же; драйвер `pause_level7.py` готов, проверяет и один и тот же pod_id |
| A26 разрушительная половина | то же | Pod + убийство локального контура |
| A06 Tor content goal | страница-цель отдавала 404 | повтор с достижимой целью |
| A09 Computer Use | диалог сохранения не завершён | продуктовый разбор save-dialog; сейчас это PARTIAL |
| A28 native rollback | требует установки 1.2.12 | после PRE_ROLLOUT_READY |
| A31 публикация фида | релиз не принят | после PRE_ROLLOUT_READY: `publish-gateway-update.py --apply --current-version 1.2.11` |

Ни один из этих пунктов не помечен PASS. `next: none ready` в очереди означает «нет неначатых
задач», а не «работа кончилась»: 11 задач в состоянии TESTING ждут GPU или решения владельца.

## 13. Воспроизведение

```bash
# тесты
cd apps/backend && .venv/Scripts/python.exe -m pytest -q          # 1598 passed, 4 skipped
cd apps/gateway && ../backend/.venv/Scripts/python.exe -m pytest -q  # 262 passed
cd apps/backend && .venv/Scripts/python.exe -m ruff check app tests

# независимый контроллер аренды
python scripts/canalla-lease-watchdog.py --self-test
python artifacts/acceptance-127/live/a26-controller-free.py        # живая проверка, $0
ssh distance 'systemctl is-active canalla-lease-watchdog.service; curl -s 127.0.0.1:8077/health'

# артефакт
python scripts/release-gate.py verify-artifact \
  --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.12_x64-setup.exe" \
  --expect-commit 138a1f34eb8985480f912fed2b4e7602f0dd0362

# updater (без публикации)
python scripts/publish-gateway-update.py --installer "<exe>" --signature "<exe>.sig" \
  --version 1.2.12 --notes-file artifacts/release-notes-1.2.12.md --dry-run

# LIVE-сценарии готовы и ждут GPU
python artifacts/acceptance-127/live/capacity_retry.py --minutes 10
python artifacts/acceptance-127/live/product_backend.py start
python artifacts/acceptance-127/live/product_task.py --prompt "<сценарий>" --out stage.json
python artifacts/acceptance-127/live/verify_workspaces.py repair|long|security
```

## 14. Индекс доказательств

Все файлы — в `artifacts/acceptance-127/live/` (коммит `97ed5b7`):

- `stage-s1-smoke.json` — реальный inference
- `stage-s2-computer.json` — Computer Use из журнала задачи (44 window_inspect, 13 window_act)
- `stage-s4-repair.json` — воспроизведение дефекта planner/XML
- `compaction-completed-1.2.12.json`, `host-loss-completed-1.2.12.json`,
  `research-live-1.2.12.json`, `attachments-completed-1.2.12.json`, `tor-search-1.2.12.json`
- `a26-controller-free.json`, `a26-lease-keepalive.json`, `deploy/canalla-lease/*`
- `billing-ledger.json` — по-Pod леджер провайдера
- `preservation-inventory-1.2.11.json` — инвентарь установленной версии с digest
- `updater-manifest-dryrun.json`, `build-release-1.2.12.log`, `preflight-*.json`,
  `file-access.json`, `capacity-probe.json`, `capacity-retry.json`
- `live-1.2.12-journal.json` — финансовый журнал запуска (открыт до создания Pod)

## 15. Правило отчёта

Этот отчёт создан без запроса подтверждения у владельца — по правилу репозитория
(`AGENTS.md` → Reporting). Наблюдаемые данные не повышены: `BLOCKED_EXTERNAL`, `PARTIAL` и
`NOT_VERIFIED` остались такими, какие есть; ни один блокер не опущен; секретов нет (хэши, id ключа
и пути — можно).

## 16. Вывод

Продукт стал **чище и честнее**: найдены и закрыты четыре дефекта, два из которых ломали саму
приёмку, а не пользователя; независимая остановка оплаченного Pod впервые существует и проверена
на живом provider API; сборка 1.2.12 проходит строгий гейт и подписана; тесты зелёные целиком.

Продукт **не завершён**: ключевые model-driven сценарии не выполнены, и причина внешняя —
на рынке не было карты в разрешённом потолке. Поэтому 1.2.12 не установлена и не опубликована.
Продолжение стоит одного окна с GPU: сценарии подготовлены, драйверы проверены, дефекты, которые
съедали прошлые окна, устранены.
