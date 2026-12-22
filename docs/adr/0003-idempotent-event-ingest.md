# ADR-0003: Idempotent event ingest

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

A producer that gets no answer to a post has to send it again, and two copies of one event would deliver every webhook twice. The retry can also arrive while the first request is still running, so looking for the event before inserting it is not enough.

## Decision

The producer names an event with an idempotency key, which a unique constraint on `Event` protects. `ingest_event` inserts the event inside a savepoint. On `IntegrityError` it reads the event that owns the key and compares type and payload in the database, as JSONB. The same content returns that event and creates no deliveries, other content raises `IdempotencyConflict`. The event and its deliveries are written in one transaction.

## Consequences

**Positive:**

- PostgreSQL settles the race: of two concurrent requests with one key, exactly one creates the event
- No second table and no stored responses, and the fast path is a single insert
- A replay is judged by JSON value, so key order and JSONB's rewriting of numbers cause no false conflict

**Negative:**

- A concurrent replay waits until the first transaction ends
- Each replay is a failed insert: PostgreSQL logs an error and keeps a dead row until vacuum
- Keys never expire, so a producer can never reuse one
- `1` and `1.0` count as the same content
- Reading the winner's row relies on the default READ COMMITTED isolation

**Neutral:**

- A replay does not fan out again: an endpoint subscribed in between gets nothing
- Without a key every request stores a new event

## Alternatives Considered

1. **Look up the key, then insert** - rejected: two concurrent requests both find nothing, and one of them fails on the constraint.
2. **`INSERT ... ON CONFLICT DO NOTHING`** - no error in the log, but the ORM's `bulk_create(ignore_conflicts=True)` does not report whether the row was inserted, so it needs raw SQL or a second marker.
3. **A table of request hashes and responses** - can replay the first response byte for byte, but adds a table to clean up and a hashing rule for JSON, for a response that is only the event itself.
