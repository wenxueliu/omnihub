"""Read an RSS 2.0, Atom or RDF (RSS 1.0) feed into normalized items.

Standard library only: ``xml.etree`` is enough for feeds, so the platform
adds no dependency. Article pages are not read here — a feed entry's ``url``
is meant to be handed to the ``web`` platform for full text.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET  # stdlib parser; DTDs are rejected below
from email.utils import parsedate_to_datetime
from datetime import timezone
from typing import Any, Optional

from omnihub.core.result import (
    NEED_SETUP,
    UPSTREAM_BROKEN,
    OmniHubError,
    make_item,
)

_HEADERS = {
    "Accept": "application/rss+xml, application/atom+xml, "
    "application/xml;q=0.9, text/xml;q=0.9, */*;q=0.8",
}
_ROOT_NAMES = frozenset({"rss", "feed", "rdf"})
_BLOCK_TAG = re.compile(
    r"</?(?:p|br|div|li|ul|ol|tr|td|th|h[1-6]|blockquote|pre|section|article)\b[^>]*>",
    re.IGNORECASE,
)
_ANY_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")
_DTD = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def _local(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def _child(node: ET.Element, *names: str) -> Optional[ET.Element]:
    for child in node:
        if _local(child.tag) in names:
            return child
    return None


def _inner(node: ET.Element) -> str:
    """Text of *node* even when it wraps XHTML (Atom ``type="xhtml"``)."""
    if len(node):
        return ET.tostring(node, encoding="unicode")
    return node.text or ""


def _plain(value: Optional[str]) -> Optional[str]:
    """HTML fragment or plain text -> readable text, one line per block."""
    if not value:
        return None
    text = _BLOCK_TAG.sub("\n", value)
    text = _ANY_TAG.sub("", text)
    text = html.unescape(text)
    lines = (_WHITESPACE.sub(" ", line).strip() for line in text.splitlines())
    text = "\n".join(line for line in lines if line)
    return text or None


def _value(node: ET.Element, *names: str) -> Optional[str]:
    child = _child(node, *names)
    return _plain(_inner(child)) if child is not None else None


def _link(node: ET.Element) -> Optional[str]:
    """RSS ``<link>text</link>`` or Atom ``<link rel="alternate" href=...>``."""
    fallback: Optional[str] = None
    for child in node:
        if _local(child.tag) != "link":
            continue
        href = (child.get("href") or "").strip()
        if href:
            if (child.get("rel") or "alternate").lower() == "alternate":
                return href
            fallback = fallback or href
        else:
            text = (child.text or "").strip()
            if text:
                fallback = fallback or text
    return fallback


def _author(node: ET.Element) -> Optional[str]:
    for name in ("creator", "author"):
        creator = _child(node, name)
        if creator is None:
            continue
        child = _child(creator, "name")  # Atom <author><name>
        value = _plain(_inner(child if child is not None else creator))
        if value:
            return value
    return None


def _date(node: ET.Element) -> Optional[str]:
    for name in ("published", "pubdate", "updated", "date"):
        raw = _value(node, name)
        if raw:
            break
    else:
        return None
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, OverflowError):
        return raw  # Already ISO 8601 (Atom) or otherwise unparsable.
    if parsed is None:
        return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _body(node: ET.Element) -> Optional[str]:
    # ``encoded`` is content:encoded, the full-text variant when present.
    for name in ("encoded", "content", "description", "summary"):
        value = _value(node, name)
        if value:
            return value
    return None


def _feed_title(root: ET.Element) -> Optional[str]:
    for node in root.iter():
        if _local(node.tag) in ("channel", "feed"):
            title = _value(node, "title")
            if title:
                return title
    return None


def read_feed(target: Any, *, params: Any = None, ctx: Any = None) -> list[dict]:
    if ctx is None:
        raise OmniHubError(NEED_SETUP, "rss read needs an HTTP context")
    url = str(target or "").strip()
    if not url:
        return []

    # ctx.http allows public HTTP(S) only: it validates the literal host, every
    # DNS answer and each redirect hop (SSRF guard lives there, not here).
    response = ctx.http(url, headers=_HEADERS)
    text = str(getattr(response, "text", "") or "").lstrip("﻿ \t\r\n")
    if _DTD.search(text):
        # Internal entities are the XXE / billion-laughs vector; feeds do not
        # need a DTD.
        raise OmniHubError(UPSTREAM_BROKEN, "refusing to parse a feed with a DTD")
    text = text.replace("&nbsp;", "&#160;")  # XML has no named HTML entities.
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        # Not XML: let another platform or the web reader try the target.
        return []
    if _local(root.tag) not in _ROOT_NAMES:
        return []

    feed = _feed_title(root)
    items: list[dict] = []
    for entry in root.iter():
        if _local(entry.tag) not in ("item", "entry"):
            continue
        guid = _value(entry, "guid", "id")
        items.append(
            make_item(
                title=_value(entry, "title"),
                url=_link(entry),
                author=_author(entry),
                published_at=_date(entry),
                text=_body(entry),
                raw={"feed": feed, "id": guid},
            )
        )
    return items
