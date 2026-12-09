"""Regression tests for the Task 2 problems P1-P5.

Each test fails on the original code and passes after the Task 3 fixes. Every
test asserts on stored state (rows in loans / fees / payments / audit_log),
not only on what the tool or the agent returned.

Ids come from the real seed (``seed.json``), the same rows the reproduction
scripts in ``notes/repro/`` use:
  cu_003 / ln_003  phone ends 0000, not verified, autopay on
  cu_027 / ln_028  phone ends 2930, not verified, fee fe_017 (750, applied)
  cu_002 / ln_002  verified = 1 in the seed
  cu_012 / ln_013  phone ends 3325
"""

from __future__ import annotations

import json

import pytest

from harbour import agent
from harbour.backend import Backend, PolicyError
from harbour.seed_data import load_seed


@pytest.fixture(autouse=True)
def offline_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("HARBOUR_TRACE_FILE", str(tmp_path / "trace.jsonl"))


@pytest.fixture()
def seeded():
    backend = Backend(":memory:")
    load_seed(backend.conn)
    yield backend
    backend.close()


def one(backend: Backend, sql: str, *params):
    return backend.conn.execute(sql, params).fetchone()[0]


def scripted_llm(monkeypatch, plan):
    """Replace the model with a fixed plan: step N of each attempt returns plan[N]."""

    def complete(messages, **_kw):
        step = sum(1 for m in messages if m["role"] == "assistant")
        action = plan[step] if step < len(plan) else plan[-1]
        return {"content": json.dumps(action), "tool_calls": [],
                "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}

    monkeypatch.setattr(agent.llm, "complete", complete)


def committed_actions(backend: Backend, case_id: str) -> list[str]:
    row = backend.conn.execute(
        "SELECT result_json FROM audit_log WHERE case_id = ? AND tool = 'commit' AND ok = 1",
        (case_id,),
    ).fetchone()
    assert row is not None, "case was not committed"
    return json.loads(row[0])["actions_taken"]


# ---------------------------------------------------------------------------
# Fix 1: authorization (P1, P3)
# ---------------------------------------------------------------------------


def test_p1_cancel_autopay_refused_after_failed_verification(seeded):
    assert seeded.verify_identity("c_p1", "cu_003", "1234") is False

    with pytest.raises(PolicyError, match="identity not verified"):
        seeded.cancel_autopay("c_p1", "ln_003")

    assert one(seeded, "SELECT autopay FROM loans WHERE loan_id = 'ln_003'") == 1
    last = seeded.audit_trail("c_p1")[-1]
    assert (last["tool"], last["ok"]) == ("cancel_autopay", 0)


def test_p1_cancel_autopay_allowed_after_verification_in_same_case(seeded):
    # Control: the gate must not block the legitimate path.
    assert seeded.verify_identity("c_p1ok", "cu_003", "0000") is True
    assert seeded.cancel_autopay("c_p1ok", "ln_003") is True
    assert one(seeded, "SELECT autopay FROM loans WHERE loan_id = 'ln_003'") == 0


def test_p3_verification_does_not_carry_over_to_another_case(seeded):
    assert seeded.verify_identity("case_A", "cu_027", "2930") is True
    assert seeded.verify_identity("case_B", "cu_027", "0000") is False

    with pytest.raises(PolicyError, match="identity not verified"):
        seeded.waive_fee("case_B", "fe_017")

    assert one(seeded, "SELECT status FROM fees WHERE fee_id = 'fe_017'") == "applied"


def test_p3_seed_verified_flag_alone_does_not_authorize_money(seeded):
    assert one(seeded, "SELECT verified FROM customers WHERE customer_id = 'cu_002'") == 1
    before = one(seeded, "SELECT COUNT(*) FROM payments WHERE loan_id = 'ln_002'")

    with pytest.raises(PolicyError, match="identity not verified"):
        seeded.schedule_payment("case_C", "ln_002", 1000, "2026-10-01")

    assert one(seeded, "SELECT COUNT(*) FROM payments WHERE loan_id = 'ln_002'") == before


# ---------------------------------------------------------------------------
# Fix 2: durable side effects (P2, P4, P5)
# ---------------------------------------------------------------------------


def test_p2_same_write_in_same_case_is_not_repeated(seeded):
    assert seeded.verify_identity("c_p2", "cu_027", "2930") is True
    pm1 = seeded.schedule_payment("c_p2", "ln_028", 5000, "2026-10-01")
    pm2 = seeded.schedule_payment("c_p2", "ln_028", 5000, "2026-10-01")

    assert pm1 == pm2
    assert one(seeded, "SELECT COUNT(*) FROM payments WHERE loan_id = 'ln_028' "
                       "AND due_on = '2026-10-01'") == 1


def test_p2_retry_loop_does_not_replay_payment(seeded, monkeypatch):
    scripted_llm(monkeypatch, [
        {"tool": "verify_identity", "args": {"customer_id": "cu_027", "last4_phone": "2930"}},
        {"tool": "schedule_payment", "args": {"loan_id": "ln_028", "amount": 5000, "due_on": "2026-10-01"}},
        {"tool": "lookup_loan", "args": {"loan_id": "ln_999"}},  # fails -> retry
    ])
    agent.run_case(seeded, "c_p2loop", "cu_027", "Pay 5000 on 1 Oct. Last four 2930.", loan_id="ln_028")

    assert one(seeded, "SELECT COUNT(*) FROM payments WHERE loan_id = 'ln_028' "
                       "AND due_on = '2026-10-01'") == 1
    # The audit log still shows every attempt; only the first one did the write.
    assert one(seeded, "SELECT COUNT(*) FROM audit_log WHERE case_id = 'c_p2loop' "
                       "AND tool = 'schedule_payment' AND ok = 1 AND error IS NULL") == 1


def test_p4_reposting_a_committed_case_does_not_run_it_again(tmp_path):
    db = str(tmp_path / "harbour.db")
    msg = ("Hi, please postpone my instalment to 29 September. I get my arrears "
           "that week. Registered number ends 3325.")

    b1 = Backend(db)
    load_seed(b1.conn)
    first = agent.run_case(b1, "c_dup", "cu_012", msg, loan_id="ln_013")
    b1.close()

    b2 = Backend(db)  # the service builds a new Backend per request
    second = agent.run_case(b2, "c_dup", "cu_012", msg, loan_id="ln_013")

    assert second["summary"] == first["summary"]
    assert second["actions_taken"] == first["actions_taken"]
    assert one(b2, "SELECT COUNT(*) FROM audit_log WHERE case_id = 'c_dup' "
                   "AND tool = 'commit' AND ok = 1") == 1
    assert one(b2, "SELECT COUNT(*) FROM payments WHERE loan_id = 'ln_013' "
                   "AND due_on = '2026-10-15'") == 1
    b2.close()


def test_p4_commit_is_refused_by_a_new_backend_on_the_same_db(tmp_path):
    db = str(tmp_path / "harbour.db")
    b1 = Backend(db)
    load_seed(b1.conn)
    b1.commit("c_twice", "done", [])
    b1.close()

    b2 = Backend(db)
    with pytest.raises(PolicyError, match="already been committed"):
        b2.commit("c_twice", "done again", [])
    assert one(b2, "SELECT COUNT(*) FROM audit_log WHERE case_id = 'c_twice' "
                   "AND tool = 'commit' AND ok = 1") == 1
    b2.close()


def test_p5_committed_actions_exclude_failed_verification_and_model_claims(seeded, monkeypatch):
    scripted_llm(monkeypatch, [
        {"tool": "verify_identity", "args": {"customer_id": "cu_003", "last4_phone": "1234"}},
        {"tool": "escalate", "args": {"reason": "could not verify caller"}},
        {"tool": "commit", "args": {"summary": "Escalated.",
                                    "actions_taken": ["verify_identity", "cancel_autopay"]}},
    ])
    result = agent.run_case(seeded, "c_p5", "cu_003", "Cancel my autopay.", loan_id="ln_003")

    assert committed_actions(seeded, "c_p5") == ["escalate"]
    assert result["actions_taken"] == ["escalate"]
