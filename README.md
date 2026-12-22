# django-webhook-dispatcher

<p align="center">
  <a href="https://github.com/darimanner/django-webhook-dispatcher/actions/workflows/ci.yml"><img src="https://github.com/darimanner/django-webhook-dispatcher/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Django-6.1-092E20?logo=django&logoColor=white" alt="Django 6.1"></a>
  <a href="docker-compose.yml"><img src="https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL 17"></a>
</p>

<p align="center">
  <a href="#the-hard-parts">The hard parts</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#verifying-a-signature">Verifying a signature</a> ·
  <a href="docs/architecture.md">Docs</a> ·
  <a href="docs/adr/README.md">Decisions</a>
</p>

**An outgoing webhook delivery service on Django, Django REST Framework, Celery and PostgreSQL.** A producer posts an event, every subscribed endpoint gets a signed POST, failures are retried and the attempts are logged.

<p align="center">
  <img src="docs/assets/admin.png" width="720" alt="A delivery in the Django admin with demo data: pending after 3 of 8 attempts to a receiver that answers 503, each attempt logged with its time, duration and response status">
</p>

## The hard parts

| Problem | What the service does | Why |
| --- | --- | --- |
| Redis dies and takes the queue with it | Delivery state lives in PostgreSQL, Redis carries only ids. A sweep queues due deliveries every 10 s, so a lost message delays a delivery and does not lose it. | [ADR-0002](docs/adr/0002-delivery-state-in-postgres.md) |
| A worker dies in the middle of a request | A worker claims a delivery with a 60 s lease before it sends. If it dies, the lease runs out and the delivery is picked up again. | [ADR-0004](docs/adr/0004-leased-claims-at-least-once.md) |
| Two workers take the same delivery | The claim uses `SELECT ... FOR UPDATE SKIP LOCKED`, so one of them gets it. A worker that reports late cannot overwrite a newer attempt. | [ADR-0004](docs/adr/0004-leased-claims-at-least-once.md) |
| The producer sends an event twice | A unique `Idempotency-Key` settles the race: the same content returns the first event, other content is a 409. | [ADR-0003](docs/adr/0003-idempotent-event-ingest.md) |
| A receiver hangs, redirects or answers with gigabytes | Network timeouts and task time limits bound an attempt, only the first 1 KB of the answer is read and redirects are not followed. | [ADR-0004](docs/adr/0004-leased-claims-at-least-once.md), [request rules](docs/architecture/delivery.md#request) |
| An endpoint points into your network, or its DNS changes after the check | Each attempt resolves the host once, refuses any address that is not public and connects to the address it checked. | [ADR-0006](docs/adr/0006-ssrf-pinned-addresses.md) |

## Features

- REST API with token authentication: endpoints, events and the delivery log, with an OpenAPI schema and Swagger UI
- Fan-out to every active endpoint subscribed to the event type
- [Standard Webhooks](https://www.standardwebhooks.com) signatures, one secret per endpoint, shown once
- 8 attempts over about 23 hours: exponential backoff with jitter
- Every logged attempt has its status, duration, error and the first 1 KB of the response
- Manual redelivery from the API and the admin, with the same `webhook-id`
- Django admin for endpoints and a read-only delivery log
- Opt-in demo mode with a built-in receiver

### What it does not do

- It serves one trusted internal producer. There is no multi-tenancy, and every API user can manage every endpoint
- Delivery is at least once, not exactly once: receivers deduplicate by `webhook-id`
- Events are not delivered in order
- There is no secret rotation, per-endpoint rate limit, automatic disabling of dead endpoints or metrics endpoint
- There is no hosted demo

## Architecture

```mermaid
flowchart TD
    producer[Producer] -->|POST an event| api[Django API]
    api -->|event and deliveries in one transaction| db[(PostgreSQL)]
    api -->|delivery ids after commit| redis[(Redis)]
    beat[Celery beat] -->|sweep every 10 s| redis
    redis -->|tasks| worker[Celery worker]
    worker <-->|claim, log the attempt, find due rows| db
    worker -->|delivery ids found by the sweep| redis
    worker -->|signed POST| receiver[Subscribed endpoints]
```

PostgreSQL is the only source of truth. The API, the admin and the Celery tasks call the same services, which use the Django ORM directly ([ADR-0001](docs/adr/0001-services-over-the-django-orm.md)):

```
api, admin, tasks  ->  services  ->  models
```

```
src/
  config/     settings, urls, celery app, user admin
  webhooks/   the domain app
  demo/       opt-in demo receiver and seed command
tests/
```

More in [the architecture docs](docs/architecture.md): data model, delivery flow, retries, SSRF rules and testing.

## Quick start

### Demo

With Docker, Compose and Make:

```bash
make demo
```

It builds and starts everything, creates an admin, an API token and three endpoints that point at a built-in receiver, and prints them with a `curl` command that posts an event. Run that command, then open the delivery log in the admin: the `ok` endpoint succeeds at once, `down` is retried with growing delays and `flaky` fails now and then until an attempt succeeds. The password and the token are printed only when they are created. `make down` stops everything and keeps the data.

The demo receiver accepts requests without authentication and checks only their signature. Never turn demo mode on for an instance with real traffic.

Turning demo mode off does not remove what it created. On the same volume the `demo` superuser, its API token and the three demo endpoints stay valid, also when the service is later started without demo mode. To start clean, delete the volume with `docker compose --profile app down -v`, which erases everything in the database.

<details>
<summary><b>Demo mode on a server</b></summary>

`make demo` keeps the web server on `127.0.0.1:8000` (`APP_PORT` changes the port). Put a TLS proxy in front of it that overwrites `X-Forwarded-Proto`, then run, with your host name:

```bash
ALLOWED_HOSTS=hooks.example.com \
CSRF_TRUSTED_ORIGINS=https://hooks.example.com \
SECURE_COOKIES=true \
TRUST_X_FORWARDED_PROTO=true \
make demo
```

`make demo` sets the rest itself: `DEMO_ENABLED=true`, `WEBHOOKS_TRUSTED_HOSTS=web`, a 2 s retry delay and a new `SECRET_KEY` on each run, which logs admin sessions out. The printed commands show the local address, use your host name instead. The settings are described in [`.env.example`](.env.example).

</details>

### Local development

With [uv](https://docs.astral.sh/uv/), Docker, Compose and Make. Run `make down` first if the demo is up.

```bash
cp .env.example .env
make install
make up        # PostgreSQL and Redis
make migrate
make run
```

The worker, which sends the requests, and beat, which starts due retries, each run in their own terminal:

```bash
make worker
make beat      # exactly one
```

The API takes a token that belongs to a Django user. Create both once:

```bash
uv run python src/manage.py createsuperuser --username admin
uv run python src/manage.py drf_create_token admin
```

Post an event, with the printed token in place of `<token>`:

```bash
curl -i http://127.0.0.1:8000/api/v1/events/ \
  -H "Authorization: Token <token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: order-1001" \
  -d '{"type": "order.created", "payload": {"order": 1001}}'
```

The first call answers 201, the same call again 200 with the same event, and another body under that key 409. An event goes to the endpoints that exist and subscribe to its type when it is posted, so add one first, in the admin or at `/api/v1/endpoints/`. Type names use only `A-Z a-z 0-9 _ . -`.

| What | Where |
| --- | --- |
| Swagger UI | <http://127.0.0.1:8000/api/docs/> |
| OpenAPI schema | <http://127.0.0.1:8000/api/schema/> |
| Admin | <http://127.0.0.1:8000/admin/> |
| Deliveries | `GET /api/v1/deliveries/`, filtered by `status`, `endpoint` and `event` |
| Attempts of one delivery | `GET /api/v1/deliveries/<id>/` |
| Send a finished delivery again | `POST /api/v1/deliveries/<id>/redeliver/` |

Swagger UI and the schema are public, every `/api/v1/` route needs authentication.

<details>
<summary><b>The whole service in Docker, without demo mode</b></summary>

The `app` profile of Docker Compose builds the image, applies the migrations and starts the web server, the worker and one beat next to PostgreSQL and Redis. If the demo ran here before, [start clean](#demo) first:

```bash
export SECRET_KEY="$(openssl rand -base64 48)"   # keep it: a new one logs everyone out
docker compose --profile app up -d --wait
docker compose --profile app exec web python manage.py createsuperuser --username admin
```

Settings are read from the shell and from the local env file, and `SECRET_KEY` has no default. With `DEBUG` off, as it is here, the service refuses to start with the example key from `.env.example`. `ALLOWED_HOSTS` must keep `localhost`, which the healthcheck asks for. The web server listens on `127.0.0.1` only. On a server, put a TLS proxy in front and set the proxy settings described in [`.env.example`](.env.example). `make down` stops the containers and keeps the data.

</details>

## Verifying a signature

Each request carries `webhook-id`, `webhook-timestamp` and `webhook-signature`. This is the check the demo receiver runs, and a test keeps it identical to the code. Pass it the body exactly as received, before any parsing, and headers that are case-insensitive or have lowercase names.

```python
import base64
import hashlib
import hmac
import time
from collections.abc import Mapping

TOLERANCE_SECONDS = 5 * 60


def verify(secret: str, headers: Mapping[str, str], body: bytes) -> bool:
    """Check a Standard Webhooks signature over exactly the bytes that were received."""
    message_id = headers.get("webhook-id", "")
    timestamp = headers.get("webhook-timestamp", "")
    try:
        # A captured request keeps a valid signature, so its age limits a replay.
        if abs(int(time.time()) - int(timestamp)) > TOLERANCE_SECONDS:
            return False
    except ValueError:
        return False
    key = base64.b64decode(secret.removeprefix("whsec_"))
    content = f"{message_id}.{timestamp}.".encode() + body
    expected = b"v1," + base64.b64encode(hmac.new(key, content, hashlib.sha256).digest())
    # The header may list several signatures, as it does while a secret is being rotated.
    return any(
        hmac.compare_digest(expected, signature.encode())
        for signature in headers.get("webhook-signature", "").split()
    )
```

Then deduplicate by `webhook-id`: it is the event id and stays the same on every attempt.

## Quality

```bash
make check   # ruff, mypy --strict, lock check, OpenAPI schema validation
make test    # pytest on real PostgreSQL, run make up first
make audit   # known vulnerabilities in the locked runtime dependencies
```

CI runs all three on every pull request, checks that no migration is missing, builds the Docker image and starts the whole service from it. The concurrency tests race two real database connections against each other. See [Testing](docs/architecture/testing.md).

## Coding agents

[agents-setup](https://github.com/darimanner/agents-setup) turns one shared config ([`AGENTS.md`](AGENTS.md) and [`.agents/`](.agents)) into the native setup of Claude Code, Codex, OpenCode, GitHub Copilot and others.

```bash
npx agents-setup install --agent claude-code   # or codex, opencode, copilot; needs Node.js 24
npx agents-setup approve                       # review what can run on your machine
```

You get the project's conventions, a rule for migrations, the [Context7](https://context7.com) docs server, a hook that formats edited Python files with ruff, and a block on reading `.env` files and keys (partial in some agents, `install` says which). The generated files stay out of git.
