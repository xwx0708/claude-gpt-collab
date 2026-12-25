import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from collab import cli, codex, execution, gates, redact, store
from tests.test_cli import FakeGPT, git, run_cli


def python_command(code):
    if os.name == "nt":
        return "& '" + sys.executable.replace("'", "''") + "' -c '" + code.replace("'", "''") + "'"
    return shlex.join([sys.executable, "-c", code])


class QualityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"COLLAB_HOME": str(Path(self.tmp.name) / "sessions"),
                                               "PYTHONDONTWRITEBYTECODE": "1"})
        self.env.start()
        self.proj = Path(self.tmp.name) / "project"
        self.proj.mkdir()
        git(self.proj, "init", "-q")
        (self.proj / "a.py").write_text("x = 1\n")
        git(self.proj, "add", ".")
        git(self.proj, "commit", "-qm", "base")
        self.base_ref = gates.value(self.proj, "branch", "--show-current")
        self.base = gates.value(self.proj, "rev-parse", "HEAD")
        git(self.proj, "switch", "-qc", "gpt/test")
        (self.proj / "a.py").write_text("x = 2\n")
        git(self.proj, "commit", "-qam", "candidate")
        self.target = gates.value(self.proj, "rev-parse", "HEAD")
        git(self.proj, "switch", "-q", self.base_ref)
        self.sid = store.create_session("quality", self.proj, "task")
        cli.current_file().write_text(self.sid)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def events(self, kind):
        return [e for e in store.read_events(self.sid)[0] if e["kind"] == kind]

    def review(self, findings=None, reply=None):
        if reply is None:
            reply = '审查完成\n```findings\n' + json.dumps({"findings": findings or [], "recheck": []}) + '\n```'
        with mock.patch.object(codex, "run", FakeGPT(reply=reply)):
            code, output = run_cli("review", "--branch", "gpt/test")
        self.assertEqual(code, 0, output)

    def verify(self, code="print('verified')"):
        return run_cli("verify", python_command(code), "--branch", "gpt/test")

    def ready(self):
        self.review()
        self.assertEqual(self.verify()[0], 0)

    def answer(self, sid, qids, wait_max):
        self.assertIsNone(wait_max)
        for q in qids:
            store.post_inbox(sid, "answer", "确认合并", q)
        return {q: "确认合并" for q in qids}

    def test_verify_executes_in_project_and_records_exit_and_redacted_output(self):
        code = "import pathlib,sys; print(pathlib.Path.cwd().name); print('api_key=top-secret-value'); sys.exit(7)"
        rc, output = run_cli("verify", python_command(code))
        self.assertEqual(rc, 2)
        m = self.events("verify")[-1]["meta"]
        self.assertEqual(m["exit_code"], 7)
        self.assertEqual(m["result"], "fail")
        self.assertTrue(m["executed"])
        self.assertIn("project", m["output"])
        self.assertNotIn("top-secret-value", json.dumps(self.events("verify")))
        self.assertNotIn("top-secret-value", output)

    def test_verify_timeout_fails_and_captures_output(self):
        rc, _ = run_cli("verify", python_command("import time; print('started', flush=True); time.sleep(20)"), "--timeout", "1")
        self.assertEqual(rc, 2)
        m = self.events("verify")[-1]["meta"]
        self.assertTrue(m["timed_out"])
        self.assertEqual(m["result"], "fail")

    def test_legacy_result_flag_is_rejected(self):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(run_cli("verify", "echo nope", "--result", "pass")[0], 2)
        self.assertFalse(self.events("verify"))

    def test_branch_verification_uses_candidate_and_cleans_temporary_worktree(self):
        self.review()
        before = gates.value(self.proj, "worktree", "list", "--porcelain")
        self.assertEqual(self.verify("from pathlib import Path; assert Path('a.py').read_text() == 'x = 2\\n'")[0], 0)
        self.assertEqual(gates.value(self.proj, "worktree", "list", "--porcelain"), before)
        self.assertEqual((self.proj / "a.py").read_text(), "x = 1\n")

    def test_merge_refuses_missing_review_and_forged_old_event(self):
        store.append_event(self.sid, "claude", "verify", "echo fake", result="pass")
        with mock.patch.object(cli, "ask_and_wait") as ask:
            self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
            ask.assert_not_called()
        self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.base)

    def test_merge_requires_verification_after_latest_valid_review(self):
        self.assertEqual(self.verify()[0], 0)
        self.review()
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
        self.assertEqual(self.verify()[0], 0)
        self.review()  # previous success cannot satisfy a newer review
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)

    def test_unresolved_findings_carry_over_and_block_merge(self):
        self.review([{"title": "problem", "severity": "major"}])
        self.assertEqual(self.verify()[0], 0)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)  # no triage
        run_cli("triage", "R1-1", "--verdict", "fix")
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
        self.review()  # no new findings does not erase unresolved prior findings
        self.assertEqual(self.verify()[0], 0)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
        run_cli("triage", "R1-1", "--verdict", "user", "--note", "need choice")
        store.post_inbox(self.sid, "answer", "不改", "q1")
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)  # answer alone is not a completed disposition
        run_cli("triage", "R1-1", "--verdict", "reject", "--note", "用户决定保持原样")
        with mock.patch.object(cli, "wait_answers", side_effect=self.answer):
            self.assertEqual(run_cli("merge", "gpt/test")[0], 0)
        self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.target)

    def test_invalid_or_failed_review_does_not_reuse_earlier_approval(self):
        self.ready()
        self.review(reply="没有结构化清单")
        self.assertEqual(self.verify()[0], 0)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
        self.review(reply='```findings\n{"findings":[{}]}\n```')
        self.assertEqual(store.load_state(self.sid)["latest_review"]["status"], "invalid")
        with mock.patch.object(codex, "run", FakeGPT(status="quota")):
            self.assertEqual(run_cli("review", "--branch", "gpt/test")[0], 2)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)

    def test_latest_failed_verify_blocks_prior_pass(self):
        self.ready()
        self.assertEqual(self.verify("import sys; sys.exit(5)")[0], 2)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)

    def test_branch_movement_and_divergence_invalidate_evidence(self):
        self.ready()
        with gates.checkout(gates.candidate(self.proj, "gpt/test")) as wt:
            (wt / "b.py").write_text("y = 3\n")
            git(wt, "add", ".")
            git(wt, "commit", "-qm", "new candidate")
            new_target = gates.value(wt, "rev-parse", "HEAD")
        git(self.proj, "update-ref", "refs/heads/gpt/test", new_target, self.target)
        with mock.patch.object(cli, "ask_and_wait") as ask:
            self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
            ask.assert_not_called()
        (self.proj / "c.py").write_text("z = 4\n")
        git(self.proj, "add", ".")
        git(self.proj, "commit", "-qm", "main moved")
        rc, output = run_cli("merge", "gpt/test")
        self.assertEqual(rc, 2)
        self.assertIn("快进", output)

    def test_failed_recheck_blocks_a_fixed_item(self):
        self.review([{"title": "problem"}])
        run_cli("triage", "R1-1", "--verdict", "fixed")
        self.review(reply='```findings\n{"findings":[],"recheck":[{"id":"R1-1","ok":false}]}\n```')
        self.assertEqual(self.verify()[0], 0)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)

    def test_verify_source_changes_do_not_qualify(self):
        self.review()
        self.assertEqual(self.verify("from pathlib import Path; Path('a.py').write_text('x = 3')")[0], 0)
        self.assertFalse(store.load_state(self.sid)["latest_verify"]["stable"])
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)

    def test_other_branch_and_partial_review_do_not_qualify(self):
        self.ready()
        git(self.proj, "branch", "gpt/other", self.target)
        self.assertEqual(run_cli("merge", "gpt/other")[0], 2)
        self.assertNotEqual(run_cli("review", "--branch", "gpt/test", "--paths", "a.py")[0], 0)
        self.assertEqual(run_cli("merge", "gpt/test")[0], 2)

    def test_user_rejection_does_not_merge(self):
        self.ready()
        def reject(sid, qids, wait_max):
            store.post_inbox(sid, "answer", "取消合并", qids[0])
            return {qids[0]: "取消合并"}
        with mock.patch.object(cli, "wait_answers", side_effect=reject):
            self.assertEqual(run_cli("merge", "gpt/test")[0], 3)
        self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.base)

    def test_merge_rechecks_code_and_evidence_after_wait(self):
        self.ready()
        def changed(sid, qids, wait_max):
            store.update_state(sid, latest_verify=None)
            return self.answer(sid, qids, wait_max)
        with mock.patch.object(cli, "wait_answers", side_effect=changed):
            self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
        self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.base)
        self.ready()
        def edited(sid, qids, wait_max):
            (self.proj / "a.py").write_text("x = 9\n")
            return self.answer(sid, qids, wait_max)
        with mock.patch.object(cli, "wait_answers", side_effect=edited):
            self.assertEqual(run_cli("merge", "gpt/test")[0], 2)
        self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.base)

    def test_ff_merge_waits_for_real_panel_answer(self):
        self.ready()
        result = []
        errors = []
        def worker():
            try:
                result.append(run_cli("merge", "gpt/test"))
            except BaseException as e:
                errors.append(e)
        worker_thread = threading.Thread(target=worker, daemon=True)
        worker_thread.start()
        deadline = time.monotonic() + 10
        while not store.load_state(self.sid)["questions"] and time.monotonic() < deadline:
            time.sleep(.05)
        try:
            self.assertTrue(worker_thread.is_alive())
            self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.base)
        finally:
            qs = store.load_state(self.sid)["questions"]
            if qs:
                store.post_inbox(self.sid, "answer", "确认合并", next(iter(qs)))
            worker_thread.join(10)
        self.assertFalse(worker_thread.is_alive())
        self.assertFalse(errors, errors)
        self.assertEqual(result[0][0], 0, result)
        self.assertEqual(gates.value(self.proj, "rev-parse", "HEAD"), self.target)
        self.assertEqual(self.events("merge")[-1]["meta"]["scope"]["target_sha"], self.target)

    def test_ask_wait_ignores_finite_wait_max_until_answer(self):
        def respond():
            store.post_inbox(self.sid, "answer", "批准计划", "q1")
        timer = threading.Timer(.4, respond)
        timer.start()
        try:
            rc, output = run_cli("--wait-max", "0", "ask", "确认计划？", "--wait",
                                 "--option", "批准计划", "--option", "修改计划")
        finally:
            timer.join()
        self.assertEqual(rc, 0, output)
        self.assertIn("批准计划", output)

    def test_failed_delegate_keeps_changes_without_commit(self):
        spec = Path(self.tmp.name) / "spec.md"
        spec.write_text("write partial file")
        def partial(prompt, **kwargs):
            (Path(kwargs["cwd"]) / "partial.txt").write_text("unfinished")
            res = codex.Result()
            res.status = "timeout"
            return res
        with mock.patch.object(codex, "run", side_effect=partial):
            rc, _ = run_cli("delegate", "--spec", str(spec), "--name", "partial")
        self.assertEqual(rc, 2)
        self.assertEqual(gates.value(self.proj, "rev-parse", "gpt/partial"), self.base)
        wt = store.session_path(self.sid) / "wt-partial"
        self.assertTrue((wt / "partial.txt").exists())
        self.assertTrue(self.events("delegate_failed"))
        self.assertFalse(self.events("diff"))

    def test_delegate_exception_records_failure_and_keeps_worktree(self):
        spec = Path(self.tmp.name) / "spec.md"
        spec.write_text("do work")
        with mock.patch.object(codex, "run", side_effect=OSError("could not launch")):
            with self.assertRaises(OSError):
                run_cli("delegate", "--spec", str(spec), "--name", "exception")
        self.assertEqual(gates.value(self.proj, "rev-parse", "gpt/exception"), self.base)
        self.assertTrue((store.session_path(self.sid) / "wt-exception").is_dir())
        self.assertTrue(self.events("delegate_failed"))


class RedactionTest(unittest.TestCase):
    def test_formats_nested_metadata_and_no_secret_in_event_file(self):
        samples = [
            "sk-proj-" + "a" * 32,
            "ghp_" + "b" * 32,
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
            "Authorization: Bearer abcdef1234567890",
            '"api_key": "secret with spaces"',
            "--password secret-password-value",
            "TOKEN=hidden-value",
            "https://user:password-value@example.com",
            "-----BEGIN PRIVATE KEY-----\nsecret-key-data\n-----END PRIVATE KEY-----",
        ]
        safe = redact.text("\n".join(samples))
        for value in ["a" * 32, "b" * 32, "signature", "abcdef1234567890", "secret with spaces",
                      "secret-password-value", "hidden-value", "password-value", "secret-key-data"]:
            self.assertNotIn(value, safe)
        self.assertEqual(redact.text(safe), safe)
        self.assertEqual(redact.text("44 tests passed; exit_code=0; input_tokens=123"),
                         "44 tests passed; exit_code=0; input_tokens=123")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"COLLAB_HOME": d}):
            sid = store.create_session("test", d)
            store.append_event(sid, "gpt", "gpt_command", "echo TOKEN=hidden-value",
                               output=samples[0], nested={"password": "plain-secret"})
            raw = (store.session_path(sid) / "events.jsonl").read_text(encoding="utf-8")
            for value in ["hidden-value", "a" * 32, "plain-secret"]:
                self.assertNotIn(value, raw)

    def test_redaction_happens_before_output_truncation(self):
        text = "x" * 3990 + " api_key=" + "k" * 4000
        event = codex.translate({"type": "item.completed", "item": {"type": "command_execution",
                               "command": "echo", "aggregated_output": text, "exit_code": 0}})[0]
        self.assertNotIn("kkkk", event[3]["output"])

    def test_powershell_command_error_is_not_a_pass(self):
        if os.name != "nt":
            self.skipTest("PowerShell behavior")
        with tempfile.TemporaryDirectory() as d:
            result = execution.run("Get-Item -LiteralPath 'missing-file-that-does-not-exist'", d, 10)
        self.assertEqual(result["result"], "fail")
        self.assertNotEqual(result["exit_code"], 0)

    def test_process_start_failure_is_recorded_as_failure(self):
        with mock.patch.object(execution.subprocess, "Popen", side_effect=OSError("password=do-not-log")):
            result = execution.run("test", ".")
        self.assertEqual(result["result"], "fail")
        self.assertIsNone(result["exit_code"])
        self.assertNotIn("do-not-log", result["output"])


if __name__ == "__main__":
    unittest.main()
