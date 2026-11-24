from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from omnihub.adapters.base import RawResult
from omnihub.adapters.builtin import BuiltinAdapter
from omnihub.core.config import DEFAULT_ROUTING
from omnihub.core.pipeline import run_action
from omnihub.core.registry import discover
from omnihub.core.result import (
    BAD_INPUT,
    NOT_FOUND,
    UPSTREAM_BROKEN,
    OmniHubError,
)

PLATFORMS = Path(__file__).resolve().parents[1] / "omnihub" / "platforms"


def _load():
    path = PLATFORMS / "arxiv" / "scripts" / "arxiv.py"
    spec = importlib.util.spec_from_file_location("test_arxiv", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fixture(name: str) -> str:
    return (PLATFORMS / "arxiv" / "fixtures" / name).read_text(encoding="utf-8")


_EMPTY_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom"
      xmlns="http://www.w3.org/2005/Atom">
  <title>arXiv Query</title>
  <opensearch:totalResults>0</opensearch:totalResults>
  <opensearch:startIndex>0</opensearch:startIndex>
</feed>
"""

_OLD_STYLE_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom"
      xmlns="http://www.w3.org/2005/Atom">
  <title>arXiv Query</title>
  <opensearch:totalResults>1</opensearch:totalResults>
  <entry>
    <id>http://arxiv.org/abs/hep-th/9901001v2</id>
    <title>Old style identifier</title>
    <link href="https://arxiv.org/abs/hep-th/9901001v2" rel="alternate" type="text/html"/>
    <link href="https://arxiv.org/pdf/hep-th/9901001v2" rel="related" type="application/pdf" title="pdf"/>
    <summary>An abstract.</summary>
    <category term="hep-th" scheme="http://arxiv.org/schemas/atom"/>
    <published>1999-01-01T00:00:00Z</published>
    <arxiv:primary_category term="hep-th"/>
    <author><name>Ada Lovelace</name></author>
  </entry>
</feed>
"""


class HttpStub:
    """Offline ctx: serves one fixture for metadata and one body for files."""

    def __init__(self, *, text: str = "", body: bytes = b""):
        self.text = text
        self.body = body
        self.http_calls: list[str] = []
        self.byte_calls: list[str] = []

    def http(self, url, *, headers=None, **kwargs):
        self.http_calls.append(url)
        return RawResult(text=self.text, content_type="application/atom+xml")

    def http_bytes(self, url, *, headers=None, **kwargs):
        self.byte_calls.append(url)
        return RawResult(body=self.body, text=None, content_type="application/pdf")


@pytest.fixture(autouse=True)
def _isolated_raw_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIHUB_RAW_DIR", str(tmp_path / "raw"))


# -- identifiers ---------------------------------------------------------


@pytest.mark.parametrize(
    "target, expected",
    [
        ("1706.03762", ("1706.03762", "")),
        ("1706.03762v7", ("1706.03762", "v7")),
        ("arXiv:1706.03762v7", ("1706.03762", "v7")),
        ("https://arxiv.org/abs/1706.03762", ("1706.03762", "")),
        ("http://www.arxiv.org/pdf/1706.03762v7.pdf", ("1706.03762", "v7")),
        ("https://arxiv.org/pdf/1706.03762v7?download=1", ("1706.03762", "v7")),
        ("https://arxiv.org/html/1706.03762v7#section", ("1706.03762", "v7")),
        ("hep-th/9901001", ("hep-th/9901001", "")),
        ("https://arxiv.org/abs/math.GT/0309136v1", ("math.GT/0309136", "v1")),
    ],
)
def test_parse_reference_accepts_ids_and_urls(target, expected):
    amx = _load()
    assert amx.parse_reference(target) == expected


@pytest.mark.parametrize(
    "target",
    [
        "",
        None,
        "quantum physics",
        "https://arxiv.org/list/cs.CL/recent",
        "https://example.com/abs/1706.03762",
        "1706.037",
        "1706/03762",
    ],
)
def test_parse_reference_rejects_non_paper_input(target):
    amx = _load()
    assert amx.parse_reference(target) is None


# -- search --------------------------------------------------------------


def test_search_builds_an_and_query_with_categories_and_dates():
    amx = _load()
    ctx = HttpStub(text=_fixture("search.xml"))

    items = amx.search(
        "large language model",
        params={
            "limit": 2,
            "categories": "cs.CL, cs.LG",
            "sort": "submitted",
            "order": "ascending",
            "date_from": "2023-01-01",
            "date_to": "2024-12-31",
        },
        ctx=ctx,
    )

    query = parse_qs(urlparse(ctx.http_calls[0]).query)
    assert urlparse(ctx.http_calls[0]).netloc == "export.arxiv.org"
    assert query["search_query"] == [
        '(all:"large" AND all:"language" AND all:"model") '
        "AND (cat:cs.CL OR cat:cs.LG) "
        "AND submittedDate:[20230101000000 TO 20241231235959]"
    ]
    assert query["max_results"] == ["2"]
    assert query["sortBy"] == ["submittedDate"]
    assert query["sortOrder"] == ["ascending"]
    assert len(items) == 2

    first = items[0]
    assert first["title"] == "Demystifying Instruction Mixing for Fine-tuning Large Language Models"
    assert first["url"] == "https://arxiv.org/abs/2312.10793v3"
    assert first["author"].startswith("Renxi Wang, Haonan Li")
    assert first["published_at"] == "2023-12-17T18:44:26Z"
    assert first["text"].startswith("Instruction tuning significantly enhances")
    raw = first["raw"]
    assert raw["id"] == "2312.10793v3"
    assert raw["base_id"] == "2312.10793"
    assert raw["primary_category"] == "cs.CL"
    assert raw["categories"] == ["cs.CL", "cs.AI"]
    assert raw["pdf_url"] == "https://arxiv.org/pdf/2312.10793v3"
    assert raw["comment"] == "Instruction Tuning, Large Language Model, Alignment"
    assert raw["total_results"] == 82685
    assert len(raw["authors"]) == 7


def test_search_keeps_advanced_syntax_and_quoted_phrases():
    amx = _load()
    ctx = HttpStub(text=_fixture("search.xml"))

    amx.search('ti:transformer AND cat:cs.CL', params={"limit": 1}, ctx=ctx)
    advanced = parse_qs(urlparse(ctx.http_calls[0]).query)["search_query"][0]
    assert advanced == "(ti:transformer AND cat:cs.CL)"

    ctx = HttpStub(text=_fixture("search.xml"))
    amx.search('"retrieval augmented generation"', params={"limit": 1}, ctx=ctx)
    phrase = parse_qs(urlparse(ctx.http_calls[0]).query)["search_query"][0]
    assert phrase == '(all:"retrieval augmented generation")'


def test_search_rejects_bad_categories_dates_and_empty_terms():
    amx = _load()
    ctx = HttpStub(text=_fixture("search.xml"))

    with pytest.raises(OmniHubError) as info:
        amx.search("llm", params={"categories": "cs.AI;cs.CL"}, ctx=ctx)
    assert info.value.code == BAD_INPUT

    with pytest.raises(OmniHubError) as info:
        amx.search("llm", params={"date_from": "yesterday"}, ctx=ctx)
    assert info.value.code == BAD_INPUT

    with pytest.raises(OmniHubError) as info:
        amx.search("llm", params={"date_from": "2025-01-01", "date_to": "2024-01-01"}, ctx=ctx)
    assert info.value.code == BAD_INPUT
    assert "date_from" in info.value.message

    with pytest.raises(OmniHubError) as info:
        amx.search('""', ctx=ctx)
    assert info.value.code == BAD_INPUT
    assert ctx.http_calls == []


def test_search_maps_an_invalid_payload_to_upstream_broken():
    amx = _load()
    with pytest.raises(OmniHubError) as info:
        amx.search("llm", ctx=HttpStub(text="<html>not atom</html>"))
    assert info.value.code == UPSTREAM_BROKEN


# -- read ----------------------------------------------------------------


def test_read_returns_metadata_abstract_and_links():
    amx = _load()
    ctx = HttpStub(text=_fixture("paper.xml"))

    items = amx.read("https://arxiv.org/abs/1706.03762v7", ctx=ctx)

    assert len(items) == 1
    item = items[0]
    assert item["title"] == "Attention Is All You Need"
    assert item["url"] == "https://arxiv.org/abs/1706.03762v7"
    assert item["published_at"] == "2017-06-12T17:57:34Z"
    text = item["text"]
    assert text.startswith("Authors: Ashish Vaswani")
    assert "arXiv: 1706.03762v7" in text
    assert "Comment: 15 pages, 5 figures" in text
    assert "PDF: https://arxiv.org/pdf/1706.03762v7" in text
    assert "Abstract:" in text
    assert "The dominant sequence transduction models" in text
    assert item["raw"]["id"] == "1706.03762v7"
    assert item["raw"]["authors"][0] == "Ashish Vaswani"
    assert "id_list=1706.03762v7" in ctx.http_calls[0]


def test_read_returns_no_items_for_a_non_paper_target():
    amx = _load()
    ctx = HttpStub(text=_fixture("paper.xml"))
    assert amx.read("https://arxiv.org/list/cs.CL/recent", ctx=ctx) == []
    assert ctx.http_calls == []


def test_read_reports_a_missing_paper():
    amx = _load()
    with pytest.raises(OmniHubError) as info:
        amx.read("2401.99999", ctx=HttpStub(text=_EMPTY_FEED))
    assert info.value.code == NOT_FOUND
    assert "2401.99999" in info.value.message


# -- download ------------------------------------------------------------


def test_download_writes_pdf_source_and_metadata(tmp_path):
    amx = _load()
    ctx = HttpStub(text=_fixture("paper.xml"), body=b"%PDF-1.5 fake paper")

    items = amx.download(
        params={"target": "1706.03762", "format": "both", "output_dir": str(tmp_path)},
        ctx=ctx,
    )

    assert len(items) == 1
    item = items[0]
    assert item["title"] == "Attention Is All You Need"
    pdf = tmp_path / "1706.03762v7.pdf"
    source = tmp_path / "1706.03762v7-src.tex"
    metadata = tmp_path / "1706.03762v7.json"
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert source.read_bytes() == b"%PDF-1.5 fake paper"
    sidecar = json.loads(metadata.read_text(encoding="utf-8"))
    assert sidecar["title"] == "Attention Is All You Need"
    assert sidecar["abstract"].startswith("The dominant sequence transduction models")
    assert sidecar["id"] == "1706.03762v7"
    assert item["raw"]["saved_files"] == [str(pdf), str(source), str(metadata)]
    assert [entry["format"] for entry in item["raw"]["files"]] == ["pdf", "src"]
    assert "Saved arXiv 1706.03762v7" in item["text"]
    assert ctx.byte_calls == [
        "https://arxiv.org/pdf/1706.03762v7",
        "https://arxiv.org/e-print/1706.03762v7",
    ]


def test_download_defaults_to_the_isolated_raw_dir(tmp_path):
    amx = _load()
    amx.download(params={"target": "1706.03762"}, ctx=HttpStub(text=_fixture("paper.xml"), body=b"%PDF-1.5 x"))
    assert (tmp_path / "raw" / "arxiv" / "1706.03762v7.pdf").is_file()


def test_download_reuses_an_existing_file_without_fetching(tmp_path):
    amx = _load()
    existing = tmp_path / "1706.03762v7.pdf"
    existing.write_bytes(b"%PDF-1.5 already here")
    ctx = HttpStub(text=_fixture("paper.xml"), body=b"%PDF-1.5 new")

    items = amx.download(params={"target": "1706.03762", "output_dir": str(tmp_path)}, ctx=ctx)

    assert existing.read_bytes() == b"%PDF-1.5 already here"
    assert ctx.byte_calls == []
    assert items[0]["raw"]["files"][0]["reused"] is True
    assert "reused" in items[0]["text"]

    # force re-fetches and replaces the file.
    amx.download(
        params={"target": "1706.03762", "output_dir": str(tmp_path), "force": True},
        ctx=ctx,
    )
    assert existing.read_bytes() == b"%PDF-1.5 new"
    assert ctx.byte_calls == ["https://arxiv.org/pdf/1706.03762v7"]


def test_download_reuses_an_existing_source_archive(tmp_path):
    amx = _load()
    archive = tmp_path / "1706.03762v7-src.tar.gz"
    archive.write_bytes(b"already downloaded")
    ctx = HttpStub(text=_fixture("paper.xml"), body=b"%PDF-1.5 new")

    items = amx.download(
        params={"target": "1706.03762", "format": "src", "output_dir": str(tmp_path)},
        ctx=ctx,
    )

    assert ctx.byte_calls == []
    saved = items[0]["raw"]["files"][0]
    assert saved["path"] == str(archive)
    assert saved["bytes"] == len(b"already downloaded")
    assert saved["reused"] is True


def test_download_keeps_old_style_ids_inside_the_output_dir(tmp_path):
    amx = _load()
    amx.download(
        params={"target": "hep-th/9901001v2", "output_dir": str(tmp_path)},
        ctx=HttpStub(text=_OLD_STYLE_FEED, body=b"%PDF-1.5 old"),
    )
    assert (tmp_path / "hep-th_9901001v2.pdf").is_file()
    assert not (tmp_path / "hep-th").exists()


def test_download_rejects_html_instead_of_a_pdf(tmp_path):
    amx = _load()
    with pytest.raises(OmniHubError) as info:
        amx.download(
            params={"target": "1706.03762", "output_dir": str(tmp_path)},
            ctx=HttpStub(text=_fixture("paper.xml"), body=b"<html>error</html>"),
        )
    assert info.value.code == UPSTREAM_BROKEN
    assert not (tmp_path / "1706.03762v7.pdf").exists()


def test_download_requires_an_arxiv_reference():
    amx = _load()
    with pytest.raises(OmniHubError) as info:
        amx.download(params={"target": "not a paper"}, ctx=HttpStub())
    assert info.value.code == BAD_INPUT
    assert "arXiv id" in info.value.message


# -- manifest wiring -----------------------------------------------------


class ActionCtx:
    timeout = 30

    def __init__(self, *, text: str, body: bytes = b""):
        self.text = text
        self.body = body

    def secret(self, name):
        return None

    def http(self, url, *, headers=None, **kwargs):
        return RawResult(text=self.text, content_type="application/atom+xml")

    def http_bytes(self, url, *, headers=None, **kwargs):
        return RawResult(body=self.body, text=None, content_type="application/pdf")


def test_run_action_download_dispatches_through_the_builtin_adapter(tmp_path):
    registry = discover(plugin_dirs=[], include_builtin=True)
    assert registry.errors == []
    assert registry.platforms["arxiv"].supports("download")

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="download",
        params={
            "target": "1706.03762",
            "format": "pdf",
            "output_dir": str(tmp_path / "out"),
        },
        ctx=ActionCtx(text=_fixture("paper.xml"), body=b"%PDF-1.5 wired"),
        platform="arxiv",
        adapters={"builtin": BuiltinAdapter()},
    )

    assert result["ok"] is True
    assert result["channel"] == "arxiv"
    assert result["action"] == "download"
    assert result["backend"] == "arxiv-api"
    assert result["items"][0]["platform"] == "arxiv"
    assert (tmp_path / "out" / "1706.03762v7.pdf").read_bytes() == b"%PDF-1.5 wired"


def test_run_action_search_normalizes_arxiv_items():
    registry = discover(plugin_dirs=[], include_builtin=True)
    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="search",
        params={"query": "large language model", "limit": 1},
        ctx=ActionCtx(text=_fixture("search.xml")),
        platform="arxiv",
        adapters={"builtin": BuiltinAdapter()},
    )

    assert result["ok"] is True
    assert result["channel"] == "arxiv"
    assert result["backend"] == "arxiv-api"
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["platform"] == "arxiv"
    assert item["source"] == "arxiv-api"
    assert item["raw"]["primary_category"] == "cs.CL"


def test_arxiv_urls_route_to_the_platform():
    from omnihub.core.router import build_plan

    registry = discover(plugin_dirs=[], include_builtin=True)
    plan = build_plan(
        registry,
        DEFAULT_ROUTING,
        action="read",
        url="https://arxiv.org/abs/1706.03762",
    )
    assert plan.platform_ids[0] == "arxiv"
    assert plan.platform_ids[-1] == "web"
