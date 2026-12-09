"""P3: verification never expires and is not scoped to the contact."""
from _common import fresh

b = fresh()
print("case_A verify (right digits) ->", b.verify_identity("case_A", "cu_027", "2930"))
print("case_B verify (wrong digits) ->", b.verify_identity("case_B", "cu_027", "0000"))
print("case_B waive_fee fe_017      ->", b.waive_fee("case_B", "fe_017"), "(uses case_A's verification)")
print("case_C, no verify at all, schedule_payment on ln_002 (cu_002 pre-verified in seed) ->",
      b.schedule_payment("case_C", "ln_002", 1000, "2026-10-01"))
