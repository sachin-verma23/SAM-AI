"""
core/instance.py — one SAM at a time, and a way to tell the running one what
to do. Standard library only: sam_control.py (the desktop ON / OFF icons)
imports this without loading the rest of SAM.

The running SAM listens on 127.0.0.1:PORT (this machine only) for one-word
commands:
    ping   -> "pong"        is SAM running?
    show   -> "ok"          bring the window to the front
    quit   -> "ok"          close SAM properly (summary saved, engines stopped)

The listening socket doubles as the single-instance lock: a second SAM that
cannot bind knows one is already running.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Callable, Optional

HOST = "127.0.0.1"
PORT = 47631
COMMANDS = ("ping", "show", "quit")


def send(cmd: str, timeout: float = 2.0) -> Optional[str]:
    """Send a command to the running SAM. Its reply, or None when none is running."""
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout) as s:
            s.sendall(cmd.encode("ascii") + b"\n")
            return s.recv(64).decode("ascii", "replace").strip() or "ok"
    except OSError:
        return None


def running() -> bool:
    return send("ping") == "pong"


def _bind() -> Optional[socket.socket]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # No SO_REUSEADDR: on Windows it would let a second SAM bind the same port.
    try:
        srv.bind((HOST, PORT))
    except OSError:
        srv.close()
        return None
    srv.listen(4)
    return srv


def serve(handler: Callable[[str], str], wait: float = 0.0,
          log: Callable[[str], None] = print) -> bool:
    """Start listening on a daemon thread. `wait` > 0 keeps trying that long —
    after a restart the old SAM may still hold the port for a few seconds.
    Returns True when listening (or still trying)."""
    srv = _bind()
    if srv is None and wait <= 0:
        return False

    def loop(srv=srv):
        deadline = time.monotonic() + wait
        while srv is None and time.monotonic() < deadline:
            time.sleep(0.5)
            srv = _bind()
        if srv is None:
            log("SYS: the desktop ON/OFF control could not start (port busy).")
            return
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2.0)
                    cmd = conn.recv(64).decode("ascii", "replace").strip().lower()
                    reply = handler(cmd) if cmd in COMMANDS else "unknown"
                    conn.sendall((reply or "ok").encode("ascii", "replace"))
                except Exception as e:
                    log(f"SYS: control command failed: {e}")

    threading.Thread(target=loop, daemon=True, name="sam-instance").start()
    return True
