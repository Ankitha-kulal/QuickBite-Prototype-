import { box, expect, history, logIn, send, test } from "./fakeApi";

const theme = () => document.documentElement.dataset.theme;

test("follows the system theme until one is chosen", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  expect(await page.evaluate(theme)).toBe("dark");
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(() => page.evaluate(theme)).toBe("light");

  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await page.reload();
  expect(await page.evaluate(theme)).toBe("dark");
  await expect(page.getByRole("button", { name: "Switch to light theme" })).toBeVisible();
});

test("shows a typing indicator only while waiting", async ({ page }) => {
  await logIn(page);
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  // Runs before the fake API's handler, to delay the reply.
  await page.route("**/messages", async (route) => {
    if (route.request().method() === "POST") await held;
    await route.fallback();
  });

  await send(page, "cold fries");
  await expect(history(page).getByText("Assistant is typing")).toBeVisible();
  release();
  await expect(history(page)).toContainText("Here is your answer.");
  await expect(history(page).getByText("Assistant is typing")).toHaveCount(0);
});

test("shows progress while a result is outstanding", async ({ page, api }) => {
  api.outcomes = [{ reply: "Looking into it.", status: "investigating" }];
  await logIn(page);
  await send(page, "wrong order");
  await expect(history(page).getByText("Investigating your complaint")).toBeVisible();
  api.push({ reply: "Sorted.", status: "resolved" });
  await expect(history(page)).toContainText("Sorted.", { timeout: 8000 });
  await expect(history(page).getByText("Investigating your complaint")).toHaveCount(0);
});

test("stamps messages with their time", async ({ page }) => {
  await logIn(page);
  await send(page, "cold fries");
  await expect(history(page).locator("li time")).toHaveCount(2);
  await expect(history(page).locator("li time").first()).toHaveAttribute(
    "datetime",
    "2026-01-01T12:00:00+05:30",
  );
});

test("the message box grows with the text, up to a limit", async ({ page }) => {
  await logIn(page);
  const height = async () => (await box(page).boundingBox())!.height;
  const one = await height();
  await box(page).fill("a\nb\nc");
  expect(await height()).toBeGreaterThan(one + 20);
  await box(page).fill("line\n".repeat(40));
  expect(await height()).toBeLessThanOrEqual(144);
  await box(page).fill("");
  expect(await height()).toBe(one);
});

test("scrolls to the newest message", async ({ page, api }) => {
  api.outcomes = [{ reply: "Long.\n".repeat(60) }, { reply: "The last one." }];
  await logIn(page);
  await send(page, "first");
  await expect(history(page)).toContainText("Long.");
  await history(page).evaluate((el) => el.scrollTo({ top: 0, behavior: "instant" }));
  await send(page, "second");
  await expect(history(page).getByText("The last one.")).toBeInViewport();
});

test("stays on the newest message while the composer grows", async ({ page, api }) => {
  api.outcomes = [{ reply: `${"Long.\n".repeat(60)}The end.` }];
  await logIn(page);
  await send(page, "first");
  await expect(history(page)).toContainText("The end.");
  const below = () =>
    history(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
  await expect.poll(below).toBeLessThan(2);
  await box(page).fill("a\nb\nc\nd\ne");
  await expect.poll(below).toBeLessThan(2);
});

test("turns animation off for reduced motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await logIn(page);
  await send(page, "hello");
  const reply = history(page).locator("li.assistant");
  await expect(reply).toHaveCSS("animation-name", "none");
  await expect(history(page)).toHaveCSS("scroll-behavior", "auto");
});
