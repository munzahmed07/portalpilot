# Limitations

- **The portal is a mock that I wrote.** Real supplier portals have CAPTCHAs, multi-page forms, file uploads, iframes and anti-automation measures. None of those are handled. Automating a real portal also needs the owner's permission.
- **Few real-model decisions measured.** With Gemini 3.5 Flash-Lite the eval made only 6 model calls (3 repairs, 3 classifications), all correct. That shows the integration works, not that the model is reliable on unfamiliar portals.
- **One flow.** `NEW_ORDER_FLOW` is hand-written. A second portal needs a second flow; there is no automatic flow discovery.
- **Repair covers a renamed or re-identified element.** It does not cope with a re-ordered multi-step form or a field that moved to another page.
- **Search must exist.** The idempotency protocol assumes the portal lets you search by a field you control. Without that, duplicates can only be avoided by not retrying.
- **Single worker.** Rows are filed one at a time in one browser. Two PortalPilot instances filing the same batch at the same moment could both see "absent" and both file; a shared lock on `client_ref` would be needed.
- **Secrets.** `PP_APPROVAL_SECRET` and the portal password come from `.env`. There is no vault integration or rotation.
- **Approval UI has no login.** The web app is meant to run locally; anyone who can reach it can approve.

## Where it sits among existing tools

This is positioning, not a benchmark; I have not measured these products.

- **RPA suites** (UiPath, Automation Anywhere, Power Automate) record and replay portal steps with large ecosystems and enterprise controls. PortalPilot is far smaller; its point is the explicit exactly-once protocol and the eval that proves it.
- **LLM browser agents** (Browser Use, Skyvern and similar) let a model drive the whole page. PortalPilot deliberately does the opposite: deterministic steps, with the model limited to two narrow, code-checked decisions.
