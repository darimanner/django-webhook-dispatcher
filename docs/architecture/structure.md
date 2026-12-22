# Project structure

> Status: partially implemented. The layout below is mostly planned; the principles apply to all code from now on.

## Today

```
src/
  config/     settings, urls (admin, health, API, schema and docs), celery app
  webhooks/   the domain app: models, their migrations, services/ (ingest, delivery), targets.py, signing.py, sender.py, api/
tests/        health endpoint, app registration, model constraints, ingest, targets, signature, sender, delivery, API
```

## Planned

```
src/webhooks/
  models.py
  api/         serializers, views, urls
  services/    event ingest, delivery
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

- `signing`, `retry` and `targets` import no Django models
- Nothing in `webhooks` imports `demo`

## Principles

- **One reason to change per module.** SOLID is applied where it pays for itself, not as a checklist.
- **Network collaborators are passed in.** Code that sends a request receives the object that does it, so tests can replace it.
- **Typed domain exceptions.** Services raise them; only `api` translates them into HTTP responses.
- **No interface with a single implementation.**
- **Explicit, short transactions,** with no network call inside one.
- **No N+1 queries** in list endpoints.
