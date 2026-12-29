"""File a CSV of orders into the portal from the command line.

    python -m pilot.file_csv orders.csv --yes                # against PORTAL_URL
    python -m pilot.file_csv orders.csv --yes --local-portal # starts the mock portal in-process

`--yes` is the human approval step for the command-line path: without it the rows are
validated and printed (a dry run) and nothing is sent. The web app and MCP server use
signed, single-use approval tokens instead.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from api.main import parse_csv
from pilot.config import Settings
from pilot.harness.trace import Tracer
from pilot.llm.client import LLMClient
from pilot.service import FilingSession


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--yes", action="store_true", help="approve filing (otherwise dry run)")
    ap.add_argument("--local-portal", action="store_true", help="start the mock portal for this run")
    ap.add_argument("--portal-db", default=None, help="mock portal database file (keeps orders between runs)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    entries, errors = parse_csv(Path(args.csv).read_bytes())
    for e in errors:
        print(f"invalid row skipped: {e}", file=sys.stderr)
    if not args.yes:
        for e in entries:
            print(f"would file {e.client_ref}  {e.sku} x{e.qty}  {e.delivery_date}  ({e.source_id})")
        print("dry run: pass --yes to file these rows")
        return 0

    server = None
    if args.local_portal:
        from portal.server import PortalServer

        db = args.portal_db or str(Path(tempfile.mkdtemp()) / "portal.db")
        server = PortalServer(db).__enter__()
        os.environ["PORTAL_URL"] = server.url
    settings = Settings()
    tracer = Tracer(settings.trace_dir, "file_csv")
    llm = LLMClient(settings.llm_provider, settings.llm_model, tracer=tracer)
    results = []
    try:
        with FilingSession(settings, llm, tracer) as s:
            for e in entries:
                results.append(s.file_entry(e))
    finally:
        if server:
            server.__exit__(None, None, None)
    if args.json:
        print(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
    else:
        for r in results:
            print(f"{r.status.value:<17} {r.client_ref}  portal={','.join(r.portal_refs) or '-'}  {r.reason or ''}")
    return 0 if all(r.status.value in ("created", "already_existed") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
