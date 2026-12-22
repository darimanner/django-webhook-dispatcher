# AGENTS.md

Outgoing webhook delivery service on Django, Django REST Framework, Celery and PostgreSQL. It is a public reference implementation: code and docs must agree, and the hard parts (transactions, concurrency, retries) must be done properly. It covers event ingest, a REST API, delivery with retries and crash recovery, redelivery, an admin, SSRF protection and an opt-in demo mode.

## Commands

```bash
make install     # uv sync + pre-commit hooks
make up          # PostgreSQL and Redis in Docker
make down        # stop them and the app profile, keeping the data
make demo        # the whole service in Docker with demo data
make migrations  # generate migrations from model changes
make migrate     # apply migrations
make run         # dev server on http://127.0.0.1:8000
make worker      # Celery worker
make beat        # Celery beat, run exactly one
make test        # pytest against PostgreSQL (make up first)
make check       # pre-commit: file checks, ruff, uv lock check, mypy --strict, OpenAPI schema
make audit       # pip-audit over the locked runtime dependencies
```

`make run`, `make migrate`, `make worker` and `make beat` read settings from a local env file, created from `.env.example` (see the README).

`make check` runs pre-commit on tracked files only, so `git add` new files before running it.

Change dependencies only with `uv add` / `uv remove`; never edit `uv.lock` by hand.

## Layout

- `src/config/`: settings, URLs, Celery app, changes to the admin of other packages
- `src/webhooks/`: the webhook domain app
- `src/demo/`: demo receiver and seed command, installed only with `DEMO_ENABLED`
- `tests/`: pytest suite

How it is built: [docs/architecture.md](docs/architecture.md).

## Conventions

- Dependencies point one way: api, admin, tasks -> services -> models. The signing, retry and targets modules import no Django models. Nothing in `webhooks` imports `demo`.
- One reason to change per module. The sender's HTTP transport is passed in; the other network calls (DNS lookup, task publishing) are module-level and tests patch them. No interface with a single implementation.
- Services raise typed domain exceptions; only the API layer turns them into HTTP responses.
- Transactions are explicit and short, with no network call inside one. List endpoints have no N+1 queries.
- Comments only for the non-obvious why. English everywhere.
- Architecture changes get an ADR in [docs/adr/](docs/adr/README.md). Docs under `docs/architecture/` carry a status line and must match the code. The full principles are in [structure.md](docs/architecture/structure.md).

## Agent config

`.agents/` is the shared config for coding agents, applied with [agents-setup](https://github.com/darimanner/agents-setup). Edit the sources there and run `npx agents-setup sync`; never edit or commit the generated files.

## Workflow

Branch from `main`, small commits with a plain imperative subject, `make check` and `make test` green, pull request into `main`.
