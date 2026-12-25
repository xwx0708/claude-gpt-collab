"""Claude Code print-mode adapter, using the existing local login.

Only file tools are exposed. Restricted mode confines them to cwd; the parent
executes verification commands through collab verify. No permission bypasses.
"""
import json
import os
import shutil
import subprocess
import threading

from . import codex


class Result(codex.Result):
    @property
    def hint(self):
        return {
            "not_installed": "未找到 Claude Code，请安装并运行 claude auth login",
            "not_logged_in": "Claude 登录失效，请运行 claude auth login",
            "quota": "Claude 额度不足，请等待恢复",
            "timeout": "Claude 调用超时",
            "permission": "Claude 工具权限不足，未将任务视为成功",
        }.get(self.status, "")


def build_cmd(*, thread_id=None, sandbox="read-only", model=None, effort=None):
    if sandbox not in ("read-only", "workspace-write"):
        raise ValueError("unsupported Claude workspace mode")
    file_tools = "Read,Glob,Grep"
    if sandbox == "workspace-write":
        file_tools += ",Edit,Write"
    cmd = [shutil.which("claude") or "claude", "-p", "--output-format", "stream-json", "--verbose",
           "--safe-mode", "--restricted", "--strict-mcp-config", "--disable-slash-commands",
           "--tools", file_tools, "--allowedTools", file_tools,
           "--permission-mode", "acceptEdits" if sandbox == "workspace-write" else "dontAsk",
           "--permission-prompts", "none"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    if thread_id:
        cmd += ["--resume", thread_id]
    return cmd


def run(prompt, *, cwd, on_event, thread_id=None, sandbox="read-only", model=None, effort=None,
        timeout=1800, cmd=None):
    res = Result()
    if not cmd and not shutil.which("claude"):
        res.status, res.error = "not_installed", "claude not found on PATH"
        return res
    env = {**os.environ, "COLLAB_PEER": "1"}
    # A peer is a separate print-mode process, not a nested interactive Claude session.
    env.pop("CLAUDECODE", None)
    try:
        proc = subprocess.Popen(cmd or build_cmd(thread_id=thread_id, sandbox=sandbox, model=model, effort=effort),
                                cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        res.status, res.error = "error", str(e)
        return res
    stderr_chunks = []
    reader = threading.Thread(target=lambda: stderr_chunks.append(proc.stderr.read()), daemon=True)
    reader.start()
    killed = threading.Event()

    def kill():
        killed.set()
        codex._kill_tree(proc)

    timer = threading.Timer(timeout, kill)
    timer.start()
    final = None
    try:
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        for line in proc.stdout:
            try:
                raw = json.loads(line)
            except ValueError:
                continue
            if not isinstance(raw, dict):
                continue
            if raw.get("session_id"):
                res.thread_id = raw["session_id"]
            if raw.get("type") == "assistant" and not raw.get("parent_tool_use_id"):
                content = (raw.get("message") or {}).get("content") or []
                for block in content:
                    if block.get("type") == "text" and block.get("text", "").strip():
                        text = block["text"].strip()
                        res.messages.append(text)
                        on_event("claude", "message", text, {})
            elif raw.get("type") == "result":
                final = raw
        rc = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            codex._kill_tree(proc)
        reader.join(timeout=5)
        proc.stdout.close()
        proc.stderr.close()
    if killed.is_set():
        res.status, res.error = "timeout", f"no answer within {timeout}s"
    elif rc or not final or final.get("is_error") or final.get("subtype") != "success":
        res.error = "\n".join((final or {}).get("errors") or []) or (final or {}).get("result") or "".join(stderr_chunks)[-2000:] or "Claude 未返回成功结束事件"
        res.status = codex.classify_failure(res.error)
    elif final.get("permission_denials"):
        res.status, res.error = "permission", "Claude 报告工具权限被拒绝，请由主导者检查任务是否完整"
    else:
        text = (final.get("result") or "").strip()
        if text and (not res.messages or text != res.messages[-1]):
            res.messages.append(text)
            on_event("claude", "message", text, {})
        res.usage = final.get("usage")
        if not res.messages:
            res.status, res.error = "error", "Claude 未返回消息"
    return res
