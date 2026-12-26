# t3-ubuntu-bridge (mailbox format, Ubuntu fork)

Mailbox: `~/t3-muse-bridge/{inbox,outbox,done}` on the workstation.
Request: one JSON file per request in inbox:
`{"id": "<unique>", "argv": [...]}` — no `env` key, ever.
Result: `outbox/<id>.json` with ok/exit_code/stdout/stderr.

Allowlist (bridge-enforced, argv validated):
- `["bridge-ping"]`
- `["python3","t3r.py","schema|health|status"]`
- `["python3","t3w.py","start|send|show|list|add-project", ...]`
- `["python3","t3a.py","pending|issue-token|renew"]`
- `["python3","t3a.py","answer","<request_id>","approve|deny",
   "--approval-nonce","<nonce quoted by Rnz>"]`
- `["python3","t3a.py","answer","<request_id>","<answer text>"]`

`t3a pending` output adds `approval_nonce` +
`approval_nonce_expires_at` (10 min, single-use) to answerable
approvals. The bare `--user-approved` flag is rejected by this fork.
Restart: drop a file in `restart-trigger/` (only with empty inbox).
