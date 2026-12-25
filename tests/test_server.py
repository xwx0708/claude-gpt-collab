import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collab import server, store  # noqa: E402


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["COLLAB_HOME"] = cls.tmp.name
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        os.environ.pop("COLLAB_HOME", None)
        cls.tmp.cleanup()

    def setUp(self):
        self.sid = store.create_session("服务测试", cwd=self.tmp.name)
        store.append_event(self.sid, "claude", "message", "你好 GPT")
        store.append_event(self.sid, "gpt", "message", "你好 Claude")

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        if data:
            h["Content-Type"] = "application/json"
        c.request(method, quote(path, safe="/?=&"), body=data, headers=h)
        r = c.getresponse()
        return r.status, r.read().decode("utf-8", "replace")  # assets are binary

    def test_index_and_lists(self):
        status, html = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Claude-GPT 协作台", html)
        status, body = self.req("GET", "/api/sessions")
        self.assertIn(self.sid, [s["id"] for s in json.loads(body)])
        status, body = self.req("GET", "/api/models")
        m = json.loads(body)
        self.assertIn("claude-fable-5-1", m["claude"])
        self.assertTrue(m["gpt"])

    def test_sse_replays_events_and_state(self):
        status, body = self.req("GET", f"/api/sessions/{self.sid}/events?once")
        self.assertEqual(status, 200)
        evs = [json.loads(b.split("data: ", 1)[1]) for b in body.split("\n\n") if "event: ev" in b]
        self.assertEqual([e["text"] for e in evs], ["你好 GPT", "你好 Claude"])
        self.assertIn("event: state", body)
        last_id = [l for l in body.splitlines() if l.startswith("id: ")][-1][4:]
        # reconnect with Last-Event-ID: nothing replayed twice
        status, body2 = self.req("GET", f"/api/sessions/{self.sid}/events?once", headers={"Last-Event-ID": last_id})
        self.assertNotIn("event: ev", body2)

    def test_post_inbox(self):
        status, _ = self.req("POST", f"/api/sessions/{self.sid}/inbox", {"kind": "message", "text": "插一句"})
        self.assertEqual(status, 200)
        status, _ = self.req("POST", f"/api/sessions/{self.sid}/inbox", {"kind": "set_gpt_model", "value": "gpt-6-astra"})
        self.assertEqual(store.load_state(self.sid)["gpt_model"], "gpt-6-astra")
        self.assertEqual([i["text"] for i in store.take_inbox(self.sid)][0], "插一句")
        status, _ = self.req("POST", f"/api/sessions/{self.sid}/inbox", {"kind": "evil"})
        self.assertEqual(status, 400)
        status, _ = self.req("POST", "/api/sessions/nope/inbox", {"kind": "pause"})
        self.assertEqual(status, 404)

    def test_post_answer(self):
        qid = store.add_question(self.sid, "选一个", ["甲", "乙"])
        path = f"/api/sessions/{self.sid}/inbox"
        self.assertEqual(self.req("POST", path, {"kind": "answer", "text": "乙", "value": "q99"})[0], 400)
        self.assertEqual(self.req("POST", path, {"kind": "answer", "text": "乙", "value": qid})[0], 200)
        self.assertEqual(self.req("POST", path, {"kind": "answer", "text": "甲", "value": qid})[0], 400)
        self.assertEqual(store.load_state(self.sid)["questions"][qid]["answer"], "乙")

    def test_meta_and_export(self):
        path = f"/api/sessions/{self.sid}/meta"
        status, body = self.req("POST", path, {"title": "改过的名字"})
        self.assertEqual((status, json.loads(body)["title"]), (200, "改过的名字"))
        self.assertEqual(self.req("POST", path, {"archived": "maybe"})[0], 400)
        self.assertEqual(self.req("POST", path, {"archived": True}, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertFalse(store.load_state(self.sid).get("archived"))
        status, md = self.req("GET", f"/api/sessions/{self.sid}/export.md")
        self.assertEqual(status, 200)
        self.assertIn("# 改过的名字", md)
        self.assertIn("你好 Claude", md)

    def test_rejects_foreign_host_and_origin(self):
        status, _ = self.req("GET", "/api/sessions", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.req("POST", f"/api/sessions/{self.sid}/inbox", {"kind": "pause"},
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertFalse(store.load_state(self.sid)["paused"])

    def test_assets_only_serves_the_icon_files(self):
        status, _ = self.req("GET", "/assets/../collab/store.py")
        self.assertEqual(status, 404)
        status, _ = self.req("GET", "/assets/icon-candidates")
        self.assertEqual(status, 404)
        exists = (server.store.ROOT / "assets" / "app.png").is_file()
        status, _ = self.req("GET", "/assets/app.png")
        self.assertEqual(status, 200 if exists else 404)

    def test_second_server_on_same_port_fails(self):
        with self.assertRaises(OSError):
            server.make_server(self.port)


if __name__ == "__main__":
    unittest.main()
