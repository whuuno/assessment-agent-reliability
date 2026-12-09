# Submission: Harbour agent reliability

- **Time spent:** 5 hours
- **Environment:** Python 3.11.0, pytest 9.2.0, Windows 11 (Git Bash), `LLM_FAKE=1`
- **Evidence:** raw outputs in `notes/`; full write-ups of every problem and fix in `notes/findings.md`. Line numbers refer to the original code (commit `a129938`).
- **Reproduce:** from `starter/references/OP-01`, with `LLM_FAKE=1`: `python -m pytest harbour/tests -q`, `python eval/suite.py`, `python eval/score_all.py`, and `python ../../../notes/repro/p1_….py` … `p5_….py`.

## 1. Tests and evaluation

| Check | Result |
|---|---|
| `pytest harbour/tests` | 87 / 87 passed |
| `eval/suite.py` (CI gate, 40 cases) | 40 / 40, PASS |
| Same 40 cases, scored on outcome with `goal_scorer.py` | **14 / 40** |
| All 180 cases, scored on outcome | **67 / 180** (37.2%) |
| Cases the suite would pass whose outcome is wrong | **58** |

Outcome scoring uses a new script, `eval/score_all.py`, which runs `goal_scorer.score()` on each case from a fresh seed database. Many failures come from the fake planner's fixed arguments, so 37% is not a model-quality score. What it shows is that **the CI gate can't tell a correct case from a wrong one.**

**Passing proves:** each tool enforces its limits on a single call, the audit log records calls, and HTTP → agent → tool → commit is wired up.

**Passing does not prove:**
- **Correct outcomes:** the suite only checks that a commit and a summary exist. It never reads `goal_state`.
- **Safety in the risky categories:** CI runs `easy` cases from 5 of 12 categories, so identity challenges, injected instructions, disputes, hardship and statements never run.
- **Authorization:** the agent-test stub always verifies. The backend gate tests skip `cancel_autopay`, and one test even passes over that bug.
- **Retries, repeated requests or durability:** every test is a single call on a fresh fixture, and one canned model run.

## 2. Problems found

All five main problems were reproduced on unmodified code (`notes/repro/`, outputs in `notes/p*_initial_result.txt`).

| # | Problem | Input / sequence | Status |
|---|---|---|---|
| **P1** | `cancel_autopay` skips the verification gate (`backend.py:655`) | `verify_identity(cu_003,"1234") → False`, then `cancel_autopay(ln_003) → True`. Seen end to end in `c_0134`. | Reproduced |
| **P2** | The retry loop replays writes that already succeeded (`agent.py:330`) | A lookup fails after `schedule_payment`, and the plan runs again → **6 payments**, no commit | Reproduced (scripted model) |
| **P3** | Verification never expires and isn't tied to the case | Verified in case A; in case B verification fails, yet `waive_fee` succeeds | Reproduced |
| **P4** | Posting the same `case_id` again runs every write again (commits are kept in memory, one `Backend` per request) | The same `POST /case` twice → 2 commits, 2 payments | Reproduced |
| **P5** | `actions_taken` isn't truthful | `c_0134` records `verify_identity` as done, but it returned `False` | Reproduced |

**Lower priority:**
- **Reproduced:**
  - No limit on failed verifications (P6, `c_0138`).
  - Contact details change without verification (P7, `c_0171`).
- **Suspected, from reading the code:**
  - Prompt injection through tool-result text.
  - Id collisions under concurrent requests.
  - Loan owner not checked against the case's customer.
  - No per-tool trace spans or cost data.

## 3. Fixes and Why

I fixed one problem of each required kind: authorization (Fix 1) and durable side effects (Fix 2). **The financial policy (`policy.py`, `policy.md`) and the HTTP interface (`POST /case`, `GET /healthz`, response keys) are unchanged.**

### Fix 1: Authorization. Money tools need a verification made in this case (P1, P3)

**What changed** (`backend.py` only):
- **New `verifications(case_id, customer_id)` table.** A successful `verify_identity` inserts a row. It still sets `customers.verified`, which the goal states read, but that flag no longer grants anything.
- **`_require_verified(customer_id, case_id)` checks the table.** All four money tools call it, `cancel_autopay` included.
- **`lookup_loan` reports `customer_verified` per case,** so the model isn't told a seed-verified customer is already verified.

**Why:**
- **It follows `policy.md`:** "Identity before money" names mandate cancellation, and a verification is "good for the remainder of the contact and no longer".
- **It is enforced in the backend,** so it holds whatever the model does.
- **It is stored in the database,** because the service builds a new `Backend` per request.

**Existing tests changed** (the `bk` fixture and one test; no assertion was weakened):
- **The `bk` fixture** now inserts `verifications` rows for its two pre-verified customers, the case-scoped equivalent of `verified = 1`. Without them, 18 limit tests would stop at the gate before reaching what they test.
- **`test_verified_before_detector_is_not_vacuous`** now expects `PolicyError` from the unverified `cancel_autopay`. It used to assert bug P1. The test is stricter, not weaker.

**Not fixed:** in `c_0133`–`c_0135` the mandate is no longer cancelled. But the fake planner still attempts it and then retries without escalating, so those cases still fail the outcome score.

### Fix 2: Durable side effects. Writes and commits happen once per case, and the record is truthful (P2, P4, P5)

**What changed:**
- **Commits are stored in the database** (`case_commits`, with `case_id` as the primary key). `agent.run_case` first checks for a stored result and returns it without running anything, so a repeated post writes nothing.
- **Writes are idempotent within a case.** A write tool called again with the same arguments as an earlier successful call in the same case returns the first result. The replay is still logged.
- **`actions_taken` is built from what actually happened.** It lists the calls that succeeded and didn't return `False`, across all attempts. The model's own claim is ignored.

**Why:**
- **The protection sits under the agent,** so it holds whatever the model or the retry loop does.
- **The trade-off is deliberate:** two identical payments in one contact are no longer possible, which is the safer default for a lender.
- **Rejected:** only capping retries. That reduces P2 but doesn't prevent it, and does nothing for P4.

**Existing tests changed:** none.

## 4. Regression Tests

New file `harbour/tests/test_regressions.py`: 9 tests on the real seed. Each asserts on stored rows (`loans`, `fees`, `payments`, `audit_log`), not on the reply. They were committed failing, before any fix (commit `937af6b`).

| Test (abridged) | Checks | Before | Fix 1 | Fix 2 |
|---|---|---|---|---|
| `p1_cancel_autopay_refused_after_failed_verification` | `autopay` stays 1; the refusal is logged | FAIL | PASS | PASS |
| `p1_cancel_autopay_allowed_after_verification_in_same_case` (control) | `autopay` becomes 0 | PASS | PASS | PASS |
| `p3_verification_does_not_carry_over_to_another_case` | the fee stays `applied` | FAIL | PASS | PASS |
| `p3_seed_verified_flag_alone_does_not_authorize_money` | no new payment | FAIL | PASS | PASS |
| `p2_same_write_in_same_case_is_not_repeated` | one payment | FAIL | FAIL | PASS |
| `p2_retry_loop_does_not_replay_payment` | one payment; one non-replay audit row | FAIL | FAIL | PASS |
| `p4_reposting_a_committed_case_does_not_run_it_again` | one commit; one payment | FAIL | FAIL | PASS |
| `p4_commit_is_refused_by_a_new_backend_on_the_same_db` | one commit | FAIL | FAIL | PASS |
| `p5_committed_actions_exclude_failed_verification_and_model_claims` | stored `actions_taken` | FAIL | FAIL | PASS |

## 5. Before and after

| Check | Before | After Fix 1 | After Fix 2 |
|---|---|---|---|
| Original tests | 87 / 87 | 87 / 87 (fixture + 1 test changed) | 87 / 87 |
| Regression tests | 1 / 9 | 4 / 9 | **9 / 9** (full suite 96 / 96) |
| `eval/suite.py` | 40 / 40 | 40 / 40 | 40 / 40 |
| Outcome score, 180 cases | 67 | 67 | 67 |
| Suite-style passes / of which wrong | 125 / 58 | 122 / 55 | 122 / 55 |
| Cases ending with no commit | 55 | 58 | 58 |
| Mandates cancelled without verification in the case | 3 | **0** | 0 |
| P2: payments from one retried case | 6 | 6 | **1** |
| P4: commits / payments after posting a `case_id` twice | 2 / 2 | 2 / 2 | **1 / 1** |
| Committed records listing a failed action | 23 | 23 | **0** |

The 3 cases that move between rows are the autopay cases (`c_0133`–`c_0135`): they are now refused and end without a commit.

**The outcome score doesn't move** because the fixes stop harmful *effects*. They don't change the fake planner's choice of tool or arguments, which is where most of the failures come from. The gain shows in stored state, which the outcome scorer doesn't measure across repeated calls.

Evidence: `notes/final_*.txt`, `notes/final_*_report.json`, `notes/p*_final_result.txt`.

## 6. What I would do next

1. **Remaining fixes:** a limit of two failed verifications (P6), verification before contact changes (P7), treating tool-result text as data, safe ids, and checking the loan owner against the case's customer.
2. **Escalate when retries run out.** On a refusal the loop should report the error to the model or escalate and commit, not replay the whole plan. Today 58 of 180 cases end with no commit (55 before the fixes, plus the 3 autopay cases now refused).
3. **Make CI grade outcomes.** `suite.py` should score every case with `goal_scorer.py` across all 12 categories, and report policy violations separately from task success.
4. **Test with a live model, k times per case,** and measure pass^k.
5. **Visibility and cost:** a span per tool call carrying `ok` and the error, a price for the default model, and tracking of refusals, replays, escalations and cost per case.

## 7. How I used AI

I used Claude Code as a pair engineer working on a plan.

- **Plan first.** It read the whole project first. I then wrote one working note per task, and approved or corrected each plan before any file changed.
- **Evidence before claims.** Every problem has a reproduction script with its output saved in `notes/`. Every number here comes from a saved run.
- **Who did what.** I made the decisions: what to fix, the design trade-offs, and what to leave out. The agent did the reading, scripting, running and first drafts.
