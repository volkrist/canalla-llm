import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";
import path from "node:path";

async function login(page: Page, request: APIRequestContext, tag: string) {
  const email = `${tag}-${Date.now()}@example.com`;
  const password = "test-password-123";
  await request.post("http://127.0.0.1:8001/auth/register", {
    data: { email, password },
  });
  await page.goto("/");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page
    .getByRole("button", { name: "Войти в Canalla LLM", exact: true })
    .click();
  return { email, password };
}

test("Attachment panel is compact and can always be closed", async ({
  page,
  request,
}) => {
  await login(page, request, "attach-close");
  const trigger = page.getByRole("button", {
    name: "Прикрепить файл",
    exact: true,
  });
  const dialog = page.getByRole("dialog", { name: "Файлы", exact: true });

  // 20 open/close cycles: Escape and the visible close button alternate. Nothing may hang and
  // focus must come back to the composer control every time.
  for (let index = 0; index < 20; index += 1) {
    await trigger.click();
    await expect(dialog).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Закрыть файлы", exact: true }),
    ).toBeFocused();
    if (index % 2 === 0) await page.keyboard.press("Escape");
    else
      await page
        .getByRole("button", { name: "Закрыть файлы", exact: true })
        .click();
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  }

  // The panel is a compact card, not a canvas over the whole application.
  await trigger.click();
  await expect(dialog).toBeVisible();
  const box = await dialog.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.width).toBeLessThanOrEqual(760);
  expect(box!.width).toBeLessThan(1200 - 120);
  // Clicking outside (the native backdrop) closes it and leaves no invisible blocker behind.
  await page.mouse.click(4, 4);
  await expect(dialog).toBeHidden();
  await expect
    .poll(async () =>
      page.evaluate(() => {
        const element = document.elementFromPoint(600, 400);
        return element ? element.closest("dialog") === null : true;
      }),
    )
    .toBe(true);

  // Small window: still openable, internally scrollable and closable.
  await page.setViewportSize({ width: 760, height: 560 });
  await trigger.click();
  await expect(dialog).toBeVisible();
  const small = await dialog.boundingBox();
  expect(small).not.toBeNull();
  expect(small!.height).toBeLessThanOrEqual(560);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("A chosen file is attached to the next message and reaches the model", async ({
  page,
  request,
}) => {
  // CPU indexing of a document plus a real model turn is legitimately slower than the default
  // 45 s test budget on a busy host; the assertion timeouts below are still explicit.
  test.setTimeout(180_000);
  await login(page, request, "attach-flow");
  await page
    .getByRole("button", { name: "Прикрепить файл", exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "Файлы", exact: true });
  await expect(dialog).toBeVisible();
  await page
    .getByLabel("Загрузить файлы", { exact: true })
    .setInputFiles(
      path.resolve("../backend/tests/fixtures/documents/aurora.txt"),
    );
  const row = page.locator(".document-row").filter({ hasText: "aurora.txt" });
  await expect(row).toContainText("Готов", { timeout: 60000 });
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  const chip = page.locator(".composer-attachments");
  await expect(chip).toBeVisible();
  await expect(chip).toContainText("aurora.txt");

  await page
    .getByRole("textbox", { name: "Сообщение", exact: true })
    .fill("Где проект Аврора хранит резервные копии и каков срок хранения?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.locator(".message.assistant")).toContainText(
    "В запрос передан контекст документов",
    { timeout: 25000 },
  );
  // The chip is a per-message state; after a successful send the next message starts clean.
  await expect(chip).toHaveCount(0);

  // Removing a chip before send never deletes the uploaded document.
  await page
    .getByRole("button", { name: "Прикрепить файл", exact: true })
    .click();
  await page.getByLabel("Загрузить файлы", { exact: true }).setInputFiles({
    name: "runbook.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Canalla attachment regression: runbook notes.\n"),
  });
  await expect(
    page.locator(".document-row").filter({ hasText: "runbook.txt" }),
  ).toContainText("Готов", { timeout: 30000 });
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("button", { name: /Убрать вложение runbook/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: /Убрать вложение runbook/ }).click();
  await expect(page.locator(".composer-attachments")).toHaveCount(0);
  await page.getByRole("button", { name: "Файлы", exact: true }).click();
  await expect(
    page.locator(".document-row").filter({ hasText: "aurora.txt" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("dialog", { name: "Файлы", exact: true }),
  ).toBeHidden();
});
