# t3-muse for Ubuntu

[Română](README.ro.md)

Operate [T3 Code](https://github.com/pingdotgg/t3code) on an Ubuntu
machine from Muse chat: start and read threads, get a message when a
thread finishes or needs you, and approve or deny commands with a
one-time code.

This is an independent Ubuntu fork of
[mzkmnk-labs/t3-muse](https://github.com/mzkmnk-labs/t3-muse) v2.0.0
(MIT), pinned to commit `93ec71e`. See [PROVENANCE.md](PROVENANCE.md).
It is not affiliated with T3 Code or Meta.

> **Read this first.** Pairing Muse Gadget lets Muse run any command as
> the account you install it for, so Muse can go around this bridge. The
> bridge has no filesystem sandbox either. See [Known risks](#known-risks).

## How it works

- **Bridge.** Muse writes a JSON request to `~/t3-muse-bridge/inbox/`
  through the Gadget. A systemd user service runs it if it is on a strict
  allowlist and writes the result to `outbox/`. It opens no network port.
- **Tools.** `t3r` reads T3 state, `t3w` starts and messages threads,
  `t3a` lists pending requests and relays your answers.
- **Notifications.** The bridge listens to the local T3 server and sends
  notices with `musegadget send-user-msg`.
- **Approvals.** Each pending approval gets an `approval_nonce`. You quote
  it in chat with your decision; without a valid one the bridge refuses.
  It works once and expires after 10 minutes. Polling again does not
  cancel a nonce you were already shown, and five wrong attempts drop it.
- **At most one run.** A request moves to `processing/` before it runs. If
  the bridge stops midway, it reports `"outcome": "unknown"` at the next
  start and does **not** run the request again.
- **T3 Connect (optional).** Muse can also use T3 Code's own MCP server.
  Notifications and approvals still go through the bridge.

## Requirements

- Ubuntu with systemd and Python 3
- T3 Code installed and running, with its `t3` command
- For chat delivery: a Muse account, the Muse phone app, and Bluetooth LE
  on the machine while pairing

## Install

```bash
git clone https://github.com/renzorlive/t3-muse-ubuntu.git
cd t3-muse-ubuntu
./install.sh --dry-run   # shows what it would do
./install.sh
systemctl --user status t3-muse-bridge
loginctl enable-linger "$USER"   # optional: run without a login session
```

The installer looks for `t3` in `~/.t3/bin`, `~/.local/bin` and `PATH`,
pins it in the service, and stops if it is missing. To choose another
one: `T3M_T3CLI=/path/to/t3 ./install.sh`. Running it again updates the
files and restarts the bridge.

Then, keeping every token out of chat:

1. **Issue the T3 token** on the machine:
   `python3 ~/t3-muse-tools/t3a.py issue-token`. It is stored with mode
   0600, is used only over loopback, and lasts 90 days. Renew it with
   `t3a.py renew`.
2. **Install and pair Muse Gadget** with Meta's
   [Linux SDK](https://github.com/meta/muse-gadget-sdk/tree/main/linux).
   You create the SDK token yourself and type it into its installer.
3. **Turn on chat notices.** Put
   `{"sender": "local", "executable": "/usr/local/bin/musegadget"}` in
   `~/t3-muse-bridge/notify.json` (mode 0600), then restart the bridge:
   `touch ~/t3-muse-bridge/restart-trigger/go`. Add `project_id` to limit
   notices to one project, or `session_id` to use a side chat.
4. **Give Muse the two skills** in [`skills/`](skills/). They are written
   for the author's setup: replace the name `Rnz` and the default
   provider and model with your own.
5. **Test it:** `bridge-ping`, then `t3r health`, then approve a harmless
   command in a Supervised thread by quoting its nonce.
6. **Optional:** enable T3 Connect and add its MCP URL to Muse. Choose
   **Supervised** on the approval page.

## Supervised threads

`t3w start` uses the project's default permission mode, which is Full
access unless you changed it in T3 Code. Add `--supervised` to start one
thread that asks first:

```json
{"id": "r1", "argv": ["python3", "t3w.py", "start", "/path/to/project",
                      "Fix the tests", "--supervised"]}
```

- **What it means.** T3 Code holds commands and file changes until you
  approve or deny them, here with a nonce or in the app. Some read-only
  actions and T3 Code's own tools may run without asking, and
  [providers differ](https://github.com/pingdotgg/t3code/blob/main/docs/user/permission-modes.md).
  Tested with Claude on T3 Code 0.1.18; other providers are untested.
- **Allow rules skip it.** Claude runs whatever the project's
  `.claude/settings.json` and `.claude/settings.local.json` allow without
  asking. The output lists such files under `warnings`; the thread still
  starts. Only these two files in the thread's folder are checked, not
  your user settings or hooks.
- **`send` keeps the thread's mode.** The output of `start --supervised`
  and `show` both report `runtimeMode`.
- **No `--worktree`.** T3 Code would run the project's worktree setup
  commands without asking, so the combination is refused.
- It needs the T3 token from the install steps. The thread is created
  empty and gets the message only once T3 Code confirms the mode.

## Uninstall

`./install.sh --uninstall` removes the services and keeps the data. Add
`--purge` to delete `~/t3-muse-bridge` and `~/t3-muse-tools` too. The T3
token stays valid until it expires or you revoke it with
`t3 auth session revoke <id>`. Muse Gadget is removed separately, with its
own installer.

## Known risks

- **Muse has your account.** Gadget pairing gives Muse a shell as the
  chosen account. The allowlist limits what goes through the bridge, not
  what Muse can do on the machine.
- **No filesystem sandbox.** Ubuntu restricts unprivileged user
  namespaces, so a user service silently ignores settings such as
  `ProtectSystem`. For real isolation use a separate account or a
  container.
- **A nonce is not proof of a human.** It ties a decision to one request
  and moment, but any program that can read `outbox/` can see a fresh one.
  The rule in the skill still matters: never relay an approval the user
  did not quote.
- **Threads start in the project's default permission mode**, which is
  Full access unless you changed it. Such threads do not ask for approval.
  `--supervised` changes that for one thread, but it limits that thread's
  agent only: a Full access agent on the same account can approve for it.
- **Unofficial protocol.** Notices, approvals and `--supervised` use T3 Code's internal
  WebSocket protocol and can break when T3 Code updates.
- `t3r` can read the titles and states of all threads.

## Differences from upstream

- systemd user services instead of launchd
- a readable `install.sh` instead of the npm installer
- local or log notices only; the SSH sender is removed
- approval nonces; the bare `--user-approved` flag is refused
- at-most-once requests and a clean restart
- rewritten skills with no automatic sync

## Tests

```bash
for t in tests/test_*.py tools/test_*.py bridge/test_*.py; do python3 "$t"; done
```

## License

MIT, see [LICENSE](LICENSE).
