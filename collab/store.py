"""Session storage: one directory per collaboration.

events.jsonl  append-only log the viewer renders (single source of truth)
inbox.jsonl   what the user sent from the viewer (messages, pause/resume, model changes, answers)
state.json    codex thread id, project dir, models, paused flag, inbox read offset, kind and tags

Several processes write at once (Claude's CLI calls, a background GPT delegation, the viewer
server), so every write happens under a lock file.
"""
import contextlib
import datetime as dt
import json
import os
import re
import time
import uuid
from pathlib import Path

from . import events, redact

ROOT = Path(__file__).resolve().parent.parent
WHO = {"claude", "gpt", "user", "system"}
# What a session is for. "code" is the only kind today; sessions written before the field existed count as code.
DEFAULT_KIND = "code"
SESSION_KINDS = {"code"}
INBOX_KINDS = {"message", "pause", "resume", "set_gpt_model", "set_gpt_review_model", "set_gpt_effort", "set_claude_model",
               "answer"}


def sessions_dir():
    d = Path(os.environ.get("COLLAB_HOME") or ROOT / "sessions")
    d.mkdir(parents=True, exist_ok=True)
    return d


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


@contextlib.contextmanager
def locked(path):
    """Exclusive cross-process lock on `<path>.lock`."""
    lock_path = Path(str(path) + ".lock")
    f = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.02)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            f.close()


def session_path(sid):
    if not re.fullmatch(r"[\w\-一-鿿]+", sid or ""):
        raise ValueError(f"bad session id: {sid!r}")
    p = sessions_dir() / sid
    if not p.is_dir():
        raise FileNotFoundError(f"no such session: {sid}")
    return p


def _slug(title):
    s = re.sub(r"[^\w一-鿿]+", "-", title).strip("-")
    return s[:40] or "session"


def leader(state):
    """Old sessions were always led by Claude."""
    return state.get("initiator", "claude")


def peer(state):
    return "claude" if leader(state) == "gpt" else "gpt"


def model_for(state, who, review=False):
    return state.get(f"{who}_review_model") or state.get(f"{who}_model") if review else state.get(f"{who}_model")


def create_session(title, cwd, task="", gpt_model=None, gpt_review_model=None, gpt_effort=None, claude_model=None,
                   kind=DEFAULT_KIND, tags=(), initiator="claude", user_request=None,
                   claude_review_model=None, claude_effort=None):
    if initiator not in ("claude", "gpt"):
        raise ValueError("initiator must be claude or gpt")
    if kind not in SESSION_KINDS:
        raise ValueError(f"bad session kind: {kind!r}")
    base = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{_slug(title)}"
    for n in range(1, 1000):
        sid = base if n == 1 else f"{base}-{n}"
        p = sessions_dir() / sid
        try:
            p.mkdir(parents=True)
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError("could not allocate a session id")
    state = {
        "id": sid, "title": title, "cwd": str(cwd), "task": task, "created": now(),
        "kind": kind, "tags": _clean_tags(tags),
        "initiator": initiator, "user_request": redact.text(user_request or ""),
        "claude_thread_id": None, "claude_review_thread_id": None,
        "claude_review_model": claude_review_model, "claude_effort": claude_effort,
        "phase": "start", "paused": False, "ended": False,
        "thread_id": None, "review_thread_id": None, "gpt_model": gpt_model,
        "gpt_review_model": gpt_review_model, "gpt_effort": gpt_effort,
        "claude_model": claude_model, "claude_model_request": None,
        "inbox_offset": 0, "busy": None, "questions": {}, "findings": {},
    }
    (p / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    (p / "events.jsonl").touch()
    (p / "inbox.jsonl").touch()
    return sid


def _clean_tags(tags):
    out = []
    for t in tags or ():
        t = " ".join(str(t).split())[:40]
        if t and t not in out:
            out.append(t)
    return out


def load_state(sid):
    return json.loads((session_path(sid) / "state.json").read_text(encoding="utf-8"))


def update_state(sid, **changes):
    return mutate_state(sid, lambda s: s.update(changes))


def mutate_state(sid, fn, then=None):
    """Read-modify-write state.json under the lock; `fn` edits the dict in place.

    then(state): runs while the lock is still held, e.g. to log the event that describes the change, so
    concurrent writers' events land in the same order as their state changes.
    """
    p = session_path(sid) / "state.json"
    with locked(p):
        state = json.loads(p.read_text(encoding="utf-8"))
        fn(state)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        if then:
            then(state)
    return state


def _append_line(path, obj):
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    with locked(path):
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)


def append_event(sid, who, kind, text="", **meta):
    if who not in WHO:
        raise ValueError(f"bad who: {who}")
    events.check(who, kind, meta)
    ev = {"id": uuid.uuid4().hex[:12], "ts": now(), "who": who, "kind": kind, "text": text}
    if meta:
        ev["meta"] = {k: v for k, v in meta.items() if v is not None}
    ev = redact.data(ev)
    _append_line(session_path(sid) / "events.jsonl", ev)
    return ev


def read_events(sid, offset=0):
    """Events after byte `offset`. Returns (events, new_offset); a half-written last line is left for next time."""
    path = session_path(sid) / "events.jsonl"
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    events = [json.loads(l) for l in data[:end].decode("utf-8").splitlines() if l.strip()]
    return events, offset + end


def post_inbox(sid, kind, text="", value=None):
    """Called by the viewer. Pause/model changes take effect in state right away; messages wait for Claude."""
    if kind not in INBOX_KINDS:
        raise ValueError(f"bad inbox kind: {kind}")
    if kind == "answer":  # validate before it reaches the inbox
        answer_question(sid, value, text)
    item = {"ts": now(), "kind": kind, "text": text, "value": value}
    _append_line(session_path(sid) / "inbox.jsonl", item)
    if kind == "pause":
        update_state(sid, paused=True)
        append_event(sid, "user", "control", "已暂停：主导者会在下一个检查点停下等待")
    elif kind == "resume":
        update_state(sid, paused=False)
        append_event(sid, "user", "control", "已继续")
    elif kind == "set_gpt_model":
        update_state(sid, gpt_model=value or None)
        append_event(sid, "system", "model", f"GPT 模型改为 {value or 'codex 默认'}，下一次调用生效", side="gpt", model=value)
    elif kind == "set_gpt_review_model":
        update_state(sid, gpt_review_model=value or None)
        append_event(sid, "system", "model", f"GPT 审查模型改为 {value or 'codex 默认'}，下一次审查生效", side="gpt", model=value)
    elif kind == "set_gpt_effort":
        update_state(sid, gpt_effort=value or None)
        append_event(sid, "system", "model", f"GPT 推理强度改为 {value or '默认'}", side="gpt", effort=value)
    elif kind == "answer":
        pass  # recorded by answer_question above
    elif kind == "set_claude_model":
        if leader(load_state(sid)) == "gpt":
            update_state(sid, claude_model=value, claude_model_request=None)
            append_event(sid, "user", "model", f"Claude 模型改为 {value}，下一次调用生效", side="claude", model=value)
        else:
            update_state(sid, claude_model_request=value)
            append_event(sid, "user", "model", f"请求把 Claude 换成 {value}（Claude 在下一个检查点处理）", side="claude", model=value)
    else:
        append_event(sid, "user", "message", text)
    return item


def add_question(sid, text, options, finding=None):
    """A choice for the user, shown in the panel as buttons. Returns its id (q1, q2, ...)."""
    holder = {}

    def fn(s):
        qs = s.setdefault("questions", {})
        holder["qid"] = qid = f"q{len(qs) + 1}"
        qs[qid] = {"text": text, "options": options, "finding": finding, "answer": None}
    mutate_state(sid, fn, then=lambda s: append_event(sid, leader(s), "question", text, qid=holder["qid"],
                                                      options=options, finding=finding, model=model_for(s, leader(s))))
    return holder["qid"]


def answer_question(sid, qid, text):
    text = (text or "").strip()
    if not text:
        raise ValueError("回答为空")
    holder = {}

    def fn(s):
        q = (s.get("questions") or {}).get(qid)
        if not q:
            raise ValueError(f"没有这个问题：{qid}")
        if q["answer"] is not None:
            raise ValueError("这个问题已经回答过了")
        q["answer"] = text
        holder["q"] = q
        f = (s.get("findings") or {}).get(q.get("finding") or "")
        if f:
            f["answer"] = text
    mutate_state(sid, fn, then=lambda s: append_event(sid, "user", "answer", text, qid=qid, question=holder["q"]["text"],
                                                      finding=holder["q"].get("finding")))


def take_inbox(sid):
    """Unread user messages and model requests since the last call, and mark them read."""
    p = session_path(sid)
    with locked(p / "inbox.consume"):
        state = load_state(sid)
        with open(p / "inbox.jsonl", "rb") as f:
            f.seek(state.get("inbox_offset", 0))
            data = f.read()
        end = data.rfind(b"\n") + 1
        items = [json.loads(l) for l in data[:end].decode("utf-8").splitlines() if l.strip()]
        update_state(sid, inbox_offset=state.get("inbox_offset", 0) + end)
    return items


def list_sessions(kind=None, tag=None):
    """Newest first. `kind` / `tag` filter; sessions from before those fields existed are kind "code" with no tags."""
    out = []
    for p in sorted(sessions_dir().iterdir(), reverse=True):
        try:
            s = json.loads((p / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        s_kind, s_tags = s.get("kind") or DEFAULT_KIND, s.get("tags") or []
        if (kind and s_kind != kind) or (tag and tag not in s_tags):
            continue
        item = {k: s.get(k) for k in ("id", "title", "created", "phase", "paused", "ended",
                                      "gpt_model", "gpt_review_model", "claude_model", "busy", "archived")}
        item["kind"], item["tags"] = s_kind, s_tags
        out.append(item)
    return out


def update_meta(sid, title=None, archived=None):
    """Rename or (un)archive a session from the panel. Archiving only hides it; nothing is deleted."""
    changes = {}
    if title is not None:
        title = " ".join(str(title).split())[:80]
        if not title:
            raise ValueError("标题不能为空")
        changes["title"] = title
    if archived is not None:
        if not isinstance(archived, bool):
            raise ValueError("archived 必须是 true 或 false")
        changes["archived"] = archived
    if not changes:
        raise ValueError("没有要改的内容")
    return update_state(sid, **changes)
