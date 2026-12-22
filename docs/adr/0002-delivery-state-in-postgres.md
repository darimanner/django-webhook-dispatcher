# ADR-0002: Delivery state in PostgreSQL

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

A failed delivery is retried for about a day. An accepted event must not be lost when Redis or a worker dies, and every pending retry must be visible and manageable in the admin and the API.

## Decision

The `Delivery` row holds `status` and `next_attempt_at` and is the only source of truth. Celery messages carry only delivery ids. Celery beat sweeps due rows and enqueues them, and a worker claims a row in the database before sending.

## Consequences

**Positive:**

- Losing the broker loses no work: the next sweep picks the rows up
- Pending retries can be queried, filtered and redelivered
- Duplicate messages are harmless, because the claim finds nothing due

**Negative:**

- One more process to run: exactly one beat
- A retry can start up to one sweep interval late, and the sweep queries the database even when idle

**Neutral:**

- Delivery is at least once, so receivers deduplicate by `webhook-id`

## Alternatives Considered

1. **Celery `retry(countdown=...)`** - less code, but pending retries live in the broker, where they can be lost and are hard to inspect or manage.
2. **No Celery, workers polling PostgreSQL** - rejected: we would write and operate our own worker pool, concurrency and time limits, which Celery already provides.
