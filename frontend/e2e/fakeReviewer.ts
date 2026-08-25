import { expect, type Page, type Route } from "@playwright/test";

import type { Review, ReviewDetail } from "../src/reviewerApi";
import { PNG, type Failure } from "./fakeApi";

// The reviewer half of the contract (Phase 5), layered over the customer fake.

export const PASSWORD = "review-me";
const TOKEN = "reviewer-token";
const NOW = "2026-01-01T12:00:00+05:30";

const review = (id: string, over: Partial<ReviewDetail> = {}): ReviewDetail => ({
  investigation_id: `inv-${id}`,
  case_id: `CASE-${id}`,
  priority: "normal",
  proposed_amount_minor: 9900,
  risk_reasons: ["repeat_claims"],
  created_at: NOW,
  version: 1,
  order: {
    order_id: "QB-58213",
    channel: "app",
    placed_at: NOW,
    total_minor: 124900,
    items: [
      { name: "Paneer Wrap", quantity: 1, unit_price_minor: 18900 },
      { name: "Peri Peri Fries", quantity: 2, unit_price_minor: 9900 },
    ],
  },
  ownership: "verified",
  issues: [
    {
      item_name: "Peri Peri Fries",
      issue_type: "missing",
      claimed_qty: 1,
      customer_note: "<b>not</b> in the bag",
    },
  ],
  eligibility: [
    {
      item_name: "Peri Peri Fries",
      checks: [
        { name: "within_time_window", passed: true },
        { name: "photo_matches", passed: false },
      ],
      max_refund_minor: 9900,
      clause_id: "R-2.1",
    },
    {
      item_name: "Paneer Wrap",
      checks: [{ name: "within_time_window", passed: true }],
      max_refund_minor: 2057,
      clause_id: "R-2.2",
    },
  ],
  evidence: [
    { attachment_id: "photo-1", kind: "food_photo", observations: ["One box is missing."] },
  ],
  citations: [{ title: "Missing items", clause_id: "R-2.1" }],
  ...over,
});

const summary = (r: ReviewDetail): Review => ({
  investigation_id: r.investigation_id,
  case_id: r.case_id,
  priority: r.priority,
  proposed_amount_minor: r.proposed_amount_minor,
  risk_reasons: r.risk_reasons,
  created_at: r.created_at,
  version: r.version,
});

export async function fakeReviewer(page: Page) {
  const fake = {
    // High priority first, as the server sends them.
    reviews: [review("2", { priority: "high", ownership: "receipt_only" }), review("1")],
    /** Failures for the next requests of each kind. */
    listFailures: [] as Failure[],
    decisionFailures: [] as Failure[],
    decisions: [] as { id: string; body: Record<string, unknown> }[],
    logins: [] as unknown[],
    downloads: [] as string[],
  };

  const fail = (route: Route, { status, message = "Request failed", headers }: Failure) =>
    route.fulfill({ status, headers, json: { error: { code: "error", message } } });

  await page.route("**/ai/v1/session", async (route) => {
    const body = route.request().postDataJSON();
    if (body.role !== "reviewer") return route.fallback();
    fake.logins.push(body);
    if (body.password !== PASSWORD) return fail(route, { status: 401 });
    return route.fulfill({ json: { token: TOKEN, role: "reviewer", expires_at: NOW } });
  });

  await page.route(
    (url) => url.pathname.startsWith("/internal/"),
    async (route) => {
      const request = route.request();
      if (request.headers().authorization !== `Bearer ${TOKEN}`) {
        return fail(route, { status: 401 });
      }
      const [, , , kind, id, action] = new URL(request.url()).pathname.split("/");
      if (kind === "attachments") {
        fake.downloads.push(id);
        return route.fulfill({ contentType: "image/png", body: PNG });
      }
      if (kind !== "reviews") return route.fallback();
      if (!id) {
        const failure = fake.listFailures.shift();
        if (failure) return fail(route, failure);
        return route.fulfill({ json: { reviews: fake.reviews.map(summary) } });
      }
      const found = fake.reviews.find((r) => r.investigation_id === id);
      if (action === "decision" && request.method() === "POST") {
        fake.decisions.push({ id, body: request.postDataJSON() });
        const failure = fake.decisionFailures.shift();
        if (failure) return fail(route, failure);
        fake.reviews = fake.reviews.filter((r) => r !== found);
        return route.fulfill({ status: 202, json: { status: "accepted" } });
      }
      return found ? route.fulfill({ json: found }) : fail(route, { status: 404 });
    },
  );
  return fake;
}

export async function reviewerLogIn(page: Page) {
  await page.getByLabel("Reviewer password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Waiting for review" })).toBeVisible();
}

export async function openCase(page: Page, caseId: string) {
  await page.getByRole("button", { name: new RegExp(caseId) }).click();
  await expect(page.getByRole("heading", { name: `Case ${caseId}` })).toBeVisible();
}
