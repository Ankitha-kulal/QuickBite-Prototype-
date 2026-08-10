import { box, expect, history, logIn, send, sendButton, test } from "./fakeApi";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const EXPIRED = "Your session expired. Log in again.";

test.describe("login", () => {
  for (const customerId of ["CUST-1001", "CUST-2002"]) {
    test(`logs in ${customerId} and can log out`, async ({ page, api }) => {
      await logIn(page, customerId);
      expect(api.logins).toEqual([{ customer_id: customerId }]);
      await expect(page.getByText(customerId, { exact: true })).toBeVisible();
      await expect(box(page)).toBeFocused();

      await page.getByRole("button", { name: "Log out" }).click();
      await expect(page.getByRole("button", { name: `Continue as ${customerId}` })).toBeVisible();
      await page.reload();
      await expect(page.getByRole("button", { name: `Continue as ${customerId}` })).toBeVisible();
    });
  }

  test("works from the keyboard", async ({ page }) => {
    await page.goto("/");
    await page.keyboard.press("Tab");
    await expect(page.getByRole("button", { name: "Continue as CUST-1001" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(box(page)).toBeFocused();
  });

  test("shows a failed login", async ({ page, api }) => {
    api.loginFailures = [{ status: 500, message: "Database is down" }];
    await page.goto("/");
    await page.getByRole("button", { name: "Continue as CUST-1001" }).click();
    await expect(page.getByRole("alert")).toHaveText("Database is down");
    await expect(page.getByRole("button", { name: "Continue as CUST-1001" })).toBeEnabled();
  });

  test("waits out a 429", async ({ page, api }) => {
    api.loginFailures = [{ status: 429, headers: { "Retry-After": "2" } }];
    await page.goto("/");
    const button = page.getByRole("button", { name: "Continue as CUST-1001" });
    await button.click();
    await expect(page.getByRole("alert")).toContainText(/Try again in [12] s/);
    await expect(button).toBeDisabled();
    await expect(button).toBeEnabled({ timeout: 5000 });
  });
});

test.describe("sending", () => {
  test("sends a message and shows the reply", async ({ page, api }) => {
    api.outcomes = [{ reply: "Line one\nLine two" }];
    await logIn(page);
    await expect(sendButton(page)).toBeDisabled();

    await box(page).pressSequentially("my fries were");
    await box(page).press("Shift+Enter");
    await box(page).pressSequentially("cold");
    await box(page).press("Enter");

    await expect(history(page).getByText("Line one")).toHaveText("Line one\nLine two", {
      useInnerText: true,
    });
    await expect(history(page).locator("li")).toHaveCount(2);
    await expect(box(page)).toHaveValue("");
    await expect(box(page)).toBeFocused();
    expect(api.sends).toEqual([
      {
        client_message_id: expect.stringMatching(UUID),
        text: "my fries were\ncold",
        attachment_ids: [],
      },
    ]);
  });

  test("ignores a blank message", async ({ page, api }) => {
    await logIn(page);
    await send(page, "   ");
    await expect(sendButton(page)).toBeDisabled();
    expect(api.sends).toEqual([]);
  });

  test("keeps focus in the box after the Send button is used", async ({ page }) => {
    await logIn(page);
    await box(page).fill("hello");
    await page.keyboard.press("Tab");
    await expect(sendButton(page)).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(history(page)).toContainText("Here is your answer.");
    await expect(box(page)).toBeFocused();
  });

  test("gives each new message its own id", async ({ page, api }) => {
    await logIn(page);
    await send(page, "hello");
    await expect(history(page).locator("li")).toHaveCount(2);
    await send(page, "hello");
    await expect(history(page).locator("li")).toHaveCount(4);
    expect(api.sends[1].client_message_id).not.toBe(api.sends[0].client_message_id);
  });

  test("shows the status, case id and citations", async ({ page, api }) => {
    api.outcomes = [
      {
        reply: "I have opened a case.",
        status: "awaiting_customer",
        case: { case_id: "CASE-77" },
        citations: [{ title: "Missing items", clause_id: "R-2.1" }],
      },
      { reply: "Thank you." , status: "resolved" },
    ];
    await logIn(page);
    await send(page, "an item was missing");

    const status = page.getByRole("status");
    await expect(status).toHaveText(/^Status: Waiting for your reply\s*Case CASE-77$/);
    await expect(history(page).getByText("Case CASE-77")).toBeVisible();
    await expect(history(page).getByRole("list", { name: "Sources" })).toHaveText(
      "Missing items (R-2.1)",
    );

    // The case id stays when a later reply carries none.
    await send(page, "the fries");
    await expect(status).toHaveText(/^Status: Resolved\s*Case CASE-77$/);
  });

  test("shows a notice as a banner, not a reply bubble", async ({ page, api }) => {
    const message = "Order tracking is not available in this version.";
    api.outcomes = [{ reply: message, notice: { code: "feature_unavailable", message } }];
    await logIn(page);
    await send(page, "where is my order?");

    const banner = history(page).locator("li.notice p");
    await expect(banner).toHaveText(message);
    await expect(history(page).getByText(message)).toHaveCount(1);
    await expect(history(page).locator("li.assistant")).toHaveCount(0);
    await expect(history(page).getByRole("button")).toHaveCount(0);

    await page.reload();
    await expect(banner).toHaveText(message);
    await expect(history(page).locator("li.assistant")).toHaveCount(0);
  });
});

test.describe("retry", () => {
  test("reuses client_message_id, and a changed text gets a new one", async ({ page, api }) => {
    api.outcomes = ["offline", { status: 500, message: "Boom." }, "offline"];
    await logIn(page);
    await send(page, "cold fries");

    const alert = page.getByRole("alert");
    await expect(alert).toContainText("Not sent. Could not reach the server.");
    await expect(box(page)).toHaveValue("cold fries");
    await sendButton(page).click();
    await expect(alert).toContainText("Not sent. Boom.");
    await box(page).press("Enter");
    await expect(alert).toContainText("Could not reach the server.");
    expect(new Set(api.sends.map((s) => s.client_message_id)).size).toBe(1);

    await send(page, "cold fries and a warm coke");
    await expect(history(page)).toContainText("Here is your answer.");
    await expect(alert).toBeEmpty();
    expect(api.sends).toHaveLength(4);
    expect(api.sends[3].client_message_id).not.toBe(api.sends[0].client_message_id);
  });

  test("keeps the id across a reload", async ({ page, api }) => {
    api.outcomes = ["offline"];
    await logIn(page);
    await send(page, "cold fries");
    await expect(box(page)).toHaveValue("cold fries");

    await page.reload();
    await expect(box(page)).toHaveValue("cold fries");
    await box(page).press("Enter");
    await expect(history(page)).toContainText("Here is your answer.");
    expect(api.sends[1].client_message_id).toBe(api.sends[0].client_message_id);
  });

  test("does not repeat a message the server had already processed", async ({ page, api }) => {
    api.outcomes = ["lost"];
    await logIn(page);
    await send(page, "cold fries");
    await expect(box(page)).toHaveValue("cold fries");

    // The reload shows what the server stored; the unsent text is still in the box.
    await page.reload();
    await expect(history(page).locator("li")).toHaveCount(2);
    await box(page).press("Enter");
    await expect(box(page)).toHaveValue("");
    await expect(sendButton(page)).toBeDisabled();
    await expect(history(page).locator("li.pending")).toHaveCount(0);
    await expect(history(page).locator("li")).toHaveCount(2);
  });

  test("retries a 409 by itself with the same id", async ({ page, api }) => {
    api.outcomes = [{ status: 409 }];
    await logIn(page);
    await send(page, "cold fries");
    await expect(history(page)).toContainText("Here is your answer.", { timeout: 10_000 });
    expect(api.sends).toHaveLength(2);
    expect(api.sends[1].client_message_id).toBe(api.sends[0].client_message_id);
  });
});

test.describe("errors", () => {
  test("a 401 on send returns to login", async ({ page, api }) => {
    api.outcomes = [{ status: 401 }];
    await logIn(page);
    await send(page, "hello");
    await expect(page.getByRole("status")).toHaveText(EXPIRED);
    await expect(page.getByRole("button", { name: "Continue as CUST-1001" })).toBeVisible();

    await page.getByRole("button", { name: "Continue as CUST-1001" }).click();
    await expect(box(page)).toHaveValue("");
  });

  test("a 401 while loading history returns to login", async ({ page, api }) => {
    await logIn(page);
    api.listFailures = [{ status: 401 }];
    await page.reload();
    await expect(page.getByRole("status")).toHaveText(EXPIRED);
  });

  test("a 429 blocks sending for Retry-After seconds", async ({ page, api }) => {
    api.outcomes = [{ status: 429, headers: { "Retry-After": "3" } }];
    await logIn(page);
    await send(page, "hello");

    const alert = page.getByRole("alert");
    await expect(alert).toContainText("You can send again in 3 s.");
    await expect(sendButton(page)).toBeDisabled();
    await box(page).press("Enter");
    await expect(alert).toContainText("in 1 s.");
    expect(api.sends).toHaveLength(1);

    await expect(sendButton(page)).toBeEnabled({ timeout: 5000 });
    await expect(alert).toBeEmpty();
    await sendButton(page).click();
    await expect(history(page)).toContainText("Here is your answer.");
    expect(api.sends[1].client_message_id).toBe(api.sends[0].client_message_id);
  });
});

test.describe("polling", () => {
  for (const status of ["investigating", "awaiting_review", "processing_refund"] as const) {
    test(`polls while ${status} and stops after the result`, async ({ page, api }) => {
      api.outcomes = [{ reply: "Working on it.", status, case: { case_id: "CASE-9" } }];
      await logIn(page);
      await send(page, "my order was wrong");
      await expect(history(page)).toContainText("Working on it.");

      api.push({ reply: "All done.", status: "resolved", case: { case_id: "CASE-9" } });
      await expect(history(page)).toContainText("All done.", { timeout: 8000 });
      await expect(page.getByRole("status")).toHaveText(/^Status: Resolved\s*Case CASE-9$/);
      await expect(history(page).locator("li")).toHaveCount(3);
      // The poll asked only for what came after the last known message.
      expect(api.reads.at(-1)).toBe("2");

      const reads = api.reads.length;
      await page.waitForTimeout(4000);
      expect(api.reads).toHaveLength(reads);
    });
  }

  test("does not poll after an ordinary reply", async ({ page, api }) => {
    await logIn(page);
    await send(page, "hello");
    await expect(history(page)).toContainText("Here is your answer.");
    const reads = api.reads.length;
    await page.waitForTimeout(4000);
    expect(api.reads).toHaveLength(reads);
  });

  test("continues after a notice and after a failed poll", async ({ page, api }) => {
    const message = "Ordering is not available in this version.";
    api.outcomes = [
      { reply: "Looking into it.", status: "investigating" },
      {
        reply: message,
        status: "investigating",
        notice: { code: "feature_unavailable", message },
      },
    ];
    await logIn(page);
    await send(page, "my order was wrong");
    await send(page, "order a wrap");
    await expect(history(page).locator("li.notice p")).toHaveText(message);

    api.listFailures = [{ status: 500 }];
    await expect(page.getByRole("alert")).toHaveText("Could not get updates. Retrying.", {
      timeout: 8000,
    });
    api.push({ reply: "All done.", status: "resolved" });
    await expect(history(page)).toContainText("All done.", { timeout: 8000 });
    await expect(page.getByRole("alert")).toBeEmpty();
  });
});

test("never renders text as HTML", async ({ page, api }) => {
  const payload = (name: string) => `<img src=x onerror="window.injected='${name}'"><b>${name}</b>`;
  api.outcomes = [
    {
      reply: payload("reply"),
      case: { case_id: payload("case") },
      citations: [{ title: payload("title"), clause_id: payload("clause") }],
    },
    {
      reply: payload("notice"),
      notice: { code: "feature_unavailable", message: payload("notice") },
    },
  ];
  await logIn(page);
  await send(page, payload("customer"));
  await expect(history(page)).toContainText(payload("reply"));
  await send(page, "again");

  for (const name of ["customer", "reply", "case", "title", "clause", "notice"]) {
    await expect(history(page)).toContainText(payload(name));
  }
  await expect(page.locator("#root img, #root b")).toHaveCount(0);
  expect(await page.evaluate(() => "injected" in window)).toBe(false);
});

test.describe("narrow viewport", () => {
  test.use({ viewport: { width: 320, height: 568 } });

  const overflow = () => document.documentElement.scrollWidth - window.innerWidth;

  test("login fits", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("button", { name: "Continue as CUST-2002" })).toBeInViewport();
    expect(await page.evaluate(overflow)).toBeLessThanOrEqual(0);
  });

  test("a long conversation fits and the send box stays on screen", async ({ page, api }) => {
    const long = "x".repeat(300);
    const message = "Tracking is not available in this version.";
    api.outcomes = [
      {
        reply: `${long}\n${"More text. ".repeat(80)}`,
        status: "awaiting_customer",
        case: { case_id: long.slice(0, 60) },
        citations: [{ title: long, clause_id: "R-1" }],
      },
      { reply: message, notice: { code: "feature_unavailable", message } },
    ];
    await logIn(page);
    await send(page, long);
    await expect(history(page)).toContainText("More text.");
    await send(page, "where is it");
    await expect(history(page).locator("li.notice")).toBeInViewport();

    await expect(box(page)).toBeInViewport({ ratio: 1 });
    await expect(sendButton(page)).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("button", { name: "Log out" })).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(overflow)).toBeLessThanOrEqual(0);
    const sideways = await history(page).evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(sideways).toBeLessThanOrEqual(0);
    const pageScroll = await page.evaluate(
      () => document.documentElement.scrollHeight - window.innerHeight,
    );
    expect(pageScroll).toBeLessThanOrEqual(0);
  });
});
