"""
core/skill_engine.py — SAM writes, tests, repairs and publishes its own skills.

    "SAM, ek nayi skill banao jo …"        -> create()   (actions/create_skill.py)
    "is skill mein galti hai, theek karo"   -> repair()   (actions/manage_skill.py)
    a skill crashes while being used        -> on_crash() -> repair(), on its own
    "is skill ko GitHub par push karo"      -> publish()
    "ye skill hata do"                      -> remove()

WHERE SKILLS LIVE
    sam_skills/<name>.py — one file per skill. A skill is live the moment it
    passes its checks: the plugin registry loads it in place and the
    conversation is rebuilt with context kept, so SAM can use it at once.
    Git is not involved until the owner says "push": a skill works whether it
    is on GitHub or not.

HOW A SKILL IS WRITTEN (fast, and checked before it is used)
    1. ONE model call (gemini SMART) with the rules, the template and the
       names already taken.
    2. Checks, cheapest first, each with a precise error:
         compile -> no Qt, nothing destructive (_FORBIDDEN) -> pyflakes
         (undefined names, broken imports) -> a real run in a child process
         (core/skill_smoke.py: machine actions stubbed) with parameters built
         from the skill's own schema.
    3. A failed check goes back to the model WITH the error and the code, and
       it fixes its own mistake. Up to ATTEMPTS rounds; the first version that
       passes is the one that goes live. Nothing half-done is ever left behind.

SELF-REPAIR (no permission needed — the owner granted it)
    A skill whose run() raises is repaired in the background with the
    traceback and the parameters that broke it, through the same checks; the
    repaired version must also pass a run with those parameters. The old file
    is kept in .sam_backup/skills/ and restored if no repair passes. At most
    REPAIRS_PER_HOUR automatic repairs per skill, so a broken environment
    (no internet) cannot loop.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "sam_skills"
BACKUP_DIR = ROOT / ".sam_backup" / "skills"
ATTEMPTS = 3
SMOKE_TIMEOUT = 25
REPAIRS_PER_HOUR = 3
COMMIT_PREFIX = "SAM skill: "

_RULES = """Rules for the file (they come from the project's AGENTS.md):
- One Python file. Standard library + packages SAM already has only:
  requests, httpx, bs4, numpy, psutil, pyautogui, pyperclip, PIL (pillow).
- Module-level PLUGIN = {"name": ..., "description": ..., "parameters": {"type": "OBJECT",
  "properties": {...}, "required": [...]}}. Schema types are upper-case:
  "STRING", "INTEGER", "NUMBER", "BOOLEAN". The description says WHEN to use the skill.
- def run(parameters: dict, player=None, session_memory=None) -> str
- run() returns ONE short spoken sentence or two, in English (SAM translates).
- parameters may be None or miss keys; numbers arrive as 20, 20.0 or "20" — coerce
  with int(float(x)) inside a small try. Validate input; say what is missing.
- Errors: catch only the specific errors you expect (requests.RequestException,
  ValueError, KeyError for user input) and return a sentence. Do NOT wrap the whole
  of run() in `except Exception`: an unexpected error must propagate — SAM's host
  catches it, tells the user, and repairs this skill automatically.
- Returns within ~5 seconds. Slow work goes on a threading.Thread(daemon=True) and
  reports through player when done.
- player may be None. Its methods (thread-safe): player.write_log(text),
  player.show_content(title, text), player.show_quiz(topic, questions),
  player.show_video(path_or_url, title), player.request_say(instruction).
- NEVER import PyQt6 or create windows.
- To ask an AI model: from core import gemini; reply = gemini.text(prompt, tier=gemini.FAST)
  — it may return "" or None; handle that.
- Real data only: never invent sample, placeholder or fake data. If the data the
  skill needs is not available, say so.
- Nothing destructive: no deleting files, no shell commands (subprocess, os.system),
  no ctypes, no registry, no shutdown, no sys.exit.
- PLUGIN name: lowercase_snake_case, starts with a letter, max 40 chars, and NOT one
  of the names already taken (listed below).
- Simplest correct code: no classes unless needed, no unused imports, no comments
  explaining the obvious.
- Include `def _self_test() -> None:` with 2-4 `assert` checks that call run() (or
  your helpers) with fixed inputs and check the ANSWER is right, e.g.
  `assert "5 days" in run({"date": "..."})`. No network, no randomness in what you
  assert. It runs before the skill goes live; a failing assert is sent back to you."""

_FORBIDDEN = (
    (r"\bsubprocess\b|\bos\.system\b|\bos\.popen\b|\bos\.exec\w*\b|\bos\.spawn\w*\b",
     "it runs a shell command"),
    (r"\bctypes\b|\bwin32api\b|\bwin32con\b", "it calls native Windows code"),
    (r"\bwinreg\b|\b_winreg\b", "it changes the Windows registry"),
    (r"\bshutil\.rmtree\b|\bos\.remove\b|\bos\.unlink\b|\bos\.rmdir\b|\bsend2trash\b|\.unlink\(",
     "it deletes files"),
    (r"\bsys\.exit\b|\bos\._exit\b|\bos\.kill\b", "it can kill SAM"),
    (r"\bformat\s+[a-z]:|\bshutdown\s+/s\b", "it can wipe or shut down the PC"),
    (r"\bfrom\s+PyQt6\b|\bimport\s+PyQt6\b", "it touches the user interface directly (Qt)"),
)

_job_lock = threading.Lock()
_repairing: set[str] = set()
_repair_times: dict[str, list[float]] = {}
_host: dict = {"registry": None, "on_live": None, "say": None, "log": print}


# ── wiring (main.py) ─────────────────────────────────────────────────────────

def bind(registry=None, on_live: Optional[Callable[[], None]] = None,
         say: Optional[Callable[[str], None]] = None, log: Callable[[str], None] = print) -> None:
    """registry = the PluginRegistry; on_live = rebuild the conversation so the
    model sees the changed tool list; say = speak through the model."""
    _host.update(registry=registry, on_live=on_live, say=say, log=log or print)
    if registry is not None:
        registry.on_crash = on_crash


def _log(msg: str) -> None:
    try:
        (_host["log"] or print)(msg)
    except Exception:
        print(msg)


def _say(msg: str) -> None:
    fn = _host.get("say")
    if fn:
        try:
            fn(msg)
        except Exception as e:
            print(f"[Skills] could not speak: {e}")


def _go_live() -> None:
    fn = _host.get("on_live")
    if fn:
        try:
            fn()
        except Exception as e:
            _log(f"SYS: skill loaded, but the conversation could not be refreshed: {e}")


# ── writing ──────────────────────────────────────────────────────────────────

def _template() -> str:
    try:
        return (ROOT / "plugins" / "_template.py").read_text(encoding="utf-8")
    except Exception:
        return ""


def extract_code(reply: str) -> str:
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", reply or "", re.S)
    return (m.group(1) if m else reply or "").strip() + "\n"


def plugin_name(code: str) -> str:
    m = re.search(r'["\']name["\']\s*:\s*["\']([a-z][a-z0-9_]{1,39})["\']', code or "")
    return m.group(1) if m else ""


def taken_names() -> set[str]:
    reg = _host.get("registry")
    names = set(getattr(reg, "_core_names", set()) or set())
    if reg is not None:
        names |= {r["name"] for r in reg.list_for_ui()}
    return names


def _ask_model(prompt: str) -> str:
    from core import gemini
    reply = gemini.text(prompt, tier=gemini.SMART, timeout_ms=120_000)
    if not reply:
        raise RuntimeError("the coding model did not answer (no internet or no quota)")
    return extract_code(reply)


def _lessons_for(text: str) -> str:
    try:
        from core import lessons
        return lessons.for_prompt(text, limit=3)
    except Exception:
        return ""


def _write_prompt(instruction: str, taken: set[str]) -> str:
    return (
        "Write a NEW skill (plugin) for SAM, a Windows voice assistant.\n"
        f"What the user asked for: {instruction}\n\n{_RULES}\n{_lessons_for(instruction)}"
        f"Names already taken: {', '.join(sorted(taken)) or 'none'}\n\n"
        "The template every skill follows:\n```python\n"
        f"{_template()}\n```\n"
        "Reply with ONLY the complete Python file in one ```python block."
    )


def _fix_prompt(goal: str, code: str, problem: str, taken: set[str]) -> str:
    return (
        "You are fixing a skill (plugin) for SAM, a Windows voice assistant.\n"
        f"What the skill must do: {goal}\n\n"
        f"The current code:\n```python\n{code}\n```\n\n"
        f"The problem to fix (exact error):\n{problem[:3000]}\n\n{_RULES}\n"
        f"{_lessons_for(goal + ' ' + problem[:300])}"
        f"Names already taken by OTHER tools: {', '.join(sorted(taken)) or 'none'}\n\n"
        "Find the cause, fix it with the smallest correct change, keep everything that "
        "works. Reply with ONLY the complete fixed Python file in one ```python block."
    )


# ── checking ─────────────────────────────────────────────────────────────────

def _uses(code: str) -> set[str]:
    body = "\n".join(l for l in (code or "").splitlines() if not l.lstrip().startswith("#"))
    return {why for pattern, why in _FORBIDDEN if re.search(pattern, body)}


def safety_problem(code: str, allow: frozenset = frozenset()) -> str:
    """'' when nothing forbidden is in the code (comments are ignored). `allow`:
    reasons already present in a skill being repaired (sleep_mode's ctypes) —
    a repair may keep what the owner already accepted, never add more."""
    body = "\n".join(l for l in (code or "").splitlines() if not l.lstrip().startswith("#"))
    for pattern, why in _FORBIDDEN:
        if why not in allow and re.search(pattern, body):
            return f"it is not safe — {why}"
    return ""


def lint_problem(code: str, filename: str = "skill.py") -> str:
    """Undefined names and broken imports, via pyflakes ('' when clean or unavailable)."""
    try:
        from pyflakes import api, reporter
    except ImportError:
        return ""
    import io
    out, err = io.StringIO(), io.StringIO()
    api.check(code, filename, reporter.Reporter(out, err))
    bad = [l for l in (out.getvalue() + err.getvalue()).splitlines()
           if l.strip() and not re.search(r"imported but unused|redefinition of unused|"
                                          r"is assigned to but never used|f-string is missing", l)]
    return "; ".join(bad[:6])


def sample_parameters(schema: dict) -> dict:
    """Realistic parameters from the skill's own schema, for the test run."""
    out = {}
    props = (schema or {}).get("properties") or {}
    for key, spec in props.items():
        t = str((spec or {}).get("type", "STRING")).upper()
        enum = (spec or {}).get("enum")
        if enum:
            out[key] = enum[0]
        elif t == "INTEGER":
            out[key] = 3
        elif t == "NUMBER":
            out[key] = 3.0
        elif t == "BOOLEAN":
            out[key] = True
        elif t == "ARRAY":
            out[key] = ["test"]
        elif t == "OBJECT":
            out[key] = {}
        else:
            out[key] = _sample_text(key, (spec or {}).get("description", ""))
    return out


def _sample_text(key: str, description: str) -> str:
    k = f"{key} {description}".lower()
    for words, value in ((("city", "place", "location"), "Delhi"),
                         (("url", "link"), "https://example.com"),
                         (("email",), "test@example.com"),
                         (("date",), time.strftime("%Y-%m-%d")),
                         (("time",), "10:30"),
                         (("language", "lang"), "Hindi"),
                         (("number", "count", "amount"), "3")):
        if any(w in k for w in words):
            return value
    return "test"


def smoke(path: Path, params: dict) -> str:
    """Run the skill once in a child process. '' when it answered, otherwise why not."""
    try:
        # A test run must not change the owner's files: it runs in a temporary
        # folder, and SAM_SKILL_SMOKE sends core modules' writes to temp copies
        # (a skill's test once wrote "call the user Commander" into the real
        # rulebook).
        import tempfile
        sandbox = tempfile.mkdtemp(prefix="sam_skill_smoke_")
        env = {**os.environ, "SAM_SKILL_SMOKE": "1",
               "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        r = subprocess.run([sys.executable, "-m", "core.skill_smoke", str(path),
                            json.dumps(params)], cwd=sandbox, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=SMOKE_TIMEOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return (f"run() did not return within {SMOKE_TIMEOUT} s — slow work must go on a "
                f"background thread")
    line = next((l for l in r.stdout.splitlines() if l.startswith("SMOKE_RESULT ")), "")
    if not line:
        return f"the test run crashed: {(r.stderr or r.stdout).strip()[-800:]}"
    res = json.loads(line[len("SMOKE_RESULT "):])
    if res.get("ok"):
        return ""
    return (res.get("error") or "the test run failed") + (
        f"\n{res['traceback']}" if res.get("traceback") else "")


def check(code: str, path: Path, extra_params: Optional[dict] = None,
          keep_name: str = "", allow: frozenset = frozenset()) -> tuple[str, str]:
    """(name, '') when the code is ready to go live, otherwise (name, problem).
    The code is written to `path` for the test run; the caller decides what to keep."""
    try:
        compile(code, path.name, "exec")
    except SyntaxError as e:
        return "", f"SyntaxError on line {e.lineno}: {e.msg}"
    name = plugin_name(code)
    if not name:
        return "", "PLUGIN['name'] is missing or not lowercase_snake_case"
    if keep_name and name != keep_name:
        return name, f"the PLUGIN name must stay '{keep_name}'"
    if not keep_name and name in taken_names():
        return name, f"the name '{name}' is already taken — choose another"
    problem = safety_problem(code, allow) or lint_problem(code, path.name)
    if problem:
        return name, problem
    path.write_text(code, encoding="utf-8")
    from core.plugin_loader import _load_one
    rec = _load_one(path, path.parent.name)
    if not rec.valid:
        return name, rec.error or "the plugin loader rejected it"
    runs = [sample_parameters(rec.parameters)]
    if extra_params is not None:
        runs.insert(0, extra_params)
    for params in runs:
        problem = smoke(path, params)
        if problem:
            return name, f"with parameters {json.dumps(params)[:200]}: {problem}"
    return name, ""


# ── the jobs ─────────────────────────────────────────────────────────────────

def _build(goal: str, first_code: str = "", first_problem: str = "", keep_name: str = "",
           extra_params: Optional[dict] = None,
           allow: frozenset = frozenset()) -> tuple[str, str, str]:
    """Write (or fix) until the checks pass. (name, code, '') or ('', '', why not)."""
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    scratch = SKILLS_DIR / f"_draft_{int(time.time() * 1000)}.py"
    code, problem, name = first_code, first_problem, keep_name
    others = taken_names() - ({keep_name} if keep_name else set())
    try:
        for attempt in range(1, ATTEMPTS + 1):
            prompt = (_fix_prompt(goal, code, problem, others) if code
                      else _write_prompt(goal, others))
            code = _ask_model(prompt)
            name, problem = check(code, scratch, extra_params, keep_name, allow)
            if not problem:
                return name, code, ""
            _log(f"SKILL: attempt {attempt}/{ATTEMPTS} failed a check — {problem[:160]}")
        return "", "", problem
    finally:
        scratch.unlink(missing_ok=True)


def create(description: str) -> str:
    """Blocking: write a new skill and put it live. Returns what happened."""
    if not _job_lock.acquire(blocking=False):
        return "another skill is being written right now — try again in a moment"
    try:
        started = time.monotonic()
        _log(f"SKILL: writing — {description[:120]}")
        try:
            name, code, problem = _build(description)
        except Exception as e:
            problem, name = f"{type(e).__name__}: {e}", ""
        if problem:
            msg = f"the skill was NOT added: {problem[:300]}"
            _log(f"SKILL: {msg}")
            _say(f"[SKILL_FAILED] {msg}. Nothing was changed. Tell the user briefly, in "
                 f"their language, and offer to try again with more detail.")
            return msg
        path = SKILLS_DIR / f"{name}.py"
        path.write_text(code, encoding="utf-8")
        reg = _host.get("registry")
        why = reg.load(path) if reg is not None else ""
        if why:
            path.unlink(missing_ok=True)
            msg = f"the skill was NOT added: {why}"
            _say(f"[SKILL_FAILED] {msg}. Tell the user briefly.")
            return msg
        took = time.monotonic() - started
        _log(f"SKILL: '{name}' is live ({took:.0f} s) — sam_skills/{name}.py, not on GitHub yet.")
        _say(f"[SKILL_READY] The new skill '{name}' passed every check and is live now "
             f"(it took {took:.0f} s). Tell the user in one sentence what it does and that "
             f"they can use it right away; it is on this PC only until they say to push it.")
        _go_live()
        return f"added '{name}' (sam_skills/{name}.py)"
    finally:
        _job_lock.release()


def repair(name: str, problem: str, params: Optional[dict] = None, auto: bool = False) -> str:
    """Blocking: fix a skill in sam_skills/ from an error or a description."""
    path = SKILLS_DIR / f"{name}.py"
    if not path.exists():
        return f"there is no skill called '{name}' in sam_skills"
    if name in _repairing:
        return f"'{name}' is already being repaired"
    _repairing.add(name)
    try:
        old = path.read_text(encoding="utf-8")
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup = BACKUP_DIR / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.py"
        shutil.copyfile(path, backup)
        goal = _goal_from(old)
        _log(f"SKILL: repairing '{name}' — {problem.splitlines()[0][:140] if problem else ''}")
        try:
            _, code, why = _build(goal, first_code=old, first_problem=problem,
                                  keep_name=name, extra_params=params,
                                  allow=frozenset(_uses(old)))
        except Exception as e:
            code, why = "", f"{type(e).__name__}: {e}"
        if why:
            path.write_text(old, encoding="utf-8")       # the original stays live
            msg = f"could not repair '{name}': {why[:240]}"
            _log(f"SKILL: {msg} (backup: {backup.name})")
            _say(f"[SKILL_NOT_FIXED] {msg}. The skill is unchanged. Tell the user briefly.")
            return msg
        path.write_text(code, encoding="utf-8")
        reg = _host.get("registry")
        why = reg.load(path) if reg is not None else ""
        if why:
            path.write_text(old, encoding="utf-8")
            if reg is not None:
                reg.load(path)
            return f"could not reload '{name}': {why}"
        _log(f"SKILL: '{name}' repaired and live again (old version: {backup.name}).")
        try:
            from core import lessons
            first = (problem or "").strip().splitlines()
            lessons.add(f"Skill '{name}' failed: {first[-1][:100] if first else 'bug'}",
                        symptom=(problem or "")[:400], cause="bug in the skill's code",
                        fix="repaired by the skill engine (checked, smoke-run, live again)",
                        files=[f"sam_skills/{name}.py"], tags=["skill", name])
        except Exception:
            pass
        _say(f"[SKILL_FIXED] The skill '{name}' had a bug; SAM {'found and ' if auto else ''}"
             f"fixed it, tested it, and it works again. Tell the user in one short sentence"
             f"{' and, if they were waiting for its answer, offer to try again' if auto else ''}.")
        _go_live()
        return f"repaired '{name}'"
    finally:
        _repairing.discard(name)


def _goal_from(code: str) -> str:
    m = re.search(r'["\']description["\']\s*:\s*(\(?\s*["\'].*?["\']\s*\)?)\s*,', code, re.S)
    if m:
        return " ".join(re.findall(r'["\'](.*?)["\']', m.group(1), re.S))[:400]
    return "keep doing what the current code does, correctly"


def on_crash(name: str, exc: Exception, tb: str, params: dict) -> None:
    """A skill raised while being used: repair it in the background, rate-limited."""
    now = time.time()
    recent = [t for t in _repair_times.get(name, []) if now - t < 3600]
    if len(recent) >= REPAIRS_PER_HOUR or name in _repairing:
        _log(f"SKILL: '{name}' failed again; not repairing automatically right now.")
        return
    _repair_times[name] = recent + [now]
    threading.Thread(target=repair, args=(name, tb or f"{type(exc).__name__}: {exc}", params, True),
                     daemon=True, name=f"repair-{name}").start()


def remove(name: str) -> str:
    path = SKILLS_DIR / f"{name}.py"
    if not path.exists():
        return f"there is no skill called '{name}' in sam_skills"
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), BACKUP_DIR / f"{name}-removed-{time.strftime('%Y%m%d-%H%M%S')}.py")
    reg = _host.get("registry")
    if reg is not None:
        reg.unload(name)
    _go_live()
    return f"removed '{name}' (a copy is in .sam_backup/skills)"


# ── git ──────────────────────────────────────────────────────────────────────

def _git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300])
    return r.stdout.strip()


def list_skills() -> list[dict]:
    out = []
    try:
        ahead = set(_git("diff", "--name-only", "@{u}..HEAD", "--", "sam_skills", check=False).splitlines())
    except Exception:
        ahead = set()
    for path in sorted(SKILLS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        rel = f"sam_skills/{path.name}"
        st = _git("status", "--porcelain", "--", rel, check=False)[:2]
        state = ("new — only on this PC" if "?" in st else
                 "changed — only on this PC" if st.strip() else
                 "committed, not pushed" if rel in ahead else "on GitHub")
        out.append({"name": path.stem, "state": state})
    return out


def publish(name: str = "") -> str:
    """Commit one skill (or all of sam_skills when name is '' or 'all') and push."""
    if name and name != "all":
        rel = [f"sam_skills/{name}.py"]
        if not (ROOT / rel[0]).exists():
            return f"there is no skill called '{name}' in sam_skills"
        label = name
    else:
        rel = ["sam_skills"]
        label = "all skills"
    _git("add", "--", *rel)
    if _git("diff", "--cached", "--name-only", "--", *rel):
        _git("commit", "-q", "-m", f"{COMMIT_PREFIX}{label}", "--only", "--", *rel)
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    ahead = _git("rev-list", "--count", "@{u}..HEAD", check=False) or "?"
    try:
        _git("push", "origin", branch)
    except Exception as e:
        return f"committed {label}, but the push failed: {e}"
    extra = (f" (with {int(ahead) - 1} earlier local commit(s))"
             if ahead.isdigit() and int(ahead) > 1 else "")
    return f"pushed {label} to GitHub on {branch}{extra}"
