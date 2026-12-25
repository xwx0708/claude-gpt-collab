"""Local viewer: `python -m collab.server [--port 8785]`.

Serves web/index.html, streams a session's events over SSE (replay, then follow), and accepts the
user's messages / pause / model changes. Listens on 127.0.0.1 only and rejects foreign Host/Origin
headers so other web pages can't drive it.
"""
import argparse
import json
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from . import cli, codex, export, store

WEB = store.ROOT / "web"
MAX_BODY = 64 * 1024
POLL_S = 0.4
HEARTBEAT_S = 15
ASSETS = {"app.png": "image/png", "app.ico": "image/x-icon"}  # the only files served from assets/


class Handler(BaseHTTPRequestHandler):
    server_version = "collab"

    def log_message(self, fmt, *args):  # keep the console quiet; errors still surface via send_error
        pass

    # ---- helpers ----
    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return urlparse(origin).hostname in ("127.0.0.1", "localhost")

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _parts(self):
        return [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p]

    # ---- routes ----
    def do_GET(self):
        if not self._host_ok():
            return self.send_error(HTTPStatus.FORBIDDEN)
        parts = self._parts()
        try:
            if not parts or parts == ["index.html"]:
                return self._static("index.html")
            if len(parts) == 2 and parts[0] == "assets" and parts[1] in ASSETS:
                return self._asset(parts[1])
            if parts == ["api", "sessions"]:
                return self._json(store.list_sessions())
            if parts == ["api", "models"]:
                models, default = codex.available_models()
                return self._json({"gpt": models, "gpt_default": default, "claude": cli.CLAUDE_MODELS,
                                   "talk_default": cli.TALK_MODEL, "review_default": cli.REVIEW_MODEL,
                                   "efforts": ["low", "medium", "high", "xhigh"]})
            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "state":
                return self._json(store.load_state(parts[2]))
            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "events":
                return self._sse(parts[2])
            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "export.md":
                return self._export(parts[2])
        except FileNotFoundError:
            return self._json({"error": "没有这个会话"}, 404)
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not (self._host_ok() and self._origin_ok()):
            return self.send_error(HTTPStatus.FORBIDDEN)
        parts = self._parts()
        if not (len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] in ("inbox", "meta")):
            return self.send_error(HTTPStatus.NOT_FOUND)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json({"error": "内容太长"}, 413)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if parts[3] == "meta":
                st = store.update_meta(parts[2], title=body.get("title"), archived=body.get("archived"))
                return self._json({"ok": True, "title": st["title"], "archived": st.get("archived", False)})
            text = str(body.get("text") or "")[:20000]
            value = body.get("value")
            value = str(value)[:100] if value is not None else None
            item = store.post_inbox(parts[2], str(body.get("kind")), text, value)
        except FileNotFoundError:
            return self._json({"error": "没有这个会话"}, 404)
        except (ValueError, AttributeError) as e:
            return self._json({"error": str(e)}, 400)
        self._json({"ok": True, "item": item})

    def _static(self, name):
        data = (WEB / name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _export(self, sid):
        data = export.to_markdown(sid).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/markdown; charset=utf-8")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(sid)}.md")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _asset(self, name):
        path = store.ROOT / "assets" / name
        if not path.is_file():
            return self.send_error(HTTPStatus.NOT_FOUND)
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ASSETS[name])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _sse(self, sid):
        store.session_path(sid)
        try:
            offset = int(self.headers.get("Last-Event-ID") or 0)
        except ValueError:
            offset = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        state_path = store.session_path(sid) / "state.json"
        last_state_mtime = None
        last_beat = time.time()
        once = urlparse(self.path).query == "once"  # tests: replay then close
        try:
            while True:
                events, new_offset = store.read_events(sid, offset)
                for i, ev in enumerate(events):
                    # Only the last event of a batch carries the resumable offset.
                    eid = f"id: {new_offset}\n" if i == len(events) - 1 else ""
                    self.wfile.write(f"{eid}event: ev\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                offset = new_offset
                mtime = state_path.stat().st_mtime_ns
                if mtime != last_state_mtime:
                    last_state_mtime = mtime
                    st = store.load_state(sid)
                    self.wfile.write(f"event: state\ndata: {json.dumps(st, ensure_ascii=False)}\n\n".encode("utf-8"))
                if once:
                    self.wfile.write(b"event: end\ndata: {}\n\n")
                    self.wfile.flush()
                    return
                if time.time() - last_beat > HEARTBEAT_S:
                    self.wfile.write(b": beat\n\n")
                    last_beat = time.time()
                self.wfile.flush()
                time.sleep(POLL_S)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return


class Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second process bind the same port; we want it to fail instead.
    allow_reuse_address = False
    daemon_threads = True


def make_server(port):
    return Server(("127.0.0.1", port), Handler)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8785)
    a = ap.parse_args(argv)
    try:
        srv = make_server(a.port)
    except OSError:
        print(f"端口 {a.port} 已被占用：协作台可能已经在运行（http://127.0.0.1:{a.port}）")
        return 1
    print(f"Claude-GPT 协作台：http://127.0.0.1:{a.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
