# Decisions

Short records of choices that shaped the code, and what I gave up for each.

**1. The LLM never decides success.** Only the portal's search page does. *Cost:* one extra page load per row (part of why p50 is ~256 ms instead of ~220 ms for the naive script). *Why:* the costly failure here is a duplicate order, and a model reading a result page is exactly what "success_with_error_text" is designed to fool.

**2. Idempotency key the portal can see.** `client_ref` is a hash of source id, SKU, quantity and date, written into the order form and searchable. Remarks are left out so editing a note does not make a new order. *Cost:* it relies on the portal having a free-text field we can search; a portal without one would need another key (for example, a remarks prefix).

**3. Retry only on proof of absence, at most twice.** *Cost:* some rows escalate that a blind retry would have filed. In the eval, PortalPilot escalated 3 of 75 rows (all in `error_before_commit_persistent`, where escalation is the correct answer).

**4. Deterministic runner, LLM only for repair and classification.** *Cost:* a new portal needs a hand-written flow (`pilot/runner/flow.py`). *Why:* cheaper (6 LLM calls for 75 rows), reproducible, and testable without a model. A repair is cached for the session, so one renamed button costs one call, not one per row.

**5. Repair returns an index, not a selector.** The model picks from a numbered snapshot; code then checks role, visibility and that the index exists. A wrong pick is caught (see `WrongPickLLM` in `tests/test_service.py`).

**6. Signed single-use tokens instead of a boolean "approved" flag.** Bound to draft and `client_ref`, expiring after 15 minutes, spent once. "Approve all" issues one per row. *Why:* an MCP client should not be able to approve its own drafts; it never sees the secret.

**7. Side effect in its own graph node.** See ARCHITECTURE.md; tested.

**8. Gemini 3.5 Flash-Lite as the default model.** Google's cheapest current model with structured output and a free tier ($0.30 / $2.50 per million input/output tokens on the paid tier, checked 29 Dec 2026). Gemini 2.5 Flash-Lite is cheaper but, since late 2026, only open to accounts that used it before. Thinking is set to `minimal` (`PP_THINKING_LEVEL`) to keep output tokens down, with a fallback if a model refuses that level. The wrapper is provider-agnostic; adding another provider is one function.

**9. An offline provider.** Heuristic stand-ins registered with `@offline_handler`. *Why:* CI and every test run without a key or cost, and the protocol's value can be measured separately from any model. *Cost:* the offline numbers do not say how well a real model repairs locators.

**10. Mock portal with fault injection rather than a real site.** Automating a real supplier's portal without permission is not acceptable, and real portals cannot be made to fail on demand.
