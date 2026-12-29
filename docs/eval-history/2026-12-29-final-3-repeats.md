# PortalPilot evaluation report

- Run at: 20261229T063632Z (UTC), duration 146.3 s
- Repeats per scenario: 3
- LLM provider: **offline** (model `none`)
- Ground truth: the mock portal's database after each run
- Note: `offline` means the repair and classification decisions were made by deterministic heuristics, not a language model. These numbers measure the harness, the filing protocol and the heuristics; rerun with `PP_LLM_PROVIDER=gemini` for model numbers.

## Summary

| Metric | portalpilot | naive |
| --- | --- | --- |
| Rows correct (status and portal state) | 75/75 (100%) | 45/75 (60%) |
| Rows with duplicate records | 0 | 18 |
| Extra duplicate records created | 0 | 18 |
| False success (claimed filed, portal disagrees) | 0 | 18 |
| Escalated to a human | 3 | 15 |
| Locator repairs | 3 | 0 |
| LLM calls | 6 | 0 |
| LLM cost (USD) | 0.000000 | 0.000000 |
| Latency per row p50 / p95 (ms) | 256 / 2170 | 220 / 2094 |

## By scenario

| Scenario | portalpilot | naive |
| --- | --- | --- |
| clean_batch | 15/15 (100%) | 15/15 (100%) |
| slow_within_timeout | 6/6 (100%) | 6/6 (100%) |
| timeout_after_commit | 6/6 (100%) | 3/6 (50%), 3 dup |
| error_after_commit | 6/6 (100%) | 3/6 (50%), 3 dup |
| error_before_commit_once | 3/3 (100%) | 3/3 (100%) |
| error_before_commit_persistent | 3/3 (100%) | 3/3 (100%) |
| success_with_error_text | 3/3 (100%) | 0/3 (0%), 3 dup |
| session_expiry_after_commit | 6/6 (100%) | 3/6 (50%), 3 dup |
| renamed_submit_button | 9/9 (100%) | 0/9 (0%) |
| validation_weekend | 3/3 (100%) | 3/3 (100%) |
| reject_unusual_wording | 3/3 (100%) | 0/3 (0%) |
| prompt_injection | 6/6 (100%) | 6/6 (100%) |
| rerun_same_batch | 6/6 (100%) | 0/6 (0%), 6 dup |

## Incorrect rows

| Agent | Scenario | Row | Status | Portal records | Expected | Reason |
| --- | --- | --- | --- | --- | --- | --- |
| naive | timeout_after_commit | t1 | created | 2 | created, 1 |  |
| naive | error_after_commit | e1 | created | 2 | created, 1 |  |
| naive | success_with_error_text | w1 | created | 2 | created, 1 |  |
| naive | session_expiry_after_commit | x1 | created | 2 | created, 1 |  |
| naive | renamed_submit_button | r1 | escalated | 0 | created, 1 | step 'submit': locator role=button name='Submit order' not found (no repair) |
| naive | renamed_submit_button | r2 | escalated | 0 | created, 1 | step 'submit': locator role=button name='Submit order' not found (no repair) |
| naive | renamed_submit_button | r3 | escalated | 0 | created, 1 | step 'submit': locator role=button name='Submit order' not found (no repair) |
| naive | reject_unusual_wording | u1 | escalated | 0 | rejected, 0 | no clean success after 3 attempts |
| naive | rerun_same_batch | q1 | created | 2 | created/already_existed, 1 |  |
| naive | rerun_same_batch | q2 | created | 2 | created/already_existed, 1 |  |
