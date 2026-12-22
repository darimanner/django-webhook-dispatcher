import importlib
import inspect
import json
import shlex
import subprocess
import time
from collections.abc import Callable, Iterator, Sequence
from io import StringIO
from pathlib import Path

import httpx
import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import Client, override_settings
from django.urls import clear_url_caches
from pytest_django import Settings
from rest_framework.authtoken.models import Token

import config.urls
from demo.views import verify
from webhooks.models import Delivery, Endpoint
from webhooks.sender import send
from webhooks.signing import sign

MODES = ("ok", "flaky", "down")
BODY = b'{"type":"demo.ping","data":{}}'
WARNING = "Demo mode is on"

PRINT_DEMO_WIRING = """
import json
from django.conf import settings
from django.core.management import get_commands
from django.urls import Resolver404, resolve

def routed(path):
    try:
        resolve(path)
    except Resolver404:
        return False
    return True

print(json.dumps([
    "demo" in settings.INSTALLED_APPS,
    [routed(f"/demo/receiver/{mode}/") for mode in ("ok", "flaky", "down")],
    "seed_demo" in get_commands(),
]))
"""

Run = Callable[..., subprocess.CompletedProcess[str]]


def reload_urls() -> None:
    importlib.reload(config.urls)
    clear_url_caches()


@pytest.fixture
def demo_mode() -> Iterator[None]:
    """What DEMO_ENABLED=true does at startup, applied to the running test process."""
    apps = [*django_settings.INSTALLED_APPS, "demo"]
    with override_settings(DEMO_ENABLED=True, INSTALLED_APPS=apps):
        reload_urls()
        yield
    reload_urls()


@pytest.fixture
def endpoints(demo_mode: None, make_endpoint: Callable[..., Endpoint]) -> dict[str, Endpoint]:
    return {
        mode: make_endpoint(url=f"http://web:8000/demo/receiver/{mode}/", event_types=["demo.ping"])
        for mode in MODES
    }


def post(
    mode: str,
    secret: str,
    *,
    body: bytes = BODY,
    signed_body: bytes | None = None,
    age: int = 0,
    headers: dict[str, str] | None = None,
) -> int:
    timestamp = int(time.time()) - age
    signature = sign(secret, "msg-1", timestamp, body if signed_body is None else signed_body)
    sent = {
        "webhook-id": "msg-1",
        "webhook-timestamp": str(timestamp),
        "webhook-signature": signature,
    } | (headers or {})
    client = Client(enforce_csrf_checks=True)
    response = client.post(
        f"/demo/receiver/{mode}/", body, content_type="application/json", headers=sent
    )
    return response.status_code


@pytest.mark.parametrize(("enabled", "expected"), [("false", False), ("true", True)])
def test_the_flag_decides_the_app_the_routes_and_the_command(
    run_django: Run, enabled: str, expected: bool
) -> None:
    result = run_django(PRINT_DEMO_WIRING, DEMO_ENABLED=enabled)

    assert json.loads(result.stdout) == [expected, [expected] * 3, expected]
    assert result.stderr.count(WARNING) == (1 if expected else 0)


def test_demo_mode_is_off_unless_asked_for(run_django: Run) -> None:
    assert json.loads(run_django(PRINT_DEMO_WIRING).stdout) == [False, [False] * 3, False]


@pytest.mark.parametrize("mode", MODES)
def test_without_the_flag_the_receiver_is_not_found(client: Client, mode: str) -> None:
    assert client.post(f"/demo/receiver/{mode}/").status_code == 404


def test_without_the_flag_there_is_no_seed_command() -> None:
    with pytest.raises(CommandError):
        call_command("seed_demo")


def test_the_readme_shows_the_receiver_code() -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text()

    assert inspect.getsource(verify) in readme


@pytest.mark.parametrize(("mode", "status"), [("ok", 204), ("down", 503)])
def test_a_signed_request_gets_the_status_of_its_path(
    endpoints: dict[str, Endpoint], mode: str, status: int
) -> None:
    assert post(mode, endpoints[mode].secret) == status


@pytest.mark.parametrize(("pick", "status"), [(0, 204), (1, 503)])
def test_flaky_answers_one_of_two_statuses_at_random(
    endpoints: dict[str, Endpoint], monkeypatch: pytest.MonkeyPatch, pick: int, status: int
) -> None:
    offered: list[Sequence[int]] = []

    def choose(statuses: Sequence[int]) -> int:
        offered.append(statuses)
        return statuses[pick]

    monkeypatch.setattr("demo.views.choice", choose)

    assert post("flaky", endpoints["flaky"].secret) == status
    assert offered == [(204, 503)]


@pytest.mark.parametrize(
    "request_",
    [
        {"signed_body": b"{}"},
        {"age": 301},
        {"age": -310},
        {"headers": {"webhook-signature": ""}},
        {"headers": {"webhook-signature": "v1,\u00e9"}},
        {"headers": {"webhook-id": "msg-2"}},
        {"headers": {"webhook-timestamp": "soon"}},
        {"headers": {"webhook-timestamp": "9" * 400}},
    ],
    ids=[
        "other body",
        "too old",
        "from the future",
        "no signature",
        "not ascii",
        "other id",
        "timestamp is not a number",
        "huge timestamp",
    ],
)
def test_a_request_that_does_not_verify_is_refused(
    endpoints: dict[str, Endpoint], request_: dict[str, object]
) -> None:
    assert post("ok", endpoints["ok"].secret, **request_) == 401  # type: ignore[arg-type]


def test_the_secret_of_another_endpoint_is_refused(endpoints: dict[str, Endpoint]) -> None:
    assert post("ok", endpoints["down"].secret) == 401


def test_without_an_endpoint_row_nothing_verifies(demo_mode: None, db: None) -> None:
    assert post("ok", "whsec_c2VjcmV0") == 401


def test_a_request_inside_the_tolerance_is_accepted(endpoints: dict[str, Endpoint]) -> None:
    assert post("ok", endpoints["ok"].secret, age=290) == 204


def test_one_good_signature_among_several_is_enough(endpoints: dict[str, Endpoint]) -> None:
    secret = endpoints["ok"].secret
    timestamp = int(time.time())
    headers = {
        "webhook-timestamp": str(timestamp),
        "webhook-signature": f"v1,bad {sign(secret, 'msg-1', timestamp, BODY)}",
    }

    assert post("ok", secret, headers=headers) == 204


def test_the_receiver_accepts_what_the_sender_sends(
    endpoints: dict[str, Endpoint],
    make_delivery: Callable[..., Delivery],
    settings: Settings,
) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["web"]
    settings.ALLOWED_HOSTS = ["web"]
    delivery = make_delivery(endpoint=endpoints["ok"])

    def into_django(request: httpx.Request) -> httpx.Response:
        response = Client().post(
            request.url.path,
            request.content,
            content_type=request.headers["content-type"],
            headers=dict(request.headers),
        )
        # An unread stream, as from a real connection: the sender reads the raw body.
        return httpx.Response(response.status_code, stream=httpx.ByteStream(b""))

    result = send(delivery, transport=httpx.MockTransport(into_django))

    assert (result.response_status, result.error) == (204, "")


def seed(*args: str) -> str:
    out = StringIO()
    call_command("seed_demo", *args, stdout=out)
    return out.getvalue()


def printed(output: str, label: str) -> str:
    return next(line.split()[-1] for line in output.splitlines() if line.startswith(label))


def curl_of(output: str) -> list[str]:
    command = output[output.index("curl ") :].split("\n\n")[0]
    return shlex.split(command.replace("\\\n", " "))


def test_seed_creates_endpoints_a_token_and_an_admin(demo_mode: None, db: None) -> None:
    output = seed()

    assert sorted(Endpoint.objects.values_list("url", flat=True)) == sorted(
        f"http://web:8000/demo/receiver/{mode}/" for mode in MODES
    )
    admin = User.objects.get(username="demo")
    assert admin.is_staff and admin.is_superuser
    assert admin.check_password(printed(output, "Password:"))
    assert printed(output, "API token:") == Token.objects.get(user=admin).key
    assert "http://127.0.0.1:8000/admin/" in output


def test_a_second_seed_creates_and_prints_nothing_new(demo_mode: None, db: None) -> None:
    first = seed()
    password_hash = User.objects.get().password

    second = seed()

    assert (Endpoint.objects.count(), User.objects.count(), Token.objects.count()) == (3, 1, 1)
    assert User.objects.get().password == password_hash
    assert printed(first, "Password:") not in second
    assert Token.objects.get().key not in second
    assert "already exists" in second
    assert "changepassword demo" in second


def test_the_printed_curl_reaches_all_three_endpoints(
    demo_mode: None, client: Client, db: None
) -> None:
    words = curl_of(seed("--base-url", "http://127.0.0.1:18000"))

    url = next(word for word in words if word.startswith("http"))
    headers = dict(words[i + 1].split(": ", 1) for i, word in enumerate(words) if word == "-H")
    response = client.post(
        url.removeprefix("http://127.0.0.1:18000"),
        words[words.index("-d") + 1],
        content_type=headers.pop("Content-Type"),
        headers=headers,
    )

    assert response.status_code == 201
    assert Delivery.objects.count() == 3
