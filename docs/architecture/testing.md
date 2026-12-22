# Testing

> Status: implemented

- pytest with pytest-django, against PostgreSQL: `make up`, then `make test`, which takes its settings from `.env.example`
- Tests cover the health endpoint (answers without a database query), app registration, the model constraints, event ingest, the URL shape and address checks, the signature, the retry delays, the outgoing request, the claim and the attempt log, the attempt limit, the deliver and sweep tasks, the beat schedule, publishing with a broken broker, the proxy settings, demo mode with the flag off and on, and the API, including input PostgreSQL cannot store
- The demo receiver is tested against the real sender, whose request is handed to the Django test client
- The verification function shown in the README is compared with the demo receiver's source, so the two cannot drift apart
- What settings decide at import is checked in a fresh interpreter, through the `run_django` fixture
- Outgoing HTTP is faked at the httpx transport, except where the network itself is tested: that uses a local server
- No test needs DNS: the `lookups` fixture in `tests/conftest.py` gives every host a public address, and the address tests supply their own answers
- No test needs Redis: the `published` fixture in `tests/conftest.py` keeps task messages in a list
- The race of two requests with one idempotency key runs on two real database connections that meet just before the insert
- The claim races run on two real connections too: one stops inside its transaction, with the row locked, while the other tries the same row, another delivery of the same endpoint, or a late result
- `make check` runs ruff, `mypy --strict`, the uv lock check and OpenAPI schema validation that fails on warnings
- CI runs the dependency audit (`make audit`), `make check`, a check that no migration is missing, `make test` against a PostgreSQL service, a check of the Compose file with the `app` profile and a Docker image build
- PostgreSQL stays the only test database: the design depends on `SKIP LOCKED`, array fields and a partial index
