"""Protocol models and fail-closed validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


STAGES = {"cartographer", "reader", "auditor", "verifier", "synthesizer"}
SOURCE_TYPES = {
    "table",
    "figure",
    "text",
    "supplement",
    "structural",
    "synthesized",
}
ROW_STATES = {
    "pending",
    "reading",
    "audited",
    "flagged",
    "reverified",
    "discarded",
    "caveated",
    "committed",
}


@dataclass(frozen=True)
class Provenance:
    paper_id: str
    source_region: str
    source_type: str
    source_sha256: str


@dataclass
class Message:
    agent_id: str
    stage: str
    payload: dict[str, Any] | list[Any]
    confidence: float
    provenance: Provenance

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Flag:
    check_id: str
    severity: str
    reason: str
    requested_action: str


@dataclass
class Record:
    row_id: str
    values: dict[str, Any]
    confidence: float
    provenance: Provenance
    state: str = "reading"
    flags: list[Flag] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_message(message: Message) -> list[str]:
    errors: list[str] = []
    if not message.agent_id.strip():
        errors.append("agent_id is empty")
    if message.stage not in STAGES:
        errors.append(f"invalid stage: {message.stage}")
    if not 0 <= message.confidence <= 1:
        errors.append("confidence must be in [0, 1]")
    if not isinstance(message.payload, (dict, list)):
        errors.append("payload must be an object or array")
    if not message.provenance.paper_id.strip():
        errors.append("provenance.paper_id is empty")
    if not message.provenance.source_region.strip():
        errors.append("provenance.source_region is empty")
    if message.provenance.source_type not in SOURCE_TYPES:
        errors.append(f"invalid source_type: {message.provenance.source_type}")
    if len(message.provenance.source_sha256) != 64:
        errors.append("provenance.source_sha256 is not SHA-256")
    return errors


def validate_transition(previous: str, current: str) -> bool:
    allowed = {
        "pending": {"reading"},
        "reading": {"audited", "flagged"},
        "audited": {"committed"},
        "flagged": {"reverified", "discarded", "caveated"},
        "reverified": {"audited", "committed"},
        "caveated": {"committed"},
        "discarded": set(),
        "committed": set(),
    }
    return previous in ROW_STATES and current in allowed[previous]
