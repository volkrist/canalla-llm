import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Api } from "./lib/api";
import {
  authErrorMessage,
  authState,
  logoutSession,
  refreshAccessToken,
  restoreSession,
  type AuthPhase,
} from "./lib/auth";
import {
  backendMessage,
  ensureBackend,
  isTauriRuntime,
  recoverBackend,
  recoveryDelay,
  restartBackend,
  RECOVERY_CALL_TIMEOUT_MS,
  withTimeout,
  type BackendRuntime,
} from "./lib/backend";
import { loadSettings } from "./lib/settings";
import { reconcileAutostart } from "./lib/autostart";
import { useBusy } from "./lib/busy";
import { useUpdates } from "./hooks/useUpdates";
import type { Health, LLMStatus, Settings, User } from "./types";
import AuthScreen from "./components/AuthScreen";
import Workspace from "./components/Workspace";
import SettingsDialog from "./components/SettingsDialog";

export default function App() {
  const [settings, setSettings] = useState(loadSettings);
  const bootRetries = useRef(0);
  const [session, setSession] = useState<{ token: string; user: User } | null>(
    null,
  );
  const [phase, setPhase] = useState<AuthPhase>("unknown");
  const [authError, setAuthError] = useState("");
  const [health, setHealth] = useState<Health | null>(null);
  const [llm, setLlm] = useState<LLMStatus | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [runtime, setRuntime] = useState<BackendRuntime | null>(null);
  const runtimeRef = useRef<BackendRuntime | null>(null);
  // The health monitor's effect must not re-subscribe on every runtime change; a ref keeps the
  // latest verdict available without making it a dependency.
  useEffect(() => {
    runtimeRef.current = runtime;
  }, [runtime]);
  const [recovering, setRecovering] = useState(false);
  const recoveryAttempts = useRef(0);
  // One owner for the update check: startup plus a periodic re-check, never blocking the app.
  const updateBusy = useBusy();
  const updates = useUpdates({
    enabled: settings.autoCheckUpdates,
    busy: updateBusy,
  });
  const api = useMemo(
    () =>
      new Api(settings.backendUrl, session?.token || null, () =>
        refreshAccessToken(settings.backendUrl),
      ),
    [settings.backendUrl, session?.token],
  );
  const startAuth = useCallback(async (url: string) => {
    setPhase("restoring");
    // The backend can answer health before its database and auth routes are ready, and a window
    // that finished booting in that window used to land on «Локальный сервер недоступен» with a
    // manual «Повторить». Two short retries absorb exactly that gap; a real failure still ends on
    // the honest error screen.
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        const restored = await restoreSession(url);
        if (restored) {
          setSession({ token: restored.access_token, user: restored.user });
          setPhase("authenticated");
          return;
        }
        const state = await authState(url);
        setPhase(state === "first_run" ? "first_run" : "anonymous");
        return;
      } catch (error) {
        if (attempt < 2) {
          await new Promise((resolve) => window.setTimeout(resolve, 1200));
          continue;
        }
        setAuthError(authErrorMessage(error));
        setPhase("error");
      }
    }
  }, []);
  const logout = useCallback(() => {
    void logoutSession(settings.backendUrl);
    setSession(null);
    setPhase("anonymous");
  }, [settings.backendUrl]);
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      if (!isTauriRuntime()) {
        setPhase("anonymous");
        return;
      }
      // The login entry follows the stored policy on every launch: a fresh installation registers
      // itself (the default is on) and an explicit «off» removes an entry the machine still has.
      void reconcileAutostart(settings.launchAtLogin);
      try {
        // A supervisor that is still booting (or one that stopped answering) must not freeze the
        // first paint: bounded, then the health poll below settles the window as soon as the
        // backend answers.
        const next = await withTimeout(
          ensureBackend(),
          RECOVERY_CALL_TIMEOUT_MS,
        );
        if (cancelled) return;
        if (!next) {
          setRuntime({
            state: "starting",
            ownership: "none",
            data_dir: "",
            diagnostic: "BOOT_IN_PROGRESS",
          });
          return;
        }
        setRuntime(next);
        if (next.state === "ready" && next.url) {
          const url = next.url;
          setSettings((prev) =>
            prev.backendUrl === url ? prev : { ...prev, backendUrl: url },
          );
          if (!cancelled) await startAuth(url);
        }
      } catch {
        if (!cancelled) {
          setRuntime({
            state: "error",
            ownership: "none",
            error: "backend_error",
            data_dir: "",
          });
          setPhase("error");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [startAuth]);
  useEffect(() => {
    // A backend that is slow rather than broken must not leave a dead end. The first launch used to
    // show «Локальный сервер не ответил вовремя» with nothing to press while the backend finished
    // its own startup seconds later. A bounded backoff asks again, and the banner offers an
    // explicit retry for the case where even that is not enough.
    if (!isTauriRuntime() || runtime?.state !== "error") return;
    if (bootRetries.current >= 10) return;
    let cancelled = false;
    const delay = Math.min(10000, 1000 * 2 ** Math.min(bootRetries.current, 4));
    const timer = window.setTimeout(() => {
      bootRetries.current += 1;
      void (async () => {
        try {
          const next = await ensureBackend();
          if (cancelled || !next) return;
          setRuntime(next);
          if (next.state === "ready" && next.url) {
            bootRetries.current = 0;
            const url = next.url;
            setSettings((prev) =>
              prev.backendUrl === url ? prev : { ...prev, backendUrl: url },
            );
            await startAuth(url);
          }
        } catch {
          if (!cancelled)
            setRuntime({
              state: "error",
              ownership: "none",
              error: "backend_error",
              data_dir: "",
            });
        }
      })();
    }, delay);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [runtime, startAuth]);
  useEffect(() => {
    let cancelled = false;
    setLlm(null);
    if (!session) return;
    const check = async () => {
      try {
        const next = await api.json<LLMStatus>("/llm/status");
        if (!cancelled) setLlm(next);
      } catch {
        if (!cancelled) setLlm(null);
      }
    };
    void check();
    const timer = setInterval(() => void check(), 3000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [api, session]);
  useEffect(() => {
    document.documentElement.dataset.theme = settings.theme;
  }, [settings.theme]);
  useEffect(() => {
    let cancelled = false;
    const publicApi = new Api(settings.backendUrl, null);
    setHealth(null);
    let recovering = false;
    const recover = async () => {
      if (!isTauriRuntime() || recovering) return;
      const attempt = recoveryAttempts.current;
      if (recoveryDelay(attempt) === null) return;
      // A backend that is still booting is not a failure. Escalating to the explicit restart —
      // which stops the owned sidecar before starting it — because a LIVE boot (Pod adoption
      // included) is slower than one call timeout is how three healthy boots were killed in a row
      // and the window ended up with no backend at all.
      if (attempt > 0 && runtimeRef.current?.state !== "error") return;
      recoveryAttempts.current = attempt + 1;
      recovering = true;
      setRecovering(true);
      try {
        const result = await recoverBackend(attempt);
        if (cancelled) return;
        if (result.state === "ready") {
          // The window owns the boot: a backend that came back must also finish booting. Updating
          // only the health snapshot left the app on «Запуск Canalla…» forever with a healthy
          // backend behind it — the same dead end as a failed first probe, one step later.
          const wasReady = runtimeRef.current?.state === "ready";
          const fresh = await finishBoot(wasReady);
          void fresh;
          await check();
          return;
        }
        if (recoveryDelay(recoveryAttempts.current) === null) {
          // The attempts are spent: say so and keep the explicit retry reachable, whatever the
          // previous snapshot claimed. A window left on «Запускаю локальный сервер…» with no
          // button is a dead end even when the backend never came up at all.
          setRuntime((prev) => ({
            state: "error",
            ownership: prev?.ownership ?? "none",
            url: null,
            port: null,
            pid: null,
            error: prev?.error ?? "BACKEND_START_FAILED",
            data_dir: prev?.data_dir ?? "",
            runtime_mode: prev?.runtime_mode,
            diagnostic: prev?.diagnostic ?? null,
          }));
          return;
        }
        recovering = false;
        await recover();
      } finally {
        if (!cancelled) setRecovering(false);
      }
    };
    // A local backend that died must come back by itself: the Desktop owns one restart per
    // session and this asks for it. The attempts are bounded, so a permanent failure ends as an
    // honest error on screen instead of a loop, and a recoverable crash needs no button.
    //
    // A backend that answered health while the window still believed it was starting is the other
    // half of the same problem: `ensure_backend` returns "starting" and nothing used to revisit it,
    // so a perfectly healthy process sat behind «Запуск Canalla…» forever. Health is the proof that
    // boot may finish, so the runtime snapshot and the session are settled right here.
    const finishBoot = async (
      wasReady = runtimeRef.current?.state === "ready",
    ) => {
      if (wasReady) return false;
      const fresh = await withTimeout(
        ensureBackend(),
        RECOVERY_CALL_TIMEOUT_MS,
      );
      if (cancelled || !fresh) return false;
      setRuntime(fresh);
      if (fresh.state === "ready" && fresh.url) {
        const url = fresh.url;
        setSettings((prev) =>
          prev.backendUrl === url ? prev : { ...prev, backendUrl: url },
        );
        await startAuth(url);
        return true;
      }
      return false;
    };
    const readHealth = async () => {
      try {
        const data = await publicApi.health();
        if (cancelled) return false;
        setHealth(data);
        recoveryAttempts.current = 0;
        await finishBoot();
        return true;
      } catch {
        return false;
      }
    };
    const check = async () => {
      if (await readHealth()) return;
      // One fast retry absorbs a blink: the composer and the status bar keep their state. A real
      // outage fails both attempts and is reported as offline, then the owned backend recovers.
      await new Promise((resolve) => window.setTimeout(resolve, 600));
      if (await readHealth()) return;
      if (!cancelled) {
        setHealth(null);
        void recover();
      }
    };
    void check();
    const timer = setInterval(() => void check(), 10000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [settings.backendUrl, startAuth]);
  function saveSettings(next: Settings) {
    localStorage.setItem("alex-settings", JSON.stringify(next));
    if (next.backendUrl !== settings.backendUrl) logout();
    setSettings(next);
    setShowSettings(false);
  }
  const banner = recovering ? backendMessage(null) : backendMessage(runtime);
  const tauriBlocked = isTauriRuntime() && runtime?.state !== "ready";
  const retry = () => void startAuth(settings.backendUrl);
  const restart = () =>
    void (async () => {
      bootRetries.current = 0;
      try {
        const next = await restartBackend();
        if (!next) return;
        setRuntime(next);
        if (next.state === "ready" && next.url) {
          const url = next.url;
          setSettings((prev) =>
            prev.backendUrl === url ? prev : { ...prev, backendUrl: url },
          );
          await startAuth(url);
        }
      } catch {
        setRuntime({
          state: "error",
          ownership: "none",
          error: "backend_error",
          data_dir: "",
        });
      }
    })();
  return (
    <>
      {banner ? (
        <div
          className={
            runtime?.state === "error"
              ? "runtime-banner error"
              : "runtime-banner"
          }
          role="status"
        >
          {banner}
          {runtime?.state === "error" ? (
            <button type="button" className="runtime-retry" onClick={restart}>
              Повторить запуск
            </button>
          ) : null}
        </div>
      ) : null}
      {tauriBlocked ? (
        runtime?.state === "error" ? null : (
          <div className="runtime-wait">Запуск Canalla…</div>
        )
      ) : phase === "authenticated" && session ? (
        <Workspace
          key={session.token}
          api={api}
          user={session.user}
          health={health}
          llm={llm}
          settings={settings}
          onLogout={logout}
          onSettings={() => setShowSettings(true)}
        />
      ) : phase === "restoring" ? (
        <div className="runtime-wait">Восстанавливаем сеанс…</div>
      ) : phase === "error" ? (
        <div className="auth-page">
          <div className="auth-panel">
            <form className="auth-form" onSubmit={retry}>
              <span className="eyebrow">CANALLA LLM</span>
              <h2>Не удалось войти</h2>
              <p>{authError || "Локальный сервер не ответил."}</p>
              <button className="primary auth-submit" type="submit">
                Повторить
              </button>
            </form>
          </div>
        </div>
      ) : (
        <AuthScreen
          key={settings.backendUrl + (phase === "first_run" ? "-first" : "")}
          base={settings.backendUrl}
          firstRun={phase === "first_run"}
          onLogin={(token, user) => {
            setSession({ token, user });
            setPhase("authenticated");
          }}
          onSettings={() => setShowSettings(true)}
        />
      )}
      {showSettings && (
        <SettingsDialog
          api={session ? api : undefined}
          userId={session?.user.id}
          value={settings}
          onSave={saveSettings}
          onClose={() => setShowSettings(false)}
          onLogout={logout}
          updates={updates}
        />
      )}
    </>
  );
}
