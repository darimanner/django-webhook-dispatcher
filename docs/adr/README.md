# Architecture Decision Records

A log of significant architectural decisions, in Michael Nygard's ADR format.

Each decision is documented once, when it is made. If it is revisited, a new ADR is written with the status `Supersedes ADR-XXXX`, and the old one is marked `Superseded by ADR-YYYY`.

## Format

See [template.md](template.md). An ADR is short: 1 page, 2 at most.

## When to write an ADR

- Choosing between several approaches with long-term consequences
- Introducing a new pattern into the codebase
- Changing an existing architectural decision
- Deliberately taking a worse option, with the justification

## Index

- [0001 - Services over the Django ORM](0001-services-over-the-django-orm.md)
- [0002 - Delivery state in PostgreSQL](0002-delivery-state-in-postgres.md)
- [0003 - Idempotent event ingest](0003-idempotent-event-ingest.md)
- [0004 - Leased claims, delivery at least once](0004-leased-claims-at-least-once.md)
- [0005 - Standard Webhooks signature](0005-standard-webhooks-signature.md)
- [0006 - Deliveries pinned to a checked address](0006-ssrf-pinned-addresses.md)
- [0007 - Opt-in demo mode](0007-opt-in-demo-mode.md)
