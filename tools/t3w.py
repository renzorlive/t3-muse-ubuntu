#!/usr/bin/env python3
"""t3w: ask T3 Code to do work, via the `t3 thread` CLI bundled with it.

Subcommands (all print the CLI's JSON output):
    python3 t3w.py start <project> <message> [--worktree <ref>
                       [--branch <name>]] [--provider <id> --model <slug>]
                       [--supervised] [--wait]
    python3 t3w.py send <thread-id> <message> [--wait]
    python3 t3w.py show <thread-id>
    python3 t3w.py list [project]
    python3 t3w.py add-project <path> [--title <title>]

<project> is a project id or any path inside the project's folder.
A project without a
default model needs --provider and --model, always given together.
`start` prints {"threadId", "projectId", "runId"}. With --wait the tool
waits for the run to finish and passes the CLI's exit code through
(0 = completed, 1 = run failed, 2 = the agent is waiting for a human
answer or approval).

Without --supervised a thread starts in the project's default permission
mode, which is Full access unless changed in T3 Code. With it the thread
asks before commands and file changes. The CLI has no option for that, so
the empty thread is created over the WebSocket t3a.py uses (this needs its
token), its mode is checked, and only then the message is sent with the
CLI. The output adds runtimeMode and warnings: allow rules in the
project's Claude settings run without asking even in a Supervised thread.
--supervised does not go with --worktree: T3 Code would run the project's
worktree setup commands without asking. `send` keeps the thread's mode.

start/send are write operations: they create threads and send prompts.
The bridge only runs this tool for requests the user asked Muse to
make. The CLI itself needs no token on the host machine; it uses the
running T3 Code server's local session. The CLI is T3M_T3CLI when set
(install.sh sets it for the bridge), else ~/.t3/bin/t3,
~/.local/bin/t3 or t3 on PATH.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import uuid

DEFAULT_CLIS = [os.path.expanduser("~/.t3/bin/t3"),
                os.path.expanduser("~/.local/bin/t3")]
CLI_TIMEOUT = 560  # the bridge caps requests at 600s; stay inside it
SUPERVISED = "approval-required"  # T3 Code's name for the mode
CLAUDE_SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
MAX_TITLE = 80

USAGE = "usage: t3w.py start|send|show|list ..."


def find_cli() -> str:
    """T3M_T3CLI when set, else the usual install places, else PATH."""
    if "T3M_T3CLI" in os.environ:
        return os.environ["T3M_T3CLI"]
    for cli in DEFAULT_CLIS:
        if os.path.isfile(cli) and os.access(cli, os.X_OK):
            return cli
    return shutil.which("t3") or DEFAULT_CLIS[0]


def fail(message: str, code: int) -> int:
    print(json.dumps({"error": message}))
    return code


def _parse_start(rest: list):
    """Parse start arguments into a CLI call, or None when malformed."""
    if len(rest) < 2:
        return None
    call = ["thread", "start", rest[0], rest[1]]
    tail = rest[2:]
    wait = False
    i = 0
    while i < len(tail):
        token = tail[i]
        if token == "--wait":
            wait = True
            i += 1
        elif token in ("--worktree", "--branch", "--provider", "--model") \
                and i + 1 < len(tail):
            call += [token, tail[i + 1]]
            i += 2
        else:
            return None
    if ("--provider" in call[4:]) != ("--model" in call[4:]):
        return None
    if wait:
        call.append("--wait")
    call.append("--json")
    return call


def build_call(argv: list):
    """Translate our argv into the t3 CLI argv, or return None."""
    cmd, rest = argv[1], argv[2:]
    wait = bool(rest) and rest[-1] == "--wait"
    if wait:
        rest = rest[:-1]
    if cmd == "start":
        return _parse_start(argv[2:])
    if cmd == "add-project" and not wait:
        # No --json here: `t3 project add` predates the JSON output
        # convention; pass its plain output through.
        if len(rest) == 1:
            return ["project", "add", rest[0]]
        if len(rest) == 3 and rest[1] == "--title":
            return ["project", "add", rest[0], "--title", rest[2]]
        return None
    if cmd == "send" and len(rest) == 2:
        call = ["thread", "send", rest[0], rest[1]]
    elif cmd == "show" and len(rest) == 1 and not wait:
        call = ["thread", "show", rest[0]]
    elif cmd == "list" and len(rest) <= 1 and not wait:
        call = ["thread", "list"]
        if rest:
            call += ["--project", rest[0]]
    else:
        return None
    if wait:
        call.append("--wait")
    call.append("--json")
    return call


class StartError(Exception):
    def __init__(self, message: str, code: int = 2, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def find_project(projects: list, wanted: str) -> dict:
    """The project with this id, else the deepest one containing the path."""
    for project in projects:
        if project["id"] == wanted:
            return project
    path = os.path.realpath(os.path.expanduser(wanted))
    roots = [(os.path.realpath(p["workspaceRoot"]), p) for p in projects]
    inside = [(root, p) for root, p in roots
              if os.path.commonpath([root, path]) == root]
    if not inside:
        raise StartError(f"no T3 Code project contains {wanted}; pass a "
                         "project id or a path inside its folder")
    deepest = max(len(root) for root, _ in inside)
    matches = [p for root, p in inside if len(root) == deepest]
    if len(matches) > 1:
        raise StartError("several projects use this folder; pass one id: "
                         + ", ".join(p["id"] for p in matches))
    return matches[0]


def allow_rule_warnings(folder: str) -> list:
    """Name the Claude settings files whose allow rules skip approvals.

    The rules themselves stay out: an allowed command can hold a secret.
    """
    warnings = []
    for name in CLAUDE_SETTINGS:
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as f:
                rules = json.load(f).get("permissions", {}).get("allow", [])
            count = len(rules)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, AttributeError, TypeError):
            warnings.append(f"{path} could not be read; it may hold allow "
                            "rules that skip approval")
            continue
        if count:
            warnings.append(f"{path} has {count} allow rule(s); a Claude "
                            "thread runs what they match without asking, "
                            "even in Supervised")
    return warnings


def create_supervised(rpc, wanted: str, message: str, model) -> dict:
    """Create an empty Supervised thread and prove its mode."""
    project = find_project(rpc.shell_snapshot()["projects"], wanted)
    selection = model or project.get("defaultModelSelection")
    if not selection:
        raise StartError("the project has no default model; pass --provider "
                         "and --model")
    # Chosen here so that a lost reply still leaves an id to check.
    thread_id = str(uuid.uuid4())
    try:
        launched = rpc.call("orchestration.launchThread", {
            "commandId": f"t3w:{uuid.uuid4()}",
            "creationSource": "mcp",
            "threadId": thread_id,
            "projectId": project["id"],
            "title": message.strip().splitlines()[0][:MAX_TITLE].strip(),
            "modelSelection": selection,
            "runtimeMode": SUPERVISED,
            "interactionMode": "default",
            "workspaceStrategy": {"type": "root"},
        })
        thread = launched["projection"]["thread"]
        mode = thread["runtimeMode"]
    except Exception as e:
        raise StartError(
            "T3 Code did not confirm the new thread "
            f"({getattr(e, 'message', type(e).__name__)}). The message was "
            "not sent; an empty thread may exist", 7, threadId=thread_id)
    if mode != SUPERVISED:
        raise StartError(f"T3 Code created the thread in {mode} mode, not "
                         "Supervised. The message was not sent", 7,
                         threadId=thread_id, runtimeMode=mode)
    folder = thread.get("worktreePath") or project["workspaceRoot"]
    return {"threadId": thread_id, "projectId": project["id"],
            "runtimeMode": mode, "warnings": allow_rule_warnings(folder)}


def start_supervised(cli: str, call: list) -> int:
    """Run a parsed start call (see _parse_start) in Supervised mode."""
    import t3a  # only this path needs the token and the WebSocket client
    began = time.monotonic()
    wanted, message, tail = call[2], call[3], call[4:]
    if not message.strip():
        return fail("the message is empty", 2)
    if "--worktree" in tail or "--branch" in tail:
        return fail("--supervised does not go with --worktree or --branch: "
                    "T3 Code would run the project's worktree setup "
                    "commands without asking", 2)
    model = None
    if "--provider" in tail:
        model = {"instanceId": tail[tail.index("--provider") + 1],
                 "model": tail[tail.index("--model") + 1]}
    try:
        token = t3a.read_token()
        ws = t3a.WebSocket.connect(*t3a.server_address(), token)
        try:
            started = create_supervised(t3a.Rpc(ws), wanted, message, model)
        finally:
            ws.close()
    except StartError as e:
        print(json.dumps({"error": str(e), **e.details}))
        return e.code
    except t3a.T3aError as e:
        return fail(f"{e.code}: {e.message}", t3a.EXIT_CODES.get(e.code, 4))
    except (OSError, ValueError, KeyError, TypeError) as e:
        return fail(f"T3 Code gave no usable answer ({type(e).__name__}); "
                    "no thread was created", 4)
    send = ["thread", "send", started["threadId"], message]
    if "--wait" in tail:
        send.append("--wait")
    try:
        proc = subprocess.run(
            [cli] + send + ["--json"], stdin=subprocess.DEVNULL,
            capture_output=True, text=True,
            timeout=CLI_TIMEOUT - (time.monotonic() - began))
    except subprocess.TimeoutExpired:
        print(json.dumps({**started, "error": "t3 CLI timed out; the message "
                          "may have been sent. Check the thread first"}))
        return 4
    try:
        sent = json.loads(proc.stdout)
        if not isinstance(sent, dict):
            raise ValueError
    except ValueError:
        sent = {"error": "the thread was created, but t3 CLI did not confirm "
                         "the message. Check the thread before sending again"}
    print(json.dumps({**sent, **started}, ensure_ascii=False))
    sys.stderr.write(proc.stderr)
    return proc.returncode or (1 if "error" in sent and "runId" not in sent
                               else 0)


def main(argv: list) -> int:
    if len(argv) < 2:
        return fail(USAGE, 2)
    # Only options can follow a start's project and message.
    supervised = argv[1] == "start" and "--supervised" in argv[4:]
    if supervised:
        argv = argv[:4] + [a for a in argv[4:] if a != "--supervised"]
    call = build_call(argv)
    if call is None:
        return fail(USAGE, 2)
    cli = find_cli()
    if not os.path.isfile(cli) or not os.access(cli, os.X_OK):
        return fail(f"t3 CLI not found or not executable: {cli}", 3)
    if supervised:
        return start_supervised(cli, call)
    try:
        proc = subprocess.run(
            [cli] + call,
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=CLI_TIMEOUT)
    except subprocess.TimeoutExpired:
        return fail(f"t3 CLI timed out after {CLI_TIMEOUT}s", 4)
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
