// Shapes from docs/api-contract.md (Phase 5: reviewer).

import { request, type Citation, type SessionResponse } from "./api";

export interface Review {
  investigation_id: string;
  case_id: string;
  priority: "normal" | "high";
  proposed_amount_minor: number | null;
  risk_reasons: string[];
  created_at: string;
  version: number;
}

export interface ReviewDetail extends Review {
  order: {
    order_id: string;
    channel: string;
    placed_at: string;
    total_minor: number;
    items: { name: string; quantity: number; unit_price_minor: number }[];
  };
  ownership: "verified" | "receipt_only";
  issues: {
    item_name: string;
    issue_type: string;
    claimed_qty: number;
    customer_note: string | null;
  }[];
  eligibility: {
    item_name: string;
    checks: { name: string; passed: boolean }[];
    max_refund_minor: number;
    clause_id: string;
  }[];
  evidence: { attachment_id: string; kind: string; observations: string[] }[];
  citations: Citation[];
}

export type Decision = {
  note: string;
  expected_version: number;
} & (
  | { decision: "approve"; amount_minor: number }
  | { decision: "reject" | "request_evidence" }
);

export function createReviewerSession(password: string) {
  return request<SessionResponse>("/ai/v1/session", null, { role: "reviewer", password }, "POST");
}

const reviewPath = (id: string) => `/internal/ai/reviews/${encodeURIComponent(id)}`;

export async function listReviews(token: string) {
  return (await request<{ reviews: Review[] }>("/internal/ai/reviews", token)).reviews;
}

export function getReview(token: string, id: string) {
  return request<ReviewDetail>(reviewPath(id), token);
}

export function decide(token: string, id: string, decision: Decision) {
  return request<{ status: string }>(`${reviewPath(id)}/decision`, token, decision, "POST");
}
