import type { Page, Route } from "@playwright/test";

import { attachmentId, box, expect, history, logIn, PNG, send, sendButton, test } from "./fakeApi";

const tray = (page: Page) => page.getByRole("list", { name: "Photos to send" });
const pending = (page: Page) => history(page).locator("li.pending");
const alert = (page: Page) => page.getByRole("alert");
const thumbnail = (page: Page) => pending(page).getByRole("img", { name: "Photo 1 being sent" });

async function attach(page: Page) {
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Add photo" }).click();
  await (await chooser).setFiles({ name: "box.png", mimeType: "image/png", buffer: PNG });
  await expect(tray(page)).toBeVisible();
}

/** Holds matching POSTs until released, then lets the fake API answer. */
async function hold(page: Page, path: string) {
  const held: Route[] = [];
  await page.route(path, async (route) => {
    if (route.request().method() === "POST") held.push(route);
    else await route.fallback();
  });
  return {
    held,
    release: async () => {
      await page.unroute(path);
      await held.shift()!.fallback();
    },
  };
}

test("moves the photo to the pending bubble and reports each step", async ({ page }) => {
  await logIn(page);
  const upload = await hold(page, "**/uploads");
  const reply = await hold(page, "**/messages");
  await attach(page);
  await send(page, "the box was open");

  await expect(tray(page)).toHaveCount(0);
  await expect(box(page)).toHaveValue("");
  await expect(thumbnail(page)).toHaveAttribute("src", /^blob:/);
  await expect(pending(page)).toContainText("the box was open");
  await expect(history(page).getByText("Uploading photo", { exact: true })).toBeVisible();

  await expect.poll(() => upload.held.length).toBe(1);
  await upload.release();
  await expect(history(page).getByText("Reading your photo", { exact: true })).toBeVisible();
  await expect(thumbnail(page)).toBeVisible();

  await expect.poll(() => reply.held.length).toBe(1);
  await reply.release();
  await expect(history(page)).toContainText("Here is your answer.");
  await expect(pending(page)).toHaveCount(0);
  await expect(history(page).getByText("Reading your photo")).toHaveCount(0);
  await expect(tray(page)).toHaveCount(0);
});

test("says it is still working when a reply is slow", async ({ page }) => {
  await page.clock.install();
  await logIn(page);
  const reply = await hold(page, "**/messages");
  await send(page, "cold fries");
  await expect(history(page).getByText("Assistant is typing", { exact: true })).toBeVisible();
  await page.clock.runFor(11_000);
  await expect(history(page)).toContainText("Assistant is typing. Still working, please wait");
  await reply.release();
  await expect(history(page)).toContainText("Here is your answer.");
});

test("puts text and photo back when sending fails", async ({ page, api }) => {
  api.outcomes = ["offline"];
  await logIn(page);
  await attach(page);
  await send(page, "open box");
  await expect(alert(page)).toContainText("Not sent.");
  await expect(box(page)).toHaveValue("open box");
  await expect(tray(page).getByRole("img", { name: "box.png" })).toBeVisible();
  await expect(pending(page)).toHaveCount(0);

  await sendButton(page).click();
  await expect(history(page)).toContainText("Here is your answer.");
  expect(api.uploads).toHaveLength(1);
  expect(api.sends[1]).toEqual(api.sends[0]);
});

test("gives up on a reply that never comes, and retries safely", async ({ page, api }) => {
  await page.clock.install();
  await logIn(page);
  const reply = await hold(page, "**/messages");
  await attach(page);
  await send(page, "open box");
  await expect.poll(() => reply.held.length).toBe(1);
  const first = reply.held[0].request().postDataJSON();

  await page.clock.runFor(46_000);
  await expect(alert(page)).toContainText("No reply yet. The server took too long to answer.");
  await expect(box(page)).toHaveValue("open box");
  await expect(tray(page)).toContainText("box.png");
  await expect(pending(page)).toHaveCount(0);

  // The server is still busy with it at first.
  await page.unroute("**/messages");
  api.outcomes = [{ status: 409 }];
  await sendButton(page).click();
  await expect.poll(() => api.sends.length).toBe(1);
  await expect(history(page).getByText("Reading your photo")).toBeVisible();
  await page.clock.runFor(2_500);
  await expect(history(page)).toContainText("Here is your answer.");

  expect(api.uploads).toHaveLength(1);
  expect(api.sends).toHaveLength(2);
  expect(api.sends[0]).toEqual(first);
  expect(api.sends[1]).toEqual(first);
  expect(first.attachment_ids).toEqual([attachmentId(1)]);
});

test("gives up on an upload that never finishes", async ({ page, api }) => {
  await page.clock.install();
  await logIn(page);
  const upload = await hold(page, "**/uploads");
  await attach(page);
  await send(page, "open box");
  await expect.poll(() => upload.held.length).toBe(1);

  await page.clock.runFor(31_000);
  await expect(alert(page)).toContainText("box.png could not be uploaded.");
  await expect(alert(page)).toContainText("The server took too long to answer.");
  await expect(tray(page)).toContainText("box.png");
  expect(api.sends).toEqual([]);
});
