import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collab import codex  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
# Stands in for codex: reads the prompt from stdin, replays a recorded JSONL run, exits with the given code.
FAKE = "import sys; sys.stdin.read(); sys.stdout.buffer.write(open(sys.argv[1], 'rb').read()); sys.exit(int(sys.argv[2]))"


def fake_cmd(fixture, rc=0):
    return [sys.executable, "-c", FAKE, str(FIX / fixture), str(rc)]


def replay(fixture, rc=0):
    events = []
    with mock.patch.object(codex, "_record_status"):
        res = codex.run("hi", cwd=ROOT, on_event=lambda *e: events.append(e), cmd=fake_cmd(fixture, rc))
    return res, events


class TranslateTest(unittest.TestCase):
    def test_exec_run_yields_messages_commands_and_thread(self):
        res, events = replay("exec.jsonl")
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.thread_id, "01a1663b-78e7-70b2-a9dd-309b09a86ba0")
        self.assertIn("蓝鲸", res.reply)
        self.assertEqual(len(res.messages), 2)
        cmds = [e for e in events if e[1] == "gpt_command"]
        self.assertEqual({c[2] for c in cmds}, {"python --version", "Get-Content -LiteralPath 'a.py'"})
        self.assertEqual(next(c for c in cmds if "a.py" in c[2])[3]["exit_code"], 0)
        # codex's per-run config warnings are noise, not shown
        self.assertFalse([e for e in events if e[1] == "warning"])
        self.assertIsNotNone(res.usage)

    def test_resume_model_switch_warning_is_shown(self):
        res, events = replay("resume.jsonl")
        self.assertEqual(res.reply, "蓝鲸")
        warnings = [e[2] for e in events if e[1] == "warning"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("gpt-6-astra", warnings[0])

    def test_file_changes(self):
        _, events = replay("write.jsonl")
        fc = [e for e in events if e[1] == "file_change"]
        self.assertEqual(len(fc), 1)
        self.assertEqual(sorted(c["kind"] for c in fc[0][3]["changes"]), ["add", "update"])

    def test_failed_turn_is_classified(self):
        res, events = replay("failed.jsonl", rc=1)
        self.assertEqual(res.status, "model")
        self.assertIn("not supported", res.error)
        self.assertTrue(res.hint)
        self.assertFalse([e for e in events if e[1] == "message"])

    def test_exit_zero_without_messages_is_an_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
            f.write('{"type":"thread.started","thread_id":"x"}\n{"type":"turn.completed"}\n')
        with mock.patch.object(codex, "_record_status"):
            res = codex.run("hi", cwd=ROOT, on_event=lambda *e: None,
                            cmd=[sys.executable, "-c", FAKE, f.name, "0"])
        self.assertEqual(res.status, "error")

    def test_timeout_kills_process(self):
        with mock.patch.object(codex, "_record_status"):
            res = codex.run("hi", cwd=ROOT, on_event=lambda *e: None, timeout=1,
                            cmd=[sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(res.status, "timeout")


class HelpersTest(unittest.TestCase):
    def test_clean_command(self):
        self.assertEqual(codex.clean_command('"C:\\\\Windows\\\\powershell.exe" -Command \'python -V\''), "python -V")
        self.assertEqual(codex.clean_command("git status"), "git status")

    def test_build_cmd_new_and_resume(self):
        with mock.patch.object(codex, "codex_exe", return_value="codex"):
            new = codex.build_cmd(cwd="D:/p", sandbox="workspace-write", model="gpt-6-astra", effort="high")
            self.assertEqual(new[:6], ["codex", "exec", "--json", "--skip-git-repo-check", "-s", "workspace-write"])
            self.assertIn("-C", new)
            self.assertIn('model_reasoning_effort="high"', new)
            self.assertEqual(new[-1], "-")
            res = codex.build_cmd(thread_id="T1", model="gpt-6.1-sol")
            self.assertEqual(res[:3], ["codex", "exec", "resume"])
            self.assertIn('sandbox_mode="read-only"', res)
            self.assertNotIn("-C", res)
            self.assertEqual(res[-2:], ["T1", "-"])

    def test_available_models_reads_cache_and_default(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "models_cache.json").write_text(json.dumps(
                {"models": [{"slug": "gpt-6.1-sol"}, {"slug": "gpt-6-astra"}, {"slug": "codex-auto-review"}]}))
            Path(d, "config.toml").write_text('model = "gpt-6-astra"\n')
            with mock.patch.object(codex, "CODEX_HOME", Path(d)):
                models, default = codex.available_models()
        self.assertEqual(models, ["gpt-6.1-sol", "gpt-6-astra"])
        self.assertEqual(default, "gpt-6-astra")

    def test_available_models_falls_back(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(codex, "CODEX_HOME", Path(d)):
            models, default = codex.available_models()
        self.assertEqual(models, codex.FALLBACK_MODELS)
        self.assertIsNone(default)


if __name__ == "__main__":
    unittest.main()
