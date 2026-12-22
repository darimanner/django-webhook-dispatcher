from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, False))
environ.Env.read_env(BASE_DIR.parent / ".env")

DEBUG = env("DEBUG")
SECRET_KEY = env("SECRET_KEY")
# The value in .env.example is public, so anyone could forge a session signed with it.
if not DEBUG and SECRET_KEY == "change-me":
    raise ImproperlyConfigured(
        "SECRET_KEY is the example value and DEBUG is off. "
        "Set your own, for example with: openssl rand -base64 48"
    )
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", cast=str.strip, default=[])

# Behind a TLS proxy the admin login answers 403 until Django learns of https, by one of these two.
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", cast=str.strip, default=[])
# Any client can send this header, so trust it only behind a proxy that overwrites it.
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env.bool("TRUST_X_FORWARDED_PROTO", default=False)
    else None
)
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = env.bool("SECURE_COOKIES", default=False)

INSTALLED_APPS = [
    "config.apps.AdminConfig",  # django.contrib.admin, with the changes in config/admin.py
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "rest_framework.authtoken",
    "django_filters",
    "drf_spectacular",
    "webhooks",
]

# A receiver that needs no authentication and a command that creates an admin: opt-in only.
DEMO_ENABLED = env.bool("DEMO_ENABLED", default=False)
if DEMO_ENABLED:
    INSTALLED_APPS.append("demo")

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# The default storage can put a message into a cookie, and one carries a signing secret.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL")}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR.parent / "staticfiles"

REST_FRAMEWORK = {
    # Token comes first: it sets WWW-Authenticate, so a missing token is a 401 and not a 403.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PARSER_CLASSES": ["webhooks.api.parsers.BoundedJSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # At INFO httpx logs every full URL, and a query string can hold a receiver's token.
    "loggers": {"httpx": {"level": "WARNING"}},
}

# An exact release, not "latest": the docs page shares its origin with the admin.
SWAGGER_UI_DIST = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
SPECTACULAR_SETTINGS = {
    "TITLE": "django-webhook-dispatcher",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SWAGGER_UI_DIST": SWAGGER_UI_DIST,
    "SWAGGER_UI_FAVICON_HREF": f"{SWAGGER_UI_DIST}/favicon-32x32.png",
}

# Exact hostnames that may use http and private addresses, for internal and demo receivers.
WEBHOOKS_TRUSTED_HOSTS = env.list("WEBHOOKS_TRUSTED_HOSTS", cast=str.strip, default=[])
# Delay after the first failed attempt; each later one is four times longer, up to 12 h.
WEBHOOKS_RETRY_BASE_SECONDS = env.int("WEBHOOKS_RETRY_BASE_SECONDS", default=30)

CELERY_BROKER_URL = env("REDIS_URL")
CELERY_TASK_ACKS_LATE = True
# Publishing happens inside a request, so with the broker down it must give up within seconds.
# Each option stops another wait: reconnects, a host that drops packets, a server that hangs.
CELERY_TASK_PUBLISH_RETRY = False
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "max_retries": 0,
    "socket_connect_timeout": 1,
    "socket_timeout": 2,
}
# For the worker and beat: by default both exit for good after 100 failed reconnects.
CELERY_BROKER_CONNECTION_MAX_RETRIES = None
