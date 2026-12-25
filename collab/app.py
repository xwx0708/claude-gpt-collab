"""Desktop window for the viewer: `pythonw -m collab.app`.

A native WebView2 window (pywebview) instead of a browser tab: own title bar, own taskbar icon, no
browser right-click menu. It reuses a viewer server that is already running, otherwise serves one
in-process. A second launch brings the existing window to the front instead of opening another.
"""
import ctypes
import os
import re
import socket
import sys
import threading
from pathlib import Path

from . import export, server, store

TITLE = "Claude-GPT 协作台"
PORT = 8785
APP_ID = "ClaudeGPT.CollabDesk"
ICON = store.ROOT / "assets" / "app.ico"
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ClaudeGPTCollab"


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def already_running():
    """Hold a named mutex for the life of the window; if someone else holds it, focus their window."""
    if os.name != "nt":
        return False
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.CreateMutexW(None, False, f"Local\\{APP_ID}")
    if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = u32.FindWindowW(None, TITLE)
    if hwnd:
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
    return True


class Api:
    """Called from the page as window.pywebview.api.*"""

    def attention(self):
        """Flash the taskbar button until the user comes back to the window."""
        if os.name != "nt":
            return False
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        if not hwnd:
            return False

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_uint),
                        ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_uint)]
        # FLASHW_ALL | FLASHW_TIMERNOFG: caption and taskbar, until the window comes to the foreground
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
        return True

    def save_export(self, sid):
        """Ask where to save a session's Markdown record (a WebView has no download bar). Returns the path or None."""
        import webview
        text = export.to_markdown(sid)
        kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
        name = re.sub(r'[\\/:*?"<>|]+', "-", store.load_state(sid)["title"]).strip(" .") or sid
        picked = webview.windows[0].create_file_dialog(kind, save_filename=f"{name}.md",
                                                       file_types=("Markdown (*.md)",))
        path = picked[0] if isinstance(picked, (list, tuple)) else picked
        if not path:
            return None
        Path(path).write_text(text, encoding="utf-8")
        return str(path)


def ensure_server():
    if port_open(PORT):
        return
    srv = server.make_server(PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def main():
    if already_running():
        return 0
    if os.name == "nt":
        # Group under our own taskbar entry and icon rather than python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    import webview  # imported late: only the window needs it

    ensure_server()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if os.environ.get("COLLAB_DEBUG_PORT"):  # for automated checks: expose the WebView over CDP
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.environ["COLLAB_DEBUG_PORT"])
    webview.create_window(TITLE, f"http://127.0.0.1:{PORT}/?app=1", width=1320, height=860,
                          min_size=(760, 540), background_color="#0A0A0A", text_select=True, js_api=Api())
    # debug=False keeps WebView2's default context menu and devtools off; storage persists the theme.
    webview.start(debug=False, private_mode=False, storage_path=str(DATA_DIR),
                  icon=str(ICON) if ICON.exists() else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
