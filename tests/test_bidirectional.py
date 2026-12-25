import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

from collab import claude, cli, codex, export, gates, store
from tests import test_cli
from tests.test_cli import FakeGPT, git, run_cli
from tests.test_quality import python_command


class FakeClaude(FakeGPT):
    def __call__(self, prompt, *, on_event, **kwargs):
        def emit(who, kind, text, meta):
            on_event("claude" if who == "gpt" else who, kind, text, meta)
        return super().__call__(prompt, on_event=emit, **kwargs)


class BidirectionalTest(unittest.TestCase):
    def setUp(self):
        test_cli.CliTest.setUp(self)
        store.update_state(self.sid, initiator="gpt", claude_model="sonnet")

    def tearDown(self):
        test_cli.CliTest.tearDown(self)

    def test_gpt_calls_claude_resumes_and_keeps_review_separate(self):
        peer = FakeClaude(reply='完成\n```findings\n{"findings": [], "recheck": []}\n```')
        (self.proj / "a.py").write_text("x = 2\n")
        with mock.patch.object(claude, "run", peer), mock.patch.object(codex, "run") as other:
            self.assertEqual(run_cli("say", "先讨论")[0], 0)
            store.post_inbox(self.sid, "message", "只读即可")
            self.assertEqual(run_cli("say", "继续")[0], 0)
            self.assertEqual(run_cli("review")[0], 0)
        other.assert_not_called()
        self.assertEqual([c["thread_id"] for c in peer.calls], [None, "T1", None])
        self.assertIn("和 GPT", peer.calls[0]["prompt"])
        self.assertIn("【用户插话】只读即可", peer.calls[1]["prompt"])
        self.assertIn("x = 2", peer.calls[2]["prompt"])
        st = store.load_state(self.sid)
        self.assertEqual((st["claude_thread_id"], st["claude_review_thread_id"]), ("T1", "T3"))
        self.assertIsNone(st["thread_id"])
        self.assertEqual(st["busy"], [])

    def test_event_authorship_export_and_questions(self):
        run_cli("decide", "--mode", "consult", "--reason", "讨论接口")
        run_cli("note", "开始")
        run_cli("ask", "继续吗", "--option", "继续", "--option", "停止", "--no-wait")
        run_cli("end", "完成")
        events, _ = store.read_events(self.sid)
        for kind in ("decision", "note", "question", "summary"):
            self.assertEqual([e["who"] for e in events if e["kind"] == kind], ["gpt"])
        self.assertIn("和 Claude 讨论", export.to_markdown(self.sid))
        with mock.patch.object(claude, "run") as peer:
            self.assertEqual(run_cli("say", "再讨论")[0], 2)
            peer.assert_not_called()

    def test_delegate_creates_claude_branch_and_failure_does_not_commit(self):
        spec = self.proj.parent / "spec.md"
        spec.write_text("写 b.py", encoding="utf-8")
        with mock.patch.object(claude, "run", FakeClaude(write="b.py")):
            self.assertEqual(run_cli("delegate", "--spec", str(spec), "--name", "ok")[0], 0)
        self.assertIn("b.py", gates.value(self.proj, "show", "--name-only", "--format=", "claude/ok"))
        self.assertFalse((self.proj / "b.py").exists())
        base = gates.value(self.proj, "rev-parse", "HEAD")
        with mock.patch.object(claude, "run", FakeClaude(status="quota")):
            self.assertEqual(run_cli("delegate", "--spec", str(spec), "--name", "failed")[0], 2)
        self.assertEqual(gates.value(self.proj, "rev-parse", "claude/failed"), base)
        self.assertIn("交给 Claude", export.to_markdown(self.sid))

    def test_claude_branch_uses_existing_review_verify_and_confirmation_gate(self):
        git(self.proj, "switch", "-qc", "claude/feature")
        (self.proj / "a.py").write_text("x = 2\n")
        git(self.proj, "commit", "-qam", "feature")
        git(self.proj, "switch", "-")
        self.assertEqual(run_cli("merge", "claude/feature")[0], 2)
        reply = '通过\n```findings\n{"findings": [], "recheck": []}\n```'
        with mock.patch.object(claude, "run", FakeClaude(reply=reply)):
            self.assertEqual(run_cli("review", "--branch", "claude/feature")[0], 0)
        self.assertEqual(run_cli("merge", "claude/feature")[0], 2)
        self.assertEqual(run_cli("verify", python_command("print('ok')"), "--branch", "claude/feature")[0], 0)

        def answer(sid, qids, wait_max):
            for qid in qids:
                store.post_inbox(sid, "answer", "确认合并", qid)
            return {qid: "确认合并" for qid in qids}

        with mock.patch.object(cli, "wait_answers", side_effect=answer):
            self.assertEqual(run_cli("merge", "claude/feature")[0], 0)
        self.assertEqual((self.proj / "a.py").read_text(), "x = 2\n")
        findings = [e for e in store.read_events(self.sid)[0] if e["kind"] == "review_findings"]
        self.assertEqual(findings[-1]["who"], "claude")

    def test_explicit_request_and_actor_are_required_where_declared(self):
        before = list(store.sessions_dir().iterdir())
        with redirect_stderr(io.StringIO()):
            self.assertNotEqual(run_cli("start", "--cwd", str(self.proj), "--title", "不能启动")[0], 0)
        self.assertNotEqual(run_cli("start", "--cwd", str(self.proj), "--title", "不能启动", "--user-request", "  ")[0], 0)
        self.assertEqual(before, list(store.sessions_dir().iterdir()))
        with mock.patch.object(claude, "run") as peer:
            self.assertEqual(run_cli("--actor", "claude", "-S", self.sid, "say", "错会话")[0], 2)
            self.assertEqual(run_cli("--actor", "gpt", "say", "缺少会话")[0], 2)
            peer.assert_not_called()
        with mock.patch.dict(os.environ, {"COLLAB_PEER": "1"}):
            self.assertNotEqual(run_cli("start", "--cwd", str(self.proj), "--title", "递归", "--user-request", "伪造")[0], 0)

    def test_legacy_session_defaults_to_claude_and_new_start_records_roles(self):
        store.mutate_state(self.sid, lambda s: s.pop("initiator"))
        with mock.patch.object(codex, "run", FakeGPT()) as peer:
            self.assertEqual(run_cli("say", "兼容")[0], 0)
        self.assertEqual(len(peer.calls), 1)
        self.assertEqual(run_cli("--actor", "gpt", "start", "--initiator", "gpt", "--cwd", str(self.proj),
                                 "--title", "GPT 会话", "--user-request", "请用协作台找 Claude")[0], 0)
        sid = cli.resolve_session(None)
        self.assertEqual(store.read_events(sid)[0][0]["meta"]["roles"], {"leader": "gpt", "peer": "claude"})

    def test_model_changes_and_failure_status(self):
        store.post_inbox(self.sid, "set_claude_model", value="opus")
        peer = FakeClaude(status="quota")
        with mock.patch.object(claude, "run", peer):
            self.assertEqual(run_cli("say", "hi")[0], 2)
        self.assertEqual(peer.calls[0]["model"], "opus")
        self.assertEqual(store.load_state(self.sid)["busy"], [])
        self.assertIn("peer_unavailable", [e["kind"] for e in store.read_events(self.sid)[0]])


class ClaudeAdapterTest(unittest.TestCase):
    def replay(self, rows, rc=0, timeout=10):
        code = "import sys; sys.stdin.read(); print(" + repr("\n".join(json.dumps(r) for r in rows)) + f"); sys.exit({rc})"
        evs = []
        with tempfile.TemporaryDirectory() as cwd:
            result = claude.run("test", cwd=cwd, on_event=lambda *e: evs.append(e), timeout=timeout,
                                cmd=[sys.executable, "-c", code])
        return result, evs

    def test_stream_result_resume_and_no_duplicate_reply(self):
        res, events = self.replay([
            {"type": "system", "subtype": "init", "session_id": "S1"},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "答案"}]}},
            {"type": "result", "subtype": "success", "result": "答案", "usage": {"input_tokens": 3}},
        ])
        self.assertEqual((res.status, res.thread_id, res.reply), ("ok", "S1", "答案"))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][:2], ("claude", "message"))

    def test_partial_reply_and_permission_denial_are_not_success(self):
        for final in (None, {"type": "result", "subtype": "success", "permission_denials": [{"tool_name": "Write"}]}):
            rows = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "部分完成"}]}}]
            res, _ = self.replay(rows + ([final] if final else []))
            self.assertNotEqual(res.status, "ok")
        res, _ = self.replay([{"type": "result", "subtype": "error_during_execution", "is_error": True,
                               "errors": ["usage limit exceeded"]}])
        self.assertEqual(res.status, "quota")

    def test_tool_scope_and_process_timeout(self):
        for mode, expected in (("read-only", "Read,Glob,Grep"), ("workspace-write", "Read,Glob,Grep,Edit,Write")):
            cmd = claude.build_cmd(thread_id="S1", sandbox=mode, model="sonnet")
            self.assertIn(expected, cmd)
            self.assertIn("--restricted", cmd)
            self.assertIn("--safe-mode", cmd)
            self.assertNotIn("--dangerously-skip-permissions", cmd)
            self.assertEqual(cmd[-2:], ["--resume", "S1"])
        with tempfile.TemporaryDirectory() as cwd:
            res = claude.run("test", cwd=cwd, on_event=lambda *e: None, timeout=.3,
                             cmd=[sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(res.status, "timeout")
