"""
core/boot_guard.py — if a code change SAM made to itself stops SAM from
starting, undo it and start again. Standard library only, on purpose: it must
work when the rest of SAM is broken.

    arm(previous, current)   self_update, right after applying a change
    healthy()                main.py, once SAM has been up for a while
    check_on_start()         main.py, first thing: the last start never became
                             healthy -> revert before anything else is imported
    python -m core.boot_guard
                             what restart() runs after a self-applied change:
                             starts main.py, and if it dies within GRACE seconds
                             reverts the change and starts it once more

The revert is a normal `git revert` of the self-update commit(s), so nothing
is lost and the attempt stays in the history.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GRACE = 90          # seconds a fresh start must survive


def _guard(root: Path) -> Path:
    return root / "memory" / "boot_guard.json"


def _log(root: Path, text: str) -> None:
    try:
        with open(root / "memory" / "boot_guard.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
    except Exception:
        pass
    print(f"[BootGuard] {text}", flush=True)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def arm(previous: str, current: str, root: Path = ROOT) -> None:
    path = _guard(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"previous": previous, "current": current, "boots": 0,
                                "armed": time.time()}), encoding="utf-8")


def armed(root: Path = ROOT) -> dict | None:
    try:
        return json.loads(_guard(root).read_text(encoding="utf-8"))
    except Exception:
        return None


def healthy(root: Path = ROOT) -> None:
    if _guard(root).exists():
        _guard(root).unlink(missing_ok=True)
        _log(root, "SAM started fine after its code change — guard cleared.")


def recover(root: Path = ROOT, why: str = "") -> str:
    """Revert the guarded change. '' when nothing was armed."""
    g = armed(root)
    if not g:
        return ""
    prev, cur = g.get("previous", ""), g.get("current", "")
    _guard(root).unlink(missing_ok=True)
    if not prev or not cur:
        return ""
    r = _git(root, "revert", "--no-edit", f"{prev}..{cur}")
    if r.returncode != 0:
        _git(root, "revert", "--abort")
        msg = f"could not revert {prev[:8]}..{cur[:8]}: {(r.stderr or r.stdout).strip()[:200]}"
    else:
        msg = f"reverted SAM's code change {prev[:8]}..{cur[:8]} ({why or 'SAM did not start'})"
    _log(root, msg)
    return msg


def check_on_start(root: Path = ROOT) -> str:
    """Count this start; if the previous start with this change never became
    healthy, revert now. Returns what was done ('' usually)."""
    g = armed(root)
    if not g:
        return ""
    g["boots"] = int(g.get("boots", 0)) + 1
    if g["boots"] >= 2:
        return recover(root, "the previous start with this change failed")
    _guard(root).write_text(json.dumps(g), encoding="utf-8")
    return ""


def supervise(root: Path = ROOT) -> int:
    """Run main.py; if it dies early while a change is guarded, revert and retry once."""
    for attempt in (1, 2):
        started = time.time()
        rc = subprocess.call([sys.executable, str(root / "main.py")], cwd=root)
        if rc == 0 or time.time() - started > GRACE or not armed(root):
            return rc
        _log(root, f"main.py exited with code {rc} after {time.time() - started:.0f} s.")
        recover(root, f"main.py exited with code {rc}")
    return rc


if __name__ == "__main__":
    sys.exit(supervise())
