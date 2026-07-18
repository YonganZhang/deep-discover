from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from deep_discover import Pipeline, discover
from deep_discover.schema import Message, Provenance, validate_message, validate_transition


ROOT = Path(__file__).resolve().parents[1]


def test_protocol_validation() -> None:
    message = Message(
        "reader-1",
        "reader",
        {"rows": []},
        0.9,
        Provenance("paper", "Table 1", "table", "a" * 64),
    )
    assert validate_message(message) == []
    assert validate_transition("pending", "reading")
    assert not validate_transition("pending", "committed")


def test_run_resume_and_validate(tmp_path: Path) -> None:
    pipeline = Pipeline.from_config(ROOT / "examples" / "domain-config.json")
    output = tmp_path / "run"
    first = pipeline.run([ROOT / "examples" / "paper.md"], output)
    assert first.paper_count == 1
    assert first.record_count == 2
    assert first.resumed_papers == 0
    assert pipeline.validate(output) == []
    second = pipeline.run([ROOT / "examples" / "paper.md"], output)
    assert second.record_count == 2
    assert second.resumed_papers == 1
    rows = [json.loads(line) for line in (output / "records.jsonl").read_text().splitlines()]
    assert all(row["state"] == "committed" for row in rows)
    assert {row["values"]["material"] for row in rows} == {"Example-A", "Example-B"}


def test_crossref_discovery_normalizes_and_records_query(tmp_path: Path) -> None:
    called: list[tuple[str, float]] = []

    def transport(url: str, timeout: float) -> dict:
        called.append((url, timeout))
        return {
            "message": {
                "items": [
                    {
                        "DOI": "10.1000/Example",
                        "title": ["An example paper"],
                        "author": [{"given": "Ada", "family": "Lovelace"}],
                        "published": {"date-parts": [[2025, 1, 2]]},
                        "container-title": ["Example Journal"],
                        "URL": "https://doi.org/10.1000/example",
                        "link": [
                            {
                                "URL": "https://example.org/paper.pdf",
                                "content-type": "application/pdf",
                            }
                        ],
                    }
                ]
            }
        }

    output = tmp_path / "discovery.json"
    result = discover(
        "pressure superconductivity",
        "crossref",
        10,
        output,
        timeout=4,
        transport=transport,
    )
    assert result.count == 1
    assert called[0][1] == 4
    query = parse_qs(urlparse(called[0][0]).query)
    assert query["query.bibliographic"] == ["pressure superconductivity"]
    payload = json.loads(output.read_text())
    assert payload["papers"][0]["doi"] == "10.1000/example"
    assert payload["papers"][0]["authors"] == ["Ada Lovelace"]
    assert payload["papers"][0]["open_access_url"].endswith(".pdf")
    assert len(payload["query_sha256"]) == 64


def test_openalex_discovery_normalizes_oa_location(tmp_path: Path) -> None:
    def transport(_url: str, _timeout: float) -> dict:
        return {
            "results": [
                {
                    "id": "https://openalex.org/W123",
                    "display_name": "A second paper",
                    "publication_year": 2024,
                    "doi": "https://doi.org/10.1000/second",
                    "authorships": [{"author": {"display_name": "Grace Hopper"}}],
                    "primary_location": {
                        "landing_page_url": "https://example.org/landing",
                        "source": {"display_name": "Another Journal"},
                    },
                    "best_oa_location": {"pdf_url": "https://example.org/second.pdf"},
                }
            ]
        }

    output = tmp_path / "openalex.json"
    result = discover("urban resilience", "openalex", 5, output, transport=transport)
    payload = json.loads(output.read_text())
    assert result.count == 1
    assert payload["papers"][0]["doi"] == "10.1000/second"
    assert payload["papers"][0]["source_title"] == "Another Journal"
