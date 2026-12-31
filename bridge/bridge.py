#!/usr/bin/env python3
"""T3 Bridge daemon for Muse (Ubuntu fork).

Watches ~/t3-muse-bridge/inbox/ for request JSON files placed there through
the user's Muse device channel, runs allowlisted T3 tool commands, and
writes results to ~/t3-muse-bridge/outbox/<id>.json.

Design rules:
- No network listener. Only local inbox files can request commands.
- Gadget notifications run separately using the configuration read at startup.
- Mailbox allowlist: the built-in bridge-ping, our read-only reader
  t3r.py (schema / health / status), our task writer t3w.py
  (start / send / show / list — the only write path, run solely for
  requests the user asked Muse to make), and our answer relay t3a.py
  (issue-token / renew / pending / answer — only relays decisions the user
  made; approve/deny need the one-time --approval-nonce). No arbitrary
  shell, no other programs.
- A request runs at most once. It moves to processing/ before anything
  runs; one left there by a crash is reported as "outcome unknown" at the
  next start, never run again.
- Every request is archived under done/ for audit.
"""
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE = os.environ.get("T3_BRIDGE_HOME") or os.path.expanduser("~/t3-muse-bridge")
INBOX = os.path.join(BASE, "inbox")
OUTBOX = os.path.join(BASE, "outbox")
PROCESSING = os.path.join(BASE, "processing")
DONE = os.path.join(BASE, "done")
TOOLS = os.environ.get("T3_TOOLS_HOME") or os.path.expanduser("~/t3-muse-tools")

POLL_SECONDS = 0.5
DEFAULT_TIMEOUT = 120
WAIT_TIMEOUT = 590  # t3w --wait gives up by itself after 560 s
WRITE_GRACE = 2  # seconds without a write before bad JSON is final
WRITE_GRACE_MAX = 10
MAX_OUTPUT = 200_000  # bytes per stream

READER_SUBCOMMANDS = {"schema", "health", "status"}
WRITER_SUBCOMMANDS = {"start", "send", "show", "list", "add-project"}
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
# Covers every id form notify.PUBLIC_ID puts in a notice.
THREAD_ID = re.compile(
    r"^(?:(?:mcp:)?[0-9a-fA-F-]{32,40}|mcp:launch:[0-9a-f]{64}"
    rf"|thread:project:{_UUID}:{_UUID}|thread:subagent:[0-9a-f]{{16}})\Z")
SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}\Z")
PROVIDER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
# Slugs such as claude-opus-5-6, omniroute/auto/coding:free or name[1m].
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,199}\Z")
START_VALUES = {"--worktree": SAFE_REF, "--branch": SAFE_REF,
                "--provider": PROVIDER_ID, "--model": MODEL_ID}
MAX_MESSAGE = 20_000
T3A_SUBCOMMANDS_NO_ARGS = {"issue-token", "pending", "renew"}
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9:%_.~-]{0,799}")
APPROVAL_RESPONSES = {"approve", "deny"}
USER_APPROVED = "--user-approved"
NONCE_FLAG = "--approval-nonce"
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}\Z")
MAX_ANSWER = 4000


def _validate_start(rest):
    if len(rest) < 2:
        return "t3w start needs a project and a message"
    project, message = rest[0], rest[1]
    if project.startswith("-") or message.startswith("-"):
        return "t3w arguments must not start with -"
    if len(project) > 500:
        return "t3w start project argument too long"
    if len(message) > MAX_MESSAGE:
        return "t3w message too long"
    tail = rest[2:]
    i = 0
    while i < len(tail):
        token = tail[i]
        if token in ("--wait", "--supervised"):
            i += 1
        elif token in START_VALUES:
            if i + 1 >= len(tail) or not START_VALUES[token].match(tail[i + 1]):
                return f"t3w start {token} needs a safe value"
            i += 2
        else:
            return f"t3w start argument not allowed: {token}"
    if ("--provider" in tail) != ("--model" in tail):
        return "t3w start needs --provider and --model together"
    if "--supervised" in tail and ("--worktree" in tail or "--branch" in tail):
        return "t3w start --supervised does not go with --worktree or --branch"
    return None


def _validate_writer(rest, sub):
    if sub == "start":
        return _validate_start(rest)
    if sub == "send":
        if rest and rest[-1] == "--wait":
            rest = rest[:-1]
        if len(rest) != 2:
            return "t3w send needs exactly two arguments"
        target, message = rest
        if target.startswith("-") or message.startswith("-"):
            return "t3w arguments must not start with -"
        if not THREAD_ID.match(target):
            return "t3w send needs a valid thread id"
        if len(message) > MAX_MESSAGE:
            return "t3w message too long"
        return None
    if sub == "add-project":
        if len(rest) == 1:
            path, title = rest[0], None
        elif len(rest) == 3 and rest[1] == "--title":
            path, title = rest[0], rest[2]
        else:
            return "t3w add-project needs a path and optional --title"
        if not path.startswith("/") or len(path) > 500 or "\n" in path:
            return "t3w add-project needs an absolute path"
        if title is not None and (not title or len(title) > 200
                                  or title.startswith("-")):
            return "t3w add-project title not allowed"
        return None
    if sub == "show":
        if len(rest) != 1 or not THREAD_ID.match(rest[0]):
            return "t3w show needs a valid thread id"
        return None
    if sub == "list":
        if len(rest) > 1:
            return "t3w list takes at most one project argument"
        if rest and rest[0].startswith("-"):
            return "t3w list project must not start with -"
        return None
    return f"t3w.py subcommand not allowed: {sub}"


def _validate_t3a(rest, sub):
    if sub in T3A_SUBCOMMANDS_NO_ARGS:
        return f"t3a {sub} takes no arguments" if rest else None
    if sub != "answer":
        return f"t3a.py subcommand not allowed: {sub}"
    # Ubuntu fork: approve/deny must carry the one-time nonce the bridge
    # minted for this request (see approvals.py). The bare upstream
    # --user-approved flag is rejected at the mailbox boundary.
    nonce = None
    if len(rest) >= 2 and rest[-2] == NONCE_FLAG:
        nonce, rest = rest[-1], rest[:-2]
    if USER_APPROVED in rest:
        return f"t3a answer {USER_APPROVED} is not accepted; use {NONCE_FLAG}"
    if len(rest) != 2:
        return "t3a answer needs a request id and a response"
    request_id, response = rest
    if not REQUEST_ID.fullmatch(request_id):
        return "t3a answer needs a valid request id"
    if response in APPROVAL_RESPONSES:
        if nonce is None or not NONCE_RE.match(nonce):
            return f"t3a answer {response} needs {NONCE_FLAG} <nonce>"
        return None
    if nonce is not None:
        return f"t3a answer {NONCE_FLAG} only goes with approve or deny"
    if not response.strip() or "\x00" in response:
        return "t3a answer text is empty or invalid"
    if len(response) > MAX_ANSWER:
        return "t3a answer text too long"
    if response.lstrip().startswith("-"):
        return "t3a answer text must not start with -"
    return None


def validate(argv):
    """Return an error string, or None when the argv is allowed."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        return "argv must be a non-empty list of strings"
    if argv == ["bridge-ping"]:
        return None
    if argv[:2] == ["python3", "t3r.py"] and len(argv) == 3:
        if argv[2] not in READER_SUBCOMMANDS:
            return f"t3r.py subcommand not allowed: {argv[2]}"
        return None
    if argv[:2] == ["python3", "t3w.py"] and len(argv) >= 3:
        return _validate_writer(argv[3:], argv[2])
    if argv[:2] == ["python3", "t3a.py"] and len(argv) >= 3:
        return _validate_t3a(argv[3:], argv[2])
    return "command not on the allowlist"


def _inject_nonces(stdout):
    """Mint a one-time nonce per answerable request in t3a pending output.

    Questions get one too: their answer can be the word approve or deny,
    which the mailbox only accepts with a nonce.
    """
    try:
        entries = json.loads(stdout)
    except Exception:
        return stdout
    if not isinstance(entries, list):
        return stdout
    import approvals
    store = approvals.ApprovalStore(BASE)
    store.prune()
    for entry in entries:
        if isinstance(entry, dict) and entry.get("answerable") \
                and entry.get("request_id"):
            nonce, expires = store.mint(str(entry["request_id"]))
            entry["approval_nonce"] = nonce
            entry["approval_nonce_expires_at"] = int(expires)
    return json.dumps(entries, indent=2)


def _run_tool(argv, timeout):
    """Like subprocess.run, but a timeout kills the tool's children too."""
    proc = subprocess.Popen(
        argv, cwd=TOOLS, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


def run_request(req):
    # Only the daemon owner may choose tool paths and the T3 runtime.
    if "env" in req:
        return {"ok": False, "error": "mailbox environment overrides are not allowed"}
    argv = req.get("argv")
    err = validate(argv)
    if err:
        return {"ok": False, "error": err}
    if argv == ["bridge-ping"]:
        return {
            "ok": True,
            "exit_code": 0,
            "stdout": json.dumps(
                {
                    "pong": True,
                    "hostname": os.uname().nodename,
                    "tools_folder_exists": os.path.isdir(TOOLS),
                    "python": sys.version.split()[0],
                }
            ),
            "stderr": "",
        }
    # Approval relay: verify+consume the nonce here, then hand t3a the
    # flag it expects. The nonce never reaches the tool or its logs.
    if argv[:3] == ["python3", "t3a.py", "answer"] and argv[4] in APPROVAL_RESPONSES:
        import approvals
        store = approvals.ApprovalStore(BASE)
        if not store.verify_and_consume(argv[3], argv[-1]):
            return {"ok": False, "error": "approval nonce invalid, expired or already used"}
        argv = argv[:-2] + [USER_APPROVED]
    default = WAIT_TIMEOUT if argv[1] == "t3w.py" and "--wait" in argv[4:] \
        else DEFAULT_TIMEOUT
    timeout = req.get("timeout", default)
    if type(timeout) not in (int, float) or not (1 <= timeout <= 600):
        timeout = default
    try:
        proc = _run_tool(argv, timeout)
        stdout = proc.stdout[:MAX_OUTPUT]
        if argv == ["python3", "t3a.py", "pending"] and proc.returncode == 0:
            stdout = _inject_nonces(stdout)
        return {
            "ok": True,
            "exit_code": proc.returncode,
            "stdout": stdout,
            "stderr": proc.stderr[:MAX_OUTPUT],
        }
    except FileNotFoundError as e:
        return {"ok": False, "error": f"not found (tools folder or program): {e}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "outcome": "unknown",
                "error": f"timeout after {timeout}s; T3 may still have acted on it. "
                         "Check the real state before sending it again"}
    except Exception:
        return {"ok": False, "error": traceback.format_exc(limit=3)}


def write_result(req_id, result):
    final = os.path.join(OUTBOX, f"{req_id}.json")
    with tempfile.NamedTemporaryFile(dir=OUTBOX, mode="w", encoding="utf-8", delete=False) as f:
        try:
            json.dump(result, f)
            f.flush()
            os.replace(f.name, final)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _load(path):
    """Read a claimed request, giving a slow writer time to finish it."""
    give_up = time.monotonic() + WRITE_GRACE_MAX
    while True:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as f:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise TypeError("expected a regular request file")
            try:
                return json.load(f)
            except ValueError:
                # The writer still holds this file open after the rename.
                if (time.time() - info.st_mtime >= WRITE_GRACE
                        or time.monotonic() >= give_up):
                    raise
        time.sleep(0.1)


def _request_id(req, fallback):
    """The id naming the reply and archive files; ValueError if unsafe."""
    if not isinstance(req, dict) or not req.get("id"):
        return fallback
    # Reply and archive names must stay inside their directories. In
    # particular an inbox request must never become ../notify.json.
    requested_id = str(req["id"])
    if ("/" in requested_id or not requested_id.isprintable()
            or len(requested_id.encode("utf-8")) > 250):
        raise ValueError("invalid request id")
    return requested_id


def _archive(claimed, name):
    target = os.path.join(DONE, name)
    if os.path.lexists(target):  # keep the audit record of a reused id
        target = os.path.join(DONE, f"repeat-{time.time_ns()}.json")
    os.replace(claimed, target)


# Results that could not be stored yet (say, a full disk), by claimed path.
# Only the delivery is retried, never the request.
_undelivered = {}


def _finish(claimed, req_id, archive_name, result):
    result.setdefault("exit_code", 0 if result.get("ok") else 2)
    result["id"] = req_id
    result.setdefault("finished_at", time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    try:
        write_result(req_id, result)
        _archive(claimed, archive_name)
    except Exception as exc:
        if claimed not in _undelivered:
            print(f"result not stored, will retry ({type(exc).__name__})", flush=True)
        _undelivered[claimed] = (req_id, archive_name, result)
    else:
        _undelivered.pop(claimed, None)


def process(path):
    name = os.path.basename(path)
    claimed = os.path.join(PROCESSING, name)
    if os.path.lexists(claimed):
        return  # an earlier request of this name is still being delivered
    # Claim first: from here on nothing can run this request again.
    os.rename(path, claimed)
    req_id = name[:-5]
    try:
        req = _load(claimed)
    except Exception as e:
        _finish(claimed, req_id, name, {"ok": False, "error": f"bad request json: {e}"})
        return
    try:
        req_id = _request_id(req, req_id)
    except ValueError:
        _finish(claimed, req_id, name, {"ok": False, "error": "invalid request id"})
        return
    try:
        result = run_request(req if isinstance(req, dict) else {})
    except Exception:
        result = {"ok": False, "error": traceback.format_exc(limit=3)}
    _finish(claimed, req_id, f"{req_id}.json", result)


def recover():
    """Report requests a previous daemon claimed but did not finish."""
    for name in sorted(os.listdir(PROCESSING)):
        claimed = os.path.join(PROCESSING, name)
        req_id = name[:-5] if name.endswith(".json") else name
        try:
            req_id = _request_id(_load(claimed), req_id)
        except Exception:
            pass
        try:
            # The claim set ctime, so a newer result belongs to this request
            # and only the archiving is missing.
            delivered = (os.stat(os.path.join(OUTBOX, f"{req_id}.json")).st_mtime_ns
                         >= os.lstat(claimed).st_ctime_ns)
        except OSError:
            delivered = False
        if delivered:
            try:
                _archive(claimed, f"{req_id}.json")
            except OSError:
                traceback.print_exc()
            continue
        _finish(claimed, req_id, f"{req_id}.json", {
            "ok": False, "outcome": "unknown",
            "error": "the bridge stopped during this request; outcome unknown. "
                     "It was not run again. Check the real state before "
                     "sending it again"})


_stopping = False


def _stop(_signum, _frame):
    # Let the current request finish; the main loop then exits.
    global _stopping
    _stopping = True


def main():
    for d in (INBOX, OUTBOX, PROCESSING, DONE):
        os.makedirs(d, exist_ok=True)
    signal.signal(signal.SIGTERM, _stop)
    recover()
    if os.path.isfile(os.path.join(BASE, "notify.json")):
        try:
            # Reuse the installed t3a transport and its adjacent credential.
            sys.path.insert(1, TOOLS)
            import notify
            notify.start(Path(BASE))
        except Exception as exc:
            print(f"notify: disabled, check module and notify.json ({type(exc).__name__})",
                  flush=True)
    print(f"t3-bridge watching {INBOX}", flush=True)
    while not _stopping:
        for claimed, pending in list(_undelivered.items()):
            _finish(claimed, *pending)
        try:
            names = sorted(os.listdir(INBOX))
        except OSError:
            traceback.print_exc()
            names = []
        for name in names:
            if _stopping:
                break
            if name.endswith(".json"):
                try:
                    process(os.path.join(INBOX, name))
                except Exception:
                    # One bad entry must not hold up the ones after it.
                    traceback.print_exc()
        if not _stopping:
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
