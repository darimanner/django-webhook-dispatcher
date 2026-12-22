import gzip
import json
import logging
import socket
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import httpx
import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone
from pytest_django import Settings

from webhooks import sender, targets
from webhooks.models import Delivery, Endpoint, Event
from webhooks.sender import ERROR_LIMIT, RESPONSE_BODY_LIMIT, send
from webhooks.signing import sign


def answer(status: int = 200, body: bytes = b"", **headers: str) -> httpx.MockTransport:
    # An iterator, because httpx reads and decodes a bytes body before the client sees it.
    return httpx.MockTransport(
        lambda request: httpx.Response(status, content=iter([body]), headers=headers)
    )


def test_request_is_signed_over_the_exact_bytes_sent(
    make_delivery: Callable[..., Delivery], make_event: Callable[..., Event]
) -> None:
    payload = {"name": "Żółć 🚚"}
    delivery = make_delivery(event=make_event(payload=payload))
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204, content=iter([]))

    before = timezone.now()
    result = send(delivery, transport=httpx.MockTransport(receive))

    [request] = requests
    event = delivery.event
    assert request.method == "POST"
    assert request.url == "https://8.8.8.8/hook"
    assert request.headers["host"] == "example.com"
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content) == {
        "type": event.type,
        "timestamp": event.created_at.isoformat(),
        "data": payload,
    }
    assert request.headers["webhook-id"] == str(event.pk)
    timestamp = int(request.headers["webhook-timestamp"])
    assert timestamp == int(result.started_at.timestamp())
    assert before <= result.started_at <= timezone.now()
    assert request.headers["webhook-signature"] == sign(
        delivery.endpoint.secret, str(event.pk), timestamp, request.content
    )


@pytest.mark.parametrize(
    ("status", "ok"), [(200, True), (204, True), (302, False), (404, False), (500, False)]
)
def test_only_2xx_is_a_success(
    make_delivery: Callable[..., Delivery], status: int, ok: bool
) -> None:
    result = send(make_delivery(), transport=answer(status, b"hello"))

    assert result.ok is ok
    assert result.response_status == status
    assert result.response_body == "hello"
    assert result.error == ""


@pytest.mark.parametrize("location", ["https://other.example/hook", "https://bad:port/"])
def test_redirect_is_never_followed(make_delivery: Callable[..., Delivery], location: str) -> None:
    hosts: list[str] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        hosts.append(request.headers["host"])
        return httpx.Response(302, content=iter([]), headers={"location": location})

    result = send(make_delivery(), transport=httpx.MockTransport(redirect))

    assert not result.ok
    assert hosts == ["example.com"]


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectTimeout("too slow"),
        httpx.ReadTimeout("too slow"),
        httpx.ConnectError("certificate verify failed"),
        httpx.RemoteProtocolError("not http"),
        httpx.InvalidURL("bad host"),
    ],
)
def test_delivery_failure_is_a_result(
    make_delivery: Callable[..., Delivery], error: Exception
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise error

    result = send(make_delivery(), transport=httpx.MockTransport(fail))

    assert not result.ok
    assert result.response_status is None
    assert result.response_body == ""
    assert result.error == f"{type(error).__name__}: {error}"


def test_error_text_is_bounded(make_delivery: Callable[..., Delivery]) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("illegal header line: " + "x" * 70_000)

    result = send(make_delivery(), transport=httpx.MockTransport(fail))

    assert len(result.error) == ERROR_LIMIT


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:99999/hook",
        "ftp://example.com/hook",
        # The resolver refuses this label with a UnicodeError, not an OSError.
        f"https://{'a' * 64}.example.com/hook",
    ],
)
def test_unusable_url_is_a_result(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    # The real resolver, which refuses the long label before any DNS query.
    monkeypatch.setattr(targets, "getaddrinfo", socket.getaddrinfo)

    result = send(make_delivery(endpoint=make_endpoint(url=url)))

    assert result.response_status is None
    assert result.error


@pytest.mark.parametrize(
    ("url", "host_header", "name", "port"),
    [
        ("https://example.com/hook?a=1", "example.com", "example.com", 443),
        ("https://example.com:443/hook", "example.com", "example.com", 443),
        ("https://EXAMPLE.com:8443/hook", "example.com:8443", "example.com", 8443),
        ("https://b\u00fccher.example/hook", "xn--bcher-kva.example", "xn--bcher-kva.example", 443),
    ],
)
def test_request_goes_to_the_checked_address_under_the_original_name(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    lookups: list[tuple[str, int]],
    url: str,
    host_header: str,
    name: str,
    port: int,
) -> None:
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=iter([]))

    result = send(
        make_delivery(endpoint=make_endpoint(url=url)), transport=httpx.MockTransport(receive)
    )

    assert result.ok
    [request] = requests
    assert request.url.host == "8.8.8.8"
    assert request.url.raw_path == httpx.URL(url).raw_path
    assert (request.url.port or 443) == port
    assert request.headers.get_list("host") == [host_header]
    # The certificate is verified against this name.
    assert request.extensions["sni_hostname"] == name
    # One lookup, of the same name: a second one could get another answer.
    assert lookups == [(name, port)]


def test_trailing_dot_is_not_part_of_the_certificate_name(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    lookups: list[tuple[str, int]],
) -> None:
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=iter([]))

    endpoint = make_endpoint(url="https://example.com./hook")
    send(make_delivery(endpoint=endpoint), transport=httpx.MockTransport(receive))

    [request] = requests
    assert request.extensions["sni_hostname"] == "example.com"
    assert request.headers["host"] == "example.com."
    assert request.url.host == "8.8.8.8"
    assert lookups == [("example.com.", 443)]


def test_ipv6_address_is_bracketed(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        targets, "getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("2606:4700::1111", 443))]
    )
    urls: list[str] = []

    def receive(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, content=iter([]))

    send(make_delivery(), transport=httpx.MockTransport(receive))

    assert urls == ["https://[2606:4700::1111]/hook"]


def refuse_to_send(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"sent to {request.url}")


def test_unsafe_address_is_a_failed_attempt_that_does_not_name_it(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        targets, "getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("10.1.2.3", 443))]
    )

    result = send(make_delivery(), transport=httpx.MockTransport(refuse_to_send))

    assert result.response_status is None
    assert result.error.startswith("UnsafeTarget: example.com ")
    assert "10.1.2.3" not in result.error


def test_failed_lookup_is_a_failed_attempt(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    def getaddrinfo(*args: object, **kwargs: object) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "unknown name")

    monkeypatch.setattr(targets, "getaddrinfo", getaddrinfo)

    result = send(make_delivery(), transport=httpx.MockTransport(refuse_to_send))

    assert result.response_status is None
    assert "unknown name" in result.error


def test_stored_url_is_validated_again(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    lookups: list[tuple[str, int]],
) -> None:
    # Such a row may come from the shell, or from a time when its host was trusted.
    endpoint = make_endpoint(url="http://web/hook")

    result = send(make_delivery(endpoint=endpoint), transport=httpx.MockTransport(refuse_to_send))

    assert result.error == "UnsafeTarget: The URL must use https."
    assert lookups == []


@pytest.mark.parametrize("url", ["http://web:8000/hook", "https://WEB/hook"])
def test_trusted_host_is_called_by_name(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    lookups: list[tuple[str, int]],
    settings: Settings,
    url: str,
) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["Web"]
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=iter([]))

    result = send(
        make_delivery(endpoint=make_endpoint(url=url)), transport=httpx.MockTransport(receive)
    )

    assert result.ok
    assert requests[0].url == httpx.URL(url)
    assert "sni_hostname" not in requests[0].extensions
    assert lookups == []


def test_programming_error_is_not_hidden(make_delivery: Callable[..., Delivery]) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise TypeError("bug")

    with pytest.raises(TypeError):
        send(make_delivery(), transport=httpx.MockTransport(fail))


def test_reading_stops_at_the_limit(make_delivery: Callable[..., Delivery]) -> None:
    chunks_read = 0

    def body() -> Iterator[bytes]:
        nonlocal chunks_read
        for _ in range(10):
            chunks_read += 1
            yield b"x" * 512

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body()))
    result = send(make_delivery(), transport=transport)

    assert result.ok
    assert result.response_body == "x" * RESPONSE_BODY_LIMIT
    assert chunks_read == 2


# The second one is how the task's soft time limit arrives: raised from wherever the code is.
@pytest.mark.parametrize("error", [httpx.ReadError("reset"), SoftTimeLimitExceeded()])
def test_body_that_breaks_off_keeps_the_status(
    make_delivery: Callable[..., Delivery], error: Exception
) -> None:
    def body() -> Iterator[bytes]:
        yield b"partial"
        raise error

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body()))
    result = send(make_delivery(), transport=transport)

    assert result.ok
    assert result.response_status == 200
    assert result.response_body == "partial"
    assert result.error == f"{type(error).__name__}: {error}"


def test_dripping_body_is_cut_off(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sender, "REQUEST_TIMEOUT", 0.1)

    def body() -> Iterator[bytes]:
        for _ in range(100):
            time.sleep(0.02)
            yield b"."

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body()))
    result = send(make_delivery(), transport=transport)

    assert result.ok
    assert result.error == ""
    assert 1 <= len(result.response_body) <= 6


def test_binary_body_is_stored_without_nul(make_delivery: Callable[..., Delivery]) -> None:
    result = send(make_delivery(), transport=answer(200, b"\xff\x00ok"))

    assert "\x00" not in result.response_body
    assert result.response_body.endswith("ok")


def test_compressed_body_is_not_expanded(make_delivery: Callable[..., Delivery]) -> None:
    bomb = gzip.compress(b"x" * 1_000_000)
    encodings: list[str] = []

    def receive(request: httpx.Request) -> httpx.Response:
        encodings.append(request.headers["accept-encoding"])
        return httpx.Response(200, content=iter([bomb]), headers={"content-encoding": "gzip"})

    result = send(make_delivery(), transport=httpx.MockTransport(receive))

    assert encodings == ["identity"]
    assert "xxx" not in result.response_body


def test_proxy_environment_is_ignored_and_the_url_is_not_logged(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    settings: Settings,
) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["127.0.0.1"]

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"direct")

        def log_message(self, format: str, *args: object) -> None:
            pass

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    caplog.set_level(logging.DEBUG)
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        # Without it a request that never arrives would block the run instead of failing it.
        server.timeout = 5
        thread = Thread(target=server.handle_request)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/hook?token=hunter2"
        endpoint = make_endpoint(url=url)
        result = send(make_delivery(endpoint=endpoint))
        thread.join(timeout=10)

    assert result.response_body == "direct"
    assert "hunter2" not in caplog.text
    assert endpoint.secret not in caplog.text
