# QuickBite Assistant

A chat-only AI assistant for a food-delivery app. Customers chat to order food, track orders,
ask questions, and report problems with an order. It is built as a production-style but locally
runnable project.

This file is the spec. Every phase follows it.

## Scope of this version

Complaints only. Every new message is still classified and routed, but only complaints go further.
Ordering, order tracking and general questions get a fixed "not available in this version" notice.
This overrides the feature list above and the design document.

- A reply to a pending complaint question stays in that complaint and is not reclassified.
- Asking for a human still creates a support handoff.
- The complaint flow still reads orders (including kiosk matching) to find the order and check what
  was paid. There are no ordering, tracking or FAQ agents, and `create_order` is bound to none.

## How we work

- Work happens in phases, given one at a time. Build only what the current phase asks for.
- The hard rules below apply in every phase. If a request conflicts with one, say so before
  writing code.

## Stack

- Python 3.12, FastAPI (async), LangGraph (supervisor + specialist agents), langchain-openai.
- Models:
  - `gpt-4o-mini`: routing, extraction, small helpers.
  - `gpt-4o`: complaint resolver and evidence reasoning.
- `OPENAI_API_KEY` is read from `.env`.
- The model provider is configurable: `LLM_BASE_URL`, `ROUTER_MODEL` and `AGENT_MODEL` in `.env`.
  Empty means OpenAI with the models above. Until there is an OpenAI key, an OpenAI-compatible
  provider (Groq or xAI) is used, with its key in `OPENAI_API_KEY`. Model names appear only in
  config. Without an OpenAI key, dense embeddings come from Pinecone Inference
  (`llama-text-embed-v2`, 1024 dimensions) instead of `text-embedding-3-small` (1536). The model
  and dimension are config; changing them needs a new dense index and re-embedding.
- All LLM outputs that feed code use structured outputs (Pydantic models, strict JSON schema).
- Postgres 16: app data and LangGraph `AsyncPostgresSaver` checkpoints.
- Redis: sessions, FAQ cache, rate limits.
- Pinecone for RAG: a dense index (`text-embedding-3-small`, 1536 dimensions) and a sparse BM25
  index, merged with RRF, then reranked (`bge-reranker-v2-m3`). Keep a `VectorStore` interface;
  tests use an in-memory fake, so they need no Pinecone account.
- The Pinecone implementation uses LangChain (`langchain-pinecone`) for embeddings, the dense
  vector store and the reranker. The BM25 sparse index and RRF stay our own code.
- `PINECONE_API_KEY` is read from `.env`. Pinecone is the one hosted service besides the models:
  only policy and FAQ text and search queries go to it, never PII.
- Background jobs: an outbox table and a worker process. Keep a `Queue` interface so SQS can
  replace it.
- Frontend: React + Vite + TypeScript chat UI, plus a reviewer console page.
- docker-compose runs postgres, redis, api, worker, web.
- Alembic for migrations. pytest + pytest-asyncio for tests.
- Observability: LangSmith tracing (optional, enabled via env), structured JSON logs with
  `trace_id`.

## Mock backends

They live inside the repo as their own FastAPI routers under `/mock`.

### orders service

`list_recent_orders`, `get_order_details`, `search_order_items`, `match_kiosk_order`,
`create_order`, `get_tracking`

Seed data:

| Order | Channel | When | Status | Items | Notes |
|---|---|---|---|---|---|
| QB-58213 | app | Today 1:05 PM | Delivered | Paneer Wrap, Peri Peri Fries, Coke (300 ml) | |
| QB-58190 | app | Yesterday 8:42 PM | Delivered | Family Feast Meal | |
| QB-58231 | app | 15 minutes ago, ETA in 20 | Out for delivery | Chicken Biryani | For tracking |
| K-7741 | kiosk | | | Classic Veg Burger, Masala Fries | Receipt R-30981, Indiranagar; not linked to any account |

"Today" and "Yesterday" are relative to when the data is seeded.

### Menu (prices in paise)

| Item | Price (paise) |
|---|---|
| Paneer Wrap | 18900 |
| Peri Peri Fries | 9900 |
| Coke (300 ml) | 6000 |
| Chicken Biryani | 32900 |
| Classic Veg Burger | 22900 |
| Masala Fries | 11900 |
| Family Feast Meal | 124900 |

### payments service

- `refund(op_id, amount)`: idempotent on `op_id`.
- `get_refund_status`

### support service

- `create_support_handoff(summary)`

## Hard rules (every phase)

1. **Money** is always integer paise. Never floats.
2. **Identity:** `customer_id` comes from the authenticated session and is injected into tools
   (`InjectedToolArg` / `RunnableConfig`). The model never supplies it. Ownership is enforced by
   the service; a foreign order returns 404, the same as a missing one.
3. **Tool descriptions:** every tool has a description that says when to use it AND when not to
   use it.
4. **Permissions:** each agent gets only its own tools (permission registry: agent -> allowed
   tools).
5. **Idempotency:** write tools (`create_order`, `register_case`, `refund`) need idempotency keys.
6. **Grounding:** the assistant never states a fact (amount, order id, ETA, case id) that did not
   come from a tool result or stored state. An output guard checks this.
7. **Secrets** only from env.
8. **No PII in logs:** redact phone, email, card, address.

## Repo layout

```
backend/
  app/
    api/       HTTP routes
    graph/     LangGraph supervisor and graph wiring
    agents/    specialist agents
    tools/     agent tools and permission registry
    guards/    input/output guards
    rag/       VectorStore interface and retrieval
    worker/    outbox worker and Queue interface
    db/        database access
    mocks/     mock backends, served under /mock
    models/    Pydantic and database models
    main.py    FastAPI app factory
  migrations/  Alembic
  tests/
frontend/      React + Vite + TypeScript (chat UI and reviewer console)
docker-compose.yml
.env.example
Makefile       make up, make test, make seed
README.md
```

## Commands

- `make up`: build and start the whole stack.
- `make test`: run backend tests in the api container.
- `make migrate`: apply database migrations.
- `make seed`: migrate, then load seed data.
- `make down`: stop the stack.

API: http://localhost:8000 (`GET /health`). Web: http://localhost:5173 (`/` chat, `/reviewer`
console).

## Conventions

- Money columns and fields are integer paise and end in `_minor`.
- Tools are built with `app.tools.build_tools(client)`. They call the services over HTTP.
- The application injects `customer_id`, and for writes `op_id`, in
  `config["configurable"]`. Use one `op_id` per intended operation and reuse it on retry.
- Idempotent writes go through `app.db.idempotency.execute_once`.
- Tool failures are returned as `{"error": {"code", "message"}}`.
- Schema changes need an Alembic revision.
- The mock services trust the `X-Customer-Id` header and are for local use only.

## Decisions

- Kiosk orders: `match_kiosk_order` needs the receipt number and the store, returns an order that
  is unlinked or linked to the caller, and does not link it. An unlinked kiosk order cannot be
  read by id. Linked kiosk orders count as the customer's orders.

## Open points

Not settled by the spec. Resolve with the user in the phase that needs them.

- `register_case` belongs to the support service (decided for the complaint intake phase).
- `refund(op_id, amount)` names no order, so the payments service cannot cap a refund. The case
  flow must check the amount against what was paid before calling it.
- Kiosk matching needs rate limiting so receipt numbers cannot be guessed.
- `create_support_handoff` has no idempotency key (the spec does not list it).
- FAQ text is placeholder policy. Its vectors belong in Pinecone, so the unused
  `faq_chunks.embedding` column can be dropped in the retrieval phase.
