"""Run explicit verification commands with a bounded, redacted output summary."""
import os
import signal
import subprocess
import threading
import time

from . import redact


def kill_tree(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run(command, cwd, timeout=1800):
    # The command is intentional user/agent shell input, never assembled from model output.
    # Use PowerShell on Windows, /bin/sh on Unix; stdin is disabled for noninteractive checks.
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
           "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
           "$ErrorActionPreference='Stop'; try { & { " + command + "\n }; $verifyOk=$?; "
           "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }; if (-not $verifyOk) { exit 1 } "
           "} catch { Write-Output $_; exit 1 }"] if os.name == "nt" else ["/bin/sh", "-c", command]
    started = time.monotonic()
    proc = None
    chunks = []
    retained = 0
    total = 0

    def drain():
        nonlocal retained, total
        # Keep bounded memory and never write raw output to a temporary log.
        while chunk := proc.stdout.read(4096):
            total += len(chunk)
            if retained < 65536:
                kept = chunk[:65536 - retained]
                chunks.append(kept)
                retained += len(kept)

    timed_out = False
    try:
        proc = subprocess.Popen(cmd, cwd=str(cwd), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            proc.wait(timeout=timeout)
            reader.join(timeout=max(0.1, timeout - (time.monotonic() - started)))
            if reader.is_alive():
                raise subprocess.TimeoutExpired(cmd, timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
            proc.wait()
            reader.join(timeout=5)
        output = redact.summary("".join(chunks))
        if total > retained:
            output += "\n…（超出输出捕获上限）"
        return {"exit_code": proc.returncode, "output": output, "timed_out": timed_out,
                "duration_s": round(time.monotonic() - started, 3),
                "result": "pass" if proc.returncode == 0 and not timed_out else "fail"}
    except OSError as e:
        return {"exit_code": None, "output": redact.summary(str(e)), "timed_out": False,
                "duration_s": round(time.monotonic() - started, 3), "result": "fail"}
    finally:
        if proc is not None:
            if proc.poll() is None:
                kill_tree(proc)
                proc.wait()
            if proc.stdout:
                proc.stdout.close()
