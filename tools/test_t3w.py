#!/usr/bin/env python3
"""Unit tests for t3w.py against a fake t3 CLI."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import t3a  # noqa: E402
import t3w  # noqa: E402

T3W = Path(__file__).with_name("t3w.py")

FAKE_CLI = """#!/usr/bin/env python3
import json, sys
print(json.dumps({"argv": sys.argv[1:], "threadId": "tid-123"}))
"""


class T3wTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="t3w-test-")
        cls.fake = Path(cls.tmp) / "fake-t3"
        cls.fake.write_text(FAKE_CLI)
        cls.fake.chmod(cls.fake.stat().st_mode | stat.S_IEXEC)

    def run_t3w(self, *args, cli=None):
        env = dict(os.environ, T3M_T3CLI=str(cli or self.fake))
        proc = subprocess.run(
            [sys.executable, str(T3W), *args],
            env=env, capture_output=True, text=True, timeout=30)
        return proc

    def test_start(self):
        proc = self.run_t3w("start", "/path/to/project", "Fix the tests")
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(out["argv"],
                         ["thread", "start", "/path/to/project",
                          "Fix the tests", "--json"])
        self.assertEqual(out["threadId"], "tid-123")

    def test_send_with_wait(self):
        proc = self.run_t3w("send", "tid-123", "Now fix it", "--wait")
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(out["argv"],
                         ["thread", "send", "tid-123", "Now fix it",
                          "--wait", "--json"])

    def test_start_with_worktree(self):
        proc = self.run_t3w("start", "/path/to/project", "Fix the tests",
                            "--worktree", "main",
                            "--branch", "docs/rich-diagram")
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(out["argv"],
                         ["thread", "start", "/path/to/project",
                          "Fix the tests", "--worktree", "main",
                          "--branch", "docs/rich-diagram", "--json"])

    def test_start_with_model(self):
        chosen = ["--provider", "claudeAgent", "--model", "claude-opus-5-6"]
        proc = self.run_t3w("start", "/path/to/project", "Fix", *chosen)
        self.assertEqual(json.loads(proc.stdout)["argv"],
                         ["thread", "start", "/path/to/project", "Fix",
                          *chosen, "--json"])
        for half in (chosen[:2], chosen[2:]):
            proc = self.run_t3w("start", "/path/to/project", "Fix", *half)
            self.assertEqual(proc.returncode, 2)

    def test_start_flag_without_value(self):
        proc = self.run_t3w("start", "/path/to/project", "Fix",
                            "--worktree")
        self.assertEqual(proc.returncode, 2)

    def test_show_and_list(self):
        proc = self.run_t3w("show", "tid-123")
        self.assertEqual(json.loads(proc.stdout)["argv"],
                         ["thread", "show", "tid-123", "--json"])
        proc = self.run_t3w("list", "/path/to/project")
        self.assertEqual(json.loads(proc.stdout)["argv"],
                         ["thread", "list",
                          "--project", "/path/to/project", "--json"])

    def test_add_project(self):
        proc = self.run_t3w("add-project", "/path/to/project",
                            "--title", "Demo")
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(out["argv"],
                         ["project", "add", "/path/to/project",
                          "--title", "Demo"])

    def test_missing_cli(self):
        proc = self.run_t3w("list", cli=Path(self.tmp) / "nope")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("not found", json.loads(proc.stdout)["error"])

    def test_cli_is_found_without_the_override(self):
        for place in (".t3/bin", ".local/bin", "elsewhere"):
            with self.subTest(place), tempfile.TemporaryDirectory() as home:
                cli = Path(home) / place / "t3"
                cli.parent.mkdir(parents=True)
                cli.write_text(FAKE_CLI)
                cli.chmod(0o755)
                env = dict(os.environ, HOME=home,
                           PATH=f"{home}/elsewhere:/usr/bin:/bin")
                env.pop("T3M_T3CLI", None)
                proc = subprocess.run(
                    [sys.executable, str(T3W), "list"], env=env,
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_usage(self):
        proc = self.run_t3w("bogus")
        self.assertEqual(proc.returncode, 2)


SEND_CLI = """#!/usr/bin/env python3
import json, sys
open({log!r}, "a").write(json.dumps(sys.argv[1:]) + "\\n")
print({out!r})
sys.exit({code})
"""
MODEL = {"instanceId": "claudeAgent", "model": "claude-opus-5-6"}


class SupervisedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="t3w-sup-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp / "project"
        (self.root / "sub").mkdir(parents=True)
        self.log = self.tmp / "cli.log"
        self.fake_cli()
        self.projects = [
            {"id": "outer", "workspaceRoot": str(self.tmp),
             "defaultModelSelection": None},
            {"id": "inner", "workspaceRoot": str(self.root),
             "defaultModelSelection": MODEL}]
        self.mode = "approval-required"
        self.worktree = None
        self.launch_error = None
        self.launches = []

    def fake_cli(self, out='{"threadId": "x", "runId": "r1"}', code=0):
        self.cli = self.tmp / "t3"
        self.cli.write_text(SEND_CLI.format(log=str(self.log), out=out,
                                            code=code))
        self.cli.chmod(0o755)

    def start(self, *args):
        test = self

        class FakeRpc:
            def __init__(self, ws):
                pass

            def shell_snapshot(self):
                return {"projects": test.projects}

            def call(self, tag, payload):
                test.assertEqual(tag, "orchestration.launchThread")
                test.launches.append(payload)
                if test.launch_error:
                    raise test.launch_error
                return {"projection": {"thread": {
                    "runtimeMode": test.mode,
                    "worktreePath": test.worktree}}}

        out = StringIO()
        with mock.patch.dict(os.environ, T3M_T3CLI=str(self.cli)), \
                mock.patch.object(t3a, "read_token", return_value="tok"), \
                mock.patch.object(t3a, "server_address",
                                  return_value=("127.0.0.1", 1)), \
                mock.patch.object(t3a.WebSocket, "connect"), \
                mock.patch.object(t3a, "Rpc", FakeRpc), \
                redirect_stdout(out), redirect_stderr(StringIO()):
            code = t3w.main(["t3w.py", "start", *args])
        return code, json.loads(out.getvalue())

    def sent(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_creates_an_empty_supervised_thread_then_sends(self):
        code, out = self.start(str(self.root / "sub"), "Fix it\nplease",
                               "--supervised")
        self.assertEqual(code, 0)
        launch = self.launches[0]
        self.assertEqual(launch["runtimeMode"], "approval-required")
        self.assertNotIn("initialMessage", launch)
        self.assertEqual(launch["projectId"], "inner")
        self.assertEqual(launch["title"], "Fix it")
        self.assertEqual(launch["modelSelection"], MODEL)
        self.assertEqual(self.sent(), [["thread", "send", launch["threadId"],
                                        "Fix it\nplease", "--json"]])
        self.assertEqual(out, {"threadId": launch["threadId"], "runId": "r1",
                               "projectId": "inner", "warnings": [],
                               "runtimeMode": "approval-required"})

    def test_model_wait_and_flag_order(self):
        self.fake_cli('{"runId": "r1", "status": "waiting"}', 2)
        code, out = self.start("outer", "Fix", "--wait", "--supervised",
                               "--provider", "codex", "--model", "gpt")
        self.assertEqual((code, out["status"]), (2, "waiting"))
        self.assertEqual(self.launches[0]["projectId"], "outer")
        self.assertEqual(self.launches[0]["modelSelection"],
                         {"instanceId": "codex", "model": "gpt"})
        self.assertEqual(self.sent()[0][-2:], ["--wait", "--json"])

    def test_nothing_is_sent_unless_the_mode_is_confirmed(self):
        self.mode = "full-access"
        code, out = self.start("inner", "Fix", "--supervised")
        self.assertEqual((code, out["runtimeMode"]), (7, "full-access"))
        self.assertIn("not sent", out["error"])
        self.launch_error = t3a.T3aError("SERVER_REJECTED", "nope")
        code, out = self.start("inner", "Fix", "--supervised")
        self.assertEqual(code, 7)
        self.assertIn("nope", out["error"])
        self.launch_error = TimeoutError()
        code, out = self.start("inner", "Fix", "--supervised")
        self.assertEqual(out["threadId"], self.launches[-1]["threadId"])
        self.assertEqual(self.sent(), [])

    def test_refused_before_a_thread_exists(self):
        for args in (["inner", "Fix", "--worktree", "main"],
                     ["inner", "Fix", "--branch", "x"],
                     ["inner", "  "],
                     ["outer", "Fix"],            # no default model
                     ["/elsewhere", "Fix"]):
            with self.subTest(args):
                code, out = self.start(*args, "--supervised")
                self.assertEqual(code, 2)
                self.assertIn("error", out)
        self.projects.append(dict(self.projects[1], id="twin"))
        code, out = self.start(str(self.root), "Fix", "--supervised")
        self.assertEqual(code, 2)
        self.assertIn("twin", out["error"])
        self.assertEqual((self.launches, self.sent()), ([], []))

    def test_unconfirmed_send_reports_the_thread(self):
        self.fake_cli("", 1)
        code, out = self.start("inner", "Fix", "--supervised")
        self.assertEqual(code, 1)
        self.assertEqual(out["threadId"], self.launches[0]["threadId"])
        self.assertIn("did not confirm", out["error"])

    def test_warns_about_allow_rules_without_blocking_or_quoting_them(self):
        settings = self.root / ".claude"
        settings.mkdir()
        (settings / "settings.local.json").write_text(json.dumps(
            {"permissions": {"allow": ["Bash(curl -H secret *)", "Read"]}}))
        (settings / "settings.json").write_text("{broken")
        code, out = self.start("inner", "Fix", "--supervised")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.sent()), 1)
        broken, local = out["warnings"]
        self.assertIn("could not be read", broken)
        self.assertIn("settings.local.json has 2 allow rule(s)", local)
        self.assertNotIn("secret", json.dumps(out))
        (settings / "settings.json").write_text('{"permissions": {}}')
        (settings / "settings.local.json").write_text(
            '{"permissions": {"allow": []}}')
        self.assertEqual(
            self.start("inner", "Fix", "--supervised")[1]["warnings"], [])

    def test_warnings_follow_the_folder_the_thread_got(self):
        self.worktree = str(self.tmp / "elsewhere")
        (self.root / ".claude").mkdir()
        (self.root / ".claude/settings.json").write_text(
            '{"permissions": {"allow": ["Read"]}}')
        self.assertEqual(
            self.start("inner", "Fix", "--supervised")[1]["warnings"], [])

    def test_without_the_flag_only_the_cli_runs(self):
        self.start("inner", "Fix")
        self.assertEqual(self.launches, [])
        self.assertEqual(self.sent(),
                         [["thread", "start", "inner", "Fix", "--json"]])


if __name__ == "__main__":
    unittest.main()
