# django-webhook-dispatcher

Outgoing webhook delivery service: accepts events, fans them out to subscribed endpoints and delivers them with retries via Celery.

> Work in progress: the foundation and the data models are in place, nothing is delivered yet.

## Stack

- Python 3.13, Django, Django REST Framework
- Celery with Redis as the broker
- PostgreSQL
- httpx for outgoing requests
- uv, ruff, pytest

## Getting started

```bash
cp .env.example .env
make install
make up
make migrate
make run
```

Celery worker:

```bash
make worker
```

## Development

```bash
make test   # needs make up
make check  # lint, format and type checks
```

## Layout

```
src/
  config/     settings, urls, celery app
  webhooks/   webhook domain app
tests/
```

## Documentation

[Architecture](docs/architecture.md) and [decision records](docs/adr/README.md). Most of the design is planned, each page says what exists.

## Coding agents

[agents-setup](https://github.com/darimanner/agents-setup) turns one shared config ([`AGENTS.md`](AGENTS.md) and [`.agents/`](.agents)) into the native setup of Claude Code, Codex, OpenCode, GitHub Copilot and others.

```bash
npx agents-setup install --agent claude-code   # or codex, opencode, copilot; needs Node.js 24
npx agents-setup approve                       # review what can run on your machine
```

You get the project's conventions, a rule for migrations, the [Context7](https://context7.com) docs server, a hook that formats edited Python files with ruff, and a block on reading `.env` files and keys (partial in some agents, `install` says which). The generated files stay out of git.
