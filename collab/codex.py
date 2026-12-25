"""Run GPT through Codex CLI (`codex exec --json`) and turn its JSONL event stream into session events.

GPT runs on the user's ChatGPT subscription, which can lapse; failures are classified so the viewer can
say what to renew.
"""
import json
import os
import re
import shutil
import datetime as dt
import subprocess
import threading
from pathlib import Path

from . import redact

HOME = Path.home()
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
# The gpt-review-loop skill keeps a status.json of when GPT last worked; it is updated only if it exists.
SKILL_STATUS_FILE = HOME / ".claude" / "skills" / "gpt-review-loop" / "scripts" / "status.json"
TIMEOUT_S = 1800
MAX_OUTPUT_CHARS = 4000

# Order matters: the first matching class wins.
FAILURE_PATTERNS = [
    ("not_logged_in", r"not logged in|please (log ?in|sign ?in)|run `?\w+ login|/login|no model configured|no credentials|unauthenticated|device.code"),
    ("not_logged_in", r"\b401\b|unauthori[sz]ed|invalid (api key|token)|token (has )?expired|refresh token"),
    ("expired", r"subscription|expired|plan (has|is) (ended|inactive)|upgrade (your )?plan|payment|renew|membership|会员|订阅|过期|续费"),
    ("quota", r"usage limit|rate.?limit|quota|too many requests|\b429\b|limit (reached|exceeded)|额度|用量|限额"),
    ("forbidden", r"\b403\b|forbidden|not available (in|for) your"),
    ("model", r"model .*(not found|does not exist|not supported|unavailable)"),
    ("network", r"econnrefused|enotfound|network|timed? ?out|connection (reset|refused|error)|getaddrinfo"),
]
FAILURE_HINTS = {
    "expired": "ChatGPT 订阅可能已过期：去 chatgpt.com → 设置 → 账户 续费",
    "quota": "本周期额度用完了，等额度恢复后再试",
    "not_logged_in": "Codex 登录失效：在终端运行 codex login",
    "model": "这个模型在你的 ChatGPT 账户下不可用，换一个模型",
    "network": "网络问题，检查网络或代理后重试",
    "timeout": "GPT 超时没回应",
    "not_installed": "没找到 codex 命令：npm i -g @openai/codex",
}
# Warnings codex prints as "error" items on every run; not worth showing.
NOISE = [r"ignoring \d+ unrecognized configuration setting"]

FALLBACK_MODELS = ["gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna"]


def codex_exe():
    return shutil.which("codex")


def available_models():
    """(models, default) from codex's own cache and config."""
    models = []
    try:
        data = json.loads((CODEX_HOME / "models_cache.json").read_text(encoding="utf-8"))
        items = data.get("models") or data.get("data") or data
        items = items if isinstance(items, list) else list(items.values())
        for m in items:
            slug = m.get("slug") or m.get("id") if isinstance(m, dict) else m
            if isinstance(slug, str) and slug.startswith("gpt") and slug not in models:
                models.append(slug)
    except (OSError, ValueError, AttributeError):
        pass
    default = None
    try:
        m = re.search(r'^\s*model\s*=\s*"([^"]+)"', (CODEX_HOME / "config.toml").read_text(encoding="utf-8"), re.M)
        default = m.group(1) if m else None
    except OSError:
        pass
    models = models or list(FALLBACK_MODELS)
    if default and default not in models:
        models.insert(0, default)
    return models, default


def build_cmd(*, prompt_via_stdin=True, thread_id=None, cwd=None, sandbox="read-only", model=None, effort=None):
    exe = codex_exe() or "codex"
    if thread_id:
        # `resume` has no --sandbox/--cd; the sandbox is set through config and cwd through the process.
        cmd = [exe, "exec", "resume", "--json", "--skip-git-repo-check", "-c", f'sandbox_mode="{sandbox}"']
    else:
        cmd = [exe, "exec", "--json", "--skip-git-repo-check", "-s", sandbox]
        if cwd:
            cmd += ["-C", str(cwd)]
    if model:
        cmd += ["-m", model]
    if effort:
        cmd += ["-c", f'model_reasoning_effort="{effort}"']
    if thread_id:
        cmd.append(thread_id)
    if prompt_via_stdin:
        cmd.append("-")
    return cmd


def clean_command(cmd):
    """Strip the PowerShell wrapper codex puts around every command."""
    m = re.match(r'^"?[^"]*powershell(?:\.exe)?"?\s+-Command\s+(.*)$', cmd or "", re.I | re.S)
    if not m:
        return cmd
    inner = m.group(1).strip()
    if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in "'\"":
        inner = inner[1:-1]
    return inner


def _truncate(s, n=MAX_OUTPUT_CHARS):
    return redact.summary(s, n)


def classify_failure(text):
    low = (text or "").lower()
    for name, pat in FAILURE_PATTERNS:
        if re.search(pat, low):
            return name
    return "error"


def _error_text(raw):
    """codex nests the API error as a JSON string; pull out the readable message."""
    msg = raw.get("message") or (raw.get("error") or {}).get("message") or ""
    try:
        inner = json.loads(msg)
        msg = (inner.get("error") or {}).get("message") or inner.get("message") or msg
    except (ValueError, AttributeError):
        pass
    return msg


def translate(raw):
    """One codex JSONL event -> list of (who, kind, text, meta) session events."""
    t = raw.get("type")
    item = raw.get("item") or {}
    it = item.get("type")
    if t == "item.completed" and it == "agent_message":
        return [("gpt", "message", item.get("text", "").strip(), {})]
    if t == "item.completed" and it == "reasoning":
        text = item.get("text") or item.get("summary") or ""
        return [("gpt", "reasoning", text if isinstance(text, str) else json.dumps(text, ensure_ascii=False), {})] if text else []
    if t == "item.started" and it == "command_execution":
        return [("gpt", "status", "运行命令", {"state": "command", "command": clean_command(item.get("command"))})]
    if t == "item.completed" and it == "command_execution":
        return [("gpt", "gpt_command", clean_command(item.get("command")),
                 {"exit_code": item.get("exit_code"), "output": _truncate(item.get("aggregated_output"))})]
    if t == "item.completed" and it == "file_change":
        changes = [{"path": c.get("path"), "kind": c.get("kind")} for c in item.get("changes") or []]
        summary = "\n".join(f"{c['kind']}: {c['path']}" for c in changes)
        return [("gpt", "file_change", summary, {"changes": changes})]
    if t == "item.completed" and it == "error":
        msg = item.get("message", "")
        if any(re.search(p, msg, re.I) for p in NOISE):
            return []
        return [("system", "warning", msg, {})]
    if t in ("error", "turn.failed"):
        return []  # handled by run() so the failure is reported once
    return []


class Result:
    def __init__(self):
        self.thread_id = None
        self.messages = []
        self.status = "ok"
        self.error = ""
        self.usage = None

    @property
    def reply(self):
        return self.messages[-1] if self.messages else ""

    @property
    def hint(self):
        return FAILURE_HINTS.get(self.status, "")


def run(prompt, *, cwd, on_event, thread_id=None, sandbox="read-only", model=None, effort=None,
        timeout=TIMEOUT_S, cmd=None):
    """Run one codex turn, calling on_event(who, kind, text, meta) live for each translated event."""
    res = Result()
    if not cmd and not codex_exe():
        res.status, res.error = "not_installed", "codex not found on PATH"
        return res
    cmd = cmd or build_cmd(thread_id=thread_id, cwd=cwd, sandbox=sandbox, model=model, effort=effort)
    proc = subprocess.Popen(cmd, cwd=str(cwd), env={**os.environ, "COLLAB_PEER": "1"}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    stderr_chunks = []
    t_err = threading.Thread(target=lambda: stderr_chunks.append(proc.stderr.read()), daemon=True)
    t_err.start()
    killed = threading.Event()

    def kill():
        killed.set()
        _kill_tree(proc)

    timer = threading.Timer(timeout, kill)
    timer.start()
    errors = []
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
        for line in proc.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                raw = json.loads(line)
            except ValueError:
                continue
            if raw.get("type") == "thread.started":
                res.thread_id = raw.get("thread_id")
            elif raw.get("type") in ("error", "turn.failed"):
                errors.append(_error_text(raw))
            elif raw.get("type") == "turn.completed":
                res.usage = raw.get("usage")
            for who, kind, text, meta in translate(raw):
                if kind == "message":
                    res.messages.append(text)
                on_event(who, kind, text, meta)
        rc = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            _kill_tree(proc)
        t_err.join(timeout=5)
    stderr = "".join(stderr_chunks)
    if killed.is_set():
        res.status, res.error = "timeout", f"no answer within {timeout}s"
    elif errors or rc != 0:
        res.error = "\n".join(dict.fromkeys(errors)) or "\n".join(stderr.strip().splitlines()[-10:])
        res.status = classify_failure(res.error)
    elif not res.messages:
        res.status, res.error = "error", "GPT 没有返回任何消息\n" + "\n".join(stderr.strip().splitlines()[-10:])
    _record_status(res)
    return res


def _kill_tree(proc):
    """codex on Windows is a .cmd shim around node; killing only the shim leaves node holding the pipes."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def _record_status(res, status_file=None):
    """Keep the gpt-review-loop skill's status.json in sync, so both tools know when GPT last worked.

    Only when that file already exists: the skill is optional and its code is never imported.
    """
    # A model the account can't use says nothing about whether the subscription works.
    if res.status == "model":
        return
    path = Path(status_file or SKILL_STATUS_FILE)
    try:
        if not path.is_file():
            return
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            state = {}
        now = dt.datetime.now().isoformat(timespec="seconds")
        s = state.setdefault("gpt", {})
        s["last_status"], s["last_attempt"] = res.status, now
        if res.status == "ok":
            s["last_ok"] = now
            s.pop("failing_since", None)
            s.pop("last_error", None)
        else:
            s.setdefault("failing_since", now)
            s["last_error"] = (res.error or "")[-500:]
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # status bookkeeping must never break a collaboration
        pass
