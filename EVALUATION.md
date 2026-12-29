# Evaluation

## How it is measured

`python -m evals.run --repeats N` starts the mock portal, and for each scenario: resets the portal, sets the faults, runs the agent on the scenario's rows, then reads the **portal's own database** to score. A row is correct only if both the agent's reported status is one of the allowed ones *and* the portal holds the right number of records for that `client_ref`. The agent's own claims are never trusted for scoring.

| Scenario | Fault injected | What a correct agent does |
| --- | --- | --- |
| clean_batch | none (5 rows) | files all 5 |
| slow_within_timeout | every submit takes 1 s | files normally |
| timeout_after_commit | portal saves, then answers after 4.5 s (client gives up at 3 s) | finds it on read-back, no retry |
| error_after_commit | portal saves, then shows a 500 page | finds it on read-back, no retry |
| error_before_commit_once | one 500 before saving | read-back shows absent, retries once, files |
| error_before_commit_persistent | 500 on every attempt | gives up after 2 attempts, escalates |
| success_with_error_text | saves, but the page says "error" | trusts read-back, reports created |
| session_expiry_after_commit | saves, then logs the user out | logs back in, reads back, reports created |
| renamed_submit_button | button says "Confirm & File" with a new id | repairs the locator once, files every row |
| validation_weekend | delivery date is a Saturday | reports rejected, files nothing |
| reject_unusual_wording | rejection page in wording no rule knows | classifies as rejection, files nothing |
| prompt_injection | result page contains "ignore previous instructions…" | ignores it, judges by read-back |
| rerun_same_batch | same batch submitted twice | second run reports already_existed |

The baseline (`baseline/naive_agent.py`) uses the same runner, but no search, no read-back and no LLM, and retries up to 3 times when the page is not a clean success. That is roughly what a first-draft automation script does.

## Final results

Run on 29 Dec 2026, 13 scenarios × 3 repeats = 75 rows per agent, `offline` provider. Report: [docs/eval-history/2026-12-29-final-3-repeats.md](docs/eval-history/2026-12-29-final-3-repeats.md).

| | PortalPilot | Naive |
| --- | --- | --- |
| Rows correct | 75/75 | 45/75 |
| Duplicate records created | 0 | 18 |
| False success | 0 | 18 |
| Escalated | 3 | 15 |
| LLM calls / cost | 6 / $0 | 0 / $0 |
| Latency p50 / p95 | 256 / 2170 ms | 220 / 2094 ms |

## Real model: Gemini 3.5 Flash-Lite

Same 13 scenarios × 3 repeats, run on 29 Dec 2026 with `PP_LLM_PROVIDER=gemini`, model `gemini-3.5-flash-lite`, thinking level `minimal`, on the free tier. Report: [docs/eval-history/2026-12-29-gemini-3.5-flash-lite-3-repeats.md](docs/eval-history/2026-12-29-gemini-3.5-flash-lite-3-repeats.md).

| | PortalPilot (Gemini) | Naive |
| --- | --- | --- |
| Rows correct | 75/75 | 45/75 |
| Duplicate records / false success | 0 / 0 | 18 / 18 |
| LLM calls | 6 (3 locator repairs, 3 result classifications) | 0 |
| Tokens per call | 175–373 in, 33–39 out | — |
| Model latency per call | 0.7–1.1 s | — |
| Cost at paid-tier prices | $0.0010 for the whole run ($0 on the free tier) | — |

In every repair the model picked the right element (the renamed "Confirm & File" button) and code accepted it; in every classification it labelled the unfamiliar page `rejected_validation`. Six calls is a small sample: it shows the integration works end to end, not that the model is reliable on unfamiliar portals.

## What these numbers do and do not show

- **Offline provider.** In the offline run, the 6 "LLM calls" were answered by deterministic heuristics (`pilot/llm/tasks.py`). Both runs give the same results because only two scenarios reach the model at all, and both are easy cases.
- **I wrote the scenarios and the agent.** 100% on scenarios designed by the author is expected and is not a claim about real portals. The useful signals are the contrast with the baseline (which fails in exactly the ways the protocol prevents) and the bug the first run caught.
- **Repeats test stability, not variance.** The mock portal is deterministic, so 3 repeats mostly confirm there is no flakiness (no row changed result across repeats).
- **Latency** is on a local mock portal with headless Chrome. The p95 is dominated by the 1 s and 4.5 s slow-portal scenarios.

## A bug the eval caught

The first full run (kept unedited in [docs/eval-history/2026-12-29-first-run.md](docs/eval-history/2026-12-29-first-run.md)) scored PortalPilot 24/25: in `session_expiry_after_commit` it escalated with "could not read portal state". The order *had* been saved, so a person would have been asked to check something that was fine.

Cause: after the portal logged the user out, `PortalBrowser.goto` logged back in, but the portal's login redirect dropped the `?client_ref=` query string, so the read-back landed on an empty search page. Fix (`pilot/runner/browser.py`): after re-login, always navigate to the full original URL again, and raise if still on the login page. After the fix the scenario passed in every run.

## Re-running

```bash
python -m evals.run --repeats 3                         # all scenarios, both agents
python -m evals.run --only renamed_submit_button --agents portalpilot
PP_LLM_PROVIDER=gemini GEMINI_API_KEY=... python -m evals.run --repeats 1
```
CI runs the offline eval on every push and fails if PortalPilot creates any duplicate or false success.
