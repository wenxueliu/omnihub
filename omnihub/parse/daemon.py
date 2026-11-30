"""Parsers for the daemon adapter's composite results.

``read`` returns ``{url, title, text, truncated, truncated_reason, pages}``.
The page text is already accessibility-tree text, so the only job here is to
shape it into an item and refuse an empty page instead of reporting success
with no content.

``chat`` returns one assistant answer plus the conversation URL. The URL is the
item URL on purpose: it is the handle a caller stores to continue the same
conversation later.
"""

from __future__ import annotations

from typing import Any

from omnihub.core.result import UPSTREAM_BROKEN, OmniHubError, make_item


def daemon_page(raw: Any, *, action: Any = None, ctx: Any = None) -> list[dict]:
    data = getattr(raw, "data", None)
    if not isinstance(data, dict):
        raise OmniHubError(UPSTREAM_BROKEN, "browser reader returned no structured page")
    text = str(data.get("text") or "").strip()
    if not text:
        raise OmniHubError(UPSTREAM_BROKEN, "browser reader returned an empty page")
    params = getattr(raw, "meta", {}).get("params") or {}
    return [
        make_item(
            title=data.get("title"),
            url=data.get("url") or params.get("target"),
            text=text,
            raw={
                "pages": data.get("pages"),
                "truncated": data.get("truncated"),
                "truncated_reason": data.get("truncated_reason"),
            },
        )
    ]


def daemon_chat(raw: Any, *, action: Any = None, ctx: Any = None) -> list[dict]:
    """Shape one browser-chat answer into an item.

    The adapter has already raised for login walls, captchas and empty
    answers; this parser keeps the conversation handle and streaming
    metadata and refuses an empty answer from a stale page.
    """
    data = getattr(raw, "data", None)
    if not isinstance(data, dict):
        raise OmniHubError(UPSTREAM_BROKEN, "browser chat returned no structured answer")
    text = str(data.get("text") or "").strip()
    if not text:
        raise OmniHubError(UPSTREAM_BROKEN, "browser chat returned an empty answer")
    params = getattr(raw, "meta", {}).get("params") or {}
    return [
        make_item(
            title=data.get("title"),
            url=data.get("url") or params.get("url") or params.get("target"),
            text=text,
            raw={
                "conversation_id": data.get("conversation_id"),
                "message_count": data.get("message_count"),
                "stable": data.get("stable"),
                "truncated": data.get("truncated"),
                "truncated_reason": data.get("truncated_reason"),
                "elapsed_ms": data.get("elapsed_ms"),
                "initial_url": data.get("initial_url"),
                "url_changed": data.get("url_changed"),
            },
        )
    ]
