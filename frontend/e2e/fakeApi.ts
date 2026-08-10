import { expect, test as base, type Page, type Route } from "@playwright/test";

import type { Message, SendResponse, Status } from "../src/api";

// A stand-in for docs/api-contract.md (Basics, Errors, Phase 1, uploads and attachments), served by route interception.

const TOKEN = "test-token";
const CONVERSATION = "11111111-1111-4111-8111-111111111111";
const MESSAGES = `/ai/v1/conversations/${CONVERSATION}/messages`;
const NOW = "2026-01-01T12:00:00+05:30";

export interface Reply {
  reply: string;
  status?: Status;
  case?: SendResponse["case"];
  citations?: SendResponse["citations"];
  notice?: SendResponse["notice"];
}

export interface Failure {
  status: number;
  message?: string;
  headers?: Record<string, string>;
}

/** `lost`: the server processes the message but the response never arrives. */
export type SendOutcome = Reply | Failure | "offline" | "lost";

export interface SentBody {
  client_message_id: string;
  text: string;
  attachment_ids: string[];
}

export const attachmentId = (n: number) =>
  `22222222-2222-4222-8222-${String(n).padStart(12, "0")}`;

export const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhWpXCQAAAABJRU5ErkJggg==",
  "base64",
);

export class FakeApi {
  history: Message[] = [];
  /** Outcomes for the next sends, in order. A default reply once empty. */
  outcomes: SendOutcome[] = [];
  /** Failures for the next logins and history reads. */
  loginFailures: Failure[] = [];
  listFailures: Failure[] = [];
  /** Failures for the next uploads; `null` lets that one through. */
  uploadFailures: (Failure | null)[] = [];
  /** The `file` part of each upload attempt. */
  uploads: { filename: string; type: string }[] = [];

  logins: unknown[] = [];
  sends: SentBody[] = [];
  /** The `after` of each history read. */
  reads: (string | null)[] = [];
  unexpected: string[] = [];

  private responses = new Map<string, SendResponse>();
  /** Failures for the next attachment downloads. */
  attachmentFailures: Failure[] = [];
  /** The id of each attachment download. */
  downloads: string[] = [];

  private nextId = 1;
  private nextAttachment = 1;

  async install(page: Page) {
    await page.route(
      (url) => url.pathname.startsWith("/ai/") || url.pathname.startsWith("/internal/"),
      (route) => this.handle(route),
    );
  }

  /** A result that arrives later, seen by polling. */
  push(reply: Reply) {
    this.history.push(this.assistant(reply));
  }

  private assistant(reply: Reply): Message {
    return {
      message_id: String(this.nextId++),
      role: "assistant",
      text: reply.notice?.message ?? reply.reply,
      status: reply.status ?? "answered",
      case: reply.case ?? null,
      citations: reply.citations ?? [],
      notice: reply.notice ?? null,
      attachment_ids: [],
      created_at: NOW,
    };
  }

  private process(body: SentBody, reply: Reply): SendResponse {
    const first = this.responses.get(body.client_message_id);
    if (first) return first;
    this.history.push({
      message_id: String(this.nextId++),
      role: "customer",
      text: body.text,
      status: null,
      case: null,
      citations: [],
      notice: null,
      attachment_ids: body.attachment_ids,
      created_at: NOW,
    });
    const message = this.assistant(reply);
    this.history.push(message);
    const response: SendResponse = {
      message_id: message.message_id,
      reply: message.text,
      status: message.status!,
      case: message.case,
      pending_question: null,
      citations: message.citations,
      notice: message.notice,
      trace_id: "trace-1",
    };
    this.responses.set(body.client_message_id, response);
    return response;
  }

  private fail(route: Route, { status, message = "Request failed", headers }: Failure) {
    return route.fulfill({ status, headers, json: { error: { code: "error", message } } });
  }

  private async handle(route: Route) {
    const request = route.request();
    const url = new URL(request.url());
    const call = `${request.method()} ${url.pathname}`;

    if (call === "POST /ai/v1/session") {
      this.logins.push(request.postDataJSON());
      const failure = this.loginFailures.shift();
      if (failure) return this.fail(route, failure);
      return route.fulfill({ json: { token: TOKEN, role: "customer", expires_at: NOW } });
    }

    if (request.headers().authorization !== `Bearer ${TOKEN}`) {
      this.unexpected.push(`${call} without the token`);
      return this.fail(route, { status: 401 });
    }

    if (call === "POST /ai/v1/conversations") {
      if (request.postData()) this.unexpected.push(`${call} with a body`);
      return route.fulfill({ status: 201, json: { conversation_id: CONVERSATION } });
    }

    if (call === "POST /ai/v1/uploads") {
      const body = request.postDataBuffer()?.toString("latin1") ?? "";
      const parts = [...body.matchAll(/name="([^"]*)"(?:; filename="([^"]*)")?\r\n(?:Content-Type: ([^\r]*))?/g)];
      if (parts.length !== 1 || parts[0][1] !== "file") {
        this.unexpected.push(`${call} without exactly one file part`);
      }
      this.uploads.push({ filename: parts[0]?.[2] ?? "", type: parts[0]?.[3] ?? "" });
      const failure = this.uploadFailures.shift();
      if (failure) return this.fail(route, failure);
      return route.fulfill({
        status: 201,
        json: { attachment_id: attachmentId(this.nextAttachment++) },
      });
    }

    if (request.method() === "GET" && url.pathname.startsWith("/ai/v1/attachments/")) {
      this.downloads.push(url.pathname.split("/").at(-1)!);
      const failure = this.attachmentFailures.shift();
      if (failure) return this.fail(route, failure);
      return route.fulfill({ contentType: "image/png", body: PNG });
    }

    if (call === `GET ${MESSAGES}`) {
      const after = url.searchParams.get("after");
      this.reads.push(after);
      const failure = this.listFailures.shift();
      if (failure) return this.fail(route, failure);
      const start = after ? this.history.findIndex((m) => m.message_id === after) + 1 : 0;
      return route.fulfill({ json: { messages: this.history.slice(start) } });
    }

    if (call === `POST ${MESSAGES}`) {
      const body = request.postDataJSON() as SentBody;
      this.sends.push(body);
      const outcome = this.outcomes.shift() ?? { reply: "Here is your answer." };
      if (outcome === "offline") return route.abort("connectionrefused");
      if (outcome === "lost") {
        this.process(body, { reply: "Processed the first time." });
        return route.abort("connectionreset");
      }
      if ("reply" in outcome) return route.fulfill({ json: this.process(body, outcome) });
      return this.fail(route, outcome);
    }

    this.unexpected.push(call);
    return this.fail(route, { status: 404 });
  }
}

export const test = base.extend<{ api: FakeApi }>({
  api: [
    async ({ page }, use) => {
      const api = new FakeApi();
      await api.install(page);
      const pageErrors: string[] = [];
      page.on("pageerror", (error) => pageErrors.push(error.message));
      await use(api);
      expect(api.unexpected, "calls outside the contract").toEqual([]);
      expect(pageErrors, "uncaught page errors").toEqual([]);
    },
    { auto: true },
  ],
});

export const box = (page: Page) => page.getByRole("textbox", { name: "Message" });
export const sendButton = (page: Page) => page.getByRole("button", { name: "Send" });
export const history = (page: Page) => page.getByRole("log", { name: "Conversation" });

export async function logIn(page: Page, customerId = "CUST-1001") {
  await page.goto("/");
  await page.getByRole("button", { name: `Continue as ${customerId}` }).click();
  await expect(history(page)).toContainText("Type a message to start.");
}

export async function send(page: Page, text: string) {
  await box(page).fill(text);
  await box(page).press("Enter");
}

export { expect };
