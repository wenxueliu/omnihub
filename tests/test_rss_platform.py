from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from omnihub.adapters.base import RawResult
from omnihub.core.result import UPSTREAM_BROKEN, OmniHubError

PLATFORMS = Path(__file__).resolve().parents[1] / "omnihub" / "platforms"


def _load():
    path = PLATFORMS / "rss" / "scripts" / "read.py"
    spec = importlib.util.spec_from_file_location("test_rss_read", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fixture(name: str) -> str:
    return (PLATFORMS / "rss" / "fixtures" / name).read_text(encoding="utf-8")


class HttpStub:
    def __init__(self, text: str):
        self.text = text
        self.calls: list[tuple[str, dict]] = []

    def http(self, url, *, headers=None, **kwargs):
        self.calls.append((url, dict(headers or {})))
        return RawResult(text=self.text, content_type="application/rss+xml")


def test_reads_rss_entries_and_prefers_content_encoded():
    module = _load()
    ctx = HttpStub(_fixture("feed.xml"))

    items = module.read_feed("https://example.com/feed.xml", ctx=ctx)

    assert [item["title"] for item in items] == ["Understanding asyncio", "Rust ownership"]
    first = items[0]
    assert first["url"] == "https://example.com/asyncio"
    assert first["author"] == "Ada"
    assert first["published_at"] == "2026-10-25T03:04:50Z"
    assert first["text"] == "First paragraph.\nSecond paragraph."
    assert first["raw"] == {"feed": "Example Blog", "id": "https://example.com/asyncio"}
    # +0800 is converted to UTC.
    assert items[1]["published_at"] == "2026-10-25T20:05:06Z"
    assert ctx.calls[0][1]["Accept"].startswith("application/rss+xml")


def test_reads_atom_entries_with_the_alternate_link():
    module = _load()

    items = module.read_feed("https://example.com/atom.xml", ctx=HttpStub(_fixture("atom.xml")))

    assert items == [
        {
            "title": "Typed",
            "url": "https://example.com/atom/typed",
            "author": "Grace",
            "published_at": "2026-10-25T03:04:50Z",
            "text": "Summary here.",
            "raw": {"feed": "Atom Example", "id": None},
        }
    ]


def test_reads_rdf_entries():
    module = _load()

    items = module.read_feed("https://example.com/rdf.xml", ctx=HttpStub(_fixture("rdf.xml")))

    assert len(items) == 1
    assert items[0]["title"] == "RDF item"
    assert items[0]["url"] == "https://example.com/rdf"
    assert items[0]["published_at"] == "2026-10-25T03:04:50Z"
    assert items[0]["raw"]["feed"] == "RDF Example"


def test_a_non_feed_returns_no_items():
    module = _load()
    assert module.read_feed("https://example.com/post", ctx=HttpStub("<html>hi</html>")) == []


def test_a_dtd_is_rejected():
    module = _load()
    feed = '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY a "b">]><rss/>'
    with pytest.raises(OmniHubError) as info:
        module.read_feed("https://example.com/feed.xml", ctx=HttpStub(feed))
    assert info.value.code == UPSTREAM_BROKEN
