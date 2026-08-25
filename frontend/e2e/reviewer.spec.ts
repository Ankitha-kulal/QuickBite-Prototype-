import type { Page } from "@playwright/test";

import { formatPaise, parseRupees } from "../src/money";
import { expect, test } from "./fakeApi";
import { fakeReviewer, openCase, PASSWORD, reviewerLogIn } from "./fakeReviewer";

const amount = (page: Page) => page.getByLabel("Refund amount (rupees)");
const approve = (page: Page) => page.getByRole("button", { name: "Approve refund" });
const confirmBox = (page: Page) => page.getByRole("dialog", { name: "Approve this refund?" });
const alert = (page: Page) => page.getByRole("alert").first();

async function start(page: Page) {
  const fake = await fakeReviewer(page);
  await page.goto("/reviewer");
  await reviewerLogIn(page);
  return fake;
}

test("converts rupees and paise without rounding errors", () => {
  expect(parseRupees("99")).toBe(9900);
  expect(parseRupees("99.5")).toBe(9950);
  expect(parseRupees("0.29")).toBe(29);
  expect(parseRupees("1234.57")).toBe(123457);
  for (const bad of ["", "-1", "1.234", "1e3", "1,000", ".5", "abc"]) {
    expect(parseRupees(bad), bad).toBeNull();
  }
  expect(formatPaise(5)).toBe("₹0.05");
  expect(formatPaise(12490000)).toBe("₹1,24,900.00");
});

test("logs in with a password", async ({ page }) => {
  const fake = await fakeReviewer(page);
  await page.goto("/reviewer");
  await page.getByLabel("Reviewer password").fill("guess");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alert")).toHaveText("Wrong password.");
  await page.getByLabel("Reviewer password").fill(PASSWORD);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Waiting for review" })).toBeVisible();
  expect(fake.logins.at(-1)).toEqual({ role: "reviewer", password: PASSWORD });

  await page.getByRole("button", { name: "Log out" }).click();
  await page.reload();
  await expect(page.getByLabel("Reviewer password")).toBeVisible();
});

test("lists high priority first and shows a case", async ({ page }) => {
  const fake = await start(page);
  const items = page.getByRole("region", { name: "Waiting for review" }).getByRole("listitem");
  await expect(items).toHaveCount(2);
  await expect(items.first()).toContainText("CASE-2");
  await expect(items.first()).toContainText("High priority");
  await expect(items.first()).toContainText("Proposed ₹99.00");

  await openCase(page, "CASE-2");
  await expect(page.getByRole("heading", { name: "Case CASE-2" })).toBeFocused();
  for (const text of [
    "Receipt only",
    "repeat claims",
    "₹189.00",
    "₹1,249.00",
    "Peri Peri Fries: missing, quantity 1",
    "<b>not</b> in the bag",
    "Passed within time window",
    "Failed photo matches",
    "Up to ₹20.57, clause R-2.2",
    "One box is missing.",
    "Missing items (R-2.1)",
    "At most ₹119.57.",
  ]) {
    await expect(page.getByRole("main")).toContainText(text);
  }
  await expect(page.getByRole("img", { name: "Evidence photo 1" })).toHaveAttribute("src", /^blob:/);
  expect(new Set(fake.downloads)).toEqual(new Set(["photo-1"]));
});

test("approves only after confirming, in paise", async ({ page }) => {
  const fake = await start(page);
  await openCase(page, "CASE-2");
  await expect(amount(page)).toHaveValue("99.00");

  for (const [value, problem] of [
    ["119.58", "cannot be more than ₹119.57"],
    ["0", "must be above ₹0"],
    ["12.345", "Enter an amount in rupees"],
  ]) {
    await amount(page).fill(value);
    await approve(page).click();
    await expect(page.getByRole("main")).toContainText(problem);
    await expect(amount(page)).toBeFocused();
    await expect(confirmBox(page)).toBeHidden();
  }

  await amount(page).fill("119.57");
  await approve(page).click();
  await expect(confirmBox(page)).toContainText("₹119.57 will be refunded for case CASE-2.");
  await expect(page.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(confirmBox(page)).toBeHidden();
  expect(fake.decisions).toEqual([]);

  await page.getByLabel("Note (optional)").fill("checked");
  await approve(page).click();
  await page.getByRole("button", { name: "Confirm refund" }).click();
  await expect(page.getByRole("status")).toContainText("Approval accepted.");
  await expect(page.getByRole("button", { name: /CASE-2/ })).toHaveCount(0);
  expect(fake.decisions).toEqual([
    {
      id: "inv-2",
      body: { decision: "approve", amount_minor: 11957, note: "checked", expected_version: 1 },
    },
  ]);
});

for (const [button, decision] of [
  ["Reject", "reject"],
  ["Request evidence", "request_evidence"],
]) {
  test(`${decision} sends no amount`, async ({ page }) => {
    const fake = await start(page);
    await openCase(page, "CASE-1");
    await page.getByRole("button", { name: button }).click();
    await expect(page.getByRole("status")).toContainText("accepted");
    expect(fake.decisions).toEqual([
      { id: "inv-1", body: { decision, note: "", expected_version: 1 } },
    ]);
  });
}

test("a 409 reloads the case before another decision", async ({ page }) => {
  const fake = await start(page);
  await openCase(page, "CASE-1");
  fake.decisionFailures = [{ status: 409 }];
  fake.reviews[1].version = 2;
  await page.getByRole("button", { name: "Reject" }).click();
  await expect(alert(page)).toContainText("Your decision was not recorded.");
  await expect(page.getByRole("heading", { name: "Case CASE-1" })).toBeVisible();

  await page.getByRole("button", { name: "Reject" }).click();
  await expect(page.getByRole("status")).toContainText("Rejection accepted.");
  expect(fake.decisions.map((d) => d.body.expected_version)).toEqual([1, 2]);
});

test("a 409 on a case decided elsewhere closes it", async ({ page }) => {
  const fake = await start(page);
  await openCase(page, "CASE-1");
  fake.decisionFailures = [{ status: 409 }];
  fake.reviews = [fake.reviews[0]];
  await page.getByRole("button", { name: "Reject" }).click();
  await expect(alert(page)).toContainText("changed or was already decided");
  await expect(page.getByText("Select a case to review it.")).toBeVisible();
  await expect(page.getByRole("button", { name: /CASE-1/ })).toHaveCount(0);
});

test("a 422 shows the reason and keeps the form", async ({ page }) => {
  const fake = await start(page);
  await openCase(page, "CASE-1");
  fake.decisionFailures = [{ status: 422, message: "Amount exceeds the limit" }];
  await page.getByLabel("Note (optional)").fill("keep me");
  await page.getByRole("button", { name: "Reject" }).click();
  await expect(alert(page)).toHaveText("Your decision was not accepted: Amount exceeds the limit");
  await expect(page.getByLabel("Note (optional)")).toHaveValue("keep me");
});

for (const [status, text] of [
  [401, "Your session expired. Log in again."],
  [403, "does not have the reviewer role"],
] as const) {
  test(`a ${status} returns to the reviewer login`, async ({ page }) => {
    const fake = await start(page);
    fake.listFailures = [{ status }];
    await page.getByRole("button", { name: "Refresh" }).click();
    await expect(page.getByRole("status")).toContainText(text);
    await expect(page.getByLabel("Reviewer password")).toBeVisible();
  });
}

test.describe("narrow viewport", () => {
  test.use({ viewport: { width: 320, height: 568 } });

  test("shows the queue or one case, without sideways scrolling", async ({ page }) => {
    await start(page);
    const overflow = () =>
      page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(await overflow()).toBeLessThanOrEqual(0);

    await openCase(page, "CASE-2");
    await expect(page.getByRole("heading", { name: "Waiting for review" })).toBeHidden();
    expect(await overflow()).toBeLessThanOrEqual(0);
    await approve(page).click();
    await expect(confirmBox(page)).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Escape");

    await page.getByRole("button", { name: "Back to queue" }).click();
    await expect(page.getByRole("button", { name: /CASE-2/ })).toBeFocused();
  });
});
