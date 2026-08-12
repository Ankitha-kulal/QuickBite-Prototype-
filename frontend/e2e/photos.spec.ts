import type { Page } from "@playwright/test";

import {
  attachmentId,
  box,
  expect,
  history,
  logIn,
  PNG,
  send,
  sendButton,
  test,
} from "./fakeApi";

const photo = (name: string, mimeType = "image/png", buffer = PNG) => ({ name, mimeType, buffer });
const addButton = (page: Page) => page.getByRole("button", { name: "Add photo" });
const tray = (page: Page) => page.getByRole("list", { name: "Photos to send" });
const alert = (page: Page) => page.getByRole("alert");

async function attach(page: Page, ...files: ReturnType<typeof photo>[]) {
  const chooser = page.waitForEvent("filechooser");
  await addButton(page).click();
  await (await chooser).setFiles(files);
}

/** True when the thumbnail decoded. */
const shows = (img: HTMLImageElement) => img.complete && img.naturalWidth > 0;

test("previews photos, removes one and sends the rest", async ({ page, api }) => {
  await logIn(page);
  await attach(page, photo("fries.png"), photo("coke.png"));
  await expect(tray(page).getByRole("listitem")).toHaveCount(2);
  await expect.poll(() => tray(page).getByRole("img", { name: "fries.png" }).evaluate(shows)).toBe(
    true,
  );
  expect(api.uploads).toEqual([]);

  await page.getByRole("button", { name: "Remove photo coke.png" }).click();
  await expect(tray(page).getByRole("listitem")).toHaveCount(1);
  await expect(box(page)).toBeFocused();

  await send(page, "these were cold");
  await expect(history(page)).toContainText("Here is your answer.");
  await expect(tray(page)).toHaveCount(0);
  expect(api.uploads).toEqual([{ filename: "fries.png", type: "image/png" }]);
  expect(api.sends).toEqual([
    {
      client_message_id: expect.any(String),
      text: "these were cold",
      attachment_ids: [attachmentId(1)],
    },
  ]);
});

test("sends a photo without text", async ({ page, api }) => {
  await logIn(page);
  await attach(page, photo("receipt.webp", "image/webp"));
  await sendButton(page).click();
  await expect(history(page)).toContainText("Here is your answer.");
  await expect(history(page).getByRole("img", { name: "Photo 1 you sent" })).toBeVisible();
  await expect(history(page).locator("li.customer p")).toHaveCount(0);
  expect(api.sends[0]).toMatchObject({ text: "", attachment_ids: [attachmentId(1)] });
});

test("refuses a wrong type, a large file and a sixth photo before uploading", async ({
  page,
  api,
}) => {
  await logIn(page);
  await attach(page, photo("notes.gif", "image/gif"));
  await expect(alert(page)).toHaveText("notes.gif is not a JPEG, PNG or WebP photo.");

  await attach(page, photo("huge.jpg", "image/jpeg", Buffer.alloc(5 * 1024 * 1024 + 1)));
  await expect(alert(page)).toHaveText("huge.jpg is larger than 5 MB.");
  await expect(tray(page)).toHaveCount(0);
  await expect(sendButton(page)).toBeDisabled();

  await attach(page, ...[1, 2, 3, 4, 5, 6].map((n) => photo(`${n}.png`)));
  await expect(alert(page)).toHaveText("A message can have at most 5 photos.");
  await expect(tray(page).getByRole("listitem")).toHaveCount(5);
  await expect(addButton(page)).toBeDisabled();
  expect(api.uploads).toEqual([]);
});

for (const [status, text] of [
  [413, "big.png is too large"],
  [415, "big.png is not a supported photo type"],
] as const) {
  test(`a ${status} names the photo, which can be removed`, async ({ page, api }) => {
    api.uploadFailures = [{ status }];
    await logIn(page);
    await attach(page, photo("big.png"));
    await send(page, "look");
    await expect(alert(page)).toContainText(text);
    await expect(box(page)).toHaveValue("look");
    expect(api.sends).toEqual([]);

    await page.getByRole("button", { name: "Remove photo big.png" }).click();
    await expect(alert(page)).toBeEmpty();
    await box(page).press("Enter");
    await expect(history(page)).toContainText("Here is your answer.");
    expect(api.sends[0].attachment_ids).toEqual([]);
  });
}

test("a 429 on upload starts the cooldown, and the retry uploads only the rest", async ({
  page,
  api,
}) => {
  api.uploadFailures = [null, { status: 429, headers: { "Retry-After": "2" } }];
  await logIn(page);
  await attach(page, photo("one.png"), photo("two.png"));
  await send(page, "both wrong");
  await expect(alert(page)).toContainText(/You can send again in [12] s/);
  await expect(sendButton(page)).toBeDisabled();

  await expect(sendButton(page)).toBeEnabled({ timeout: 5000 });
  await sendButton(page).click();
  await expect(history(page)).toContainText("Here is your answer.");
  expect(api.uploads.map((u) => u.filename)).toEqual(["one.png", "two.png", "two.png"]);
  expect(api.sends[0].attachment_ids).toEqual([attachmentId(1), attachmentId(2)]);
});

test("retries a failed send with the same ids and no new upload", async ({ page, api }) => {
  api.outcomes = ["offline", { status: 503, message: "The model cannot be reached." }];
  await logIn(page);
  await attach(page, photo("fries.png"));
  await send(page, "cold");
  await expect(alert(page)).toContainText("Not sent.");
  await box(page).press("Enter");
  await expect(alert(page)).toContainText("The model cannot be reached.");

  // The preview is gone after a reload, but the upload is kept.
  await page.reload();
  await expect(tray(page)).toContainText("fries.png");
  await expect(box(page)).toHaveValue("cold");
  await box(page).press("Enter");
  await expect(history(page)).toContainText("Here is your answer.");

  expect(api.uploads).toHaveLength(1);
  expect(api.sends).toHaveLength(3);
  expect(api.sends[2]).toEqual(api.sends[0]);
  expect(api.sends[1]).toEqual(api.sends[0]);
});

test("changing the photos makes a new message", async ({ page, api }) => {
  api.outcomes = ["offline"];
  await logIn(page);
  await attach(page, photo("one.png"));
  await send(page, "cold");
  await expect(alert(page)).toContainText("Not sent.");
  await attach(page, photo("two.png"));
  await box(page).press("Enter");
  await expect(history(page)).toContainText("Here is your answer.");
  expect(api.sends[1].client_message_id).not.toBe(api.sends[0].client_message_id);
  expect(api.uploads.map((u) => u.filename)).toEqual(["one.png", "two.png"]);
});

test("a 401 on upload returns to login", async ({ page, api }) => {
  api.uploadFailures = [{ status: 401 }];
  await logIn(page);
  await attach(page, photo("one.png"));
  await sendButton(page).click();
  await expect(page.getByRole("status")).toHaveText("Your session expired. Log in again.");
});

test("works from the keyboard", async ({ page, api }) => {
  await logIn(page);
  await page.keyboard.press("Shift+Tab");
  await expect(addButton(page)).toBeFocused();
  const chooser = page.waitForEvent("filechooser");
  await page.keyboard.press("Enter");
  await (await chooser).setFiles([photo("one.png")]);

  await expect(box(page)).toBeFocused();
  // Back past the photo button to the thumbnail's remove button.
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab");
  const remove = page.getByRole("button", { name: "Remove photo one.png" });
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(tray(page)).toHaveCount(0);
  await expect(box(page)).toBeFocused();
  expect(api.uploads).toEqual([]);
});

test.describe("narrow viewport", () => {
  test.use({ viewport: { width: 320, height: 568 } });

  test("five photos fit and the controls stay on screen", async ({ page }) => {
    await logIn(page);
    await attach(page, ...[1, 2, 3, 4, 5].map((n) => photo(`${"long-name-".repeat(8)}${n}.png`)));
    await expect(tray(page).getByRole("listitem")).toHaveCount(5);

    for (const control of [box(page), addButton(page), sendButton(page)]) {
      await expect(control).toBeInViewport({ ratio: 1 });
    }
    const over = await page.evaluate(() => [
      document.documentElement.scrollWidth - window.innerWidth,
      document.documentElement.scrollHeight - window.innerHeight,
    ]);
    expect(Math.max(...over)).toBeLessThanOrEqual(0);
    // The conversation keeps some room.
    expect((await history(page).boundingBox())!.height).toBeGreaterThan(100);
  });
});
