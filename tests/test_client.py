"""Checks for the client's own error handling.

These tests do not call JSONPlaceholder. They use a fake transport so a
timeout or a bad body can be exercised without the network. They are not
marked live.
"""

from __future__ import annotations

import pytest
import requests
import responses

from apitests.client import DEFAULT_BASE_URL, ApiError, JsonPlaceholderClient


def test_timeout_raises_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A timed-out request raises ApiError and still uses the configured timeout."""
    seen: dict[str, object] = {}

    # The stand-in has to accept the same arguments as Session.request.
    def raise_timeout(self, method, url, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        raise requests.Timeout("timed out")

    monkeypatch.setattr(requests.Session, "request", raise_timeout)
    with JsonPlaceholderClient(timeout=2) as client:
        with pytest.raises(ApiError, match="timed out") as caught:
            client.get("/posts")
    assert caught.value.status_code is None
    assert seen["timeout"] == 2


def test_connection_error_raises_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A connection failure raises ApiError instead of a raw requests exception."""

    def raise_connection(self, method, url, **kwargs):
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(requests.Session, "request", raise_connection)
    with JsonPlaceholderClient() as client:
        with pytest.raises(ApiError, match="network down"):
            client.get("/posts")


def test_non_json_body_raises_api_error() -> None:
    """An HTTP 200 whose body is not JSON raises ApiError."""
    url = f"{DEFAULT_BASE_URL}/posts"
    with responses.RequestsMock() as mocked:
        mocked.add(responses.GET, url, body="<html></html>", status=200, content_type="text/html")
        with JsonPlaceholderClient() as client:
            with pytest.raises(ApiError, match="could not be decoded as JSON") as caught:
                client.get("/posts")
    assert caught.value.status_code == 200


def test_json_nesting_limit_raises_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A decoder rejection preserves the error contract on every interpreter."""
    response = requests.Response()
    response.status_code = 503
    response.url = f"{DEFAULT_BASE_URL}/posts"
    response.request = requests.Request("GET", response.url).prepare()
    response._content = b"[0]"
    rejection = RecursionError("fictional decoder rejection details")

    def reject_json():
        raise rejection

    monkeypatch.setattr(response, "json", reject_json)
    with JsonPlaceholderClient() as client:
        monkeypatch.setattr(client._session, "request", lambda *args, **kwargs: response)
        with pytest.raises(ApiError) as caught:
            client.get("/posts")
    assert caught.value.status_code == 503
    assert caught.value.__cause__ is rejection
    assert str(rejection) not in str(caught.value)
    assert "[0]" not in str(caught.value)


def test_native_nested_json_preserves_decoder_behavior() -> None:
    """Native decoders may accept this bounded sample or reject its depth."""
    url = f"{DEFAULT_BASE_URL}/posts"
    body = "[" * 3000 + "0" + "]" * 3000
    probe = requests.Response()
    probe._content = body.encode("utf-8")
    try:
        probe.json()
    except RecursionError:
        rejected = True
    else:
        rejected = False
    with responses.RequestsMock() as mocked:
        mocked.add(responses.GET, url, body=body, status=503, content_type="application/json")
        with JsonPlaceholderClient() as client:
            if rejected:
                with pytest.raises(ApiError) as caught:
                    client.get("/posts")
                assert caught.value.status_code == 503
                assert body not in str(caught.value)
            else:
                response = client.get("/posts")
                assert response.status_code == 503
                value = response.body
                for _ in range(3000):
                    assert isinstance(value, list) and len(value) == 1
                    value = value[0]
                assert value == 0


def test_base_url_and_path_join_cleanly() -> None:
    """Extra slashes on the base URL or the path still produce one correct URL."""
    with responses.RequestsMock() as mocked:
        mocked.add(responses.GET, "https://example.test/posts/1", json={"ok": True}, status=200)
        with JsonPlaceholderClient(base_url="https://example.test/") as client:
            response = client.get("/posts/1")
    assert response.status_code == 200
    assert response.body == {"ok": True}
