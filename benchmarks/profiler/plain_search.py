"""Profile plain SQLite search against a previously built synthetic brain."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from talamus import indexes
from talamus.bench import _synthetic_queries, percentiles
from talamus.paths import TalamusPaths
from talamus.recall import search_notes


def _stages(paths: TalamusPaths, queries: list[str]) -> dict[str, float]:
    """Mean wall time per query, with SQL execution and row decoding included."""
    elapsed: Counter[str] = Counter()
    connect = sqlite3.connect
    tokens = indexes.tokens
    trigrams = indexes._query_trigrams

    def timed(stage, fn, *args, **kwargs):
        start = perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            elapsed[stage] += perf_counter() - start

    class ProfileCursor(sqlite3.Cursor):
        stage: str

        def execute(self, sql, parameters=()):
            if " MATCH " in sql:
                self.stage = "fts_scoring"
            elif "hay_len FROM meta" in sql:
                self.stage = "candidate_lengths"
            elif "title, summary, aliases FROM meta" in sql:
                self.stage = "result_metadata"
            else:
                self.stage = "config"
            return timed(self.stage, super().execute, sql, parameters)

        def fetchall(self):
            return timed(self.stage, super().fetchall)

        def fetchone(self):
            return timed(self.stage, super().fetchone)

    class ProfileConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            return self.cursor(factory=ProfileCursor).execute(sql, parameters)

    def profile_connect(*args, **kwargs):
        return timed("sqlite_open", connect, *args, factory=ProfileConnection, **kwargs)

    with (
        patch.object(sqlite3, "connect", profile_connect),
        patch.object(indexes, "tokens", lambda query: timed("query_parse", tokens, query)),
        patch.object(
            indexes, "_query_trigrams", lambda query: timed("query_parse", trigrams, query)
        ),
    ):
        start = perf_counter()
        for query in queries:
            search_notes(paths, query)
        elapsed["other_python_and_sqlite_close"] = perf_counter() - start - elapsed.total()
    return {stage: round(seconds * 1000 / len(queries), 3) for stage, seconds in elapsed.items()}


def measure(paths: TalamusPaths, n: int, repeats: int) -> dict:
    if not indexes.sqlite_path(paths).is_file():
        raise ValueError("Build the synthetic SQLite/FTS5 index before measuring search.")
    queries = _synthetic_queries(n)
    results = []
    samples = []
    for query in queries * repeats:
        start = perf_counter()
        hits = search_notes(paths, query)
        samples.append((perf_counter() - start) * 1000)
        results.append(hits)
    # Include persistent-index scores and ordering in the parity check.
    raw_hits = [indexes.search_index(paths, query, limit=10) for query in queries]
    digest = hashlib.sha256(json.dumps([results[: len(queries)], raw_hits]).encode()).hexdigest()
    stages = _stages(paths, queries)
    try:
        import resource
    except ImportError:
        peak_rss_mib = None
    else:
        scale = 1024**2 if sys.platform == "darwin" else 1024
        peak_rss_mib = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale, 2)
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "n_notes": n,
        "index": indexes.backend_info(paths),
        "first_query_ms": round(samples[0], 2),
        "subsequent_queries": percentiles(samples[1:]),
        "mean_stage_ms": stages,
        "peak_rss_mib": peak_rss_mib,
        "results_sha256": digest,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--notes", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.notes < 1 or args.repeats < 1:
        parser.error("--notes and --repeats must be positive")
    print(json.dumps(measure(TalamusPaths(args.root), args.notes, args.repeats), indent=2))


if __name__ == "__main__":
    main()
