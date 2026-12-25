"""The event kinds that go into events.jsonl, with who writes each and which meta fields it carries.

This table is the contract between the CLI (writer) and the viewer (reader). A new kind is added here first;
append_event warns about a kind (or a writer of it) that is not listed, but never refuses it, so old logs and
half-migrated code keep working. The meta fields are documentation for the viewer, not validated.
"""
import warnings

ANY = frozenset({"claude", "gpt", "user", "system"})
AI = frozenset({"claude", "gpt"})

KINDS = {
    # session lifecycle
    "session": {"who": {"system"}, "meta": {"cwd", "task", "gpt_model", "gpt_review_model", "claude_model", "initiator", "roles", "user_request"}},
    "summary": {"who": AI, "meta": {"model"}},
    # conversation
    "message": {"who": ANY, "meta": {"model", "to"}},
    "reasoning": {"who": {"gpt"}, "meta": {"model"}},
    "note": {"who": AI, "meta": {"model"}},
    "decision": {"who": AI, "meta": {"mode", "label", "model"}},
    "question": {"who": AI, "meta": {"qid", "options", "finding", "model"}},
    "answer": {"who": {"user"}, "meta": {"qid", "question", "finding"}},
    "control": {"who": {"user"}, "meta": set()},
    "model": {"who": {"user", "system"}, "meta": {"side", "model", "effort"}},
    # what GPT is doing (translated from codex's event stream)
    "status": {"who": AI, "meta": {"state", "model", "usage", "command"}},
    "gpt_command": {"who": {"gpt"}, "meta": {"exit_code", "output", "model"}},
    "file_change": {"who": AI, "meta": {"changes", "model"}},
    "warning": {"who": {"system"}, "meta": {"worktree"}},
    "gpt_unavailable": {"who": {"system"}, "meta": {"status", "error"}},
    "peer_unavailable": {"who": {"system"}, "meta": {"status", "error", "peer"}},
    # delegation
    "delegate": {"who": AI, "meta": {"name", "branch", "worktree", "base", "model", "to"}},
    "delegate_failed": {"who": {"system"}, "meta": {"branch", "worktree", "error", "status"}},
    "diff": {"who": {"system"}, "meta": {"branch", "base", "diff", "truncated"}},
    # review, verification and the merge gate
    "review_request": {"who": AI, "meta": {"packet", "diff", "focus", "model", "review_id", "scope"}},
    "review_findings": {"who": AI, "meta": {"round", "items", "recheck", "model"}},
    "triage": {"who": AI, "meta": {"finding", "verdict", "model"}},
    "verify": {"who": AI, "meta": {"exit_code", "output", "timed_out", "duration_s", "result", "detail",
                                           "executed", "cwd", "scope", "review_id", "stable"}},
    "merge": {"who": {"system"}, "meta": {"scope", "qid", "review_id", "verify_id", "output"}},
    "merge_refused": {"who": {"system"}, "meta": {"qid", "scope"}},
}


class UnregisteredEventWarning(UserWarning):
    """An event kind, or a writer of that kind, that KINDS does not list."""


def check(who, kind, meta):
    """Warn (never raise) when an event does not match the table. Returns the table entry or None."""
    spec = KINDS.get(kind)
    if spec is None:
        warnings.warn(f"event kind {kind!r} is not registered in collab/events.py", UnregisteredEventWarning,
                      stacklevel=3)
        return None
    if who not in spec["who"]:
        warnings.warn(f"event kind {kind!r} is not expected from {who!r}", UnregisteredEventWarning, stacklevel=3)
    return spec
