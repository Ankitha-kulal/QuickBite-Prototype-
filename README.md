# QuickBite Assistant

A chat-only AI assistant for a food-delivery app: ordering, tracking, questions, and order
problems. It runs locally.

**Status:** phase 3 (investigation). This version handles complaints only. The assistant picks out
the problem items, finds and confirms the order, and registers a case. The worker then checks it
(order facts, photos, policy search, eligibility rules) and hands it to support. **No refunds are
made and there is no reviewer console yet.** The policy clauses and limits are unapproved
placeholders.

The spec and the rules for contributors are in [CLAUDE.md](CLAUDE.md).

## Requirements

- Docker with Compose v2
- `make` (on Windows, use WSL, or install make and run it from Git Bash)

Only for running things outside Docker: Python 3.12, Node 20.19+ or 22.12+.

## Quick start

```sh
cp .env.example .env     # then set the model provider (below) and POSTGRES_PASSWORD
make up
make seed                # in a second terminal: creates the tables and loads sample data
```

| What | Where |
|---|---|
| Chat UI | http://localhost:5173 |
| Reviewer console | http://localhost:5173/reviewer |
| API health | http://localhost:8000/health |
| API docs | http://localhost:8000/docs |

If you change `POSTGRES_PASSWORD` after the first start, the existing database keeps the old one.
`docker compose down -v` resets it and **deletes all local data**.

## Model provider

Any OpenAI-compatible provider works. The key always goes in `OPENAI_API_KEY`. Leave the other
three empty for OpenAI (`gpt-4o-mini` and `gpt-4o`).

| Provider | `LLM_BASE_URL` | `ROUTER_MODEL` | `AGENT_MODEL` |
|---|---|---|---|
| OpenAI | empty | empty | empty |
| Groq (`gsk_...`) | `https://api.groq.com/openai/v1` | `openai/gpt-oss-20b` | `openai/gpt-oss-120b` |
| xAI Grok (`xai-...`) | `https://api.x.ai/v1` | `grok-4.3` | `grok-4.7` |

The Groq settings were tried in December 2026; xAI is untested. Model lists change often, so
check the provider's own docs, including the host, before sending it a key. Structured output is requested
with a strict JSON schema, falls back to JSON mode, and is always validated before use. Customer
messages are sent to the provider with emails, phone and card numbers removed.

After changing these, run `docker compose up -d` again.

## Trying the API

```sh
curl -s -X POST localhost:8000/ai/v1/session -H "Content-Type: application/json" \
  -d '{"customer_id": "CUST-1001"}'
```

Send the token as `Authorization: Bearer <token>`. The shapes are in
[docs/api-contract.md](docs/api-contract.md).

## Investigation

After a case is registered the worker assesses it and adds the result to the chat.

- **Policy search** needs `PINECONE_API_KEY` (the free plan is enough). Run `make ingest` once, and
  again after editing `backend/app/rag/policies.py`. It creates `quickbite-policy-dense` and
  `quickbite-policy-sparse` in `us-east-1` if missing and deletes nothing. Without a key every
  case goes to a person.
- **Policy and limits** are placeholders for you to approve: `backend/app/rag/policies.py` and
  `backend/app/rules/catalog.py`. Once real ones exist, set `POLICY_STATUSES=approved`.
- **Photos** (`POST /ai/v1/uploads`) are stored in the `uploads` volume. To have them read, set
  `VISION_MODEL` (Groq: `qwen/qwen3.8-27b`, a preview model). Empty on a non-OpenAI provider
  means a person looks at them. Photos are sent to the model provider.
- The worker does not reload on code changes: `docker compose restart worker`.

## Commands

| Command | Does |
|---|---|
| `make up` | Build and start postgres, redis, api, worker, web |
| `make test` | Run backend tests in the api container |
| `make migrate` | Apply database migrations |
| `make ingest` | Create the Pinecone indexes and load the policy clauses |
| `make seed` | Migrate, then load or reset the sample data |
| `make down` | Stop the stack |

Without `make`, run the matching `docker compose` command from the [Makefile](Makefile).

After changing dependencies or frontend config files, run `make up` again to rebuild.

## Running the backend without Docker

```sh
cd backend
python3.12 -m venv .venv
. .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -m "not db"            # tests that need no database
pytest                        # everything; needs Postgres 16 with pgvector
```

The backend reads `.env` from the repository root. With Postgres reachable at `DATABASE_URL` and Redis at
`REDIS_URL`:

```sh
alembic upgrade head
python -m app.db.seed
uvicorn app.main:app --reload
# Windows: uvicorn app.main:app --loop asyncio:SelectorEventLoop
```

## Tests

Database tests create and **wipe** a separate database: `TEST_DATABASE_URL` if set, otherwise the
`DATABASE_URL` database name with `_test` appended. The name must end in `_test`.

## Mock services

Served under `/mock` (see http://localhost:8000/docs). They trust the `X-Customer-Id` header, so
they must not be exposed beyond your machine. Sample customers: `CUST-1001` owns the seeded app
orders; `CUST-2002` owns none.

```sh
curl -H "X-Customer-Id: CUST-1001" http://localhost:8000/mock/orders
```

## Migrations

Alembic lives in `backend/migrations`.

```sh
docker compose run --rm api alembic revision --autogenerate -m "describe change"
make migrate
```

## Review and refunds

Cases the rules do not settle wait for a reviewer at `/reviewer` (set `REVIEWER_PASSWORD`).
Refunds go to the mock payments service from the worker only. An amount is reserved per order
before the call, so refunds across cases cannot exceed what was paid. A call with no answer is
marked `unknown` and reconciled by operation id; the customer hears "confirmed" only after that.
The limits in `backend/app/rules/catalog.py` are placeholders nobody has approved.

## Tracing and evaluation

Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` to trace the api and worker: one tree per
chat message and per background job, tagged with the trace, conversation, investigation and case
ids. Phone numbers, emails, cards, member data and secrets are removed first and images are never
sent. Address matching is best effort, and names in free text are not recognised.

`make eval` (or `make eval PART=flows`) scores intent, extraction, tool choice, retrieval and whole
complaint flows on the synthetic set in `backend/evals/golden.json`, using real models and
Pinecone on a throwaway database. Results go to `backend/evals/results/`, and to a LangSmith
experiment when tracing is on. A full run makes well over 50 model calls: a free Groq plan capped
at 100 requests a day per model cannot run it and serve the app on the same day.

