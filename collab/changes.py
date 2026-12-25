"""Collect the code changes a review covers, and the prompt that asks GPT to review them.

Lives in the repository so a review never depends on anything outside it.
"""
import subprocess
from pathlib import Path

MAX_DIFF_CHARS = 200_000
MAX_FILE_BYTES = 100_000


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def read_small(p):
    try:
        if p.stat().st_size < MAX_FILE_BYTES:
            return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return None


def collect_changes(cwd, base=None, paths=()):
    """Diff (or file contents) for the code under review. `paths` limits it to the files Claude generated.

    Returns None when `cwd` is not a git repository and no paths were given; "" when there is nothing to review.
    """
    paths = list(paths or ())
    if not git(cwd, "rev-parse", "--is-inside-work-tree").strip():
        if not paths:
            return None
        parts = [f"\n--- file: {f} ---\n{t}" for f in paths if (t := read_small(Path(cwd, f))) is not None]
        return "Not a git repository; full contents of the files under review:\n" + "".join(parts)
    scope = ["--", *paths] if paths else []
    diff = git(cwd, "diff", base, *scope) if base else (git(cwd, "diff", "HEAD", *scope) or git(cwd, "diff", "--cached", *scope))
    untracked = git(cwd, "ls-files", "--others", "--exclude-standard", *scope).split()
    parts = [diff]
    for f in untracked:
        if (t := read_small(Path(cwd, f))) is not None:
            parts.append(f"\n--- new file: {f} ---\n{t}")
    text = "".join(parts).strip()
    if len(text) > MAX_DIFF_CHARS:
        text = text[:MAX_DIFF_CHARS] + "\n\n[... diff truncated; read the files directly for the rest ...]"
    return text


def build_prompt(packet_path, focus="", context=""):
    """The review request: what to read, what to report, and the previous round's notes on a recheck."""
    return (
        "You are a senior code reviewer. Another AI just finished a stage of code generation in this "
        f"repository. The changes to review are in this file: {packet_path}\n"
        "Read it, and read surrounding source files in the working directory when you need context. "
        "Do NOT modify any files.\n\n"
        "Report only real problems, most severe first. For each: file:line, severity (critical/major/minor), "
        "what is wrong, a concrete failing scenario, and a suggested fix. Cover correctness bugs, security, "
        "error handling, concurrency, and obvious performance issues. Skip pure style nitpicks. "
        "If you find nothing significant, say so plainly. Answer in Chinese."
        + (f"\n\nExtra focus requested: {focus}" if focus else "")
        + ("\n\nThis is a follow-up review round. Notes from the previous round (findings, what was fixed, what "
           "was rejected and why) follow. Check that the fixes are correct and complete and did not introduce new "
           "problems. Do not repeat a rejected finding unless you have a new concrete argument.\n\n" + context
           if context else "")
    )
