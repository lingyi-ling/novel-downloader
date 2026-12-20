#!/usr/bin/env python3
"""
tests.apps.test_cli_url_download
--------------------------------

Offline tests for the CLI's "download / follow a book from a page URL" path.

Covered contracts:

* ``novel-cli download <book_url>`` resolves the site and book ID (real
  extractors and a stubbed resolver), keeps a chapter link pointed at the
  whole book (``parse_book_args`` semantics: no implicit ``--start``), and
  reports empty/multiple/unresolvable/unsupported-scheme URLs as usage errors
  (exit code ``2``);
* ``novel-cli follow add --url <book_url>`` resolves and stores the entry,
  rejects malformed or unresolvable URLs, and refuses to be combined with the
  positional ``SITE BOOK_ID`` form;
* resolved identifiers are validated as single path components before any
  client or watchlist write, so a resolver result containing ``..`` or a
  separator is rejected;
* ``--json`` prints exactly one compact line on stdout with no human
  diagnostics mixed in (those stay on stderr).

Everything is deterministic and offline: the resolver is either the real one
(extractors need no network) or a stub, the download client is an in-memory
fake, and the watchlist lives under a temporary ``NOVEL_HOME``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from novel_downloader.apps.cli.commands import download, follow
from novel_downloader.apps.cli.commands.download import DownloadCmd
from novel_downloader.apps.cli.commands.follow import FollowAddCmd
from novel_downloader.apps.core.watchlist import WatchlistStore

RESOLVER_TARGET = "novel_downloader.infra.book_url_resolver.resolve_book_url"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _parser(*commands: type) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="novel-cli", add_help=False)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in commands:
        command.register(subparsers)
    return parser


class _Messages:
    """Records messages passed to the ``ui`` helpers."""

    def __init__(self) -> None:
        self.info: list[str] = []
        self.success: list[str] = []
        self.warn: list[str] = []
        self.error: list[str] = []


def _capture_ui(monkeypatch: pytest.MonkeyPatch, module: Any) -> _Messages:
    messages = _Messages()
    for name in ("info", "success", "warn", "error"):
        monkeypatch.setattr(module.ui, name, getattr(messages, name).append)
    return messages


class _FakeDownloadUI:
    def __init__(self) -> None:
        self.completed_books: set[Any] = set()

    async def on_complete(self, book: Any, *, failed: int = 0) -> None:
        self.completed_books.add(book)


class _FakeDownloadClient:
    def __init__(self) -> None:
        self.books: list[Any] = []
        self.downloaded: list[str] = []
        self.exported: list[str] = []

    async def __aenter__(self) -> _FakeDownloadClient:
        return self

    async def __aexit__(self, *_exc: Any) -> bool:
        return False

    async def download_book(
        self, book: Any, *, ui: _FakeDownloadUI, strict: bool = False
    ) -> None:
        self.books.append(book)
        self.downloaded.append(book.book_id)
        await ui.on_complete(book)

    def process_book(
        self, book: Any, processors: Any = None, *, ui: Any = None
    ) -> None:
        return None

    def export_book(
        self, book: Any, *, cfg: Any = None, formats: Any = None, ui: Any = None
    ) -> dict[str, list[Path]]:
        self.exported.append(book.book_id)
        return {"txt": [Path("book.txt")]}


def _download_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    client: _FakeDownloadClient,
) -> None:
    config = {
        "general": {"debug": {"log_dir": str(tmp_path / "logs")}},
    }
    monkeypatch.setattr(download, "load_or_init_config", lambda *_a, **_k: config)
    monkeypatch.setattr(download, "CLIDownloadUI", _FakeDownloadUI)
    monkeypatch.setattr(download.registrar, "get_client", lambda *_a, **_k: client)


def _resolve_to(info: dict[str, Any] | None) -> Any:
    return lambda _url: info


def _assert_compact_json_line(out: str) -> Any:
    """Assert ``out`` is exactly one compact JSON line and return its payload."""
    assert out.endswith("\n"), f"missing trailing newline: {out!r}"
    raw = out[:-1]
    assert "\n" not in raw, f"JSON spans multiple lines: {out!r}"
    assert "\r" not in raw, f"JSON contains a carriage return: {out!r}"
    assert ": " not in raw, f"pretty-printed separator in {raw!r}"
    assert ", " not in raw, f"pretty-printed separator in {raw!r}"
    payload = json.loads(raw)
    expected = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    assert raw == expected, f"not compact JSON: {raw!r}"
    return payload


# ---------------------------------------------------------------------------
# download <url>
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected_site", "expected_book_id"),
    [
        # A book page resolves to the book itself.
        ("https://www.b520.cc/8_8187/", "b520", "8_8187"),
        # A chapter link keeps the book ID (the whole book is downloaded);
        # the chapter id is not turned into an implicit --start range.
        ("https://www.b520.cc/8_8187/3899831.html", "b520", "8_8187"),
        ("https://www.aaatxt.com/yuedu/123_456.html", "aaatxt", "123"),
        ("https://www.hetushu.com/book/5763/index.html", "hetushu", "5763"),
    ],
)
def test_download_url_resolves_site_and_book_with_real_extractors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    url: str,
    expected_site: str,
    expected_book_id: str,
) -> None:
    client = _FakeDownloadClient()
    _download_env(monkeypatch, tmp_path, client)
    seen_site: dict[str, str] = {}

    def _get_client(site: str, _config: Any) -> Any:
        seen_site["site"] = site
        return client

    monkeypatch.setattr(download.registrar, "get_client", _get_client)
    _capture_ui(monkeypatch, download)

    args = _parser(DownloadCmd).parse_args(["download", url, "--no-export"])
    args.func(args)

    assert seen_site["site"] == expected_site
    assert client.downloaded == [expected_book_id]
    book = client.books[0]
    assert book.book_id == expected_book_id
    assert book.start_id is None
    assert book.end_id is None


def test_download_url_rejects_empty_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages = _capture_ui(monkeypatch, download)

    args = _parser(DownloadCmd).parse_args(["download", "   "])
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any("No URL provided" in message for message in messages.error)


def test_download_url_rejects_multiple_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages = _capture_ui(monkeypatch, download)

    args = _parser(DownloadCmd).parse_args(
        ["download", "https://www.b520.cc/8_8187/", "https://www.b520.cc/1_2/"]
    )
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any("exactly one URL" in message for message in messages.error)


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///C:/books/1.html",
        "data:text/html,<h1>x</h1>",
        "https://unknown.example/book/1",
        "not a url",
    ],
)
def test_download_url_rejects_invalid_or_unresolvable_url(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    messages = _capture_ui(monkeypatch, download)

    args = _parser(DownloadCmd).parse_args(["download", url])
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any("Could not resolve" in message for message in messages.error)


@pytest.mark.parametrize(
    ("resolved", "expected_fragment"),
    [
        (
            {"site_key": "../evil", "book_id": "123", "chapter_id": None},
            "Unsupported site",
        ),
        (
            {"site_key": "a/b", "book_id": "123", "chapter_id": None},
            "Unsupported site",
        ),
        (
            {"site_key": "b520", "book_id": "../escape", "chapter_id": None},
            "Invalid input",
        ),
        (
            {"site_key": "b520", "book_id": "a\\b", "chapter_id": None},
            "Invalid input",
        ),
        (
            {"site_key": "b520", "book_id": "..", "chapter_id": None},
            "Invalid input",
        ),
    ],
)
def test_download_url_rejects_resolved_identifiers_that_escape(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    resolved: dict[str, Any],
    expected_fragment: str,
) -> None:
    client = _FakeDownloadClient()
    _download_env(monkeypatch, tmp_path, client)
    monkeypatch.setattr(RESOLVER_TARGET, _resolve_to(resolved))
    messages = _capture_ui(monkeypatch, download)

    args = _parser(DownloadCmd).parse_args(
        ["download", "https://www.b520.cc/8_8187/", "--no-export"]
    )
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert client.downloaded == []
    assert any(expected_fragment in message for message in messages.error)


def test_download_url_without_book_id_is_usage_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages = _capture_ui(monkeypatch, download)
    monkeypatch.setattr(
        RESOLVER_TARGET,
        _resolve_to({"site_key": "b520", "book_id": None, "chapter_id": None}),
    )

    args = _parser(DownloadCmd).parse_args(["download", "https://www.b520.cc/8_8187/"])
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any("valid book ID" in message for message in messages.error)


def test_download_url_json_is_one_compact_line_with_diagnostics_on_stderr(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--json`` stdout stays pure; resolution diagnostics go to stderr."""
    client = _FakeDownloadClient()
    _download_env(monkeypatch, tmp_path, client)
    # Deliberately do NOT stub ``ui``: real helpers route diagnostics to stderr.

    args = _parser(DownloadCmd).parse_args(
        ["download", "https://www.b520.cc/8_8187/", "--json", "--no-export"]
    )
    args.func(args)

    captured = capsys.readouterr()
    payload = _assert_compact_json_line(captured.out)
    assert payload == {
        "site": "b520",
        "books": [
            {"book_id": "8_8187", "downloaded": True, "failed": 0, "exported": None}
        ],
    }
    assert "Resolved URL to site 'b520' with book ID '8_8187'." in captured.err
    assert "\r" not in captured.err


# ---------------------------------------------------------------------------
# follow add --url
# ---------------------------------------------------------------------------


def test_follow_add_url_resolves_and_stores_entry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    _capture_ui(monkeypatch, follow)

    args = _parser(FollowAddCmd).parse_args(
        [
            "add",
            "--url",
            "https://www.b520.cc/8_8187/3899831.html",
            "--title",
            "Book A",
        ]
    )
    args.func(args)

    entry = WatchlistStore().get("b520", "8_8187")
    assert entry is not None
    assert entry.title == "Book A"


def test_follow_add_url_accepts_a_chapter_link_as_the_book(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A chapter URL resolves to the parent book ID, not the chapter ID."""
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    _capture_ui(monkeypatch, follow)

    args = _parser(FollowAddCmd).parse_args(
        ["add", "--url", "https://www.aaatxt.com/yuedu/123_456.html"]
    )
    args.func(args)

    assert WatchlistStore().get("aaatxt", "123") is not None


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "javascript:alert(1)",
        "file:///C:/books/1.html",
        "https://unknown.example/book/1",
    ],
)
def test_follow_add_url_rejects_empty_invalid_or_unresolvable_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    url: str,
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    messages = _capture_ui(monkeypatch, follow)

    args = _parser(FollowAddCmd).parse_args(["add", "--url", url])
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert messages.error
    assert not (tmp_path / "watchlist.json").exists()


def test_follow_add_url_without_book_id_is_usage_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    messages = _capture_ui(monkeypatch, follow)
    monkeypatch.setattr(
        RESOLVER_TARGET,
        _resolve_to({"site_key": "b520", "book_id": None, "chapter_id": None}),
    )

    args = _parser(FollowAddCmd).parse_args(
        ["add", "--url", "https://www.b520.cc/8_8187/"]
    )
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any("valid book ID" in message for message in messages.error)
    assert not (tmp_path / "watchlist.json").exists()


@pytest.mark.parametrize(
    "argv",
    [
        [
            "add",
            "b520",
            "8_8187",
            "--url",
            "https://www.b520.cc/8_8187/",
        ],
        [
            "add",
            "--url",
            "https://www.b520.cc/8_8187/",
            "b520",
            "8_8187",
        ],
        [
            "add",
            "b520",
            "--url",
            "https://www.b520.cc/8_8187/",
        ],
        [
            "add",
            "--url",
            "https://www.b520.cc/8_8187/",
            "8_8187",
        ],
    ],
)
def test_follow_add_url_is_mutually_exclusive_with_positionals(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    argv: list[str],
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    messages = _capture_ui(monkeypatch, follow)

    args = _parser(FollowAddCmd).parse_args(argv)
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any("not both" in message for message in messages.error)
    assert not (tmp_path / "watchlist.json").exists()


def test_follow_add_requires_positionals_or_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    messages = _capture_ui(monkeypatch, follow)

    for argv in (["add"], ["add", "b520"]):
        args = _parser(FollowAddCmd).parse_args(argv)
        with pytest.raises(SystemExit) as excinfo:
            args.func(args)

        assert excinfo.value.code == 2
        assert any(
            "SITE and BOOK_ID are required" in message for message in messages.error
        )
    assert not (tmp_path / "watchlist.json").exists()


@pytest.mark.parametrize(
    ("resolved", "expected_fragment"),
    [
        (
            {"site_key": "../evil", "book_id": "123", "chapter_id": None},
            "Unsupported site",
        ),
        (
            {"site_key": "b520", "book_id": "../escape", "chapter_id": None},
            "Invalid input",
        ),
        (
            {"site_key": "b520", "book_id": "a/b", "chapter_id": None},
            "Invalid input",
        ),
    ],
)
def test_follow_add_url_rejects_resolved_identifiers_that_escape(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    resolved: dict[str, Any],
    expected_fragment: str,
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))
    monkeypatch.setattr(RESOLVER_TARGET, _resolve_to(resolved))
    messages = _capture_ui(monkeypatch, follow)

    args = _parser(FollowAddCmd).parse_args(
        ["add", "--url", "https://www.b520.cc/8_8187/"]
    )
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 2
    assert any(expected_fragment in message for message in messages.error)
    assert not (tmp_path / "watchlist.json").exists()


def test_follow_add_url_json_is_one_compact_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))

    args = _parser(FollowAddCmd).parse_args(
        [
            "add",
            "--url",
            "https://www.b520.cc/8_8187/",
            "--title",
            "Book A",
            "--json",
        ]
    )
    args.func(args)

    captured = capsys.readouterr()
    payload = _assert_compact_json_line(captured.out)
    assert captured.err == ""
    assert payload["command"] == "follow add"
    assert payload["ok"] is True
    assert payload["site"] == "b520"
    assert payload["book_id"] == "8_8187"
    assert payload["title"] == "Book A"
    assert payload["created"] is True
    assert payload["updated_at"]

    # Re-adding updates the existing entry and reports created=False.
    args = _parser(FollowAddCmd).parse_args(
        ["add", "--url", "https://www.b520.cc/8_8187/", "--json"]
    )
    args.func(args)
    payload = _assert_compact_json_line(capsys.readouterr().out)
    assert payload["created"] is False
    assert payload["title"] == "Book A"


def test_follow_add_url_json_write_failure_emits_machine_readable_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("NOVEL_HOME", str(tmp_path))

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(WatchlistStore, "add", _boom)

    args = _parser(FollowAddCmd).parse_args(
        ["add", "--url", "https://www.b520.cc/8_8187/", "--json"]
    )
    with pytest.raises(SystemExit) as excinfo:
        args.func(args)

    assert excinfo.value.code == 1
    captured = capsys.readouterr()
    payload = _assert_compact_json_line(captured.out)
    assert payload == {
        "command": "follow add",
        "ok": False,
        "error": "disk full",
    }
    assert captured.err == ""
