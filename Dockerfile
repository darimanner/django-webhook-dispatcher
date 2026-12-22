FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev

FROM python:3.13-slim
RUN useradd --system --uid 1000 app
WORKDIR /app/src
COPY --from=builder /app/.venv /app/.venv
COPY src .
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
# Settings require these to import; the values are throwaway and do not persist in the image.
RUN SECRET_KEY=collectstatic DATABASE_URL=sqlite:///:memory: REDIS_URL=redis://localhost \
    python manage.py collectstatic --noinput
USER app
EXPOSE 8000
# ALLOWED_HOSTS must include localhost, or this probe gets a 400.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/live')"]
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--no-control-socket"]
