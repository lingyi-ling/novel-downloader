#!/usr/bin/env python3
"""
novel_downloader.plugins.sites.n8csk.searcher
---------------------------------------------

"""

import logging
import re
from urllib.parse import urlsplit

from novel_downloader.plugins.base.searcher import BaseSearcher
from novel_downloader.plugins.common.parser._utils import parse_html_tree
from novel_downloader.plugins.registry import registrar
from novel_downloader.schemas import SearchResult

logger = logging.getLogger(__name__)

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_BOOK_ID_RE = re.compile(r"/novel(\d+)")


@registrar.register_searcher()
class N8cskSearcher(BaseSearcher):
    site_name = "n8csk"
    priority = 500
    BASE_URL = "https://xs.8csk.net"
    SEARCH_URL = "https://xs.8csk.net/e/search/"

    @property
    def nsfw(self) -> bool:
        return True

    async def _fetch_html(self, keyword: str) -> str:
        params = {"keyboard": keyword, "searchget": "1", "show": "title"}
        headers = {**self.session.headers, "Referer": f"{self.BASE_URL}/"}
        try:
            async with self.session.get(
                self.SEARCH_URL, params=params, headers=headers
            ) as resp:
                resp.raise_for_status()
                return await self._response_to_str(resp)
        except Exception as exc:
            self._log_fetch_failure(keyword, self.SEARCH_URL, exc)
            return ""

    @staticmethod
    def _url_to_id(url: str) -> str:
        value = url.strip()
        if value.startswith("//"):
            value = "https:" + value
        parts = urlsplit(value)
        if parts.scheme not in ("", "http", "https"):
            return ""
        path = parts.path or value
        match = _BOOK_ID_RE.search(path)
        return match.group(1) if match else ""

    def _parse_html(
        self, html_str: str, limit: int | None = None
    ) -> list[SearchResult]:
        doc = parse_html_tree(html_str)
        if doc is None:
            return []
        rows = doc.xpath(
            '//div[contains(@class,"home-truyendecu")'
            ' and @itemtype="http://schema.org/Book"]'
        )
        results: list[SearchResult] = []

        for row in rows:
            if limit is not None and len(results) >= limit:
                break

            href = self._first_str(row.xpath('.//a[@itemprop="url"]/@href'))
            if not href:
                href = self._first_str(
                    row.xpath('.//a[starts-with(@href,"/novel")]/@href')
                )
            if not href:
                continue

            book_id = self._url_to_id(href)
            if not book_id:
                continue

            title = self._first_str(
                row.xpath('.//h3[@itemprop="name"]//text()')
            ) or self._first_str(row.xpath(".//a/@title"))
            if not title:
                continue

            cover_rel = self._first_str(row.xpath(".//img/@src"))
            cover_url = self._abs_url(cover_rel) if cover_rel else ""

            date_text = self._join_strs(
                row.xpath('.//div[contains(@class,"chuyen-muc")]//text()')
            )
            date_match = _DATE_RE.search(date_text)
            update_date = date_match.group(0) if date_match else "-"

            latest_chapter = self._join_strs(
                row.xpath(
                    './/div[contains(@class,"tt-status")]'
                    "/a//text()[not(ancestor::span)]"
                )
            )

            results.append(
                SearchResult(
                    site=self.site_name,
                    book_id=book_id,
                    book_url=self._abs_url(href),
                    cover_url=cover_url,
                    title=title,
                    author="-",
                    latest_chapter=latest_chapter or "-",
                    update_date=update_date,
                    word_count="-",
                    priority=self.priority + len(results),
                )
            )
        return results
