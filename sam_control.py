"""
sam_control.py — what the desktop icons run.

    pythonw sam_control.py start    "SAM ON":  start SAM in the background,
                                    asleep until "Hey Sam, wake up" (if it
                                    is already running, bring it to the front)
    pythonw sam_control.py stop     "SAM OFF": close the running SAM properly

Standard library only, so the OFF icon answers at once instead of loading
SAM. `python setup_sam.py --shortcuts` puts both icons on the desktop.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core import instance  # noqa: E402


def _pythonw() -> str:
    w = Path(sys.executable).with_name("pythonw.exe")
    return str(w) if w.exists() else sys.executable


def start() -> str:
    if instance.send("show") is not None:
        return "SAM is already running."
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    env = dict(os.environ, SAM_BACKGROUND="1")
    subprocess.Popen([_pythonw(), str(ROOT / "main.py"), "--background"], cwd=str(ROOT),
                     env=env, creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)   # SAM writes its own log: memory/sam.log
    return "SAM is starting in the background."


def stop() -> str:
    reply = instance.send("quit")
    return "SAM is closing." if reply is not None else "SAM is not running."


if __name__ == "__main__":
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "start").lower()
    msg = {"start": start, "stop": stop}.get(cmd, lambda: f"unknown command '{cmd}'")()
    if sys.stdout is not None:
        print(msg)
