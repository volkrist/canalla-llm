// The update state machine: one owner of the periodic check, so no component invents its own timer.
//
// Nothing here blocks startup: the first check runs after mount, the next one hours later, and a
// failure only lands in `message` - an app that cannot reach the update server keeps working.

import { useCallback, useEffect, useRef, useState } from "react";
import { isTauriRuntime } from "../lib/backend";
import { isBusy } from "../lib/busy";
import {
  checkForUpdate,
  currentVersion,
  downloadUpdate,
  installAndRestart,
  installDecision,
  UPDATE_CHECK_INTERVAL_MS,
  type UpdateInfo,
  type UpdateRefusal,
} from "../lib/updates";

export type UpdatePhase =
  | "idle"
  | "checking"
  | "available"
  | "downloading"
  | "ready"
  | "refused"
  | "error";

export interface UpdateState {
  phase: UpdatePhase;
  current: string | null;
  available: UpdateInfo | null;
  /** Set when the endpoint offered an artifact that is not bound to the version it declared. */
  refusal: UpdateRefusal | null;
  progress: number;
  message: string;
  checkedAt: string | null;
}

const EMPTY: UpdateState = {
  phase: "idle",
  current: null,
  available: null,
  refusal: null,
  progress: 0,
  message: "",
  checkedAt: null,
};

export type UpdateStore = ReturnType<typeof useUpdates>;

export function useUpdates(options: { enabled: boolean; busy: boolean }) {
  const [state, setState] = useState<UpdateState>(EMPTY);
  const { enabled, busy } = options;
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const operation = useRef<"check" | "download" | "install" | null>(null);
  const ready = useRef(false);

  const checkNow = useCallback(async (): Promise<UpdateState> => {
    if (!isTauriRuntime() || operation.current || ready.current) return EMPTY;
    operation.current = "check";
    setState((prev) => ({ ...prev, phase: "checking", message: "" }));
    const version = await currentVersion().catch(() => null);
    const result = await checkForUpdate();
    const next: UpdateState = {
      phase:
        result.status === "available"
          ? "available"
          : result.status === "refused"
            ? "refused"
            : result.status === "error"
              ? "error"
              : "idle",
      current: version,
      available: result.status === "available" ? result.update : null,
      refusal: result.status === "refused" ? result.reason : null,
      progress: 0,
      message:
        result.status === "error" || result.status === "refused"
          ? result.message
          : "",
      checkedAt: new Date().toISOString(),
    };
    operation.current = null;
    setState(next);
    return next;
  }, []);

  const download = useCallback(async () => {
    if (operation.current || ready.current) return;
    operation.current = "download";
    setState((prev) => ({
      ...prev,
      phase: "downloading",
      progress: 0,
      message: "",
    }));
    const result = await downloadUpdate((percent) =>
      setState((prev) => ({ ...prev, progress: percent })),
    );
    operation.current = null;
    ready.current = result.ok;
    setState((prev) =>
      result.ok
        ? { ...prev, phase: "ready", progress: 100, message: "" }
        : { ...prev, phase: "error", message: result.message },
    );
  }, []);

  const install = useCallback(async () => {
    if (operation.current) return false;
    const decision = installDecision(
      busyRef.current || isBusy(),
      state.phase === "ready",
    );
    if (!decision.allowed) {
      setState((prev) => ({ ...prev, message: decision.reason ?? "" }));
      return false;
    }
    operation.current = "install";
    const result = await installAndRestart();
    if (!result.ok) {
      operation.current = null;
      ready.current = false;
    }
    if (!result.ok)
      setState((prev) => ({
        ...prev,
        phase: "error",
        message: result.message,
      }));
    return result.ok;
  }, [state.phase]);

  useEffect(() => {
    if (!enabled || busy || !isTauriRuntime()) return;
    if (state.phase === "available") {
      void download();
      return;
    }
    if (state.phase !== "ready") return;
    // Allow a full quiet minute after a download, a task or the last interaction.
    let timer: number;
    const schedule = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        if (
          busyRef.current ||
          isBusy() ||
          document.querySelector('dialog[open], [role="dialog"]')
        ) {
          schedule();
          return;
        }
        void install();
      }, 60_000);
    };
    const events = ["pointerdown", "keydown", "input", "wheel"];
    events.forEach((name) => window.addEventListener(name, schedule, true));
    schedule();
    return () => {
      window.clearTimeout(timer);
      events.forEach((name) =>
        window.removeEventListener(name, schedule, true),
      );
    };
  }, [enabled, busy, state.phase, download, install]);

  useEffect(() => {
    if (!enabled || !isTauriRuntime()) return;
    let alive = true;
    void checkNow();
    const timer = window.setInterval(() => {
      if (alive) void checkNow();
    }, UPDATE_CHECK_INTERVAL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [enabled, checkNow]);

  return { state, checkNow, download, install };
}
