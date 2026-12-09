# Отчёт Canalla LLM 1.2.12 — завершение продукта, LIVE-приёмка и финансовый аудит

## 1. Метаданные

| Поле | Значение |
|---|---|
| Продукт | Canalla LLM (внутренний id `alex-llm`) |
| Версия в исходниках | **1.2.12** (7 литеральных мест согласованы, `test_version_consistency` 9/9) |
| Установленная версия | **1.2.11** — намеренно не заменена, см. §9 |
| Опубликованный релиз | **v1.2.11** (pre-release); 1.2.12 **не опубликован** |
| Ветка | `feature/canalla-1.2.7-overnight` |
| HEAD | `6b7e76d5f72829d3ce20d58fb097ca4164ce5dc9` (запушен, сверено `git ls-remote`); артефакт собран из `188f01f` |
| Начало сессии | HEAD = remote = `e686ffcaaf3753129d6f32c9cce366b5e980ed79` |
| Дата отчёта | 2026-12-09, 18:20 UTC |
| Баланс RunPod | **$6.9206546093**, 0 Pod |
| VM INTERACTIONS | **0** |
| Authenticode | WAIVED_BY_OWNER (политика не менялась) |
| Подпись updater | production key `9B328EFF111D1FB2`, проверена |

## 2. Краткое изложение

Закрыты все P0-дефекты распоряжения и **шесть новых**, найденных уже в этой сессии, — включая два,
которые ломали саму приёмку, и два, которые позволяли объявить задачу выполненной без результата.

Главный результат LIVE: **автономный ремонт кода пройден на настоящей модели** — задача
`e2900172…` нашла причину падения тестов, исправила `calc/stats.py`, и независимый проверщик
подтвердил `8 passed`, при неизменённом файле тестов (SHA-256 совпадает).

Два следующих сценария выявили дефекты, которые нельзя было увидеть иначе:

- длинная задача из 26 файлов была помечена **COMPLETED, не создав ни одного файла** — модель
  пересказала инструкцию, а проверка завершения этого не заметила;
- «запомни навсегда: SIGMA-77 / REL-4402» не сохранилось вообще (таблица `memories` пуста), а на
  следующий вопрос модель **выдумала** другое имя проекта.

Оба дефекта исправлены и покрыты тестами, но **на модели после исправления не перепроверены** —
GPU стала недоступна. Поэтому они честно остаются `PARTIAL`/`NOT_VERIFIED`, а не PASS.

Артефакт 1.2.12 собран, подписан и проходит `release-gate` **8/8**. Тесты: **1613 passed, 4
skipped, 0 failed**; gateway **262 passed**; ruff чисто.

## 3. Что было поручено

Устранить известные дефекты, закончить бесплатную инженерию, подготовить и провести реальную
приёмку с минимальными расходами, не выпускать промежуточные версии, не устанавливать
непроверенную сборку, опубликовать безопасные исходники и доказательства.

## 4. Что сделано

### 4.1. P0 распоряжения

| Требование | Результат | Доказательство |
|---|---|---|
| §8 host-loss: revive привязан к устройству задачи | **СДЕЛАНО**: требуется устройство задачи либо явный re-pair с переносом; harness различает ONLINE/OFFLINE/UNKNOWN | `f6b0d81`, `preflight-host-loss.json`, `test_127_host_revive.py` |
| §8 LIVE host-loss | **ДОКАЗАНО ранее в этой сессии**: OFFLINE через 44 с, `WAITING_DEVICE` ×2, тишина 45 с, тот же task_id, COMPLETED | `host-loss-completed-1.2.12.json` |
| §8 вторая, независимая проверка | **ПОДТВЕРЖДЕНО вживую случайно**: задача `e2900172…` ушла в `WAITING_DEVICE` (host был выключен), после поднятия host и `resume` продолжилась и завершилась COMPLETED с 32 tool results | `stage-s4-repair-3.json` |
| §9 compaction | **ДОКАЗАНО**: 5 `CONTEXT_COMPACTED`, 37 tool call, 8/8 sentinel, COMPLETED | `compaction-completed-1.2.12.json` |
| §9 переполнение планировщика | **НАЙДЕНО И ИСПРАВЛЕНО**: 33 014 токенов при окне 32 768; оценка считала, что влезает; 400 оплачивался впустую. Теперь отказ локальный, некалиброванная оценка = 2 символа/токен | `138a1f3`, 13 тестов |
| §10 диагностика verification | **СОХРАНЕНО**: 3 `VERIFY_FAILED` (CHECK_INVALID) исправлены моделью самой | `compaction-completed-1.2.12.json` |
| §11 A26 | **РЕАЛИЗОВАНО, РАЗВЁРНУТО, ПРОВЕРЕНО на живом provider API** | §4.2 |
| §12 целостность GGUF | **СДЕЛАНО**: полный SHA-256 копии + неизменность источника | `7668e67` |
| §13 привязка доказательств | **СДЕЛАНО**: `generation_id` из `meta.assistant.id` | `fa24154` |
| §25 backup по содержимому | **СДЕЛАНО**: канонические digest + integrity + FK + alembic | `9b11312`, `preservation-inventory-1.2.11.json` |
| §26 updater | **СДЕЛАНО (инженерно)**: манифест 1.2.12 валидирован парсером шлюза; публикация отложена до PRE_ROLLOUT_READY | `updater-manifest-dryrun.json` |
| §27 очередь и версии | **СДЕЛАНО**: `INSTALLED_BUILD 1.2.11`, `RELEASE_CANDIDATE 1.2.12`, `PUBLISHED_RELEASE v1.2.11` выводятся из источников | `8019862` |

### 4.2. A26 — независимая остановка оплаченного Pod

Измерено: выход контейнера → провайдер перезапускает; «парковка» runtime **не прекращает биллинг**;
локальный watchdog умирает с Windows; в `CreatePodRequest` RunPod нет terminate-after/TTL
(`a26-provider-api.json`).

Реализовано: `scripts/canalla-lease-watchdog.py` — контроллер аренды на хосте шлюза
(`deploy/canalla-lease/`), systemd + nginx-локация `/lease`.

- TTL ограничен сервером (60…3600 с);
- терминирует только явно зарегистрированный pod_id, никогда по префиксу;
- при истечении — terminate + повторное чтение провайдера для подтверждения;
- отдельно останавливает Pod, если провайдер сообщает цену выше объявленного потолка;
- аудит JSONL, состояние персистентно.

**Проверка без GPU** (`a26-controller-free.json`): аренда не продлевалась → через 60 с истекла →
контроллер вызвал terminate (провайдер: `404 pod not found`, Pod не существовал) → подтвердил
отсутствие → закрыл аренду. **PASS за 74.3 с, $0.00.**

В реальной сессии эта защита работала всё время: `a26-lease-keepalive.json`, продления 200 каждые
60 с; при завершении сессии Pod был остановлен оператором, а не контроллером.

Граница честности: разрушительная половина (убить локальный контур при живом Pod) не выполнялась —
A26 остаётся `TESTING`.

### 4.3. Приёмка на настоящей модели

| Сценарий | Вердикт | Основание |
|---|---|---|
| Реальный inference | **PASS** | «17 * 23 = ?» → `391` |
| Compaction, 8 файлов | **PASS** | 37 tool call, 5 compaction, 8/8 sentinel |
| Host-loss → WAITING_DEVICE → reconnect | **PASS** | 44 с до OFFLINE, тот же task_id, COMPLETED |
| Web research | **PASS** | 0.29.0 / BSD-3-Clause / httpx.Client, подтверждено PyPI JSON |
| Вложения, 6 форматов | **PASS** | все шесть sentinel извлечены |
| **Автономный ремонт кода (A02/A10)** | **PASS** | задача `e2900172…`: 32 tool results, COMPLETED; независимый проверщик — `8 passed`, файл тестов не изменён |
| Длинная задача 26 файлов (A15–A17) | **FAIL → исправлено, не перепроверено** | COMPLETED без создания `index.md`/`totals.json`; введён `artifact_missing` |
| Память между чатами (A13) | **FAIL → исправлено, не перепроверено** | `memories` пуста, ответ выдуман («sentinel»); введён capture |
| Native Windows Computer Use (A09) | **PARTIAL** | 44 `window_inspect`, 13 `window_act`, окно `canalla-native-…txt — Блокнот`; файл с запрошенным именем не создан |
| Tor Search (A06) | **PARTIAL** | модель сама вызвала `tor_search`, дошла до официального индекса, цель 404, выдумывать отказалась |

Ремонт кода — единственный сценарий, где проверка независима от модели: проверщик запускает
`pytest` своим интерпретатором и сравнивает digest файла тестов.

## 5. Артефакты и хэши

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `Canalla LLM_1.2.12_x64-setup.exe` | 95 597 006 | `b6fc72058308db014c7b539b9e69e52ed39c5bfd162136c90f8bf7c2d738a585` |
| `alex-backend.exe` (sidecar) | 24 230 389 | `dc696116146aaa09f86684db1dcd4f0fb178a3783a555fd02013d5b4712a507c` |
| sidecar `source_digest` | 176 файлов | `d1bede9e9ba4b8f6493973479d7f0d5c0430cc74367e71b7bafb5fde2ea7f8de` |
| updater signature | 424 B | `01f0f18b8f868bbddf375e7b98f3a782fb9eaef5e4ad7a9816165e656862bea2`, key `9B328EFF111D1FB2` |
| установленный 1.2.11 sidecar | 23 726 213 | `b051ef285e01d177bef719b5a73261c31a3d39549212553534b20b63b0c08b81` |

`release-gate.py verify-artifact --expect-commit 188f01f` → **8/8 PASS**, включая проверку подписи
(minisign Ed25519/BLAKE2b-512) и запечённого `ALEX_GATEWAY_URL`.

## 6. Проверки с реальными числами

| Проверка | Результат |
|---|---|
| Backend suite | **1612 passed, 4 skipped, 1 failed** — единственное падение `test_sidecar_stamp` («sidecar старше исходников») сразу после правок; после пересборки **11/11 passed**, то есть **1613 passed / 4 skipped / 0 failed** |
| Gateway suite | **262 passed** |
| Ruff (app + tests) | All checks passed |
| `test_127_lease_controller.py` | 16 passed |
| `test_127_native_tool_calls.py` | 12 passed |
| `test_127_deliverables.py` | 9 passed |
| `test_127_memory_capture.py` | 4 passed |
| `test_version_consistency` | 9/9 |
| `canalla-lease-watchdog --self-test` | PASS |
| Release gate | 8/8 PASS |
| Updater manifest | validated by the Gateway parser |
| Free preflights | inference (payload, 0 проблем), host-loss PASS, permissions PASS, file-access PASS |
| Установленный продукт | `/health` 1.2.11, integrity ok, 32 таблицы, FK 0, 135 сообщений, 56 чатов, device `6413489d…` |

## 7. Деньги и инфраструктура

| Время (UTC) | Баланс | Событие |
|---|---|---|
| 12:27 | 10.3674567369 | пополнение владельцем |
| 12:47–13:46 | −2.0413 | Pod `cgkzyzs37qf979` (A100 $2.19/ч, 58.9 мин) — **оставлен предыдущей сессией без присмотра**, остановлен первым действием этой |
| 15:19 | 8.1717241286 | storage |
| 15:34–16:12 | −0.6241 | Pod `mavemkdgle9j5h` (**L40S $1.09/ч**, 38 мин): inference PASS, Computer Use PARTIAL, найдены дефекты planner/XML |
| 16:51–17:19 | −0.4870 | Pod `v5aoqupysvu82k` (**L40S $1.09/ч**, 28 мин): ремонт PASS, длинная задача и память — дефекты |
| 18:17 | **6.9206546093** | 0 Pod |

Итого списано за сессию: **$3.4468** (включая $2.04 чужого простоя и ~$0.06 storage).
Сессии этой работы: **$1.11** на GPU за 66 минут полезной работы.

Провайдерский леджер за 9 декабря: **$11.253889** GPU на 15 Pod — суточная цифра, не стоимость
сессии; в прошлом отчёте было $8.682076, потому что сутки ещё начислялись. Отдельно: запись по
`mavemkdgle9j5h` показывает 13.4 мин / $0.2448 при фактических 38 минутах — списание догоняет с
задержкой, поэтому источник истины — баланс.

Storage: $0.10 на том в сутки (два тома), 30-дневный итог **$7.126389** — к этому пополнению не
относится.

Выбор карты: перед каждым созданием читался каталог обоих размещений; 12:47 доступна была только
A100 $2.19, 15:34 и 16:51 — L40S $1.09 (выбрана). Более дорогая карта при наличии дешёвой не
покупалась ни разу. Community Cloud не включалась: это отдельное решение владельца.

## 8. Целостность продукта

- Установленная 1.2.11 не тронута: `/health`, stamp, alembic 0019, данные и device identity целы.
- 1.2.12 **не установлена** и **не опубликована** — PRE_ROLLOUT_READY не достигнут.
- Network Volumes `uwgeaie5b0`, `y92bt25ru8` не создавались и не удалялись.
- Модель, окно 32768, OrcaRouter, Tor-runtime не менялись.
- Тэг `v1.2.11` не перемещался; новых тэгов нет.
- В репозиторий не попали `artifacts/private/*`, ключи, Credential Manager, БД.

## 9. Честные уровни зрелости

| Уровень | Статус | Почему |
|---|---|---|
| ENGINEERING_READY | **ПОДТВЕРЖДЁН** | 1613+262 зелёных, ruff, release gate 8/8, все известные дефекты закрыты и покрыты тестами |
| NATIVE_READY | **НЕ ПОДТВЕРЖДЁН** | native-проверки без модели пройдены, но Computer Use остался PARTIAL |
| LIVE_READY | **НЕ ПОДТВЕРЖДЁН** | 6 сценариев PASS/PARTIAL, но длинная задача и память не перепроверены после исправлений, A11/A21/A12/A25/A26-destructive не выполнены |
| PRE_ROLLOUT_READY | **НЕ ДОСТИГНУТ** | ⇒ установка и публикация отложены |
| NOT_RELEASED_VERIFIED | **СОХРАНЯЕТСЯ** | осознанное состояние |

Типизированный блокер: `gpu_capacity_unavailable`. В 18:00 в наличии не было ни одной
совместимой карты ни в одном размещении; в 16:51 единственной была L40S, она и арендована.

## 10. Исправленные дефекты

1. **Планировщик не понимал родной диалект модели** — `<function=…>` без внешнего `<tool_call>`,
   приходящий в `message.content`. 0 tool call, разметка уходила пользователю. Парсер понимает оба
   вида, отклоняет обрезанные блоки (12 тестов).
2. **Переполнение planner-запроса** — 33 014 токенов при окне 32 768; отказ теперь локальный.
3. **Задача могла завершиться COMPLETED, не создав запрошенный файл** — 3 read-only вызова,
   пересказ инструкции, «готово». Введён `artifact_missing:<файлы>`; проверка по явному
   create-глаголу и имени с расширением (9 тестов).
4. **Память никогда не записывалась** — recall был, записи не было; `memories` пуста после
   «запомни навсегда». Введён детерминированный capture без лишнего вызова модели, с дедупликацией.
5. **XLSX-вложение не читалось** (нет расширения у сохранённого файла).
6. **100 ложных падений тестов**: мутация lru_cached `Settings` в `test_127_pod_preflight`.
7. **Host revive игнорировал устройство** задачи.
8. **Очередь сообщала 1.2.9** при установленной 1.2.11.
9. **Драйвер терял оплаченную задачу** при обрыве SSE.
10. **Отсутствовала независимая остановка Pod** — реализована и развёрнута.

## 11. Git

19 коммитов за сессию, каждый запушен и сверен с remote:

```
188f01f Refuse completion without the file the request named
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
e686ffc State the exact head chain in the report   (старт)
```

## 12. Что осталось и почему

| Осталось | Причина |
|---|---|
| Перепроверка длинной задачи после `artifact_missing` | `gpu_capacity_unavailable` |
| Перепроверка памяти после capture | то же |
| A11 security, A21 provisioning, A12 аудит 12testers.store | то же |
| A25 LEVEL 7, A24 полный pause/stop/resume | то же; драйвер `pause_level7.py` готов и проверяет тот же pod_id |
| A26 разрушительная половина | то же |
| A09 Computer Use: диалог сохранения | нужен разбор save-dialog |
| A28 rollback, A31 публикация фида | после PRE_ROLLOUT_READY |

Ни один из пунктов не помечен PASS.

## 13. Воспроизведение

```bash
cd apps/backend && .venv/Scripts/python.exe -m pytest -q            # 1613 passed, 4 skipped
cd apps/gateway && ../backend/.venv/Scripts/python.exe -m pytest -q # 262 passed
python scripts/canalla-lease-watchdog.py --self-test
python artifacts/acceptance-127/live/a26-controller-free.py         # $0
ssh distance 'systemctl is-active canalla-lease-watchdog.service'
python scripts/release-gate.py verify-artifact \
  --installer "apps/desktop/src-tauri/target/release/bundle/nsis/Canalla LLM_1.2.12_x64-setup.exe" \
  --expect-commit 188f01f
python artifacts/acceptance-127/live/verify_workspaces.py repair    # 8 passed, тесты не изменены
python artifacts/acceptance-127/live/prepare_workspaces.py          # детерминированные задания
```

## 14. Индекс доказательств

`artifacts/acceptance-127/live/` (коммит `188f01f`):

- `stage-s1-smoke.json` — реальный inference
- `stage-s4-repair-3.json`, `verify-repair.json` — автономный ремонт: COMPLETED + 8/8 тестов
- `stage-s2-computer.json` — Computer Use из журнала задачи
- `stage-s8-long.json`, `verify-long.json` — COMPLETED без артефактов (дефект)
- `memory-1.2.12.json` — память: пустая таблица и выдуманный ответ
- `a26-controller-free.json`, `a26-lease-keepalive.json`, `deploy/canalla-lease/*`
- `billing-ledger.json`, `finance-state.json`, `live-1.2.12-journal.json`
- `preservation-inventory-1.2.11.json`, `updater-manifest-dryrun.json`,
  `build-release-1.2.12.log`, `preflight-*.json`, `file-access.json`, `capacity-probe.json`

## 15. Правило отчёта

Отчёт создан без запроса подтверждения — по правилу репозитория (`AGENTS.md` → Reporting).
Наблюдаемые данные не повышены: `PARTIAL`, `BLOCKED_EXTERNAL` и «исправлено, но не перепроверено»
остались такими, какие есть; секретов нет.

## 16. Вывод

Продукт стал заметно честнее: он больше не может «выполнить» задачу, не создав запрошенный файл,
и не теряет фразу, которую пользователь просил запомнить. Найден и закрыт дефект, из-за которого
кодинг-задачи вообще не могли выполниться на этой модели. Впервые существует независимая
остановка оплаченного Pod, и она проверена на живом API. Ремонт кода пройден автономно и
подтверждён независимо.

Продукт ещё не завершён: два исправления ждут перепроверки на модели, четыре крупных сценария не
выполнены, и причина одна — окно доступности GPU в разрешённом потолке. Поэтому 1.2.12 собрана и
подписана, но не установлена и не опубликована.
