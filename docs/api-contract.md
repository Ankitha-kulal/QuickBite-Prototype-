# API contract

The shapes shared by the backend and the frontend. Change this file first, then the code.
[CLAUDE.md](../CLAUDE.md) wins over this file, and this file wins over the
[design document](QuickBite-design.pdf).

## Basics

- JSON over HTTP. The web app calls relative paths (`/ai/...`, `/internal/...`); the Vite dev
  server proxies them to the API, so no CORS setup is needed.
- Login returns a token, sent as `Authorization: Bearer <token>`. Sessions live in Redis. The
  client never sends a `customer_id` after login.
- Money is integer paise in fields ending in `_minor`. Times are ISO 8601 with an offset.
- Unknown request fields are rejected. Unknown response fields are ignored by the client.
- Every response has an `X-Trace-Id` header.

## Errors

The same shape as the existing services and tools:

```json
{"error": {"code": "not_found", "message": "Conversation not found"}}
```

| Status | When |
|---|---|
| 401 | Missing or expired token |
| 403 | Wrong role |
| 404 | Missing, or owned by someone else |
| 409 | Stale version, already decided, or the same message is still being processed |
| 413, 415 | Upload too large, or a type that is not allowed |
| 422 | Invalid body |
| 429 | Rate limited; has `Retry-After` |
| 503 | `model_unavailable`: the model provider cannot be reached |

## Phase 1: session and chat

### `POST /ai/v1/session`

Local demo login, not real authentication.

Request: `{"customer_id": "CUST-1001"}` for a customer, or
`{"role": "reviewer", "password": "..."}` for a reviewer (password from `REVIEWER_PASSWORD`).

Response: `{"token": "...", "role": "customer", "expires_at": "..."}`

### `POST /ai/v1/conversations`

No body. Response `201`: `{"conversation_id": "uuid"}`

### `POST /ai/v1/conversations/{conversation_id}/messages`

```json
{"client_message_id": "uuid", "text": "where is my order?", "attachment_ids": []}
```

`text` is 1 to 2000 characters, and may be empty only when there is an attachment. Sending the
same `client_message_id` again returns the first response.

```json
{
  "message_id": "42",
  "reply": "Your order QB-58231 is out for delivery.",
  "status": "answered",
  "case": null,
  "pending_question": null,
  "citations": [],
  "notice": null,
  "trace_id": "..."
}
```

`notice` is `null`, or `{"code": "feature_unavailable", "message": "..."}` when the request is
outside this version (ordering, tracking, general questions). `reply` then holds the same text.
History messages carry `notice` too (`null` on customer messages). The client shows `message` as a
plain banner in place of the reply bubble, with no buttons.

A notice reply does not change the complaint's state: its `status` and `case` are those of the
complaint in progress (`answered` and `null` if there is none), so polling continues.
`message_id` is the ID of the assistant's reply, not of the customer's message.

| Field | Values |
|---|---|
| `status` | `answered`, `awaiting_customer`, `investigating`, `awaiting_review`, `processing_refund`, `resolved`, `handed_off` |
| `case` | `null`, or `{"case_id": "..."}` |
| `pending_question` | `null`, or the question text (also included in `reply`) |
| `citations` | `[{"title": "...", "clause_id": "..."}]`, empty until the policy lookup phase |

`reply` is plain text. The client never renders it as HTML and shows no choice buttons.

### `GET /ai/v1/conversations/{conversation_id}/messages?after={message_id}`

Response: `{"messages": [...]}`, oldest first. Each message is
`{"message_id", "role": "customer" | "assistant", "text", "status", "case", "citations", "notice", "created_at"}`.
`status`, `case`, `citations` and `notice` are `null`, `null`, `[]` and `null` on customer messages.

The client polls this every 3 seconds while the latest status is `investigating`,
`awaiting_review` or `processing_refund`, to receive results that arrive later.

## Phase 3: uploads and investigation

A message with a photo and no text starts a complaint, or attaches to the current case. The
investigation result arrives as a further assistant message with status `handed_off`. Errors use
`too_large` (413) and `unsupported_type` (415). At most 5 attachments per message.

History messages carry `attachment_ids` (`[]` when there are none).
`GET /ai/v1/attachments/{attachment_id}` returns the image bytes to the customer who uploaded it
(404 for anyone else). The client fetches it with the token and shows it from a blob URL.

A receipt photo is read before the order is chosen. It is compared with the order records, and the
reply says whether it matched.

### `POST /ai/v1/uploads`

`multipart/form-data` with one `file`: JPEG, PNG or WebP, at most 5 MB.

Response `201`: `{"attachment_id": "uuid"}`. Send it in `attachment_ids` of a message.

## Phase 5: reviewer

All need the reviewer role.

### `GET /internal/ai/reviews`

`{"reviews": [{"investigation_id", "case_id", "priority": "normal" | "high", "proposed_amount_minor", "risk_reasons": [], "created_at", "version"}]}`,
high priority first, then oldest.

### `GET /internal/ai/reviews/{investigation_id}`

The list fields plus:

```json
{
  "order": {"order_id": "...", "channel": "app", "placed_at": "...", "total_minor": 0, "items": []},
  "ownership": "verified",
  "issues": [{"item_name": "...", "issue_type": "missing", "claimed_qty": 1, "customer_note": null}],
  "eligibility": [{"item_name": "...", "checks": [{"name": "...", "passed": true}], "max_refund_minor": 0, "clause_id": "..."}],
  "evidence": [{"attachment_id": "...", "kind": "receipt", "observations": []}],
  "citations": []
}
```

`order.items` uses `{"name", "quantity", "unit_price_minor"}`. `ownership` is `verified` or
`receipt_only`.

### `GET /internal/ai/attachments/{attachment_id}`

The image bytes. The client fetches it with the token and shows it from a blob URL.

### `POST /internal/ai/reviews/{investigation_id}/decision`

```json
{"decision": "approve", "amount_minor": 9900, "note": "", "expected_version": 1}
```

`decision` is `approve`, `reject` or `request_evidence`. `amount_minor` is required for `approve`,
and must be above 0 and no more than the sum of `max_refund_minor`; omit it otherwise.

Response `202`: `{"status": "accepted"}`
