import { expect, test } from "@playwright/test";

/**
 * «Настройки → Автономность и разрешения», driven through the real window.
 *
 * The backend persists the mode and the rules; this spec proves the panel reads that persisted
 * state back (the mocks keep it between reads, exactly like the database does), edits it with the
 * right requests, and never shows a rule it just revoked as still active.
 */

const toolPreferences = {
  search_enabled: true,
  fetch_enabled: true,
  default_mode: "auto",
  agent_mode: "auto",
  agent_enabled: true,
  agent_run_budget: 0.25,
  agent_daily_budget: 1,
  agent_max_runtime: 120,
  agent_max_runs: 2,
  agent_max_steps: 20,
  browser_mode: "auto",
  browser_enabled: true,
  tinyfish_paid_task_budget_usd: 1,
  browser_max_sessions: 2,
  browser_max_minutes: 10,
  tor_mode: "auto",
  tor_enabled: true,
  tor_browser_mode: "auto",
  computer_mode: "ask",
  autonomy_mode: "remember",
  workspace_roots: ["C:\\work\\alpha"],
  auto_commit: false,
  allow_push: false,
};

const computePreferences = {
  selection: "automatic",
  strategy: "balanced",
  min_vram_gb: 48,
  max_hourly_price: 2.19,
  session_budget: 6,
  auto_stop_minutes: 10,
  gpu_id: null,
  auto_connect: false,
  auto_search: false,
  search_interval: 30,
  auto_start: false,
};

test("autonomy mode, saved rules and GPU auto-start persist through a reopen", async ({
  page,
}) => {
  let tools = { ...toolPreferences };
  const toolPuts: Array<Record<string, unknown>> = [];
  let compute = { ...computePreferences };
  const computePuts: Array<Record<string, unknown>> = [];
  let rules = [
    {
      id: "rule-1",
      tool_name: "write_file",
      workspace: "C:\\work\\alpha",
      capability: "local_fs",
      constraints: {},
      created_at: "2026-11-26T10:00:00+00:00",
      last_used_at: "2026-11-26T10:05:00+00:00",
      uses: 3,
      revoked: false,
    },
  ];
  const deleted: string[] = [];

  await page.route(
    (url) => url.pathname === "/tools/preferences",
    async (route) => {
      if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON();
        toolPuts.push(body);
        tools = { ...tools, ...body };
        return route.fulfill({ json: tools });
      }
      return route.fulfill({ json: tools });
    },
  );
  await page.route(
    (url) => url.pathname === "/compute/preferences",
    async (route) => {
      if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON();
        computePuts.push(body);
        compute = { ...compute, ...body };
        return route.fulfill({ json: compute });
      }
      return route.fulfill({ json: compute });
    },
  );
  await page.route(
    (url) => url.pathname === "/compute/status",
    (route) =>
      route.fulfill({
        json: {
          configured: true,
          state: "offline",
          can_control: true,
          server_now: new Date().toISOString(),
          datacenter: "US-MO-1",
          policy: {
            datacenters: [
              { datacenter: "US-MO-1", volume_id: "y92bt25ru8" },
              { datacenter: "US-TX-3", volume_id: "uwgeaie5b0" },
            ],
          },
        },
      }),
  );
  await page.route(
    (url) => url.pathname === "/tools/permissions",
    (route) => {
      if (route.request().method() === "DELETE") {
        rules = rules.map((rule) => ({ ...rule, revoked: true }));
        return route.fulfill({ json: { revoked: 1 } });
      }
      return route.fulfill({ json: rules });
    },
  );
  await page.route(
    (url) => url.pathname.startsWith("/tools/permissions/"),
    (route) => {
      deleted.push(url_id(route.request().url()));
      const id = url_id(route.request().url());
      rules = rules.map((rule) =>
        rule.id === id ? { ...rule, revoked: true } : rule,
      );
      return route.fulfill({ json: { revoked: true } });
    },
  );

  await page.goto("/");
  await page.getByRole("button", { name: "Регистрация", exact: true }).click();
  await page
    .getByLabel("Email", { exact: true })
    .fill(`settings-perm-${Date.now()}@example.com`);
  await page.getByLabel("Пароль", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Создать аккаунт", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Сервисы", exact: true }),
  ).toBeVisible();

  async function openPermissions() {
    await page.getByRole("button", { name: "Settings", exact: true }).click();
    await page
      .getByRole("button", { name: "Автономность и разрешения", exact: true })
      .click();
    await expect(page.getByTestId("permissions-settings")).toBeVisible();
  }

  await openPermissions();

  // The three modes are real choices; the persisted one is selected.
  const remember = page.getByRole("radio", {
    name: /Запоминать разрешения/,
  });
  await expect(remember).toBeChecked();
  const saved = page.getByTestId("permission-list");
  await expect(saved).toContainText("write_file");
  await expect(saved).toContainText("C:\\work\\alpha");

  // Revoking one rule is an immediate, visible change.
  await page.getByRole("button", { name: "Отозвать", exact: true }).click();
  await expect(page.getByTestId("permission-list")).toHaveCount(0);
  expect(deleted).toEqual(["rule-1"]);

  // Switching the mode is persisted by the backend, not just in the widget.
  await page.getByRole("radio", { name: /Спрашивать каждый раз/ }).check();
  await expect
    .poll(() => toolPuts.map((body) => body.autonomy_mode))
    .toEqual(["ask"]);

  // GPU policy: the volume list is read-only and comes from the deployment itself.
  await expect(page.getByTestId("gpu-volume-note")).toContainText("y92bt25ru8");
  await expect(page.getByTestId("gpu-volume-note")).toContainText("uwgeaie5b0");
  await page.getByLabel("Максимальная цена GPU за час, $").fill("2.19");
  await page.getByTestId("gpu-auto-start").check();
  await expect
    .poll(() => computePuts.some((body) => body.auto_start === true))
    .toBe(true);

  // Reopen: the panel reads the saved state again, exactly like after a restart.
  await page.getByLabel("Закрыть настройки").click();
  await openPermissions();
  await expect(
    page.getByRole("radio", { name: /Спрашивать каждый раз/ }),
  ).toBeChecked();
  await expect(page.getByTestId("gpu-auto-start")).toBeChecked();
});

function url_id(value: string) {
  return new URL(value).pathname.split("/").pop() || "";
}
