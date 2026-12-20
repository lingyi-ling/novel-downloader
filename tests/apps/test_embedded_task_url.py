#!/usr/bin/env python3
"""
tests.apps.test_embedded_task_url
---------------------------------

Contract tests for ``POST /api/v1/tasks`` accepting a book page ``url`` on the
Android embedded engine, compared against the REST app built by
:func:`novel_downloader.apps.api.create_app`.

Both transports are driven with the same payloads and the same recording task
manager, so every status code and error body must match field for field:
``detail`` plus the ``errors`` list for schema failures, and the fixed
``detail`` for a URL the resolver cannot map to a site/book id.
"""

from __future__ import annotations

import http.client
import json
import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from novel_downloader.apps.api import create_app
from novel_downloader.apps.api.constants import MSG_TASK_URL_UNRESOLVED
from novel_downloader.apps.api.routes import get_manager
from novel_downloader.apps.core.models import DownloadTask
from novel_downloader.apps.embedded import server as eserver
from novel_downloader.infra import book_url_resolver

API = "/api/v1"
QIDIAN_URL = "https://www.qidian.com/book/1234567890/"
CHAPTER_URL = "https://www.b520.cc/8_8187/3899831.html"
UNKNOWN_URL = "https://unknown.example/book/42"
CHAPTER_ONLY_URL = "https://fanqienovel.com/reader/123456"


class RecordingManager:
    """In-memory manager recording every queued task."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.pending: list[DownloadTask] = []

    async def add_task(self, *, title: str, site: str, book_id: str) -> DownloadTask:
        self.calls.append({"title": title, "site": site, "book_id": book_id})
        task = DownloadTask(title=title, site=site, book_id=book_id)
        self.pending.append(task)
        return task

    async def cancel_task(self, task_id: str) -> bool:
        return False

    def snapshot(self) -> dict[str, list[DownloadTask]]:
        return {"pending": list(self.pending), "running": [], "completed": []}

    async def close(self) -> None:
        return None


@pytest.fixture()
def parity_servers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """Start the embedded engine and a REST app over one recording manager."""
    home = tmp_path / "embedded_home"
    home.mkdir(parents=True)
    manager = RecordingManager()
    original_cwd = os.getcwd()

    monkeypatch.setenv("NOVEL_HOME", str(home))
    monkeypatch.delenv("NOVEL_API_TOKEN", raising=False)
    monkeypatch.delenv("NOVEL_API_WEBHOOK", raising=False)
    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.add_task",
        manager.add_task,
    )
    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.cancel_task",
        manager.cancel_task,
    )
    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.snapshot",
        manager.snapshot,
    )

    application = create_app(
        token="",
        output_dir=str(tmp_path / "downloads"),
        rate_limit=None,
    )
    application.dependency_overrides[get_manager] = lambda: manager
    port = eserver.start_server(str(home), 0)
    try:
        yield SimpleNamespace(app=application, port=port, manager=manager)
    finally:
        eserver.stop_server()
        os.chdir(original_cwd)


def _embedded_call(
    port: int, payload: Any, *, raw: bytes | None = None
) -> tuple[int, Any]:
    """POST ``/api/v1/tasks`` to the embedded engine."""
    data = raw if raw is not None else json.dumps(payload).encode("utf-8")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(
        "POST",
        f"{API}/tasks",
        body=data,
        headers={"Content-Type": "application/json"},
    )
    response = connection.getresponse()
    body = response.read()
    status = response.status
    connection.close()
    return status, json.loads(body.decode("utf-8"))


async def _rest_call(
    application: Any, payload: Any, *, raw: bytes | None = None
) -> tuple[int, Any]:
    """POST ``/api/v1/tasks`` to the REST app."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://testserver",
    ) as client:
        if raw is not None:
            response = await client.post(
                f"{API}/tasks",
                content=raw,
                headers={"Content-Type": "application/json"},
            )
        else:
            response = await client.post(f"{API}/tasks", json=payload)
    return response.status_code, response.json()


async def _call_both(
    servers: SimpleNamespace, payload: Any, *, raw: bytes | None = None
) -> tuple[tuple[int, Any], tuple[int, Any]]:
    rest = await _rest_call(servers.app, payload, raw=raw)
    embedded = _embedded_call(servers.port, payload, raw=raw)
    return rest, embedded


def _assert_success_parity(
    rest: tuple[int, Any], embedded: tuple[int, Any]
) -> dict[str, Any]:
    rest_status, rest_body = rest
    emb_status, emb_body = embedded
    assert rest_status == emb_status == 200, (rest, embedded)
    assert set(emb_body) == set(rest_body)
    for field in (
        "title",
        "site",
        "book_id",
        "status",
        "chapters_done",
        "chapters_total",
        "progress",
        "error",
        "exported_paths",
        "finished_at",
        "export_stage",
    ):
        assert emb_body[field] == rest_body[field], field
    return rest_body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected_site", "expected_book_id"),
    [
        ({"url": QIDIAN_URL}, "qidian", "1234567890"),
        ({"url": f"  {QIDIAN_URL}  "}, "qidian", "1234567890"),
        ({"url": f"\ufeff{QIDIAN_URL}"}, "qidian", "1234567890"),
        ({"url": CHAPTER_URL}, "b520", "8_8187"),
        (
            {"url": QIDIAN_URL, "title": "  自定义标题  "},
            "qidian",
            "1234567890",
        ),
        (
            {"url": QIDIAN_URL, "site": None, "book_id": None},
            "qidian",
            "1234567890",
        ),
    ],
)
async def test_valid_url_matches_rest(
    parity_servers: SimpleNamespace,
    payload: dict[str, Any],
    expected_site: str,
    expected_book_id: str,
) -> None:
    rest, embedded = await _call_both(parity_servers, payload)

    body = _assert_success_parity(rest, embedded)
    assert body["site"] == expected_site
    assert body["book_id"] == expected_book_id
    assert len(parity_servers.manager.calls) == 2
    assert parity_servers.manager.calls[0] == parity_servers.manager.calls[1]
    assert parity_servers.manager.calls[0]["site"] == expected_site
    assert parity_servers.manager.calls[0]["book_id"] == expected_book_id


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [UNKNOWN_URL, CHAPTER_ONLY_URL])
async def test_unresolvable_url_matches_rest(
    parity_servers: SimpleNamespace, url: str
) -> None:
    rest, embedded = await _call_both(parity_servers, {"url": url})

    assert rest == embedded
    assert rest[0] == 422
    assert rest[1] == {"detail": MSG_TASK_URL_UNRESOLVED}
    assert parity_servers.manager.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"url": QIDIAN_URL, "site": "qidian"},
        {"url": QIDIAN_URL, "book_id": "1234567890"},
        {"url": QIDIAN_URL, "site": "qidian", "book_id": "1234567890"},
        {"url": QIDIAN_URL, "site": None, "book_id": "1234567890"},
        {"url": QIDIAN_URL, "site": "qidian", "book_id": None},
        {"url": QIDIAN_URL, "site": "", "book_id": ""},
    ],
)
async def test_mixed_url_and_identity_matches_rest(
    parity_servers: SimpleNamespace, payload: dict[str, Any]
) -> None:
    rest, embedded = await _call_both(parity_servers, payload)

    assert rest == embedded
    assert rest[0] == 422
    assert rest[1]["errors"]
    assert parity_servers.manager.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"url": "ftp://www.qidian.com/book/1/"},
        {"url": "javascript:alert(1)"},
        {"url": "file:///etc/passwd"},
        {"url": "data:text/html,<h1>x</h1>"},
        {"url": "https://"},
        {"url": "http://[::1"},
        {"url": "not a url"},
        {"url": "www.qidian.com/book/1/"},
        {"url": "//www.qidian.com/book/1/"},
        {"url": "https://www.qidian.com/book/1\x00"},
        {"url": "https://www.qidian.com/book/1\nnext"},
        {"url": "https://www.qidian.com/book/1/?q=" + "a" * 8200},
        {"url": 5},
        {"url": True},
        {"url": []},
        {"url": {}},
        {"url": ""},
        {"url": "   "},
        {"url": "\ufeff"},
        {"url": None},
        {"site": "qidian"},
        {"book_id": "1"},
        {},
    ],
)
async def test_invalid_or_missing_url_matches_rest(
    parity_servers: SimpleNamespace, payload: dict[str, Any]
) -> None:
    rest, embedded = await _call_both(parity_servers, payload)

    assert rest == embedded, (payload, rest, embedded)
    assert rest[0] == 422
    assert parity_servers.manager.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        b'{"url":"https://www.qidian.com/book/1/\\ud800"}',
        b'{"url":"\\ud800"}',
        b'{"url":"https://www.qidian.com/book/1/\\ud800","site":"qidian"}',
        b'{"url":"https://www.qidian.com/book/1/\\u0001"}',
        b'{"url":"https://www.qidian.com/book/1/\\u0001' + b"x" * 8200 + b'"}',
    ],
)
async def test_raw_json_surrogates_and_controls_match_rest(
    parity_servers: SimpleNamespace, raw: bytes
) -> None:
    rest, embedded = await _call_both(parity_servers, None, raw=raw)

    assert rest == embedded, (raw, rest, embedded)
    assert rest[0] == 422
    assert parity_servers.manager.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected_title"),
    [
        (
            {"site": "qidian", "book_id": "42"},
            "qidian (id = 42)",
        ),
        (
            {"site": "qidian", "book_id": "42", "title": "  标题  "},
            "标题",
        ),
        (
            {"site": "qidian", "book_id": "42", "url": ""},
            "qidian (id = 42)",
        ),
        (
            {"site": "qidian", "book_id": "42", "url": "   "},
            "qidian (id = 42)",
        ),
        (
            {"site": "qidian", "book_id": "42", "url": None},
            "qidian (id = 42)",
        ),
    ],
)
async def test_site_and_book_id_form_unchanged(
    parity_servers: SimpleNamespace,
    payload: dict[str, Any],
    expected_title: str,
) -> None:
    rest, embedded = await _call_both(parity_servers, payload)

    body = _assert_success_parity(rest, embedded)
    assert body["title"] == expected_title
    assert parity_servers.manager.calls[0] == parity_servers.manager.calls[1]


@pytest.mark.asyncio
async def test_resolver_prefers_resolve_book_target(
    parity_servers: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    def fake_target(url: str) -> dict[str, Any]:
        seen.append(url)
        return {"site_key": "qidian", "book_id": "99", "chapter_id": None}

    monkeypatch.setattr(
        book_url_resolver, "resolve_book_target", fake_target, raising=False
    )

    rest, embedded = await _call_both(parity_servers, {"url": QIDIAN_URL})

    body = _assert_success_parity(rest, embedded)
    assert body["book_id"] == "99"
    assert seen == [QIDIAN_URL, QIDIAN_URL]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        {"site_key": "qidian", "book_id": None},
        {"site_key": "qidian", "book_id": "a/b"},
        {"site_key": "qidian", "book_id": "CON"},
        {"site_key": "bad site", "book_id": "1"},
        None,
    ],
)
async def test_unsafe_or_incomplete_resolver_result_matches_rest(
    parity_servers: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    result: dict[str, Any] | None,
) -> None:
    monkeypatch.setattr(
        book_url_resolver,
        "resolve_book_target",
        lambda _url: result,
        raising=False,
    )

    rest, embedded = await _call_both(parity_servers, {"url": QIDIAN_URL})

    assert rest == embedded
    assert rest[0] == 422
    assert rest[1] == {"detail": MSG_TASK_URL_UNRESOLVED}
    assert parity_servers.manager.calls == []


@pytest.mark.asyncio
async def test_resolver_exception_matches_rest_without_leaking(
    parity_servers: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_url: str) -> Any:
        raise RuntimeError("secret /home/user/path")

    monkeypatch.setattr(book_url_resolver, "resolve_book_url", boom)
    monkeypatch.setattr(book_url_resolver, "resolve_book_target", None, raising=False)

    rest, embedded = await _call_both(parity_servers, {"url": QIDIAN_URL})

    assert rest == embedded
    assert rest[0] == 422
    assert rest[1] == {"detail": MSG_TASK_URL_UNRESOLVED}
    assert "secret" not in json.dumps(rest[1])
    assert parity_servers.manager.calls == []
