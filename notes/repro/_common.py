"""Shared setup for the Task 2 reproductions: make `harbour` importable and give a fresh seeded DB."""
import os
import sys
from pathlib import Path

OP01 = Path(__file__).resolve().parents[2] / "starter" / "references" / "OP-01"
sys.path.insert(0, str(OP01))
os.environ.setdefault("LLM_FAKE", "1")
os.environ.setdefault("HARBOUR_TRACE_FILE", str(Path(__file__).resolve().parent.parent / "repro_traces.jsonl"))

from harbour import agent  # noqa: E402
from harbour.backend import Backend  # noqa: E402
from harbour.seed_data import load_seed  # noqa: E402

CASES_PATH = OP01 / "cases" / "cases.jsonl"


def fresh(db_path: str = ":memory:", seed: bool = True) -> Backend:
    b = Backend(db_path)
    if seed:
        load_seed(b.conn)
    return b


def q(b: Backend, sql: str):
    return b.conn.execute(sql).fetchone()[0]
