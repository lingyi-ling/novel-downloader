#!/usr/bin/env python3
"""
tests.apps.test_desktop_url_download
------------------------------------

Offline tests for ``ApiBridge.add_task_by_url``: pasting a book page URL into
the desktop bridge resolves the site/book id and queues the download.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from novel_downloader.apps.desktop.webview_app import ApiBridge, _i18n_catalog
from novel_downloader.infra.i18n import get_translation


def _patch_manager_add(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict[str, str]]
) -> None:
    async def fake_add(*, title: str, site: str, book_id: str) -> Any:
        calls.append({"title": title, "site": site, "book_id": book_id})
        return SimpleNamespace(task_id="url-tid-1")

    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.add_task", fake_add
    )


def test_add_task_by_url_queues_resolved_book(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    try:
        result = bridge.add_task_by_url(
            "https://www.qidian.com/book/1047876288/", "Sample Title"
        )
    finally:
        bridge.shutdown()

    assert calls == [
        {"title": "Sample Title", "site": "qidian", "book_id": "1047876288"}
    ]
    assert result == {
        "ok": True,
        "task_id": "url-tid-1",
        "site": "qidian",
        "book_id": "1047876288",
    }


def test_add_task_by_url_defaults_title_to_book_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    try:
        result = bridge.add_task_by_url("https://www.qidian.com/book/42/")
    finally:
        bridge.shutdown()

    assert calls == [{"title": "42", "site": "qidian", "book_id": "42"}]
    assert result["site"] == "qidian"
    assert result["book_id"] == "42"


def test_add_task_by_url_prefers_resolve_book_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    seen: list[str] = []
    from novel_downloader.infra import book_url_resolver

    def fake_target(url: str) -> dict[str, Any]:
        seen.append(url)
        return {"site_key": "qidian", "book_id": "99", "chapter_id": None}

    monkeypatch.setattr(
        book_url_resolver, "resolve_book_target", fake_target, raising=False
    )
    bridge = ApiBridge()
    try:
        result = bridge.add_task_by_url("https://www.qidian.com/book/99/")
    finally:
        bridge.shutdown()

    assert seen == ["https://www.qidian.com/book/99/"]
    assert result["ok"] is True
    assert result["site"] == "qidian"
    assert result["book_id"] == "99"
    assert calls[0]["book_id"] == "99"


def test_add_task_by_url_rejects_unknown_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    result = bridge.add_task_by_url("https://example.invalid/book/42")

    assert result["ok"] is False
    assert result["error"] == "Could not resolve the book URL"
    assert calls == []


def test_add_task_by_url_rejects_chapter_only_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    result = bridge.add_task_by_url("https://fanqienovel.com/reader/123456")

    assert result["ok"] is False
    assert result["error"] == "The URL does not contain a valid book ID"
    assert calls == []


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("", "Enter a book URL"),
        ("   \t\n ", "Enter a book URL"),
        ("\ufeff", "Enter a book URL"),
        ("javascript:alert(1)", "Only http:// and https:// URLs are supported"),
        ("file:///etc/passwd", "Only http:// and https:// URLs are supported"),
        (
            "ftp://www.qidian.com/book/42/",
            "Only http:// and https:// URLs are supported",
        ),
        ("https://", "Enter a valid http:// or https:// URL"),
        (
            "https://www.qidian.com/book/42/\nnext",
            "Enter a valid http:// or https:// URL",
        ),
        ("https://www.qidian.com\\book\\42", "Enter a valid http:// or https:// URL"),
    ],
)
def test_add_task_by_url_rejects_invalid_urls(
    monkeypatch: pytest.MonkeyPatch, url: str, expected: str
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    result = bridge.add_task_by_url(url)

    assert result["ok"] is False
    assert result["error"] == expected
    assert calls == []


@pytest.mark.parametrize("value", [None, 123, ["https://www.qidian.com/book/42/"]])
def test_add_task_by_url_rejects_non_string_input(
    monkeypatch: pytest.MonkeyPatch, value: object
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    result = bridge.add_task_by_url(value)  # type: ignore[arg-type]

    assert result == {"ok": False, "error": "Enter a book URL"}
    assert calls == []


def test_add_task_by_url_rejects_overlong_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, str]] = []
    _patch_manager_add(monkeypatch, calls)
    bridge = ApiBridge()
    long_url = "https://www.qidian.com/book/42/?q=" + "a" * 8200
    result = bridge.add_task_by_url(long_url)

    assert result == {"ok": False, "error": "The book URL is too long"}
    assert calls == []


def test_add_task_by_url_reports_manager_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing_add(*, title: str, site: str, book_id: str) -> Any:
        raise RuntimeError("queue is closed")

    monkeypatch.setattr(
        "novel_downloader.apps.core.task_manager.manager.add_task", failing_add
    )
    bridge = ApiBridge()
    try:
        result = bridge.add_task_by_url("https://www.qidian.com/book/42/")
    finally:
        bridge.shutdown()

    assert result["ok"] is False
    assert result["error"]
    assert "site" not in result


def test_add_task_by_url_keys_are_published_and_translated() -> None:
    catalog = _i18n_catalog()
    keys = (
        "Book URL",
        "Download from URL",
        "Enter a book URL",
        "Could not resolve the book URL",
        "The URL does not contain a valid book ID",
        "The book URL is too long",
        "Enter a valid http:// or https:// URL",
        "Only http:// and https:// URLs are supported",
    )
    zh = get_translation("zh_CN")
    for key in keys:
        assert key in catalog, key
        translated = zh.gettext(key)
        assert translated and translated != key, key
