"""Bind review/verification evidence to the exact commits that will be merged."""
import contextlib
import hashlib
import subprocess
import tempfile
from pathlib import Path

from . import redact


class GateError(RuntimeError):
    pass


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)
    if r.returncode:
        raise GateError(redact.summary(r.stderr.decode("utf-8", "replace")))
    return r.stdout


def value(cwd, *args):
    return git(cwd, *args).decode("utf-8", "replace").strip()


def candidate(cwd, branch):
    if branch.startswith("-"):
        raise GateError("分支名不能以 - 开头")
    value(cwd, "check-ref-format", "--branch", branch)
    repo = value(cwd, "rev-parse", "--show-toplevel")
    base_ref = value(repo, "symbolic-ref", "--quiet", "HEAD")
    target = value(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    base = value(repo, "rev-parse", "HEAD")
    if base_ref == f"refs/heads/{branch}" or base == target:
        raise GateError("该分支已是当前提交，没有可合并的改动")
    if value(repo, "status", "--porcelain", "--untracked-files=all"):
        raise GateError("目标工作区有未提交改动，请先保存并提交后再审查/合并")
    try:
        git(repo, "merge-base", "--is-ancestor", base, target)
    except GateError:
        raise GateError("只允许快进合并：请先将待合并分支整理到当前 HEAD 之上，再重新审查和验证") from None
    return {"repo": str(Path(repo).resolve()), "branch": branch, "base_ref": base_ref,
            "base_sha": base, "target_sha": target}


def fingerprint(cwd):
    """Tracked changes and untracked contents; never store file contents in evidence."""
    try:
        head = git(cwd, "rev-parse", "HEAD").strip()
        digest = hashlib.sha256(head + git(cwd, "diff", "--binary", "HEAD", "--"))
        for raw in git(cwd, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
            if raw:
                p = Path(cwd) / raw.decode("utf-8", "surrogateescape")
                digest.update(raw)
                digest.update(p.read_bytes())
        return digest.hexdigest()
    except (GateError, OSError):
        return None


@contextlib.contextmanager
def checkout(scope):
    """A detached disposable worktree: review and test committed branch content only."""
    with tempfile.TemporaryDirectory(prefix="collab-check-") as tmp:
        wt = Path(tmp) / "checkout"
        git(scope["repo"], "worktree", "add", "--detach", str(wt), scope["target_sha"])
        try:
            yield wt
        finally:
            # Only remove the worktree created by this context, including generated test files.
            git(scope["repo"], "worktree", "remove", "--force", str(wt))


def merge_lock(cwd):
    common = value(cwd, "rev-parse", "--git-common-dir")
    p = Path(common)
    return (p if p.is_absolute() else Path(cwd) / p).resolve() / "collab-merge"
