import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bridge"))
import approvals, bridge
os.umask(0o022)

class NonceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = approvals.ApprovalStore(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def test_roundtrip_single_use(self):
        nonce, _ = self.store.mint("req-1")
        self.assertTrue(self.store.verify_and_consume("req-1", nonce))
        self.assertFalse(self.store.verify_and_consume("req-1", nonce))
    def test_wrong_nonces_are_limited(self):
        nonce, _ = self.store.mint("req-1")
        for _ in range(approvals.MAX_FAILURES - 1):
            self.assertFalse(self.store.verify_and_consume("req-1", "wrongwrong"))
        self.assertTrue(self.store.verify_and_consume("req-1", nonce))
        nonce, _ = self.store.mint("req-1")
        for _ in range(approvals.MAX_FAILURES):
            self.assertFalse(self.store.verify_and_consume("req-1", "wrongwrong"))
        self.assertFalse(self.store.verify_and_consume("req-1", nonce))
    def test_polling_again_keeps_the_shown_nonce(self):
        shown, _ = self.store.mint("req-1")
        newer, _ = self.store.mint("req-1")
        self.assertTrue(self.store.verify_and_consume("req-1", shown))
        self.assertFalse(self.store.verify_and_consume("req-1", newer))
    def test_minting_does_not_extend_older_nonces(self):
        old, _ = self.store.mint("req-1", now=1000)
        new, _ = self.store.mint("req-1", now=1500)
        later = 1000 + approvals.TTL_SECONDS + 1
        self.assertFalse(self.store.verify_and_consume("req-1", old, now=later))
        self.assertTrue(self.store.verify_and_consume("req-1", new, now=later))
    def test_prune_drops_only_expired(self):
        self.store.mint("old", now=1000)
        kept, _ = self.store.mint("new", now=5000)
        self.store.prune(now=5001)
        self.assertEqual(len(list(self.store.dir.iterdir())), 1)
        self.assertTrue(self.store.verify_and_consume("new", kept, now=5001))
    def test_bound_to_request(self):
        nonce, _ = self.store.mint("req-1")
        self.assertFalse(self.store.verify_and_consume("req-2", nonce))
    def test_expiry(self):
        nonce, _ = self.store.mint("req-1", now=1000)
        self.assertFalse(self.store.verify_and_consume(
            "req-1", nonce, now=1000 + approvals.TTL_SECONDS + 1))
    def test_permissions(self):
        self.store.mint("req-1")
        modes = [oct(os.stat(os.path.join(self.store.dir, f)).st_mode & 0o777)
                 for f in os.listdir(self.store.dir)]
        self.assertEqual(modes, ["0o600"])

class ValidateTest(unittest.TestCase):
    def test_bare_user_approved_rejected(self):
        err = bridge.validate(["python3","t3a.py","answer","r1","approve","--user-approved"])
        self.assertIn("not accepted", err)
    def test_approve_needs_nonce(self):
        self.assertIsNotNone(bridge.validate(
            ["python3","t3a.py","answer","r1","approve"]))
    def test_approve_with_nonce_ok(self):
        self.assertIsNone(bridge.validate(
            ["python3","t3a.py","answer","r1","approve","--approval-nonce","abcDEF123_-x"]))
    def test_nonce_not_for_text_answer(self):
        self.assertIsNotNone(bridge.validate(
            ["python3","t3a.py","answer","r1","hello","--approval-nonce","abcDEF123_-x"]))
    def test_allowlist_still_strict(self):
        self.assertIsNotNone(bridge.validate(["rm","-rf","/"]))
        self.assertIsNone(bridge.validate(["bridge-ping"]))

class InjectTest(unittest.TestCase):
    def test_pending_injection_mints_nonce(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            old = bridge.BASE; bridge.BASE = tmp
            try:
                out = bridge._inject_nonces(json.dumps([
                    {"kind":"approval","answerable":True,"request_id":"r9"},
                    {"kind":"user-input","answerable":True,"request_id":"q1"},
                    {"kind":"approval","answerable":False,"request_id":"r8"}]))
            finally:
                bridge.BASE = old
            entries = json.loads(out)
            self.assertIn("approval_nonce", entries[0])
            self.assertIn("approval_nonce", entries[1])
            self.assertNotIn("approval_nonce", entries[2])
            store = approvals.ApprovalStore(tmp)
            self.assertTrue(store.verify_and_consume("r9", entries[0]["approval_nonce"]))

if __name__ == "__main__":
    unittest.main()
