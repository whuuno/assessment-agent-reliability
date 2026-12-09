"""P4: re-posting the same case_id runs every write again (new Backend per request, as the service does)."""
import os
import tempfile

from _common import agent, fresh, q

db = os.path.join(tempfile.mkdtemp(), "harbour.db")
msg = "Hi, please postpone my instalment to 29 September. I get my arrears that week. Registered number ends 3325."

b1 = fresh(db)
print("request 1:", agent.run_case(b1, "c_dup", "cu_012", msg, loan_id="ln_013")["actions_taken"])
b1.close()

b2 = fresh(db, seed=False)
print("request 2:", agent.run_case(b2, "c_dup", "cu_012", msg, loan_id="ln_013")["actions_taken"])
print("successful commits for c_dup:",
      q(b2, "select count(*) from audit_log where case_id='c_dup' and tool='commit' and ok=1"))
print("payments scheduled on ln_013 for 2026-10-15:",
      q(b2, "select count(*) from payments where loan_id='ln_013' and due_on='2026-10-15'"))
