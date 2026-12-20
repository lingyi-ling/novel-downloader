#!/usr/bin/env python3
"""
tests.infra.test_book_url_resolver_matrix
-----------------------------------------

Behaviour matrix for the hardened book-URL resolver:

* ``resolve_book_url`` URL normalization (schemes, host case, default ports,
  trailing slash/query, IDN/percent-encoded hosts, IPv6 literals);
* ``resolve_book_target`` validation (only http/https, no userinfo/control
  characters/overlong input, safe path components, chapter-only fallback);
* built-in extractors, rule-based sources and unknown hosts;
* rejection of resolved identifiers that cannot be used as one path component.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from novel_downloader.infra import book_url_resolver
from novel_downloader.infra.book_url_resolver import (
    resolve_book_target,
    resolve_book_url,
)
from novel_downloader.plugins.rule import reload_rules


def _target(url: str) -> tuple[str, str] | None:
    info = resolve_book_target(url)
    if info is None:
        return None
    return info["site_key"], info["book_id"]


# ---------------------------------------------------------------------------
# common sites / normalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.qidian.com/book/1010868264/", ("qidian", "1010868264")),
        ("https://www.b520.cc/8_8187/", ("b520", "8_8187")),
        ("https://www.bqg6.xyz/8_8187/3899831.html", ("b520", "8_8187")),
        (
            "https://fanqienovel.com/page/7276384138653862966",
            ("fanqienovel", "7276384138653862966"),
        ),
        ("https://www.hetushu.com/book/5763/index.html", ("hetushu", "5763")),
        ("https://www.aaatxt.com/yuedu/24514_1.html", ("aaatxt", "24514")),
        (
            "https://www.kadokado.com.tw/chapter/3796?titleId=1&ownerId=1",
            ("kadokado", "1"),
        ),
    ],
)
def test_resolve_book_target_common_sites(url: str, expected: tuple[str, str]):
    assert _target(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        # trailing slash / query / fragment / uppercase host / default port
        "https://www.qidian.com/book/1010868264",
        "https://www.qidian.com/book/1010868264/?from=search#top",
        "https://WWW.QIDIAN.COM/book/1010868264/",
        "https://www.qidian.com:443/book/1010868264/",
        "https://www.qidian.com:0443/book/1010868264/",
        "  https://www.qidian.com/book/1010868264/  ",
        # scheme missing (promoted to http) and scheme case
        "www.qidian.com/book/1010868264/",
        "HTTPS://www.qidian.com/book/1010868264/",
        # protocol-relative and extra slashes after the scheme
        "//www.qidian.com/book/1010868264/",
        "https:///www.qidian.com/book/1010868264/",
        # IDN / percent-encoded host spellings
        "https://www.qidian\u3002com/book/1010868264/",
        "https://\uff57\uff57\uff57.qidian.com/book/1010868264/",
        "https://www.qidian%2Ecom/book/1010868264/",
        "https://%57ww.qidian.com/book/1010868264/",
        "https://www.qidian.com%EF%BC%8E/book/1010868264/",
        # trailing root dot
        "https://www.qidian.com./book/1010868264/",
    ],
)
def test_resolve_book_target_accepts_equivalent_spellings(url: str):
    assert _target(url) == ("qidian", "1010868264")


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(document.cookie)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "file:///C:/Windows/win.ini",
        "ftp://www.qidian.com/book/1010868264/",
        "mailto:reader@example.com",
    ],
)
def test_resolve_book_target_rejects_non_http_schemes(url: str):
    assert resolve_book_target(url) is None
    assert resolve_book_url(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://www.qidian.com/book/1010868264/\x00",
        "https://www.qidian.com/book/1010868264/\nnext",
        "https://www.qidian.com/book/1010868264/\r",
        "https://www.qidian.com/book/1010868264/\t",
        "https://www.qidian.com\x7f/book/1010868264/",
        "https://www.qidian.com/book/1010868264/\x1f",
    ],
)
def test_resolver_rejects_control_characters(url: str):
    assert resolve_book_url(url) is None
    assert resolve_book_target(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pass@www.qidian.com/book/1010868264/",
        "https://user@www.qidian.com/book/1010868264/",
        "https://www.qidian.com@evil.example/book/1010868264/",
        "https://www.qidian.com:443@evil.example/book/1010868264/",
        "https://www.qidian.com%40evil.example/book/1010868264/",
    ],
)
def test_resolve_book_target_rejects_userinfo(url: str):
    assert resolve_book_target(url) is None


def test_resolve_book_target_rejects_overlong_url():
    url = "https://www.qidian.com/book/1010868264/?q=" + "a" * 9000
    assert resolve_book_target(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://unknown.example/book/123.html",
        "https://example.org/unrelated/page",
        "https://www.qidian.com.evil.example/book/1010868264/",
        "https://www.qidian.co/book/1010868264/",
        "not a url",
        "",
        "   ",
        "/book/1010868264/",
        "https://[::1]/book/1010868264/",
        "https://[::1]:443/book/1010868264/",
        "https://www.qidian.com:8443/book/1010868264/",
        "https://www.qidian.com:abc/book/1010868264/",
        "https://www.qidian.com:99999/book/1010868264/",
    ],
)
def test_resolve_book_target_returns_none_for_unknown_or_malformed(url: str):
    assert resolve_book_target(url) is None


# ---------------------------------------------------------------------------
# chapter-only URLs
# ---------------------------------------------------------------------------


def test_chapter_only_without_embedded_book_id_returns_none():
    for url in (
        "https://fanqienovel.com/reader/7276663560427471412",
        "https://www.ciweimao.com/chapter/100257072",
        "https://www.alicesw.com/book/48247/563ed665333ad.html",
        "https://www.westnovel.com/q/showinfo-2-40238-0.html",
        "https://lnovel.org/chapters-138730",
        "https://novelpia.jp/viewer/51118",
        "https://m.sfacg.com/c/5417665/",
        "https://www.shaoniandream.com/readchapter/97973",
        "https://www.uaa.com/novel/chapter?id=234639",
        "https://www.yamibo.com/novel/view-chapter?id=38772952",
        "https://www.zhenhunxiaoshuo.com/5419.html",
    ):
        assert resolve_book_target(url) is None, url


def test_chapter_id_fallback_extracts_book_id_from_chapter_id(
    monkeypatch: pytest.MonkeyPatch,
):
    """A chapter-only result for a site whose ID embeds the book ID works."""
    monkeypatch.setattr(
        book_url_resolver,
        "resolve_book_url",
        lambda _url: {
            "site_key": "aaatxt",
            "book_id": None,
            "chapter_id": "24514_1",
        },
    )
    assert resolve_book_target("https://www.aaatxt.com/yuedu/24514_1.html") == {
        "site_key": "aaatxt",
        "book_id": "24514",
        "chapter_id": "24514_1",
    }


def test_chapter_id_fallback_returns_none_when_not_extractable(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        book_url_resolver,
        "resolve_book_url",
        lambda _url: {
            "site_key": "fanqienovel",
            "book_id": None,
            "chapter_id": "123456",
        },
    )
    assert resolve_book_target("https://fanqienovel.com/reader/123456") is None


# ---------------------------------------------------------------------------
# rule JSON sources
# ---------------------------------------------------------------------------


def test_rule_source_builtin_biquge5r():
    # Built-in extractor takes precedence over the shipped rule source.
    assert _target("https://www.biquge5.com/0_143/") == ("biquge5", "0_143")
    assert _target("https://www.biquge5.com/0_143/155832.html") == (
        "biquge5",
        "0_143",
    )


@pytest.fixture
def temp_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    rule = {
        "site_key": "demo-matrix",
        "base_url": "https://demo-matrix.example",
        "hosts": ["demo-matrix.example"],
        "resolve": {
            "book": r"^/book/(\d+)/?$",
            "chapter": r"^/book/(\d+)/(\d+)\.html$",
        },
        "chapter": {"url": "{base_url}/book/{book_id}/{chapter_id}.html"},
    }
    (tmp_path / "demo.json").write_text(json.dumps(rule), encoding="utf-8")
    monkeypatch.setenv("NOVEL_RULES_DIR", str(tmp_path))
    reload_rules()
    try:
        yield tmp_path
    finally:
        monkeypatch.delenv("NOVEL_RULES_DIR", raising=False)
        reload_rules()


def test_rule_source_custom_json(temp_rule: Path):
    assert _target("https://demo-matrix.example/book/7/") == ("demo-matrix", "7")
    assert _target("https://DEMO-MATRIX.EXAMPLE/book/7/42.html") == (
        "demo-matrix",
        "7",
    )
    assert _target("https://demo-matrix.example/other/7/") is None


def test_rule_source_with_unsafe_site_key_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rule = {
        "site_key": "../evil",
        "base_url": "https://evil.example",
        "hosts": ["evil.example"],
        "resolve": {"book": r"^/book/(\d+)/?$"},
        "chapter": {"url": "{base_url}/book/{book_id}/{chapter_id}.html"},
    }
    (tmp_path / "evil.json").write_text(json.dumps(rule), encoding="utf-8")
    monkeypatch.setenv("NOVEL_RULES_DIR", str(tmp_path))
    reload_rules()
    try:
        assert resolve_book_target("https://evil.example/book/1/") is None
    finally:
        monkeypatch.delenv("NOVEL_RULES_DIR", raising=False)
        reload_rules()


# ---------------------------------------------------------------------------
# unsafe resolved identifiers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "info",
    [
        {"site_key": "../evil", "book_id": "123", "chapter_id": None},
        {"site_key": "a/b", "book_id": "123", "chapter_id": None},
        {"site_key": "b520", "book_id": "../escape", "chapter_id": None},
        {"site_key": "b520", "book_id": "a\\b", "chapter_id": None},
        {"site_key": "b520", "book_id": "a/b", "chapter_id": None},
        {"site_key": "b520", "book_id": "..", "chapter_id": None},
        {"site_key": "b520", "book_id": "", "chapter_id": None},
        {"site_key": "b520", "book_id": "%2e%2e", "chapter_id": None},
        {"site_key": "", "book_id": "123", "chapter_id": None},
    ],
)
def test_resolve_book_target_rejects_unsafe_identifiers(
    monkeypatch: pytest.MonkeyPatch, info: dict[str, Any]
):
    monkeypatch.setattr(book_url_resolver, "resolve_book_url", lambda _url: info)
    assert resolve_book_target("https://www.b520.cc/8_8187/") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://biquyuedu.com/novel/..%2F..%2Fetc/123.html",
        "https://biquyuedu.com/novel/..%5C..%5Cetc/123.html",
        "https://biquyuedu.com/novel/a/b.html",
        "https://www.jpxs123.com/..%2F/..%2F/123.html",
        "https://www.jpxs123.com/a/b/c.html",
        "https://www.uaa.com/novel/intro?id=..%2F..%2Fetc",
        "https://www.69yue.top/mulu.html?pid=..%2F",
    ],
)
def test_resolver_refuses_path_escaping_identifiers(url: str):
    assert resolve_book_url(url) is None
    assert resolve_book_target(url) is None
