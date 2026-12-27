import pytest

from app.security.client_ip import resolve_client_ip


def test_peer_is_used_when_no_proxy_is_trusted() -> None:
    assert resolve_client_ip("9.9.9.9", "1.2.3.4", []) == "9.9.9.9"


def test_forwarded_header_is_ignored_from_an_untrusted_peer() -> None:
    assert resolve_client_ip("9.9.9.9", "1.2.3.4", ["10.0.0.1"]) == "9.9.9.9"


def test_forwarded_client_is_used_behind_a_trusted_proxy() -> None:
    assert resolve_client_ip("10.0.0.1", "1.2.3.4", ["10.0.0.1"]) == "1.2.3.4"


def test_client_cannot_choose_its_address_with_a_spoofed_header() -> None:
    # The proxy appends the real client to whatever the client sent. The rightmost untrusted
    # hop is the one the proxy saw, so the spoofed leftmost value is ignored.
    spoofed = "5.5.5.5, 1.2.3.4"
    assert resolve_client_ip("10.0.0.1", spoofed, ["10.0.0.1"]) == "1.2.3.4"


def test_chained_trusted_proxies_are_skipped() -> None:
    chain = "1.2.3.4, 10.0.0.2"
    assert resolve_client_ip("10.0.0.1", chain, ["10.0.0.1", "10.0.0.2"]) == "1.2.3.4"


def test_trust_any_uses_the_forwarded_client() -> None:
    assert resolve_client_ip("10.0.0.1", "1.2.3.4", ["*"]) == "1.2.3.4"


@pytest.mark.parametrize("header", [None, "", " , "])
def test_empty_header_falls_back_to_peer(header: str | None) -> None:
    assert resolve_client_ip("10.0.0.1", header, ["10.0.0.1"]) == "10.0.0.1"
