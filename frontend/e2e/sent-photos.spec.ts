import type { Page } from "@playwright/test";

import { attachmentId, expect, history, logIn, PNG, send, test } from "./fakeApi";

const thumbnails = (page: Page) => history(page).getByRole("img", { name: /^Photo \d you sent$/ });

async function sendPhotos(page: Page, count: number, text: string) {
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Add photo" }).click();
  await (await chooser).setFiles(
    Array.from({ length: count }, (_, i) => ({
      name: `${i + 1}.png`,
      mimeType: "image/png",
      buffer: PNG,
    })),
  );
  await send(page, text);
}

/** Records blob URLs that are created and revoked. */
async function trackBlobUrls(page: Page) {
  await page.addInitScript(() => {
    const live = new Set<string>();
    const create = URL.createObjectURL.bind(URL);
    const revoke = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = (blob) => {
      const url = create(blob);
      live.add(url);
      return url;
    };
    URL.revokeObjectURL = (url) => {
      live.delete(url);
      revoke(url);
    };
    Object.assign(window, { liveBlobUrls: live });
  });
  return () =>
    page.evaluate(() => (window as unknown as { liveBlobUrls: Set<string> }).liveBlobUrls.size);
}

test("shows sent photos in the customer's bubble, also after a reload", async ({ page, api }) => {
  await logIn(page);
  await sendPhotos(page, 2, "both boxes");

  const bubble = history(page).locator("li.customer .bubble");
  await expect(thumbnails(page)).toHaveCount(2);
  await expect(bubble.locator("img:visible")).toHaveCount(2);
  await expect(bubble).toContainText("both boxes");
  for (const img of await thumbnails(page).all()) {
    await expect(img).toHaveAttribute("src", /^blob:/);
    await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBe(1);
  }

  await page.reload();
  await expect(thumbnails(page)).toHaveCount(2);
  expect(new Set(api.downloads)).toEqual(new Set([attachmentId(1), attachmentId(2)]));
});

test("enlarges a photo from the keyboard and returns focus", async ({ page }) => {
  await logIn(page);
  await sendPhotos(page, 1, "cold");
  const open = page.getByRole("button", { name: "Enlarge photo 1" });
  const viewer = page.getByRole("dialog", { name: "Photo 1" });

  await open.focus();
  await page.keyboard.press("Enter");
  await expect(viewer).toBeVisible();
  await expect(viewer.getByRole("button", { name: "Close photo" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(viewer).toBeHidden();
  await expect(open).toBeFocused();

  await page.keyboard.press("Space");
  await page.keyboard.press("Enter");
  await expect(viewer).toBeHidden();
  await expect(open).toBeFocused();

  await open.click();
  await page.mouse.click(2, 2);
  await expect(viewer).toBeHidden();
});

test("falls back when a photo cannot be loaded", async ({ page, api }) => {
  await logIn(page);
  await sendPhotos(page, 1, "cold");
  await expect(thumbnails(page)).toHaveCount(1);

  // StrictMode asks twice in development.
  api.attachmentFailures = [{ status: 404 }, { status: 404 }];
  await page.reload();
  await expect(history(page)).toContainText("Photo 1 could not be loaded");
  await expect(thumbnails(page)).toHaveCount(0);
  // The conversation is still there.
  await expect(history(page)).toContainText("Here is your answer.");
});

test("a 401 on a photo returns to login", async ({ page, api }) => {
  await logIn(page);
  await sendPhotos(page, 1, "cold");
  await expect(thumbnails(page)).toHaveCount(1);
  api.attachmentFailures = [{ status: 401 }, { status: 401 }];
  await page.reload();
  await expect(page.getByRole("status")).toHaveText("Your session expired. Log in again.");
});

test("revokes blob URLs", async ({ page }) => {
  const live = await trackBlobUrls(page);
  await logIn(page);
  await sendPhotos(page, 2, "cold");
  await expect(thumbnails(page)).toHaveCount(2);
  // Only the two thumbnails are left; the composer previews are gone.
  await expect.poll(live).toBe(2);
  await page.getByRole("button", { name: "Log out" }).click();
  await expect.poll(live).toBe(0);
});

test.describe("narrow viewport", () => {
  test.use({ viewport: { width: 320, height: 568 } });

  test("five thumbnails and the enlarged photo fit", async ({ page }) => {
    await logIn(page);
    await sendPhotos(page, 5, "all of it");
    // Five uploads take a while.
  await expect(thumbnails(page)).toHaveCount(5, { timeout: 15_000 });
    const sideways = await history(page).evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(sideways).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: "Enlarge photo 5" }).click();
    await expect(page.getByRole("dialog")).toBeInViewport({ ratio: 1 });
  });
});
