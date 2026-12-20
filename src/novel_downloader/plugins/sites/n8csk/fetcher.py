#!/usr/bin/env python3
"""
novel_downloader.plugins.sites.n8csk.fetcher
--------------------------------------------

"""

import re
from typing import Any, Literal

from novel_downloader.plugins.base.errors import (
    RETRYABLE_STATUS,
    HttpStatusError,
    TransportError,
)
from novel_downloader.plugins.base.fetcher import GenericFetcher
from novel_downloader.plugins.registry import registrar


@registrar.register_fetcher()
class N8cskFetcher(GenericFetcher):
    """
    A session class for interacting with the 八叉书库 (xs.8csk.net) novel.

    The table of contents is paginated with ``?p=N`` (50 chapters per page);
    the chapter body is not in the chapter HTML: the page embeds a signed
    ``$.post("/conapi.php", {...})`` call whose parameters are replayed as a
    form POST to receive ``{"success": "1", "content": "..."}``.
    """

    site_name: str = "n8csk"

    BASE_URL = "https://xs.8csk.net"
    BOOK_INFO_URL = "https://xs.8csk.net/novel{book_id}/"
    CHAPTER_URL = "https://xs.8csk.net/novel{book_id}/chapter{chapter_id}.html"
    CONAPI_URL = "https://xs.8csk.net/conapi.php"

    USE_PAGINATED_INFO = True

    _CONAPI_CALL_RE = re.compile(
        r'\$\.post\(\s*["\']/conapi\.php["\']\s*,\s*\{(.*?)\}\s*,',
        re.DOTALL,
    )
    _CONAPI_PAIR_RE = re.compile(r'"([A-Za-z0-9_]+)"\s*:\s*(?:"([^"]*)"|(\d+))')

    @classmethod
    def relative_info_url(cls, book_id: str, idx: int) -> str:
        return f"/novel{book_id}/" if idx == 1 else f"/novel{book_id}/?p={idx}"

    def should_continue_pagination(
        self,
        current_html: str,
        next_suffix: str,
        next_idx: int,
        page_type: Literal["info", "catalog", "chapter"],
        book_id: str,
        chapter_id: str | None = None,
    ) -> bool:
        if page_type != "info":
            return False
        return next_suffix in current_html

    async def fetch_book_info(
        self,
        book_id: str,
        **kwargs: Any,
    ) -> list[str]:
        headers = {**self.headers, "Referer": f"{self.BASE_URL}/"}
        return await super().fetch_book_info(book_id, headers=headers, **kwargs)

    async def fetch_chapter_content(
        self,
        book_id: str,
        chapter_id: str,
        **kwargs: Any,
    ) -> list[str]:
        """
        Fetch one chapter.

        Order: [chapter_html, conapi_json]

        :param book_id: The book identifier.
        :param chapter_id: The chapter identifier.
        :return: The page content as string list.
        """
        url = self.chapter_url(book_id=book_id, chapter_id=chapter_id)
        headers = {**self.headers, "Referer": f"{self.BASE_URL}/"}
        chapter_html = await self.fetch(url, headers=headers, **kwargs)
        payload = self.extract_conapi_params(chapter_html)
        if not payload:
            return [chapter_html]
        conapi_json = await self._post_conapi(url, payload)
        return [chapter_html, conapi_json]

    @classmethod
    def extract_conapi_params(cls, html_str: str) -> dict[str, str]:
        """Extract the signed form fields embedded in a chapter page."""
        call = cls._CONAPI_CALL_RE.search(html_str or "")
        if not call:
            return {}
        params: dict[str, str] = {}
        for key, quoted, number in cls._CONAPI_PAIR_RE.findall(call.group(1)):
            params[key] = quoted if quoted else number
        return params

    async def _post_conapi(self, referer: str, data: dict[str, str]) -> str:
        """POST the chapter parameters, retrying transient failures."""
        headers = {
            **self.headers,
            "Referer": referer,
            "Origin": self.BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }
        last_exc: BaseException | None = None
        for attempt in range(self._retry_times + 1):
            if self._rate_limiter:
                await self._rate_limiter.wait()
            try:
                resp = await self.session.post(
                    self.CONAPI_URL, data=data, headers=headers
                )
            except (TimeoutError, ConnectionError) as exc:
                last_exc = exc
            else:
                if resp.ok:
                    return resp.text
                self._register_shared_cooldown(resp.status, resp.headers)
                last_exc = HttpStatusError(self.CONAPI_URL, resp.status)
                if resp.status not in RETRYABLE_STATUS:
                    raise last_exc

            if attempt < self._retry_times:
                await self._retry_backoff(attempt)

        raise TransportError(
            self.CONAPI_URL, last_exc or RuntimeError("conapi request failed")
        )
