#!/usr/bin/env python3
"""One-time approval nonces (Ubuntu fork hardening).

Upstream relied on a bare --user-approved flag: anyone able to write the
mailbox could add it. Here the bridge mints a short-lived, single-use
nonce bound to one pending approval request_id when it serves
`t3a pending`. The agent shows the nonce to the user in chat; the user
quotes it back with their decision; the relay request must carry it.
The store keeps only SHA-256 hashes, verifies in constant time and
expires each nonce after TTL_SECONDS. (The plain nonce is still in the
`pending` result under outbox/, inside the 0700 bridge directory.)

Polling `pending` again adds a nonce without cancelling the one the user
was already shown. A correct nonce consumes every nonce of the request;
MAX_FAILURES wrong ones do the same.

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
import tempfile
import time
from pathlib import Path

TTL_SECONDS = 600
NONCE_BYTES = 9  # 12 urlsafe chars, short enough to quote in chat
MAX_NONCES = 20  # per request; the oldest is dropped first
MAX_FAILURES = 5


class ApprovalStore:
    def __init__(self, base):
        self.dir = Path(base) / "approvals"
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)

    def _path(self, request_id):
        key = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
        return self.dir / f"{key}.json"

    def _read(self, path, now):
        """Return the record with its unexpired nonces, or None."""
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, encoding="utf-8") as f:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() \
                        or info.st_mode & 0o077:
                    return None
                record = json.load(f)
            live = [{"sha256": str(n["sha256"]), "expires_at": float(n["expires_at"])}
                    for n in record["nonces"] if now <= float(n["expires_at"])]
            if not live:
                return None
            return {"request_id": record["request_id"], "nonces": live,
                    "failures": int(record["failures"])}
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def _write(self, path, record):
        # mkstemp creates the file 0600; the rename keeps readers whole.
        fd, tmp = tempfile.mkstemp(dir=self.dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(record, f)
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def mint(self, request_id, now=None):
        """Add a nonce for request_id; earlier unexpired ones stay valid."""
        now = time.time() if now is None else now
        nonce = secrets.token_urlsafe(NONCE_BYTES)
        path = self._path(request_id)
        record = self._read(path, now)
        if record is None or record["request_id"] != request_id:
            record = {"request_id": request_id, "nonces": [], "failures": 0}
        expires = now + TTL_SECONDS
        record["nonces"].append({
            "sha256": hashlib.sha256(nonce.encode()).hexdigest(),
            "expires_at": expires})
        record["nonces"] = record["nonces"][-MAX_NONCES:]
        self._write(path, record)
        return nonce, expires

    def verify_and_consume(self, request_id, nonce, now=None):
        """True only for a fresh, matching, unused nonce of request_id."""
        now = time.time() if now is None else now
        path = self._path(request_id)
        record = self._read(path, now)
        if record is None or record["request_id"] != request_id:
            path.unlink(missing_ok=True)
            return False
        actual = hashlib.sha256(str(nonce).encode()).hexdigest()
        if any([hmac.compare_digest(n["sha256"].encode(), actual.encode())
                for n in record["nonces"]]):
            # Consume before approving: if this fails, nothing is approved.
            path.unlink()
            return True
        record["failures"] += 1
        if record["failures"] >= MAX_FAILURES:
            path.unlink(missing_ok=True)
        else:
            self._write(path, record)
        return False

    def prune(self, now=None):
        now = time.time() if now is None else now
        for path in self.dir.glob("*.json"):
            if self._read(path, now) is None:
                path.unlink(missing_ok=True)
