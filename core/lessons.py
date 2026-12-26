"""
core/lessons.py — what SAM has learnt from its own problems.

Two files, one list:
    knowledge/lessons.json   lessons that came with the code (in git)
    memory/lessons.json      lessons SAM learnt on this PC (local): from a fix
                             it made to itself, from the user saying "isse seekh
                             lo", or from core/self_heal applying a remedy

A lesson: id, title, symptom, cause, fix, files, tags; optionally `signal` +
`remedy` (applied automatically by core/self_heal when the signal is seen
again) and `seen` / `last_seen` (how often it came back).

Used by:
    * the coding agents (core/skill_engine, core/self_update): for_prompt()
      puts the lessons that match the task in front of them, so a fix is not
      made twice or undone;
    * the `lessons` tool: "yeh problem pehle hui thi?", "isse seekh lo";
    * core/self_heal: by_signal() finds the remedy for a symptom it detected.
Never raises.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILTIN_PATH = ROOT / "knowledge" / "lessons.json"
LEARNT_PATH = ROOT / "memory" / "lessons.json"
MAX_LEARNT = 300

_lock = threading.Lock()
_WORD = re.compile(r"\w+", re.UNICODE)


def _read(path: Path) -> list[dict]:
    try:
        return list(json.loads(path.read_text(encoding="utf-8")).get("lessons", []))
    except Exception:
        return []


def _write_learnt(items: list[dict]) -> None:
    LEARNT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEARNT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"lessons": items[-MAX_LEARNT:]}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, LEARNT_PATH)


def all_lessons() -> list[dict]:
    """Built-in lessons, with what was learnt locally merged in (same id: the
    local copy's counters win; new ids are appended)."""
    with _lock:
        built, learnt = _read(BUILTIN_PATH), _read(LEARNT_PATH)
    by_id = {l.get("id"): dict(l, source="built-in") for l in built}
    for l in learnt:
        lid = l.get("id")
        by_id[lid] = {**by_id.get(lid, {}), **l, "source": by_id.get(lid, {}).get("source", "learnt")}
    return list(by_id.values())


def _text(l: dict) -> str:
    return " ".join(str(l.get(k, "")) for k in ("title", "symptom", "cause", "fix")) + " " + \
        " ".join(l.get("tags", []) or []) + " " + " ".join(l.get("files", []) or [])


def search(query: str, limit: int = 5) -> list[dict]:
    words = {w.lower() for w in _WORD.findall(query or "") if len(w) > 2}
    if not words:
        return []
    scored = []
    for l in all_lessons():
        toks = set(_WORD.findall(_text(l).lower()))
        score = len(words & toks)
        if score:
            scored.append((score + 0.01 * int(l.get("seen", 0) or 0), l))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [l for _, l in scored[:limit]]


def by_signal(signal: str) -> dict | None:
    return next((l for l in all_lessons() if l.get("signal") == signal), None)


def _slug(text: str) -> str:
    s = "-".join(_WORD.findall((text or "").lower()))[:60].strip("-")
    return s or f"lesson-{int(time.time())}"


def add(title: str, symptom: str = "", cause: str = "", fix: str = "",
        files: list[str] | None = None, tags: list[str] | None = None,
        lesson_id: str = "") -> dict:
    """Record a new lesson (or update the one with this id). Local file only."""
    lesson = {"id": lesson_id or _slug(title), "title": str(title).strip()[:160],
              "symptom": str(symptom).strip()[:400], "cause": str(cause).strip()[:400],
              "fix": str(fix).strip()[:600], "files": list(files or [])[:10],
              "tags": [str(t).lower() for t in (tags or [])][:10],
              "learnt": time.strftime("%Y-%m-%d %H:%M")}
    try:
        with _lock:
            items = [l for l in _read(LEARNT_PATH) if l.get("id") != lesson["id"]]
            items.append(lesson)
            _write_learnt(items)
    except Exception as e:
        print(f"[Lessons] could not save: {e}")
    return lesson


def seen(lesson_id: str, note: str = "") -> int:
    """The problem behind this lesson came back (and its remedy ran). Returns
    how many times it has been seen."""
    try:
        with _lock:
            items = _read(LEARNT_PATH)
            cur = next((l for l in items if l.get("id") == lesson_id), None)
            if cur is None:
                cur = {"id": lesson_id}
                items.append(cur)
            cur["seen"] = int(cur.get("seen", 0) or 0) + 1
            cur["last_seen"] = time.strftime("%Y-%m-%d %H:%M")
            if note:
                cur["last_note"] = str(note)[:300]
            _write_learnt(items)
            return cur["seen"]
    except Exception as e:
        print(f"[Lessons] could not update: {e}")
        return 0


def format_lesson(l: dict) -> str:
    out = f"- {l.get('title', l.get('id'))}"
    for k in ("symptom", "cause", "fix"):
        if l.get(k):
            out += f"\n    {k}: {l[k]}"
    if l.get("files"):
        out += f"\n    files: {', '.join(l['files'])}"
    if l.get("seen"):
        out += f"\n    seen again {l['seen']}x (last {l.get('last_seen', '?')})"
    return out


def for_prompt(task: str, limit: int = 5) -> str:
    """The lessons that match a coding task, as a block for the coding agent.
    Empty string when none match."""
    hits = search(task, limit=limit)
    if not hits:
        return ""
    return ("Lessons from earlier problems in this project — do not undo these fixes, "
            "and reuse what worked:\n" + "\n".join(format_lesson(l) for l in hits) + "\n")
