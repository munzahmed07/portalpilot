"""Repeatable evaluation: every scenario x N repeats x {portalpilot, naive baseline}.

Ground truth is the mock portal's own database after each run, not the agent's
claims. Usage:

    python -m evals.run --repeats 3 --agents portalpilot naive
    python -m evals.run --only renamed_submit_button --repeats 1

Writes evals/reports/<stamp>/results.jsonl and report.md. The report states which
LLM provider produced the numbers. With the default ``offline`` provider, the two
LLM decisions (step repair, result classification) are made by deterministic
heuristics, NOT a model.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import statistics
import tempfile
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import yaml

from baseline.naive_agent import NaiveSession
from pilot.config import Settings
from pilot.harness.trace import Tracer
from pilot.llm.client import LLMClient
from pilot.models import EntryRequest
from pilot.service import FilingSession
from portal.server import PortalServer

ROOT = Path(__file__).resolve().parent
SCENARIOS = ROOT / "scenarios" / "scenarios.yaml"


def load_scenarios(only: list[str] | None) -> list[dict]:
    data = yaml.safe_load(SCENARIOS.read_text(encoding="utf-8"))
    return [s for s in data if not only or s["name"] in only]


def run_one(agent: str, scenario: dict, server: PortalServer, settings: Settings, trace_dir: Path) -> list[dict]:
    server.reset()
    server.set_faults(scenario.get("faults", []))
    tracer = Tracer(trace_dir, run_id=f"{agent}-{scenario['name']}-{int(time.time() * 1000)}")
    if agent == "portalpilot":
        session = FilingSession(settings, LLMClient(settings.llm_provider, settings.llm_model, tracer=tracer), tracer)
    else:
        session = NaiveSession(settings, tracer)
    entries = [EntryRequest(**r) for r in scenario["rows"]]
    last: dict[str, dict] = {}
    with session:
        for _ in range(scenario.get("repeat_batch", 1)):
            for e in entries:
                t0 = time.perf_counter()
                res = session.file_entry(e)
                last[e.source_id] = {
                    "status": res.status.value,
                    "attempts": res.attempts,
                    "repairs": res.repairs,
                    "llm_calls": res.llm_calls,
                    "cost_usd": res.cost_usd,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "reason": res.reason,
                    "client_ref": e.client_ref,
                }
    counts = Counter(o["client_ref"] for o in server.orders())
    rows = []
    for sid, exp in scenario["expect"].items():
        got = last[sid]
        n = counts.get(got["client_ref"], 0)
        rows.append({
            "agent": agent,
            "scenario": scenario["name"],
            "source_id": sid,
            **got,
            "portal_count": n,
            "expected_status": exp["status"],
            "expected_count": exp["count"],
            "correct": got["status"] in exp["status"] and n == exp["count"],
            "duplicate_records": max(0, n - 1),
            "false_success": got["status"] in ("created", "already_existed") and n != 1,
        })
    return rows


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"


def summarise(rows: list[dict]) -> dict:
    lat = sorted(r["latency_ms"] for r in rows)
    p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else 0
    correct = sum(r["correct"] for r in rows)
    cost = sum(r["cost_usd"] for r in rows)
    return {
        "rows": len(rows),
        "correct": correct,
        "duplicate_records": sum(r["duplicate_records"] for r in rows),
        "rows_with_duplicates": sum(r["duplicate_records"] > 0 for r in rows),
        "false_success": sum(r["false_success"] for r in rows),
        "escalated": sum(r["status"] == "escalated" for r in rows),
        "repairs": sum(r["repairs"] for r in rows),
        "llm_calls": sum(r["llm_calls"] for r in rows),
        "cost_usd": round(cost, 6),
        "cost_per_correct_usd": round(cost / correct, 6) if correct else None,
        "latency_p50_ms": int(statistics.median(lat)) if lat else 0,
        "latency_p95_ms": p95,
    }


def write_report(out_dir: Path, rows: list[dict], meta: dict) -> str:
    by_agent: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_agent[r["agent"]].append(r)
    summaries = {a: summarise(rs) for a, rs in by_agent.items()}
    lines = [
        "# PortalPilot evaluation report",
        "",
        f"- Run at: {meta['started']} (UTC), duration {meta['duration_s']} s",
        f"- Repeats per scenario: {meta['repeats']}",
        f"- LLM provider: **{meta['provider']}** (model `{meta['model']}`)",
        "- Ground truth: the mock portal's database after each run",
    ]
    if meta["provider"] == "offline":
        lines.append("- Note: `offline` means the repair and classification decisions were made by "
                     "deterministic heuristics, not a language model. These numbers measure the harness, "
                     "the filing protocol and the heuristics; rerun with `PP_LLM_PROVIDER=gemini` for model numbers.")
    lines += ["", "## Summary", "",
              "| Metric | " + " | ".join(summaries) + " |",
              "| --- | " + " | ".join("---" for _ in summaries) + " |"]
    def row(label, fn):
        lines.append(f"| {label} | " + " | ".join(fn(s) for s in summaries.values()) + " |")
    row("Rows correct (status and portal state)", lambda s: pct(s["correct"], s["rows"]))
    row("Rows with duplicate records", lambda s: str(s["rows_with_duplicates"]))
    row("Extra duplicate records created", lambda s: str(s["duplicate_records"]))
    row("False success (claimed filed, portal disagrees)", lambda s: str(s["false_success"]))
    row("Escalated to a human", lambda s: str(s["escalated"]))
    row("Locator repairs", lambda s: str(s["repairs"]))
    row("LLM calls", lambda s: str(s["llm_calls"]))
    row("LLM cost (USD)", lambda s: f"{s['cost_usd']:.6f}")
    row("Latency per row p50 / p95 (ms)", lambda s: f"{s['latency_p50_ms']} / {s['latency_p95_ms']}")

    lines += ["", "## By scenario", "", "| Scenario | " + " | ".join(summaries) + " |",
              "| --- | " + " | ".join("---" for _ in summaries) + " |"]
    scen = list(dict.fromkeys(r["scenario"] for r in rows))
    for sc in scen:
        cells = []
        for a in summaries:
            rs = [r for r in by_agent[a] if r["scenario"] == sc]
            dup = sum(r["duplicate_records"] for r in rs)
            cells.append(pct(sum(r["correct"] for r in rs), len(rs)) + (f", {dup} dup" if dup else ""))
        lines.append(f"| {sc} | " + " | ".join(cells) + " |")

    failures = [r for r in rows if not r["correct"]]
    lines += ["", "## Incorrect rows", ""]
    if not failures:
        lines.append("None.")
    else:
        lines += ["| Agent | Scenario | Row | Status | Portal records | Expected | Reason |", "| --- | --- | --- | --- | --- | --- | --- |"]
        seen = set()
        for r in failures:
            key = (r["agent"], r["scenario"], r["source_id"], r["status"], r["portal_count"])
            if key in seen:
                continue
            seen.add(key)
            lines.append(f"| {r['agent']} | {r['scenario']} | {r['source_id']} | {r['status']} | {r['portal_count']} | "
                         f"{'/'.join(r['expected_status'])}, {r['expected_count']} | {' '.join(r['reason'].split())[:90]} |")
    text = "\n".join(lines) + "\n"
    (out_dir / "report.md").write_text(text, encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps({"meta": meta, "summaries": summaries}, indent=2), encoding="utf-8")
    return text


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--agents", nargs="+", default=["portalpilot", "naive"])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    args = ap.parse_args()

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out) / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    scenarios = load_scenarios(args.only)
    t0 = time.time()
    all_rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp, PortalServer(os.path.join(tmp, "portal.db")) as server:
        settings = dataclasses.replace(Settings(), portal_url=server.url)
        for rep in range(args.repeats):
            for sc in scenarios:
                for agent in args.agents:
                    rows = run_one(agent, sc, server, settings, out_dir / "traces")
                    for r in rows:
                        r["repeat"] = rep
                    all_rows += rows
                    ok = sum(r["correct"] for r in rows)
                    print(f"[{rep}] {agent:11s} {sc['name']:32s} {ok}/{len(rows)} correct")
    with (out_dir / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in all_rows:
            f.write(json.dumps(r) + "\n")
    meta = {
        "started": stamp,
        "duration_s": round(time.time() - t0, 1),
        "repeats": args.repeats,
        "provider": settings.llm_provider,
        "model": settings.llm_model if settings.llm_provider != "offline" else "none",
        "scenarios": len(scenarios),
    }
    print(write_report(out_dir, all_rows, meta))
    print(f"wrote {out_dir}")


if __name__ == "__main__":
    main()
