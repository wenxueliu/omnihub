"""arXiv search, paper reads, and PDF / LaTeX source downloads.

The query builder follows ``neardws/arxiv-research-assistant`` (MIT, see
``THIRD_PARTY.md``): plain keywords become ANDed ``all:"term"`` terms,
``categories`` become ``cat:`` filters joined with ``OR``, and an optional
date range becomes ``submittedDate:[...]``. Item fields keep the upstream
paper shape (id, authors, categories, primary category, PDF URL, comment,
journal reference).

Two upstream features are deliberately not ported: AI summaries and idea
generation need LLM keys and are the calling agent's job, and the ``arxiv`` /
pandas dependency stack is unnecessary for a source adapter. Everything here
is the standard library plus ``ctx.http`` / ``ctx.http_bytes``.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode

from omnihub.core.result import (
    BAD_INPUT,
    NEED_SETUP,
    NOT_FOUND,
    UPSTREAM_BROKEN,
    OmniHubError,
    make_item,
)

_API = "https://export.arxiv.org/api/query"
_PDF_URL = "https://arxiv.org/pdf/{ref}"
_SOURCE_URL = "https://arxiv.org/e-print/{ref}"

_ATOM_HEADERS = {
    "Accept": "application/atom+xml, application/xml;q=0.9, */*;q=0.8",
}
_RAW_DIR_ENV = "OMNIHUB_RAW_DIR"

#: arXiv caps a single API call at 100 results; the manifest repeats this so
#: a direct Python call is protected too.
_MAX_RESULTS = 100
#: Papers routinely exceed the 8 MiB default HTTP cap.
_DOWNLOAD_CAP = 32 * 1024 * 1024
_DOWNLOAD_TIMEOUT = 120.0
_MAX_AUTHORS = 20

_NEW_ID = re.compile(r"^(?P<base>\d{4}\.\d{4,5})(?P<version>v\d+)?$")
_OLD_ID = re.compile(
    r"^(?P<base>[a-z][a-z-]+(?:\.[A-Za-z][A-Za-z-]*)?/\d{7})(?P<version>v\d+)?$"
)
_URL_ID = re.compile(
    r"^https?://(?:www\.|export\.)?arxiv\.org/"
    r"(?:abs|pdf|html|format|e-print)/(?P<id>[^?#]+?)/?(?:[?#][^#]*)?$",
    re.IGNORECASE,
)
_ARXIV_PREFIX = re.compile(r"^arxiv:\s*", re.IGNORECASE)
_ENTRY_ID = re.compile(
    r"^https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/(?P<id>.+?)(?:\.pdf)?/?$",
    re.IGNORECASE,
)
_DTD = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")

#: Advanced syntax (field prefixes or explicit boolean operators) is passed
#: through untouched; anything else is built from quoted terms so that a
#: bare "deep learning" does not become the OR query arXiv would infer.
_FIELD_PREFIX = re.compile(
    r"(?:^|[\s(])(?:all|ti|au|abs|co|jr|cat|rn|id|doi|submittedDate|"
    r"lastUpdatedDate|comments|journal_ref|acm_class|msc_class|report_no):",
    re.IGNORECASE,
)
_BOOLEAN = re.compile(r"\b(?:ANDNOT|AND|OR)\b")
_TERM = re.compile(r'"[^"]*"|\S+')
_CATEGORY = re.compile(r"^[a-z][a-z-]*(?:\.[A-Za-z][A-Za-z-]*)?$")

_SORT_BY = {
    "relevance": "relevance",
    "submitted": "submittedDate",
    "updated": "lastUpdatedDate",
}
_SORT_ORDER = {"descending": "descending", "ascending": "ascending"}
_DATE_FORMATS = (
    ("%Y-%m-%dT%H:%M:%S", False),
    ("%Y-%m-%d %H:%M:%S", False),
    ("%Y-%m-%d", True),
    ("%Y%m%d%H%M%S", False),
    ("%Y%m%d", True),
)
_FORMATS = {"pdf", "src", "both"}


# -- arXiv identifiers ---------------------------------------------------


def parse_reference(target: Any) -> Optional[tuple[str, str]]:
    """Return ``(base_id, version)`` for an arXiv id, URL or ``arXiv:`` ref.

    ``version`` is ``"v3"`` style or an empty string. Anything that is not a
    paper reference returns ``None`` so a ``read`` can fall back to another
    platform.
    """
    value = str(target or "").strip()
    if not value:
        return None
    match = _URL_ID.match(value)
    if match:
        value = match.group("id")
        if value.lower().endswith(".pdf"):
            value = value[: -len(".pdf")]
    value = _ARXIV_PREFIX.sub("", value).strip()
    for pattern in (_NEW_ID, _OLD_ID):
        match = pattern.match(value)
        if match:
            return match.group("base"), match.group("version") or ""
    return None


def _file_stem(reference: str) -> str:
    """Old-style ids contain a slash; keep every artifact in one directory."""
    return reference.replace("/", "_")


# -- query building ------------------------------------------------------


def _categories(value: Any) -> list[str]:
    if value is None:
        return []
    pieces = re.split(r"[,\s]+", str(value).strip())
    found: list[str] = []
    invalid: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        if not _CATEGORY.match(piece):
            invalid.append(piece)
        elif piece not in found:
            found.append(piece)
    if invalid:
        raise OmniHubError(
            BAD_INPUT,
            "invalid arXiv category: " + ", ".join(invalid)
            + " (expected forms like cs.AI, cs.LG, hep-th)",
        )
    return found


def _date(value: Any, name: str, *, end_of_day: bool) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for pattern, date_only in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, pattern)
        except ValueError:
            continue
        if date_only:
            parsed = parsed.replace(
                hour=23 if end_of_day else 0,
                minute=59 if end_of_day else 0,
                second=59 if end_of_day else 0,
            )
        return parsed.replace(tzinfo=timezone.utc)
    raise OmniHubError(
        BAD_INPUT,
        f"{name} must be YYYY-MM-DD, YYYYMMDD or an ISO timestamp, got {text!r}",
    )


def _quote_terms(query: str) -> str:
    """Plain keywords -> ``all:"term" AND all:"term"``."""
    terms: list[str] = []
    for raw in _TERM.findall(query):
        term = raw.strip()
        if term.startswith('"') and term.endswith('"') and len(term) >= 2:
            term = term[1:-1]
        term = term.replace('"', "").strip()
        if term:
            terms.append(f'all:"{term}"')
    if not terms:
        raise OmniHubError(BAD_INPUT, "arxiv search query has no searchable terms")
    return " AND ".join(terms)


def build_search_query(
    query: str,
    categories: Optional[list[str]] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> str:
    """Combine keywords, category filters and a date range with ``AND``."""
    text = str(query or "").strip()
    if not text:
        raise OmniHubError(BAD_INPUT, "arxiv search requires a non-empty query")
    if _FIELD_PREFIX.search(text) or _BOOLEAN.search(text):
        parts = [f"({text})"]
    else:
        parts = [f"({_quote_terms(text)})"]

    if categories:
        cat_query = " OR ".join(f"cat:{category}" for category in categories)
        parts.append(f"({cat_query})")

    if date_from is not None or date_to is not None:
        start = date_from or datetime(1991, 1, 1, tzinfo=timezone.utc)
        end = date_to or datetime.now(timezone.utc)
        if start > end:
            raise OmniHubError(BAD_INPUT, "date_from must not be after date_to")
        parts.append(
            "submittedDate:["
            + start.strftime("%Y%m%d%H%M%S")
            + " TO "
            + end.strftime("%Y%m%d%H%M%S")
            + "]"
        )
    return " AND ".join(parts)


# -- Atom parsing --------------------------------------------------------


def _local(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def _child(node: ET.Element, *names: str) -> Optional[ET.Element]:
    wanted = {name.lower() for name in names}
    for child in node:
        if _local(child.tag) in wanted:
            return child
    return None


def _text(node: Optional[ET.Element]) -> Optional[str]:
    if node is None:
        return None
    value = _WHITESPACE.sub(" ", "".join(node.itertext())).strip()
    return value or None


def _value(node: ET.Element, *names: str) -> Optional[str]:
    return _text(_child(node, *names))


def _integer(node: Optional[ET.Element]) -> Optional[int]:
    value = _text(node)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _feed_root(ctx: Any, params: dict[str, Any]) -> ET.Element:
    """Call the export API and return a parsed Atom feed."""
    url = f"{_API}?{urlencode(params)}"
    raw = ctx.http(url, headers=_ATOM_HEADERS)
    text = str(getattr(raw, "text", "") or "").lstrip("\ufeff \t\r\n")
    if not text:
        raise OmniHubError(UPSTREAM_BROKEN, "arXiv returned an empty response")
    if _DTD.search(text):
        raise OmniHubError(UPSTREAM_BROKEN, "refusing to parse an arXiv feed with a DTD")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise OmniHubError(UPSTREAM_BROKEN, "arXiv returned invalid XML") from None
    if _local(root.tag) != "feed":
        raise OmniHubError(UPSTREAM_BROKEN, "arXiv returned an unexpected payload")
    return root


def _entries(root: ET.Element) -> list[ET.Element]:
    return [node for node in root if _local(node.tag) == "entry"]


def _authors(entry: ET.Element) -> list[str]:
    names: list[str] = []
    for node in entry:
        if _local(node.tag) != "author":
            continue
        name = _value(node, "name")
        if name:
            names.append(name)
    return names


def _categories_of(entry: ET.Element) -> list[str]:
    terms: list[str] = []
    for node in entry:
        if _local(node.tag) != "category":
            continue
        term = str(node.get("term") or "").strip()
        if term and term not in terms:
            terms.append(term)
    return terms


def _primary_category(entry: ET.Element) -> Optional[str]:
    node = _child(entry, "primary_category")
    if node is None:
        return None
    return str(node.get("term") or "").strip() or None


def _links(entry: ET.Element) -> tuple[Optional[str], Optional[str]]:
    """Return ``(abstract_url, pdf_url)`` from the entry's link elements."""
    abstract: Optional[str] = None
    pdf: Optional[str] = None
    for node in entry:
        if _local(node.tag) != "link":
            continue
        href = str(node.get("href") or "").strip()
        if not href:
            continue
        if (node.get("title") or "").lower() == "pdf" or node.get(
            "type"
        ) == "application/pdf":
            pdf = pdf or href
        elif (node.get("rel") or "alternate").lower() == "alternate":
            abstract = abstract or href
    return abstract, pdf


def _entry_item(
    entry: ET.Element,
    *,
    total_results: Optional[int] = None,
    start_index: Optional[int] = None,
) -> dict:
    entry_id = _value(entry, "id") or ""
    # Old-style ids contain a slash (hep-th/9901001v2), so a plain
    # ``rsplit`` would drop the archive prefix.
    match = _ENTRY_ID.match(entry_id)
    if match:
        reference = match.group("id")
    else:
        reference = entry_id.rstrip("/").rsplit("/", 1)[-1] if entry_id else ""
    abstract_url, pdf_url = _links(entry)
    authors = _authors(entry)
    primary = _primary_category(entry)
    item = make_item(
        title=_value(entry, "title"),
        url=abstract_url or (f"https://arxiv.org/abs/{reference}" if reference else None),
        author=", ".join(authors[:_MAX_AUTHORS])
        + (", et al." if len(authors) > _MAX_AUTHORS else "")
        or None,
        published_at=_value(entry, "published"),
        text=_value(entry, "summary"),
        raw={
            "id": reference,
            "base_id": re.sub(r"v\d+$", "", reference),
            "authors": authors,
            "categories": _categories_of(entry),
            "primary_category": primary,
            "updated": _value(entry, "updated"),
            "pdf_url": pdf_url or (_PDF_URL.format(ref=reference) if reference else None),
            "comment": _value(entry, "comment"),
            "journal_ref": _value(entry, "journal_ref"),
            "doi": _value(entry, "doi"),
            "total_results": total_results,
            "start_index": start_index,
        },
    )
    return item


def _paper_text(item: dict) -> str:
    raw = item.get("raw") or {}
    authors = raw.get("authors") or []
    categories = raw.get("categories") or []
    lines: list[str] = []
    if authors:
        shown = ", ".join(authors[:_MAX_AUTHORS])
        if len(authors) > _MAX_AUTHORS:
            shown += f", et al. ({len(authors)} authors)"
        lines.append(f"Authors: {shown}")
    header: list[str] = []
    if raw.get("id"):
        header.append(f"arXiv: {raw['id']}")
    if raw.get("primary_category"):
        header.append(f"primary {raw['primary_category']}")
    if header:
        lines.append("  ·  ".join(header))
    if categories:
        lines.append("Categories: " + ", ".join(categories))
    stamps = []
    if item.get("published_at"):
        stamps.append(f"published {item['published_at']}")
    if raw.get("updated"):
        stamps.append(f"updated {raw['updated']}")
    if stamps:
        lines.append("  ·  ".join(stamps))
    if raw.get("comment"):
        lines.append(f"Comment: {raw['comment']}")
    if raw.get("journal_ref"):
        lines.append(f"Journal ref: {raw['journal_ref']}")
    if raw.get("doi"):
        lines.append(f"DOI: {raw['doi']}")
    if item.get("url"):
        lines.append(f"Abs: {item['url']}")
    if raw.get("pdf_url"):
        lines.append(f"PDF: {raw['pdf_url']}")
    lines.extend(["", "Abstract:", str(item.get("text") or "").strip()])
    return "\n".join(lines).strip()


# -- actions -------------------------------------------------------------


def _int_param(values: dict[str, Any], name: str, default: int) -> int:
    value = values.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise OmniHubError(BAD_INPUT, f"{name} must be an integer") from None


def _bool_param(values: dict[str, Any], name: str) -> bool:
    value = values.get(name, False)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _choice(values: dict[str, Any], name: str, default: str, mapping: dict[str, str]) -> str:
    value = str(values.get(name) or default).strip().lower()
    if value not in mapping:
        allowed = ", ".join(sorted(mapping))
        raise OmniHubError(BAD_INPUT, f"{name} must be one of {allowed}")
    return mapping[value]


def _needs_context(ctx: Any, action: str) -> None:
    if ctx is None:
        raise OmniHubError(NEED_SETUP, f"arxiv {action} needs an HTTP context")


def search(query: Any, limit: int = 10, params: Any = None, ctx: Any = None) -> list[dict]:
    """Search arXiv and return one item per paper."""
    _needs_context(ctx, "search")
    values = dict(params or {})
    text = str(values.get("query") or query or "").strip()
    if not text:
        raise OmniHubError(BAD_INPUT, "arxiv search requires a non-empty query")
    limit_n = max(1, min(_int_param(values, "limit", limit), _MAX_RESULTS))
    start = max(0, _int_param(values, "start", 0))
    sort_by = _choice(values, "sort", "relevance", _SORT_BY)
    sort_order = _choice(values, "order", "descending", _SORT_ORDER)
    categories = _categories(values.get("categories"))
    date_from = _date(values.get("date_from"), "date_from", end_of_day=False)
    date_to = _date(values.get("date_to"), "date_to", end_of_day=True)

    root = _feed_root(
        ctx,
        {
            "search_query": build_search_query(text, categories, date_from, date_to),
            "start": start,
            "max_results": limit_n,
            "sortBy": sort_by,
            "sortOrder": sort_order,
        },
    )
    total = _integer(_child(root, "totalResults"))
    start_index = _integer(_child(root, "startIndex"))
    items = [
        _entry_item(entry, total_results=total, start_index=start_index)
        for entry in _entries(root)
    ]
    return items[:limit_n]


def read(target: Any, params: Any = None, ctx: Any = None) -> list[dict]:
    """Read one paper as metadata plus abstract."""
    values = dict(params or {})
    reference = parse_reference(values.get("target") or target)
    if reference is None:
        # Not a paper reference: let the generic web reader try the URL.
        return []
    _needs_context(ctx, "read")
    base, version = reference
    root = _feed_root(ctx, {"id_list": f"{base}{version}", "max_results": 1})
    entries = _entries(root)
    if not entries:
        raise OmniHubError(NOT_FOUND, f"arXiv paper {base}{version} does not exist")
    item = _entry_item(entries[0])
    item["text"] = _paper_text(item)
    return [item]


def _output_dir(value: Any) -> Path:
    if value:
        return Path(str(value)).expanduser()
    override = os.environ.get(_RAW_DIR_ENV)
    base = Path(override).expanduser() if override else Path.cwd() / "_raw"
    return base / "arxiv"


def _write(path: Path, body: bytes, *, kind: str, reused: bool = False) -> dict:
    """Write one artifact atomically and describe it for the result item."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if reused:
            size = path.stat().st_size
        else:
            partial = path.with_name(path.name + ".part")
            partial.write_bytes(body)
            os.replace(partial, path)
            size = len(body)
    except OSError as exc:
        raise OmniHubError(BAD_INPUT, f"cannot write {path}: {exc}") from None
    return {
        "path": str(path),
        "format": kind,
        "bytes": size,
        "reused": reused,
    }


def _fetch_bytes(ctx: Any, url: str, *, accept: str) -> bytes:
    raw = ctx.http_bytes(
        url,
        headers={"Accept": accept},
        timeout=_DOWNLOAD_TIMEOUT,
        max_bytes=_DOWNLOAD_CAP,
    )
    body = getattr(raw, "body", None)
    if not body:
        raise OmniHubError(UPSTREAM_BROKEN, f"arXiv returned an empty file for {url}")
    return body


def download(params: Any = None, ctx: Any = None) -> list[dict]:
    """Download a paper's PDF and/or LaTeX source into the raw directory."""
    values = dict(params or {})
    _needs_context(ctx, "download")
    reference = parse_reference(values.get("target"))
    if reference is None:
        raise OmniHubError(
            BAD_INPUT,
            "arxiv download needs an arXiv id or URL "
            "(for example 1706.03762 or https://arxiv.org/abs/1706.03762)",
        )
    fmt = str(values.get("format") or "pdf").strip().lower()
    if fmt not in _FORMATS:
        raise OmniHubError(
            BAD_INPUT, "format must be one of " + ", ".join(sorted(_FORMATS))
        )
    force = _bool_param(values, "force")
    base, version = reference

    # Resolve the canonical (versioned) id first: it names the files and
    # makes a missing paper a clean NOT_FOUND instead of a bare 404.
    root = _feed_root(ctx, {"id_list": f"{base}{version}", "max_results": 1})
    entries = _entries(root)
    if not entries:
        raise OmniHubError(NOT_FOUND, f"arXiv paper {base}{version} does not exist")
    item = _entry_item(entries[0])
    raw = item["raw"]
    canonical = str(raw.get("id") or f"{base}{version}")
    stem = _file_stem(canonical)
    directory = _output_dir(values.get("output_dir"))

    files: list[dict] = []
    if fmt in {"pdf", "both"}:
        path = directory / f"{stem}.pdf"
        if path.exists() and not force:
            files.append(_write(path, b"", kind="pdf", reused=True))
        else:
            body = _fetch_bytes(
                ctx, _PDF_URL.format(ref=canonical), accept="application/pdf"
            )
            if not body.startswith(b"%PDF-"):
                raise OmniHubError(
                    UPSTREAM_BROKEN,
                    "arXiv did not return a PDF (an HTML error page was served instead)",
                )
            files.append(_write(path, body, kind="pdf"))
    if fmt in {"src", "both"}:
        existing = None
        if not force:
            # The saved suffix depends on the e-print body, so look for both
            # forms before spending a request on a file we already have.
            existing = next(
                (
                    directory / f"{stem}-src{suffix}"
                    for suffix in (".tar.gz", ".tex")
                    if (directory / f"{stem}-src{suffix}").is_file()
                ),
                None,
            )
        if existing is not None:
            files.append(_write(existing, b"", kind="src", reused=True))
        else:
            body = _fetch_bytes(
                ctx,
                _SOURCE_URL.format(ref=canonical),
                accept="application/x-eprint-tar, application/gzip, */*;q=0.8",
            )
            suffix = ".tar.gz" if body.startswith(b"\x1f\x8b") else ".tex"
            path = directory / f"{stem}-src{suffix}"
            files.append(_write(path, body, kind="src"))

    meta_path = directory / f"{stem}.json"
    metadata = {key: value for key, value in raw.items() if value is not None}
    metadata.update(
        {
            "title": item.get("title"),
            "abstract": item.get("text"),
            "url": item.get("url"),
            "published_at": item.get("published_at"),
            "files": [entry["path"] for entry in files],
        }
    )
    _write(
        meta_path,
        (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        kind="metadata",
    )

    raw["saved_files"] = [entry["path"] for entry in files] + [str(meta_path)]
    raw["files"] = files
    raw["metadata_file"] = str(meta_path)
    summary = "\n".join(
        f"- {entry['format']}: {entry['path']} ({entry['bytes']} bytes"
        + (", reused)" if entry["reused"] else ")")
        for entry in files
    )
    item["text"] = (
        f"Saved arXiv {canonical} to {directory}:\n{summary}\n"
        f"- metadata: {meta_path}\n\n{_paper_text(item)}"
    )
    return [item]
