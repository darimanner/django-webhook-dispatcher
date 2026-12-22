# Project structure

> Status: partially implemented. `demo` is planned; the principles apply to all code from now on.

## Today

```
src/
  config/     settings, urls (admin, health, API, schema and docs), celery app, changes to the admin of users and tokens
  webhooks/   the domain app: models, their migrations, services/ (ingest, delivery, queue), tasks.py, admin.py, targets.py, signing.py, retry.py, sender.py, api/
tests/        health endpoint, app registration, model constraints, ingest, targets, signature, retry delays, sender, delivery, queue, task, API, admin
```

## Planned

```
src/webhooks/
  models.py
  api/         serializers, views, urls
  services/    event ingest, delivery (claim, record), queue (publishing)
  tasks.py     Celery tasks
  admin.py
  signing.py   request signature
  retry.py     backoff schedule
  targets.py   which URLs may be called
  sender.py    the outgoing HTTP request
src/demo/      opt-in demo receiver and seed command
```

Views and tasks stay thin: they parse input, call a service and shape the result. There is no repository or unit of work layer ([ADR-0001](../adr/0001-services-over-the-django-orm.md)).

## Dependency direction

```
api, admin, tasks  ->  services  ->  models
```

- Services never import tasks: `services/queue.py` publishes the task by its name
- `signing`, `retry` and `targets` import no Django models
- Nothing in `webhooks` imports `demo`

## Principles

- **One reason to change per module.** SOLID is applied where it pays for itself, not as a checklist.
- **The HTTP transport is passed in.** `send` accepts the transport that does the request, so tests can replace it. The other network calls, the DNS lookup in `targets.py` and the task publishing, are module-level and tests patch them.
- **Typed domain exceptions.** Services raise them; only `api` translates them into HTTP responses.
- **No interface with a single implementation.**
- **Explicit, short transactions,** with no network call inside one.
- **No N+1 queries** in list endpoints.
