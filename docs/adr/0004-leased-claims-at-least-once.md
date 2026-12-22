# ADR-0004: Leased claims, delivery at least once

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

Task messages can be duplicated, and several workers run at once, so two of them can pick up the same delivery. The HTTP call takes seconds and must not run inside a transaction. A worker can also die at any moment, including after the receiver has processed the request but before the result is stored, and no transaction can cover both PostgreSQL and someone else's server.

## Decision

A worker claims a delivery in a short transaction: `SELECT ... FOR UPDATE SKIP LOCKED` on that row, if it is pending, due and its endpoint is active, then `attempt_count + 1` and `next_attempt_at` one lease (60 s) ahead. The request runs after the commit, limited by the task's 30 s soft time limit, and by a 45 s hard limit that kills the process if the soft one cannot interrupt it. A second transaction locks the row again, logs the attempt and settles the delivery only if `attempt_count` is still the claimed number. A failure additionally requires the claimed lease to be in place (`next_attempt_at` unchanged): a worker that stalled past its lease on the last attempt can report after the row was failed and redelivered by hand, with the same attempt number, and its old failure would push the redelivery back by up to 12 hours. A success counts regardless, because the receiver has the event. Delivery is at least once, and `webhook-id` is the same on every attempt.

A receiver sees a duplicate when:

- it processed the request, but its answer was lost, came after the timeout or was not 2xx
- the worker died, or lost the database, between the request and the stored result
- a worker stalled for longer than the lease, so another one sent the request too
- someone redelivers a finished delivery by hand

## Consequences

**Positive:**

- One claim per lease, however many copies of the message exist
- No transaction or lock is held during the HTTP call, so a slow receiver ties up a worker and not the database
- A dead worker needs no "sending" status and no cleanup job: the lease runs out and the row is due again
- A late worker cannot overwrite the outcome of a newer attempt

**Negative:**

- Receivers have to deduplicate by `webhook-id`; one that does not will process some events twice
- After a crash the delivery waits for the rest of the lease, up to a minute
- A crashed or killed attempt counts against the limit and leaves a gap in the log, because nobody was left to write it
- Deliveries parked on inactive endpoints stay due, so every sweep scans them again; with a very large number of them the sweep gets slower
- A success reported after the lease was taken over is logged but does not finish the delivery, so the event is sent again
- Workers compare the lease with their own clocks, which must agree within the 15 s between the hard time limit and the lease
- Beat's clock must not be 10 s or more behind the workers' clocks. A sweep carries its expiry (10 s) as a time from beat's clock, so every sweep would arrive expired, and retries and recovery would stop with nothing but an INFO line in the worker's log ("Discarding revoked task")

**Neutral:**

- Deliveries are not ordered: a retried event can arrive after a newer one

## Alternatives Considered

1. **Keep the row locked during the request** - a dead worker releases the lock at once, but every request in flight holds an open transaction and a connection, and long transactions hold back vacuum.
2. **A `sending` status with a cleanup job** - rejected: it still needs a deadline to tell a slow worker from a dead one, which is the lease with one more state and one more job.
3. **At most once (finish the row before sending)** - no duplicates, but a crash loses the event silently, and a receiver can fix a duplicate but not a missing event.
