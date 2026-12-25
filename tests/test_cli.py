import io
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collab import cli, codex, store  # noqa: E402


class FakeGPT:
    """Replaces codex.run: records calls, emits a reply, optionally writes a file in cwd."""

    def __init__(self, reply="收到", write=None, status="ok", report_outside=(), during=None):
        self.calls, self.reply, self.write, self.status = [], reply, write, status
        self.report_outside, self.during = report_outside, during

    def __call__(self, prompt, *, cwd, on_event, thread_id=None, sandbox="read-only", model=None, effort=None, **_):
        self.calls.append(dict(prompt=prompt, cwd=Path(cwd), thread_id=thread_id, sandbox=sandbox, model=model))
        res = codex.Result()
        res.thread_id = thread_id or f"T{len(self.calls)}"
        if self.status != "ok":
            res.status, res.error = self.status, "usage limit reached"
            return res
        if self.write:
            target = Path(cwd, self.write)
            target.write_text("y = 2\n", encoding="utf-8")
            on_event("gpt", "file_change", f"add: {target}", {"changes": [{"path": str(target), "kind": "add"}]})
        for path in self.report_outside:
            on_event("gpt", "file_change", f"update: {path}", {"changes": [{"path": str(path), "kind": "update"}]})
        if self.during:
            self.during()
        on_event("gpt", "message", self.reply, {})
        res.messages.append(self.reply)
        return res


def run_cli(*args):
    buf = io.StringIO()
    code = 0
    with redirect_stdout(buf):
        try:
            cli.main(list(args))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return code, buf.getvalue()


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["COLLAB_HOME"] = str(Path(self.tmp.name, "sessions"))
        self.proj = Path(self.tmp.name, "proj")
        self.proj.mkdir()
        (self.proj / "a.py").write_text("x = 1\n", encoding="utf-8")
        git(self.proj, "init", "-q")
        git(self.proj, "add", ".")
        git(self.proj, "commit", "-qm", "init")
        code, out = run_cli("start", "--user-request", "用协作台完成测试任务", "--cwd", str(self.proj), "--title", "演示", "--task", "做个小工具",
                            "--gpt-model", "gpt-6.1-sol", "--claude-model", "claude-opus-5-5")
        self.assertEqual(code, 0, out)
        self.sid = cli.resolve_session(None)

    def tearDown(self):
        os.environ.pop("COLLAB_HOME", None)
        subprocess.run(["git", "-C", str(self.proj), "worktree", "prune"], capture_output=True)
        self.tmp.cleanup()

    def kinds(self):
        return [(e["who"], e["kind"]) for e in store.read_events(self.sid)[0]]

    def test_say_starts_thread_with_brief_then_resumes(self):
        gpt = FakeGPT()
        with mock.patch.object(codex, "run", gpt):
            self.assertEqual(run_cli("say", "方案 A 还是 B？")[0], 0)
            store.post_inbox(self.sid, "message", "别引入新依赖")
            code, out = run_cli("say", "继续")
        self.assertEqual(code, 0)
        self.assertIn("协作约定", gpt.calls[0]["prompt"])
        self.assertIsNone(gpt.calls[0]["thread_id"])
        self.assertEqual(gpt.calls[1]["thread_id"], "T1")
        self.assertNotIn("协作约定", gpt.calls[1]["prompt"])
        self.assertIn("【用户插话】别引入新依赖", gpt.calls[1]["prompt"])
        self.assertIn("【用户插话】别引入新依赖", out)
        self.assertEqual(gpt.calls[0]["model"], "gpt-6.1-sol")
        self.assertIn(("gpt", "message"), self.kinds())
        msg = [e for e in store.read_events(self.sid)[0] if e["who"] == "gpt" and e["kind"] == "message"][0]
        self.assertEqual(msg["meta"]["model"], "gpt-6.1-sol")
        self.assertEqual(store.load_state(self.sid)["busy"], [])

    def test_model_change_from_viewer_applies_to_next_call(self):
        gpt = FakeGPT()
        store.post_inbox(self.sid, "set_gpt_model", value="gpt-6-astra")
        with mock.patch.object(codex, "run", gpt):
            run_cli("say", "hi")
            run_cli("say", "hi", "--model", "gpt-6-luna")
        self.assertEqual([c["model"] for c in gpt.calls], ["gpt-6-astra", "gpt-6-luna"])

    def test_pause_blocks_until_wait_max(self):
        store.post_inbox(self.sid, "pause")
        with mock.patch.object(codex, "run", FakeGPT()) as gpt:
            code, out = run_cli("--wait-max", "1", "say", "hi")
        self.assertEqual(code, 3)
        self.assertIn("暂停", out)

    def test_gpt_failure_is_logged_with_hint(self):
        with mock.patch.object(codex, "run", FakeGPT(status="quota")):
            code, out = run_cli("say", "hi")
        self.assertEqual(code, 2)
        self.assertIn(("system", "gpt_unavailable"), self.kinds())
        self.assertIn("额度", out)

    def test_delegate_works_in_worktree_and_commits_branch(self):
        spec = Path(self.tmp.name, "spec.md")
        spec.write_text("新建 b.py", encoding="utf-8")
        gpt = FakeGPT(reply="已完成", write="b.py")
        with mock.patch.object(codex, "run", gpt):
            code, out = run_cli("delegate", "--spec", str(spec), "--name", "b")
        self.assertEqual(code, 0, out)
        call = gpt.calls[0]
        self.assertEqual(call["sandbox"], "workspace-write")
        self.assertIsNone(call["thread_id"])
        self.assertNotEqual(call["cwd"], self.proj)
        self.assertFalse((self.proj / "b.py").exists())
        files = subprocess.run(["git", "-C", str(self.proj), "show", "--name-only", "--format=", "gpt/b"],
                               capture_output=True, text=True).stdout.split()
        self.assertEqual(files, ["b.py"])
        self.assertIn(("system", "diff"), self.kinds())
        self.assertIn("b.py", out)

    def test_delegate_ignores_claude_editing_main_checkout_meanwhile(self):
        spec = Path(self.tmp.name, "spec.md")
        spec.write_text("新建 b.py", encoding="utf-8")
        edit_main = lambda: (self.proj / "a.py").write_text("x = 99\n", encoding="utf-8")
        with mock.patch.object(codex, "run", FakeGPT(write="b.py", during=edit_main)):
            _, out = run_cli("delegate", "--spec", str(spec), "--name", "b")
        self.assertNotIn(("system", "warning"), self.kinds())
        self.assertNotIn("工作区之外", out)

    def test_delegate_warns_when_gpt_reports_writing_outside_worktree(self):
        spec = Path(self.tmp.name, "spec.md")
        spec.write_text("x", encoding="utf-8")
        with mock.patch.object(codex, "run", FakeGPT(report_outside=[self.proj / "a.py"])):
            _, out = run_cli("delegate", "--spec", str(spec), "--name", "c")
        self.assertIn(("system", "warning"), self.kinds())
        self.assertIn("a.py", out)

    def test_review_uses_astra_on_its_own_thread(self):
        (self.proj / "a.py").write_text("x = 2\n", encoding="utf-8")
        gpt = FakeGPT(reply="没有问题")
        with mock.patch.object(codex, "run", gpt):
            run_cli("say", "先讨论方案")                      # talk thread T1 on sol
            code, out = run_cli("review", "--paths", "a.py")  # new review thread T2 on astra
            run_cli("review", "--paths", "a.py")              # round 2 resumes T2
            run_cli("say", "继续讨论")                         # talk still resumes T1
        self.assertEqual(code, 0, out)
        packet = store.session_path(self.sid) / "review-1.md"
        self.assertIn("x = 2", packet.read_text(encoding="utf-8"))
        talk, review1, review2, talk2 = gpt.calls
        self.assertIn(str(packet), review1["prompt"])
        self.assertEqual([c["model"] for c in gpt.calls], ["gpt-6.1-sol", "gpt-6-astra", "gpt-6-astra", "gpt-6.1-sol"])
        self.assertEqual([c["thread_id"] for c in gpt.calls], [None, None, "T2", "T1"])
        self.assertIn("先讨论方案", review1["prompt"])  # the review thread is briefed on the discussion
        st = store.load_state(self.sid)
        self.assertEqual((st["thread_id"], st["review_thread_id"]), ("T1", "T2"))
        self.assertIn(("claude", "review_request"), self.kinds())

    def test_start_defaults_to_sol_and_astra_without_opening_panel(self):
        with mock.patch.object(cli, "open_panel") as panel:
            run_cli("start", "--user-request", "用协作台完成测试任务", "--cwd", str(self.proj), "--title", "默认")
        panel.assert_not_called()
        st = store.load_state(cli.resolve_session(None))
        self.assertEqual((st["gpt_model"], st["gpt_review_model"]), ("gpt-6.1-sol", "gpt-6-astra"))

    def test_review_model_can_be_changed_from_panel(self):
        (self.proj / "a.py").write_text("x = 3\n", encoding="utf-8")
        store.post_inbox(self.sid, "set_gpt_review_model", value="gpt-6-sol")
        gpt = FakeGPT()
        with mock.patch.object(codex, "run", gpt):
            run_cli("review", "--paths", "a.py")
        self.assertEqual(gpt.calls[0]["model"], "gpt-6-sol")

    def test_ask_waits_for_the_panel_answer(self):
        threading.Timer(0.5, lambda: store.post_inbox(self.sid, "answer", "方案 B", "q1")).start()
        code, out = run_cli("ask", "用哪个方案？", "--option", "方案 A", "--option", "方案 B")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("【用户选择】用哪个方案？ → 方案 B"), 1)
        q = [e for e in store.read_events(self.sid)[0] if e["kind"] == "question"][0]
        self.assertEqual(q["meta"]["options"], ["方案 A", "方案 B"])

    def test_ask_times_out_like_pause_and_inbox_picks_the_answer_up_later(self):
        code, out = run_cli("--wait-max", "1", "ask", "改不改？", "--option", "改", "--option", "不改")
        self.assertEqual(code, 3)
        self.assertIn("inbox --wait", out)
        _, out = run_cli("inbox")
        self.assertIn("还有 1 个问题", out)
        store.post_inbox(self.sid, "answer", "其实先别改", "q1")   # free text from the "其他" box
        code, out = run_cli("inbox", "--wait")
        self.assertEqual(code, 0)
        self.assertIn("【用户选择】改不改？ → 其实先别改", out)
        self.assertEqual(run_cli("ask", "只有一个", "--option", "x")[0], 1)

    def review_reply(self, findings, recheck=None, prose="整体可以，有两处要看。"):
        import json
        block = json.dumps({"findings": findings, "recheck": recheck or []}, ensure_ascii=False)
        return f"{prose}\n\n```findings\n{block}\n```"

    def test_review_builds_a_checklist_that_triage_and_round_two_update(self):
        (self.proj / "a.py").write_text("x = 2\n", encoding="utf-8")
        reply = self.review_reply([
            {"severity": "major", "file": "a.py", "line": 1, "title": "没处理空输入", "scenario": "传空串崩溃", "fix": "先判空"},
            {"severity": "whatever", "file": "a.py", "line": "7", "title": "命名含糊"},
            {"severity": "minor"},                                      # no title: dropped
        ])
        with mock.patch.object(codex, "run", FakeGPT(reply=reply)) as gpt:
            code, out = run_cli("review", "--paths", "a.py")
        self.assertEqual(code, 0, out)
        self.assertIn("findings", gpt.calls[0]["prompt"])
        evs = store.read_events(self.sid)[0]
        msg = [e for e in evs if e["who"] == "gpt" and e["kind"] == "message"][0]
        self.assertEqual(msg["text"], "整体可以，有两处要看。")          # the JSON block never reaches the panel
        found = [e for e in evs if e["kind"] == "review_findings"][0]["meta"]
        self.assertEqual([(f["id"], f["severity"], f["line"]) for f in found["items"]],
                         [("R1-1", "major", 1), ("R1-2", "minor", None)])
        self.assertIn("R1-1 [major] 没处理空输入", out)

        self.assertEqual(run_cli("triage", "R1-1", "--verdict", "fix")[0], 0)
        self.assertNotEqual(run_cli("triage", "R1-2", "--verdict", "reject")[0], 0)   # reject needs a reason
        self.assertNotEqual(run_cli("triage", "R9-9", "--verdict", "fix")[0], 0)
        _, out = run_cli("triage", "R1-2", "--verdict", "user", "--note", "风格问题，看用户偏好")
        self.assertIn("q1", out)
        store.post_inbox(self.sid, "answer", "不改", "q1")
        run_cli("triage", "R1-1", "--verdict", "fixed")
        fs = store.load_state(self.sid)["findings"]
        self.assertEqual((fs["R1-1"]["status"], fs["R1-2"]["status"], fs["R1-2"]["answer"]), ("fixed", "user", "不改"))
        q = [e for e in store.read_events(self.sid)[0] if e["kind"] == "question"][0]
        self.assertEqual(q["meta"]["finding"], "R1-2")

        (self.proj / "a.py").write_text("x = 3\n", encoding="utf-8")
        reply2 = self.review_reply([], [{"id": "R1-1", "ok": True, "note": "修对了"}, {"id": "R1-2", "ok": "yes"}], "修复没问题。")
        with mock.patch.object(codex, "run", FakeGPT(reply=reply2)) as gpt:
            run_cli("review", "--paths", "a.py")
        prompt = gpt.calls[0]["prompt"]
        self.assertIn("R1-1（major）没处理空输入：已修", prompt)
        self.assertIn("用户选了：不改", prompt)
        fs = store.load_state(self.sid)["findings"]
        self.assertEqual((fs["R1-1"]["recheck"], fs["R1-2"]["recheck"]), (True, False))  # only a real true counts

    def test_review_without_a_checklist_block_keeps_the_reply(self):
        (self.proj / "a.py").write_text("x = 4\n", encoding="utf-8")
        with mock.patch.object(codex, "run", FakeGPT(reply="没发现问题。\n```json\n{broken\n```")):
            code, out = run_cli("review", "--paths", "a.py")
        self.assertEqual(code, 0)
        self.assertIn("没有按格式", out)
        self.assertNotIn("review_findings", [e["kind"] for e in store.read_events(self.sid)[0]])

    def test_malformed_recheck_does_not_lose_the_findings(self):
        items, recheck = cli.normalize_findings({"findings": [{"title": "真问题"}], "recheck": True}, 2)
        self.assertEqual(([f["id"] for f in items], recheck), (["R2-1"], []))

    def test_recheck_includes_an_answer_given_while_paused(self):
        (self.proj / "a.py").write_text("x = 5\n", encoding="utf-8")
        with mock.patch.object(codex, "run", FakeGPT(reply=self.review_reply([{"severity": "minor", "title": "命名"}]))):
            run_cli("review", "--paths", "a.py")
        run_cli("triage", "R1-1", "--verdict", "user", "--note", "看偏好")
        store.post_inbox(self.sid, "pause")

        def answer_then_resume():
            store.post_inbox(self.sid, "answer", "保持原样", "q1")
            store.post_inbox(self.sid, "resume")
        threading.Timer(0.5, answer_then_resume).start()
        with mock.patch.object(codex, "run", FakeGPT(reply=self.review_reply([]))) as gpt:
            run_cli("review", "--paths", "a.py")                      # blocks on the pause, then builds the recheck
        self.assertIn("用户选了：保持原样", gpt.calls[0]["prompt"])

    def test_parse_findings_accepts_a_bare_list_and_ignores_other_code(self):
        prose, data = cli.parse_findings("看这里\n```python\nprint(1)\n```\n```findings\n[{\"title\": \"t\"}]\n```")
        self.assertEqual(data, {"findings": [{"title": "t"}]})
        self.assertIn("print(1)", prose)
        self.assertEqual(cli.parse_findings("```json\n{\"a\": 1}\n```")[1], None)

    def test_decide_note_verify_claude_model_end(self):
        run_cli("decide", "--mode", "solo", "--reason", "改动很小")
        run_cli("note", "开始写")
        run_cli("verify", 'echo verified')
        store.post_inbox(self.sid, "set_claude_model", value="claude-fable-5-1")
        _, out = run_cli("inbox")
        self.assertIn("claude-fable-5-1", out)
        run_cli("claude-model", "claude-fable-5-1")
        run_cli("end", "完成")
        st = store.load_state(self.sid)
        self.assertEqual((st["claude_model"], st["claude_model_request"], st["ended"]), ("claude-fable-5-1", None, True))
        ks = [k for _, k in self.kinds()]
        for k in ("decision", "note", "verify", "summary"):
            self.assertIn(k, ks)


if __name__ == "__main__":
    unittest.main()
