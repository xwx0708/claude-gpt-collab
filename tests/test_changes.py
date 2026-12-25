import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collab import changes, codex  # noqa: E402


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class CollectChangesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = Path(self.tmp.name)
        git(self.cwd, "init", "-q")
        git(self.cwd, "config", "user.email", "t@example.com")
        git(self.cwd, "config", "user.name", "t")
        (self.cwd / "a.py").write_text("x = 1\n", encoding="utf-8")
        git(self.cwd, "add", "a.py")
        git(self.cwd, "commit", "-q", "-m", "one")

    def tearDown(self):
        self.tmp.cleanup()

    def test_working_tree_diff_and_untracked_files(self):
        (self.cwd / "a.py").write_text("x = 2\n", encoding="utf-8")
        (self.cwd / "b.py").write_text("y = 1\n", encoding="utf-8")
        text = changes.collect_changes(str(self.cwd))
        self.assertIn("-x = 1", text)
        self.assertIn("+x = 2", text)
        self.assertIn("--- new file: b.py ---\ny = 1", text)

    def test_paths_limit_the_scope(self):
        (self.cwd / "a.py").write_text("x = 2\n", encoding="utf-8")
        (self.cwd / "b.py").write_text("y = 1\n", encoding="utf-8")
        text = changes.collect_changes(str(self.cwd), paths=["b.py"])
        self.assertNotIn("x = 2", text)
        self.assertIn("y = 1", text)

    def test_base_ref_diffs_commits(self):
        (self.cwd / "a.py").write_text("x = 3\n", encoding="utf-8")
        git(self.cwd, "commit", "-q", "-am", "two")
        self.assertEqual(changes.collect_changes(str(self.cwd)), "")
        self.assertIn("+x = 3", changes.collect_changes(str(self.cwd), base="HEAD~1"))

    def test_staged_changes_count_when_nothing_is_unstaged(self):
        (self.cwd / "a.py").write_text("x = 4\n", encoding="utf-8")
        git(self.cwd, "add", "a.py")
        self.assertIn("+x = 4", changes.collect_changes(str(self.cwd)))

    def test_long_diff_is_truncated(self):
        (self.cwd / "a.py").write_text("x = 'long'\n" * 50, encoding="utf-8")
        with mock.patch.object(changes, "MAX_DIFF_CHARS", 100):
            text = changes.collect_changes(str(self.cwd))
        self.assertTrue(text.endswith("[... diff truncated; read the files directly for the rest ...]"))
        self.assertLess(len(text), 200)

    def test_outside_git_needs_paths(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "f.txt").write_text("hello\n", encoding="utf-8")
            self.assertIsNone(changes.collect_changes(d))
            text = changes.collect_changes(d, paths=["f.txt", "missing.txt"])
            self.assertIn("Not a git repository", text)
            self.assertIn("--- file: f.txt ---\nhello", text)
            self.assertNotIn("missing.txt", text)


class BuildPromptTest(unittest.TestCase):
    def test_prompt_mentions_packet_focus_and_previous_round(self):
        p = changes.build_prompt("C:/s/review-2.md", "并发", "上一轮：F1 已修")
        self.assertIn("C:/s/review-2.md", p)
        self.assertIn("Extra focus requested: 并发", p)
        self.assertIn("follow-up review round", p)
        self.assertIn("F1 已修", p)
        first = changes.build_prompt("x.md")
        self.assertNotIn("follow-up", first)
        self.assertNotIn("Extra focus", first)


class RecordStatusTest(unittest.TestCase):
    def test_writes_only_when_the_skill_file_exists(self):
        res = codex.Result()
        res.status, res.error = "expired", "subscription expired"
        with tempfile.TemporaryDirectory() as d:
            missing = Path(d, "status.json")
            codex._record_status(res, status_file=missing)
            self.assertFalse(missing.exists())
            missing.write_text("{}", encoding="utf-8")
            codex._record_status(res, status_file=missing)
            state = json.loads(missing.read_text(encoding="utf-8"))
            self.assertEqual(state["gpt"]["last_status"], "expired")
            self.assertIn("failing_since", state["gpt"])
            res.status = "ok"
            codex._record_status(res, status_file=missing)
            state = json.loads(missing.read_text(encoding="utf-8"))
            self.assertNotIn("failing_since", state["gpt"])
            self.assertIn("last_ok", state["gpt"])

    def test_model_failures_are_not_recorded(self):
        res = codex.Result()
        res.status = "model"
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "status.json")
            f.write_text("{}", encoding="utf-8")
            codex._record_status(res, status_file=f)
            self.assertEqual(f.read_text(encoding="utf-8"), "{}")


if __name__ == "__main__":
    unittest.main()
