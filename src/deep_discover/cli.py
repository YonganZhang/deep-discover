"""Command-line interface."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .discovery import discover
from .pipeline import Pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deep-discover")
    sub = parser.add_subparsers(dest="command", required=True)
    discovery = sub.add_parser("discover", help="search Crossref or OpenAlex metadata")
    discovery.add_argument("--query", required=True)
    discovery.add_argument("--provider", choices=("crossref", "openalex"), default="crossref")
    discovery.add_argument("--limit", type=int, default=20)
    discovery.add_argument("--output", type=Path, required=True)
    discovery.add_argument("--timeout", type=float, default=30)
    run = sub.add_parser("run", help="run the four-stage pipeline")
    run.add_argument("--config", type=Path, required=True)
    run.add_argument("--input", type=Path, nargs="+", required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--force", action="store_true")
    validate = sub.add_parser("validate", help="validate a completed run")
    validate.add_argument("--run", type=Path, required=True)
    validate.add_argument("--config", type=Path, default=None)
    return parser


def run_cli() -> int:
    args = build_parser().parse_args()
    if args.command == "discover":
        result = discover(
            args.query,
            args.provider,
            args.limit,
            args.output,
            timeout=args.timeout,
        )
        print(
            json.dumps(
                {
                    "provider": result.provider,
                    "papers": result.count,
                    "query_sha256": result.query_sha256,
                    "output": str(result.output_path),
                }
            )
        )
        return 0
    if args.command == "run":
        pipeline = Pipeline.from_config(args.config)
        result = pipeline.run(args.input, args.output, force=args.force)
        print(json.dumps({"run_id": result.run_id, "papers": result.paper_count, "records": result.record_count, "resumed": result.resumed_papers}))
        return 0
    config = args.config or Path(__file__).resolve().parents[2] / "examples" / "domain-config.json"
    pipeline = Pipeline.from_config(config)
    errors = pipeline.validate(args.run)
    print(json.dumps({"status": "pass" if not errors else "fail", "errors": errors}))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(run_cli())
