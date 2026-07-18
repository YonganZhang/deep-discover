"""Metadata discovery adapters with a stable, auditable output schema."""

from __future__ import annotations

import hashlib
import json
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


Transport = Callable[[str, float], dict[str, Any]]


@dataclass(frozen=True)
class DiscoveredPaper:
    """Normalized bibliographic metadata returned by a discovery provider."""

    provider: str
    provider_id: str
    title: str
    publication_year: int | None
    doi: str | None
    landing_page_url: str | None
    open_access_url: str | None
    authors: list[str]
    source_title: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DiscoveryResult:
    """A saved discovery result and its reproducibility metadata."""

    query: str
    provider: str
    count: int
    output_path: Path
    query_sha256: str


def _http_json(url: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "deep-discover/0.2.0 (metadata discovery; contact via repository)",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _clean_doi(raw: Any) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if value.lower().startswith(prefix):
            value = value[len(prefix) :]
            break
    return value.lower()


def _crossref(query: str, limit: int, timeout: float, transport: Transport) -> list[DiscoveredPaper]:
    params = urllib.parse.urlencode(
        {
            "query.bibliographic": query,
            "rows": limit,
            "select": "DOI,title,author,published,container-title,URL,link",
        }
    )
    payload = transport(f"https://api.crossref.org/works?{params}", timeout)
    items = payload.get("message", {}).get("items", [])
    papers: list[DiscoveredPaper] = []
    for item in items:
        title = " ".join(item.get("title") or []).strip()
        if not title:
            continue
        date_parts = (item.get("published") or {}).get("date-parts") or []
        year = date_parts[0][0] if date_parts and date_parts[0] else None
        authors = [
            " ".join(part for part in (author.get("given"), author.get("family")) if part).strip()
            for author in item.get("author") or []
        ]
        links = item.get("link") or []
        oa_url = next(
            (
                link.get("URL")
                for link in links
                if "text/html" in str(link.get("content-type", "")).lower()
                or "application/pdf" in str(link.get("content-type", "")).lower()
            ),
            None,
        )
        doi = _clean_doi(item.get("DOI"))
        papers.append(
            DiscoveredPaper(
                provider="crossref",
                provider_id=doi or str(item.get("URL") or title),
                title=title,
                publication_year=int(year) if year is not None else None,
                doi=doi,
                landing_page_url=item.get("URL"),
                open_access_url=oa_url,
                authors=[author for author in authors if author],
                source_title=" ".join(item.get("container-title") or []).strip() or None,
            )
        )
    return papers


def _openalex(query: str, limit: int, timeout: float, transport: Transport) -> list[DiscoveredPaper]:
    params = urllib.parse.urlencode({"search": query, "per-page": limit})
    payload = transport(f"https://api.openalex.org/works?{params}", timeout)
    papers: list[DiscoveredPaper] = []
    for item in payload.get("results", []):
        title = str(item.get("display_name") or "").strip()
        if not title:
            continue
        primary_location = item.get("primary_location") or {}
        source = primary_location.get("source") or {}
        best_oa = item.get("best_oa_location") or {}
        authors = [
            str((entry.get("author") or {}).get("display_name") or "").strip()
            for entry in item.get("authorships") or []
        ]
        papers.append(
            DiscoveredPaper(
                provider="openalex",
                provider_id=str(item.get("id") or title),
                title=title,
                publication_year=item.get("publication_year"),
                doi=_clean_doi(item.get("doi")),
                landing_page_url=primary_location.get("landing_page_url") or item.get("id"),
                open_access_url=best_oa.get("pdf_url") or best_oa.get("landing_page_url"),
                authors=[author for author in authors if author],
                source_title=source.get("display_name"),
            )
        )
    return papers


def discover(
    query: str,
    provider: str,
    limit: int,
    output_path: Path,
    *,
    timeout: float = 30,
    transport: Transport = _http_json,
) -> DiscoveryResult:
    """Search bibliographic metadata and save normalized JSON with query lineage."""

    query = query.strip()
    if not query:
        raise ValueError("query cannot be empty")
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    providers = {"crossref": _crossref, "openalex": _openalex}
    if provider not in providers:
        raise ValueError(f"unsupported provider: {provider}")
    papers = providers[provider](query, limit, timeout, transport)
    query_sha256 = hashlib.sha256(
        json.dumps(
            {"query": query, "provider": provider, "limit": limit},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    payload = {
        "schema_version": "deep-discover-discovery/v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "query": query,
        "provider": provider,
        "requested_limit": limit,
        "returned_count": len(papers),
        "query_sha256": query_sha256,
        "papers": [paper.to_dict() for paper in papers],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return DiscoveryResult(query, provider, len(papers), output_path, query_sha256)
