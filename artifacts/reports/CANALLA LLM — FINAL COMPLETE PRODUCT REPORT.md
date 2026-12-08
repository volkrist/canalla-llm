# CANALLA LLM — FINAL COMPLETE PRODUCT REPORT

**Дата:** 2026-12-08 · **Установлено:** 1.2.9 · **Ветка:** `feature/canalla-1.2.7-overnight` ·
**HEAD:** `7fce5fb` · **Тег:** `v1.2.9` (коммит `760c157`)

## 1. Резюме понятным языком

- **Установлена 1.2.9.** `/health` отвечает `1.2.9`, sidecar `d6e2896e…`, desktop `1db9e617…`,
  данные сохранены.
- **Что исправлено в этот раз:** поиск официальной документации (Python 3.13 release notes больше
  не даёт пустой результат) и независимая от Windows защита GPU: аренда живёт внутри Pod.
- **Что теперь умеет:** находить официальные документы при пустой выдаче общего поиска; Pod
  завершает себя сам, если heartbeat прекратился.
- **Реальные поручения:** три поисковых сценария выполнены реальной сетью (3/3). Новых
  model-driven LIVE-задач нет: провайдер не дал GPU.
- **Проблемы остаются:** Tor через продукт, native GUI, вложения моделью, compaction, длинная
  задача, provisioning, Pause/Stop, аудит, updater.
- **Почему:** у RunPod в обоих авторизованных ДЦ нет stock ни для одной карты 48 ГБ+
  (`availability: NONE`, 4 проверки по 30 с). Это не деньги: баланс `$1.3101425703`.
- **Автообновление:** feed не содержит 1.2.9 (204 для 1.2.7, 1.2.6 для 1.0.0).
- **Потрачено:** новых Pod не создавалось; баланс уменьшился только на хранение.

## 2. Исправленные функции

### 2.1. Web Search: официальный источник вместо пустого ответа

- **Симптом:** запрос «Python 3.13 release notes» → `no_relevant_results`.
- **Причина:** общий провайдер не возвращал релевантных хитов, а цепочка не имела пути к
  официальной странице.
- **Код:** `apps/backend/app/tools/search/chain.py` — `official_candidates()`, fallback в
  `free_search()` (`retrieval: "official"`, `provider: "official-docs"`).
- **Поведение после:** ссылка на `docs.python.org/3.13/whatsnew/3.13.html` попадает в источники;
  агент обязан её прочитать, ссылка не считается фактом.
- **Проверено:** `search_probe.py` реальной сетью — Python 3.13, FastAPI, NVD: **3/3**.
- **Тесты:** `tests/test_free_search.py` — новый тест официального fallback + отдельный тест
  «неизвестная тема не выдумывает источник».

### 2.2. Независимый GPU lifecycle: аренда внутри Pod

- **Симптом:** при сне/выключении Windows Pod продолжал тарифицироваться.
- **Причина:** watchdog был локальным процессом на Windows.
- **Код:**
  - `apps/backend/app/compute/remote_runtime.py` — heartbeat-сервер на отдельном порту и выход
    контейнера при истечении аренды (`ALEX_LEASE_TIMEOUT`);
  - `apps/backend/app/compute/lease.py` — клиентский refresher, один на Pod;
  - `runpod_api.py` — публикует порт 9001 и передаёт настройки;
  - `controller.py` — запускает heartbeat только для своего Pod.
- **Поведение после:** нет heartbeat → Pod завершается сам, без локального компьютера. Краткий
  restart обновляет аренду и не убивает Pod; LEVEL 7 совместим.
- **Проверено:** 4 unit-теста (арифметика, реальный HTTP heartbeat, истечение, single-flight).
- **Не проверено:** реальный Pod — провайдер не дал capacity; статус `PARTIAL`, не PASS.

### 2.3. Подпись и сборка (предыдущий этап, сохранено)

`tauri signer` теперь получает аргументы массивом и абсолютный путь; подпись production-ключом
`9B328EFF111D1FB2` проверена. Tor runtime переиспользуется только при совпадении каждого файла с
пином.

## 3. Реальные задачи

| Сценарий | Модель | Build | Результат |
|---|---|---|---|
| Python 3.13 release notes | нет модели (search layer) | source `7fce5fb` | PASS, официальная страница прочитана |
| FastAPI release | нет модели | `7fce5fb` | PASS, GitHub release page |
| NVD advisory | нет модели | `7fce5fb` | PASS, CVE-2026-44431 |
| Pod lease | нет модели | `7fce5fb` | не запущен: `no_selectable_gpu` в US-TX-3 и US-MO-1 |

Model-driven LIVE (research/repair/security/computer/memory/LEVEL 7) относится к 1.2.8
(`a3c00aa`) и сохранён с исходной build identity; на 1.2.9 он `NOT_TESTED`.

## 4. Скриншоты

В этой сессии новых скриншотов не создавалось (LIVE не запускался). Существующие безопасные
скриншоты previous acceptance остаются в `artifacts/acceptance-127/live/shots/`; они не выдаются
за доказательство новой сборки.

## 5. Архитектура

Desktop (Tauri) → backend (FastAPI, sidecar) → orchestrator/planner/executor → tools
(files/python/git/web/tor/gui) → evidence ledger/verifier → compaction/memory. Compute:
direct-режим управляет Pod через `RunPodAPI`; внутри Pod `remote_runtime.py` держит gateway,
llama.cpp и **аренду**. Gateway (server) — альтернативный control plane. Обновления — Tauri
updater + minisign; GitHub Release хранит installer/`.sig`/manifest.

## 6. Матрица A01–A33 (установленная 1.2.9)

**11 PASS, 8 PARTIAL, 14 NOT_TESTED.** Источник: `artifacts/acceptance-127/live/gate-current.json`.

| Статус | Критерии |
|---|---|
| PASS (11) | A01, A04, A05, A18, A22, A27, A28, A29, A30, A32, A33 |
| PARTIAL (8) | A12, A15, A16, A17, A19, A24, A26, A31 |
| NOT_TESTED (14) | A02, A03, A06, A07, A08, A09, A10, A11, A13, A14, A20, A21, A23, A25 |

- A26: механизм реализован и покрыт тестами, LIVE на Pod не выполнен → `PARTIAL`.
- A15–A17: артефакт `long-task-e2e.json` — `SCRIPTED`, не model-driven → `PARTIAL`.
- A02/A03/A08/A10/A11/A13/A25: доказательства принадлежат 1.2.8 → `NOT_TESTED` для 1.2.9.
- A31: GitHub-часть PASS, updater feed/flow — нет.

## 7. Финансы RunPod

| | |
|---|---|
| Баланс | `$1.3101425703` (2026-12-08T11:17:41Z) |
| Pod | 0 |
| GPU в этой сессии | не создавался |
| Capacity | `availability: NONE` для всех 48 ГБ+ в US-TX-3 и US-MO-1 |
| Причина отказа | провайдер, не деньги; потолок `$2.19` покрывал карты |
| Тома | `y92bt25ru8`, `uwgeaie5b0` сохранены |

## 8. GitHub

- HEAD `7fce5fb`; продуктовый коммит установленной 1.2.9 `760c157` (тег `v1.2.9`).
- `ec66373` — search + in-Pod lease; `081b612` — установка/публикация 1.2.9.
- Release: https://github.com/volkrist/canalla-llm/releases/tag/v1.2.9 — installer, `.sig`,
  SHA256SUMS, manifest, notes; скачивание проверено.
- Updater: не содержит 1.2.9.

## 9. Установленный продукт

Версия 1.2.9; путь `%LOCALAPPDATA%\Programs\Canalla LLM\`; desktop
`1db9e617…`, sidecar `d6e2896e…`, installer `47d7e3db…`; alembic `0019`; данные сохранены
(`content_mismatch=[]`); `/health` ok. Реальный smoke новой сборки не проводился (LIVE-блокер).

## 10. Что реально умеет Canalla

Проверено: программирование/repair/security/браузерный computer use/память/LEVEL 7 — на 1.2.8;
поиск официальной документации — на текущем коде; backup/restore/migration, rollback, cleanup,
история 1000+ событий, вложения (панель), identity установленного EXE.

## 11. Оставшиеся проблемы (типизировано)

| Пункт | Тип | Причина |
|---|---|---|
| A02/A03/A08/A10/A11/A13/A25 на 1.2.9 | `TEST_NOT_RUN` | нет GPU capacity |
| A06/A07 Tor | `IMPLEMENTATION_MISSING` | нет product-path/browser артефакта |
| A09 native GUI | `IMPLEMENTATION_MISSING` | нет native-GUI артефакта |
| A14/A15–A17 | `TEST_NOT_RUN` | нет model-driven длинной задачи |
| A20/A21/A23 | `IMPLEMENTATION_MISSING` | обработчики есть, испытаний нет |
| A24 | `TEST_NOT_RUN` | пользовательский Pause/Stop не проверен |
| A26 | `TEST_NOT_RUN` | Pod не создан: `EXTERNAL_SERVICE_UNAVAILABLE` |
| A31 updater | `EXTERNAL_ACCESS_BLOCKED` | feed на Gateway, нет серверного доступа |
| A12 | `TEST_FAILED`/`PARTIAL` | model-driven аудит STOPPED ранее |

## 12. Независимая проверяемость

- Гейт: `artifacts/acceptance-127/live/gate-current.json`.
- Поиск: `search-live.json` + `search_probe.py`.
- Аренда: `tests/test_127_lease_watchdog.py`, `capacity-1.2.9.json`, `lease_live_test.py`.
- Установка: `rollout-apply-1.2.9.json`, `exe-identity-1.2.9.json`.
- Публикация: `publication-1.2.9.json`, `release-1.2.9/SHA256SUMS`.
- Состояние: `artifacts/agent-state.json` (`scripts/agent_state.py --validate`).

**Полная приёмка не достигнута.** Отчёт не заменяет незавершённые испытания и не объявляет их
выполненными.
