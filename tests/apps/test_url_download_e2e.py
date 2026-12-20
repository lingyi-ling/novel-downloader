#!/usr/bin/env python3
"""
tests.apps.test_url_download_e2e
--------------------------------

Cross-layer end-to-end coverage for "download a book from a web page URL".

The same local rule source (a mock HTTP site + a JSON rule in
``NOVEL_RULES_DIR``) is used by every layer, so nothing touches the network
beyond loopback and no real site is contacted:

* the resolver (built-in extractors and the rule-driven source);
* the CLI (``novel-cli download <url>``, real subprocess, real download);
* the REST API (``POST /api/v1/tasks`` with ``url``);
* the Android embedded engine (same contract, loopback HTTP);
* the desktop bridge (``ApiBridge.add_task_by_url``).

Every layer must resolve the same URL to the same ``site``/``book_id``, reject
invalid or path-escaping URLs with a readable error, and never queue a task
for a rejected input.
"""

from __future__ import annotations

import http.client
import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from novel_downloader.apps.api import create_app
from novel_downloader.apps.api.routes import get_manager
from novel_downloader.apps.core.models import DownloadTask
from novel_downloader.apps.desktop.webview_app import ApiBridge
from novel_downloader.apps.embedded import server as eserver
from novel_downloader.infra.book_url_resolver import resolve_book_url
from novel_downloader.infra.paths import is_safe_path_component
from novel_downloader.plugins.rule import reload_rules
from tests.apps.test_cli_e2e import run_cli

API = "/api/v1"
RULE_SITE_KEY = "mockurl"
BOOK_ID = "123"
CHAPTER_ID = "1"


# ---------------------------------------------------------------------------
# Local mock site + local rule source
# ---------------------------------------------------------------------------


def _book_page() -> bytes:
    html = f"""<html><body>
      <h1>Mock Book</h1>
      <span class="author">Tester</span>
      <ul class="chapters">
        <li><a href="/book/{BOOK_ID}/{CHAPTER_ID}.html">Chapter One</a></li>
      </ul>
    </body></html>"""
    return html.encode("utf-8")


def _chapter_page() -> bytes:
    html = """<html><body>
      <h1>Chapter One</h1>
      <div id="content">Hello world body text.</div>
    </body></html>"""
    return html.encode("utf-8")


class _MockNovelSite:
    """Loopback HTTP site serving one book and one chapter page."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0
        self.base_url = ""

    def start(self) -> None:
        site = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler hook
                site.requests.append(self.path)
                if self.path == f"/book/{BOOK_ID}/":
                    body = _book_page()
                elif self.path == f"/book/{BOOK_ID}/{CHAPTER_ID}.html":
                    body = _chapter_page()
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.port = int(self._server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _rule_document(base_url: str) -> dict[str, Any]:
    return {
        "site_key": RULE_SITE_KEY,
        "site_name": "Mock URL Site",
        "base_url": base_url,
        "hosts": [base_url.removeprefix("http://")],
        "resolve": {
            "book": r"^/book/(\d+)/?$",
            "chapter": r"^/book/(\d+)/(\d+)\.html$",
        },
        "book": {
            "url": "{base_url}/book/{book_id}/",
            "fields": {
                "book_name": {"selector": "h1", "attr": "text"},
                "author": {"selector": "span.author", "attr": "text"},
            },
            "chapters": {
                "item": "ul.chapters a",
                "title": {"attr": "text"},
                "url": {"attr": "href"},
                "id_regex": r"/book/\d+/(\d+)\.html$",
            },
        },
        "chapter": {
            "url": "{base_url}/book/{book_id}/{chapter_id}.html",
            "title": {"selector": "h1", "attr": "text"},
            "content": {"selector": "div#content", "attr": "text"},
        },
    }


@pytest.fixture
def mock_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """Run the mock site and install its rule into ``NOVEL_RULES_DIR``."""
    site = _MockNovelSite()
    site.start()
    rules = tmp_path / "rules"
    rules.mkdir()
    rule = _rule_document(site.base_url)
    (rules / f"{RULE_SITE_KEY}.json").write_text(
        json.dumps(rule, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    previous = os.environ.get("NOVEL_RULES_DIR")
    monkeypatch.setenv("NOVEL_RULES_DIR", str(rules))
    reload_rules()
    try:
        yield SimpleNamespace(
            base_url=site.base_url,
            port=site.port,
            requests=site.requests,
            rules_dir=rules,
            book_url=f"{site.base_url}/book/{BOOK_ID}/",
            chapter_url=f"{site.base_url}/book/{BOOK_ID}/{CHAPTER_ID}.html",
        )
    finally:
        if previous is None:
            os.environ.pop("NOVEL_RULES_DIR", None)
        else:
            os.environ["NOVEL_RULES_DIR"] = previous
        reload_rules()
        site.stop()


def _write_settings(work: Path) -> None:
    """Write an isolated ``settings.toml`` for a CLI child process."""

    def p(path: Path) -> str:
        return path.as_posix()

    work.joinpath("settings.toml").write_text(
        f"""[general]
raw_data_dir = "{p(work / "raw")}"
output_dir = "{p(work / "out")}"
request_interval = 0.0
retry_times = 0
timeout = 5.0
update_check = "off"

[general.debug]
log_dir = "{p(work / "logs")}"
log_level = "ERROR"

[general.output]
formats = ["txt"]
append_timestamp = false
""",
        encoding="utf-8",
    )


def _cli_work(tmp_path: Path) -> tuple[Path, Path]:
    work = tmp_path / "work"
    home = tmp_path / "home"
    work.mkdir(parents=True)
    home.mkdir(parents=True)
    _write_settings(work)
    return work, home


def _one_line_json(out: str) -> Any:
    assert out.endswith("\n"), f"JSON document is not newline-terminated: {out!r}"
    assert out.count("\n") == 1, f"JSON document spans lines: {out!r}"
    return json.loads(out)


# ---------------------------------------------------------------------------
# Resolver: real extractors + rule source + path safety
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://www.b520.cc/8_8187/",
            {"site_key": "b520", "book_id": "8_8187", "chapter_id": None},
        ),
        (
            "https://www.bqg6.xyz/8_8187/",
            {"site_key": "b520", "book_id": "8_8187", "chapter_id": None},
        ),
        (
            "https://www.b520.cc/8_8187/3899831.html",
            {"site_key": "b520", "book_id": "8_8187", "chapter_id": "3899831"},
        ),
        (
            "https://www.qidian.com/book/1010868264/",
            {"site_key": "qidian", "book_id": "1010868264", "chapter_id": None},
        ),
        (
            "https://www.alphapolis.co.jp/novel/547686423/112003230",
            {
                "site_key": "alphapolis",
                "book_id": "547686423-112003230",
                "chapter_id": None,
            },
        ),
    ],
)
def test_resolver_uses_real_extractors_without_network(
    url: str, expected: dict[str, str | None]
) -> None:
    assert resolve_book_url(url) == expected


def test_resolver_uses_local_rule_source(mock_site: SimpleNamespace) -> None:
    assert resolve_book_url(mock_site.book_url) == {
        "site_key": RULE_SITE_KEY,
        "book_id": BOOK_ID,
        "chapter_id": None,
    }
    assert resolve_book_url(mock_site.chapter_url) == {
        "site_key": RULE_SITE_KEY,
        "book_id": BOOK_ID,
        "chapter_id": CHAPTER_ID,
    }


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a url",
        "javascript:alert(1)",
        "file:///C:/books/1.html",
        "data:text/html,<h1>x</h1>",
        "https://unknown.example/book/1",
    ],
)
def test_resolver_rejects_invalid_urls(url: str) -> None:
    assert resolve_book_url(url) is None


def _assert_safe_identifiers(info: dict[str, Any]) -> None:
    for key in ("site_key", "book_id", "chapter_id"):
        value = info.get(key)
        if value is None:
            continue
        assert isinstance(value, str) and value
        lowered = value.lower()
        assert ".." not in value, (key, value)
        assert "/" not in value and "\\" not in value, (key, value)
        assert "%2f" not in lowered and "%5c" not in lowered, (key, value)
        assert is_safe_path_component(value), (key, value)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.b520.cc/8_8187/",
        "https://www.qidian.com/book/1010868264/",
        "https://www.alphapolis.co.jp/novel/547686423/112003230",
    ],
)
def test_resolved_identifiers_are_safe_path_components(url: str) -> None:
    info = resolve_book_url(url)
    assert info is not None
    _assert_safe_identifiers(info)


@pytest.mark.parametrize(
    "url",
    [
        # Percent-encoded separators / dot segments smuggled into an extractor
        # capture group must never become a directory name.
        "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html",
        "https://biquyuedu.com/novel/..%5C..%5Cetc/123.html",
        "https://biquyuedu.com/novel/a/b.html",
        "https://www.jpxs123.com/..%2F/..%2F/123.html",
        "https://www.jpxs123.com/a/b/c.html",
        "https://www.uaa.com/novel/intro?id=..%2F..%2Fetc",
        "https://www.69yue.top/mulu.html?pid=..%2F",
    ],
)
def test_resolver_refuses_path_escaping_identifiers(url: str) -> None:
    assert resolve_book_url(url) is None


# ---------------------------------------------------------------------------
# CLI: real subprocess, real rule source, real local download
# ---------------------------------------------------------------------------


def test_cli_url_download_end_to_end(
    tmp_path: Path, mock_site: SimpleNamespace
) -> None:
    work, home = _cli_work(tmp_path)

    result = run_cli(
        "download",
        mock_site.book_url,
        "--json",
        "--no-export",
        cwd=work,
        home=home,
    )

    assert result.returncode == 0, result.stderr
    payload = _one_line_json(result.stdout)
    assert payload == {
        "site": RULE_SITE_KEY,
        "books": [
            {
                "book_id": BOOK_ID,
                "downloaded": True,
                "failed": 0,
                "exported": None,
            }
        ],
    }
    assert f"Resolved URL to site '{RULE_SITE_KEY}' with book ID '{BOOK_ID}'." in (
        result.stderr
    )
    assert mock_site.requests == [
        f"/book/{BOOK_ID}/",
        f"/book/{BOOK_ID}/{CHAPTER_ID}.html",
    ]
    assert (work / "raw" / RULE_SITE_KEY / BOOK_ID).is_dir()
    assert (work / "raw" / RULE_SITE_KEY / BOOK_ID / "chapter.raw.sqlite").is_file()


@pytest.mark.parametrize(
    ("url", "needle"),
    [
        ("javascript:alert(1)", "Could not resolve site and book from URL"),
        ("https://unknown.example/book/1", "Could not resolve site and book from URL"),
        ("not a url", "Could not resolve site and book from URL"),
        ("", "No URL provided"),
        (
            "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html",
            "Could not resolve site and book from URL",
        ),
        (
            "https://biquyuedu.com/novel/a/b.html",
            "Could not resolve site and book from URL",
        ),
    ],
)
def test_cli_rejects_invalid_or_unsafe_url(
    tmp_path: Path,
    mock_site: SimpleNamespace,
    url: str,
    needle: str,
) -> None:
    work, home = _cli_work(tmp_path)
    before = list(mock_site.requests)

    result = run_cli("download", url, "--json", "--no-export", cwd=work, home=home)

    assert result.returncode == 2
    assert result.stdout == ""
    assert needle in result.stderr
    assert mock_site.requests == before
    assert not (work / "raw").exists()


# ---------------------------------------------------------------------------
# Desktop bridge: add_task_by_url
# ---------------------------------------------------------------------------


def _patch_manager_add(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict[str, str]]
) -> None:
    async def fake_add(*, title: str, site: str, book_id: str) -> Any:
        calls.append({"title": title, "site": site, "book_id": book_id})
        return SimpleNamespace(task_id="url-tid-1")

    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.add_task", fake_add
    )


def test_desktop_add_task_by_url_matches_resolver(
    mock_site: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    resolved = resolve_book_url(mock_site.book_url)
    assert resolved is not None
    _assert_safe_identifiers(resolved)

    bridge = ApiBridge()
    try:
        result = bridge.add_task_by_url(mock_site.book_url, "Sample Title")
    finally:
        bridge.shutdown()

    assert result == {
        "ok": True,
        "task_id": "url-tid-1",
        "site": resolved["site_key"],
        "book_id": resolved["book_id"],
    }
    assert calls == [
        {
            "title": "Sample Title",
            "site": resolved["site_key"],
            "book_id": resolved["book_id"],
        }
    ]


@pytest.mark.parametrize(
    ("url", "needle"),
    [
        ("", "Enter a book URL"),
        ("javascript:alert(1)", "http"),
        ("https://unknown.example/book/1", "Could not resolve the book URL"),
        (
            "https://fanqienovel.com/reader/123456",
            "does not contain a valid book ID",
        ),
        (
            "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html",
            "Could not resolve the book URL",
        ),
        (
            "https://biquyuedu.com/novel/a/b.html",
            "Could not resolve the book URL",
        ),
    ],
)
def test_desktop_add_task_by_url_rejects_invalid_url(
    monkeypatch: pytest.MonkeyPatch, url: str, needle: str
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    try:
        result = bridge.add_task_by_url(url)
    finally:
        bridge.shutdown()

    assert result["ok"] is False
    assert needle in result["error"]
    assert calls == []


# ---------------------------------------------------------------------------
# REST + embedded: url field
# ---------------------------------------------------------------------------


class _RecordingManager:
    """In-memory task manager recording ``add_task`` calls."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.tasks: list[DownloadTask] = []

    async def add_task(self, *, title: str, site: str, book_id: str) -> DownloadTask:
        self.calls.append({"title": title, "site": site, "book_id": book_id})
        task = DownloadTask(title=title, site=site, book_id=book_id)
        self.tasks.append(task)
        return task

    async def cancel_task(self, task_id: str) -> bool:
        return False

    def snapshot(self) -> dict[str, list[DownloadTask]]:
        return {"pending": list(self.tasks), "running": [], "completed": []}

    async def close(self) -> None:
        return None


@pytest.fixture
def rest_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    home = tmp_path / "rest_home"
    home.mkdir(parents=True)
    monkeypatch.setenv("NOVEL_HOME", str(home))
    monkeypatch.delenv("NOVEL_API_TOKEN", raising=False)
    manager = _RecordingManager()
    app = create_app(output_dir=tmp_path / "downloads")
    app.dependency_overrides[get_manager] = lambda: manager
    return SimpleNamespace(app=app, manager=manager)


@contextmanager
def _embedded_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[SimpleNamespace]:
    home = tmp_path / "embedded_home"
    home.mkdir(parents=True, exist_ok=True)
    calls: list[dict[str, str]] = []

    async def fake_add_task(*, title: str, site: str, book_id: str) -> Any:
        calls.append({"title": title, "site": site, "book_id": book_id})
        return DownloadTask(title=title, site=site, book_id=book_id)

    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.add_task", fake_add_task
    )
    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.snapshot",
        lambda: {"pending": [], "running": [], "completed": []},
    )
    original_cwd = os.getcwd()
    monkeypatch.setenv("NOVEL_HOME", str(home))
    port = eserver.start_server(str(home), 0)
    try:
        yield SimpleNamespace(port=port, calls=calls)
    finally:
        eserver.stop_server()
        os.chdir(original_cwd)


def _embedded_call(
    port: int, method: str, path: str, body: Any = None
) -> tuple[int, Any]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    connection.request(method, path, body=data, headers=headers)
    response = connection.getresponse()
    raw = response.read()
    status = response.status
    connection.close()
    payload: Any = json.loads(raw.decode("utf-8")) if raw else None
    return status, payload


def _error_text(payload: Any) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if detail is not None:
            return json.dumps(detail, ensure_ascii=False)
    return json.dumps(payload, ensure_ascii=False)


def _assert_readable_url_error(status: int, payload: Any) -> None:
    assert status in (400, 422), (status, payload)
    detail = _error_text(payload)
    assert detail, payload
    lowered = detail.lower()
    assert any(token in lowered for token in ("url", "resolve", "site", "book_id")), (
        detail
    )


@pytest.mark.asyncio
async def test_rest_url_task_matches_resolver(
    rest_app: SimpleNamespace, mock_site: SimpleNamespace
) -> None:
    resolved = resolve_book_url(mock_site.book_url)
    assert resolved is not None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=rest_app.app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(f"{API}/tasks", json={"url": mock_site.book_url})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["site"] == resolved["site_key"]
    assert body["book_id"] == resolved["book_id"]
    assert rest_app.manager.calls == [
        {
            "title": body["title"],
            "site": resolved["site_key"],
            "book_id": resolved["book_id"],
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "",
        "javascript:alert(1)",
        "https://unknown.example/book/1",
        "not a url",
        "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html",
    ],
)
async def test_rest_invalid_url_is_rejected(
    rest_app: SimpleNamespace, url: str
) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=rest_app.app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(f"{API}/tasks", json={"url": url})

    _assert_readable_url_error(response.status_code, response.json())
    assert rest_app.manager.calls == []


def test_embedded_url_task_matches_resolver(
    mock_site: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolved = resolve_book_url(mock_site.book_url)
    assert resolved is not None
    with _embedded_server(tmp_path, monkeypatch) as server:
        status, body = _embedded_call(
            server.port, "POST", f"{API}/tasks", {"url": mock_site.book_url}
        )

    assert status == 200, body
    assert body["site"] == resolved["site_key"]
    assert body["book_id"] == resolved["book_id"]
    assert server.calls == [
        {
            "title": body["title"],
            "site": resolved["site_key"],
            "book_id": resolved["book_id"],
        }
    ]


@pytest.mark.parametrize(
    "url",
    [
        "",
        "javascript:alert(1)",
        "https://unknown.example/book/1",
        "not a url",
        "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html",
    ],
)
def test_embedded_invalid_url_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    with _embedded_server(tmp_path, monkeypatch) as server:
        status, body = _embedded_call(server.port, "POST", f"{API}/tasks", {"url": url})

    _assert_readable_url_error(status, body)
    assert server.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected_status"),
    [
        ({"url": ""}, 422),
        ({"url": "   "}, 422),
        ({"url": "javascript:alert(1)"}, 422),
        ({"url": "not a url"}, 422),
        ({"url": "https://unknown.example/book/1"}, 422),
        ({"url": "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html"}, 422),
        (
            {
                "url": "https://www.qidian.com/book/1010868264/",
                "site": "qidian",
                "book_id": "1010868264",
            },
            422,
        ),
        ({"url": 5}, 422),
        ({"url": "https://www.qidian.com/book/1010868264/"}, 200),
    ],
)
async def test_rest_and_embedded_url_contract_parity(
    rest_app: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
    expected_status: int,
) -> None:
    """Both transports answer with the same status and error body shape."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=rest_app.app),
        base_url="http://testserver",
    ) as client:
        rest_response = await client.post(f"{API}/tasks", json=payload)
    with _embedded_server(tmp_path, monkeypatch) as server:
        emb_status, emb_body = _embedded_call(
            server.port, "POST", f"{API}/tasks", payload
        )

    assert rest_response.status_code == emb_status == expected_status, (
        payload,
        emb_body,
        rest_response.json(),
    )
    if expected_status == 422:
        _assert_readable_url_error(emb_status, emb_body)
        assert emb_body["detail"] == rest_response.json()["detail"], (
            payload,
            emb_body,
            rest_response.json(),
        )


# ---------------------------------------------------------------------------
# Cross-layer matrix
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cross_layer_url_resolution_matrix(
    mock_site: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every available layer resolves the same URL to the same site/book ID."""
    resolved = resolve_book_url(mock_site.book_url)
    assert resolved is not None
    _assert_safe_identifiers(resolved)
    expected = (resolved["site_key"], resolved["book_id"])
    assert expected == (RULE_SITE_KEY, BOOK_ID)

    # CLI
    work, home = _cli_work(tmp_path / "cli")
    cli = run_cli(
        "download",
        mock_site.book_url,
        "--json",
        "--no-export",
        cwd=work,
        home=home,
    )
    assert cli.returncode == 0, cli.stderr
    cli_payload = _one_line_json(cli.stdout)
    assert (cli_payload["site"], cli_payload["books"][0]["book_id"]) == expected

    # Desktop bridge
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    try:
        desktop = bridge.add_task_by_url(mock_site.book_url)
    finally:
        bridge.shutdown()
    assert desktop["ok"] is True
    assert (desktop["site"], desktop["book_id"]) == expected

    # REST
    manager = _RecordingManager()
    app = create_app(output_dir=tmp_path / "rest-downloads")
    app.dependency_overrides[get_manager] = lambda: manager
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(f"{API}/tasks", json={"url": mock_site.book_url})
    assert response.status_code == 200, response.text
    rest_body = response.json()
    assert (rest_body["site"], rest_body["book_id"]) == expected

    # Embedded
    with _embedded_server(tmp_path, monkeypatch) as server:
        status, emb_body = _embedded_call(
            server.port, "POST", f"{API}/tasks", {"url": mock_site.book_url}
        )
    assert status == 200, emb_body
    assert (emb_body["site"], emb_body["book_id"]) == expected
