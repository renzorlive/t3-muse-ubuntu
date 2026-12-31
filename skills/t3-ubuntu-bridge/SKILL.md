# t3-ubuntu-bridge (mailbox format, Ubuntu fork)

Mailbox: `~/t3-muse-bridge/{inbox,processing,outbox,done}` on the workstation.
Request: one JSON file per request in inbox:
`{"id": "<unique>", "argv": [...]}` — no `env` key, ever.
Write it as `inbox/<id>.tmp`, then rename it to `inbox/<id>.json`.
Use a new id for every request.
Result: `outbox/<id>.json` with ok/exit_code/stdout/stderr.
`"outcome": "unknown"` (timeout, or the bridge stopped mid-request) means
the action may have happened. Check with `t3w list`/`show` or `t3a
pending` first; never resend blindly.

Allowlist (bridge-enforced, argv validated):
- `["bridge-ping"]`
- `["python3","t3r.py","schema|health|status"]`
- `["python3","t3w.py","start|send|show|list|add-project", ...]`
  `start` takes `<project> <message>`, then optional `--worktree <ref>`,
  `--branch <name>`, `--wait`, and `--provider <id> --model <slug>`
  (always both). If the project has no default model T3 answers "Pass
  modelSelection": use `--provider claudeAgent_claudescoc --model
  claude-opus-5-6` unless Rnz asked for another. `list` needs a project
  path.
  Threads start in Full access by default; Rnz decided to keep it so
  (2026-12-31). Add `--supervised` only when Rnz asks for it: the thread
  then needs approval for commands and file changes. It does not go with
  `--worktree`/`--branch`. Relay every entry in the output's `warnings` to
  Rnz: those Claude allow rules run without approval even in Supervised.
  `send` keeps the thread's mode; `show` reports it as `runtimeMode`.
- `["python3","t3a.py","pending|issue-token|renew"]`
- `["python3","t3a.py","answer","<request_id>","approve|deny",
   "--approval-nonce","<nonce quoted by Rnz>"]`
- `["python3","t3a.py","answer","<request_id>","<answer text>"]`

`t3a pending` output adds `approval_nonce` +
`approval_nonce_expires_at` (10 min, single-use) to answerable
requests. A question needs it only when the answer is exactly `approve`
or `deny`. The bare `--user-approved` flag is rejected by this fork.
Restart: drop a file in `restart-trigger/` (any time; the
bridge finishes its current request first, up to 90 s).
