# ADR-0001: Services over the Django ORM

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

The same rules (store an event and its deliveries, claim a delivery, redeliver it) are reached from the API, the admin and Celery tasks, so they need one home. The sibling project, [fastapi-ecommerce-api](https://github.com/darimanner/fastapi-ecommerce-api), uses repositories and a unit of work on SQLAlchemy. Django differs: the ORM is already the data access API and `transaction.atomic` already marks transaction boundaries.

## Decision

Domain logic lives in service functions or classes in `webhooks/services/` that use the ORM directly and open their own transactions with `transaction.atomic`. Views, admin actions and tasks stay thin and call them. There is no repository or unit of work layer.

## Consequences

**Positive:**

- One place for each rule, whichever entry point is used
- Query features the design needs (`select_for_update(skip_locked=True)`, `on_commit`) are used as they are

**Negative:**

- Services depend on Django models, so their tests need a database

**Neutral:**

- Logic with no need for models (signature, backoff, URL checks) lives in separate modules that import none

## Alternatives Considered

1. **Repositories and a unit of work** - rejected: they would wrap the ORM and `transaction.atomic` with a second API for the same job, with one implementation each.
2. **Logic in models and views** - rejected: admin actions and tasks would repeat what views do, or import from them.
