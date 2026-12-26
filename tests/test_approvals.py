import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bridge"))
import approvals, bridge

class NonceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = approvals.ApprovalStore(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def test_roundtrip_single_use(self):
        nonce, _ = self.store.mint("req-1")
        self.assertTrue(self.store.verify_and_consume("req-1", nonce))
        self.assertFalse(self.store.verify_and_consume("req-1", nonce))
    def test_wrong_nonce_consumes(self):
        nonce, _ = self.store.mint("req-1")
        self.assertFalse(self.store.verify_and_consume("req-1", "wrongwrong"))
        self.assertFalse(self.store.verify_and_consume("req-1", nonce))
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

if __name__ == "__main__":
    unittest.main()

class InjectTest(unittest.TestCase):
    def test_pending_injection_mints_nonce(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            old = bridge.BASE; bridge.BASE = tmp
            try:
                out = bridge._inject_nonces(json.dumps([
                    {"kind":"approval","answerable":True,"request_id":"r9"},
                    {"kind":"user-input","answerable":True,"request_id":"q1"}]))
            finally:
                bridge.BASE = old
            entries = json.loads(out)
            self.assertIn("approval_nonce", entries[0])
            self.assertNotIn("approval_nonce", entries[1])
            store = approvals.ApprovalStore(tmp)
            self.assertTrue(store.verify_and_consume("r9", entries[0]["approval_nonce"]))
