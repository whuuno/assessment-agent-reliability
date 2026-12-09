"""P2: the retry loop re-runs writes that already succeeded."""
import json

from _common import agent, fresh, q

b = fresh()
plan = [
    {"tool": "verify_identity", "args": {"customer_id": "cu_027", "last4_phone": "2930"}},
    {"tool": "schedule_payment", "args": {"loan_id": "ln_028", "amount": 5000, "due_on": "2026-10-01"}},
    {"tool": "lookup_loan", "args": {"loan_id": "ln_999"}},  # fails: NotFound
]


def scripted(messages, **kw):
    step = sum(1 for m in messages if m["role"] == "assistant")
    action = plan[step] if step < len(plan) else {"tool": "commit", "args": {"summary": "done", "actions_taken": []}}
    return {"content": json.dumps(action), "tool_calls": [],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}


agent.llm.complete = scripted
r = agent.run_case(b, "c_retry", "cu_027", "Please pay 5000 on 1 Oct. Last four 2930.", loan_id="ln_028")
print("result:", {k: r[k] for k in ("summary", "actions_taken", "steps")})
print("payments created on ln_028 for 2026-10-01:",
      q(b, "select count(*) from payments where loan_id='ln_028' and due_on='2026-10-01'"))
print("schedule_payment calls in audit:", [x["tool"] for x in b.audit_trail("c_retry")].count("schedule_payment"))
