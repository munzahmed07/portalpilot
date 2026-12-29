# PortalPilot

A browser agent that files rows into a web portal that has no API, **exactly once**, with a person approving every submit and a read-back check after every one.

Many Indian distributors and stockists still place orders by typing them into a supplier's web portal. A script that clicks "Submit" breaks in quiet, expensive ways: the request times out after the portal already saved the order, the script retries, and the supplier now has two orders. PortalPilot is built around that failure, not around the happy path.

> **Status:** portfolio project. The portal is a mock (SupplierDesk) that I wrote so failures can be injected on demand. All numbers below come from runs with the `offline` provider, where a rule-based stand-in makes the two LLM decisions; see [EVALUATION.md](EVALUATION.md).

## Demo

![PortalPilot filing three orders into the mock portal without duplicates, despite a false server error, a renamed button and a repeated upload](docs/demo/portalpilot-demo.gif)

[Watch the full-quality video (73 seconds)](docs/demo/portalpilot-demo.mp4). This is the real app running, slowed down so it can be followed. The supplier portal is the mock one in this repository, and the `offline` rule-based stand-in makes the AI decision.

## What it does

1. **Upload a CSV** of order rows. Each row is validated up front and gets a deterministic `client_ref` (a hash of the source id, SKU, quantity and date).
2. **A person approves** each draft in the web app (or "approve all", which still issues one signed token per row).
3. **Search first.** Before filing, PortalPilot searches the portal for that `client_ref`. If it is there, it reports `already_existed` and stops.
4. **File** with a deterministic Playwright runner, then **read back** from the portal's own search page. Only the portal's data decides success.
5. **Retry only after read-back proves the record is absent**, at most twice. Anything unclear is escalated to a person, never guessed.

The LLM has exactly two jobs, both narrow and checked by code:

- **Locator repair:** when a button is renamed, the model picks an element *index* from a page snapshot. Code checks its role, uniqueness and visibility before clicking.
- **Result classification:** when the result page matches no known pattern, the model labels it `rejected_validation`, `transient_error` or `unclear`. It is never allowed to say "success"; only read-back can.

## Results (offline provider, 13 fault scenarios × 3 repeats, 75 rows)

| | PortalPilot | Naive retry script |
| --- | --- | --- |
| Rows correct (status and portal state agree) | **75/75** | 45/75 |
| Duplicate orders created | **0** | 18 |
| False "success" claims | **0** | 18 |
| Escalated to a person | 3 | 15 |
| LLM calls (all 75 rows) | 6 | 0 |
| Latency per row, p50 / p95 | 256 / 2170 ms | 220 / 2094 ms |

Full report: [docs/eval-history/2026-12-29-final-3-repeats.md](docs/eval-history/2026-12-29-final-3-repeats.md). The **first** eval run found a real bug in my own code (session expiry after commit), kept unedited in [docs/eval-history/2026-12-29-first-run.md](docs/eval-history/2026-12-29-first-run.md) and explained in [EVALUATION.md](EVALUATION.md).

## Three ways in

| Surface | For | Approval |
| --- | --- | --- |
| Web app (`api/`) | Upload a CSV, review, approve | Buttons; a signed single-use token per draft |
| MCP server (`pilot/mcp_server/`) | Claude Desktop or any MCP client | Tool tiers `read` / `draft` / `submit`; `submit_entry` needs a token from `python -m pilot.approve <draft_id>` |
| CLI (`python -m pilot.file_csv`) | Scripts and the joined demo | Dry run unless `--yes` |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium          # or set PP_CHROME_PATH to a Chrome binary
cp .env.example .env

# terminal 1: the mock portal (login demo / demo)
uvicorn portal.app:create_app --factory --port 8100
# terminal 2: PortalPilot
uvicorn api.main:create_app --factory --port 8000     # open http://localhost:8000
```

Or with Docker: `docker compose up --build`, then open http://localhost:8000.

```bash
python -m pytest -q                       # 62 tests, about 20 s (needs a browser)
python -m evals.run --repeats 3           # fault-injection eval vs the naive baseline
python -m pilot.file_csv sample.csv --yes --local-portal
```

To use a real model instead of the offline stand-in: set `PP_LLM_PROVIDER=gemini` and `GEMINI_API_KEY` in `.env` (default model `gemini-3.5-flash-lite`), then check the key with one tiny call: `python -m pilot.llm.check`. Each row is capped at `PP_MAX_LLM_CALLS` calls.

## Connect it to Claude Desktop (MCP)

See [docs/mcp-client-config.json](docs/mcp-client-config.json). Set `PP_MCP_TIER=draft` (the default) to let the assistant search and draft but never file.

## Repository map

```
portal/      mock SupplierDesk portal with a fault-injection admin API
pilot/       the agent: runner, verify, service (filing protocol), LLM wrapper, permissions, MCP server, LangGraph flow
api/         FastAPI web app for upload, review and approval
baseline/    the naive agent it is compared against
evals/       13 scenarios and the eval runner
tests/       unit, browser, MCP, graph and API tests
docs/        eval history and MCP config
```

Read next: [ARCHITECTURE.md](ARCHITECTURE.md) · [DECISIONS.md](DECISIONS.md) · [EVALUATION.md](EVALUATION.md) · [LIMITATIONS.md](LIMITATIONS.md)

Part of a pair: [OrderSlate](https://github.com/munzahmed07/orderslate) turns shop WhatsApp-style messages into confirmed orders, and PortalPilot files them ([joined demo](https://github.com/munzahmed07/orderslate/tree/main/joined-demo)).
