import { expect, history, logIn, send, test } from "./fakeApi";

test("shows each later result, from investigating to resolved", async ({ page, api }) => {
  api.outcomes = [{ reply: "Looking into it.", status: "investigating" }];
  await logIn(page);
  await send(page, "my order was wrong");
  await expect(history(page)).toContainText("Looking into it.");

  const status = page.getByRole("status");
  for (const [reply, next, label] of [
    ["A reviewer will check.", "awaiting_review", "Waiting for review"],
    ["Refund approved.", "processing_refund", "Processing refund"],
    ["Refund done.", "resolved", "Resolved"],
  ] as const) {
    api.push({ reply, status: next, case: { case_id: "CASE-5" } });
    await expect(history(page).getByText(reply)).toBeInViewport({ timeout: 8000 });
    await expect(status).toHaveText(new RegExp(`^Status: ${label}\\s*Case CASE-5$`));
  }
});

test("shows the refund being processed and then resolved", async ({ page, api }) => {
  api.outcomes = [{ reply: "A reviewer will check.", status: "awaiting_review" }];
  await logIn(page);
  await send(page, "my order was wrong");
  const status = page.getByRole("status");
  await expect(status).toContainText("Waiting for review");

  api.push({ reply: "Your refund is being processed.", status: "processing_refund" });
  await expect(status).toContainText("Processing refund", { timeout: 8000 });
  await expect(history(page).getByText("Processing your refund")).toBeVisible();

  api.push({ reply: "Your refund is complete.", status: "resolved" });
  await expect(status).toContainText("Resolved", { timeout: 8000 });
  await expect(history(page)).toContainText("Your refund is complete.");
  await expect(history(page).getByText("Processing your refund")).toHaveCount(0);
});

test("keeps polling after a reload while investigating", async ({ page, api }) => {
  api.outcomes = [{ reply: "Looking into it.", status: "investigating" }];
  await logIn(page);
  await send(page, "my order was wrong");
  await expect(history(page)).toContainText("Looking into it.");

  await page.reload();
  await expect(history(page)).toContainText("Looking into it.");
  api.push({ reply: "Sorted.", status: "resolved" });
  await expect(history(page)).toContainText("Sorted.", { timeout: 8000 });
});

test("shows the result when history could not be read after sending", async ({ page, api }) => {
  api.outcomes = [{ reply: "Looking into it.", status: "investigating" }];
  await logIn(page);
  api.listFailures = [{ status: 500 }];
  await send(page, "my order was wrong");
  await expect(history(page)).toContainText("Looking into it.");

  api.push({ reply: "Sorted.", status: "resolved" });
  await expect(history(page)).toContainText("Sorted.", { timeout: 8000 });
  // The poll replaces the stand-in entries instead of repeating them.
  await expect(history(page).locator("li")).toHaveCount(3);
});
