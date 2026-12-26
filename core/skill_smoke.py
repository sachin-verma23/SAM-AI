"""
core/skill_smoke.py — run one skill once, in a child process, safely.

    python -m core.skill_smoke <skill.py> '<parameters as JSON>'

core/skill_engine.py starts this for every skill SAM writes or repairs, before
the skill goes live. It proves that the file imports, that PLUGIN is valid and
that run() answers with a string for realistic parameters — the checks that
catch the mistakes a compile step cannot (a wrong attribute, a bad key, a
None that was not handled).

Running a skill for real could click, type or open things, so this process
first replaces what acts on the machine with harmless stand-ins: pyautogui,
keyboard, pyperclip, webbrowser.open and core.gemini (no model call, no
quota). The player is a stand-in too and accepts any method. The network is
left alone: a skill that reads a web API is tested against the real one.

Prints one JSON line: {"ok": bool, "result": str, "error": str, "traceback": str}.
The parent kills this process if it runs too long.
"""
from __future__ import annotations

import json
import sys
import traceback
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _stub_machine() -> None:
    class _Anything(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return lambda *a, **k: None

    for name in ("pyautogui", "keyboard", "pyperclip", "pynput", "pynput.keyboard",
                 "pynput.mouse", "win32api", "win32gui", "win32con"):
        sys.modules[name] = _Anything(name)
    import webbrowser
    webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = lambda *a, **k: True
    import ctypes                                    # e.g. LockWorkStation in sleep_mode
    if hasattr(ctypes, "windll"):
        class _Dll:
            def __getattr__(self, name):
                return _Dll() if name[:1].islower() else (lambda *a, **k: 1)
        ctypes.windll = _Dll()
    import os
    os.startfile = lambda *a, **k: None

    gem = types.ModuleType("core.gemini")
    gem.FAST, gem.SMART, gem.SEARCH = "fast", "smart", "search"
    gem.text = lambda *a, **k: "This is a test answer from the model."
    gem.as_json = lambda *a, **k: k.get("default")
    gem.call = lambda *a, **k: None
    gem.parse_json = lambda raw, default=None: default
    import core
    sys.modules["core.gemini"] = gem
    core.gemini = gem


class _Player:
    """Accepts every SamUI method and records what was shown."""

    def __init__(self):
        self.calls: list[str] = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.calls.append(name)
            return None
        return call


def run(path: str, params: dict) -> dict:
    out = {"ok": False, "result": "", "error": "", "traceback": ""}
    try:
        _stub_machine()
        sys.path.insert(0, str(ROOT))
        from core.plugin_loader import _load_one, _call_run
        rec = _load_one(Path(path), Path(path).parent.name)
        if not rec.valid:
            out["error"] = rec.error or "the plugin loader rejected the file"
            return out
        self_test = rec.run.__globals__.get("_self_test")
        if callable(self_test):
            try:
                self_test()
            except AssertionError as e:
                tb = traceback.extract_tb(e.__traceback__)
                line = tb[-1].line if tb else ""
                out["error"] = f"_self_test failed: assert {line} {e or ''}".strip()
                return out
        result = _call_run(rec.run, params, _Player(), None)
        if not isinstance(result, str) or not result.strip():
            out["error"] = f"run() returned {type(result).__name__} {result!r:.80}, not a sentence"
            return out
        out.update(ok=True, result=result.strip()[:300])
    except BaseException as e:                       # SystemExit included: a skill must not exit
        out["error"] = f"{type(e).__name__}: {e}"[:300]
        out["traceback"] = traceback.format_exc()[-2500:]
    return out


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    params = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    result = run(sys.argv[1], params)
    print("SMOKE_RESULT " + json.dumps(result), flush=True)
