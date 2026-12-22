import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

PRINT_PROXY_SETTINGS = """
import json
from django.conf import settings as s
print(json.dumps([
    s.CSRF_TRUSTED_ORIGINS,
    s.SESSION_COOKIE_SECURE,
    s.CSRF_COOKIE_SECURE,
    s.SECURE_PROXY_SSL_HEADER,
]))
"""

Run = Callable[..., subprocess.CompletedProcess[str]]


def proxy_settings(run_django: Run, **env: str) -> list[Any]:
    values: list[Any] = json.loads(run_django(PRINT_PROXY_SETTINGS, **env).stdout)
    return values


def test_proxy_settings_are_off_by_default(run_django: Run) -> None:
    assert proxy_settings(run_django) == [[], False, False, None]


def test_proxy_settings_are_switched_on_by_the_environment(run_django: Run) -> None:
    values = proxy_settings(
        run_django,
        CSRF_TRUSTED_ORIGINS="https://hooks.example.com,https://admin.example.com",
        SECURE_COOKIES="true",
        TRUST_X_FORWARDED_PROTO="true",
    )

    assert values == [
        ["https://hooks.example.com", "https://admin.example.com"],
        True,
        True,
        ["HTTP_X_FORWARDED_PROTO", "https"],
    ]


@pytest.mark.parametrize(
    "name", ["ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "WEBHOOKS_TRUSTED_HOSTS"]
)
def test_lists_ignore_spaces_around_commas(run_django: Run, name: str) -> None:
    code = f"from django.conf import settings; print(settings.{name})"

    result = run_django(code, **{name: " https://a.example , https://b.example ,"})

    assert result.stdout.strip() == "['https://a.example', 'https://b.example']"


def example_secret_key() -> str:
    example = Path(__file__).resolve().parent.parent / ".env.example"
    [key] = re.findall(r"^SECRET_KEY=(.*)$", example.read_text(), re.MULTILINE)
    return str(key)


def test_example_secret_key_is_refused_without_debug(run_django: Run) -> None:
    with pytest.raises(AssertionError, match="ImproperlyConfigured: SECRET_KEY is the example"):
        run_django("", DEBUG="false", SECRET_KEY=example_secret_key())


@pytest.mark.parametrize(("debug", "key"), [("true", None), ("false", "a-key-of-my-own")])
def test_secret_key_is_accepted(run_django: Run, debug: str, key: str | None) -> None:
    run_django("", DEBUG=debug, SECRET_KEY=key or example_secret_key())
