"""At-most-once execution, recovery, shutdown and the installer."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bridge"), str(ROOT / "tools")]
import bridge
import notify

os.umask(0o022)
COUNTING_TOOL = """import sys, time, pathlib
with open("runs", "a") as f: f.write("x")
time.sleep(float(pathlib.Path("delay").read_text()))
print("done")
"""


class Mailbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "bridge"
        self.tools = Path(tmp.name) / "tools"
        self.tools.mkdir()
        (self.tools / "t3w.py").write_text(COUNTING_TOOL)
        (self.tools / "delay").write_text("0")
        for name in ("INBOX", "OUTBOX", "PROCESSING", "DONE"):
            path = self.base / name.lower()
            path.mkdir(parents=True)
            p = patch.object(bridge, name, str(path))
            p.start()
            self.addCleanup(p.stop)
        for name, value in (("BASE", self.base), ("TOOLS", self.tools)):
            p = patch.object(bridge, name, str(value))
            p.start()
            self.addCleanup(p.stop)
        bridge._undelivered.clear()

    def put(self, rid="r1", folder="inbox", **extra):
        path = self.base / folder / f"{rid}.json"
        path.write_text(json.dumps(
            {"id": rid, "argv": ["python3", "t3w.py", "list"], **extra}))
        return path

    def result(self, rid="r1"):
        return json.loads((self.base / "outbox" / f"{rid}.json").read_text())

    def runs(self):
        path = self.tools / "runs"
        return len(path.read_text()) if path.exists() else 0

    def names(self, folder):
        return sorted(p.name for p in (self.base / folder).iterdir())


class AtMostOnce(Mailbox):
    def test_failed_delivery_is_retried_without_running_again(self):
        path = self.put()
        with patch.object(bridge, "write_result", side_effect=OSError("disk full")):
            bridge.process(str(path))
            for claimed, pending in list(bridge._undelivered.items()):
                bridge._finish(claimed, *pending)
        self.assertEqual(self.names("inbox"), [])
        self.assertEqual(self.names("processing"), ["r1.json"])
        for claimed, pending in list(bridge._undelivered.items()):
            bridge._finish(claimed, *pending)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(self.result()["stdout"], "done\n")
        self.assertEqual(self.names("processing"), [])
        self.assertEqual(bridge._undelivered, {})

    def test_leftover_is_reported_not_run(self):
        self.put(folder="processing")
        bridge.recover()
        self.assertEqual(self.runs(), 0)
        self.assertEqual(self.result()["outcome"], "unknown")
        self.assertEqual(self.names("done"), ["r1.json"])

    def test_recovery_keeps_a_delivered_result(self):
        self.put(folder="processing")
        time.sleep(0.02)
        bridge.write_result("r1", {"ok": True})
        bridge.recover()
        self.assertEqual(self.result(), {"ok": True})
        self.assertEqual(self.names("processing"), [])

    def test_recovery_ignores_an_older_result_of_the_same_id(self):
        bridge.write_result("r1", {"ok": True})
        time.sleep(0.02)
        self.put(folder="processing")
        bridge.recover()
        self.assertEqual(self.result()["outcome"], "unknown")

    def test_reused_id_keeps_both_audit_records(self):
        for _ in range(2):
            bridge.process(str(self.put()))
        self.assertEqual(len(self.names("done")), 2)

    def test_slow_writer(self):
        path = self.base / "inbox/slow.json"
        script = (f"import time\nf = open({str(path)!r}, 'w')\n"
                  "f.write('{\"argv\":'); f.flush(); time.sleep(0.6)\n"
                  "f.write('[\"bridge-ping\"]}'); f.close()\n")
        writer = subprocess.Popen([sys.executable, "-c", script])
        while not (path.exists() and path.stat().st_size):
            time.sleep(0.01)
        bridge.process(str(path))
        writer.wait()
        self.assertTrue(self.result("slow")["ok"])

    def test_timeout_kills_children_and_says_unknown(self):
        (self.tools / "t3w.py").write_text(
            "import subprocess\n"
            "p = subprocess.Popen(['sleep', '30'])\n"
            "open('child', 'w').write(str(p.pid))\np.wait()\n")
        bridge.process(str(self.put(timeout=1)))
        self.assertEqual(self.result()["outcome"], "unknown")
        child = Path("/proc") / (self.tools / "child").read_text() / "stat"
        deadline = time.time() + 5
        while child.exists() and ") Z " not in child.read_text():
            self.assertLess(time.time(), deadline, "child survived")
            time.sleep(0.05)

    def test_wait_gets_the_long_default(self):
        with patch.object(bridge, "_run_tool") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            for tail, expected in (([], 120), (["--wait"], 590)):
                bridge.run_request({"argv": [
                    "python3", "t3w.py", "send", "a" * 32, "hi", *tail]})
                self.assertEqual(run.call_args.args[1], expected)

    def test_sigterm_finishes_the_current_request_only(self):
        (self.tools / "delay").write_text("1")
        self.put("a")
        self.put("b")
        env = dict(os.environ, T3_BRIDGE_HOME=str(self.base),
                   T3_TOOLS_HOME=str(self.tools))
        proc = subprocess.Popen([sys.executable, str(ROOT / "bridge/bridge.py")],
                                env=env, stdout=subprocess.DEVNULL)
        self.addCleanup(proc.kill)
        deadline = time.time() + 10
        while not self.runs():
            self.assertLess(time.time(), deadline)
            time.sleep(0.02)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assertTrue(self.result("a")["ok"])
        self.assertEqual(self.names("inbox"), ["b.json"])
        self.assertEqual(self.names("processing"), [])

    def test_every_id_shown_in_notices_is_accepted(self):
        uid = "0f8fad5b-d9cb-469f-a165-70867728950e"
        for tid in (uid, f"mcp:{uid}", "mcp:launch:" + "a" * 64,
                    f"thread:project:{uid}:{uid}", "thread:subagent:" + "a" * 16):
            self.assertEqual(notify.public_id(tid), tid)
            self.assertIsNone(bridge.validate(["python3", "t3w.py", "show", tid]))


class Installer(unittest.TestCase):
    """Runs install.sh in a throwaway HOME with a recording systemctl."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home dir"
        fakes = Path(tmp.name) / "fakes"
        self.home.mkdir()
        fakes.mkdir()
        self.log = Path(tmp.name) / "log"
        self.log.touch()
        (fakes / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> "{self.log}"\n')
        (fakes / "systemctl").chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{fakes}:/usr/bin:/bin"}

    def install(self, *args):
        return subprocess.run([str(ROOT / "install.sh"), *args], env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def add_cli(self):
        cli = self.home / ".local/bin/t3"
        cli.parent.mkdir(parents=True)
        cli.write_text("#!/bin/sh\n")
        cli.chmod(0o755)
        return cli

    def test_stops_without_the_cli(self):
        proc = self.install()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("t3 CLI not found", proc.stderr)
        self.assertFalse((self.home / "t3-muse-bridge").exists())

    def test_install_reinstall_uninstall(self):
        cli = self.add_cli()
        conf = self.home / ".config/systemd/user/t3-muse-bridge.service.d/t3cli.conf"
        for _ in range(2):
            self.log.write_text("")
            proc = self.install()
            self.assertEqual(proc.returncode, 0, proc.stderr)
            calls = self.log.read_text()
            self.assertLess(calls.index("stop t3-muse-bridge.service"),
                            calls.index("restart t3-muse-bridge.service"))
        self.assertIn(f'Environment="T3M_T3CLI={cli}"', conf.read_text())
        self.assertTrue((self.home / "t3-muse-bridge/processing").is_dir())
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertFalse(conf.parent.exists())
        self.assertTrue((self.home / "t3-muse-bridge").exists())

    def test_dry_runs_change_nothing(self):
        self.add_cli()
        self.assertEqual(self.install().returncode, 0)
        before = sorted(self.home.rglob("*"))
        for args in (["--dry-run"], ["--uninstall", "--purge", "--dry-run"]):
            self.log.write_text("")
            proc = self.install(*args)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(sorted(self.home.rglob("*")), before)
            self.assertNotRegex(self.log.read_text(), "stop|restart|disable")


if __name__ == "__main__":
    unittest.main()
