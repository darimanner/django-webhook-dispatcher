.PHONY: install up down demo migrations migrate run worker beat test check audit

install:
	uv sync
	uv run pre-commit install

up:
	docker compose up -d --wait

down:
	docker compose --profile app down

# The whole service in demo mode. Shell values win over a local env file, and the key is new on
# every run, which only logs admin sessions out. ALLOWED_HOSTS exported by the caller is kept.
demo:
	@export DEMO_ENABLED=true WEBHOOKS_TRUSTED_HOSTS=web WEBHOOKS_RETRY_BASE_SECONDS=2 \
		ALLOWED_HOSTS="localhost,127.0.0.1,web,$$ALLOWED_HOSTS" \
		SECRET_KEY="$$(head -c 48 /dev/urandom | base64 | tr -d '\n')" \
		&& docker compose --profile app up -d --wait \
		&& docker compose --profile app exec -T web python manage.py seed_demo \
			--base-url "http://$$(docker compose --profile app port web 8000)"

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
