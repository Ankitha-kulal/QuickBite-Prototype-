import { box, expect, history, logIn, send, test } from "./fakeApi";
import { fakeReviewer, openCase, reviewerLogIn } from "./fakeReviewer";

// Run with: SCREENSHOTS=1 npx playwright test screenshots

const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M/wHwAF/gL+3MxZ5wAAAABJRU5ErkJggg==",
  "base64",
);

const SIZES = {
  desktop: { width: 1280, height: 800 },
  mobile: { width: 390, height: 844 },
};

for (const [size, viewport] of Object.entries(SIZES)) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`${size} ${colorScheme}`, async ({ page, api }) => {
      await page.setViewportSize(viewport);
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      const shot = (name: string) =>
        page.screenshot({ path: `screenshots/${size}-${colorScheme}-${name}.png` });

      await page.goto("/");
      await shot("1-login");
      await logIn(page);
      await shot("2-empty");

      await page.getByRole("button", { name: "Add photo" }).waitFor();
      const first = page.waitForEvent("filechooser");
      await page.getByRole("button", { name: "Add photo" }).click();
      await (await first).setFiles({ name: "box.png", mimeType: "image/png", buffer: PNG });
      await send(page, "the box arrived open");
      await expect(history(page).getByRole("img", { name: "Photo 1 you sent" })).toBeVisible();
      await shot("7-sent-photo");
      await page.getByRole("button", { name: "Enlarge photo 1" }).click();
      await shot("8-enlarged-photo");
      await page.keyboard.press("Escape");

      const message = "Order tracking is not available in this version.";
      api.outcomes = [
        { reply: message, notice: { code: "feature_unavailable", message } },
        {
          reply: "Sorry about that. Which item was cold?\nA photo helps if you have one.",
          status: "awaiting_customer",
          case: { case_id: "CASE-1042" },
          citations: [{ title: "Food quality", clause_id: "R-3.1" }],
        },
        { reply: "Thank you. I am checking this now.", status: "investigating" },
      ];
      await send(page, "where is my order?");
      await expect(history(page)).toContainText(message);
      await send(page, "my food was cold");
      await expect(history(page)).toContainText("Which item was cold?");
      await send(page, "the peri peri fries");
      await expect(history(page)).toContainText("Investigating your complaint");
      await shot("3-conversation");

      const chooser = page.waitForEvent("filechooser");
      await page.getByRole("button", { name: "Add photo" }).click();
      await (await chooser).setFiles(
        ["fries.png", "receipt-photo.png"].map((name) => ({
          name,
          mimeType: "image/png",
          buffer: PNG,
        })),
      );
      api.outcomes = [{ status: 429, headers: { "Retry-After": "30" } }];
      await box(page).fill("Here are two photos.\nThe box was open.");
      await shot("4-composer");
      await box(page).press("Enter");
      await expect(page.getByRole("alert")).toContainText("You can send again");
      await shot("5-error");

      await fakeReviewer(page);
      await page.goto("/reviewer");
      await shot("6-reviewer-login");
      await reviewerLogIn(page);
      await shot("9-reviewer-queue");
      await openCase(page, "CASE-2");
      await page.screenshot({
        path: `screenshots/${size}-${colorScheme}-10-reviewer-case.png`,
        fullPage: true,
      });
    });
  }
}
