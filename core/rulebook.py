"""
SAM's rulebook — standing rules the owner gives by voice ("yeh rule bana do:
hamesha ... karna"), kept in rulebook/sam_rules.json and put into the system
prompt of every session as [OWNER'S RULES], so SAM follows them from then on,
across restarts.

The first version (a skill SAM wrote for itself, 2026-12-26) saved rules to
this file but nothing ever read it — SAM said "I will follow it from now on"
and could not. Its own test also wrote "Always call the user 'Commander'" into
the real file. Here: one module that reads and writes the file by absolute
path, and a test-run guard (SAM_SKILL_SMOKE) that sends any write from a skill
check to a temporary file instead.

Rules shape behaviour (how to talk, what to prefer). They cannot switch off a
confirmation — those are settings (core/policy) — and the prompt says so.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "rulebook" / "sam_rules.json"
MAX_RULES = 50
MAX_LEN = 300
_lock = threading.Lock()


def _path() -> Path:
    """The rulebook — or a throw-away copy while a skill is being test-run."""
    if os.environ.get("SAM_SKILL_SMOKE"):
        return Path(tempfile.gettempdir()) / "sam_rules_smoke.json"
    return PATH


def _norm(item) -> dict | None:
    if isinstance(item, str):
        item = {"rule": item}
    if not isinstance(item, dict):
        return None
    text = " ".join(str(item.get("rule") or "").split())[:MAX_LEN]
    if not text:
        return None
    return {"rule": text, "added": str(item.get("added") or "")}


def load() -> list[dict]:
    """[{rule, added}] — old plain-string files are read too. Never raises."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [r for r in (_norm(x) for x in data) if r]


def _save(rules: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rules[:MAX_RULES], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def add(text: str) -> tuple[bool, str]:
    """(added?, message). The same rule twice is kept once."""
    r = _norm({"rule": text, "added": time.strftime("%Y-%m-%d")})
    if r is None:
        return False, "the rule is empty"
    with _lock:
        rules = load()
        if any(x["rule"].lower() == r["rule"].lower() for x in rules):
            return False, "this rule is already in the rulebook"
        if len(rules) >= MAX_RULES:
            return False, f"the rulebook is full ({MAX_RULES} rules) — remove one first"
        rules.append(r)
        _save(rules)
    return True, f"rule {len(rules)} saved"


def remove(which: str) -> tuple[bool, str]:
    """Remove by number ("2") or by words the rule contains."""
    which = (which or "").strip()
    with _lock:
        rules = load()
        idx = None
        if which.isdigit() and 1 <= int(which) <= len(rules):
            idx = int(which) - 1
        elif which:
            hits = [i for i, r in enumerate(rules) if which.lower() in r["rule"].lower()]
            if len(hits) > 1:
                return False, f"{len(hits)} rules match '{which}' — say its number"
            idx = hits[0] if hits else None
        if idx is None:
            return False, f"no rule matches '{which}'"
        gone = rules.pop(idx)
        _save(rules)
    return True, f"removed: {gone['rule']}"


def for_prompt() -> str:
    rules = load()
    if not rules:
        return ""
    lines = "\n".join(f"{i}. {r['rule']}" for i, r in enumerate(rules, 1))
    return ("[OWNER'S RULES — set by the owner with the rulebook; follow them in every reply "
            "and action, unless one would break safety or a confirmation the app asks for]\n"
            + lines + "\n")
