# ADR-0005: Standard Webhooks signature

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

A receiver has a public URL that anyone can post to. It must be able to tell that a request came from this service, that nobody changed the body, and that it is not an old request sent again. Receivers are written by other teams in other languages, so the scheme has to be easy to verify there.

## Decision

Requests are signed as [Standard Webhooks](https://www.standardwebhooks.com) describes: `webhook-signature: v1,<base64 HMAC-SHA256>` over `{webhook-id}.{webhook-timestamp}.{body}`, with a random 32-byte secret per endpoint, stored and shown as `whsec_<base64>`. `webhook-id` is the event id and stays the same on every attempt; the timestamp is new for each attempt. The body is serialized once, and the same bytes are signed and sent.

## Consequences

**Positive:**

- Receivers can use the existing Standard Webhooks libraries instead of our own instructions
- The signature covers the id and the timestamp, so a receiver can reject old requests and deduplicate by id
- A leaked secret affects one endpoint only

**Negative:**

- The key is symmetric: a receiver can produce valid signatures too, so a signature proves nothing to a third party
- Signing needs the secret itself, so it is stored in plain text and a database leak exposes it
- There is no rotation yet: replacing a secret breaks verification until the receiver has the new one
- Replay protection works only if the receiver checks the timestamp, and its clock has to be roughly right

**Neutral:**

- Receivers must verify the raw body: parsing and serializing it again changes the bytes

## Alternatives Considered

1. **Our own header, HMAC over the body alone** - rejected: every receiver would write its own verification, and an intercepted request could be replayed forever.
2. **Asymmetric signatures (`v1a`, Ed25519)** - no shared secret to leak, and part of the same specification, but fewer receiver libraries support it, and it needs private key management that one trusted producer does not justify.
3. **Mutual TLS** - rejected: every receiver would have to manage client certificates at its load balancer.
