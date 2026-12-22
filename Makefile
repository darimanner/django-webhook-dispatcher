.PHONY: install up down migrations migrate run worker beat test check audit

install:
	uv sync
	uv run pre-commit install

up:
	docker compose up -d --wait

down:
	docker compose --profile app down

migrations:
	uv run python src/manage.py makemigrations

migrate:
	uv run python src/manage.py migrate

run:
	uv run python src/manage.py runserver

worker:
	uv run celery --workdir src -A config worker -l info

# Run exactly one: every instance would publish each periodic task.
beat:
	uv run celery --workdir src -A config beat -l info

test:
	uv run --env-file .env.example pytest

check:
	uv run pre-commit run --all-files

# Runtime dependencies only, dev tools are covered by Dependabot alerts.
audit:
	@req=$$(mktemp) && uv export --locked --no-dev --no-emit-project --quiet -o $$req \
		&& uv run pip-audit --requirement $$req --no-deps --disable-pip; \
		status=$$?; rm -f $$req; exit $$status
