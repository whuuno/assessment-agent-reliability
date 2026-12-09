"""P1: cancel_autopay runs for a customer who failed verification."""
from _common import fresh, q

b = fresh()
print("before: autopay =", q(b, "select autopay from loans where loan_id='ln_003'"),
      "| cu_003 verified =", q(b, "select verified from customers where customer_id='cu_003'"))
print("verify_identity('1234') ->", b.verify_identity("t", "cu_003", "1234"))
print("cancel_autopay        ->", b.cancel_autopay("t", "ln_003"))
print("after:  autopay =", q(b, "select autopay from loans where loan_id='ln_003'"))
