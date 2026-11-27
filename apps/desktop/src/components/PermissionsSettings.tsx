import { useEffect, useState } from "react";
import type { Api } from "../lib/api";

/**
 * «Настройки → Автономность и разрешения».
 *
 * Three real, persisted modes. They are not labels: the backend reads `autonomy_mode` before it
 * applies a saved rule, and `computer_mode` decides whether ordinary in-workspace actions still
 * ask. The GPU block is the same user policy the compute controller already enforces — this panel
 * only edits it, and it can never widen the technical bounds.
 */

interface ToolPreferences {
  autonomy_mode?: "ask" | "remember" | "trusted";
  computer_mode?: "off" | "ask" | "trusted";
  workspace_roots?: string[];
  [key: string]: unknown;
}

interface Rule {
  id: string;
  tool_name: string;
  workspace: string;
  capability: string;
  constraints: Record<string, unknown>;
  created_at?: string | null;
  last_used_at?: string | null;
  uses: number;
  revoked: boolean;
}

interface ComputePreferences {
  selection: "automatic" | "manual";
  strategy?: string;
  min_vram_gb: number;
  max_hourly_price: number;
  session_budget: number;
  auto_stop_minutes: number;
  gpu_id?: string | null;
  auto_connect?: boolean;
  auto_search: boolean;
  search_interval: number;
  auto_start: boolean;
  [key: string]: unknown;
}

interface ComputeStatus {
  datacenter?: string;
  policy?: {
    datacenters?: Array<{
      datacenter: string;
      volume_id: string;
      community_capable?: boolean;
    }>;
  };
}

const MODES: Array<{
  value: "ask" | "remember" | "trusted";
  title: string;
  help: string;
}> = [
  {
    value: "ask",
    title: "Спрашивать каждый раз",
    help: "Сохранённые правила остаются в списке, но не применяются: любое чувствительное действие требует нажатия.",
  },
  {
    value: "remember",
    title: "Запоминать разрешения для отдельных действий",
    help: "Галочка «Запомнить мой выбор» в окне разрешения создаёт правило для этого инструмента в этом рабочем пространстве.",
  },
  {
    value: "trusted",
    title:
      "Автоматически разрешать подходящие действия в доверенном рабочем пространстве",
    help: "То же, что «Запоминать», плюс обычные действия с файлами и процессы внутри доверенных папок идут без окна. Действия вне папок, с повышением прав и необратимые (CRITICAL) всегда спрашивают.",
  },
];

function when(value?: string | null) {
  if (!value) return "ещё не использовалось";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("ru-RU");
}

export default function PermissionsSettings({ api }: { api: Api }) {
  const [tools, setTools] = useState<ToolPreferences | null>(null);
  const [compute, setCompute] = useState<ComputePreferences | null>(null);
  const [status, setStatus] = useState<ComputeStatus | null>(null);
  const [rules, setRules] = useState<Rule[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    setError("");
    try {
      const [toolPrefs, computePrefs, computeStatus, saved] = await Promise.all(
        [
          api.json<ToolPreferences>("/tools/preferences"),
          api.json<ComputePreferences>("/compute/preferences"),
          api.json<ComputeStatus>("/compute/status").catch(() => null),
          api.json<Rule[]>("/tools/permissions"),
        ],
      );
      setTools(toolPrefs);
      setCompute(computePrefs);
      setStatus(computeStatus);
      setRules(saved);
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Не удалось прочитать настройки",
      );
    }
  }

  useEffect(() => {
    void load();
  }, [api]);

  async function saveTools(patch: Partial<ToolPreferences>, message: string) {
    if (!tools) return;
    const previous = tools;
    // The click is acknowledged at once; the server answer replaces the optimistic value and a
    // refusal puts the old one back with its reason.
    setTools({ ...tools, ...patch });
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const body = { ...previous, ...patch };
      const saved = await api.json<ToolPreferences>("/tools/preferences", {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setTools(saved);
      setNotice(message);
    } catch (e) {
      setTools(previous);
      setError(e instanceof Error ? e.message : "Не удалось сохранить режим");
    } finally {
      setBusy(false);
    }
  }

  async function chooseMode(mode: "ask" | "remember" | "trusted") {
    const patch: Partial<ToolPreferences> = { autonomy_mode: mode };
    if (mode === "trusted") patch.computer_mode = "trusted";
    if (mode === "ask" && tools?.computer_mode === "trusted")
      patch.computer_mode = "ask";
    await saveTools(patch, "Режим разрешений сохранён.");
  }

  async function saveCompute(
    patch: Partial<ComputePreferences>,
    message: string,
  ) {
    if (!compute) return;
    const previous = compute;
    setCompute({ ...compute, ...patch });
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const saved = await api.json<ComputePreferences>("/compute/preferences", {
        method: "PUT",
        body: JSON.stringify({ ...previous, ...patch }),
      });
      setCompute(saved);
      setNotice(message);
    } catch (e) {
      setCompute(previous);
      setError(
        e instanceof Error ? e.message : "Не удалось сохранить настройки GPU",
      );
    } finally {
      setBusy(false);
    }
  }

  async function revokeRule(rule: Rule) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api.json("/tools/permissions/" + encodeURIComponent(rule.id), {
        method: "DELETE",
      });
      setRules((previous) =>
        previous.map((item) =>
          item.id === rule.id ? { ...item, revoked: true } : item,
        ),
      );
      setNotice("Правило отозвано: это действие снова спросит разрешение.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось отозвать правило");
    } finally {
      setBusy(false);
    }
  }

  async function revokeAll() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api.json<{ revoked: number }>("/tools/permissions", {
        method: "DELETE",
      });
      setRules((previous) =>
        previous.map((item) => ({ ...item, revoked: true })),
      );
      setNotice(`Отозвано правил: ${result.revoked}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось отозвать правила");
    } finally {
      setBusy(false);
    }
  }

  if (!tools || !compute) {
    return error ? (
      <p role="alert">{error}</p>
    ) : (
      <p className="muted">Читаю настройки разрешений…</p>
    );
  }

  const mode = tools.autonomy_mode || "remember";
  const active = rules.filter((rule) => !rule.revoked);
  const volumes = status?.policy?.datacenters || [];

  return (
    <div className="permissions-settings" data-testid="permissions-settings">
      <h3>Автономность</h3>
      {MODES.map((item) => (
        <label key={item.value} className="settings-choice">
          <input
            type="radio"
            name="autonomy-mode"
            value={item.value}
            checked={mode === item.value}
            disabled={busy}
            onChange={() => void chooseMode(item.value)}
          />
          <span>
            <strong>{item.title}</strong>
            <br />
            <span className="field-help">{item.help}</span>
          </span>
        </label>
      ))}

      <h3>Сохранённые разрешения</h3>
      {active.length === 0 ? (
        <p className="muted">
          Пока нет сохранённых правил. В окне разрешения отметьте «Запомнить мой
          выбор для этого рабочего пространства».
        </p>
      ) : (
        <ul className="permission-list" data-testid="permission-list">
          {active.map((rule) => (
            <li key={rule.id}>
              <p>
                <strong>{rule.tool_name}</strong> ·{" "}
                {rule.workspace || "без рабочего пространства"}
                {rule.constraints?.host
                  ? ` · только ${rule.constraints.host}`
                  : ""}
              </p>
              <p className="field-help">
                Использований: {rule.uses} · последний раз:{" "}
                {when(rule.last_used_at)} · создано: {when(rule.created_at)}
              </p>
              <button
                type="button"
                disabled={busy}
                onClick={() => void revokeRule(rule)}
              >
                Отозвать
              </button>
            </li>
          ))}
        </ul>
      )}
      {rules.some((rule) => rule.revoked) && (
        <p className="field-help">
          Отозвано правил: {rules.filter((rule) => rule.revoked).length}. Они
          остаются в журнале и больше не применяются.
        </p>
      )}
      {active.length > 0 && (
        <button type="button" disabled={busy} onClick={() => void revokeAll()}>
          Удалить все сохранённые правила
        </button>
      )}

      <h3>Запуск GPU</h3>
      <label className="settings-toggle">
        <input
          type="checkbox"
          checked={!!compute.auto_start}
          disabled={busy}
          data-testid="gpu-auto-start"
          onChange={(event) =>
            void saveCompute(
              { auto_start: event.target.checked },
              event.target.checked
                ? "GPU будет запускаться автоматически в пределах этих настроек."
                : "Запуск GPU снова спросит подтверждение.",
            )
          }
        />
        <span>Автоматически разрешать запуск GPU в пределах моих настроек</span>
      </label>
      <p className="field-help">
        Это разрешение никогда не пополняет баланс, не создаёт новый Network
        Volume и не удаляет данные. Оно действует только на существующей карте в
        пределах лимита цены и одного Pod.
      </p>
      <label>
        Максимальная цена GPU за час, $
        <input
          type="number"
          min={0.5}
          max={2.19}
          step={0.01}
          value={compute.max_hourly_price}
          disabled={busy}
          onChange={(event) =>
            setCompute({
              ...compute,
              max_hourly_price: Number(event.target.value),
            })
          }
        />
      </label>
      <p className="field-help">
        Технический максимум этого поля — $2.19/ч. Автоматический выбор берёт
        самую дешёвую подходящую карту внутри вашего лимита.
      </p>
      <label>
        Бюджет одной сессии, $
        <input
          type="number"
          min={0.1}
          step={0.1}
          value={compute.session_budget}
          disabled={busy}
          onChange={(event) =>
            setCompute({
              ...compute,
              session_budget: Number(event.target.value),
            })
          }
        />
      </label>
      <label>
        Остановить неиспользуемый Pod через
        <select
          value={compute.auto_stop_minutes}
          disabled={busy}
          onChange={(event) =>
            setCompute({
              ...compute,
              auto_stop_minutes: Number(event.target.value),
            })
          }
        >
          {[0, 5, 10, 15, 30].map((minutes) => (
            <option key={minutes} value={minutes}>
              {minutes === 0 ? "никогда" : `${minutes} мин`}
            </option>
          ))}
        </select>
      </label>
      <p className="field-help" data-testid="gpu-volume-note">
        Одновременно разрешён один Pod. Разрешённые тома (только существующие,
        новые не создаются):{" "}
        {volumes.length
          ? volumes
              .map((item) => `${item.volume_id || "—"} · ${item.datacenter}`)
              .join(", ")
          : status?.datacenter || "том этой установки"}
        .
      </p>
      <button
        type="button"
        disabled={busy}
        onClick={() => void saveCompute({}, "Настройки запуска GPU сохранены.")}
      >
        Сохранить параметры GPU
      </button>

      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
