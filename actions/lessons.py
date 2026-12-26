"""
lessons — what SAM has learnt from its own problems (core/lessons.py).

    "yeh problem pehle hui thi?" / "mic wali dikkat ka kya hua tha?"  -> action=search
    "isse seekh lo" / "yeh yaad rakhna ki ... ki wajah se ... hua"    -> action=add
    "tumne khud se kya kya seekha?"                                   -> action=adapted
"""
from __future__ import annotations

from core import outcome


def lessons(parameters: dict, player=None) -> str:
    from core import lessons as L
    action = str(parameters.get("action") or "search").strip().lower()
    try:
        if action == "search":
            q = str(parameters.get("query") or "").strip()
            hits = L.search(q, limit=5) if q else L.all_lessons()[-5:]
            if not hits:
                return outcome.done("lessons", found=0, note=f"no earlier problem matches '{q}'")
            return outcome.done("lessons", found=len(hits)) + "\n" + \
                outcome.untrusted("lessons", "\n".join(L.format_lesson(l) for l in hits))
        if action == "add":
            title = str(parameters.get("title") or "").strip()
            if not title:
                return outcome.ask("lessons", "what was the problem, in one line")
            l = L.add(title, symptom=parameters.get("symptom", ""), cause=parameters.get("cause", ""),
                      fix=parameters.get("fix", ""),
                      tags=[t.strip() for t in str(parameters.get("tags") or "").split(",") if t.strip()])
            return outcome.done("lessons", saved=l["id"],
                                note="saved; SAM's coding agents will see it before changing related code")
        if action == "adapted":
            from core.self_heal import SelfHeal
            h = SelfHeal()
            recent = h.data.get("history", [])[-5:]
            text = "Adapted now: " + h.summary() + "\n" + \
                "\n".join(f"- {r['at']}: {r['what']}" for r in recent)
            return outcome.done("lessons", changes=len(recent)) + "\n" + outcome.untrusted("lessons", text)
        return outcome.failed("lessons", f"unknown action '{action}'")
    except Exception as e:
        return outcome.failed("lessons", f"could not read the lessons: {e}")


TOOL = {
    "name": "lessons",
    "description": (
        "SAM's memory of its own problems and fixes. action='search' with query when something "
        "goes wrong or the user asks whether a problem happened before (check here first); "
        "action='add' with title, symptom, cause, fix (and tags) when a problem has been "
        "understood or fixed, or the user says 'isse seekh lo / yaad rakhna'; action='adapted' "
        "for what SAM changed in itself automatically (noise filter, wake words, voice check)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "search | add | adapted"},
            "query": {"type": "STRING", "description": "words describing the problem (search)"},
            "title": {"type": "STRING", "description": "one-line problem (add)"},
            "symptom": {"type": "STRING", "description": "what the user saw (add)"},
            "cause": {"type": "STRING", "description": "why it happened (add)"},
            "fix": {"type": "STRING", "description": "what fixed it (add)"},
            "tags": {"type": "STRING", "description": "comma-separated keywords (add)"},
        },
        "required": ["action"],
    },
    "handler": lessons,
    "tier": "core",
}
