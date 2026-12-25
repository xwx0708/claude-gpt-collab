import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collab import store  # noqa: E402

WRITER = """
import os, sys
sys.path.insert(0, sys.argv[1])
from collab import store
for i in range(int(sys.argv[3])):
    store.append_event(sys.argv[2], "claude", "message", f"p{os.getpid()}-{i}-" + "x" * 3000)
"""


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["COLLAB_HOME"] = self.tmp.name
        self.sid = store.create_session("测试 会话", cwd=self.tmp.name, task="t", gpt_model="gpt-6.1-sol")

    def tearDown(self):
        os.environ.pop("COLLAB_HOME", None)
        self.tmp.cleanup()

    def test_concurrent_appends_from_processes_stay_whole(self):
        procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(ROOT), self.sid, "40"]) for _ in range(4)]
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0)
        events, _ = store.read_events(self.sid)
        self.assertEqual(len(events), 160)
        self.assertEqual(len({e["id"] for e in events}), 160)

    def test_read_events_resumes_from_offset_and_skips_partial_line(self):
        store.append_event(self.sid, "claude", "message", "一")
        evs, off = store.read_events(self.sid)
        self.assertEqual([e["text"] for e in evs], ["一"])
        path = store.session_path(self.sid) / "events.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"half": ')
        evs2, off2 = store.read_events(self.sid, off)
        self.assertEqual((evs2, off2), ([], off))
        with open(path, "a", encoding="utf-8") as f:
            f.write('1}\n')
        evs3, _ = store.read_events(self.sid, off)
        self.assertEqual(evs3, [{"half": 1}])

    def test_inbox_is_read_once_and_applies_controls(self):
        store.post_inbox(self.sid, "message", "先别动接口")
        store.post_inbox(self.sid, "pause")
        store.post_inbox(self.sid, "set_gpt_model", value="gpt-6-astra")
        store.post_inbox(self.sid, "set_claude_model", value="claude-fable-5-1")
        st = store.load_state(self.sid)
        self.assertTrue(st["paused"])
        self.assertEqual(st["gpt_model"], "gpt-6-astra")
        self.assertEqual(st["claude_model_request"], "claude-fable-5-1")
        items = store.take_inbox(self.sid)
        self.assertEqual([i["kind"] for i in items], ["message", "pause", "set_gpt_model", "set_claude_model"])
        self.assertEqual(store.take_inbox(self.sid), [])
        store.post_inbox(self.sid, "resume")
        self.assertFalse(store.load_state(self.sid)["paused"])
        kinds = [e["kind"] for e in store.read_events(self.sid)[0]]
        self.assertEqual(kinds.count("control"), 2)

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            store.session_path("../etc")
        with self.assertRaises(ValueError):
            store.append_event(self.sid, "nobody", "message")
        with self.assertRaises(ValueError):
            store.post_inbox(self.sid, "rm -rf")

    def test_questions_are_answered_once_from_the_panel(self):
        qid = store.add_question(self.sid, "用哪个方案？", ["A", "B"])
        self.assertEqual(qid, "q1")
        with self.assertRaises(ValueError):
            store.post_inbox(self.sid, "answer", "A", "q9")      # unknown question
        with self.assertRaises(ValueError):
            store.post_inbox(self.sid, "answer", "  ", qid)      # empty answer
        self.assertEqual(store.take_inbox(self.sid), [])         # rejected answers never reach the inbox
        store.post_inbox(self.sid, "answer", "B", qid)
        with self.assertRaises(ValueError):
            store.post_inbox(self.sid, "answer", "A", qid)       # already answered
        self.assertEqual(store.load_state(self.sid)["questions"][qid]["answer"], "B")
        kinds = [(e["kind"], e["meta"].get("qid")) for e in store.read_events(self.sid)[0]]
        self.assertEqual(kinds, [("question", "q1"), ("answer", "q1")])
        self.assertEqual([(i["kind"], i["value"]) for i in store.take_inbox(self.sid)], [("answer", "q1")])

    def test_rename_and_archive(self):
        store.update_meta(self.sid, title="  新的   标题 ")
        store.update_meta(self.sid, archived=True)
        row = [s for s in store.list_sessions() if s["id"] == self.sid][0]
        self.assertEqual((row["title"], row["archived"]), ("新的 标题", True))
        for bad in (dict(title="   "), dict(archived="yes"), dict()):
            with self.assertRaises(ValueError):
                store.update_meta(self.sid, **bad)

    def test_export_markdown_keeps_the_record(self):
        from collab import export
        store.append_event(self.sid, "claude", "message", "看这段\n```py\nx = 1\n```", model="claude-opus-5-5")
        store.append_event(self.sid, "gpt", "gpt_command", "ls", exit_code=0)
        store.append_event(self.sid, "gpt", "review_findings", "第 1 轮", round=1, recheck=[],
                           items=[{"id": "R1-1", "severity": "major", "file": "a.py", "line": 3, "title": "空输入崩溃"}])
        store.append_event(self.sid, "claude", "triage", "加判空", finding="R1-1", verdict="fix")
        qid = store.add_question(self.sid, "改不改？", ["改", "不改"])
        store.post_inbox(self.sid, "answer", "改", qid)
        store.append_event(self.sid, "claude", "summary", "做完了")
        md = export.to_markdown(self.sid)
        for part in ("# 测试 会话", "x = 1", "GPT 共运行 1 条命令", "R1-1 [major] 空输入崩溃（a.py:3）— 要修：加判空",
                     "**请用户决定**：改不改？", "**你的选择**：改", "## 总结"):
            self.assertIn(part, md)

    def test_list_sessions(self):
        rows = store.list_sessions()
        self.assertEqual(rows[0]["id"], self.sid)
        self.assertEqual(rows[0]["gpt_model"], "gpt-6.1-sol")


class SessionKindAndTagsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["COLLAB_HOME"] = self.tmp.name

    def tearDown(self):
        os.environ.pop("COLLAB_HOME", None)
        self.tmp.cleanup()

    def test_new_sessions_are_code_without_tags_by_default(self):
        sid = store.create_session("默认", cwd=self.tmp.name)
        st = store.load_state(sid)
        self.assertEqual((st["kind"], st["tags"]), ("code", []))
        tagged = store.create_session("带标签", cwd=self.tmp.name, tags=["重构", " 重构 ", "", "协作台"])
        self.assertEqual(store.load_state(tagged)["tags"], ["重构", "协作台"])
        with self.assertRaises(ValueError):
            store.create_session("坏", cwd=self.tmp.name, kind="poetry")

    def test_old_sessions_without_the_fields_still_list_as_code(self):
        sid = store.create_session("旧", cwd=self.tmp.name)
        p = store.session_path(sid) / "state.json"
        st = json.loads(p.read_text(encoding="utf-8"))
        del st["kind"], st["tags"]
        p.write_text(json.dumps(st), encoding="utf-8")
        [item] = store.list_sessions()
        self.assertEqual((item["kind"], item["tags"]), ("code", []))
        self.assertEqual(len(store.list_sessions(kind="code")), 1)
        self.assertEqual(store.list_sessions(tag="任何"), [])

    def test_list_sessions_filters_by_kind_and_tag(self):
        a = store.create_session("a", cwd=self.tmp.name, tags=["重构"])
        b = store.create_session("b", cwd=self.tmp.name)
        ids = lambda items: {i["id"] for i in items}
        self.assertEqual(ids(store.list_sessions()), {a, b})
        self.assertEqual(ids(store.list_sessions(tag="重构")), {a})
        self.assertEqual(ids(store.list_sessions(kind="code", tag="重构")), {a})
        self.assertEqual(store.list_sessions(kind="evaluation"), [])


if __name__ == "__main__":
    unittest.main()
