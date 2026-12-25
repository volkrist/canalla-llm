import { expect, test, type Page } from "@playwright/test";

/**
 * The click that used to do nothing.
 *
 * A real browser flow against the e2e backend, with the tool-run list answered by a fixture that
 * keeps saying `waiting_confirmation` after the decision — the worst case the product must handle.
 * The dialog has to close from the response itself, the payload has to carry the remember choice,
 * and the task must not need a reload to move on.
 */

const password = "test-password-123";

async function register(page: Page, email: string) {
  await page.getByRole("button", { name: "Регистрация", exact: true }).click();
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page
    .getByRole("button", { name: "Создать аккаунт", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Сервисы", exact: true }),
  ).toBeVisible();
}

const pendingRun = {
  id: "run-permission-1",
  chat_id: "ignored",
  generation_id: "generation",
  tool_name: "write_file",
  provider: "local_device",
  status: "waiting_confirmation",
  risk_level: "SENSITIVE",
  input_summary: {
    reason: "нужно сохранить правку",
    action_detail: "записать app.py",
    target: "app.py",
    consequences: "файл изменится",
    risk_level: "SENSITIVE",
    elevation_required: "no",
  },
  cost_actual: null,
  cost_estimate: null,
  result_metadata: {},
  error_code: null,
};

test("allow once closes the dialog immediately and continues the task", async ({
  page,
}) => {
  const bodies: unknown[] = [];
  let listCalls = 0;
  await page.route(
    (url) => url.pathname === "/tools/runs",
    (route) => {
      listCalls += 1;
      return route.fulfill({ json: [pendingRun] });
    },
  );
  await page.route(
    (url) => url.pathname === "/tools/runs/run-permission-1/confirm",
    async (route) => {
      bodies.push(route.request().postDataJSON());
      return route.fulfill({
        json: { status: "approved", already: false, remembered: "rule-1" },
      });
    },
  );
  await page.route(
    (url) => url.pathname === "/tasks",
    (route) => route.fulfill({ json: [] }),
  );

  await page.goto("/");
  await register(page, `perm-${Date.now()}@example.com`);
  await page
    .getByRole("textbox", { name: "Сообщение", exact: true })
    .fill("Поправь app.py");
  await page.getByRole("button", { name: "Send", exact: true }).click();

  const dialog = page.getByRole("alertdialog", {
    name: "Подтвердить внешнее действие",
  });
  await expect(dialog).toBeVisible({ timeout: 20000 });
  await expect(dialog).toContainText("Разрешить один раз");
  await expect(dialog).toContainText("app.py");

  // The remember choice is a real, explicit choice and it changes the button.
  await dialog
    .getByLabel("Запомнить мой выбор для этого рабочего пространства")
    .check();
  await expect(dialog).toContainText("Разрешить и запомнить здесь");

  await dialog
    .getByRole("button", { name: "Разрешить и запомнить здесь" })
    .click();

  // The dialog is gone from the answer itself, even though the list still reports it pending.
  await expect(dialog).toBeHidden({ timeout: 5000 });
  await expect(
    page.getByRole("status").filter({ hasText: "Разрешено. Продолжаю…" }),
  ).toBeVisible();
  expect(bodies).toEqual([{ allow: true, remember: true }]);
  expect(listCalls).toBeGreaterThan(1);
});

test("a run the backend creates later still reaches the open chat", async ({
  page,
}) => {
  // A parked task resumed by the backend (or a turn recovered after a restart) creates its run
  // with no stream of its own. Before the bounded re-read the window never learned about it, so
  // the task waited in WAITING_CONFIRMATION with no dialog on screen.
  let armed = false;
  await page.route(
    (url) => url.pathname === "/tools/runs",
    (route) => route.fulfill({ json: armed ? [pendingRun] : [] }),
  );
  await page.route(
    (url) => url.pathname === "/tools/runs/run-permission-1/confirm",
    (route) =>
      route.fulfill({
        json: { status: "approved", already: false, remembered: null },
      }),
  );
  await page.route(
    (url) => url.pathname === "/tasks",
    (route) => route.fulfill({ json: [] }),
  );

  await page.goto("/");
  await register(page, `perm-late-${Date.now()}@example.com`);
  await page
    .getByRole("textbox", { name: "Сообщение", exact: true })
    .fill("Привет");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Stop generation", exact: true }),
  ).toBeHidden({ timeout: 20000 });

  armed = true;
  const dialog = page.getByRole("alertdialog", {
    name: "Подтвердить внешнее действие",
  });
  await expect(dialog).toBeVisible({ timeout: 20000 });
  await expect(dialog).toContainText("Разрешить один раз");
});

test("cancel is a different answer and saves no rule", async ({ page }) => {
  const bodies: unknown[] = [];
  await page.route(
    (url) => url.pathname === "/tools/runs",
    (route) => route.fulfill({ json: [pendingRun] }),
  );
  await page.route(
    (url) => url.pathname === "/tools/runs/run-permission-1/confirm",
    async (route) => {
      bodies.push(route.request().postDataJSON());
      return route.fulfill({
        json: { status: "stopped", already: false, remembered: null },
      });
    },
  );
  await page.route(
    (url) => url.pathname === "/tasks",
    (route) => route.fulfill({ json: [] }),
  );

  await page.goto("/");
  await register(page, `perm-no-${Date.now()}@example.com`);
  await page
    .getByRole("textbox", { name: "Сообщение", exact: true })
    .fill("Поправь app.py");
  await page.getByRole("button", { name: "Send", exact: true }).click();

  const dialog = page.getByRole("alertdialog", {
    name: "Подтвердить внешнее действие",
  });
  await expect(dialog).toBeVisible({ timeout: 20000 });
  await dialog
    .getByLabel("Запомнить мой выбор для этого рабочего пространства")
    .check();
  await dialog.getByRole("button", { name: "Отмена" }).click();

  await expect(dialog).toBeHidden({ timeout: 5000 });
  await expect(
    page.getByRole("status").filter({ hasText: "Отменено." }),
  ).toBeVisible();
  expect(bodies).toEqual([{ allow: false, remember: false }]);
});
