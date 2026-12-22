# Architecture

> Status: foundation, data model, event ingest, the REST API, delivery with retries, redelivery, the admin and SSRF protection

Implemented today: settings read from the environment (`src/config/settings.py`), the Django admin for endpoints and a read-only delivery log with a redeliver action, the `GET /health/live` endpoint, the data model with its database constraints, the event ingest service (idempotent, fans out to subscribed endpoints), a Celery task that claims a delivery, sends one signed request to a checked public address, logs the attempt and schedules the next one until the attempts run out, a sweep that Celery beat starts every 10 s to queue due deliveries, token-authenticated API routes for endpoints, events and the delivery log, redelivery of a finished delivery, an OpenAPI schema with Swagger UI, PostgreSQL and Redis in Docker Compose with an `app` profile that runs the whole service (one migration run, web, worker, one beat), opt-in settings for a TLS proxy, a Dockerfile, tests and CI. Everything else about events and deliveries in these documents is planned.

## Goal

An internal producer posts an event, every subscribed endpoint gets a signed POST, failures are retried and every attempt is logged.

- No accepted event is lost when Redis or a worker dies
- The state and history of each delivery is visible in the admin and the API

Out of scope:

- Multi-tenancy: there is one trusted internal producer
- Exactly-once delivery: delivery is at least once, receivers deduplicate by `webhook-id`
- A hosted demo: demo mode (planned) is for whoever deploys the project

## Shape

The API stores an event and one delivery per subscribed endpoint in PostgreSQL. Celery carries only delivery ids: a worker claims the row, sends the request and records the attempt. A sweep started by Celery beat picks up rows that are due, so a lost message delays a delivery and does not lose it.

## Documents

- [Project structure](architecture/structure.md): layout, dependency direction, design principles
- [Delivery](architecture/delivery.md): data model, API, delivery flow, retries, signature, SSRF protection
- [Testing](architecture/testing.md): what is tested and how
- [Decision records](adr/README.md): why it is built this way
