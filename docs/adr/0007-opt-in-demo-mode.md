# ADR-0007: Opt-in demo mode

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

Someone who clones the project has no receiver to point it at, so they cannot watch a delivery succeed, be retried or be refused without writing one. We run no public instance. Whatever makes the demo work ships in the same image as the service, so it must not be reachable by accident: it needs an unauthenticated route and a command that creates an admin.

## Decision

A separate `demo` app holds a receiver with `ok`, `flaky` and `down` paths and the `seed_demo` command. `DEMO_ENABLED` is false by default, and only when it is true is the app installed and its routes included. The receiver verifies each signature with its own code, written as a third party would write it, and finds the secret in the endpoint row that points at it. `seed_demo` creates only what is missing and prints a random password and token at creation only. `make demo` runs all of it in Docker Compose with `web` as a trusted host and a 2 s retry base. Nothing in `webhooks` imports `demo`.

## Consequences

**Positive:**

- One command shows signing, retries and the delivery log on the reader's own machine
- With the flag off there is no demo route and no demo command
- The receiver is a second implementation of the signature, and a test checks that it accepts what the sender sends

**Negative:**

- Demo code is in the production image, one environment variable away from being served
- The demo trusts the host `web`, so the address check is waived for calls to the service itself
- The receiver reads the sender's database, which a real receiver cannot do
- Turning the mode off leaves its admin, token and endpoints in the database, to be removed by hand
- Signing exists twice and both copies have to follow the scheme

**Neutral:**

- Seeded data is never reset: the instance belongs to whoever started it

## Alternatives Considered

1. **A hosted public demo** - nothing to install, but it needs hosting, abuse protection and periodic resets, and it would let strangers make our server send requests.
2. **A separate receiver service in Compose** - closer to a real integration, but a second application and image to maintain for a few lines of verification.
3. **A public request catcher** - no code, but it needs outside network access, cannot verify signatures or fail on demand, and hands event data to a third party.
