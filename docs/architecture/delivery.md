# Delivery

> Status: implemented

## Data model

| Model | Fields |
|---|---|
| `Endpoint` | id (UUID), url, description, event_types (non-empty array of distinct exact names, no wildcards), secret, is_active, timestamps |
| `Event` | id (UUID), type, payload (JSON), idempotency_key (unique, nullable), created_at |
| `Delivery` | id (UUID), event, endpoint, status, attempt_count, max_attempts, next_attempt_at, completed_at, created_at |
| `DeliveryAttempt` | delivery, number, started_at, duration_ms, response_status, response_body (first 1 KB), error |

- `Delivery.status` is `pending`, `succeeded` or `failed`
- Unique: (event, endpoint) and (delivery, number)
- `next_attempt_at` is set exactly when the status is `pending`, enforced by a check constraint and covered by a partial index
- An index on `created_at` and `id` serves the newest-first lists of deliveries and events, so an unfiltered page costs the same however long the log is
- `completed_at` is set exactly when the status is not `pending`, also a check constraint
- Deleting an event removes its deliveries and their attempts
- Foreign keys to `Endpoint` are `PROTECT`, and the API has no delete for endpoints, only `is_active=false`, so the log survives

## API

Routes live under `/api/v1/`: token (or session) authentication, JSON only. The OpenAPI schema (`/api/schema/`) and Swagger UI (`/api/docs/`) are public.

- `endpoints/`: list (cursor pagination, newest first), create, retrieve, patch. A patch writes only the fields it was sent, so it cannot undo a concurrent switch-off
- `events/`: create, retrieve. The body is `{"type": ..., "payload": {...}}`. With an `Idempotency-Key` header (1 to 255 characters), the same key and content returns the existing event (200) and different content returns 409. A payload is at most 256 KB as compact UTF-8 JSON and 100 levels deep
- An event type name, in an event or in a subscription, is 1 to 100 of the characters `A-Z a-z 0-9 _ . -`, anything else is a 400. It is checked on input, by the API and the admin form, not by the database
- `deliveries/`: list (cursor pagination, newest first, filtered by status, endpoint, event), retrieve with attempts, `redeliver` (`POST`, 202 with the reopened delivery, 409 while it is pending)

Input that PostgreSQL cannot store (NUL, a lone surrogate, a number that is not finite) is a 400.

## Admin

- Endpoints can be added and changed, not deleted. The URL and event types are checked as in the API. The secret is on no page: it is shown once, in a message, after adding an endpoint. Messages are kept in the session, so it never travels in a cookie. List URLs refuse to filter by it, so that someone who may only view endpoints cannot guess it from which rows come back
- Users and groups are managed with Django's own admin, changed in `config/admin.py`: the user list refuses to filter by password hash or API token, and the confirmation of a user deletion does not name the token. Tokens have no admin page, because it would list every key; `manage.py drf_create_token` makes them
- Events and deliveries are read-only, with attempts listed on the delivery page. Deliveries are filtered by status, endpoint and event type, and searched by event id
- The redeliver action needs the `change_delivery` permission, reopens the finished deliveries of the selection and reports how many were still pending
- Log lists count at most 10 000 rows, because an exact count reads the whole table. Older rows are reached by a filter or the search, and "select all" stops at the same 10 000

## Flow

1. `POST /api/v1/events/` stores the event and one delivery per active subscribed endpoint in one transaction. A repeated idempotency key creates nothing ([ADR-0003](../adr/0003-idempotent-event-ingest.md)).
2. `on_commit(robust=True)` publishes one task per delivery. If the broker is down the request still succeeds, at most about 2 s later: publishing is not retried, and after the first failure the remaining deliveries are left to the sweep.
3. The worker claims the row with `SELECT ... FOR UPDATE SKIP LOCKED`, only if it is pending, due and its endpoint is active. It increments `attempt_count`, moves `next_attempt_at` one lease (60 s) ahead and commits.
4. It sends the request outside any transaction. The task's soft time limit (30 s) is shorter than the lease; hitting it before the receiver answered is a failed attempt. What the soft limit cannot interrupt, such as a DNS lookup that hangs, ends at the hard limit (45 s): the worker process is killed, nothing is logged and the lease takes over as after a crash.
5. It always logs the attempt, but changes the delivery only if `attempt_count` still equals the claimed number, so a late worker cannot overwrite a newer outcome. A failure also needs the claimed lease to be in place (`next_attempt_at` unchanged): reported after the row was settled or redelivered, it is only logged. A success counts either way.
6. A crashed worker needs no special status: the lease runs out and the row is due again. If the crash took the last attempt, the next claim marks the row `failed` and sends nothing; if that worker was only slow and still reports a success, the row becomes `succeeded` after all. A crashed attempt is counted but not logged, so the log can hold fewer attempts than `attempt_count`.

Duplicate task messages are harmless: the second claim finds nothing due. See [ADR-0002](../adr/0002-delivery-state-in-postgres.md), and [ADR-0004](../adr/0004-leased-claims-at-least-once.md) for when a receiver gets an event twice.

## Sweep

Every 10 s beat queues a sweep. It runs on the worker and queues up to 500 due deliveries of active endpoints, the longest overdue first. Retries, lost messages and claims of crashed workers all come back this way.

- A sweep sends nothing and changes no row. It also queues deliveries with no attempts left, so that the claim can fail them
- A sweep that waited 10 s behind other tasks is dropped, because the next one finds the same rows. While the worker is further behind than that, retries wait until it catches up
- The worker and beat reconnect to Redis on their own, however long it was down. The pause between the worker's tries grows with the length of the outage

## Retries

- 2xx is success. Everything else fails the attempt, 3xx and 4xx included
- 8 attempts. The delay after attempt `n` is `min(30 s * 4^(n-1), 12 h)` with 20% jitter either way, about 23 hours in total. `WEBHOOKS_RETRY_BASE_SECONDS` changes the 30 s
- Deliveries to an inactive endpoint wait, and resume when it is reactivated
- Manual redelivery of a finished delivery makes it pending and due at once, grants one more attempt and keeps the same `webhook-id`. With an inactive endpoint it waits like any other pending delivery

## Request

A `POST` with the compact UTF-8 JSON body `{"type", "timestamp", "data"}`, where `timestamp` is when the event was created and `data` is its payload.

- Connect, write and each read may take 10 s; the task's time limits bound the whole attempt
- Only the first 1 KB of the response is read, without decompression, and no new read starts after 10 s, then the connection is closed. The status line decides the outcome, even if the body breaks off or the time limit hits while it is read
- DNS, connect, TLS, timeout, protocol and URL errors fail the attempt, and `error` says why
- Logs never contain the secret or a full target URL, whose query string may hold a token

## Signature

[Standard Webhooks](https://www.standardwebhooks.com): headers `webhook-id` (the event id), `webhook-timestamp` and `webhook-signature: v1,<base64 HMAC-SHA256>` over `{id}.{timestamp}.{body}`. The secret is `whsec_<base64>`, returned by the create call and shown by the admin once after adding an endpoint, nowhere else. It is stored in plain text because signing needs it. See [ADR-0005](../adr/0005-standard-webhooks-signature.md).

## SSRF protection

- https only, no credentials in the URL, redirects off, proxy environment variables ignored
- The host is resolved once per attempt and refused if any of its addresses is not globally routable or is multicast. IPv6 must also be inside `2000::/3`, which leaves out the forms that wrap an IPv4 address, such as mapped and NAT64 ones
- The connection goes to the checked address, IPv4 if there is one, while `Host` and the certificate check keep the name (the check without a trailing dot, which certificates do not carry). This closes DNS rebinding ([ADR-0006](../adr/0006-ssrf-pinned-addresses.md))
- The full check runs at send time; create and patch only validate the URL shape
- A refused target is a failed attempt and is retried like any other. The error names the host but not the address
- `WEBHOOKS_TRUSTED_HOSTS` (empty by default) lists exact hostnames exempt from the https and address checks, for internal and demo receivers

## Demo mode

Off by default. `DEMO_ENABLED=true` adds the `demo` app, `make demo` runs it in Docker Compose ([ADR-0007](../adr/0007-opt-in-demo-mode.md)).

- `POST /demo/receiver/{ok|flaky|down}/` needs no authentication. It verifies the signature over the raw body with a timestamp tolerance of 5 minutes and answers 401 if that fails. A verified request gets 204 from `ok`, 503 from `down`, and one of the two at random from `flaky`
- `manage.py seed_demo` creates an endpoint for each path (event type `demo.ping`), the superuser `demo` and its API token. It creates only what is missing and prints the random password and the token only when it creates them
- Each process logs a warning at startup
- Nothing wipes the database: the instance belongs to whoever started it
