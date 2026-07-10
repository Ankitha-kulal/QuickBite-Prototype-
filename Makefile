.PHONY: up down test migrate seed ingest eval

up: .env
	docker compose up --build

down:
	docker compose down

test: .env
	docker compose run --rm --build api pytest

migrate: .env
	docker compose run --rm --build api alembic upgrade head

# Applies migrations first, so it works on an empty database.
seed: .env
	docker compose run --rm --build api sh -c "alembic upgrade head && python -m app.db.seed"

# Creates the Pinecone indexes if missing and loads the policy clauses.
ingest: .env
	docker compose run --rm --build api python -m app.rag.ingest

# Real models and Pinecone, synthetic data. PART=flows runs one part.
eval: .env
	docker compose run --rm --build api sh -c "pip install -q --user -e '.[eval]' && python -m evals $(if $(PART),--part $(PART))"

# Created from the example only when missing; an existing .env is never overwritten.
.env:
	cp .env.example .env
