# Benchmarks

Reproducible measurements that back Talamus's claims. NOT part of the package —
competitor deps (`rank-bm25`, `beir`, and later embeddings/mem0) live here so the
product stays embedding-free. Needs the `bench` extra.

```bash
pip install -e ".[bench]"
```

## Tiers

Two speeds, so quality is guarded on every change without slowing the gate:

- **FAST** — runs inside `python dev.py` in seconds, no network/LLM. Recall floors
  guard retrieval quality on every change:
  - `tests/test_talamus_recall_floor.py` — the docs corpus (Talamus's own docs).
  - `tests/test_talamus_recall_floor_garden.py` — the **garden** corpus: six
    unrelated domains (cooking, astronomy, law, history, biology, personal finance),
    so a change must keep working across domains, not just on the repo's docs.
  - Measured 2026-06-24: both floors run in **~2.8 s** combined.
- **HEAVY** — opt in with `TALAMUS_BENCH_HEAVY=1` (download / LLM / scale); never in
  the normal gate. Includes BEIR, mem0, vectordb, the adaptive floor, and
  `tests/test_benchmarks_garden_enrich.py` (the real extract→enrich→ontology pipeline
  on the garden corpus with a local model). The shootout below is also heavy.

## Retrieval shootout

Head-to-head against competitors on the same judged corpus:

```bash
python benchmarks/run.py --tier ci                 # deterministic, free, every push
python benchmarks/run.py --tier shootout --yes     # real competitors + LLM (paid)
```

Results land in `benchmarks/results/` (JSON + Markdown, provenance-stamped).
Each system is an adapter behind one `RetrievalSystem` protocol
(`shootout/systems/`); add a rival = one new file.

## Token efficiency

- **`token_efficiency.py`** — token cost of targeted *recall* vs *loading the whole
  brain*, plus the cost of *search* (titles+summaries). Uses tiktoken (cl100k_base)
  as a tokenizer proxy. Build a brain first with `talamus ingest`.

## Plain SQLite search at 100,000 notes

Build the synthetic corpus once, then use the same on-disk index for both
revisions. Only Python and SQLite with FTS5 are needed. Start each measurement
in a new process. The first-query timing includes opening SQLite and reading the
index with the operating system's existing page cache.

```bash
export TALAMUS_BENCH_ROOT="$(mktemp -d)"
PYTHONPATH=src python - <<'PY'
import os
from pathlib import Path

from talamus.corpus import build_synthetic_corpus
from talamus.paths import TalamusPaths

paths = TalamusPaths(Path(os.environ["TALAMUS_BENCH_ROOT"]))
build_synthetic_corpus(paths, 100_000, seed=42, render=False)
PY
git worktree add --detach ../talamus-baseline e5e14dabb488e4666d621f04e320096ddf6858aa
PYTHONPATH=../talamus-baseline/src python -m benchmarks.profiler.plain_search \
  --root "$TALAMUS_BENCH_ROOT" --repeats 6 > baseline.json
PYTHONPATH=src python -m benchmarks.profiler.plain_search \
  --root "$TALAMUS_BENCH_ROOT" --repeats 6 > optimized.json
```

Repeat in reverse order to check for drift. The profiler reports mean wall time
for query parsing, SQLite open and configuration, FTS scoring, candidate lengths,
and result metadata. SQLite queries the on-disk index directly, so there is no
separate full-index deserialization stage. The result hash covers ranked search
results and the underlying index scores. Peak RSS measures the search process
only, including its Python runtime.

The [100k-note profile](results/2026-12-13-plain-search-100k.json) measured two
runs per revision on the same Linux host and index.

| Metric | Before | Candidate-only metadata lookups |
| --- | ---: | ---: |
| Subsequent queries p50 | 531–556 ms | 375–380 ms |
| Subsequent queries p95 | 687–717 ms | 456–501 ms |
| Mean note-length lookup per query | 74–85 ms | 0.6–1.5 ms |
| Peak process RSS | 43 MiB | 23 MiB |

The ranked results and index scores matched across the benchmark queries.
Full-text scoring accounts for most of the remaining time.
