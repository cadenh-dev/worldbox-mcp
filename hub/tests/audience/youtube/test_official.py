"""Tests for the official YouTube Data API v3 live chat polling source."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from aigod.audience.common import ChatMessage
from aigod.audience.youtube.official import OfficialYouTubeSource

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SECRET_API_KEY = "AIzaSySecretKeyNeverLog12345"


def _load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


async def test_official_first_page_skipped_second_yielded_deduped_and_interval_floor() -> None:
    videos_live = _load_fixture("videos_live.json")
    page1 = _load_fixture("messages_page1.json")
    page2 = _load_fixture("messages_page2.json")
    page3 = {
        "pollingIntervalMillis": 3000,
        "nextPageToken": "page-token-4",
        "items": [
            {
                "id": "msg-new-2",  # repeat across pages
                "snippet": {"displayMessage": "Hail Ignis!"},
                "authorDetails": {"channelId": "UCviewer0002", "displayName": "YtViewerTwo"},
            },
            {
                "id": "msg-new-3",
                "snippet": {"displayMessage": "Final message"},
                "authorDetails": {"channelId": "UCviewer0003", "displayName": "YtViewerThree"},
            },
        ],
    }

    requests: list[httpx.Request] = []
    msg_responses = [page1, page2, page3]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/videos"):
            return httpx.Response(200, json=videos_live)
        if request.url.path.endswith("/liveChat/messages"):
            payload = msg_responses.pop(0)
            return httpx.Response(200, json=payload)
        raise AssertionError(f"unexpected path: {request.url}")

    sleeps: list[float] = []
    source: OfficialYouTubeSource

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            await source.aclose()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = OfficialYouTubeSource(
        "dQw4w9WgXcQ",
        SECRET_API_KEY,
        poll_interval_s=3.0,  # below 5s floor: must clamp to 5.0
        client=client,
        sleep=fake_sleep,
    )

    yielded: list[ChatMessage] = [msg async for msg in source.stream()]

    # Verify /videos and /liveChat/messages URLs and pageToken progression.
    assert requests[0].url.path == "/youtube/v3/videos"
    assert requests[0].url.params["id"] == "dQw4w9WgXcQ"
    assert requests[0].url.params["part"] == "liveStreamingDetails"
    assert requests[0].url.params["key"] == SECRET_API_KEY

    chat_id = videos_live["items"][0]["liveStreamingDetails"]["activeLiveChatId"]
    assert requests[1].url.path == "/youtube/v3/liveChat/messages"
    assert requests[1].url.params["liveChatId"] == chat_id
    assert "pageToken" not in requests[1].url.params

    assert requests[2].url.params["pageToken"] == "page-token-2"
    assert requests[3].url.params["pageToken"] == "page-token-3"

    # Page 1 messages skipped; duplicate msg-new-1 and msg-new-2 yielded once.
    assert yielded == [
        ChatMessage(platform="youtube", user="YtViewerOne", user_id="UCviewer0001", text="!vote 1"),
        ChatMessage(
            platform="youtube", user="YtViewerTwo", user_id="UCviewer0002", text="Hail Ignis!"
        ),
        ChatMessage(
            platform="youtube",
            user="YtViewerThree",
            user_id="UCviewer0003",
            text="Final message",
        ),
    ]

    # page1 had 2000ms -> floored to 5.0; page2 had 8000ms -> 8.0; page3 had 3000ms -> 5.0.
    assert sleeps == [5.0, 8.0, 5.0]


async def test_official_dedupe_is_bounded_at_2000() -> None:
    videos_live = _load_fixture("videos_live.json")
    page1 = {"pollingIntervalMillis": 5000, "nextPageToken": "tok-2", "items": []}
    page2_items = [
        {
            "id": f"id-{idx}",
            "snippet": {"displayMessage": f"msg {idx}"},
            "authorDetails": {"channelId": f"UC{idx}", "displayName": f"User{idx}"},
        }
        for idx in range(2005)
    ]
    page2 = {"pollingIntervalMillis": 5000, "nextPageToken": "tok-3", "items": page2_items}

    responses = [
        httpx.Response(200, json=videos_live),
        httpx.Response(200, json=page1),
        httpx.Response(200, json=page2),
    ]
    source: OfficialYouTubeSource

    async def fake_sleep(seconds: float) -> None:
        if len(responses) == 0:
            await source.aclose()

    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: responses.pop(0)))
    source = OfficialYouTubeSource("dQw4w9WgXcQ", SECRET_API_KEY, client=client, sleep=fake_sleep)

    yielded = [msg async for msg in source.stream()]
    assert len(yielded) == 2005
    assert len(source._seen_ids) == 2000
    assert "id-0" not in source._seen_ids
    assert "id-2004" in source._seen_ids


@pytest.mark.parametrize(
    ("status_code", "fixture_name"),
    [
        (403, "error_quota_403.json"),
        (404, "error_not_found_404.json"),
    ],
)
async def test_official_403_and_404_stop_after_one_request(
    status_code: int,
    fixture_name: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    error_payload = _load_fixture(fixture_name)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, json=error_payload)

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = OfficialYouTubeSource("dQw4w9WgXcQ", SECRET_API_KEY, client=client, sleep=fake_sleep)

    yielded = [msg async for msg in source.stream()]
    assert yielded == []
    assert calls == 1
    assert sleeps == []
    assert str(status_code) in caplog.text
    assert SECRET_API_KEY not in caplog.text
    await source.aclose()


async def test_official_403_on_messages_stops_without_retry() -> None:
    videos_live = _load_fixture("videos_live.json")
    quota_err = _load_fixture("error_quota_403.json")
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/videos"):
            return httpx.Response(200, json=videos_live)
        return httpx.Response(403, json=quota_err)

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = OfficialYouTubeSource("dQw4w9WgXcQ", SECRET_API_KEY, client=client, sleep=fake_sleep)
    yielded = [msg async for msg in source.stream()]

    assert yielded == []
    assert paths == ["/youtube/v3/videos", "/youtube/v3/liveChat/messages"]
    assert sleeps == []
    await source.aclose()


async def test_official_503_backoff_sequence_capped_at_120() -> None:
    videos_live = _load_fixture("videos_live.json")
    page1 = _load_fixture("messages_page1.json")
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if request.url.path.endswith("/videos"):
            return httpx.Response(200, json=videos_live)
        if calls <= 7:
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        return httpx.Response(200, json=page1)

    sleeps: list[float] = []
    source: OfficialYouTubeSource

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 7:
            await source.aclose()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = OfficialYouTubeSource("dQw4w9WgXcQ", SECRET_API_KEY, client=client, sleep=fake_sleep)

    yielded = [msg async for msg in source.stream()]
    assert yielded == []
    # 6 consecutive 503s -> 10, 20, 40, 80, 120, 120, then 200 -> 5.0 poll wait.
    assert sleeps == [10.0, 20.0, 40.0, 80.0, 120.0, 120.0, 5.0]


async def test_official_not_live_stream_stops_with_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    not_live = _load_fixture("videos_not_live.json")

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=not_live))
    )
    source = OfficialYouTubeSource("dQw4w9WgXcQ", SECRET_API_KEY, client=client)

    yielded = [msg async for msg in source.stream()]
    assert yielded == []
    assert "activeLiveChatId" in caplog.text
    assert SECRET_API_KEY not in caplog.text
    await source.aclose()


async def test_official_key_redacted_in_logs_exceptions_and_repr(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    videos_live = _load_fixture("videos_live.json")
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError(f"failed GET {request.url}", request=request)
        if calls == 2:
            return httpx.Response(200, json=videos_live)
        return httpx.Response(
            403,
            json={"error": {"errors": [{"reason": f"bad key {SECRET_API_KEY}"}]}},
        )

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = OfficialYouTubeSource("dQw4w9WgXcQ", SECRET_API_KEY, client=client, sleep=fake_sleep)

    assert SECRET_API_KEY not in repr(source)
    assert SECRET_API_KEY not in str(source)
    assert "key=<redacted>" in repr(source)

    yielded = [msg async for msg in source.stream()]
    assert yielded == []
    assert sleeps == [10.0]
    assert SECRET_API_KEY not in caplog.text
    assert "key=<redacted>" in caplog.text
    await source.aclose()


def test_httpx_request_log_is_redacted_and_filter_installed_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging as _logging

    import httpx as _httpx

    from aigod.audience.youtube.official import KeyRedactionFilter, install_httpx_redaction

    install_httpx_redaction()
    install_httpx_redaction()
    httpx_logger = _logging.getLogger("httpx")
    filters = [f for f in httpx_logger.filters if isinstance(f, KeyRedactionFilter)]
    assert len(filters) == 1
    url = _httpx.URL(f"https://www.googleapis.com/youtube/v3/videos?id=x&key={SECRET_API_KEY}")
    with caplog.at_level(_logging.INFO, logger="httpx"):
        httpx_logger.info('HTTP Request: %s %s "%s"', "GET", url, "HTTP/1.1 200 OK")
    assert SECRET_API_KEY not in caplog.text
    assert "key=<redacted>" in caplog.text
