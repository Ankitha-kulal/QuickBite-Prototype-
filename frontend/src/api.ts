// Shapes from docs/api-contract.md (Basics, Errors, Phase 1, uploads and attachments).

export type Status =
  | "answered"
  | "awaiting_customer"
  | "investigating"
  | "awaiting_review"
  | "processing_refund"
  | "resolved"
  | "handed_off";

export interface Case {
  case_id: string;
}

export interface Citation {
  title: string;
  clause_id: string;
}

/** Set when the request is outside this version. */
export interface Notice {
  code: "feature_unavailable";
  message: string;
}

export interface Message {
  message_id: string;
  role: "customer" | "assistant";
  text: string;
  status: Status | null;
  case: Case | null;
  citations: Citation[];
  notice: Notice | null;
  attachment_ids: string[];
  created_at: string;
}

export interface SendResponse {
  message_id: string;
  reply: string;
  status: Status;
  case: Case | null;
  pending_question: string | null;
  citations: Citation[];
  notice: Notice | null;
  trace_id: string;
}

export interface SessionResponse {
  token: string;
  role: string;
  expires_at: string;
}

export class ApiError extends Error {
  constructor(
    /** 0 when no response arrived. */
    readonly status: number,
    message: string,
    /** Seconds, from Retry-After on a 429. */
    readonly retryAfter: number | null = null,
  ) {
    super(message);
  }
}

/** How long to wait before giving up, so nothing hangs for ever. */
const TIMEOUT_MS = 15_000;
const UPLOAD_TIMEOUT_MS = 30_000;
const REPLY_TIMEOUT_MS = 45_000;
const DEFAULT_RETRY_AFTER = 5;

/** `status` 0: the request was abandoned, though the server may still be working on it. */
export const TIMED_OUT = "The server took too long to answer.";

/** Aborts after `ms`, including while the body is being read. Call `done` afterwards. */
function deadline(ms: number) {
  const controller = new AbortController();
  // A plain timer, unlike AbortSignal.timeout, can be driven by a test clock.
  const timer = setTimeout(() => controller.abort(), ms);
  return { signal: controller.signal, done: () => clearTimeout(timer) };
}

const networkError = (signal: AbortSignal) =>
  new ApiError(0, signal.aborted ? TIMED_OUT : "Could not reach the server.");

function parseRetryAfter(value: string | null): number {
  if (!value) return DEFAULT_RETRY_AFTER;
  if (/^\d+$/.test(value)) return Number(value);
  const date = Date.parse(value);
  if (Number.isNaN(date)) return DEFAULT_RETRY_AFTER;
  return Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

export async function request<T>(
  path: string,
  token: string | null,
  body?: unknown,
  method = "GET",
  timeout = TIMEOUT_MS,
) {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  // The browser sets the multipart boundary itself.
  const form = body instanceof FormData;
  if (body !== undefined && !form) headers["Content-Type"] = "application/json";

  const { signal, done } = deadline(timeout);
  let response: Response;
  let data: unknown;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: form ? body : body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    data = await response.json().catch(() => null);
    if (signal.aborted) throw networkError(signal);
  } catch {
    throw networkError(signal);
  } finally {
    done();
  }

  if (!response.ok) {
    const message = (data as { error?: { message?: unknown } } | null)?.error?.message;
    throw new ApiError(
      response.status,
      typeof message === "string" ? message : `Request failed (${response.status}).`,
      response.status === 429 ? parseRetryAfter(response.headers.get("Retry-After")) : null,
    );
  }
  if (data === null) throw new ApiError(response.status, "The server sent an unreadable reply.");
  return data as T;
}

export function createSession(customerId: string) {
  return request<SessionResponse>("/ai/v1/session", null, { customer_id: customerId }, "POST");
}

export function createConversation(token: string) {
  return request<{ conversation_id: string }>("/ai/v1/conversations", token, undefined, "POST");
}

function messagesPath(conversationId: string) {
  return `/ai/v1/conversations/${encodeURIComponent(conversationId)}/messages`;
}

export function sendMessage(
  token: string,
  conversationId: string,
  clientMessageId: string,
  text: string,
  attachmentIds: string[],
) {
  return request<SendResponse>(
    messagesPath(conversationId),
    token,
    { client_message_id: clientMessageId, text, attachment_ids: attachmentIds },
    "POST",
    REPLY_TIMEOUT_MS,
  );
}

export function uploadPhoto(token: string, file: File) {
  const form = new FormData();
  form.append("file", file);
  return request<{ attachment_id: string }>(
    "/ai/v1/uploads",
    token,
    form,
    "POST",
    UPLOAD_TIMEOUT_MS,
  );
}

export async function fetchAttachment(
  token: string,
  attachmentId: string,
  base: "/ai/v1" | "/internal/ai" = "/ai/v1",
): Promise<Blob> {
  const { signal, done } = deadline(UPLOAD_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(`${base}/attachments/${encodeURIComponent(attachmentId)}`, {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (response.ok) return await response.blob();
  } catch {
    throw networkError(signal);
  } finally {
    done();
  }
  throw new ApiError(
    response.status,
    `Request failed (${response.status}).`,
    response.status === 429 ? parseRetryAfter(response.headers.get("Retry-After")) : null,
  );
}

export async function listMessages(token: string, conversationId: string, after: string | null) {
  const query = after === null ? "" : `?after=${encodeURIComponent(after)}`;
  const data = await request<{ messages: Message[] }>(messagesPath(conversationId) + query, token);
  return data.messages;
}
