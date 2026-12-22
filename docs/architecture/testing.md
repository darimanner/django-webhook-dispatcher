# Testing

> Status: partially implemented

## Today

- pytest with pytest-django, against PostgreSQL: `make up`, then `make test`, which takes its settings from `.env.example`
- Tests cover the health endpoint (answers without a database query), app registration, the model constraints, event ingest, the URL shape check and the API, including input PostgreSQL cannot store
- The race of two requests with one idempotency key runs on two real database connections that meet just before the insert
- `make check` runs ruff, `mypy --strict` and the uv lock check
- CI runs the dependency audit (`make audit`), `make check`, a check that no migration is missing, `make test` against a PostgreSQL service and a Docker image build

## Planned

- PostgreSQL stays the only test database: the design depends on `SKIP LOCKED`, array fields and a partial index
- Outgoing HTTP is faked at the httpx transport
- Concurrency of the claim is tested with two real database connections
