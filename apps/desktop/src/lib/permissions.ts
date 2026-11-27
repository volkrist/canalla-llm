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
}

export const REMEMBER_SAVED =
  "Правило сохранено: похожие действия в этом рабочем пространстве больше не спросят.";
export const REMEMBER_UNAVAILABLE =
  "Разрешено один раз. Правило не сохранено: у действия нет рабочего пространства.";

/** The exact body the backend's `Confirmation` model accepts. */
export function confirmPayload(allow: boolean, remember: boolean) {
  return { allow, remember: allow && remember };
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
  if (!allow || !remember) return "";
  return response.remembered ? REMEMBER_SAVED : REMEMBER_UNAVAILABLE;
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
