import { useCallback, useEffect, useRef, useState } from "react";
import { Api, ApiError } from "../lib/api";
import type { Chat, Message } from "../types";
import type {
  ToolRun,
  WebMode,
  ComputerMode,
  TorMode,
  AutonomousTask,
} from "../lib/tools";
import { publicAssistantText } from "../lib/tools";
import { awaitsLateAnswer } from "../lib/late-answer";

type SendAction = { kind: "resend" | "regenerate"; messageId: string };
type PendingSend = {
  content: string;
  action?: SendAction;
  mode?: WebMode;
  resumeTaskId?: string;
};
type StreamState = {
  chatId: string;
  controller: AbortController;
  content: string;
  assistantId: string | null;
  assistant: Message | null;
  runs: ToolRun[];
};

export function useChat(api: Api, onExpired: () => void) {
  const [chats, setChats] = useState<Chat[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [queued, setQueued] = useState(false);
  const [phase, setPhase] = useState("idle");
  const [error, setError] = useState("");
  const [webMode, setWebMode] = useState<WebMode>("auto");
  const [torMode, setTorMode] = useState<TorMode>("auto");
  const [computerMode, setComputerMode] = useState<ComputerMode>("ask");
  const savingComputer = useRef(false);
  // A late preferences response must not undo an explicit selection in this chat.
  const edits = useRef({ web: 0, tor: 0, computer: 0 });
  const [webState, setWebState] = useState("");
  const [webError, setWebError] = useState("");
  const [toolRuns, setToolRuns] = useState<ToolRun[]>([]);
  const [task, setTask] = useState<AutonomousTask | null>(null);
  const [tasks, setTasks] = useState<AutonomousTask[]>([]);
  // The task id whose answer is produced by the backend queue monitor (after WAITING_LLM).
  // A stream is not open at that point, so this poll is what brings the late answer in.
  const [recovering, setRecovering] = useState<string | null>(null);
  // Serialised runs of the last poll, so a slow tick that finds the same list does not re-render.
  const lastRuns = useRef("");
  useEffect(() => {
    let live = true;
    let request = 0;
    const refresh = () => {
      const current = ++request;
      const before = { ...edits.current };
      void api
        .json<{
          default_mode: WebMode;
          computer_mode: ComputerMode;
          tor_mode: TorMode;
        }>("/tools/preferences")
        .then((value) => {
          if (live && current === request) {
            if (before.web === edits.current.web)
              setWebMode(value.default_mode);
            if (
              value.computer_mode &&
              before.computer === edits.current.computer &&
              !savingComputer.current
            )
              setComputerMode(value.computer_mode);
            if (value.tor_mode && before.tor === edits.current.tor)
              setTorMode(value.tor_mode);
          }
        })
        .catch(() => {});
    };
    refresh();
    window.addEventListener("alex-tools-settings", refresh);
    return () => {
      live = false;
      window.removeEventListener("alex-tools-settings", refresh);
    };
  }, [api]);
  const active = useRef(true);
  const selecting = useRef(0);
  const selectedRef = useRef<string | null>(null);
  const streamRef = useRef<StreamState | null>(null);
  const pendingRef = useRef<PendingSend | null>(null);
  const handleError = useCallback(
    (e: unknown) => {
      if (!active.current) return;
      if (e instanceof ApiError && e.status === 401) {
        onExpired();
        return;
      }
      setError(e instanceof Error ? e.message : "Не удалось выполнить запрос");
    },
    [onExpired],
  );

  useEffect(() => {
    selectedRef.current = selected;
  }, [selected]);

  useEffect(() => {
    active.current = true;
    let cancelled = false;
    api
      .chats()
      .then((data) => {
        if (!cancelled) setChats(data);
      })
      .catch((e) => {
        if (!cancelled) handleError(e);
      });
    return () => {
      cancelled = true;
      active.current = false;
      streamRef.current?.controller.abort();
    };
  }, [api, handleError]);

  async function select(id: string | null) {
    // Navigation is never blocked by a running generation, and it is never silently dropped
    // either: the click the user made last wins. The previous guard ignored a click that
    // arrived while a chat switch was still loading (`api.messages`, then tool runs, then
    // tasks), so New Chat could do nothing at all — the Playwright navigation regression
    // caught it when the draft of the new chat came back empty.
    const token = ++selecting.current;
    setLoading(true);
    setError("");
    try {
      let data = id ? await api.messages(id) : [];
      if (!active.current || token !== selecting.current) return;
      // Coming back to the chat that is still streaming: the database has the messages created
      // at `meta`, but the live response body lives in the stream cache.
      const stream = streamRef.current;
      if (id && stream && stream.chatId === id && stream.assistantId) {
        data = data.map((message) =>
          message.id === stream.assistantId
            ? { ...message, content: stream.content }
            : message,
        );
        if (
          !data.some((message) => message.id === stream.assistantId) &&
          stream.assistant
        ) {
          data = [...data, { ...stream.assistant, content: stream.content }];
        }
      }
      selectedRef.current = id;
      setSelected(id);
      setMessages(data);
      setWebState("");
      setWebError("");
      const runs = id
        ? await api.json<ToolRun[]>(
            "/tools/runs?chat_id=" + encodeURIComponent(id),
          )
        : [];
      if (!active.current || token !== selecting.current) return;
      const live = stream && id === stream.chatId;
      setToolRuns(
        live
          ? runs.map(
              (run) => stream!.runs.find((item) => item.id === run.id) || run,
            )
          : runs,
      );
      setTask(null);
      if (id) {
        const listed = await api.json<AutonomousTask[]>(
          "/tasks?chat_id=" + encodeURIComponent(id),
        );
        if (!active.current || token !== selecting.current) return;
        const current =
          listed.find(
            (item) => !["COMPLETED", "FAILED", "STOPPED"].includes(item.status),
          ) || listed[0];
        if (current) setTask(current);
        if (current && awaitsLateAnswer(current.status)) {
          // The stream that would have delivered this answer is gone (reload, navigation, a
          // detached turn). Watch the task so the late answer still reaches the open chat.
          setRecovering(current.id);
        }
      }
      const history = await api.json<AutonomousTask[]>("/tasks");
      if (active.current && token === selecting.current) setTasks(history);
    } catch (e) {
      if (token === selecting.current) handleError(e);
    } finally {
      if (active.current && token === selecting.current) setLoading(false);
    }
  }

  async function remove(id: string) {
    setError("");
    try {
      await api.deleteChat(id);
      setChats((prev) => prev.filter((chat) => chat.id !== id));
      if (selectedRef.current === id) {
        if (streamRef.current?.chatId === id) {
          streamRef.current.controller.abort();
        }
        selectedRef.current = null;
        setSelected(null);
        setMessages([]);
      }
    } catch (e) {
      handleError(e);
    }
  }

  async function send(
    content: string,
    action?: SendAction,
    mode?: WebMode,
    resumeTaskId?: string,
  ): Promise<boolean> {
    // A second message during generation is queued, never a concurrent request to the same
    // llama.cpp session. The composer stays usable while the first answer streams.
    if (streamRef.current) {
      pendingRef.current = { content, action, mode, resumeTaskId };
      setQueued(true);
      return true;
    }
    setError("");
    setWebError("");
    setWebState("");
    setToolRuns([]);
    setPhase("sending");
    setStreaming(true);
    const abort = new AbortController();
    let accepted = false;
    let streamFailed = false;
    let id = selectedRef.current;
    const state: StreamState = {
      chatId: id || "",
      controller: abort,
      content: "",
      assistantId: null,
      assistant: null,
      runs: [],
    };
    streamRef.current = state;
    try {
      if (!id) {
        const chat = await api.createChat();
        if (!active.current || abort.signal.aborted) {
          if (active.current) setPhase("stopped");
          return false;
        }
        id = chat.id;
        state.chatId = id;
        selectedRef.current = id;
        setSelected(id);
        setChats((prev) => [chat, ...prev]);
      }
      await api.stream(
        id,
        content,
        abort.signal,
        (event) => {
          if (!active.current) return;
          const visible = () => selectedRef.current === id;
          if (event.event === "progress") {
            setPhase(String(event.data.state || "waiting"));
            if (visible() && event.data.text) {
              setWebState(String(event.data.text));
            }
          }
          if (event.event === "web_status") {
            if (!visible()) return;
            setWebState(String(event.data.state));
            if (event.data.code) setWebError(String(event.data.code));
            else if (
              ["planning", "searching", "reading", "finishing"].includes(
                String(event.data.state),
              )
            ) {
              // A new round (or a clean finish) supersedes the previous per-step failure.
              setWebError("");
            }
          }
          if (event.event === "task" || event.event === "task_status") {
            if (!visible()) return;
            const payload = event.data as unknown as AutonomousTask;
            if (payload.id) {
              setTask(payload);
              if (payload.status === "WAITING_LLM") setRecovering(payload.id);
            } else
              setTask((current) =>
                current
                  ? {
                      ...current,
                      status: String(event.data.state || current.status),
                      // A partial status event must not keep the previous explicit phase: the
                      // phase is derived from the new status, not from the old snapshot.
                      phase: undefined,
                      error_code: event.data.code
                        ? String(event.data.code)
                        : current.error_code,
                      message: String(
                        event.data.code || current.message || current.status,
                      ),
                    }
                  : current,
              );
          }
          if (event.event === "tool") {
            const run = event.data as unknown as ToolRun;
            state.runs = [
              ...state.runs.filter((item) => item.id !== run.id),
              run,
            ];
            if (!visible()) return;
            setToolRuns((previous) => [
              ...previous.filter((item) => item.id !== run.id),
              run,
            ]);
            setWebState(run.status);
            if (run.status === "completed") {
              // A later success clears the banner a failed step put up earlier in this turn.
              if (
                run.tool_name.startsWith("web_") ||
                run.tool_name.startsWith("tor_")
              ) {
                setWebError("");
              }
              window.dispatchEvent(new Event("alex-web-sources"));
            }
            if (run.status === "waiting_host")
              window.dispatchEvent(new Event("alex-host-jobs"));
          }
          if (event.event === "meta") {
            accepted = true;
            setPhase("waiting");
            const user = event.data.user as unknown as Message;
            const assistant = event.data.assistant as unknown as Message;
            state.assistantId = assistant.id;
            state.assistant = assistant;
            if (visible()) {
              setMessages((prev) => {
                const replaceId = event.data.replace_after_id;
                const index = replaceId
                  ? prev.findIndex((message) => message.id === replaceId)
                  : -1;
                return [
                  ...(index >= 0 ? prev.slice(0, index) : prev),
                  user,
                  assistant,
                ];
              });
            }
          }
          if (event.event === "delta") {
            const delta = String(event.data.content);
            state.content += delta;
            setPhase("streaming");
            if (visible() && state.assistantId) {
              setMessages((prev) =>
                prev.map((message) =>
                  message.id === state.assistantId
                    ? {
                        ...message,
                        content: publicAssistantText(message.content + delta),
                      }
                    : message,
                ),
              );
            }
          }
        },
        action,
        mode ?? webMode,
        computerMode,
        torMode,
        resumeTaskId,
      );
      setPhase("completed");
      setWebState("completed");
    } catch (e) {
      streamFailed = true;
      setPhase(abort.signal.aborted ? "stopped" : "error");
      setWebState(abort.signal.aborted ? "stopped" : "failed");
      if (!abort.signal.aborted) handleError(e);
    } finally {
      streamRef.current = null;
      if (active.current && accepted && id) {
        // Each read stands on its own. When the backend died with the turn, the first read throws
        // while the desktop is still restarting it, and one shared `try` used to skip everything
        // after it — including the task snapshot that tells the panel the run was interrupted.
        try {
          if (selectedRef.current === id) {
            const saved = await api.settledMessages(id);
            if (active.current) setMessages(saved);
          }
        } catch (e) {
          handleError(e);
        }
        try {
          if (selectedRef.current === id) {
            const runs = await api.json<ToolRun[]>(
              "/tools/runs?chat_id=" + encodeURIComponent(id),
            );
            if (active.current) setToolRuns(runs);
          }
        } catch (e) {
          handleError(e);
        }
        // A stream that died with its backend (or with the network) leaves the last task snapshot
        // it received — "Работает" with a frozen clock. The task itself is fine: the controller
        // recorded INTERRUPTED and the row is resumable. Ask again until the verdict settles, so
        // the panel tells the truth and offers Resume instead of pretending the work continues.
        // One read is not enough: it can land before the restarted backend has reconciled the dead
        // process, and the row still says EXECUTING at that moment.
        if (selectedRef.current === id) {
          const attempts = streamFailed ? 15 : 1;
          for (
            let attempt = 0;
            attempt < attempts && active.current;
            attempt += 1
          ) {
            let settled = false;
            try {
              const listed = await api.json<AutonomousTask[]>(
                "/tasks?chat_id=" + encodeURIComponent(id),
              );
              if (active.current) {
                const current =
                  listed.find(
                    (item) =>
                      !["COMPLETED", "FAILED", "STOPPED", "CANCELLED"].includes(
                        item.status,
                      ),
                  ) || listed[0];
                setTask(current ?? null);
                settled =
                  !current ||
                  Boolean(current.resume_available) ||
                  [
                    "COMPLETED",
                    "FAILED",
                    "STOPPED",
                    "CANCELLED",
                    "INTERRUPTED",
                  ].includes(current.status);
              } else {
                settled = true;
              }
            } catch {
              // The backend may still be restarting; the next attempt is the point.
            }
            if (settled) break;
            await new Promise((resolve) => window.setTimeout(resolve, 1000));
          }
        }
      }
      if (active.current) {
        setStreaming(false);
        api
          .chats()
          .then((data) => {
            if (active.current) setChats(data);
          })
          .catch(handleError);
      }
      const next = pendingRef.current;
      pendingRef.current = null;
      setQueued(false);
      if (next && active.current) {
        // One turn at a time; the queued message starts after the previous stream settled.
        window.setTimeout(
          () =>
            void send(next.content, next.action, next.mode, next.resumeTaskId),
          0,
        );
      }
    }
    return accepted;
  }

  useEffect(() => {
    // A task parked on a model outage is resumed by the backend queue monitor. The chat is not
    // streaming at that moment, so the only way the answer reaches an open window is this poll.
    // It starts at WAITING_LLM and keeps going through the recovery states until the task is
    // terminal, then re-reads the settled messages once.
    if (!recovering || !selected || task?.id !== recovering) return;
    const id = selected;
    const taskId = recovering;
    const timer = window.setInterval(() => {
      void api
        .json<AutonomousTask[]>("/tasks?chat_id=" + encodeURIComponent(id))
        .then(async (listed) => {
          const current =
            listed.find((item) => item.id === taskId) || listed[0];
          if (!current || !active.current) return;
          setTask(current);
          const settled = ["COMPLETED", "FAILED", "STOPPED"].includes(
            current.status,
          );
          if (settled) {
            if (!streamRef.current && selectedRef.current === id) {
              const saved = await api.settledMessages(id);
              if (active.current && selectedRef.current === id)
                setMessages(saved);
            }
            setRecovering(null);
          }
        })
        .catch(() => {});
    }, 2500);
    return () => window.clearInterval(timer);
  }, [api, selected, recovering, task?.id]);

  useEffect(() => {
    if (!task || task.status !== "WAITING_WORKSPACE" || !selected) return;
    const timer = window.setInterval(() => {
      void api
        .json<AutonomousTask[]>(
          "/tasks?chat_id=" + encodeURIComponent(selected),
        )
        .then((listed) => {
          const current = listed.find((item) => item.id === task.id);
          if (!current || !active.current) return;
          setTask(current);
          if (
            (current.status === "READY" || current.status === "RECOVERING") &&
            current.promoted_from_queue &&
            !streamRef.current
          ) {
            void send("", undefined, webMode, current.id);
          }
        })
        .catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [api, selected, task, webMode]);

  useEffect(() => {
    // A tool run can be created while no stream is open for this window: the backend resumes a
    // parked task after an approval, recovery reconciles an interrupted one, and the device host
    // may pick work up on its own. The panel can only show that confirmation if the window
    // re-reads the list, so it does — every 5 s, only for the open chat, never next to a live
    // stream (which already carries the runs it creates) and never for a hidden window. Without
    // this, a resumed task that parks on a new action waits in WAITING_CONFIRMATION unseen.
    if (!selected) return;
    const id = selected;
    lastRuns.current = "";
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible" || streamRef.current) return;
      void api
        .json<ToolRun[]>("/tools/runs?chat_id=" + encodeURIComponent(id))
        .then((runs) => {
          if (
            !active.current ||
            selectedRef.current !== id ||
            streamRef.current
          )
            return;
          const digest = JSON.stringify(runs);
          if (digest === lastRuns.current) return;
          lastRuns.current = digest;
          setToolRuns(runs);
        })
        .catch(() => {
          // A backend that is restarting is not an error worth a banner; the next tick is the point.
        });
    }, 5000);
    return () => window.clearInterval(timer);
  }, [api, selected]);

  return {
    chats,
    selected,
    messages,
    /** True while a chat's messages are being read. Never blocks navigation for long. */
    loading,
    /** True for the whole generation, including tool calls. */
    streaming,
    /** True when a second message waits for the current generation to finish. */
    queued,
    /** Aggregate state kept for callers that want a single "work in progress" flag. */
    busy: loading || streaming,
    phase,
    webMode,
    setWebMode: (mode: WebMode) => {
      edits.current.web++;
      setWebMode(mode);
    },
    torMode,
    setTorMode: (mode: TorMode) => {
      edits.current.tor++;
      setTorMode(mode);
    },
    computerMode,
    setComputerMode: (mode: ComputerMode) => {
      if (savingComputer.current) return;
      edits.current.computer++;
      savingComputer.current = true;
      setComputerMode(mode);
      void api
        .json("/tools/preferences/computer", {
          method: "PATCH",
          body: JSON.stringify({ computer_mode: mode }),
        })
        .catch(() => {
          setComputerMode(computerMode);
          setError(
            "Не удалось сохранить режим компьютера. Возвращена предыдущая настройка.",
          );
        })
        .finally(() => {
          savingComputer.current = false;
        });
    },
    webState,
    webError,
    toolRuns,
    task,
    tasks,
    error,
    select,
    remove,
    send,
    update: async (
      id: string,
      patch: Partial<Pick<Chat, "title" | "pinned" | "project_id">>,
    ) => {
      try {
        await api.updateChat(id, patch);
        setChats(await api.chats());
      } catch (e) {
        handleError(e);
      }
    },
    edit: async (id: string, content: string) => {
      if (!selectedRef.current) return;
      try {
        const saved = await api.editMessage(selectedRef.current, id, content);
        setMessages((prev) =>
          prev.map((message) => (message.id === id ? saved : message)),
        );
      } catch (e) {
        handleError(e);
      }
    },
    stop: () => streamRef.current?.controller.abort(),
    /** Re-read the tool runs and the task after an approval was answered in the panel. */
    refreshTools: async () => {
      const id = selectedRef.current;
      if (!id) return;
      try {
        const runs = await api.json<ToolRun[]>(
          "/tools/runs?chat_id=" + encodeURIComponent(id),
        );
        if (!active.current || selectedRef.current !== id) return;
        setToolRuns(runs);
      } catch {
        // A transient read keeps the last snapshot; the next poll retries.
        return;
      }
      try {
        const listed = await api.json<AutonomousTask[]>(
          "/tasks?chat_id=" + encodeURIComponent(id),
        );
        if (!active.current || selectedRef.current !== id) return;
        const current =
          listed.find(
            (item) => !["COMPLETED", "FAILED", "STOPPED"].includes(item.status),
          ) || listed[0];
        if (current) {
          setTask(current);
          // The answer of a task parked on this approval is written by the backend monitor, not
          // by a live stream. Without this watch the user approves the action and sees nothing
          // arrive until the chat is reopened.
          if (awaitsLateAnswer(current.status) && !streamRef.current) {
            setRecovering(current.id);
          }
        }
      } catch {
        // Same: the run list already landed, the task snapshot may follow later.
      }
    },
    pauseTask: async () => {
      if (!task) return;
      try {
        const next = await api.json<AutonomousTask>(`/tasks/${task.id}/pause`, {
          method: "POST",
        });
        setTask(next);
      } catch (e) {
        handleError(e);
      }
    },
    stopTask: async () => {
      if (!task) return;
      try {
        const next = await api.json<AutonomousTask>(`/tasks/${task.id}/stop`, {
          method: "POST",
        });
        setTask(next);
        streamRef.current?.controller.abort();
      } catch (e) {
        handleError(e);
      }
    },
    resumeTask: async () => {
      if (!task || !selected) return;
      await send("", undefined, webMode, task.id);
    },
    clearError: () => setError(""),
  };
}
