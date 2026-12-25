import { useEffect, useRef, useState } from "react";
import { ApiError, type Api } from "../lib/api";
import {
  categoryLabel,
  categoryNotice,
  confirmPayload,
  decisionOf,
  rememberNotice,
  REMEMBERABLE_CATEGORIES,
  splitPending,
  type ConfirmResponse,
  type Decision,
} from "../lib/permissions";
import {
  familyOf,
  isPendingConfirmation,
  networkLabel,
  summarizeFamily,
  toolErrors,
  toolStates,
  type ToolRun,
} from "../lib/tools";

const EXPLAIN_KEYS = [
  "task",
  "step",
  "reason",
  "action_detail",
  "target",
  "consequences",
  "risk_level",
  "elevation_required",
] as const;

const EXPLAIN_LABELS: Record<(typeof EXPLAIN_KEYS)[number], string> = {
  task: "Задача",
  step: "Шаг",
  reason: "Причина",
  action_detail: "Действие",
  target: "Объект",
  consequences: "Риск",
  risk_level: "Уровень риска",
  elevation_required: "Требуется UAC/admin",
};

const DECIDED_LABELS: Record<"approved" | "stopped", string> = {
  approved: "Разрешено. Продолжаю…",
  stopped: "Отменено.",
};

/** A backend refusal has to read like a refusal, not like "HTTP 409". */
function confirmFailure(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return error instanceof Error ? error.message : "Подтверждение не принято";
  }
  const known = toolErrors[error.message];
  if (known) return known;
  if (/^[a-z0-9_]+$/.test(error.message)) {
    return `Разрешение не принято: ${error.message.replaceAll("_", " ")}.`;
  }
  return error.message;
}

function formatCost(run: ToolRun) {
  if (run.cost_actual != null)
    return ` · фактически $${Number(run.cost_actual).toFixed(4)}`;
  if (run.cost_estimate != null)
    return ` · оценка $${Number(run.cost_estimate).toFixed(4)}`;
  return "";
}

function ConfirmationCopy({ run }: { run: ToolRun }) {
  const risk = run.risk_level || run.input_summary.risk_level || "";
  const summary = run.input_summary;
  if (risk === "CRITICAL") {
    return (
      <>
        <h3>Высокий риск</h3>
        <p>
          <strong>Зачем:</strong> {summary.reason}
        </p>
        <p>
          <strong>Точное действие:</strong>{" "}
          {summary.action_detail || run.tool_name}
        </p>
        <p>
          <strong>Affected target:</strong> {summary.target}
        </p>
        <p>
          <strong>Irreversible consequences:</strong> {summary.consequences}
        </p>
      </>
    );
  }
  if (risk === "SENSITIVE") {
    return (
      <>
        <h3>Canalla LLM хочет выполнить чувствительное действие</h3>
        <p>
          <strong>Зачем:</strong> {summary.reason}
        </p>
        <p>
          <strong>Что изменится:</strong>{" "}
          {summary.action_detail || run.tool_name}
        </p>
        <p>
          <strong>Риск:</strong> {summary.consequences}
        </p>
      </>
    );
  }
  return (
    <>
      <h3>Canalla LLM хочет выполнить:</h3>
      <p>{summary.action_detail || summary.target || run.tool_name}</p>
    </>
  );
}

function RunDetails({
  run,
  busy,
  error,
  hideError = false,
  onConfirm,
  remember,
  onRemember,
  rememberCategory,
  onRememberCategory,
}: {
  run: ToolRun;
  busy: string | null;
  error?: string;
  hideError?: boolean;
  onConfirm: (id: string, allow: boolean) => void;
  remember?: boolean;
  onRemember?: (id: string, value: boolean) => void;
  rememberCategory?: boolean;
  onRememberCategory?: (id: string, value: boolean) => void;
}) {
  const risk = run.risk_level || run.input_summary.risk_level || "";
  const critical = risk === "CRITICAL";
  const waiting = run.status === "waiting_confirmation";
  const allowLabel = critical
    ? "Я понимаю риск — разрешить один раз"
    : "Разрешить один раз";
  const pendingClick = busy === run.id;
  return (
    <div>
      <p>
        {run.tool_name} · {toolStates[run.status] || run.status}
        {formatCost(run)}
        {run.origin === "server_policy" ? " · политика сервера" : ""}
        {networkLabel(run) ? ` · ${networkLabel(run)}` : ""}
      </p>
      {!waiting && run.input_summary.action_detail && (
        <p>{run.input_summary.action_detail}</p>
      )}
      {!hideError && run.error_code && run.error_code !== error && (
        <p>{toolErrors[run.error_code] || "Операция не выполнена"}</p>
      )}
      {run.result_metadata.supplier_stop_confirmed === false && (
        <p role="alert">
          Остановка у провайдера не подтверждена. Проверьте TinyFish.
        </p>
      )}
      {waiting && (
        <div
          role="alertdialog"
          aria-label="Подтвердить внешнее действие"
          aria-busy={pendingClick}
          className="tool-confirm"
        >
          <ConfirmationCopy run={run} />
          {EXPLAIN_KEYS.some((key) => run.input_summary[key]) ? (
            <>
              {EXPLAIN_KEYS.map((key) =>
                run.input_summary[key] ? (
                  <p key={key}>
                    <strong>{EXPLAIN_LABELS[key]}:</strong>{" "}
                    {run.input_summary[key]}
                  </p>
                ) : null,
              )}
              {Object.entries(run.input_summary)
                .filter(
                  ([key]) => !(EXPLAIN_KEYS as readonly string[]).includes(key),
                )
                .map(([key, value]) => (
                  <p key={key}>
                    <strong>{key}:</strong> {value}
                  </p>
                ))}
            </>
          ) : (
            Object.entries(run.input_summary).map(([key, value]) => (
              <p key={key}>
                <strong>{key}:</strong> {value}
              </p>
            ))
          )}
          {networkLabel(run) && <p>{networkLabel(run)}</p>}
          <p>
            Провайдер: {run.provider}. Это разрешение действует один раз и
            только для этого точного payload. Если команда, путь или аргументы
            изменятся, Canalla спросит снова.
          </p>
          {!critical && (
            <p>
              <label>
                <input
                  type="checkbox"
                  checked={!!remember}
                  disabled={pendingClick}
                  onChange={(event) =>
                    onRemember?.(run.id, event.target.checked)
                  }
                />{" "}
                Запомнить мой выбор для этого рабочего пространства
              </label>
            </p>
          )}
          {!critical &&
            run.category &&
            REMEMBERABLE_CATEGORIES.has(run.category) && (
              <p>
                <label>
                  <input
                    type="checkbox"
                    checked={!!rememberCategory}
                    disabled={pendingClick}
                    onChange={(event) =>
                      onRememberCategory?.(run.id, event.target.checked)
                    }
                  />{" "}
                  Разрешить все действия категории «
                  {categoryLabel(run.category)}» в этом рабочем пространстве
                </label>
                <span className="field-help">
                  {" "}
                  Действует только здесь и только для обычных обратимых
                  действий. Необратимые операции, учётные данные и повышение
                  прав всегда спросят отдельно.
                </span>
              </p>
            )}
          <button
            type="button"
            disabled={pendingClick}
            onClick={() => onConfirm(run.id, true)}
          >
            {pendingClick
              ? "Отправляю разрешение…"
              : rememberCategory && !critical
                ? "Разрешить категорию здесь"
                : remember && !critical
                  ? "Разрешить и запомнить здесь"
                  : allowLabel}
          </button>
          <button
            type="button"
            disabled={pendingClick}
            onClick={() => onConfirm(run.id, false)}
          >
            Отмена
          </button>
        </div>
      )}
    </div>
  );
}

function DecidedNote({ run, decided }: { run: ToolRun; decided: string }) {
  return (
    <p role="status" className="tool-decided">
      <strong>{run.tool_name}:</strong> {decided}
    </p>
  );
}

function CollapsedFamily({
  family,
  runs,
  busy,
  error,
  hidden,
  onConfirm,
  remember,
  onRemember,
  rememberCategory,
  onRememberCategory,
}: {
  family: "web" | "tor" | "computer";
  runs: ToolRun[];
  busy: string | null;
  error?: string;
  hidden?: Set<string>;
  onConfirm: (id: string, allow: boolean) => void;
  remember: Record<string, boolean>;
  onRemember: (id: string, value: boolean) => void;
  rememberCategory: Record<string, boolean>;
  onRememberCategory: (id: string, value: boolean) => void;
}) {
  if (!runs.length) return null;
  return (
    <details className="tool-summary">
      <summary>{summarizeFamily(family, runs)}</summary>
      {runs.map((run) => (
        <RunDetails
          key={run.id}
          run={run}
          busy={busy}
          error={error}
          hideError={hidden?.has(run.id)}
          onConfirm={onConfirm}
          remember={!!remember[run.id]}
          onRemember={onRemember}
          rememberCategory={!!rememberCategory[run.id]}
          onRememberCategory={onRememberCategory}
        />
      ))}
    </details>
  );
}

export default function ToolActivity({
  api,
  runs,
  state,
  error,
  onRefresh,
}: {
  api: Api;
  runs: ToolRun[];
  state: string;
  error?: string;
  /** Re-read the runs and the task after an answer, and while a dialog is open. */
  onRefresh?: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState("");
  const [notice, setNotice] = useState("");
  const [remember, setRemember] = useState<Record<string, boolean>>({});
  // Answered locally until the backend list catches up. This is what makes the dialog close on
  // the click itself: the panel never waits for a poll to acknowledge a decision it already got.
  const [decided, setDecided] = useState<Record<string, Decision>>({});
  const [rememberCategory, setRememberCategory] = useState<
    Record<string, boolean>
  >({});

  const refresh = useRef(onRefresh);
  refresh.current = onRefresh;

  async function confirm(id: string, allow: boolean) {
    if (busy) return; // one decision at a time; a double click is not a second action
    setBusy(id);
    setFailure("");
    setNotice("");
    const rememberIt = allow && !!remember[id];
    const categoryIt = allow && !!rememberCategory[id];
    try {
      const result = await api.json<ConfirmResponse>(
        "/tools/runs/" + id + "/confirm",
        {
          method: "POST",
          body: JSON.stringify(confirmPayload(allow, rememberIt, categoryIt)),
        },
      );
      setDecided((previous) => ({ ...previous, [id]: decisionOf(result) }));
      const saved =
        categoryNotice(allow, categoryIt, result) ||
        rememberNotice(allow, rememberIt, result);
      if (saved) setNotice(saved);
      await refresh.current?.();
    } catch (e) {
      setFailure(confirmFailure(e));
    } finally {
      setBusy(null);
    }
  }

  const pending = runs.filter(isPendingConfirmation);
  const { open, answered } = splitPending(pending, decided);

  // While a dialog is on screen (or its answer is still landing) ask again, so the task status
  // and the run list follow the approval without a manual reload.
  const poll = open.length > 0 || busy !== null;
  useEffect(() => {
    if (!poll || !refresh.current) return;
    const timer = window.setInterval(() => {
      void refresh.current?.();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [poll]);

  const rest = runs.filter((run) => !isPendingConfirmation(run));
  // One message per error code: a run's own detail and the global banner must never render the
  // same sentence twice (Playwright strict mode caught the duplicate, and so would a reader).
  // The banner is outside the collapsed groups, so it is the one guaranteed-visible copy.
  // A historical failure belongs to its own run. Replaying it after a
  // successful retry (or reopening the chat) makes the provider look offline.
  const bannerError =
    error || (state === "failed" ? rest.at(-1)?.error_code : "");
  const seenCodes = new Set<string>();
  const hidden = new Set<string>();
  for (const run of rest) {
    if (!run.error_code) continue;
    if (run.error_code === bannerError || seenCodes.has(run.error_code)) {
      hidden.add(run.id);
    } else {
      seenCodes.add(run.error_code);
    }
  }
  const web = rest.filter((run) => familyOf(run) === "web");
  const tor = rest.filter((run) => familyOf(run) === "tor");
  const computer = rest.filter((run) => familyOf(run) === "computer");
  const other = rest.filter((run) => familyOf(run) === "other");
  if (!runs.length && !error && !state) return null;
  return (
    <section className="tool-activity" aria-label="Работа инструментов">
      {state && <p role="status">{toolStates[state] || state}</p>}
      {bannerError && (
        <p role="status">
          {toolErrors[bannerError] ||
            `Инструмент не выполнен: ${bannerError}. Ответ может быть без web-источников.`}
        </p>
      )}
      {open.map((run) => (
        <RunDetails
          key={run.id}
          run={run}
          busy={busy}
          error={error}
          onConfirm={confirm}
          remember={!!remember[run.id]}
          onRemember={(id, value) =>
            setRemember((previous) => ({ ...previous, [id]: value }))
          }
          rememberCategory={!!rememberCategory[run.id]}
          onRememberCategory={(id, value) =>
            setRememberCategory((previous) => ({ ...previous, [id]: value }))
          }
        />
      ))}
      {answered.map((run) => (
        <DecidedNote
          key={run.id}
          run={run}
          decided={DECIDED_LABELS[decided[run.id]]}
        />
      ))}
      <CollapsedFamily
        family="web"
        runs={web}
        busy={busy}
        error={error}
        hidden={hidden}
        onConfirm={confirm}
        remember={remember}
        onRemember={(id, value) =>
          setRemember((previous) => ({ ...previous, [id]: value }))
        }
        rememberCategory={rememberCategory}
        onRememberCategory={(id, value) =>
          setRememberCategory((previous) => ({ ...previous, [id]: value }))
        }
      />
      <CollapsedFamily
        family="tor"
        runs={tor}
        busy={busy}
        error={error}
        hidden={hidden}
        onConfirm={confirm}
        remember={remember}
        onRemember={(id, value) =>
          setRemember((previous) => ({ ...previous, [id]: value }))
        }
        rememberCategory={rememberCategory}
        onRememberCategory={(id, value) =>
          setRememberCategory((previous) => ({ ...previous, [id]: value }))
        }
      />
      <CollapsedFamily
        family="computer"
        runs={computer}
        busy={busy}
        error={error}
        hidden={hidden}
        onConfirm={confirm}
        remember={remember}
        onRemember={(id, value) =>
          setRemember((previous) => ({ ...previous, [id]: value }))
        }
        rememberCategory={rememberCategory}
        onRememberCategory={(id, value) =>
          setRememberCategory((previous) => ({ ...previous, [id]: value }))
        }
      />
      {other.map((run) => (
        <RunDetails
          key={run.id}
          run={run}
          busy={busy}
          error={error}
          hideError={hidden.has(run.id)}
          onConfirm={confirm}
          remember={!!remember[run.id]}
          onRemember={(id, value) =>
            setRemember((previous) => ({ ...previous, [id]: value }))
          }
          rememberCategory={!!rememberCategory[run.id]}
          onRememberCategory={(id, value) =>
            setRememberCategory((previous) => ({ ...previous, [id]: value }))
          }
        />
      ))}
      {notice && <p role="status">{notice}</p>}
      {failure && <p role="alert">{failure}</p>}
    </section>
  );
}
