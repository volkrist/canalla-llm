// Settings → Обновления. Installation waits for an idle app in both modes.

import { useEffect, useState } from "react";
import { UPDATE_CHANNEL } from "../lib/updates";
import type { UpdateStore } from "../hooks/useUpdates";

function when(value: string | null): string {
  if (!value) return "ещё не проверялось";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "ещё не проверялось";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function UpdatesPanel({
  autoCheck,
  onAutoCheck,
  busy,
  updates,
}: {
  autoCheck: boolean;
  onAutoCheck: (value: boolean) => void;
  /** What the app is doing right now: an install waits for a safe point. */
  busy: boolean;
  /** The single update store, owned by the app so exactly one timer exists. */
  updates: UpdateStore;
}) {
  const { state, checkNow, download, install } = updates;
  const [manual, setManual] = useState(false);

  useEffect(() => {
    if (!autoCheck) void checkNow();
    // The panel opens with the state it has; the button refreshes it on demand.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const action = async (work: () => Promise<unknown>) => {
    setManual(true);
    try {
      await work();
    } finally {
      setManual(false);
    }
  };

  return (
    <section className="settings-section" aria-label="Обновления">
      <h3>Обновления</h3>
      <p className="muted">Канал обновлений — {UPDATE_CHANNEL}</p>
      <dl className="settings-facts">
        <div>
          <dt>Текущая версия</dt>
          <dd>{state.current ?? "—"}</dd>
        </div>
        <div>
          <dt>Доступная версия</dt>
          <dd>{state.available?.version ?? "нет"}</dd>
        </div>
        <div>
          <dt>Последняя проверка</dt>
          <dd>{when(state.checkedAt)}</dd>
        </div>
      </dl>

      <label className="settings-toggle">
        <input
          type="checkbox"
          checked={autoCheck}
          onChange={(event) => onAutoCheck(event.target.checked)}
        />
        <span>Скачивать и устанавливать обновления автоматически</span>
      </label>
      <p className="muted">
        {autoCheck
          ? "Во время простоя Canalla сама скачает и установит новую версию, затем перезапустится. Выполняющиеся задачи не прервутся."
          : "Чтобы обновить Canalla вручную, нажмите «Проверить обновления», затем «Скачать» и «Перезапустить и обновить»."}
      </p>

      {state.available?.notes ? (
        <details className="compact-details" open>
          <summary>Что нового в {state.available.version}</summary>
          <p className="muted">{state.available.notes}</p>
        </details>
      ) : null}

      {state.phase === "downloading" ? (
        <p className="muted" role="status" data-testid="update-progress">
          Скачивание обновления · {state.progress}%
        </p>
      ) : null}

      {state.message ? (
        <p
          className="settings-note"
          role="alert"
          data-testid={
            state.phase === "refused" ? "update-refused" : "update-message"
          }
          data-reason={state.refusal ?? undefined}
        >
          {state.message}
        </p>
      ) : null}

      <div className="settings-actions">
        <button
          type="button"
          className="status-action"
          disabled={
            manual ||
            state.phase === "checking" ||
            state.phase === "downloading"
          }
          onClick={() => void action(checkNow)}
        >
          {state.phase === "checking" ? "Проверяю…" : "Проверить обновления"}
        </button>
        {state.phase === "available" ? (
          <button
            type="button"
            className="status-action"
            disabled={manual}
            onClick={() => void action(download)}
          >
            Скачать {state.available?.version}
          </button>
        ) : null}
        {state.phase === "ready" ? (
          <button
            type="button"
            className="primary"
            data-testid="update-install"
            disabled={manual || busy}
            onClick={() => void action(install)}
          >
            Перезапустить и обновить
          </button>
        ) : null}
      </div>

      {state.phase === "ready" && busy ? (
        <p className="muted">
          {autoCheck
            ? "Обновление скачано. Canalla дождётся завершения работы, установит обновление и перезапустится."
            : "Обновление скачано. Когда текущая операция завершится, нажмите «Перезапустить и обновить»."}
        </p>
      ) : null}
    </section>
  );
}
