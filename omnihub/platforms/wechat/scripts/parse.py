"""Parse a WeChat article from the direct HTTP response.

``mp.weixin.qq.com/s/<id>`` pages are server-rendered: the metadata lives in a
few ``var`` declarations and the body in ``#js_content``. The page is served to
ordinary desktop-browser user agents, while non-browser clients are redirected
to ``/mp/wappoc_appmsgcaptcha`` and WeChat's own mobile client gets a redirect
that only resolves inside the app. The direct-HTTP source therefore sends a
desktop Chrome user agent and leaves the browser source as the fallback.

Failure mapping mirrors the browser reader:

* deleted or removed articles are ``NOT_FOUND`` (retrying elsewhere cannot help);
* verification and risk-control pages are ``UPSTREAM_BROKEN`` so the pipeline
  can still try the browser source;
* a page without ``#js_content`` and without a known marker is
  ``UPSTREAM_BROKEN`` for the same reason.
"""

from __future__ import annotations

import html as html_lib
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any, Optional

from omnihub.core.result import (
    BAD_INPUT,
    NOT_FOUND,
    UPSTREAM_BROKEN,
    OmniHubError,
    make_item,
    unix_to_iso,
)

#: Pages WeChat serves instead of the article. Checked before the body so a
#: missing ``#js_content`` is explained instead of reported as an empty read.
_NOT_FOUND_MARKERS = (
    "该内容已被发布者删除",
    "此内容因违规无法查看",
    "该公众号已迁移",
    "该文章已被删除",
    "内容已被删除",
    "已停止访问该网页",
    # A malformed or unknown /s/<id> renders WeChat's generic error shell.
    "参数错误",
    "该链接已过期",
    "链接已过期",
)
_BLOCKED_MARKERS = (
    "环境异常",
    "完成验证后即可继续访问",
    "访问过于频繁",
    "请输入验证码",
    "请在微信客户端打开",
)
_BLOCKED_URL = re.compile(r"wappoc_appmsgcaptcha|poc_token|secitptpage", re.IGNORECASE)

#: Block-level tags that end a paragraph of article text.
_BLOCK_TAGS = {
    "p",
    "section",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "blockquote",
    "pre",
    "table",
    "tr",
    "figure",
}
_SKIP_TAGS = {"script", "style", "noscript", "svg"}


def _js_string(html: str, name: str) -> Optional[str]:
    """Read ``var name = '...'`` without executing any JavaScript."""
    pattern = rf"var\s+{re.escape(name)}\s*=\s*(['\"])((?:[^\\]|\\.)*?)\1"
    match = re.search(pattern, html, re.S)
    if match is None:
        return None
    value = html_lib.unescape(match.group(2))
    value = re.sub(r"\\(['\"\\/])", r"\1", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def _first(html: str, patterns: list[str], *, strip_tags: bool = False) -> Optional[str]:
    for pattern in patterns:
        match = re.search(pattern, html, re.S | re.IGNORECASE)
        if match is None:
            continue
        value = match.group(1)
        if strip_tags:
            value = re.sub(r"<[^>]+>", " ", value)
        value = html_lib.unescape(re.sub(r"\s+", " ", value)).strip()
        if value:
            return value
    return None


def _title(html: str) -> Optional[str]:
    return (
        _js_string(html, "msg_title")
        or _first(html, [r'id="activity-name"[^>]*>(.*?)</h1>'], strip_tags=True)
        or _first(html, [r'class="rich_media_title"[^>]*>(.*?)</h1>'], strip_tags=True)
        or _first(html, [r'<meta\s+property="og:title"\s+content="(.*?)"'])
        or _first(html, [r"<title>(.*?)</title>"], strip_tags=True)
    )


def _published_at(html: str) -> Optional[str]:
    stamp = _js_string(html, "ct") or _js_string(html, "create_time")
    if stamp and stamp.isdigit():
        return unix_to_iso(stamp)
    readable = _first(html, [r'id="publish_time"[^>]*>(.*?)<'], strip_tags=True)
    if not readable:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y年%m月%d日"):
        try:
            parsed = datetime.strptime(readable, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=timezone(timedelta(hours=8))).isoformat()
    return readable


class _ContentExtractor(HTMLParser):
    """Turn the ``#js_content`` subtree into paragraph text with image links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._depth = 0
        self._inside = False
        self._skip = 0
        self._parts: list[str] = []
        self._images: list[str] = []
        self._seen_images: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attributes = dict(attrs)
        if tag == "div" and attributes.get("id") == "js_content":
            self._inside = True
            self._depth = 1
            return
        if not self._inside:
            return
        if tag == "div":
            self._depth += 1
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n\n")
        elif tag == "br":
            self._parts.append("\n")
        elif tag == "img":
            source = attributes.get("data-src") or attributes.get("src") or ""
            if source and not source.startswith("data:") and source not in self._seen_images:
                self._seen_images.add(source)
                self._images.append(source)
                self._parts.append(f"\n\n![图片{len(self._images)}]({source})\n\n")
        elif tag in ("strong", "b"):
            self._parts.append("**")
        elif tag in ("em", "i"):
            self._parts.append("*")

    def handle_endtag(self, tag: str) -> None:
        if not self._inside:
            return
        if tag == "div":
            self._depth -= 1
            if self._depth <= 0:
                self._inside = False
                self._depth = 0
            return
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n\n")
        elif tag in ("strong", "b"):
            self._parts.append("**")
        elif tag in ("em", "i"):
            self._parts.append("*")

    def handle_data(self, data: str) -> None:
        if self._inside and not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        body = "".join(self._parts)
        body = body.replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
        body = re.sub(r"[ \t\r\f\v]+", " ", body)
        lines = [line.strip() for line in body.split("\n")]
        body = "\n".join(lines)
        body = re.sub(r"\n{3,}", "\n\n", body)
        return body.strip()

    @property
    def images(self) -> list[str]:
        return list(self._images)


def _extract(html: str) -> tuple[str, list[str]]:
    extractor = _ContentExtractor()
    extractor.feed(html)
    extractor.close()
    return extractor.text(), extractor.images


def wechat_article(raw: Any, *, action: Any = None, ctx: Any = None) -> list[dict]:
    """Build one article item from a direct HTTP response."""
    page = str(getattr(raw, "text", "") or "")
    meta = getattr(raw, "meta", {}) or {}
    final_url = str(meta.get("url") or "")
    if not page.strip():
        raise OmniHubError(UPSTREAM_BROKEN, "WeChat returned an empty response")

    if _BLOCKED_URL.search(final_url):
        raise OmniHubError(
            UPSTREAM_BROKEN,
            "WeChat redirected the read to an environment verification page; "
            "the browser source may still read the article",
        )

    text, images = _extract(page)
    if not text:
        # Only pages without a body are classified by their wording: an article
        # about 「环境异常」 must still read as an article.
        if any(marker in page for marker in _BLOCKED_MARKERS):
            raise OmniHubError(
                UPSTREAM_BROKEN,
                "WeChat returned an environment verification page; "
                "the browser source may still read the article",
            )
        if any(marker in page for marker in _NOT_FOUND_MARKERS):
            raise OmniHubError(NOT_FOUND, "the WeChat article is no longer available")
        raise OmniHubError(
            UPSTREAM_BROKEN, "the WeChat response has no article body (#js_content)"
        )

    params = meta.get("params") or {}
    target = params.get("target")
    if not target:
        raise OmniHubError(BAD_INPUT, "the wechat read action needs a target URL")

    account = _js_string(page, "nickname") or _first(
        page, [r'id="js_name"[^>]*>(.*?)<'], strip_tags=True
    )
    author_name = _js_string(page, "author") or _first(
        page, [r'id="js_author_name"[^>]*>(.*?)<'], strip_tags=True
    )
    return [
        make_item(
            title=_title(page),
            url=final_url or target,
            # Mirror the browser reader: the account is the citable author.
            author=account or author_name,
            published_at=_published_at(page),
            text=text,
            raw={
                "account": account,
                "author_name": author_name,
                "images": images,
                "final_url": final_url,
            },
        )
    ]
