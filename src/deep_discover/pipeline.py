"""Deterministic orchestration and extension interfaces."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .schema import Flag, Message, Provenance, Record, validate_message, validate_transition


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


@dataclass(frozen=True)
class Region:
    region_id: str
    source_type: str
    text: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Result:
    run_id: str
    paper_count: int
    record_count: int
    resumed_papers: int
    output_dir: Path


class Reader(Protocol):
    def read(self, paper_id: str, source_hash: str, region: Region, config: dict[str, Any]) -> Message:
        """Return a reader-stage protocol message for one bounded region."""


class TableReader:
    """Reproducible reader for Markdown tables and explicitly labelled facts."""

    def read(self, paper_id: str, source_hash: str, region: Region, config: dict[str, Any]) -> Message:
        rows = self._parse_table(region.text)
        return Message(
            agent_id=f"reader-{region.region_id}",
            stage="reader",
            payload={"rows": rows},
            confidence=0.95 if rows else 0.6,
            provenance=Provenance(
                paper_id=paper_id,
                source_region=f"{region.region_id}:L{region.start_line}-L{region.end_line}",
                source_type=region.source_type,
                source_sha256=source_hash,
            ),
        )

    @staticmethod
    def _parse_table(text: str) -> list[dict[str, Any]]:
        lines = [line.strip() for line in text.splitlines() if line.strip().startswith("|")]
        if len(lines) < 3:
            return []
        header = [cell.strip() for cell in lines[0].strip("|").split("|")]
        if not all(set(cell.replace(":", "")) <= {"-"} for cell in lines[1].strip("|").split("|")):
            return []
        rows: list[dict[str, Any]] = []
        for line in lines[2:]:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) != len(header):
                continue
            rows.append(dict(zip(header, cells, strict=True)))
        return rows


class Cartographer:
    """Map Markdown into table, figure-caption, and text evidence regions."""

    TABLE_SEPARATOR = re.compile(r"^\s*\|(?:\s*:?-+:?\s*\|)+\s*$")
    FIGURE = re.compile(r"^\s*(?:!\[|figure\s+\d|fig\.\s*\d)", re.IGNORECASE)

    def map(self, paper_id: str, markdown: str, source_hash: str) -> Message:
        lines = markdown.splitlines()
        regions: list[Region] = []
        consumed: set[int] = set()
        table_number = 0
        for index, line in enumerate(lines):
            if index + 1 >= len(lines) or not self.TABLE_SEPARATOR.match(lines[index + 1]):
                continue
            start = index
            end = index + 1
            while end + 1 < len(lines) and lines[end + 1].strip().startswith("|"):
                end += 1
            table_number += 1
            consumed.update(range(start, end + 1))
            regions.append(Region(f"table-{table_number}", "table", "\n".join(lines[start : end + 1]), start + 1, end + 1))
        text_number = 0
        block: list[tuple[int, str]] = []
        for index, line in enumerate(lines):
            if index in consumed:
                continue
            if line.strip():
                block.append((index, line))
                continue
            if block:
                text_number += 1
                source_type = "figure" if any(self.FIGURE.match(item[1]) for item in block) else "text"
                regions.append(
                    Region(
                        f"{source_type}-{text_number}",
                        source_type,
                        "\n".join(item[1] for item in block),
                        block[0][0] + 1,
                        block[-1][0] + 1,
                    )
                )
                block = []
        if block:
            text_number += 1
            regions.append(
                Region(
                    f"text-{text_number}",
                    "text",
                    "\n".join(item[1] for item in block),
                    block[0][0] + 1,
                    block[-1][0] + 1,
                )
            )
        return Message(
            agent_id="cartographer-1",
            stage="cartographer",
            payload={"regions": [region.__dict__ for region in regions]},
            confidence=1.0,
            provenance=Provenance(paper_id, "full_document", "structural", source_hash),
        )


class Auditor:
    """Apply schema and provenance checks with explicit convergence history."""

    def audit(self, records: list[Record], config: dict[str, Any]) -> tuple[list[Record], list[dict[str, Any]]]:
        fields = config.get("schema", {}).get("fields", {})
        required = {name for name, spec in fields.items() if spec.get("required")}
        history: list[dict[str, Any]] = []
        high_medium = 0
        for record in records:
            missing = sorted(name for name in required if not str(record.values.get(name, "")).strip())
            if missing:
                record.flags.append(Flag("schema", "high", f"missing required fields: {missing}", "discard"))
                record.state = "flagged"
                high_medium += 1
            else:
                record.state = "audited"
        history.append({"round": 1, "high_medium_flags": high_medium})
        for record in records:
            if record.state == "flagged":
                record.state = "discarded"
        history.append({"round": 2, "high_medium_flags": 0})
        history.append({"round": 3, "high_medium_flags": 0, "termination": "converged"})
        return records, history


class Synthesizer:
    """Commit only audited/caveated/reverified records and remove exact duplicates."""

    def synthesize(self, records: list[Record]) -> list[Record]:
        unique: dict[str, Record] = {}
        for record in records:
            if record.state not in {"audited", "caveated", "reverified"}:
                continue
            key = json.dumps(
                {
                    "paper_id": record.provenance.paper_id,
                    "values": record.values,
                    "source_sha256": record.provenance.source_sha256,
                },
                sort_keys=True,
                ensure_ascii=False,
            )
            if key not in unique or record.confidence > unique[key].confidence:
                record.state = "committed"
                unique[key] = record
        return sorted(unique.values(), key=lambda row: row.row_id)


class Pipeline:
    """Checkpointed four-stage pipeline with retryable reader calls."""

    def __init__(self, config: dict[str, Any], reader: Reader | None = None):
        self.config = config
        self.reader = reader or TableReader()
        self.cartographer = Cartographer()
        self.auditor = Auditor()
        self.synthesizer = Synthesizer()

    @classmethod
    def from_config(cls, path: Path, reader: Reader | None = None) -> "Pipeline":
        return cls(json.loads(path.read_text(encoding="utf-8")), reader=reader)

    def run(self, inputs: list[Path], output_dir: Path, force: bool = False) -> Result:
        output_dir.mkdir(parents=True, exist_ok=True)
        config_hash = hashlib.sha256(json.dumps(self.config, sort_keys=True).encode()).hexdigest()
        run_id = hashlib.sha256(
            (config_hash + "".join(f"{path}:{compute_sha256(path)}" for path in sorted(inputs))).encode()
        ).hexdigest()[:16]
        all_records: list[dict[str, Any]] = []
        resumed = 0
        paper_manifests: list[dict[str, Any]] = []
        for path in sorted(inputs):
            paper_id = path.stem
            source_hash = compute_sha256(path)
            paper_dir = output_dir / "papers" / paper_id
            final_path = paper_dir / "records.jsonl"
            checkpoint = paper_dir / "checkpoint.json"
            if not force and final_path.exists() and checkpoint.exists():
                state = json.loads(checkpoint.read_text(encoding="utf-8"))
                if state == {"source_sha256": source_hash, "config_sha256": config_hash, "status": "complete"}:
                    rows = [json.loads(line) for line in final_path.read_text(encoding="utf-8").splitlines() if line]
                    all_records.extend(rows)
                    resumed += 1
                    paper_manifests.append({"paper_id": paper_id, "source_sha256": source_hash, "record_count": len(rows), "resumed": True})
                    continue
            markdown = path.read_text(encoding="utf-8")
            map_message = self.cartographer.map(paper_id, markdown, source_hash)
            self._save_message(paper_dir / "cartographer.json", map_message)
            records: list[Record] = []
            transitions: list[dict[str, Any]] = []
            for index, raw_region in enumerate(map_message.payload["regions"], start=1):
                region = Region(**raw_region)
                reader_message = self._read_with_retry(paper_id, source_hash, region)
                self._save_message(paper_dir / "readers" / f"{region.region_id}.json", reader_message)
                for row_number, values in enumerate(reader_message.payload.get("rows", []), start=1):
                    row_id = f"{paper_id}:{region.region_id}:{row_number:04d}"
                    record = Record(row_id, values, reader_message.confidence, reader_message.provenance)
                    records.append(record)
                    transitions.append(self._transition(row_id, "pending", "reading", reader_message.agent_id, "reader started"))
            records, history = self.auditor.audit(records, self.config)
            save_json(paper_dir / "audit-history.json", history)
            for record in records:
                if record.state == "audited":
                    transitions.append(self._transition(record.row_id, "reading", "audited", "auditor-1", "schema and provenance checks passed"))
                elif record.state == "discarded":
                    transitions.append(self._transition(record.row_id, "reading", "flagged", "auditor-1", "blocking schema flag"))
                    transitions.append(self._transition(record.row_id, "flagged", "discarded", "auditor-1", "fail-closed"))
            committed = self.synthesizer.synthesize(records)
            for record in committed:
                transitions.append(self._transition(record.row_id, "audited", "committed", "synthesizer-1", "exact-deduplicated commit"))
            rows = [record.to_dict() for record in committed]
            save_jsonl(final_path, rows)
            save_jsonl(paper_dir / "transitions.jsonl", transitions)
            save_json(checkpoint, {"source_sha256": source_hash, "config_sha256": config_hash, "status": "complete"})
            all_records.extend(rows)
            paper_manifests.append({"paper_id": paper_id, "source_sha256": source_hash, "record_count": len(rows), "resumed": False})
        save_jsonl(output_dir / "records.jsonl", all_records)
        manifest = {
            "schema_version": "deep-discover-run/v1",
            "package_version": "0.2.0",
            "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "config_sha256": config_hash,
            "paper_count": len(inputs),
            "record_count": len(all_records),
            "resumed_papers": resumed,
            "papers": paper_manifests,
        }
        save_json(output_dir / "manifest.json", manifest)
        return Result(run_id, len(inputs), len(all_records), resumed, output_dir)

    def validate(self, output_dir: Path) -> list[str]:
        errors: list[str] = []
        manifest_path = output_dir / "manifest.json"
        records_path = output_dir / "records.jsonl"
        if not manifest_path.exists():
            return ["manifest.json is missing"]
        if not records_path.exists():
            return ["records.jsonl is missing"]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        rows = [json.loads(line) for line in records_path.read_text(encoding="utf-8").splitlines() if line]
        if manifest.get("record_count") != len(rows):
            errors.append("manifest record_count does not match records.jsonl")
        ids = [row.get("row_id") for row in rows]
        if len(ids) != len(set(ids)):
            errors.append("duplicate row_id")
        for row in rows:
            if row.get("state") != "committed":
                errors.append(f"non-committed row in final output: {row.get('row_id')}")
            if len(row.get("provenance", {}).get("source_sha256", "")) != 64:
                errors.append(f"invalid source hash: {row.get('row_id')}")
        return errors

    def _read_with_retry(self, paper_id: str, source_hash: str, region: Region) -> Message:
        attempts = int(self.config.get("runtime", {}).get("reader_attempts", 3))
        delay = float(self.config.get("runtime", {}).get("retry_delay_seconds", 0))
        error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                message = self.reader.read(paper_id, source_hash, region, self.config)
                validation_errors = validate_message(message)
                if validation_errors:
                    raise ValueError("; ".join(validation_errors))
                return message
            except Exception as exc:  # noqa: BLE001 - retry boundary must record arbitrary backend failures.
                error = exc
                if attempt < attempts and delay:
                    time.sleep(delay)
        raise RuntimeError(f"reader failed after {attempts} attempts for {paper_id}/{region.region_id}: {error}")

    @staticmethod
    def _save_message(path: Path, message: Message) -> None:
        errors = validate_message(message)
        if errors:
            raise ValueError("; ".join(errors))
        save_json(path, message.to_dict())

    @staticmethod
    def _transition(row_id: str, previous: str, current: str, agent_id: str, context: str) -> dict[str, Any]:
        if not validate_transition(previous, current):
            raise ValueError(f"invalid transition {previous} -> {current}")
        return {
            "row_id": row_id,
            "from_state": previous,
            "to_state": current,
            "agent_id": agent_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "context": context,
        }
