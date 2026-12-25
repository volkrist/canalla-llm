import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  AudioLines,
  Code2,
  Lightbulb,
  Activity,
  SlidersHorizontal,
  Menu,
  MessageSquare,
  X,
} from "lucide-react";
import type { Api } from "../lib/api";
import type { Health, LLMStatus, Settings, User } from "../types";
import { useChat } from "../hooks/useChat";
import Sidebar from "./Sidebar";
import MessageList from "./MessageList";
import Composer from "./Composer";
import { draftPrefix, readDraft, writeDraft } from "../lib/drafts";
import ContextUsageMeter from "./ContextUsageMeter";
import { useContextUsage } from "../lib/context-usage";
import { markBusy, clearBusy } from "../lib/busy";
import ComputePanel from "./ComputePanel";
import ComputeBar from "./ComputeBar";
import ComputerBar from "./ComputerBar";
import StatusChips, { StatusBilling } from "./StatusChips";
import AiConnectionBadge from "./AiConnectionBadge";
import { useCloud, stopCloudCompute, refreshCloud } from "../lib/cloud";
import { stopPaidAi } from "../lib/stop-ai";
import { useStatus } from "../hooks/useStatus";
import type { RecoveryAction } from "../lib/status";
import { recoveryPlan } from "../lib/errors";
import { exportChats } from "../lib/files";
import UsageDialog from "./UsageDialog";
import PersonalPanel from "./PersonalPanel";
import FilesPanel from "./FilesPanel";
import ToolActivity from "./ToolActivity";
import TaskPanel from "./TaskPanel";
import TaskHistory from "./TaskHistory";
import BrowserPanel from "./BrowserPanel";
import {
  pairLocalDevice,
  readDeviceStatus,
  runHostJobs,
  type DeviceStatus,
} from "../lib/host";
import { DEVICE_REFRESH_EVENT, publishDevice } from "../lib/device";
import { isPendingConfirmation } from "../lib/tools";
import { taskStatusLine } from "../lib/task-status";

export default function Workspace({
  api,
  user,
  health,
  llm,
  settings,
  onLogout,
  onSettings,
}: {
  api: Api;
  user: User;
  health: Health | null;
  llm: LLMStatus | null;
  settings: Settings;
  onLogout: () => void;
  onSettings: () => void;
}) {
  const chat = useChat(api, onLogout);
  // The task status line is the single authority while a task runs. When it is active, the
  // composer and the message placeholder must not claim a separate «model is processing» state.
  const taskActive = Boolean(chat.task && !taskStatusLine(chat.task).terminal);
  // While the user is waiting for an answer, an update install must not restart the app.
  useEffect(() => {
    if (chat.streaming) markBusy("generation");
    else clearBusy("generation");
    return () => clearBusy("generation");
  }, [chat.streaming]);
  const [pane, setPane] = useState<"services" | "activity" | null>(null);
  const pending = chat.toolRuns.find(isPendingConfirmation)?.id;
  const updateBlocked = Boolean(
    pending ||
      chat.busy ||
      (taskActive && chat.task?.status !== "INTERRUPTED") ||
      chat.tasks.some((task) => task.status !== "INTERRUPTED" && !taskStatusLine(task).terminal),
  );
  useEffect(() => {
    if (updateBlocked) markBusy("local-task");
    else clearBusy("local-task");
    return () => clearBusy("local-task");
  }, [updateBlocked]);
  useEffect(() => {
    if (pending) setPane("activity");
  }, [pending]);
  useEffect(() => {
    if (!pane) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !document.querySelector("dialog[open]"))
        setPane(null);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [pane]);
  const status = useStatus(api, true);
  // The same store the cloud panels read: the badge only reports it, it never polls it. The
  // installation may be enrolled but still be unable to reach the Gateway, so both facts travel.
  const cloudState = useCloud(api);
  const cloud = {
    state: cloudState.status?.state ?? null,
    enrolled: Boolean(cloudState.status?.enrolled),
  };
  const [sidebar, setSidebar] = useState(false);
  const [browser, setBrowser] = useState(false);
  const [stoppingAi, setStoppingAi] = useState(false);
  const [stopError, setStopError] = useState("");
  // Files uploaded through the paperclip for the next message. The content reaches the model
  // through the product's document/RAG pipeline; these chips show what was actually attached.
  const [attachments, setAttachments] = useState<string[]>([]);
  useEffect(() => {
    const add = (event: Event) => {
      const names =
        (event as CustomEvent<{ names?: string[] }>).detail?.names || [];
      setAttachments((previous) =>
        Array.from(new Set([...previous, ...names.filter(Boolean)])),
      );
    };
    window.addEventListener("alex-attachments-added", add);
    return () => window.removeEventListener("alex-attachments-added", add);
  }, []);
  useEffect(() => setAttachments([]), [chat.selected]);
  const rootsRef = useRef<string[]>([]);
  const [needsFolder, setNeedsFolder] = useState(false);
  const stopAi = useCallback(async () => {
    setStoppingAi(true);
    setStopError("");
    try {
      // The same Gateway operation the chat uses; it also writes the manual-off latch, so no
      // automatic request recreates the Pod after this click. The generation is aborted first:
      // otherwise the Gateway (correctly) waits for the answer and the Pod keeps billing.
      await stopPaidAi({
        stopGeneration: () => chat.stop(),
        stopCompute: async () => {
          try {
            await stopCloudCompute();
          } catch {
            // Direct (dev/private) mode has no shared Gateway: use the local compute stop.
            await api.json("/compute/stop", { method: "POST", body: "{}" });
          }
        },
        refresh: async () => {
          await status.refresh();
          await refreshCloud();
        },
      });
    } catch (error) {
      setStopError(
        error instanceof Error ? error.message : "Не удалось остановить AI",
      );
    } finally {
      setStoppingAi(false);
    }
  }, [api, chat, status]);
  const [device, setDevice] = useState<DeviceStatus>({
    paired: false,
    online: false,
  });
  useEffect(() => {
    const open = () => setBrowser(true);
    window.addEventListener("alex-browser-advanced", open);
    return () => window.removeEventListener("alex-browser-advanced", open);
  }, []);
  useEffect(() => {
    let live = true;
    // Heartbeat and job execution are deliberately separate loops. A missed heartbeat must not
    // stop the host from claiming jobs, and a busy generation must not pause either one.
    const heartbeat = async () => {
      const token = api.authToken();
      if (!token) return;
      try {
        const prefs = await api.json<{
          device_display_name?: string;
          workspace_roots?: string[];
          access_mode?: string;
          allowed_paths?: string[];
        }>("/tools/preferences");
        rootsRef.current = prefs.workspace_roots || [];
        if (live)
          setNeedsFolder(
            !rootsRef.current.length &&
              prefs.access_mode !== "all_user_files" &&
              !(
                prefs.access_mode === "selected" && prefs.allowed_paths?.length
              ),
          );
        const alias = prefs.device_display_name?.trim() || "Windows device";
        const heartbeat = await pairLocalDevice(
          api.base,
          token,
          alias,
          user.id,
        );
        const local = await readDeviceStatus();
        const status = {
          ...local,
          paired: true,
          display_name: heartbeat.display_name || local.display_name,
          online: !!heartbeat.online,
        };
        if (live) {
          setDevice(status);
          publishDevice(status);
        }
      } catch {
        const local = await readDeviceStatus().catch(() => ({
          paired: false,
          online: false,
        }));
        if (live) {
          const status = { ...local, online: false };
          setDevice(status);
          publishDevice(status);
        }
      }
    };
    const runJobs = async () => {
      const token = api.authToken();
      if (!token) return;
      try {
        await runHostJobs(api.base, token, rootsRef.current);
      } catch {
        // The next tick retries; a failed claim is not a reason to drop the heartbeat.
      }
    };
    void heartbeat();
    void runJobs();
    const heartbeatTimer = setInterval(() => void heartbeat(), 8000);
    const jobsTimer = setInterval(() => void runJobs(), 2000);
    const onJobs = () => {
      void heartbeat();
      void runJobs();
    };
    window.addEventListener("alex-host-jobs", onJobs);
    window.addEventListener(DEVICE_REFRESH_EVENT, onJobs);
    return () => {
      live = false;
      clearInterval(heartbeatTimer);
      clearInterval(jobsTimer);
      window.removeEventListener("alex-host-jobs", onJobs);
      window.removeEventListener(DEVICE_REFRESH_EVENT, onJobs);
    };
  }, [api, user.id]);
  const prefix = draftPrefix(api.base, user.id);
  const [draft, updateDraft] = useState(() => readDraft(prefix, null));
  const setDraft = (value: string) => {
    updateDraft(value);
    writeDraft(prefix, chat.selected, value);
  };
  useEffect(() => {
    updateDraft(readDraft(prefix, chat.selected));
  }, [prefix, chat.selected]);
  useEffect(() => {
    const clear = () => updateDraft(readDraft(prefix, chat.selected));
    window.addEventListener("alex-drafts-cleared", clear);
    return () => window.removeEventListener("alex-drafts-cleared", clear);
  }, [prefix, chat.selected]);
  // The meter follows the live context: the draft, the open chat and every new message.
  const contextUsage = useContextUsage(api, chat.selected, draft, {
    enabled: !!health,
    refreshKey: chat.messages.length,
  });
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (event.ctrlKey || event.metaKey) {
        if (event.key.toLowerCase() === "n") {
          event.preventDefault();
          void chat.select(null);
        }
        if (event.key.toLowerCase() === "k") {
          event.preventDefault();
          setSidebar(true);
          document.getElementById("chat-search")?.focus();
        }
        if (event.key === ",") {
          event.preventDefault();
          onSettings();
        }
      }
      if (event.key === "Escape") {
        chat.stop();
        setDeleteId(null);
      }
    }
    document.addEventListener("keydown", shortcut);
    return () => document.removeEventListener("keydown", shortcut);
  });
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [exportError, setExportError] = useState("");
  const [usage, setUsage] = useState<"mine" | "admin" | null>(null);
  function statusAction(action: RecoveryAction) {
    // Each branch reuses machinery that already exists: the settings dialog, the device
    // loop, the compute panel with its own confirmation, or a plain re-read of the
    // authoritative snapshot. Nothing here starts compute.
    const plan = recoveryPlan(action);
    if (plan.kind === "settings") onSettings();
    if (plan.event) window.dispatchEvent(new Event(plan.event));
    void status.refresh();
  }
  const title =
    chat.chats.find((item) => item.id === chat.selected)?.title ||
    "Новое начало";
  const ideas = [
    {
      icon: Lightbulb,
      title: "Разобраться в идее",
      text: "Объясни сложную идею простыми словами",
    },
    {
      icon: Code2,
      title: "Посмотреть пример",
      text: "Покажи пример функции на Python",
    },
    {
      icon: MessageSquare,
      title: "Начать разговор",
      text: "Привет! Что ты умеешь?",
    },
  ];
  return (
    <div className="app-shell">
      <Sidebar
        chats={chat.chats}
        selected={chat.selected}
        user={user}
        busy={chat.loading}
        open={sidebar}
        onClose={() => setSidebar(false)}
        onSelect={(id) => {
          void chat.select(id);
        }}
        onDelete={setDeleteId}
        onUpdate={chat.update}
        onExport={(id, format) => {
          setExportError("");
          void exportChats(api, format, id).catch((error: Error) =>
            setExportError(error.message),
          );
        }}
        onUsage={() => setUsage("mine")}
        onAdmin={() => setUsage("admin")}
        onSettings={onSettings}
        onLogout={onLogout}
      />
      <main className="workspace">
        <header className="topbar">
          <button
            className="icon-button mobile-only"
            aria-label="Открыть меню"
            onClick={() => setSidebar(true)}
          >
            <Menu size={21} />
          </button>
          <div className="chat-title">{title}</div>
          <div className="panel-switches">
            <button
              type="button"
              aria-expanded={pane === "services"}
              aria-controls="services-pane"
              onClick={() => setPane(pane === "services" ? null : "services")}
            >
              <SlidersHorizontal size={15} /> Сервисы
            </button>
            <button
              type="button"
              aria-expanded={pane === "activity"}
              aria-controls="activity-pane"
              onClick={() => setPane(pane === "activity" ? null : "activity")}
            >
              <Activity size={15} /> {pending ? "Разрешение" : "Задачи"}
              {(pending || taskActive) && (
                <span className="activity-dot" data-waiting={!!pending} />
              )}
            </button>
          </div>
        </header>
        <PersonalPanel
          api={api}
          onLogout={onLogout}
          chatId={chat.selected}
          projectId={
            chat.chats.find((c) => c.id === chat.selected)?.project_id || null
          }
          variant="bar"
          onProject={async (id) => {
            if (chat.selected)
              await chat.update(chat.selected, { project_id: id });
          }}
          prompt={draft}
          technical={settings.technicalDetails}
        />
        <FilesPanel
          api={api}
          projectId={
            chat.chats.find((c) => c.id === chat.selected)?.project_id || null
          }
        />
        <ComputePanel
          api={api}
          llm={llm}
          technical={settings.technicalDetails}
          variant="dialog"
        />
        {exportError && (
          <p role="alert" className="error">
            {exportError}
          </p>
        )}
        {chat.messages.length ? (
          <MessageList
            api={api}
            messages={chat.messages}
            streaming={chat.streaming}
            taskActive={taskActive}
            fontSize={settings.fontSize}
            settings={settings}
            busy={chat.loading}
            onEdit={chat.edit}
            onResend={(id, content) =>
              chat.send(content, { kind: "resend", messageId: id })
            }
            onRegenerate={(id) =>
              chat.send("", { kind: "regenerate", messageId: id })
            }
          />
        ) : (
          <div className="welcome">
            <div className="welcome-symbol">
              <AudioLines size={36} strokeWidth={1.5} />
            </div>
            <span className="eyebrow">МЕСТО ДЛЯ ВАШИХ МЫСЛЕЙ</span>
            <h1>О чём поговорим?</h1>
            <p>Один вопрос может стать началом чего-то большего.</p>
            <div className="suggestions">
              {ideas.map((idea) => (
                <button key={idea.title} onClick={() => setDraft(idea.text)}>
                  <idea.icon size={21} strokeWidth={1.5} />
                  <span>{idea.title}</span>
                  <ArrowUpRight size={16} />
                </button>
              ))}
            </div>
          </div>
        )}
        {chat.busy && !chat.streaming && (
          <div className="loading" role="status">
            {chat.phase === "starting_ai" || llm?.ai === "starting"
              ? "Запускаю AI…"
              : "Загрузка…"}
          </div>
        )}
        {chat.error && (
          <div className="chat-error error" role="alert">
            {chat.error}
            <button
              className="icon-button"
              aria-label="Скрыть ошибку"
              onClick={chat.clearError}
            >
              <X size={16} />
            </button>
          </div>
        )}
        {!health && (
          <p className="offline-note">
            Backend недоступен. Проверьте адрес в Settings и запустите сервер.
          </p>
        )}
        <Composer
          webMode={chat.webMode}
          setWebMode={chat.setWebMode}
          torMode={chat.torMode}
          setTorMode={chat.setTorMode}
          computerMode={chat.computerMode}
          setComputerMode={chat.setComputerMode}
          deviceLabel={device.display_name || "Windows device"}
          deviceOnline={!!device.online}
          phase={chat.phase}
          busy={chat.loading}
          streaming={chat.streaming}
          taskActive={taskActive}
          queued={chat.queued}
          connected={!!health}
          onSend={(text, mode) => chat.send(text, undefined, mode)}
          onStop={chat.stop}
          draft={draft}
          setDraft={setDraft}
          enterSends={settings.enterSends}
          attachments={attachments}
          onRemoveAttachment={(name) =>
            setAttachments((previous) =>
              previous.filter((item) => item !== name),
            )
          }
          onAttachmentsSent={() => setAttachments([])}
        />
      </main>
      <aside
        className="workspace-pane"
        hidden={!pane}
        aria-label="Боковая панель"
      >
        <header className="pane-head">
          <strong>
            {pane === "services" ? "Сервисы и подключение" : "Ход работы"}
          </strong>
          <button
            type="button"
            className="icon-button"
            aria-label="Закрыть панель"
            onClick={() => setPane(null)}
          >
            <X size={18} />
          </button>
        </header>
        <div
          className="pane-scroll"
          id="services-pane"
          hidden={pane !== "services"}
        >
          <StatusChips
            compact
            snapshot={status.snapshot}
            error={status.error}
            refreshing={status.refreshing}
            onAction={statusAction}
            api={api}
            stale={status.stale}
            reconnecting={status.reconnecting}
          />
          <AiConnectionBadge
            snapshot={status.snapshot}
            stale={status.stale}
            backendReady={Boolean(health)}
            cloud={cloud}
            onAction={statusAction}
            onStopAi={() => void stopAi()}
            stopping={stoppingAi}
            reconnecting={status.reconnecting}
          />
          <div className="status-line">
            <StatusBilling snapshot={status.snapshot} />
            {stopError && (
              <span className="error" role="alert">
                {stopError}
              </span>
            )}
          </div>
          <ComputerBar
            snapshot={status.stale ? null : status.snapshot}
            onAction={statusAction}
          />
          {chat.computerMode === "trusted" && needsFolder && (
            <div className="compact-bar">
              <p className="compact-text">
                Доверенная папка не выбрана. Для обычных команд в проекте без
                запросов добавьте его папку в настройках Computer → Trusted
                workspace roots.
              </p>
              <button
                type="button"
                onClick={() => {
                  setPane(null);
                  onSettings();
                }}
              >
                Настройки
              </button>
            </div>
          )}
          <ComputeBar api={api} llm={llm} />
          <div className="mode-line">
            <span>
              {health?.provider === "mock" ? "MOCK MODE" : "CANALLA LLM"}
            </span>
            <span>
              {health?.provider === "mock"
                ? "Демонстрационный режим · без GPU"
                : health?.llm_ready
                  ? "Готов к диалогу"
                  : "Ожидание сервера"}
            </span>
          </div>
        </div>
        <div
          className="pane-scroll"
          id="activity-pane"
          hidden={pane !== "activity"}
        >
          <ContextUsageMeter
            usage={contextUsage.usage}
            failed={contextUsage.failed}
          />
          {!chat.task && !chat.toolRuns.length && !chat.webError && (
            <p className="muted">В этом диалоге пока нет действий.</p>
          )}
          <TaskPanel
            task={chat.task}
            busy={chat.streaming}
            api={api}
            onPause={() => void chat.pauseTask()}
            onResume={() => void chat.resumeTask()}
            onStop={() => void chat.stopTask()}
          />
          <ToolActivity
            api={api}
            runs={chat.toolRuns}
            state={chat.webState}
            error={chat.webError}
            onRefresh={chat.refreshTools}
          />
          <TaskHistory
            tasks={chat.tasks}
            onOpen={(_id, chatId) => {
              if (chatId) void chat.select(chatId);
            }}
          />
        </div>
      </aside>
      {browser && (
        <BrowserPanel
          api={api}
          chatId={chat.selected}
          onClose={() => setBrowser(false)}
        />
      )}
      {deleteId && (
        <div className="confirm-overlay">
          <div
            className="confirm-box"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-title"
          >
            <h2 id="delete-title">Удалить диалог?</h2>
            <p>Диалог и все его сообщения будут удалены.</p>
            <div>
              <button autoFocus onClick={() => setDeleteId(null)}>
                Отмена
              </button>
              <button
                className="danger"
                onClick={() => {
                  void chat.remove(deleteId);
                  setDeleteId(null);
                }}
              >
                Удалить
              </button>
            </div>
          </div>
        </div>
      )}
      {usage && (
        <UsageDialog
          api={api}
          admin={usage === "admin"}
          onClose={() => setUsage(null)}
        />
      )}
    </div>
  );
}
