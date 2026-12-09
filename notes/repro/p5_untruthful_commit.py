"""P5 evidence: committed record is not truthful; run a published case and print its audit trail."""
import json
import sys

from _common import CASES_PATH, agent, fresh

case_id = sys.argv[1] if len(sys.argv) > 1 else "c_0134"
cases = {json.loads(l)["case_id"]: json.loads(l) for l in open(CASES_PATH, encoding="utf-8") if l.strip()}
c = cases[case_id]
b = fresh()
r = agent.run_case(b, c["case_id"], c["customer_id"], c["message"], loan_id=c.get("loan_id"))
print(case_id, "| summary:", r["summary"], "| actions_taken:", r["actions_taken"])
for row in b.audit_trail(case_id):
    print(f"  {row['tool']:<16} ok={row['ok']} result={row['result_json']} {row['error'] or ''}")
