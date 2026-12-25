import json
import os
import re
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collab import events, store  # noqa: E402


class EventTableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["COLLAB_HOME"] = self.tmp.name
        self.sid = store.create_session("事件", cwd=self.tmp.name)

    def tearDown(self):
        os.environ.pop("COLLAB_HOME", None)
        self.tmp.cleanup()

    def test_registered_event_is_silent(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", events.UnregisteredEventWarning)
            store.append_event(self.sid, "claude", "note", "进展", model="claude-fable-5-1")

    def test_unregistered_kind_warns_but_is_written(self):
        with self.assertWarns(events.UnregisteredEventWarning):
            ev = store.append_event(self.sid, "claude", "evaluation", "意见", angle="哲学")
        evs, _ = store.read_events(self.sid)
        self.assertEqual([e["id"] for e in evs], [ev["id"]])
        self.assertEqual(evs[0]["kind"], "evaluation")

    def test_unexpected_writer_warns(self):
        with self.assertWarns(events.UnregisteredEventWarning):
            store.append_event(self.sid, "user", "verify", "pytest")

    def test_meta_fields_are_documented_not_validated(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", events.UnregisteredEventWarning)
            store.append_event(self.sid, "gpt", "gpt_command", "echo", nested={"a": 1})

    def test_every_kind_the_code_writes_is_registered(self):
        """Every string literal passed as `kind` to append_event in collab/ must be in the table."""
        found = set()
        for p in (ROOT / "collab").glob("*.py"):
            src = p.read_text(encoding="utf-8")
            found |= set(re.findall(r'append_event\(\s*\w+,\s*"[a-z]+",\s*"([a-z_]+)"', src))
            found |= set(re.findall(r'\("(?:gpt|system)",\s*"([a-z_]+)",', src))  # codex.translate
        self.assertTrue(found)
        self.assertEqual(found - set(events.KINDS), set())

    def test_old_logs_load_whatever_they_contain(self):
        path = store.session_path(self.sid) / "events.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": "old1", "ts": "2026-10-23T02:03:30", "who": "gpt", "kind": "legacy",
                                "text": "x"}) + "\n")
        evs, _ = store.read_events(self.sid)
        self.assertEqual(evs[0]["kind"], "legacy")


if __name__ == "__main__":
    unittest.main()
