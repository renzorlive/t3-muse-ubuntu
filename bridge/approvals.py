#!/usr/bin/env python3
"""One-time approval nonces (Ubuntu fork hardening).

Upstream relied on a bare --user-approved flag: anyone able to write the
mailbox could add it. Here the bridge mints a short-lived, single-use
nonce bound to one pending approval request_id when it serves
`t3a pending`. The agent shows the nonce to the user in chat; the user
quotes it back with their decision; the relay request must carry it.
The bridge stores only a SHA-256 hash, verifies in constant time,
expires after TTL_SECONDS and consumes on first use (success or not,
so a guessed nonce cannot be retried against the same challenge).

Honest limit: an agent that can read `pending` output can see a fresh
nonce. The nonce therefore binds a decision to a specific request and
moment and stops blind mailbox writers; it is not proof against a
fully compromised agent. The procedural rule (never relay without the
user quoting the nonce in chat) remains load-bearing. See README.
"""
import hashlib
import hmac
import json
import os
import secrets
import stat
import time
from pathlib import Path

TTL_SECONDS = 600
NONCE_BYTES = 9  # 12 urlsafe chars, short enough to quote in chat


class ApprovalStore:
    def __init__(self, base):
        self.dir = Path(base) / "approvals"
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)

    def _path(self, request_id):
        key = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
        return self.dir / f"{key}.json"

    def mint(self, request_id, now=None):
        """Create/replace the challenge for request_id; return the nonce."""
        now = time.time() if now is None else now
        nonce = secrets.token_urlsafe(NONCE_BYTES)
        record = {
            "request_id": request_id,
            "nonce_sha256": hashlib.sha256(nonce.encode()).hexdigest(),
            "expires_at": now + TTL_SECONDS,
        }
        path = self._path(request_id)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f)
        os.chmod(path, 0o600)
        return nonce, record["expires_at"]

    def verify_and_consume(self, request_id, nonce, now=None):
        """True only for a fresh, matching, unused nonce. Always consumes."""
        now = time.time() if now is None else now
        path = self._path(request_id)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return False
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() \
                    or info.st_mode & 0o077:
                return False
            with os.fdopen(fd, encoding="utf-8") as f:
                record = json.load(f)
        except Exception:
            return False
        finally:
            path.unlink(missing_ok=True)
        if not isinstance(record, dict) or record.get("request_id") != request_id:
            return False
        if not isinstance(record.get("expires_at"), (int, float)) \
                or now > record["expires_at"]:
            return False
        expected = record.get("nonce_sha256")
        actual = hashlib.sha256(str(nonce).encode()).hexdigest()
        return isinstance(expected, str) and hmac.compare_digest(expected, actual)

    def prune(self, now=None):
        now = time.time() if now is None else now
        for path in self.dir.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                if now > float(record["expires_at"]):
                    path.unlink(missing_ok=True)
            except Exception:
                path.unlink(missing_ok=True)
