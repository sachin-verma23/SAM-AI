"""
Startup greeting: greet Sachin and show his REAL pending tasks — no news.

The opening briefing (memory/routines.json, routine "Opening briefing") is set
to news off with the extra step "call startup_sachin_tasks", so this runs after
every start. It can also be asked for directly ("mere pending kaam dikhao").

Pending tasks are read, never changed:
  - reminders still to come (routines with source "reminder", one-off, enabled)
  - background tasks that are queued, scheduled, running or waiting for quota
"""

import json
import time
from datetime import datetime
from pathlib import Path

PLUGIN = {
    "name": "startup_sachin_tasks",
    "description": (
        "Greets Sachin Verma and shows his real pending tasks (upcoming reminders and "
        "unfinished background tasks) on screen, without any news. Part of the opening "
        "briefing after a start; also use it when he asks what is pending."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {},
        "required": [],
    },
}

_BASE = Path(__file__).resolve().parent.parent
_ACTIVE = ("queued", "scheduled", "running", "waiting_quota")


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _reminders(now: float) -> list[str]:
    doc = _read(_BASE / "memory" / "routines.json") or {}
    out = []
    for r in doc.get("routines") or []:
        if not isinstance(r, dict) or not r.get("enabled", True) or r.get("source") != "reminder":
            continue
        at = float(r.get("next_ts") or ((r.get("trigger") or {}).get("rule") or {}).get("at_ts") or 0)
        if at and at > now:
            when = datetime.fromtimestamp(at).strftime("%d %b, %I:%M %p")
            out.append((at, f"{when} — {r.get('text') or r.get('name') or 'Reminder'}"))
    return [text for _, text in sorted(out)]


def _background_tasks() -> list[str]:
    folder = _BASE / "memory" / "tasks"
    out = []
    if folder.is_dir():
        for path in folder.glob("*.json"):
            if path.name.endswith(".turns.json"):
                continue
            t = _read(path)
            if isinstance(t, dict) and t.get("status") in _ACTIVE:
                out.append((t.get("created", 0), f"{t.get('title') or t.get('task', 'Task')[:60]} "
                                                 f"({t['status'].replace('_', ' ')})"))
    return [text for _, text in sorted(out)]


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        reminders = _reminders(time.time())
        tasks = _background_tasks()
        hour = datetime.now().hour
        part = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")

        lines = []
        if reminders:
            lines += ["Upcoming reminders:"] + [f"- {r}" for r in reminders]
        if tasks:
            lines += ([""] if lines else []) + ["Background tasks:"] + [f"- {t}" for t in tasks]
        body = "\n".join(lines) if lines else "Nothing pending right now."

        if player:
            try:
                player.show_content(f"{part}, Sachin", body)
                player.write_log(f"SAM: startup — {len(reminders)} reminder(s), "
                                 f"{len(tasks)} background task(s).")
            except Exception:
                pass

        count = len(reminders) + len(tasks)
        if not count:
            return f"{part} Sachin. You have nothing pending right now."
        return (f"{part} Sachin. You have {len(reminders)} upcoming reminder(s) and "
                f"{len(tasks)} background task(s); the list is on the screen.")
    except Exception as e:
        return f"I could not read your pending tasks: {e}"
