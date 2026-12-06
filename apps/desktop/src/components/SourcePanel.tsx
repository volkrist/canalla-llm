import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import type { Api } from "../lib/api";
import WebSources from "./WebSources";

export interface Source {
  document_id: string;
  chunk_id: string;
  display_name: string;
  page_number: number | null;
  section_title: string | null;
  project_id: string | null;
  project_name?: string | null;
  uploaded_at: string;
  label: string;
  similarity: number;
  excerpt: string | null;
  deleted: boolean;
}

function SourceDialog({
  source,
  onClose,
}: {
  source: Source;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    returnFocus.current = document.activeElement as HTMLElement | null;
    if (typeof element.showModal === "function") {
      if (!element.open) element.showModal();
    } else {
      element.setAttribute("open", "");
    }
    closeButton.current?.focus();
    return () => {
      if (typeof element.close === "function" && element.open) element.close();
      else element.removeAttribute("open");
      returnFocus.current?.focus?.();
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      className="settings-dialog source-dialog"
      aria-label="Источник"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <header className="files-dialog-header">
        <h2>{source.display_name}</h2>
        <button
          ref={closeButton}
          type="button"
          className="icon-button"
          aria-label="Закрыть источник"
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </header>
      <p>
        {source.page_number ? `Страница ${source.page_number}` : ""}{" "}
        {source.section_title}
      </p>
      <p>
        Проект: {source.project_name || "Общий документ"} · Загружен:{" "}
        {new Date(source.uploaded_at).toLocaleString("ru-RU")}
      </p>
      <p>Сходство: {source.similarity.toFixed(3)}</p>
      <pre className="context-text">
        {source.deleted ? "Источник был удалён" : source.excerpt}
      </pre>
    </dialog>
  );
}

export function SourceList({ sources }: { sources: Source[] }) {
  const [selectedId, setSelected] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const selected = sources.find((source) => source.chunk_id === selectedId);
  const visible = expanded ? sources : sources.slice(0, 3);
  return (
    <>
      {sources.length > 0 && (
        <div className="source-list">
          <strong>Документы D</strong>
          {visible.map((source) => (
            <button
              key={source.chunk_id}
              onClick={() => setSelected(source.chunk_id)}
            >
              [{source.label}] {source.display_name}
              {source.page_number ? ` — стр. ${source.page_number}` : ""}
              {source.section_title ? ` — ${source.section_title}` : ""}
              {source.deleted ? " · Источник был удалён" : ""}
            </button>
          ))}
          {sources.length > 3 && (
            <button
              type="button"
              onClick={() => setExpanded((value) => !value)}
            >
              {expanded ? "Скрыть" : "Показать ещё"}
            </button>
          )}
        </div>
      )}
      {selected && (
        <SourceDialog source={selected} onClose={() => setSelected(null)} />
      )}
    </>
  );
}

export default function SourcePanel({
  api,
  messageId,
  status,
}: {
  api: Api;
  messageId: string;
  status: string;
}) {
  const [sources, setSources] = useState<Source[]>([]);
  const [warning, setWarning] = useState("");
  useEffect(() => {
    let active = true;
    const refresh = () => {
      void api
        .json<{ sources?: Source[]; rag_warning?: string }>(
          `/messages/${messageId}/context`,
        )
        .then((result) => {
          if (active) {
            setSources(result.sources || []);
            setWarning(result.rag_warning || "");
          }
        })
        .catch(() => {
          if (active) setWarning("Не удалось загрузить источники ответа.");
        });
    };
    refresh();
    window.addEventListener("alex-documents-changed", refresh);
    return () => {
      window.removeEventListener("alex-documents-changed", refresh);
      active = false;
    };
  }, [api, messageId, status]);
  return (
    <>
      {warning && <p role="status">{warning}</p>}
      <SourceList sources={sources} />
      <WebSources api={api} messageId={messageId} status={status} />
    </>
  );
}
