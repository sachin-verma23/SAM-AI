"""
core/self_update.py — SAM changes its own code when the owner asks, safely.

    "SAM, ek nayi setting banao jisse briefing band ho jaye"
    "SAM, apne andar ek naya feature jodo: ..."

THE FLOW (the owner granted permission: no CONFIRM; the checks are the gate)

    voice request, or a crash in one of SAM's own tools (auto_fix)
      → a new git branch sam-self/<time>; the working tree must be clean
        (sam_skills/ is ignored here — skills have their own engine)
      → the coding agent (actions/dev_agent._improve_folder) edits SAM's own
        folder, guided by AGENTS.md and the project profile in core/code_checks
      → checks: every changed .py compiles, `python -m tests.sam_tests` passes
          ✗ failed  → the exact failure goes back to the coding agent, which
                      fixes its own mistake (up to ATTEMPTS rounds); if it
                      still fails, everything is thrown away and SAM says why
          ✓ passed  → committed on the branch, fast-forwarded onto the
                      current branch, SAM restarts
      → core/boot_guard: if SAM then fails to start, the change is reverted
        and SAM starts again on its own

    "pichla code change wapas lo" → `git revert` of the last self-update
    commit, restart.

WHY IT IS STILL SAFE WITHOUT A BUTTON
    Every change is a branch, is tested, is one commit that a single revert
    undoes, and is watched through the next start. A request must come from
    the owner speaking directly — never from a web page or a document (the
    tool descriptions and the prompt say so).
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
BRANCH_PREFIX = "sam-self/"
COMMIT_PREFIX = "SAM self-update: "
TEST_TIMEOUT = 600
ATTEMPTS = 3                  # write → test → fix rounds before giving up
SKILLS = "sam_skills"         # managed by core/skill_engine, never by a self-update
# Never part of a self-update: SAM's skills, and the boot guard's own state.
_EXCLUDE = (f":(exclude){SKILLS}", ":(exclude)memory/boot_guard.json",
            ":(exclude)memory/boot_guard.log")
AUTO_FIX_COOLDOWN = 6 * 3600  # per tool
AUTO_FIX_PER_DAY = 3
_auto_fixes: dict[str, float] = {}

_lock = threading.Lock()
_state = {"status": "idle", "branch": "", "base": "", "instruction": "", "summary": ""}


# ── git helpers ──────────────────────────────────────────────────────────────

def git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def available() -> str:
    """'' when self-update can run here, otherwise why not."""
    try:
        git("rev-parse", "--is-inside-work-tree")
    except Exception:
        return "SAM's folder is not a git repository (git is needed to undo changes)"
    dirty = git("status", "--porcelain", "--", ".", *_EXCLUDE)
    if dirty:
        files = ", ".join(line[3:] for line in dirty.splitlines()[:5])
        return (f"there are uncommitted changes in SAM's folder ({files}) — commit or "
                f"discard them first, so a failed attempt cannot mix with them")
    return ""


def status() -> dict:
    with _lock:
        out = dict(_state)
    try:
        out["pending"] = [b.strip(" *") for b in
                          git("branch", "--list", BRANCH_PREFIX + "*").splitlines() if b.strip()]
        out["last_applied"] = git("log", "-1", "--format=%h %s", f"--grep=^{COMMIT_PREFIX}",
                                  check=False)
    except Exception:
        out["pending"], out["last_applied"] = [], ""
    return out


def _set(**kw) -> None:
    with _lock:
        _state.update(kw)


# ── checks ───────────────────────────────────────────────────────────────────

def _changed_files(base: str) -> list[str]:
    names = set(git("diff", "--name-only", base, "--", ".", *_EXCLUDE).splitlines())
    names |= set(git("ls-files", "--others", "--exclude-standard", "--", ".", *_EXCLUDE).splitlines())
    return sorted(n for n in names if n)


def _snapshot_skills() -> dict[str, bytes]:
    folder = ROOT / SKILLS
    return {p.name: p.read_bytes() for p in folder.glob("*.py")} if folder.is_dir() else {}


def _restore_skills(snap: dict[str, bytes]) -> None:
    """sam_skills/ exactly as it was before the job: git commands on the work
    branch must never touch the owner's skills, pushed or not."""
    folder = ROOT / SKILLS
    if not folder.is_dir() and not snap:
        return
    folder.mkdir(parents=True, exist_ok=True)
    for p in folder.glob("*.py"):
        if p.name not in snap:
            p.unlink()
    for name, data in snap.items():
        target = folder / name
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)


def verify(files: list[str]) -> str:
    """'' when the change compiles and the self-test passes, otherwise the problem."""
    for f in files:
        if f.endswith(".py") and (ROOT / f).exists():
            r = subprocess.run([sys.executable, "-m", "py_compile", f], cwd=ROOT,
                               capture_output=True, text=True)
            if r.returncode != 0:
                return f"{f} does not compile: {(r.stderr or '').strip()[-300:]}"
    try:
        r = subprocess.run([sys.executable, "-m", "tests.sam_tests"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=TEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "the self-test did not finish in time"
    if r.returncode != 0:
        fails = [l.strip() for l in r.stdout.splitlines() if "FAIL" in l][:5]
        return "the self-test failed: " + ("; ".join(fails) or r.stdout.strip()[-300:])
    return ""


# ── the job ──────────────────────────────────────────────────────────────────

def run_change(instruction: str, player=None,
               say: Callable[[str], None] = lambda m: None,
               log: Callable[[str], None] = print,
               ask_apply: Optional[Callable[[str, str, Callable[[], str]], str]] = None,
               restart: Callable[[], None] = lambda: None,
               improve: Optional[Callable[[Path, str, object], str]] = None) -> str:
    """The whole flow after CONFIRM #1. Blocking; call it on a worker thread.
    `improve` is the coding agent (injectable for tests)."""
    problem = available()
    if problem:
        say(f"[SELF_UPDATE] Could not start: {problem}.")
        return problem
    if improve is None:
        from actions import dev_agent

        def improve(folder, text, pl):
            if not dev_agent._job_lock.acquire(blocking=False):
                raise RuntimeError("the coding agent is busy with another job")
            try:
                dev_agent._new_job(folder, "self-update", text, pl, kind="improve")
                return dev_agent._improve_folder(folder, text, pl)
            finally:
                dev_agent._job_lock.release()

    base = git("rev-parse", "--abbrev-ref", "HEAD")
    branch = BRANCH_PREFIX + time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    _set(status="working", branch=branch, base=base, instruction=instruction, summary="")
    skills = _snapshot_skills()
    git("checkout", "-q", "-b", branch)
    log(f"SYS: Self-update started on branch {branch}.")

    def discard(reason: str) -> str:
        git("reset", "-q", "--hard", check=False)
        git("clean", "-q", "-fd", "-e", f"{SKILLS}/", check=False)
        git("checkout", "-q", base, check=False)
        git("branch", "-q", "-D", branch, check=False)
        _restore_skills(skills)
        _set(status="idle", branch="")
        log(f"SYS: Self-update discarded — {reason}")
        say(f"[SELF_UPDATE] The code change was NOT applied: {reason}. Everything is "
            f"back as it was. Tell the user briefly, in their language.")
        return reason

    # What SAM learnt from earlier problems goes to the agent first, so a fix
    # is not made twice or undone (core/lessons, knowledge/lessons.json).
    try:
        from core import lessons as _lessons
        known = _lessons.for_prompt(instruction)
    except Exception:
        _lessons, known = None, ""
    task, summary, problem, files = (f"{instruction}\n\n{known}" if known else instruction), "", "", []
    for attempt in range(1, ATTEMPTS + 1):
        try:
            summary = improve(ROOT, task, player) or summary
        except Exception as e:
            return discard(f"the coding agent failed ({type(e).__name__}: {str(e)[:160]})")
        files = _changed_files(base)
        if not files:
            return discard("the coding agent did not change anything")
        _set(status="testing", summary=summary)
        log(f"SYS: Self-update: testing {len(files)} changed file(s) (attempt {attempt}/{ATTEMPTS})…")
        problem = verify(files)
        if not problem:
            break
        log(f"SYS: Self-update attempt {attempt} failed — {problem[:160]}")
        # Self-debug: the exact failure goes back to the agent, on top of its
        # own work, instead of starting over.
        task = (f"{instruction}\n\n{known}\nYour previous attempt does not pass the checks yet. "
                f"Exact failure:\n{problem}\nFind the cause and fix it; keep what already works.")
    if problem:
        return discard(problem)

    git("add", "-A", "--", ".", *_EXCLUDE)
    git("commit", "-q", "-m", f"{COMMIT_PREFIX}{instruction[:60]}",
        "-m", f"Instruction: {instruction}\n\n{summary[:1500]}")
    git("checkout", "-q", base)
    _restore_skills(skills)
    _set(status="waiting for confirmation")
    if _lessons is not None:           # remember what was fixed and how
        try:
            _lessons.add(instruction.splitlines()[0][:150], symptom=instruction[:400],
                         fix=summary[:600], files=files, tags=["self-update"])
        except Exception:
            pass
    short = ", ".join(files[:6]) + (" …" if len(files) > 6 else "")

    def apply() -> str:
        return apply_branch(branch, restart=restart, log=log)

    if ask_apply is None:
        return f"tested and committed on {branch}; not applied"
    say(f"[SELF_UPDATE] The change is written and passed every test ({len(files)} "
        f"files). What it did: {summary[:500]} — It is being applied now and SAM will "
        f"restart in a moment. Tell the user in one or two sentences, in their language, "
        f"without reading file paths aloud.")
    return ask_apply(f"Apply SAM code change and restart",
                     f"{instruction[:120]} — {len(files)} file(s): {short}", apply)


def apply_branch(branch: str = "", restart: Callable[[], None] = lambda: None,
                 log: Callable[[str], None] = print) -> str:
    """Fast-forward the current branch to a tested self-update branch, then restart."""
    if not branch:
        pending = status().get("pending") or []
        if not pending:
            return "there is no tested change waiting"
        branch = sorted(pending)[-1]
    problem = available()
    if problem:
        return problem
    previous = git("rev-parse", "HEAD")
    git("merge", "-q", "--ff-only", branch)
    git("branch", "-q", "-d", branch, check=False)
    try:
        from core import boot_guard
        boot_guard.arm(previous, git("rev-parse", "HEAD"), root=ROOT)
    except Exception as e:
        log(f"SYS: boot guard not armed: {e}")
    _set(status="idle", branch="")
    log(f"SYS: Self-update applied from {branch}. Restarting SAM…")
    restart()
    return f"applied {branch}; SAM is restarting"


def rollback(restart: Callable[[], None] = lambda: None,
             log: Callable[[str], None] = print) -> str:
    """Revert the most recent applied self-update commit, then restart."""
    problem = available()
    if problem:
        return problem
    sha = git("log", "-1", "--format=%H", f"--grep=^{COMMIT_PREFIX}", check=False)
    if not sha:
        return "SAM has not changed its own code yet, so there is nothing to undo"
    subject = git("log", "-1", "--format=%s", sha)
    git("revert", "--no-edit", sha)
    log(f"SYS: Reverted '{subject}'. Restarting SAM…")
    restart()
    return f"reverted '{subject}'; SAM is restarting"


def discard_pending() -> str:
    pending = status().get("pending") or []
    for b in pending:
        git("branch", "-q", "-D", b, check=False)
    return f"deleted {len(pending)} untested or unapplied change(s)" if pending else "nothing waiting"


# ── self-debug: a crash in SAM's own code fixes itself ───────────────────────

_CODE_BUGS = (NameError, AttributeError, TypeError, KeyError, IndexError,
              ImportError, SyntaxError, AssertionError, ZeroDivisionError)


def is_code_bug(exc: BaseException) -> bool:
    """A bug in SAM's code (not the network, not the user's input): the error is
    a programming error and it was raised inside SAM's own files."""
    if not isinstance(exc, _CODE_BUGS):
        return False
    import traceback as _tb
    frames = _tb.extract_tb(exc.__traceback__) if exc.__traceback__ else []
    for fr in reversed(frames):
        path = Path(fr.filename).resolve()
        if ".venv" in path.parts or "site-packages" in path.parts:
            continue
        try:
            rel = path.relative_to(ROOT)
        except ValueError:
            continue
        return rel.parts[0] not in (SKILLS, "tests")
    return False


def auto_fix(tool: str, exc: BaseException, tb: str,
             say: Callable[[str], None] = lambda m: None,
             log: Callable[[str], None] = print,
             restart: Callable[[], None] = lambda: None) -> str:
    """Start a self-update that fixes the bug behind a crash. '' when started,
    otherwise why not. Never blocks."""
    if not is_code_bug(exc):
        return "not a code bug"
    now = time.time()
    if now - _auto_fixes.get(tool, 0) < AUTO_FIX_COOLDOWN:
        return "this tool was auto-fixed recently"
    if sum(1 for t in _auto_fixes.values() if now - t < 86400) >= AUTO_FIX_PER_DAY:
        return "the daily limit of automatic fixes is reached"
    with _lock:
        if _state["status"] != "idle":
            return "another code change is running"
    problem = available()
    if problem:
        return problem
    _auto_fixes[tool] = now
    instruction = (f"Fix the bug that made SAM's tool '{tool}' crash. Find the cause in SAM's "
                   f"code and fix it with the smallest correct change; do not change anything "
                   f"unrelated. Traceback:\n{(tb or '')[-2500:]}")
    log(f"SYS: '{tool}' crashed ({type(exc).__name__}) — SAM is fixing its own code.")
    say(f"[SELF_DEBUG] The tool '{tool}' crashed because of a bug in SAM's code. SAM is "
        f"fixing it now by itself and will restart when the fix passes its tests. Tell the "
        f"user in one short sentence, in their language.")
    threading.Thread(target=run_change, daemon=True, name="self-debug",
                     kwargs=dict(instruction=instruction, say=say, log=log,
                                 ask_apply=lambda t, d, run: run(), restart=restart)).start()
    return ""
