import socket

import pytest
from pytest_django import Settings

from webhooks import targets
from webhooks.targets import UnsafeTarget, resolve, validate_url


def answer_lookups(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    def getaddrinfo(host: str, port: int, *, type: int) -> list[tuple[object, ...]]:
        return [(0, type, 0, "", (address, port)) for address in addresses]

    monkeypatch.setattr(targets, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "url",
    ["https://example.com/hook", "HTTPS://example.com", "https://web:8443/hook?a=1"],
)
def test_https_url_with_a_host_is_valid(url: str) -> None:
    validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "example.com/hook",
        "https://",
        "https:///hook",
        "https://:443",
        "ftp://example.com",
        "http://example.com",
        "https://user@example.com",
        "https://:password@example.com",
        "https://@example.com",
        "https://example.com:99999",
        "https://example.com:port",
        "https://[not-an-address]",
        "https://exa mple.com",
        "https://example.com/a\nb",
    ],
)
def test_other_shapes_are_unsafe(url: str) -> None:
    with pytest.raises(UnsafeTarget):
        validate_url(url)


@pytest.mark.parametrize("url", ["http://web:8000/hook", "http://WEB/hook", "https://web/hook"])
def test_trusted_host_is_matched_case_insensitively(url: str, settings: Settings) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["Web"]

    validate_url(url)


@pytest.mark.parametrize(
    "url", ["http://web.example.com", "http://notweb", "http://user@web", "ftp://web"]
)
def test_trust_covers_only_http_to_the_exact_host(url: str, settings: Settings) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["web"]

    with pytest.raises(UnsafeTarget):
        validate_url(url)


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700::1111"])
def test_public_address_is_returned(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    answer_lookups(monkeypatch, address)

    assert resolve("example.com", 443) == address


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "fc00::1",
        "fd00:ec2::254",
        "fe80::1",
        "fec0::1",
        "ff0e::1",
        "2001:db8::1",
        # IPv4 inside IPv6: mapped, compatible, NAT64, 6to4 and Teredo.
        "::ffff:127.0.0.1",
        "::7f00:1",
        "64:ff9b::7f00:1",
        "64:ff9b:1::7f00:1",
        "2002:7f00:1::",
        "2001:0:7f00:1::",
        # Scoped to one interface.
        "fe80::1%eth0",
        "2606:4700::1111%eth0",
    ],
)
def test_host_with_any_other_address_is_unsafe(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for addresses in ([address], ["8.8.8.8", address], [address, "8.8.8.8"]):
        answer_lookups(monkeypatch, *addresses)

        with pytest.raises(UnsafeTarget) as caught:
            resolve("internal.example", 443)

        # API users read this text, and it must not map the internal network for them.
        assert "internal.example" in str(caught.value)
        assert address not in str(caught.value)


def test_ipv4_is_preferred(monkeypatch: pytest.MonkeyPatch) -> None:
    answer_lookups(monkeypatch, "2606:4700::1111", "8.8.8.8", "1.1.1.1")

    assert resolve("example.com", 443) == "8.8.8.8"


@pytest.mark.parametrize("host", ["127.1", "2130706433", "0x7f.1", "::ffff:127.0.0.1"])
def test_unusual_spelling_is_judged_by_its_address(
    host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real resolver reads these as numbers, without a DNS query.
    monkeypatch.setattr(targets, "getaddrinfo", socket.getaddrinfo)

    with pytest.raises(UnsafeTarget):
        resolve(host, 443)


def test_failed_lookup_is_not_an_unsafe_target(monkeypatch: pytest.MonkeyPatch) -> None:
    def getaddrinfo(host: str, port: int, *, type: int) -> list[tuple[object, ...]]:
        raise socket.gaierror(socket.EAI_NONAME, "unknown name")

    monkeypatch.setattr(targets, "getaddrinfo", getaddrinfo)

    with pytest.raises(socket.gaierror):
        resolve("missing.example", 443)
