export type WebMode = "off" | "auto" | "on";
export type TorMode = "off" | "auto" | "on";
export type ComputerMode = "off" | "ask" | "trusted";
export interface TaskStep {
  id: string;
  title: string;
  description: string;
  status: string;
  tool_category: string;
  verification_required: boolean;
  attempts: number;
  result_summary: string;
  key: string;
}
export interface AutonomousTask {
  id: string;
  title: string;
  status: string;
  chat_id: string | null;
  workspace: string;
  current_step: string;
  current_phase: string;
  plan_revision: number;
  tool_calls_used: number;
  // null = the owner chose "no fixed limit". Never rendered as 0 or as a number.
  tool_budget: number | null;
  files_changed: number;
  file_change_budget: number | null;
  elapsed_runtime: number;
  runtime_budget: number | null;
  last_error: string | null;
  completion_summary: string | null;
  message: string;
  queue_position?: number | null;
  promoted_from_queue?: boolean;
  steps: TaskStep[];
  // The authoritative status derived by the backend (`app/tools/local/status.py`). Optional so an
  // older payload still renders; the UI then falls back to the persisted status, never to
  // "completed".
  phase?: string;
  terminal?: boolean;
  waiting?: boolean;
  current_action?: string;
  current_action_key?: string;
  completed_count?: number;
  worked_count?: number;
  remaining_count?: number;
  last_progress_at?: string | null;
  idle_seconds?: number;
  stall_after_seconds?: number | null;
  stalled?: boolean;
  stop_reason?: string | null;
  error_code?: string | null;
  recoverable?: boolean;
  resume_available?: boolean;
  limit?: Record<string, string | number> | null;
  budgets?: {
    tools_used: number;
    tools_max: number | null;
    files_changed: number;
    files_max: number | null;
    seconds_used: number;
    seconds_max: number | null;
  };
  web?: {
    searches: number;
    fetches: number;
    tor_searches: number;
    tor_fetches: number;
    pages_requested: number;
    pages_opened: number;
    pages_failed: number;
    by_origin: Record<string, number>;
  };
  security?: SecurityAssessment | null;
  security_scope?: SecurityScope | null;
  events?: {
    id: string;
    kind: string;
    payload: Record<string, string>;
    created_at: string;
  }[];
}

export interface SecurityFinding {
  rule: string;
  kind?: string;
  severity: string;
  confidence?: string;
  file?: string;
  line?: number | null;
  cwe?: string;
  evidence?: string;
  advice?: string;
  advisory?: string;
  aliases?: string[];
  fixed?: string[];
  package?: string;
  version?: string;
  summary?: string;
  known_exploited?: boolean;
}

export interface SecurityAssessment {
  findings: SecurityFinding[];
  counts: Record<string, number>;
  blocking: number;
  ok: boolean;
  files_scanned: number;
  packages_checked: number;
  advisories: string;
  kev?: string;
  reason?: string;
  assessed_at?: string;
  fresh?: boolean;
  summary?: string;
}

export interface SecurityScope {
  targets: string[];
  environment: string;
  checks: string[];
  forbidden: string[];
  external_targets: string[];
  notes: string[];
}
export interface ToolRun {
  id: string;
  chat_id: string;
  generation_id: string | null;
  tool_name: string;
  provider: string;
  status: string;
  risk_level: string;
  input_summary: Record<string, string>;
  cost_estimate: number | string | null;
  cost_actual: number | string | null;
  result_metadata: Record<string, unknown>;
  error_code: string | null;
  origin?: string;
  /** "write", "command", "python", … — what the dialog may offer to remember. */
  category?: string;
}
export const WEB_TOOLS = new Set([
  "web_search",
  "web_fetch",
  "web_agent",
  "web_agent_read",
  "web_browser",
  "browser_start",
  "browser_read",
  "browser_write",
]);
export const TOR_TOOLS = new Set(["tor_search", "tor_fetch", "tor_browser"]);
export const COMPUTER_TOOLS = new Set([
  "list_directory",
  "read_file",
  "write_file",
  "patch_file",
  "create_directory",
  "copy_file",
  "move_file",
  "search_files",
  "search_code",
  "delete_file",
  "delete_directory",
  "mass_delete",
  "run_process",
  "run_powershell",
  "run_python",
  "process_status",
  "stop_process",
  "get_system_info",
  "get_known_folders",
  "list_processes",
  "inspect_process",
  "list_volumes",
  "list_installed_software",
  "registry_read",
  "registry_write",
  "read_registry",
  "write_registry",
  "delete_registry_value",
  "delete_registry_key",
  "windows_service_status",
  "windows_service_control",
  "query_service",
  "start_service",
  "stop_service",
  "restart_service",
  "change_service_settings",
  "scheduled_task",
  "firewall_rule",
  "install_software",
  "uninstall_software",
  "set_environment",
  "credential_list",
  "credential_use",
  "format_volume",
  "manage_partition",
  "boot_config",
  "bitlocker_change",
  "system_shutdown",
  "git_status",
  "git_diff",
  "git_log",
  "git_show",
  "git_branch",
  "git_add",
  "git_commit",
  "git_restore",
  "git_push",
  "git_reset",
  "inspect_form",
  "fill_form_field",
  "submit_form",
  "inspect_product",
  "checkout_purchase",
  "email_send",
  "message_send",
]);
export const FILE_CHANGE_TOOLS = new Set([
  "write_file",
  "patch_file",
  "copy_file",
  "move_file",
  "create_directory",
  "delete_file",
  "delete_directory",
  "git_restore",
]);
export const toolStates: Record<string, string> = {
  planning: "Планирование",
  searching: "Поиск в интернете",
  reading: "Чтение источников",
  running_agent: "Выполнение web-задачи",
  waiting_confirmation: "Ожидание подтверждения",
  waiting_host: "Выполнение на компьютере",
  claimed: "Выполнение на компьютере",
  started: "Выполнение на компьютере",
  result_awaiting_ack: "Выполнение на компьютере",
  acknowledged: "Завершено",
  unknown: "Исход неизвестен — нужна проверка",
  approved: "Подтверждено",
  browser_working: "Работа браузера",
  finishing: "Подготовка ответа",
  running: "Выполняется",
  completed: "Завершено",
  stopped: "Остановлено",
  failed: "Ошибка инструмента",
  unavailable: "Web недоступен",
};
export const toolErrors: Record<string, string> = {
  pricing_not_confirmed:
    "Цена Search/Fetch не подтверждена. Обратитесь к администратору.",
  agent_read_only_boundary_unavailable:
    "Agent API не предоставляет техническое ограничение read-only. Запуск заблокирован; используйте Search/Fetch или Browser с подтверждением действий.",
  provider_not_configured: "TinyFish API не настроен. Чат работает без web.",
  provider_auth: "Не удалось авторизовать TinyFish.",
  billing_required: "TinyFish отклонил запрос по условиям оплаты.",
  rate_limited: "Достигнут лимит запросов TinyFish.",
  provider_timeout:
    "Истекло время ожидания TinyFish (повтор будет выполнен автоматически).",
  provider_unavailable:
    "Запрос инструмента не выполнен. Причина в журнале задачи.",
  provider_error: "Ошибка обработки данных инструмента.",
  search_failed: "Поиск не вернул результаты и сообщил об ошибке.",
  fetch_failed: "Не удалось загрузить запрошенные страницы.",
  malformed_search_result: "Поиск вернул некорректный результат.",
  malformed_fetch_result: "Загрузка вернула некорректный результат.",
  browser_navigation_failed: "Браузер не смог открыть страницу.",
  browser_session_lost:
    "Браузерная сессия была закрыта; страница будет открыта заново.",
  tool_limit: "Достигнут лимит числа вызовов инструментов в задаче.",
  search_limit: "Достигнут лимит поисковых запросов в задаче.",
  page_limit: "Достигнут лимит загруженных страниц в задаче.",
  unsafe_url: "Разрешены только публичные HTTP/HTTPS-адреса.",
  unsafe_redirect: "Источник перенаправляет на недопустимый адрес.",
  tool_disabled: "Инструмент выключен в настройках.",
  daily_budget: "Дневной бюджет инструментов исчерпан.",
  run_budget: "Достигнут бюджет запуска.",
  sensitive_arguments: "Передача секретов в инструменты запрещена.",
  agent_side_effect_not_supported:
    "Agent поддерживает только чтение. Для действий используйте Browser с отдельным подтверждением.",
  paid_tool_not_selected:
    "Платный TinyFish-инструмент не выбран политикой сервера.",
  credentials_not_supported:
    "Ввод паролей и платёжных данных не поддерживается.",
  model_tools_unsupported: "Эта модель не поддерживает вызовы инструментов.",
  browser_no_page_result:
    "Браузер не вернул страницу: ни один результат не получен.",
  timeout: "Инструмент не ответил за отведённое ему время.",
  task_runtime_limit:
    "Исчерпан лимит времени всей задачи (не отдельного инструмента).",
  tor_not_configured: "Tor не настроен.",
  tor_unavailable: "Tor недоступен.",
  tor_route_unsupported:
    "Этот инструмент не умеет работать через локальный Tor. Используйте Tor Search или Tor Fetch.",
  tor_search_not_configured: "Tor Search provider not configured",
  tor_search_failed: "Tor Search did not return results",
  tor_browser_disabled: "Автоматизация Tor Browser выключена.",
  tor_browser_not_installed: "Tor Browser не найден.",
  tor_browser_not_ready: "Tor Browser automation недоступна.",
  download_blocked: "Загрузка файлов через Tor Browser заблокирована.",
  computer_disabled: "Режим компьютера выключен.",
  host_offline:
    "Связь с локальным хостом потеряна; задача продолжится после восстановления.",
  host_result_unknown:
    "Команда могла выполниться, но результат не подтверждён. Проверьте результат вручную; повтор не выполняется.",
  path_denied: "Путь недоступен или запрещён.",
  path_invalid:
    "Путь пустой или содержит недопустимые символы. Укажите обычный путь Windows.",
  path_unc:
    "Сетевые пути \\\\server\\share не поддерживаются этими инструментами.",
  path_parent_traversal:
    "Путь содержит «..». Укажите полный путь без переходов вверх.",
  path_not_absolute:
    "Нужен полный путь (например, C:\\Users\\…\\project\\file.py) или путь внутри рабочего пространства.",
  path_missing:
    "Такого файла или каталога нет. Проверьте путь или создайте его.",
  access_denied:
    "Windows не разрешил доступ к этому пути для текущего пользователя. Проверьте права или выберите другой путь.",
  secret_path: "Чтение этого файла запрещено.",
  confirmation_denied: "Действие отклонено.",
  confirmation_mismatch: "Payload изменился. Нужно новое подтверждение.",
  credentials_stay_on_host: "Секрет остаётся на локальном компьютере.",
  critical_not_armed: "Критическое действие подготовлено и не выполнено.",
  uac_declined: "Пользователь отклонил запрос UAC.",
  conflict: "Файл изменился после чтения. Нужно прочитать снова.",
  git_not_installed: "Git не установлен на этом компьютере.",
  task_file_limit: "Достигнут лимит изменённых файлов в задаче.",
  task_budget: "Исчерпан бюджет вызовов инструментов.",
  task_paused: "Задача приостановлена.",
  task_stopped: "Задача остановлена.",
  workspace_busy: "Workspace занят другой задачей.",
  waiting_workspace: "Workspace занят. Задача в очереди.",
  git_commit_not_requested:
    "Commit не запрошен. Включите auto-commit или попросите commit.",
  git_commit_unverified: "Commit возможен только после проверки изменений.",
  git_push_not_requested:
    "Push не запрошен. Включите allow-push или попросите push.",
  git_push_unverified: "Push возможен только после проверки изменений.",
  email_not_configured: "Почтовый провайдер не настроен.",
  message_not_configured: "Провайдер сообщений не настроен.",
  invalid_task_transition: "Недопустимый переход состояния задачи.",
  file_size_limit: "Файл слишком большой для этой операции.",
  process_timeout_limit: "Превышен лимит времени процесса.",
};
export function isPendingConfirmation(run: ToolRun) {
  return run.status === "waiting_confirmation";
}
export function familyOf(run: ToolRun) {
  if (WEB_TOOLS.has(run.tool_name)) return "web";
  if (TOR_TOOLS.has(run.tool_name)) return "tor";
  if (COMPUTER_TOOLS.has(run.tool_name) || run.provider === "local_device")
    return "computer";
  return "other";
}

export function networkLabel(run: ToolRun) {
  const value = run.result_metadata?.network;
  if (value === "tor") return "Network: Tor";
  if (value === "direct") return "Network: Direct";
  return "";
}
export function groupStatus(runs: ToolRun[]) {
  if (
    runs.some((run) =>
      [
        "planning",
        "searching",
        "reading",
        "running",
        "waiting_host",
        "claimed",
        "started",
        "result_awaiting_ack",
        "browser_working",
        "running_agent",
      ].includes(run.status),
    )
  )
    return "Выполняется";
  if (runs.some((run) => run.status === "failed")) return "Ошибка";
  if (runs.some((run) => run.status === "stopped")) return "Остановлено";
  if (runs.length && runs.every((run) => run.status === "completed"))
    return "Завершено";
  return toolStates[runs.at(-1)?.status || ""] || "Выполняется";
}
export function familyStatus(
  family: "web" | "tor" | "computer",
  runs: ToolRun[],
) {
  const status = groupStatus(runs);
  if (status !== "Завершено") return status;
  // «Завершено» under a collapsed family read as «задача завершена». A family can only say
  // that its own actions are done; the task outcome comes from the task status line.
  if (family === "web") return "веб-инструменты завершены";
  if (family === "tor") return "Tor-инструменты завершены";
  return "инструменты завершены";
}
export function summarizeFamily(
  family: "web" | "tor" | "computer",
  runs: ToolRun[],
) {
  const status = familyStatus(family, runs);
  if (family === "web") {
    const searches = runs.filter(
      (run) => run.tool_name === "web_search",
    ).length;
    const fetches = runs.filter((run) => run.tool_name === "web_fetch").length;
    const agents = runs.filter((run) =>
      ["web_agent", "web_agent_read"].includes(run.tool_name),
    );
    const browsers = runs.filter((run) =>
      [
        "web_browser",
        "browser_start",
        "browser_read",
        "browser_write",
      ].includes(run.tool_name),
    );
    const agentSteps = agents.reduce(
      (sum, run) => sum + Number(run.result_metadata?.steps || 0),
      0,
    );
    const agentCost = agents.reduce(
      (sum, run) => sum + Number(run.cost_estimate || 0),
      0,
    );
    const browserCost = browsers.reduce(
      (sum, run) => sum + Number(run.cost_estimate || 0),
      0,
    );
    const browserSeconds = browsers.reduce(
      (sum, run) => sum + Number(run.result_metadata?.duration_seconds || 0),
      0,
    );
    const pagesOpened = runs.reduce(
      (sum, run) =>
        sum +
        Number(
          (run.result_metadata?.web as { opened?: number } | undefined)
            ?.opened || 0,
        ),
      0,
    );
    const parts = [
      `Веб · ${runs.length} запросов · ${searches} Search · ${fetches} Fetch · страниц открыто ${pagesOpened} · ${status}`,
    ];
    if (searches > 0 && pagesOpened === 0)
      parts.push("источники найдены, страницы не прочитаны");
    if (agents.length)
      parts.push(
        `TinyFish Agent · ${agentSteps} steps · ~$${agentCost.toFixed(3)}`,
      );
    if (browsers.length) {
      const minutes = Math.floor(browserSeconds / 60);
      const seconds = Math.round(browserSeconds % 60);
      const clock = browserSeconds ? ` · ${minutes}m ${seconds}s` : "";
      parts.push(`TinyFish Browser${clock} · ~$${browserCost.toFixed(3)}`);
    }
    return parts.join(" · ");
  }
  if (family === "tor") {
    const searches = runs.filter(
      (run) => run.tool_name === "tor_search",
    ).length;
    const fetches = runs.filter((run) => run.tool_name === "tor_fetch").length;
    const browsers = runs.filter(
      (run) => run.tool_name === "tor_browser",
    ).length;
    return `Tor · ${runs.length} действий · ${searches} Search · ${fetches} Fetch · ${browsers} Browser · ${status}`;
  }
  const changed = runs.filter(
    (run) => FILE_CHANGE_TOOLS.has(run.tool_name) && run.status === "completed",
  ).length;
  return `Компьютер · ${runs.length} действий · ${changed} файлов изменено · ${status}`;
}
export function canonicalUrl(value: string) {
  try {
    const url = new URL(value);
    url.hash = "";
    url.hostname = url.hostname.replace(/\.$/, "").toLowerCase();
    if (
      (url.protocol === "https:" && url.port === "443") ||
      (url.protocol === "http:" && url.port === "80")
    )
      url.port = "";
    const drop = new Set([
      "utm_source",
      "utm_medium",
      "utm_campaign",
      "fbclid",
      "gclid",
    ]);
    [...url.searchParams.keys()].forEach((key) => {
      if (drop.has(key.toLowerCase()) || key.toLowerCase().startsWith("utm_"))
        url.searchParams.delete(key);
    });
    let path = url.pathname || "/";
    if (path.length > 1 && path.endsWith("/")) path = path.slice(0, -1);
    url.pathname = path;
    return url.toString();
  } catch {
    return value.trim();
  }
}
export function dedupeSources<T extends { final_url?: string; url?: string }>(
  sources: T[],
) {
  const seen = new Set<string>();
  return sources.filter((source) => {
    const key = canonicalUrl(source.final_url || source.url || "");
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function publicAssistantText(text: string) {
  const value = String(text || "");
  const cut = value.search(
    /<tool_call\b|<\/?function(?:_call)?\b|```(?:json|xml|tool)?\s*\{\s*"tool_calls"/i,
  );
  if (cut < 0) return value;
  return value.slice(0, cut).trim();
}
