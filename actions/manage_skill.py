"""
manage_skill — the skills SAM wrote for itself (sam_skills/).

    "meri skills dikhao"                         -> action=list
    "dice skill mein galti hai, theek karo"      -> action=fix
    "dice skill ko GitHub par push karo"         -> action=push   (name='all' for every skill)
    "dice skill hata do"                         -> action=remove

All of it runs without CONFIRM: the owner pre-authorised work on SAM's own
skills. The work is core/skill_engine.
"""
from __future__ import annotations

import threading

from core import outcome


def manage_skill(parameters: dict, player=None) -> str:
    from core import skill_engine as se

    params = parameters or {}
    action = str(params.get("action") or "list").strip().lower()
    name = str(params.get("name") or "").strip().lower().replace(" ", "_")
    try:
        if action == "list":
            skills = se.list_skills()
            if not skills:
                return outcome.done("manage_skill", skills="none yet")
            text = "\n".join(f"- {s['name']}: {s['state']}" for s in skills)
            if player:
                try:
                    player.show_content("SAM's skills", text)
                except Exception:
                    pass
            return outcome.done("manage_skill", skills="; ".join(
                f"{s['name']} ({s['state']})" for s in skills))

        if action == "push":
            return outcome.done("manage_skill", result=se.publish(name or "all"))

        if not name:
            return outcome.ask("manage_skill", "which skill (its name)")

        if action == "fix":
            problem = " ".join(str(params.get("problem") or "").split()) or \
                "The user says it does not work correctly. Find and fix the bug."
            threading.Thread(target=se.repair, args=(name, f"Reported by the user: {problem}"),
                             daemon=True, name=f"fix-{name}").start()
            return outcome.started("manage_skill", fixing=name,
                                   next="SAM will say when it is fixed and live again")

        if action == "remove":
            return outcome.done("manage_skill", result=se.remove(name))

        return outcome.failed("manage_skill", f"unknown action '{action}'")
    except Exception as e:
        return outcome.failed("manage_skill", f"{type(e).__name__}: {str(e)[:200]}")


TOOL = {
    "name": "manage_skill",
    "description": (
        "Manage the skills SAM wrote for itself (folder sam_skills). action='list' shows "
        "them and whether each is on GitHub; 'fix' repairs one (name + problem = what is "
        "wrong, in the user's words translated to English) — SAM debugs, tests and reloads "
        "it by itself; 'push' commits and pushes a skill to GitHub (name, or 'all'); "
        "'remove' deletes a skill (a backup is kept). Only when the user asks directly; "
        "no confirmation needed."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "list | fix | push | remove"},
            "name": {"type": "STRING", "description": "The skill's name, e.g. randomizer"},
            "problem": {"type": "STRING", "description": "For fix: what is wrong"},
        },
        "required": ["action"],
    },
    "handler": manage_skill,
    "tier": "core",
}
