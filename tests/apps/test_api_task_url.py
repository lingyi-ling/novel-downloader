#!/usr/bin/env python3
"""
tests.apps.test_api_task_url
----------------------------

Contract tests for ``POST /api/v1/tasks`` accepting a book page ``url``.

The URL form resolves ``site`` and ``book_id`` through
:mod:`novel_downloader.infra.book_url_resolver` and then queues the task
exactly like the historical ``site`` + ``book_id`` form. Everything here is
offline: requests go through ``httpx.ASGITransport`` and the task manager is
replaced with a local fake.

Pinned contracts:

* a valid book URL queues one task and returns the unchanged
  ``task_to_dict`` payload (with the resolved ``site``/``book_id``);
* an unknown, chapter-only or unresolvable URL is a fixed ``422`` detail and
  queues nothing;
* ``url`` combined with ``site`` or ``book_id`` is a ``422``;
* malformed schemes, overlong URLs, control characters and surrogates are
  ``422`` at the schema boundary;
* the historical ``site`` + ``book_id`` form is unchanged;
* token auth, ``X-Request-ID`` echoing and ``Cache-Control: no-store`` still
  apply to the URL form;
* the stdlib embedded engine mirrors the same validation and resolution.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import pytest_asyncio

from novel_downloader.apps.api import create_app
from novel_downloader.apps.api.constants import MSG_TASK_URL_UNRESOLVED
from novel_downloader.apps.api.routes import get_manager
from novel_downloader.apps.core.models import DownloadTask, Status
from novel_downloader.apps.embedded import server as eserver
from novel_downloader.infra import book_url_resolver

QIDIAN_URL = "https://www.qidian.com/book/1234567890/"
CHAPTER_ONLY_URL = "https://fanqienovel.com/reader/123456"
UNKNOWN_URL = "https://example.invalid/book/42"


class FakeManager:
    """Minimal in-memory task manager recording queued requests."""

    def __init__(self) -> None:
        self.pending: list[DownloadTask] = []
        self.calls: list[dict[str, str]] = []

    async def add_task(self, *, title: str, site: str, book_id: str) -> DownloadTask:
        self.calls.append({"title": title, "site": site, "book_id": book_id})
        task = DownloadTask(title=title, site=site, book_id=book_id)
        self.pending.append(task)
        return task

    async def cancel_task(self, task_id: str) -> bool:
        return False

    def snapshot(self) -> dict[str, list[DownloadTask]]:
        return {"pending": list(self.pending), "running": [], "completed": []}


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep application state/config outside the real user profile."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("NOVEL_HOME", str(home))
    monkeypatch.delenv("NOVEL_API_TOKEN", raising=False)


@pytest.fixture
def fake_manager() -> FakeManager:
    return FakeManager()


@pytest_asyncio.fixture
async def client(
    tmp_path: Path, fake_manager: FakeManager
) -> AsyncIterator[httpx.AsyncClient]:
    application = create_app(output_dir=tmp_path / "downloads")
    application.dependency_overrides[get_manager] = lambda: fake_manager
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as http_client:
        yield http_client


@pytest_asyncio.fixture
async def auth_client(
    tmp_path: Path, fake_manager: FakeManager
) -> AsyncIterator[httpx.AsyncClient]:
    application = create_app(token="secret-token", output_dir=tmp_path / "downloads")
    application.dependency_overrides[get_manager] = lambda: fake_manager
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as http_client:
        yield http_client


def _json_bytes(payload: Any) -> bytes:
    """Encode JSON with escapes, so surrogates/controls survive the client."""
    return json.dumps(payload).encode("utf-8")


def _assert_422(response: httpx.Response) -> None:
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str)
    assert "Traceback" not in detail
    assert "Internal server error" not in detail


# ---------------------------------------------------------------------------
# URL form: success
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_valid_url_creates_task_with_resolved_identity(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    """A real extractor URL queues a task with the resolved site/book_id."""
    response = await client.post("/api/v1/tasks", json={"url": QIDIAN_URL})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["site"] == "qidian"
    assert payload["book_id"] == "1234567890"
    assert payload["title"] == "qidian (id = 1234567890)"
    assert payload["status"] == "queued"
    # The response stays the unchanged task_to_dict shape.
    assert set(payload) == {
        "task_id",
        "title",
        "site",
        "book_id",
        "status",
        "chapters_done",
        "chapters_total",
        "progress",
        "error",
        "exported_paths",
        "created_at",
        "finished_at",
        "export_stage",
    }
    assert fake_manager.calls == [
        {"title": "qidian (id = 1234567890)", "site": "qidian", "book_id": "1234567890"}
    ]


@pytest.mark.asyncio
async def test_valid_url_keeps_custom_title(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    response = await client.post(
        "/api/v1/tasks", json={"url": QIDIAN_URL, "title": "斗破苍穹"}
    )

    assert response.status_code == 200
    assert response.json()["title"] == "斗破苍穹"
    assert fake_manager.calls[0]["site"] == "qidian"


@pytest.mark.asyncio
async def test_url_uses_resolve_book_target_when_present(
    client: httpx.AsyncClient,
    fake_manager: FakeManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``resolve_book_target`` is preferred over ``resolve_book_url``."""
    seen: list[str] = []

    def fake_target(url: str) -> dict[str, Any]:
        seen.append(url)
        return {"site_key": "qidian", "book_id": "99", "chapter_id": None}

    monkeypatch.setattr(
        book_url_resolver, "resolve_book_target", fake_target, raising=False
    )

    response = await client.post("/api/v1/tasks", json={"url": QIDIAN_URL})

    assert response.status_code == 200
    assert seen == [QIDIAN_URL]
    assert response.json()["book_id"] == "99"


@pytest.mark.asyncio
async def test_url_with_leading_trailing_space_is_resolved(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    response = await client.post("/api/v1/tasks", json={"url": f"  {QIDIAN_URL}  "})

    assert response.status_code == 200
    assert response.json()["site"] == "qidian"


# ---------------------------------------------------------------------------
# URL form: unresolved / invalid
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [UNKNOWN_URL, CHAPTER_ONLY_URL])
async def test_unresolvable_url_is_422_and_queues_nothing(
    client: httpx.AsyncClient, fake_manager: FakeManager, url: str
) -> None:
    response = await client.post("/api/v1/tasks", json={"url": url})

    _assert_422(response)
    assert response.json()["detail"] == MSG_TASK_URL_UNRESOLVED
    assert fake_manager.pending == []
    assert fake_manager.calls == []


@pytest.mark.asyncio
async def test_resolver_exception_is_422_without_leaking(
    client: httpx.AsyncClient,
    fake_manager: FakeManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(_url: str) -> Any:
        raise RuntimeError("secret /home/user/path")

    monkeypatch.setattr(book_url_resolver, "resolve_book_url", boom)

    response = await client.post("/api/v1/tasks", json={"url": QIDIAN_URL})

    _assert_422(response)
    assert response.json()["detail"] == MSG_TASK_URL_UNRESOLVED
    assert "secret" not in response.text
    assert fake_manager.pending == []


@pytest.mark.asyncio
async def test_url_combined_with_site_or_book_id_is_422(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    for extra in (
        {"site": "qidian"},
        {"book_id": "123"},
        {"site": "qidian", "book_id": "123"},
    ):
        response = await client.post("/api/v1/tasks", json={"url": QIDIAN_URL, **extra})
        _assert_422(response)
    assert fake_manager.pending == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "ftp://www.qidian.com/book/123/",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "data:text/html,<script>alert(1)</script>",
        "https://",
        "http://[::1",
        "https://www.qidian.com/book/1\x00",
        "https://www.qidian.com/book/1\nnext",
        "\ud800https://www.qidian.com/book/1",
    ],
)
async def test_invalid_url_scheme_or_control_is_422(
    client: httpx.AsyncClient, fake_manager: FakeManager, url: str
) -> None:
    response = await client.post("/api/v1/tasks", content=_json_bytes({"url": url}))

    _assert_422(response)
    assert fake_manager.pending == []


@pytest.mark.asyncio
async def test_overlong_url_is_422(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    response = await client.post(
        "/api/v1/tasks", json={"url": "https://www.qidian.com/book/1/?q=" + "a" * 8200}
    )

    _assert_422(response)
    assert fake_manager.pending == []


@pytest.mark.asyncio
async def test_url_wrong_type_is_422(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    for value in (5, True, [], {}):
        response = await client.post("/api/v1/tasks", json={"url": value})
        _assert_422(response)
    assert fake_manager.pending == []


# ---------------------------------------------------------------------------
# Historical form stays unchanged
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_site_and_book_id_form_still_works(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    response = await client.post(
        "/api/v1/tasks", json={"site": "qidian", "book_id": "123"}
    )

    assert response.status_code == 200
    assert response.json()["site"] == "qidian"
    assert response.json()["book_id"] == "123"
    assert response.json()["title"] == "qidian (id = 123)"


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"site": "qidian"}, {"book_id": "1"}])
async def test_missing_target_fields_still_422(
    client: httpx.AsyncClient, fake_manager: FakeManager, payload: dict[str, Any]
) -> None:
    response = await client.post("/api/v1/tasks", json=payload)

    _assert_422(response)
    assert fake_manager.pending == []


@pytest.mark.asyncio
async def test_blank_url_falls_back_to_site_and_book_id(
    client: httpx.AsyncClient, fake_manager: FakeManager
) -> None:
    response = await client.post(
        "/api/v1/tasks",
        json={"site": "qidian", "book_id": "123", "url": ""},
    )

    assert response.status_code == 200
    assert response.json()["book_id"] == "123"


# ---------------------------------------------------------------------------
# Cross-cutting headers and auth
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_url_form_requires_token(auth_client: httpx.AsyncClient) -> None:
    response = await auth_client.post("/api/v1/tasks", json={"url": QIDIAN_URL})

    assert response.status_code == 401
    assert "detail" in response.json()

    ok = await auth_client.post(
        "/api/v1/tasks",
        json={"url": QIDIAN_URL},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert ok.status_code == 200
    assert ok.json()["site"] == "qidian"


@pytest.mark.asyncio
async def test_url_form_echoes_request_id_and_is_no_store(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/tasks",
        json={"url": QIDIAN_URL},
        headers={"X-Request-ID": "url-req-1"},
    )

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "url-req-1"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_unresolved_url_error_keeps_request_id_and_no_store(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/tasks",
        json={"url": UNKNOWN_URL},
        headers={"X-Request-ID": "url-req-2"},
    )

    assert response.status_code == 422
    assert response.headers["x-request-id"] == "url-req-2"
    assert response.headers["cache-control"] == "no-store"


# ---------------------------------------------------------------------------
# Embedded engine parity
# ---------------------------------------------------------------------------


def test_embedded_handler_accepts_valid_url(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str] = {}

    async def fake_add(*, title: str, site: str, book_id: str) -> SimpleNamespace:
        captured.update({"title": title, "site": site, "book_id": book_id})
        return SimpleNamespace(
            task_id="t1",
            title=title,
            site=site,
            book_id=book_id,
            status=Status.QUEUED,
            chapters_done=0,
            chapters_total=0,
            error=None,
            exported_paths={},
            created_at=0.0,
            finished_at=None,
            export_stage=None,
            progress=lambda: 0.0,
        )

    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.add_task", fake_add
    )
    payload = eserver._handle_tasks_post({"url": QIDIAN_URL}, {}, {})

    assert payload["site"] == "qidian"
    assert payload["book_id"] == "1234567890"
    assert captured == {
        "title": "qidian (id = 1234567890)",
        "site": "qidian",
        "book_id": "1234567890",
    }


def test_embedded_handler_rejects_unknown_url_and_conflict() -> None:
    with pytest.raises(eserver._ApiError) as error:
        eserver._handle_tasks_post({"url": UNKNOWN_URL}, {}, {})
    assert error.value.status == 422
    assert error.value.detail == MSG_TASK_URL_UNRESOLVED

    with pytest.raises(eserver._ApiError) as conflict:
        eserver._handle_tasks_post({"url": QIDIAN_URL, "site": "qidian"}, {}, {})
    assert conflict.value.status == 422
    assert conflict.value.errors[0]["loc"] == ["body", "site"]

    with pytest.raises(eserver._ApiError) as bad_scheme:
        eserver._handle_tasks_post({"url": "ftp://x/book/1"}, {}, {})
    assert bad_scheme.value.status == 422
    assert bad_scheme.value.errors[0]["loc"] == ["body", "url"]
