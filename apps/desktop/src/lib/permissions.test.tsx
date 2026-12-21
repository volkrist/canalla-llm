import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import ToolActivity from "../components/ToolActivity";
import type { Api } from "./api";
import {
  REMEMBER_SAVED,
  REMEMBER_UNAVAILABLE,
  confirmPayload,
  decisionOf,
  rememberNotice,
  splitPending,
} from "./permissions";
import type { ToolRun } from "./tools";

const run: ToolRun = {
  id: "run-1",
  chat_id: "chat",
  generation_id: "generation",
  tool_name: "browser_write",
  provider: "tinyfish",
  status: "waiting_confirmation",
  risk_level: "SENSITIVE",
  input_summary: {
    reason: "нужно нажать Submit",
    action_detail: "click",
    target: "Submit",
    consequences: "страница изменится",
    risk_level: "SENSITIVE",
  },
  cost_actual: null,
  cost_estimate: null,
  result_metadata: {},
  error_code: null,
};

describe("approval payload", () => {
  it("sends remember only with an allow", () => {
    expect(confirmPayload(true, true)).toEqual({ allow: true, remember: true });
    expect(confirmPayload(false, true)).toEqual({
      allow: false,
      remember: false,
    });
    expect(confirmPayload(true, false)).toEqual({
      allow: true,
      remember: false,
    });
  });

  it("treats an idempotent repeated allow as approved", () => {
    expect(decisionOf({ status: "approved", already: true })).toBe("approved");
    expect(decisionOf({ status: "stopped" })).toBe("stopped");
  });

  it("never promises a rule that was not stored", () => {
    expect(
      rememberNotice(true, true, { status: "approved", remembered: "rule-1" }),
    ).toBe(REMEMBER_SAVED);
    expect(
      rememberNotice(true, true, { status: "approved", remembered: null }),
    ).toBe(REMEMBER_UNAVAILABLE);
    expect(
      rememberNotice(true, false, { status: "approved", remembered: "rule-1" }),
    ).toBe("");
    expect(rememberNotice(false, true, { status: "stopped" })).toBe("");
  });

  it("hides an answered row immediately and keeps the rest open", () => {
    const pending = [{ id: "a" }, { id: "b" }];
    expect(splitPending(pending, { a: "approved" })).toEqual({
      open: [{ id: "b" }],
      answered: [{ id: "a" }],
    });
  });
});

describe("approval dialog", () => {
  it("offers a scoped remember choice for a sensitive action", () => {
    const html = renderToStaticMarkup(
      <ToolActivity
        api={{} as Api}
        runs={[run]}
        state="waiting_confirmation"
      />,
    );
    expect(html).toContain("Разрешить один раз");
    expect(html).toContain("Отмена");
    expect(html).toContain(
      "Запомнить мой выбор для этого рабочего пространства",
    );
    // The stored rule is bound to the workspace and per tool — never a global "always allow".
    expect(html).not.toContain("Всегда разрешать");
  });

  it("never offers a rule for an irreversible action", () => {
    const html = renderToStaticMarkup(
      <ToolActivity
        api={{} as Api}
        runs={[
          {
            ...run,
            tool_name: "system_shutdown",
            provider: "local_device",
            risk_level: "CRITICAL",
            input_summary: {
              ...run.input_summary,
              risk_level: "CRITICAL",
            },
          },
        ]}
        state="waiting_confirmation"
      />,
    );
    expect(html).toContain("Я понимаю риск — разрешить один раз");
    expect(html).not.toContain("Запомнить мой выбор");
  });
});
