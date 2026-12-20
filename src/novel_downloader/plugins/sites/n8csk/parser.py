#!/usr/bin/env python3
"""
novel_downloader.plugins.sites.n8csk.parser
-------------------------------------------

"""

import json
import re
from typing import Any

from novel_downloader.plugins.base.parser import BaseParser
from novel_downloader.plugins.common.parser._utils import (
    chapter_id_from_href,
    parse_html_tree,
    resolve_url,
)
from novel_downloader.plugins.registry import registrar
from novel_downloader.schemas import (
    BookInfoDict,
    ChapterDict,
    ChapterInfoDict,
    VolumeInfoDict,
)


@registrar.register_parser()
class N8cskParser(BaseParser):
    """
    Parser for 八叉书库 book and chapter pages.
    """

    site_name: str = "n8csk"
    BASE_URL: str = "https://xs.8csk.net"

    _CHAPTER_ID_RE = re.compile(r"chapter(\d+)\.html")
    _META_TAG_PREFIX = "#"

    def parse_book_info(
        self,
        raw_pages: list[str],
        **kwargs: Any,
    ) -> BookInfoDict | None:
        pages = self._usable_pages(raw_pages)
        if not pages:
            return None

        tree = parse_html_tree(pages[0])
        if tree is None:
            return None

        book_name = self._first_str(
            tree.xpath('//meta[@property="og:novel:book_name"]/@content')
        ) or self._first_str(tree.xpath('//h3[@itemprop="name"]//text()'))

        author = self._first_str(
            tree.xpath('//meta[@property="og:novel:author"]/@content')
        ) or self._first_str(tree.xpath('//a[@itemprop="author"]/text()'))

        cover_url = resolve_url(
            tree,
            self._first_str(tree.xpath('//meta[@property="og:image"]/@content')),
            fallback_base=self.BASE_URL,
        )

        update_time = self._first_str(
            tree.xpath('//meta[@property="og:novel:update_time"]/@content')
        )

        serial_status = self._first_str(
            tree.xpath('//meta[@property="og:novel:status"]/@content')
        )

        tags: list[str] = []
        category = self._first_str(
            tree.xpath('//meta[@property="og:novel:category"]/@content')
        )
        if category:
            tags.append(category)
        for label in tree.xpath('//div[contains(@class,"info-chitiet")]//a/text()'):
            text = (label or "").strip()
            if text.startswith(self._META_TAG_PREFIX):
                tag = text.lstrip(self._META_TAG_PREFIX).strip()
                if tag and tag not in tags:
                    tags.append(tag)

        summary = self._extract_summary(tree)

        chapters: list[ChapterInfoDict] = []
        seen: set[str] = set()
        for idx, page in enumerate(pages):
            page_tree = tree if idx == 0 else parse_html_tree(page)
            if page_tree is None:
                continue
            for a in page_tree.xpath(
                '//div[@id="list-chapter"]//ul[contains(@class,"list-chapter")]//li/a'
            ):
                href = (a.get("href") or "").strip()
                if not href or href.lower().startswith(("javascript:", "#")):
                    continue
                title = (a.get("title") or "").strip() or self._norm_space(
                    a.text_content()
                )
                if not title:
                    continue
                chapter_id = self._chapter_id(href)
                if not chapter_id or chapter_id in seen:
                    continue
                seen.add(chapter_id)
                chapters.append(
                    {
                        "title": title,
                        "url": resolve_url(
                            page_tree, href, fallback_base=self.BASE_URL
                        ),
                        "chapterId": chapter_id,
                    }
                )

        if not chapters:
            return None

        volumes: list[VolumeInfoDict] = [{"volume_name": "正文", "chapters": chapters}]

        return {
            "book_name": book_name,
            "author": author,
            "cover_url": cover_url,
            "update_time": update_time,
            "serial_status": serial_status,
            "tags": tags,
            "summary": summary,
            "volumes": volumes,
            "extra": {"site": self.site_name},
        }

    def _extract_summary(self, tree: Any) -> str:
        nodes = tree.xpath('//div[@itemprop="description"]')
        if not nodes:
            return ""
        node = nodes[0]
        for header in node.xpath('.//div[contains(@class,"short-content")]'):
            header.drop_tree()
        return self._norm_space(node.text_content())

    @classmethod
    def _chapter_id(cls, href: str) -> str:
        match = cls._CHAPTER_ID_RE.search(href)
        if match:
            return match.group(1)
        return chapter_id_from_href(href)

    def parse_chapter_content(
        self,
        raw_pages: list[str],
        chapter_id: str,
        **kwargs: Any,
    ) -> ChapterDict | None:
        pages = self._usable_pages(raw_pages)
        if len(pages) < 2:
            return None

        tree = parse_html_tree(pages[0])
        if tree is None:
            return None

        title = self._extract_title(tree)

        content = self._extract_content(pages[1])
        if not content:
            return None

        return {
            "id": chapter_id,
            "title": title,
            "content": content,
            "extra": {"site": self.site_name},
        }

    def _extract_title(self, tree: Any) -> str:
        title = self._first_str(
            tree.xpath('//a[contains(@class,"chapter-title")]//text()')
        )
        if title:
            return title
        raw_title = self._first_str(
            tree.xpath('//a[contains(@class,"chapter-title")]/@title')
        )
        if " - " in raw_title:
            return raw_title.rsplit(" - ", 1)[-1].strip()
        return raw_title

    @staticmethod
    def _extract_content(payload: str) -> str:
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            return ""
        if not isinstance(data, dict):
            return ""
        success = data.get("success")
        if success not in ("1", 1, True):
            return ""
        content = data.get("content")
        if not isinstance(content, str):
            return ""
        lines = [line.strip() for line in content.splitlines()]
        return "\n".join(line for line in lines if line)
