#!/usr/bin/env python3
# ruff: noqa: E501
"""Offline fixture tests for the 八叉书库 (n8csk) plugin.

Fixtures are trimmed copies of the live markup observed on
``https://xs.8csk.net/novel56051/`` (two catalogue pages), one chapter page
carrying the signed ``/conapi.php`` call, and a search result card.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from novel_downloader.plugins.sites.n8csk.fetcher import N8cskFetcher
from novel_downloader.plugins.sites.n8csk.parser import N8cskParser
from novel_downloader.plugins.sites.n8csk.searcher import N8cskSearcher
from novel_downloader.schemas import ParserConfig

BOOK_PAGE_1 = """
<html><head>
<meta property="og:image" content="https://img.8xsk.top/files/novel/book1.webp"/>
<meta property="og:novel:category" content="玄幻"/>
<meta property="og:novel:author" content="zozo5055"/>
<meta property="og:novel:book_name" content="伪装魔王与祭品勇者"/>
<meta property="og:novel:read_url" content="/novel56051/"/>
<meta property="og:novel:status" content="连载中"/>
<meta property="og:novel:update_time" content="2026-12-16 22:00:00"/>
</head><body>
<div class="desc">
  <h3 class="title" itemprop="name">伪装魔王与祭品勇者</h3>
  <div class="desc-text" itemprop="description">
    <div class="short-content"><span class="glyphicon"></span>小说介绍</div>
    少女醒来时，已是黄昏。<br>
  </div>
</div>
<div class="info-chitiet"><a href="/e/search/">zozo5055</a></div>
<div class="info-chitiet"><a href="/booklist6">玄幻</a>
  <a href="/genre/diaojiao/">#调教</a>
  <a href="/genre/anhei/">#暗黑</a>
</div>
<div id="new-chapter">
  <ul class="list-chapter">
    <li><a href="/novel56051/chapter9.html" title="第10章 最新章节"><span>第10章 最新章节</span></a></li>
  </ul>
</div>
<div id="list-chapter">
  <div class="row"><div class="col-xs-12">
    <ul class="list-chapter">
      <li><a href="/novel56051/chapter0.html" title="第1章 俘虏"><span class="chapter-text">第1章 俘虏</span></a></li>
      <li><a href="/novel56051/chapter1.html" title="第2章 奇妙的感情"><span class="chapter-text">第2章 奇妙的感情</span></a></li>
    </ul>
    <div id="pagination"><ul class="pagination">
      <li><a href="/novel56051/?p=2">Next</a></li>
    </ul></div>
  </div></div>
</div>
</body></html>
"""

BOOK_PAGE_2 = """
<html><body>
<div id="list-chapter">
  <ul class="list-chapter">
    <li><a href="/novel56051/chapter2.html" title="第3章 威胁"><span class="chapter-text">第3章 威胁</span></a></li>
    <li><a href="/novel56051/chapter3.html" title="第4章 控制"><span class="chapter-text">第4章 控制</span></a></li>
  </ul>
  <div id="pagination"><ul class="pagination">
    <li class="active"><a>Next</a></li>
  </ul></div>
</div>
</body></html>
"""

CHAPTER_PAGE = """
<html><head><title>第1章 俘虏_伪装魔王与祭品勇者_玄幻_八叉书库</title></head>
<body>
<h2><a class="chapter-title" href="/novel56051/chapter0.html"
  title="伪装魔王与祭品勇者 - 第1章 俘虏">第1章 俘虏</a></h2>
<div class="chapter-content" id="chapter-content"><p class="info">精彩内容正在加载中……</p></div>
<script type="text/javascript">
function h(){
  $.post("/conapi.php", {
    "url":     "GTJifdxlcJVyTy7W7rBVd6thzeESApDdOW3F2/84lOjuVS6F59d9o3oRpBOO5O2xbm5v3h9k/i5UoaIED8Xj59vYjPXuH1I",
    "mobile":  "1",
    "isk":     "1",
    "novel":   "56051",
    "chapter": "0",
    "t":       1797776206,
    "n":       "0db6c4e534c01e86",
    "sign":    "670c9bdeba123c58e809a1be9f3ed81031cad6d845fd56ea82bee846f06eb10a"
  }, function(data){
    if (data['success'] ) {
      document.getElementById('chapter-content').innerText = data['content'];
    }
  }, "json");
}
h();
</script>
</body></html>
"""

SEARCH_HTML = """
<html><body>
<div class="one-row">
  <div class="col-md-3 col-sm-6 col-xs-6 home-truyendecu" itemscope="" itemtype="http://schema.org/Book">
    <div class="each_truyen">
      <a href="/novel56051/" title="伪装魔王与祭品勇者">
        <img src="https://img.8xsk.top/files/novel/book1.webp" itemprop="image"/>
      </a>
    </div>
    <div class="caption">
      <a href="/novel56051/" title="伪装魔王与祭品勇者" itemprop="url">
        <h3 itemprop="name">伪装魔王与祭品勇者</h3></a>
      <div class="chi-tiet chuyen-muc">2026-12-16</div>
      <div class="chi-tiet tt-status">
        <a href="/novel56051/chapter67.html"><small class="btn-xs label-primary"><span class="hoan-thanh-mau">连载</span>
          第68章 死谏</small></a>
      </div>
    </div>
  </div>
  <div class="col-md-3 col-sm-6 col-xs-6 home-truyendecu" itemscope="" itemtype="http://schema.org/Book">
    <div class="each_truyen">
      <a href="/novel58363/" title="银月代恋20年（凡人修仙传）">
        <img src="https://img.8xsk.top/files/novel/book2.jpg" itemprop="image"/>
      </a>
    </div>
    <div class="caption">
      <a href="/novel58363/" itemprop="url">
        <h3 itemprop="name">银月代恋20年（凡人修仙传）</h3></a>
      <div class="chi-tiet chuyen-muc">2026-12-15</div>
      <div class="chi-tiet tt-status">
        <a href="/novel58363/chapter80.html"><small class="btn-xs label-primary"><span class="hoan-thanh-mau">连载</span>
          第81章 剑指沉沙</small></a>
      </div>
    </div>
  </div>
</div>
</body></html>
"""


@pytest.fixture()
def cfg(tmp_path: Any) -> ParserConfig:
    return ParserConfig(cache_dir=str(tmp_path))


def test_parse_book_info_merges_pages_and_skips_latest_block(
    cfg: ParserConfig,
) -> None:
    parser = N8cskParser(cfg)
    info = parser.parse_book_info([BOOK_PAGE_1, BOOK_PAGE_2])
    assert info is not None
    assert info["book_name"] == "伪装魔王与祭品勇者"
    assert info["author"] == "zozo5055"
    assert info["cover_url"] == "https://img.8xsk.top/files/novel/book1.webp"
    assert info["update_time"] == "2026-12-16 22:00:00"
    assert info["serial_status"] == "连载中"
    assert info["tags"] == ["玄幻", "调教", "暗黑"]
    assert info["summary"] == "少女醒来时，已是黄昏。"
    chapters = info["volumes"][0]["chapters"]
    assert [c["chapterId"] for c in chapters] == ["0", "1", "2", "3"]
    assert chapters[0]["title"] == "第1章 俘虏"
    assert chapters[0]["url"] == "https://xs.8csk.net/novel56051/chapter0.html"


def test_parse_book_info_blank_or_doctype_returns_none(cfg: ParserConfig) -> None:
    parser = N8cskParser(cfg)
    assert parser.parse_book_info([]) is None
    assert parser.parse_book_info(["", "   "]) is None
    assert parser.parse_book_info(["<!DOCTYPE html>"]) is None


def test_extract_conapi_params_reads_quoted_and_numeric_fields() -> None:
    params = N8cskFetcher.extract_conapi_params(CHAPTER_PAGE)
    assert params["novel"] == "56051"
    assert params["chapter"] == "0"
    assert params["t"] == "1797776206"
    assert params["sign"].startswith("670c9bde")
    assert len(params) == 8
    assert N8cskFetcher.extract_conapi_params("<html></html>") == {}


def test_parse_chapter_content_normalizes_whitespace(cfg: ParserConfig) -> None:
    payload = json.dumps(
        {
            "success": "1",
            "content": "第一段\n                \n                \n第二段\n   第三段  \n",
        }
    )
    parser = N8cskParser(cfg)
    chapter = parser.parse_chapter_content([CHAPTER_PAGE, payload], "0")
    assert chapter is not None
    assert chapter["title"] == "第1章 俘虏"
    assert chapter["content"] == "第一段\n第二段\n第三段"
    assert chapter["id"] == "0"


def test_parse_chapter_content_rejects_failed_response(cfg: ParserConfig) -> None:
    parser = N8cskParser(cfg)
    assert parser.parse_chapter_content([CHAPTER_PAGE], "0") is None
    assert parser.parse_chapter_content([CHAPTER_PAGE, '{"success":"0"}'], "0") is None
    assert parser.parse_chapter_content([CHAPTER_PAGE, "not json"], "0") is None
    assert parser.parse_chapter_content(["", "{}"], "0") is None


def test_searcher_parses_results() -> None:
    searcher = N8cskSearcher(None)  # type: ignore[arg-type]
    assert searcher.nsfw is True
    results = searcher._parse_html(SEARCH_HTML)
    assert len(results) == 2
    first = results[0]
    assert first["site"] == "n8csk"
    assert first["book_id"] == "56051"
    assert first["book_url"] == "https://xs.8csk.net/novel56051/"
    assert first["cover_url"] == "https://img.8xsk.top/files/novel/book1.webp"
    assert first["title"] == "伪装魔王与祭品勇者"
    assert first["latest_chapter"] == "第68章 死谏"
    assert first["update_date"] == "2026-12-16"
    assert results[1]["book_id"] == "58363"
    assert results[1]["latest_chapter"] == "第81章 剑指沉沙"


def test_searcher_handles_blank_and_absolute_links() -> None:
    searcher = N8cskSearcher(None)  # type: ignore[arg-type]
    assert searcher._parse_html("") == []
    assert searcher._parse_html("<!DOCTYPE html>") == []
    assert searcher._parse_html(SEARCH_HTML, limit=1)[0]["book_id"] == "56051"
    assert len(searcher._parse_html(SEARCH_HTML, limit=1)) == 1
    assert searcher._url_to_id("https://xs.8csk.net/novel56051/?from=search") == "56051"
    assert searcher._url_to_id("javascript:void(0)") == ""
