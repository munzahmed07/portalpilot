# PortalPilot

A browser agent that files rows into a web portal that has no API, **exactly once**, with a person approving every submit and a read-back check after every one.

Many Indian distributors and stockists still place orders by typing them into a supplier's web portal. A script that clicks "Submit" breaks in quiet, expensive ways: the request times out after the portal already saved the order, the script retries, and the supplier now has two orders. PortalPilot is built around that failure, not around the happy path.

> **Status:** portfolio project. The portal is a mock (SupplierDesk) that I wrote so failures can be injected on demand. Results are reported twice: with a real model (Gemini 3.5 Flash-Lite) and with the `offline` rule-based stand-in; see [EVALUATION.md](EVALUATION.md).

## Demo

![PortalPilot filing three orders into the mock portal without duplicates, despite a false server error, a renamed button and a repeated upload](docs/demo/portalpilot-demo.gif)

[Watch the full-quality video (73 seconds)](docs/demo/portalpilot-demo.mp4). This is the real app running, slowed down so it can be followed. The supplier portal is the mock one in this repository, and the `offline` rule-based stand-in makes the AI decision.

## How it works

```mermaid
flowchart TD
  IN["Order rows<br/>CSV upload, MCP client or command line"] --> D["Draft each row<br/>check it, give it a fixed client_ref"]
  D --> H{{"Person approves?"}}
  H -- no --> X["Not filed"]
  H -- "yes: single-use signed token" --> S{{"Already in the portal?<br/>search by client_ref"}}
  S -- yes --> A["already_existed"]
  S -- no --> F["Fill the form and submit<br/>Playwright"]
  F --> V{{"Read back<br/>search the portal again"}}
  V -- "1 record" --> C["created"]
  V -- "2 or more records" --> E["Escalate to a person"]
  V -- "0 records, portal refused the order" --> J["rejected"]
  V -- "0 records, safe to retry (2 attempts at most)" --> F
  V -- "0 records, anything unclear" --> E
  L(["LLM: find a renamed button,<br/>label an unfamiliar page"]) -.-> F
```

The LLM only advises the filing step. Whether an order counts as filed is always decided by the read-back. Components and modules: [ARCHITECTURE.md](ARCHITECTURE.md).

## What it does

1. **Upload a CSV** of order rows. Each row is validated up front and gets a deterministic `client_ref` (a hash of the source id, SKU, quantity and date).
2. **A person approves** each draft in the web app (or "approve all", which still issues one signed token per row).
3. **Search first.** Before filing, PortalPilot searches the portal for that `client_ref`. If it is there, it reports `already_existed` and stops.
4. **File** with a deterministic Playwright runner, then **read back** from the portal's own search page. Only the portal's data decides success.
5. **Retry only after read-back proves the record is absent**, at most twice. Anything unclear is escalated to a person, never guessed.

The LLM has exactly two jobs, both narrow and checked by code:

- **Locator repair:** when a button is renamed, the model picks an element *index* from a page snapshot. Code checks its role, uniqueness and visibility before clicking.
- **Result classification:** when the result page matches no known pattern, the model labels it `rejected_validation`, `transient_error` or `unclear`. It is never allowed to say "success"; only read-back can.

## Results (13 fault scenarios × 3 repeats, 75 rows per run, 29 Dec 2026)

| | PortalPilot, Gemini 3.5 Flash-Lite | PortalPilot, offline rules | Naive retry script |
| --- | --- | --- | --- |
| Rows correct (status and portal state agree) | **75/75** | 75/75 | 45/75 |
| Duplicate orders created | **0** | 0 | 18 |
| False "success" claims | **0** | 0 | 18 |
| Escalated to a person | 3 | 3 | 15 |
| LLM calls (all 75 rows) | 6 | 6 (answered by rules) | 0 |
| LLM cost, paid-tier prices | $0.0010 | $0 | $0 |
| Latency per row, p50 / p95 | 236 / 2167 ms | 256 / 2170 ms | 182–220 / 2082–2094 ms |

Reports: [real model](docs/eval-history/2026-12-29-gemini-3.5-flash-lite-3-repeats.md) · [offline](docs/eval-history/2026-12-29-final-3-repeats.md). Only two scenarios need the model (a renamed button and an unfamiliar rejection page), so this mostly tests the protocol; see EVALUATION.md. The **first** eval run found a real bug in my own code (session expiry after commit), kept unedited in [docs/eval-history/2026-12-29-first-run.md](docs/eval-history/2026-12-29-first-run.md) and explained in [EVALUATION.md](EVALUATION.md).

## Three ways in

| Surface | For | Approval |
| --- | --- | --- |
| Web app (`api/`) | Upload a CSV, review, approve | Buttons; a signed single-use token per draft |
| MCP server (`pilot/mcp_server/`) | Claude Desktop or any MCP client | Tool tiers `read` / `draft` / `submit`; `submit_entry` needs a token from `python -m pilot.approve <draft_id>` |
| CLI (`python -m pilot.file_csv`) | Scripts and the joined demo | Dry run unless `--yes` |

## Quick start

You need Git and Python 3.12.

```bash
git clone https://github.com/munzahmed07/portalpilot.git
cd portalpilot
```

Settings come from a `.env` file in the folder you run commands from (copied from `.env.example`). Anything already set in the shell wins over the file.

**macOS / Linux**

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

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1            # Command Prompt: .venv\Scripts\activate.bat
pip install -r requirements.txt
python -m playwright install chromium
copy .env.example .env                # then open .env in Notepad and fill it in
$env:PYTHONUTF8 = "1"                 # Command Prompt: set PYTHONUTF8=1

# window 1: the mock portal (login demo / demo)
uvicorn portal.app:create_app --factory --port 8100
# window 2 (activate the venv there too): PortalPilot
uvicorn api.main:create_app --factory --port 8000
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. To override one setting for a single command, use `$env:PP_LLM_PROVIDER = "offline"` in PowerShell or `set PP_LLM_PROVIDER=offline` in Command Prompt.

Or with Docker: `docker compose up --build`, then open http://localhost:8000.

Then, on any system:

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
