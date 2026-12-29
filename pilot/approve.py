"""Human approval for drafts made through the MCP server.

    python -m pilot.approve <draft_id>

Shows the draft, asks the reviewer to type "yes", then prints a signed, single-use token
bound to that draft. The reviewer pastes the token back to the assistant, which can then
call submit_entry. The assistant never sees the signing secret, so it cannot mint a token.
"""

from __future__ import annotations

import sys

from pilot.config import Settings
from pilot.permissions import issue_approval
from pilot.store import Store


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    settings = Settings()
    draft = Store(settings.state_db).get_draft(argv[0])
    if draft is None:
        print("unknown draft id", file=sys.stderr)
        return 1
    if draft["status"] != "pending_approval":
        print(f"draft is {draft['status']}, not awaiting approval", file=sys.stderr)
        return 1
    e = draft["entry"]
    print(f"Draft {argv[0]}\n  client_ref {e.client_ref}\n  sku {e.sku}  qty {e.qty}  delivery {e.delivery_date}"
          f"\n  remarks {e.remarks!r}\n  source {e.source_id}")
    if input('Type "yes" to approve filing this order: ').strip().lower() != "yes":
        print("not approved")
        return 1
    print(issue_approval(settings.approval_secret, argv[0], e.client_ref, settings.approval_ttl_s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
