# CANALLA LLM — FINAL COMPLETE PRODUCT AND EXECUTION REPORT

**Дата отчёта:** 2026-12-09 (UTC)
**Ветка:** `feature/canalla-1.2.7-overnight`
**Исходный HEAD на старте:** `dcb7703c26d0c9eaf0a3cbd5526fe8b7a4c2aba0`
**HEAD после инженерной работы:** `9b4221149ca6eb44ba7dd015b8f6c7176712a819`
**Коммит с отчётом и первичными доказательствами:** `0c5cb2a`
**Продуктовый коммит установленной 1.2.9:** `760c15720df536cc8e1e4caac5fd817f358c6ba3`
**Установленная версия:** Canalla LLM 1.2.9 — **не содержит** изменений этой сессии
**Исполнитель:** Zed coding agent, текущая сессия; программного исполнителя агентных циклов на машине нет
**Денежный итог:** баланс RunPod **−0.0767192313 USD**, активных Pod **0**

---

## 1. Резюме для владельца

Простым языком:

1. **Установлена версия 1.2.9.** Она работает, health отвечает `ok`, Tor и Computer показывают «Готово», Web — «Настроено», AI — «Недоступно» (нет GPU/денег). Скриншот установленного продукта — в разделе 13.
2. **Исходный код ушёл вперёд установленной 1.2.9.** В этой сессии исправлены реальные дефекты, которых в установленном бинарнике нет. Версия 1.2.10 **не собиралась и не устанавливалась**: в рабочей копии нет Rust/cargo и сборочного каталога Desktop, а без этого нельзя собрать установщик. Это зафиксировано в `agent-state.json` как `source_ahead_of_installed: true`.
3. **Что реально исправлено и проверено бесплатно:**
   - watchdog аренды GPU: сердцебиение теперь авторизовано токеном конкретной сессии, повреждённый/отсутствующий файл аренды считается истёкшим, запись атомарная, аренда проверяется не только в `ready`, но и во время загрузки модели. 20 unit-тестов.
   - Tor: настоящий managed-демон из установленного продукта, проверенная цепь SOCKS5h, `IsTor=true`, HTTPS-страница, поиск через `TorSearchProvider` (5 onion-результатов), и **настоящий Tor Browser 15.0.22** — запуск, две навигации, скриншот, закрытие всех PID, повторный запуск. Это закрывает A05, A06, A07.
   - Native Windows Computer Use: настоящий Notepad, поиск окна и редактора через UI Automation, запись текста, чтение, сохранение через меню «Файл → Сохранить», закрытие, точное содержимое файла, повторное открытие. Исправлены три дефекта моста: ANSI-чтение аргументов, ненадёжный `Ctrl+S` и отсутствие `list_elements`. Native-половина A09/WM-07 проверена.
   - Постоянные разрешения: категория «установка доверенных инструментов» больше не спрашивает каждый пакет; режим `all_user_files` получил стабильный ключ workspace, из-за отсутствия которого сохранённые правила не применялись.
   - Файловый доступ: реальные Desktop/Documents/Downloads, Unicode и пробелы, путь 420 символов, symlink, запрет секретных путей; режимы `workspace`/`all_user_files` различаются корректно.
   - Смешивание сборок: в `agent-state.json` и gate введены раздельные `INSTALLED_BUILD`, `SOURCE_HEAD`, `STAGING_BUILD`, `RELEASE_CANDIDATE`, `PUBLISHED_RELEASE`; gate сравнивает on-disk installer/sidecar/source с release manifest.
   - Gateway: найден и исправлен регресс — `create_pod` читал настройки, которых нет в `GatewaySettings`, из-за чего любой shared-mode create превращался в `create_unknown`. Gateway-набор: 262 passed.
4. **Что не удалось и почему:**
   - **LIVE-задачи с настоящей Qwen не выполнены.** Три оплаченных Pod (L40S $1.09/ч, A100-SXM $2.19/ч, A100-PCIe $2.09/ч) за 900 секунд каждый не дошли до `/v1/models ready`. Баланс закончился и стал отрицательным; Pod исчез до чтения логов. Причина не установлена — это `TEST_NOT_RUN`/`UNKNOWN`, а не PASS.
   - **Автоматическое обновление не работает.** Живой feed `https://gateway.12testers.store/updates/latest` отвечает `204` и для 1.2.8, и для 1.2.9. Установщик по адресу Gateway `/downloads/...` отвечает `404`. GitHub переименовал asset `Canalla LLM_...` в `Canalla.LLM_...`, поэтому minisign-подпись не привязывается к имени файла. Валидный manifest 1.2.9 собран и принят загрузчиком Gateway, но для публикации нужен доступ оператора к Gateway-хосту.
   - **Финальный релиз 1.2.10 не собран:** нет Rust/cargo, нет `.venv`/PyInstaller-сборки Desktop в этой рабочей копии, нет денег на обязательные LIVE-регрессии.
5. **Деньги:** старт $1.3198647925, финиш −$0.0767192313, потрачено ≈$1.3966, Pod'ов 0, оба Network Volume сохранены. Пополнение не выполнялось.

---

## 2. Что было выполнено (сводка)

| Область | До | После | Доказательство |
|---|---|---|---|
| Аренда Pod | heartbeat без авторизации; повреждённый файл = `now`; проверка только в `ready` | HMAC-токен на сессию; fail-closed; атомарная запись; проверка во всех фазах; grace 120 с | `apps/backend/tests/test_127_lease_watchdog.py` (20 passed) |
| Tor Connection | проверялся только transport/probe | managed bundled Tor, проверенная цепь, HTTPS-страница, `IsTor=true`, ATYP 3, без локального DNS | `artifacts/acceptance-127/live/tor-free-check.json` |
| Tor Search | не доказан через продукт | `TorSearchProvider` вернул 5 onion-источников по проверенному маршруту | тот же JSON, `search` |
| Tor Browser | не доказан | реальный Tor Browser 15.0.22: 2 навигации, скриншот, close/reopen | `tor-browser.json`, `tor-browser.png` |
| Native Windows | UIA-тест на WinForms | реальный Notepad + исправленный мост (UTF-8, foreground, `list_elements`) | `native-gui.json`, `test_127_windows_uia.py` |
| Разрешения | категория install не покрывала установку; пустой ключ all_user_files | покрывает `install_software`; стабильный ключ; 32 теста | `test_127_permissions.py`, `test_127_unlimited_limits.py` |
| Файловый доступ | executor игнорировал `access_mode` | режимы совпадают с policy; native-проверка | `file-access.json`, `test_127_file_access_scope.py` |
| Build identity | смешанный manifest | 5 раздельных scope + manifest-проверки | `agent-state.json`, `rollout_gate.py` |
| Gateway create | `create_unknown` из-за AttributeError | defaults для lease-настроек | gateway 262 passed |
| Очередь | не было | `execution-queue.json`, journal, capabilities | `scripts/execution_queue.py` |

---

## 3. Механизм исполнения (честно)

### 3.1 Что доступно на машине

`artifacts/execution-capabilities.json`:

- Zed CLI (`zed --help`) — **только открывает редактор**, подкоманды агента/ACP нет.
- Gemini CLI установлен (`0.36.0-nightly`), но **не авторизован**: `Please set an Auth method ... GEMINI_API_KEY`. Ключи не извлекались и не покупались.
- Другого авторизованного CLI/ACP-исполнителя нет.

**Вывод:** программно запускать новый агентный цикл из завершившегося цикла на этой машине **нельзя**. Это подтверждено техническими данными, а не предположением. Поэтому использован разрешённый §2.5 путь: постоянная очередь + checkpoint + фактическая работа в текущей сессии.

### 3.2 Очередь

`artifacts/execution-queue.json` содержит все A01–A33 с полями:

- `id`, `title`, `requirement`, `engineering_goal`, `dependencies`;
- `status` (`PENDING`/`RUNNING`/`IMPLEMENTED`/`TESTING`/`VERIFIED`/`RETRY_REQUIRED`/`BLOCKED_EXTERNAL`);
- `implementation_status`, `verification_status`;
- `resources`, `blocking_reason`, `evidence`, `build_scope`;
- `next_execution_step`;
- `resource_status` с балансом и raw capacity;
- `executor` с измеренной доступностью.

Журнал: `artifacts/execution-journal.jsonl` (каждое `seeded`/`started`/`finished`/`blocked`/`controller_*`).

### 3.3 Реальный цикл

Фактически выполнено:

1. `seed` — 33 задачи, 11 VERIFIED (исторические PASS 1.2.9), 8 TESTING, 14 PENDING.
2. `start A05` → реальный Tor → `finish VERIFIED`.
3. `start A06` → реальный Tor Search → `finish VERIFIED`.
4. `start A07` → реальный Tor Browser → `finish VERIFIED`.
5. `start A20` → native file access → `finish VERIFIED`.
6. `start A24` → pause/stop/resume tests → `finish VERIFIED`.
7. `start A19` → permissions tests → `finish VERIFIED`.
8. `start A09` → native GUI → `finish IMPLEMENTED` (model half blocked).
9. `start A26` → code+unit → 3 LIVE attempts → `block A26`.
10. `start A31` → feed/manifest → `block A31`.

Каждый следующий шаг выбирался `scripts/execution_queue.py next`; после исчерпания свободных задач `next` честно вернул `none ready`, потому что все GPU-задачи исключены по `RESOURCE_EXHAUSTED`.

### 3.4 Почему это не «контроллер, который только печатает»

- `controller --executor "<cmd>"` действительно запускает команду, читает exit code, переводит задачу в `IMPLEMENTED`/`RETRY_REQUIRED` и переходит к следующей.
- Без executor он **не** притворяется работающим: возвращает `no_executor` и пишет это в журнал.
- В этой сессии executor'ом был сам текущий агент; очередь переживает закрытие сессии, что и требовалось как minimum viable mechanism.

### 3.5 Восстановление после прерывания

Очередь и journal переживают завершение процесса; `source_head` обновляется при каждом `sync`. Контролируемая остановка владельцем: не запускать `controller`, либо прервать его — статус `RUNNING` останется, и `seed`/ручной `finish` восстановят строку. Конкурирующих агентов не запускалось.

---

## 4. Пользовательские функции

### 4.1 Watchdog аренды GPU (A26)

**Исходная проблема.** Heartbeat внутри Pod был без авторизации; идентификатор Pod считался секретом. Повреждённый файл аренды давал `last = time.time()`, то есть мог продлевать оплату бесконечно. Проверка аренды стояла в основном в состоянии `ready`.

**Первопричина.** `remote_runtime.lease_server` принимал GET/POST/HEAD без токена; `lease_remaining` при `OSError/ValueError` подставлял текущее время; `touch_lease` писал неатомарно; цикл `main()` проверял аренду только после `ready`.

**Решение.**

- `apps/backend/app/compute/lease.py`: `session_token(secret, pod_name)` — HMAC-SHA256 от секрета развёртывания и уникального имени Pod. Токен пересчитывается после рестарта backend, потому что имя хранится в `ComputeSession.pod_name`.
- `remote_runtime.lease_server(port, token)`: только `POST /heartbeat`, `Authorization: Bearer`, `hmac.compare_digest`; GET/HEAD → 405; чужой путь → 404; тело ≤1024; при ошибке записи → 503 и аренда не продлевается.
- `_read_last_seen`: отсутствие/мусор/`nan`/`inf` → `None` → `lease_remaining = -inf`.
- `touch_lease`: уникальный temp-файл + `os.replace` + retry на Windows share-mode; `_lease_lock` сериализует чтение/запись.
- `must_exit_for_lease(remaining, ready, elapsed, grace)`: во время старта допускается grace 120 с, после `ready` — немедленно.
- `create_pod` передаёт `ALEX_LEASE_TOKEN`; `record_pod` пересчитывает его из `row.pod_name`.

**До/после.** До: любой, кто знает `pod_id`, мог продлить оплату; битый файл — бесконечная оплата; смерть клиента во время загрузки не останавливала Pod. После: без токена продлить нельзя; битый файл = истёкшая аренда; смерть клиента останавливает Pod в любой фазе.

**Проверка.** 20 тестов: корректный/неавторизованный/чужой токен, GET/HEAD, чужой путь, отсутствующий/битый/`nan`/`inf` файл, будущая метка, конкурентная запись, unwritable lease → 503, короткий токен, per-session HMAC, single-flight refresher, lifecycle predicate. `20 passed`.

**LIVE.** Не закрыт. Три Pod'а (L40S $1.09, A100-SXM $2.19, A100-PCIe $2.09) не дошли до ready за 900 с; баланс исчерпан; Pod удалён до чтения логов. Это `RESOURCE_EXHAUSTED`, не PASS.

### 4.2 Tor Connection / Search / Browser (A05, A06, A07)

**Проблема.** Наличие `TorTransport` и зелёного чипа не доказывало продуктовый путь. HTTPS-страницы через Tor могли падать из-за корневого хранилища Windows; холодная цепь могла сбросить CONNECT.

**Первопричина.** `tor/socks.py` создавал `ssl.create_default_context()` без `certifi`; один `ConnectionResetError` завершал весь fetch; не было реального прогона Tor Browser.

**Решение.**

- `_ssl_context()` использует pinned `certifi` (тот же дефект уже был исправлен в `agent/webclient.py`, но не в Tor).
- `TorTransport._open()` повторяет только reset живого соединения (`ConnectionResetError`/`ConnectionAbortedError`/`BrokenPipeError`), не SOCKS-отказ и не TLS-отказ.
- `tor_free_check.py`: managed bundled Tor 0.4.9.16 на изолированном порту, проверка цепи, `check.torproject.org`, `example.com` HTTPS, `TorSearchProvider`.
- `tor_browser_check.py`: установленный Tor Browser 15.0.22 через `TorBrowserController` (Marionette), изолированный профиль; навигация, текст, скриншот, close, reopen.

**Результаты (реальные сети).**

```
managed_daemon_started=true, state_ready=true, circuit_verified=true,
socks5h=true, torproject_status=200, IsTor=true,
control_page_status=200, control_page_content=true,
destination_is_a_name=true (ATYP 3), no_local_dns=true
TorSearchProvider: 5 onion-источников, transport=tor-socks5h, route=TOR_ONLY
Tor Browser: launch=true, navigated=true, title="Example Domain",
             second_navigation=true, screenshot_saved=true,
             browser_closed=true, window_gone=true, reopened=true
```

**Ограничение.** A07 закрыт на установленном Tor Browser через исходный код продукта. LIVE-поручение настоящей Qwen через Tor не выполнено (нет денег/модели).

### 4.3 Native Windows Computer Use (A09 / WM-07)

**Проблема.** Текстовая Qwen не видит экран; нужен структурированный доступ к UI Automation. В мосте обнаружены реальные дефекты.

**Первопричина и исправление.**

1. PowerShell 5.1 читал JSON-аргументы как ANSI → кириллическое имя «Файл» превращалось в «Р¤Р°Р№Р»; исправлено `Get-Content -Encoding UTF8`.
2. `SetForegroundWindow` не доставлял ввод, если вызывающий не foreground-поток; добавлен `AttachThreadInput` + `SetFocus` (`Focus-Window`).
3. Не было способа получить дерево элементов; добавлен `list_elements` (до 500 элементов, `Get-ElementInfo`).
4. `Ctrl+S` в упакованном Notepad мог вставить литерал `s`; сценарий сохраняет через реальное меню «Файл → Сохранить».

**Native-проверка (реальный Notepad, Windows 11).**

```
window_appeared=true
editor_element_found=true (RichEditD2DPT / Document)
text_written_through_gui=true
text_visible_through_uia=true
save_cleared_the_unsaved_marker=true
window_closed=true
file_saved_from_gui=true  (exact CANALLA-NATIVE-...)
reopened_window=true
text_persisted_after_reopen=true
```

Плюс существующий `tests/test_127_windows_uia.py` (WinForms, Save через invoke) — `1 passed`.

**Ограничение.** Модельная половина (Qwen сама выбирает элементы) не выполнена: `RESOURCE_EXHAUSTED`.

### 4.4 Постоянные разрешения (A19)

**Проблема.** Владелец подтверждал каждое обычное действие.

**Первопричина.** Категория `install` не покрывала `install_software` (SENSITIVE); в режиме `all_user_files` без явного пути `primary_root` был пуст, поэтому сохранённое правило никогда не совпадало.

**Решение.**

- `SENSITIVE_CATEGORY_TOOLS = {"install": {"install_software"}}`: установка доверенного инструмента покрывается категорией; `uninstall_software`, `delete_file`, `registry_write`, `credential_use` по-прежнему спрашивают.
- `build_scope` при `all_user_files` без пути использует `Path.home()` как стабильный ключ; для `selected` — первый разрешённый путь.
- `task.py` передаёт `access_mode`/`allowed_paths` и сохраняет их в `facts["scope"]` для Resume.

**Проверка.** 32 теста permissions/limits/scope, включая workspace binding, revoke, ask-vs-remember, host scope, install category.

**Ограничение.** Полный Desktop-restart walk не выполнялся; это часть A30.

### 4.5 Файловый доступ (A20)

**Проблема.** «Путь недоступен или запрещён» даже после разрешения.

**Первопричина.** `tools/local/scope.py:build_scope` не знал `access_mode`; executor-side `assert_scope` отказывал путям, которые policy уже разрешила.

**Решение.** `TaskScope.access_mode`; `build_scope(..., access_mode, allowed_paths)`; `write_outside_scope=True` только для `all_user_files`; `selected` добавляет объявленные пути. Секретный denylist, SENSITIVE/CRITICAL и UAC не ослаблены.

**Native-проверка.** Desktop/Documents/Downloads, имя с кириллицей/китайским/пробелами, путь 420 символов, symlink, `workspace` отказывает, `all_user_files` разрешает, `.ssh/id_rsa` и `Credentials` запрещены. `ok=true`.

### 4.6 Обновления и публикация (A31)

**Проблема.** GitHub-релизы публиковались, но updater feed оставался устаревшим.

**Факты.**

- `GET https://gateway.12testers.store/updates/latest?...&current_version=1.2.9` → **204**.
- То же для `1.2.8` → **204**.
- `HEAD https://gateway.12testers.store/downloads/Canalla%20LLM_1.2.9_x64-setup.exe` → **404**.
- GitHub asset называется `Canalla.LLM_1.2.9_x64-setup.exe`, а minisign trusted comment подписывает `Canalla LLM_1.2.9_x64-setup.exe`; manifest-валидатор справедливо отказывает.

**Что сделано.** Скачаны публичные installer и `.sig`, собран валидный manifest:

```
[PASS] manifest written to artifacts/acceptance-127/live/updates-manifest-1.2.9-gateway.json
[PASS] installer sha256 47d7e3db...f40492
[PASS] gateway serves 1.2.9 to 1.2.8 from
       https://gateway.12testers.store/downloads/Canalla%20LLM_1.2.9_x64-setup.exe
```

**Почему не опубликовано.** Нет авторизованного доступа к Gateway-хосту (SSH/деплой) в этой рабочей копии; менять endpoint на GitHub нельзя без новой сборки Desktop и без сохранения подписи. Это `EXTERNAL_ACCESS_BLOCKED`.

### 4.7 Смешивание сборок (A01 / §23)

**Проблема.** `gate-current.json` смешивал product commit установленной 1.2.9, installer hash старой сборки, sidecar hash нового исходного кода и новый source digest.

**Решение.**

- `scripts/agent_state.py` считает `current_source_digest()` независимо и добавляет `build_identities` с пятью scope.
- `pending_source_changes` сравнивает digest источника с digest'ом установленной сборки, а не версию.
- `rollout_gate.py` добавляет `identity_checks`: installer/sidecar/source против release manifest; при расхождении `build.*_matches_manifest` = false и `READY` невозможен.
- `agent_state.py --validate` → `{"ok": true, "errors": []}`.

**Факт.** `INSTALLED_BUILD.source_digest = 6e265adf...`, `SOURCE_HEAD.source_digest = 9367622f...`; source ahead; 10 продуктовых файлов не входят в установленную 1.2.9.

### 4.8 Остальные функции (без изменений в этой сессии)

Реализация существует, исторические PASS 1.2.9 сохранены, но на новом исходнике не перепроверялись:

- вложения/скрепка (A22) — исторический native PASS;
- compaction/память (A13/A14) — код есть, LIVE не выполнен;
- tool provisioning (A21) — код есть, LIVE не выполнен;
- pause/stop/resume (A24) — state-machine тесты прошли; LEVEL 7 (A25) — нет;
- backup/migration/rollback (A27/A28) — исторический PASS 1.2.9;
- интерфейс/длинная история (A29) — исторический PASS 1.2.9;
- аудит 12testers (A12) — только операторский, модельный не выполнен;
- cleanup/VM=0 (A32/A33) — исторический PASS; в этой сессии Pod'ов 0, VM не трогались.

---

## 5. Реальные LIVE-попытки (без приукрашивания)

Все три попытки — один Pod за раз, без дублей, cleanup в `finally`, ставки в пределах $2.19/ч.

| # | GPU | Ставка | Датацентр / Volume | Длительность | Результат | Причина |
|---|---|---|---|---|---|---|
| 1 | NVIDIA A100-SXM4-80GB | $2.19/ч | US-MO-1 / y92bt25ru8 | 900 с | `failed_before_ready: timeout` | `LLM_PROVIDER` остался `mock` (дефект harness): runtime не публиковал порт 9000 |
| 2 | NVIDIA L40S | $1.09/ч | US-TX-3 / uwgeaie5b0 | 900 с | `failed_before_ready: timeout` | harness исправлен; readiness не достигнут, логи не сняты |
| 3 | NVIDIA A100 80GB PCIe | $2.09/ч | US-MO-1 / y92bt25ru8 | 900 с | `failed_before_ready: timeout`; Pod исчез | баланс исчерпан; `cleanup_failed: ресурс больше не существует`; логи 404 |

**Честный вывод.** Модель на GPU не была получена ни разу. Это не PASS для A26/A02/A03/A08/A10–A17/A21/A23/A25. Точная причина (медленная загрузка, неверный model id, сбой `start-llm.sh` на MO1) **не установлена**, потому что Pod удалялся при исчерпании баланса, а логи после удаления недоступны. Это `TEST_NOT_RUN` + `RESOURCE_EXHAUSTED`, а не «физически нет GPU»: каталог показывал L40S/A100 в наличии.

---

## 6. Проверки (реальные числа)

| Проверка | Команда | Результат |
|---|---|---|
| Backend, полный набор | `apps/backend/.venv/Scripts/python.exe -m pytest tests -q` | **1449 passed, 7 skipped**, 685.75 s (повтор после финального Gateway-фикса) |
| Gateway, полный набор | `../backend/.venv/Scripts/python.exe -m pytest tests -q` (из `apps/gateway`) | **262 passed**, 76.18 s |
| Ruff backend | `ruff check app tests/...` | **All checks passed** |
| Lease unit | `pytest tests/test_127_lease_watchdog.py` | **20 passed** |
| File scope | `pytest tests/test_127_file_access_scope.py` | **4 passed** (в наборе 32) |
| Tor transport | `pytest tests/test_tor_transport.py` | **22 passed** |
| UIA Windows | `pytest tests/test_127_windows_uia.py` | **1 passed** |
| Gate self-test | `rollout_gate.py --self-test` | `"ok": true` |
| Agent state | `agent_state.py --validate` | `{"ok": true, "errors": []}` |
| Tor free check | `tor_free_check.py` | `"ok": true` |
| Tor Browser | `tor_browser_check.py` | `"ok": true` |
| Native GUI | `native_gui_check.py` | `"ok": true` |
| File access | `file_access_check.py` | `"ok": true` |
| Capacity | `capacity_probe.py --rounds 2 --interval 30` | 44 offer/DC, raw per-offer; Pod не создавался |
| Lease LIVE | `lease_live_test.py` | 3 раза `timeout`; 0 Pod'ов после cleanup |

**Build identity проверок:** backend-тесты и gate выполнялись на `SOURCE_HEAD` (`9b42211...`), **не** на установленной 1.2.9. Ни один результат этой сессии не приписан установленному бинарнику.

**Skipped (7):** причины — платформенные/опциональные тесты backend; точный список в выводе pytest. Ни один skip не использован как PASS.

---

## 7. Финансы

| Параметр | Значение |
|---|---|
| Баланс на старте (10:44 UTC) | **1.3198647925 USD** |
| Баланс на финише (15:02 UTC) | **−0.0767192313 USD** |
| Потрачено | **≈1.3966 USD** |
| GPU-ставки | $2.19/ч, $1.09/ч, $2.09/ч (все ≤ авторизованного $2.19) |
| Время GPU | 3 × 900 с = 45 мин |
| Ожидаемая стоимость GPU | 0.5475 + 0.2725 + 0.5225 = **1.3425 USD** |
| Storage (2 × 50 GB, ~4.3 ч) | ≈**0.043 USD** |
| Итого объяснимо | ≈**1.385 USD** (остаток — округление/доп. storage) |
| Pod'ы после cleanup | **0** |
| Network Volumes | `uwgeaie5b0`, `y92bt25ru8` сохранены |
| Пополнение | **не выполнялось** |

**Важно:** баланс отрицательный. Это превышение на $0.077, вызванное последним Pod'ом, который работал до исчерпания. Владелец должен знать; автоматическое пополнение запрещено и не выполнялось. Дальнейшие GPU-испытания невозможны без пополнения.

---

## 8. Установка и публикация

| Параметр | Значение |
|---|---|
| Установленная версия | **1.2.9** |
| Путь | `%LOCALAPPDATA%\Programs\Canalla LLM` |
| Desktop SHA-256 | `1db9e6177874ed320ac4a6ed74451acfb72e2746ddb864bf6c701078bd80a3e9` |
| Sidecar SHA-256 | `d6e2896e38825a1d331d5466652542fbc81484de6dfde5d3d96a2755287ec55d` |
| Source digest установленной | `6e265adf89f3cbd4face105e672e2a7f78500236376fee491fb9bc1c09b39ff1` |
| Source digest HEAD | `9367622f61106258f13aa05295e81bfece63ac8e7b406487486d1737591ded63` |
| Health | `{"status":"ok","provider":"llamacpp","llm_ready":false,"version":"1.2.9"}` |
| UI-чипы (скриншот) | AI «Недоступно», COMPUTER «Готово», WEB «Настроено», TOR «Готово», MEMORY «Готово» |
| 1.2.10 | **не собрана, не установлена** |
| Release URL 1.2.9 | https://github.com/volkrist/canalla-llm/releases/tag/v1.2.9 |
| Updater feed | **204** (пусто) |
| Installer на Gateway | **404** |
| Валидный manifest | `artifacts/acceptance-127/live/updates-manifest-1.2.9-gateway.json` |

**Почему 1.2.10 не собран:** в рабочей копии нет `cargo`/Rust-тулчейна и каталога `src-tauri/target`; PyInstaller-сборка sidecar в `.venv` не установлена; NSIS-установщик не собрать. Сборка «на глаз» без этих инструментов была бы фикцией. Исходные изменения закоммичены и проверены, но не входят в установленный бинарник.

---

## 9. Матрица A01–A33

Статусы: **PASS 1.2.9** — исторический PASS установленной сборки, на новом source не перепроверялся; **VERIFIED (source)** — проверено в этой сессии на исходнике; **IMPLEMENTED** — код есть, часть проверки осталась; **BLOCKED** — конкретная операция заблокирована внешне.

| ID | Требование | Статус | Доказательство / ограничение |
|---|---|---|---|
| A01 | Строгая приёмка | VERIFIED (gate self-test) + build identity | `gate-selftest.json`, `agent-state.json`; общая матрица NOT_READY |
| A02 | Автономное программирование | BLOCKED (RESOURCE_EXHAUSTED) | код есть; LIVE не выполнен |
| A03 | Deep Research | BLOCKED | зависит от A04 и модели |
| A04 | Web Search | PASS 1.2.9 | исторический `search-live.json`; не менялся |
| A05 | Tor Connection | **VERIFIED (source)** | `tor-free-check.json` |
| A06 | Tor Search | **VERIFIED (source)** | 5 onion-источников, `tor-socks5h` |
| A07 | Tor Browser | **VERIFIED (source)** | `tor-browser.json`, screenshot |
| A08 | Browser Computer Use | BLOCKED | модель |
| A09 | Native Windows Computer Use | **IMPLEMENTED** (native VERIFIED) | `native-gui.json`; модельная половина — GPU |
| A10 | Autonomous Repair | BLOCKED | модель |
| A11 | Security | BLOCKED | модель |
| A12 | Аудит 12testers | TESTING / BLOCKED | только операторский `audit-source.json`; модельный нет |
| A13 | Memory | BLOCKED | модель |
| A14 | Compaction | BLOCKED | модель |
| A15 | Длительная задача | TESTING / BLOCKED | исторический scripted partial |
| A16 | >50 действий | TESTING / BLOCKED | исторический partial |
| A17 | >20 файлов | TESTING / BLOCKED | исторический partial |
| A18 | Unlimited/effective limits | PASS 1.2.9 + тесты | `effective-limits-evidence.json` |
| A19 | Постоянные разрешения | **VERIFIED (free)** | `test_127_permissions.py`, `test_127_unlimited_limits.py` |
| A20 | Файловый доступ | **VERIFIED (native)** | `file-access.json` |
| A21 | Установка инструментов | BLOCKED | модель |
| A22 | Скрепка/вложения | PASS 1.2.9 | исторический `attach-probe.json` |
| A23 | Чтение вложений моделью | BLOCKED | модель |
| A24 | Pause/Stop/Resume | **VERIFIED (free)** | `test_autonomous_tasks.py`, `test_127_recovery_matrix.py` |
| A25 | LEVEL 7 | BLOCKED | модель + рестарт |
| A26 | GPU lifecycle | **BLOCKED** (код IMPLEMENTED) | `lease-live.json`, `finance-state.json` |
| A27 | Backup/migration | PASS 1.2.9 | исторический evidence |
| A28 | Rollback | PASS 1.2.9 | исторический rehearsal |
| A29 | Интерфейс/история | PASS 1.2.9 | исторический `scroll-1000.json` |
| A30 | Установленный продукт | PASS для 1.2.9; 1.2.10 нет | `rollout-apply-1.2.9.json` |
| A31 | Публикация/updater | **BLOCKED** | feed 204, installer 404, manifest готов |
| A32 | Cleanup | PASS в этой сессии | 0 Pod'ов, `cleanup.json` исторический + `finance-state.json` |
| A33 | VM INTERACTIONS=0 | PASS | VM не запускались/не опрашивались |

**Итог:** свободные инженерные задачи, которые можно было выполнить без GPU, закрыты. Остальные требуют денег/модели или доступа к Gateway-хосту.

---

## 10. Git

**Диапазон:** `dcb7703..0c5cb2a` (плюс коммит метаданных отчёта).

| Коммит | Тема |
|---|---|
| `37d5474` | Harden the in-Pod lease against forged and stale heartbeats |
| `d1790e5` | Honour the owner's access mode and record a durable queue |
| `477faf2` | Make Tor survive a cold circuit and verify through the product |
| `7d85b09` | Separate build identities and stop mixing them |
| `2a665bc` | Make native Windows input reliable and inspectable |
| `9044bb6` | Prove the Tor Browser lifecycle and record raw GPU capacity |
| `9b42211` | Keep shared-mode Pod creation working with the lease |
| `0c5cb2a` | Record the verified free work and the real resource boundary |

**Push:** не выполнялся. **Теги:** `v1.2.9` не перемещался; новых тегов нет. **Release URL:** https://github.com/volkrist/canalla-llm/releases/tag/v1.2.9

**Что вошло в установленный продукт:** ничего из перечисленного. Установленная 1.2.9 собрана из `760c157`; её source digest `6e265a...`; source digest HEAD `936762...`.

---

## 11. Незакрытые требования (типизированные причины)

| Пункт | Тип | Причина | Первичные данные |
|---|---|---|---|
| A26 LIVE stop | RESOURCE_EXHAUSTED | 3 × 900 с без ready; баланс −0.0767; Pod удалён; логи 404 | `lease-live.json`, `finance-state.json` |
| A02, A03, A08, A10–A17, A21, A23, A25 | RESOURCE_EXHAUSTED | нет положительного баланса; модель не запускалась | `finance-state.json` |
| A12 | RESOURCE_EXHAUSTED | модельный аудит требует Qwen | `audit-source.json` (только оператор) |
| A31 | EXTERNAL_ACCESS_BLOCKED | feed 204; installer 404; GitHub asset name ≠ signed name; нет доступа к Gateway-хосту | `updater-feed.json`, `updates-manifest-1.2.9-gateway.json` |
| A30/1.2.10 | TOOLCHAIN_MISSING | нет cargo/Rust, NSIS, PyInstaller-сборки в worktree | `cargo` отсутствует; `src-tauri/target` отсутствует |
| A19 Desktop restart | TEST_NOT_RUN | не выполнялся полный restart Desktop | backend-тесты есть |
| A09 model half | RESOURCE_EXHAUSTED | Qwen не запускалась | native half VERIFIED |

**Не используются формулировки «GPU недоступна» без данных.** Каталог показывал L40S и A100; блокер — деньги и неустановленная причина незавершённого startup, а не отсутствие предложения.

---

## 12. Архитектура (актуальная)

```
Desktop (Tauri, WebView2)
  │  HTTP + SSE, bearer session
  ▼
Local backend (FastAPI, PyInstaller sidecar)
  ├─ orchestrator / planner / executor (tool calls, confirmations)
  ├─ permissions (tool/category rules, workspace, host, revoke)
  ├─ filesystem scope (workspace | selected | all_user_files)
  ├─ tools:
  │    ├─ local_fs / local_process / local_git / local_gui (UIA bridge)
  │    ├─ web search/fetch + Tor (SOCKS5h, managed daemon, Tor Browser)
  │    └─ toolchain (discover/install/verify) + document extraction
  ├─ compute controller (one Pod, lease, demand, cost policy)
  ├─ backup/restore, migration gate
  └─ SQLite (tasks, checkpoint, chat, permissions, compute)

Shared mode: Desktop → Canalla Cloud Gateway (gateway.12testers.store)
  → one RunPod Pod → llama.cpp (Qwen3.8-27B Q5_K_M)

Pod runtime (remote_runtime.py)
  ├─ gateway :9000 (authenticated, /v1/models, /v1/chat/completions)
  ├─ lease :9001 (POST /heartbeat, per-session HMAC)
  ├─ llama.cpp :8080
  └─ exits when the lease expires → billing stops
```

**Восстановление задачи:** `LocalTask` + `checkpoint` в SQLite; `Resume` продолжает тот же `task_id`; `effective limits` не сбрасываются; pause/stop не перезапускают задачу самовольно. **Очередь приёмки** хранится отдельно от gate: gate = что доказано, queue = что делать дальше.

---

## 13. Скриншоты

**Установленный продукт Canalla LLM 1.2.9 (реальный Desktop, 2026-12-09):**

![Установленный Canalla LLM 1.2.9](../acceptance-127/live/installed-canalla.png)

Видно: AI «Недоступно», Computer/Tor/Memory «Готово», Web «Настроено», RunPod-баланс, 56 диалогов, скрепка, режимы WEB/TOR/COMPUTER.

**Настоящий Tor Browser 15.0.22, страница через Tor (снято мостом UIA):**

![Tor Browser через Tor](../acceptance-127/live/tor-browser.png)

---

## 14. Независимая проверяемость

Все существенные утверждения проверяются без доверия к этому тексту:

- **Код:** `apps/backend/app/compute/lease.py`, `remote_runtime.py`, `runpod_api.py`, `controller.py`; `apps/backend/app/tools/local/scope.py`, `task.py`, `permissions.py`; `apps/backend/app/tools/tor/socks.py`; `apps/desktop/src-tauri/src/uia.ps1`.
- **Тесты:** `apps/backend/tests/test_127_lease_watchdog.py`, `test_127_file_access_scope.py`, `test_127_unlimited_limits.py`, `test_127_permissions.py`, `test_tor_transport.py`, `test_127_windows_uia.py`.
- **Первичные JSON:** `artifacts/execution-queue.json`, `execution-journal.jsonl`, `execution-capabilities.json`, `agent-state.json`, `finance-state.json`, `artifacts/acceptance-127/live/tor-free-check.json`, `tor-browser.json`, `native-gui.json`, `file-access.json`, `capacity-probe.json`, `lease-live.json`, `updater-feed.json`, `updates-manifest-1.2.9-gateway.json`.
- **Скриншоты:** `installed-canalla.png`, `tor-browser.png` (реальные, снятые в этой сессии).
- **Хеши:** installer `47d7e3db...f40492`; установленный desktop `1db9e6...`; sidecar `d6e289...`.
- **Git:** `git log --oneline dcb7703..HEAD`; `git show --stat <commit>`.
- **Повтор:** команды из раздела 6; для Tor/native — скрипты в `artifacts/acceptance-127/live/`.

Секретов в отчёте нет: ключи не печатались; RunPod-ключ читался только продуктовым путём Credential Manager и передавался провайдеру.

---

## 15. Правило отчётности

Этот отчёт создан после выполнения всей доступной бесплатной инженерной работы и после того, как оставшиеся операции упёрлись в объективные границы: отрицательный баланс RunPod, отсутствие доступа к Gateway-хосту и отсутствие Rust/NSIS-тулчейна для сборки 1.2.10. Он не заменяет работу: код, тесты, реальные Tor/native-проверки и очередь приложены. Все статусы `BLOCKED`/`NOT_TESTED`/`UNKNOWN` оставлены как есть и не повышены до `PASS`.

---

## Приложение A. Точные команды воспроизведения

```powershell
# backend
cd apps\backend
.venv\Scripts\python.exe -m pytest tests -q

# gateway (использует backend venv)
cd ..\gateway
..\backend\.venv\Scripts\python.exe -m pytest tests -q

# agent state
python scripts\agent_state.py --validate

# gate
python artifacts\acceptance-127\live\rollout_gate.py --self-test

# Tor (managed, real network)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\tor_free_check.py
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\tor_browser_check.py

# native Windows GUI (real Notepad)
python artifacts\acceptance-127\live\native_gui_check.py

# native file access
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\file_access_check.py

# raw capacity (free; no Pod)
apps\backend\.venv\Scripts\python.exe artifacts\acceptance-127\live\capacity_probe.py --rounds 2 --interval 30

# queue
python scripts\execution_queue.py status
python scripts\execution_queue.py next
```

## Приложение B. Что должен сделать владелец, чтобы продолжить

1. **Пополнить RunPod** (вручную; агент не пополняет). Баланс отрицательный, Pod'ов нет, volumes сохранены.
2. **Дать доступ к Gateway-хосту** (SSH/деплой) либо опубликовать `updates-manifest-1.2.9-gateway.json` и установщик под именем `Canalla LLM_1.2.9_x64-setup.exe` в `/downloads/` — тогда feed перестанет быть 204.
3. **Установить Rust/cargo и NSIS-тулчейн** в рабочую копию, чтобы собрать 1.2.10 и провести установочную приёмку.
4. После пополнения — повторить `lease_live_test.py`; при повторном timeout снять логи **до** terminate (в тесте уже добавлено чтение логов) и проверить `ALEX_LLM_PHASE`/`ALEX_LLM_MISSING` на volume MO1.

---

**Конец отчёта.**
