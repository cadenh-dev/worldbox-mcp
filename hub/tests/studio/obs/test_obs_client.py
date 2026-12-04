"""The obsws-python adapter: URL parsing, the password, and redaction."""

from __future__ import annotations

import logging
import sys
import types

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.obs import ObsConnectionError, ObsRequestError, ObsWebsocketClient
from aigod.studio.obs.client import REDACTED, _scrub, parse_ws_url, read_password


def test_parse_ws_url_defaults_to_the_obs_port() -> None:
    assert parse_ws_url("ws://127.0.0.1") == ("127.0.0.1", 4455)


def test_parse_ws_url_keeps_an_explicit_port() -> None:
    assert parse_ws_url("ws://192.168.1.5:4460") == ("192.168.1.5", 4460)


def test_parse_ws_url_rejects_a_non_websocket_url() -> None:
    with pytest.raises(HubError) as caught:
        parse_ws_url("http://127.0.0.1:4455")

    assert caught.value.code is HubErrorCode.BAD_ARGS


def test_parse_ws_url_rejects_a_url_without_a_host() -> None:
    with pytest.raises(HubError) as caught:
        parse_ws_url("ws:///scene")

    assert caught.value.code is HubErrorCode.BAD_ARGS


def test_parse_ws_url_warns_that_wss_is_not_encrypted(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        assert parse_ws_url("wss://127.0.0.1:4455") == ("127.0.0.1", 4455)

    assert "without TLS" in caplog.text


def test_read_password_reads_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "AIGOD_P02_OBS_PASSWORD"
    monkeypatch.setenv(name, "from-the-environment")

    assert read_password(name) == "from-the-environment"


def test_read_password_logs_only_the_variable_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    name = "AIGOD_P02_OBS_PASSWORD"
    monkeypatch.delenv(name, raising=False)

    with caplog.at_level(logging.INFO):
        assert read_password(name) == ""

    assert name in caplog.text


def test_scrub_hides_the_password() -> None:
    assert _scrub("auth failed for hunter2", "hunter2") == f"auth failed for {REDACTED}"


def test_scrub_leaves_text_without_the_password() -> None:
    assert _scrub("connection refused", "hunter2") == "connection refused"


def test_missing_extra_is_a_connection_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "obsws_python", None)
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")

    with pytest.raises(ObsConnectionError) as caught:
        client.connect()

    assert "obs extra is not installed" in str(caught.value)


def test_connect_error_and_sdk_logs_never_expose_the_password(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "hunter2-do-not-log"
    monkeypatch.setenv("AIGOD_P02_OBS_PASSWORD", secret)

    class Refusing:
        def __init__(self, **kwargs: object) -> None:
            logging.getLogger("obsws_python.baseclient.ObsClient").info(
                "Connecting with password=%s", kwargs["password"]
            )
            raise RuntimeError(f"authentication failed for {kwargs['password']}")

    module = types.ModuleType("obsws_python")
    module.ReqClient = Refusing  # type: ignore[attr-defined]
    module.EventClient = Refusing  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "obsws_python", module)
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")

    with caplog.at_level(logging.INFO), pytest.raises(ObsConnectionError) as caught:
        client.connect()

    assert secret not in caplog.text
    assert secret not in str(caught.value)
    assert REDACTED in str(caught.value)
    # The library's own message would carry the password: it must not be chained.
    assert caught.value.__cause__ is None


def test_request_before_connect_is_a_connection_error() -> None:
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")

    with pytest.raises(ObsConnectionError):
        client.request("GetVersion")


def test_close_without_connect_does_nothing() -> None:
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")

    client.close()


@pytest.mark.parametrize("code", [None, True, "600", 600])
def test_request_uses_an_integer_status_to_distinguish_obs_errors(
    monkeypatch: pytest.MonkeyPatch, code: object
) -> None:
    secret = "test-password"
    monkeypatch.setenv("AIGOD_P02_OBS_PASSWORD", secret)

    class Failure(Exception):
        pass

    class RequestClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        def send(self, name: str, data: object) -> None:
            exc = Failure(f"failed with {secret}")
            exc.code = code  # type: ignore[attr-defined]
            raise exc

    fake_library = types.SimpleNamespace(
        ReqClient=RequestClient,
        EventClient=lambda **kwargs: types.SimpleNamespace(),
    )
    monkeypatch.setitem(sys.modules, "obsws_python", fake_library)
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")
    client.connect()

    expected = ObsRequestError if code == 600 else ObsConnectionError
    with pytest.raises(expected) as caught:
        client.request("SetCurrentProgramScene")

    assert secret not in str(caught.value)
    assert REDACTED in str(caught.value)
    if isinstance(caught.value, ObsRequestError):
        assert caught.value.code == 600


def test_connect_closes_request_client_if_event_client_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed = []
    events = types.SimpleNamespace()

    def request_client(**kwargs: object) -> types.SimpleNamespace:
        return types.SimpleNamespace(disconnect=lambda: closed.append("requests"))

    def refuse(**kwargs: object) -> None:
        raise OSError("event socket refused")

    fake_library = types.SimpleNamespace(ReqClient=request_client, EventClient=refuse)
    monkeypatch.setitem(sys.modules, "obsws_python", fake_library)
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")

    with pytest.raises(ObsConnectionError, match="event socket refused"):
        client.connect()
    assert closed == ["requests"]
    with pytest.raises(ObsConnectionError, match="not connected"):
        client.request("GetVersion")

    fake_library.EventClient = lambda **kwargs: events
    client.connect()
    assert callable(events.on_record_state_changed)


def test_connect_replaces_both_clients_and_attaches_the_new_event_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[types.SimpleNamespace] = []
    events: list[types.SimpleNamespace] = []

    def make_client(clients: list[types.SimpleNamespace]) -> types.SimpleNamespace:
        client = types.SimpleNamespace(closed=False)

        def disconnect() -> None:
            client.closed = True

        client.disconnect = disconnect
        clients.append(client)
        return client

    fake_library = types.SimpleNamespace(
        ReqClient=lambda **kwargs: make_client(requests),
        EventClient=lambda **kwargs: make_client(events),
    )
    monkeypatch.setitem(sys.modules, "obsws_python", fake_library)
    client = ObsWebsocketClient("ws://127.0.0.1:4455", password_env="AIGOD_P02_OBS_PASSWORD")
    received = []
    client.on_event(lambda name, data: received.append((name, data)))

    client.connect()
    client.connect()
    events[1].on_record_state_changed({"outputActive": True})
    client.close()

    assert len(requests) == len(events) == 2
    assert all(socket.closed for socket in requests + events)
    assert received == [("RecordStateChanged", {"outputActive": True})]
