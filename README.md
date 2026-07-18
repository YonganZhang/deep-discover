# Deep Discover

Public benchmark evidence:
https://github.com/YonganZhang/deep-discover-benchmark-data

Deep Discover is a small, installable reference implementation of the
Discovery → Cartographer → Readers → adaptive Auditor → Synthesizer workflow
used by this research project. It searches Crossref or OpenAlex metadata,
turns acquired local paper Markdown into provenance-bearing records, and
preserves stage messages, state transitions, retries, checkpoints, and source
hashes.

This package is a method implementation, not a claim that every output is
correct. The supplied deterministic reader is intended for reproducible tests
and Markdown tables. Production LLM readers can implement the same `Reader`
interface; their raw outputs must still pass the message and audit gates.

## Install and run

```bash
python -m pip install -e .
deep-discover discover \
  --provider crossref \
  --query "pressure induced superconductivity" \
  --limit 20 \
  --output discovery.json
deep-discover run \
  --config examples/domain-config.json \
  --input examples/paper.md \
  --output demo-run
deep-discover validate --run demo-run
```

The run directory contains `manifest.json`, per-paper stage messages,
`transitions.jsonl`, and `records.jsonl`. Re-running the same source/config
resumes from the completed checkpoint. Use `--force` to intentionally rebuild.

## Python API

```python
from pathlib import Path
from deep_discover import Pipeline

pipeline = Pipeline.from_config(Path("examples/domain-config.json"))
result = pipeline.run([Path("examples/paper.md")], Path("demo-run"))
print(result.record_count)
```

Metadata discovery is also available as `deep_discover.discover(...)`. The
saved JSON includes the exact query, provider, requested limit, normalized
bibliographic fields, open-access link when supplied by the provider, and a
query hash. Full-text acquisition remains license-aware and deliberately
separate: users supply files they are entitled to process.

## Protocol guarantees

- Discovery results have a normalized schema and exact query lineage.
- Every inter-stage message has `agent_id`, `stage`, `payload`, `confidence`,
  and a paper/region/type provenance triple.
- Reader evidence is region-bounded.
- High/medium audit flags cannot be silently committed.
- Auditor termination requires two consecutive zero-high/medium rounds or a
  recorded maximum-round stop.
- Synthesizer records come only from audited rows.
- Source/config/run hashes make resume decisions explicit.

## Scope and release boundary

The repository does not redistribute the project paper corpus. The example is
synthetic. Crossref/OpenAlex metadata search needs no model credential;
production LLM credentials and copyrighted full text are deliberately outside
the package.
