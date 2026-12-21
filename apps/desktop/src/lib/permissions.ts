/**
 * The rules the approval dialog itself must obey, kept out of the component so they can be proven.
 *
 * The user-visible defect these protect against: the click was sent, the dialog stayed on screen,
 * and nothing said whether the answer had been taken. Three decisions make that impossible:
 *
 * 1. "remember" only ever rides on an allow — a cancelled dialog saves nothing;
 * 2. the answer is rendered from the *response*, and the row is hidden immediately, so the panel
 *    never waits for a poll to acknowledge a decision it already got;
 * 3. whether a rule was actually stored is reported honestly, including the case where the run has
 *    no workspace and no rule could be created.
 */

export type Decision = "approved" | "stopped";

export interface ConfirmResponse {
  status: string;
  already?: boolean;
  remembered?: string | null;
  remembered_category?: string | null;
}

export const CATEGORY_LABELS: Record<string, string> = {
  read: "чтение файлов",
  write: "запись файлов",
  python: "запуск Python",
  command: "обычные команды",
  test: "запуск тестов",
  git: "Git-операции",
  install: "установка зависимостей",
  browser: "браузерные действия",
  network: "сетевые запросы",
  gui: "управление окнами",
  security: "анализ безопасности",
  gpu: "управление GPU",
};

/** A category worth offering: everything the backend may store a rule for. */
export const REMEMBERABLE_CATEGORIES = new Set(Object.keys(CATEGORY_LABELS));

export function categoryLabel(category?: string | null): string {
  return CATEGORY_LABELS[String(category || "")] || "";
}

export const REMEMBER_SAVED =
  "Правило сохранено: похожие действия в этом рабочем пространстве больше не спросят.";
export const REMEMBER_UNAVAILABLE =
  "Разрешено один раз. Правило не сохранено: у действия нет рабочего пространства.";
export const CATEGORY_SAVED =
  "Категория разрешена в этом рабочем пространстве: такие действия больше не спросят.";
export const CATEGORY_UNAVAILABLE =
  "Разрешено один раз. Категорию нельзя сохранить: у действия нет рабочего пространства или это необратимое действие.";

/** The exact body the backend's `Confirmation` model accepts. */
export function confirmPayload(
  allow: boolean,
  remember: boolean,
  rememberCategory = false,
) {
  const body: {
    allow: boolean;
    remember: boolean;
    remember_category?: boolean;
  } = { allow, remember: allow && remember };
  // Only on the wire when it is a real choice: a false flag is not a decision.
  if (allow && rememberCategory) body.remember_category = true;
  return body;
}

export function decisionOf(response: ConfirmResponse): Decision {
  return response.status === "approved" ? "approved" : "stopped";
}

/** `""` when nothing worth saying was saved; never a false promise of a rule. */
export function rememberNotice(
  allow: boolean,
  remember: boolean,
  response: ConfirmResponse,
): string {
  if (!allow) return "";
  if (response.remembered_category) return CATEGORY_SAVED;
  if (remember && response.remembered) return REMEMBER_SAVED;
  if (remember) return REMEMBER_UNAVAILABLE;
  return "";
}

export function categoryNotice(
  allow: boolean,
  rememberCategory: boolean,
  response: ConfirmResponse,
): string {
  if (!allow || !rememberCategory) return "";
  return response.remembered_category ? CATEGORY_SAVED : CATEGORY_UNAVAILABLE;
}

/** Split what is still open from what this panel already answered. */
export function splitPending<T extends { id: string }>(
  pending: T[],
  decided: Record<string, Decision>,
): { open: T[]; answered: T[] } {
  return {
    open: pending.filter((run) => !decided[run.id]),
    answered: pending.filter((run) => !!decided[run.id]),
  };
}
