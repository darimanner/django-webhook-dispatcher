# django-webhook-dispatcher

Outgoing webhook delivery service: accepts events, fans them out to subscribed endpoints and delivers them with retries via Celery.

> Work in progress: events are signed, sent to every subscribed endpoint, retried on failure and logged, and nothing is lost when Redis or a worker dies. Endpoints outside the public internet are refused unless their host is listed in `WEBHOOKS_TRUSTED_HOSTS`.
## Stack

- Python 3.13, Django, Django REST Framework
- Celery with Redis as the broker
- PostgreSQL
- httpx for outgoing requests
- uv, ruff, pytest

## Getting started

```bash
cp .env.example .env
make install
make up
make migrate
make run
```

The Celery worker, which sends the requests, and beat, which starts due retries, each run in their own terminal:

```bash
make worker
make beat   # exactly one
```

## Demo mode

To watch the service work, with Docker, Compose and Make installed:

```bash
make demo
```

It builds and starts everything, creates an admin, an API token and three endpoints that point at a built-in receiver, and prints them with a `curl` command that posts an event. In the admin's delivery log the `ok` endpoint succeeds at once, `down` is retried with growing delays and `flaky` fails now and then until an attempt succeeds. The password and the token are printed only when they are created. `make down` stops everything and keeps the data.

`make demo` sets `DEMO_ENABLED=true`, which adds a receiver that needs no authentication: never set it on an instance with real traffic.

## Running everything in Docker

The `app` profile of Docker Compose builds the image, applies the migrations and starts the web server, the worker and one beat next to PostgreSQL and Redis:

```bash
export SECRET_KEY="$(openssl rand -base64 48)"   # keep it: a new one logs everyone out
docker compose --profile app up -d --wait
docker compose --profile app exec web python manage.py createsuperuser --username admin
```

The web server listens on `127.0.0.1:8000` only, `APP_PORT` changes the port. Settings are read from the shell and from the local env file, and `SECRET_KEY` has no default. With `DEBUG` off, as it is here, the service refuses to start with the example key from `.env.example`. `ALLOWED_HOSTS` must keep `localhost`, which the healthcheck asks for. On a server, put a TLS proxy in front and set the proxy settings described in [`.env.example`](.env.example). `make down` stops the containers and keeps the data.

## Using the API

The API takes a token that belongs to a Django user. Create both once:

```bash
uv run python src/manage.py createsuperuser --username admin
uv run python src/manage.py drf_create_token admin
```

With `make run` going, post an event, putting the printed token in place of `<token>`:

```bash
curl -i http://127.0.0.1:8000/api/v1/events/ \
  -H "Authorization: Token <token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: order-1001" \
  -d '{"type": "order.created", "payload": {"order": 1001}}'
```

The first call answers 201, the same call again 200 with the same event, and another body under that key 409. Event type names use only `A-Z a-z 0-9 _ . -`. Endpoints that receive events are managed at `/api/v1/endpoints/`; the signing secret is in the create response and nowhere else. `/api/v1/deliveries/` shows what was sent or is queued for whom, filtered by `status`, `endpoint` and `event`, and `/api/v1/deliveries/<id>/` adds the attempts. `POST /api/v1/deliveries/<id>/redeliver/` sends a finished delivery once more.

Swagger UI is at [http://127.0.0.1:8000/api/docs/](http://127.0.0.1:8000/api/docs/) and the OpenAPI schema at `/api/schema/`. Both are public, every `/api/v1/` route needs authentication.

## Admin

[http://127.0.0.1:8000/admin/](http://127.0.0.1:8000/admin/), with the superuser from above. Endpoints are added and edited there, and a new one shows its signing secret once. Events and deliveries are read-only: deliveries are filtered by status, endpoint and event type, searched by event id, show their attempts and can be redelivered.

## Development

```bash
make test   # needs make up
make check  # lint, format, type and OpenAPI schema checks
```

## Layout

```
src/
  config/     settings, urls, celery app, user admin
  webhooks/   webhook domain app
  demo/       opt-in demo receiver and seed command
tests/
```

## Documentation

[Architecture](docs/architecture.md) and [decision records](docs/adr/README.md).

## Coding agents

[agents-setup](https://github.com/darimanner/agents-setup) turns one shared config ([`AGENTS.md`](AGENTS.md) and [`.agents/`](.agents)) into the native setup of Claude Code, Codex, OpenCode, GitHub Copilot and others.

```bash
npx agents-setup install --agent claude-code   # or codex, opencode, copilot; needs Node.js 24
npx agents-setup approve                       # review what can run on your machine
```

You get the project's conventions, a rule for migrations, the [Context7](https://context7.com) docs server, a hook that formats edited Python files with ruff, and a block on reading `.env` files and keys (partial in some agents, `install` says which). The generated files stay out of git.
