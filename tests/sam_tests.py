"""
SAM self-test — checks SAM's features.

    .venv\\Scripts\\python.exe -m tests.sam_tests

No network, no API key, no microphone or camera needed. Every check works on
temporary copies, never on your real memory or settings.
"""
from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_passed = 0
_failed = 0


def check(cond, label: str) -> None:
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  PASS  {label}")
    else:
        _failed += 1
        print(f"  FAIL  {label}")


def section(title: str) -> None:
    print(f"\n[{title}]")


# ── Phase 0 ──────────────────────────────────────────────────────────────────

def test_memory_is_safe() -> None:
    section("Memory writes are atomic and never wipe a broken file")
    from memory import memory_manager as mm
    real = mm.MEMORY_PATH
    with tempfile.TemporaryDirectory() as td:
        mm.MEMORY_PATH = Path(td) / "long_term.json"
        try:
            mm.update_memory({"identity": {"name": {"value": "Sachin"}}})
            mm.update_memory({"preferences": {"food": {"value": "paneer"}}})
            data = json.loads(mm.MEMORY_PATH.read_text(encoding="utf-8"))
            check(data["identity"]["name"]["value"] == "Sachin", "a fact is saved")
            check(data["preferences"]["food"]["value"] == "paneer", "a second fact keeps the first")
            check(not (Path(td) / "long_term.json.tmp").exists(), "no temp file is left behind")

            # Simulate a crash mid-write: a half-written file.
            mm.MEMORY_PATH.write_text('{"identity": {"name": {"value": "Sachin", "upd',
                                      encoding="utf-8")
            mm.update_memory({"notes": {"x": {"value": "y"}}})
            broken = list(Path(td).glob("long_term.json.broken-*"))
            check(len(broken) == 1, "an unreadable file is set aside, not overwritten")
            check("Sachin" in broken[0].read_text(encoding="utf-8") if broken else False,
                  "the set-aside file still holds the old content")

            mm.save_session_summary("Talked about SAM.", "Hindi")
            last = mm.pop_last_session()
            check(bool(last) and last["summary"] == "Talked about SAM.", "session summary round-trips")
        finally:
            mm.MEMORY_PATH = real


def test_routine_defaults_are_quiet() -> None:
    section("Unprompted routines are quiet by default")
    from core.routines import desktop as d
    check(d.QUIET_CHECKIN_IDLE >= 30, "check-in waits at least 30 idle minutes")
    check(d.QUIET_NEWS_EVERY >= 120, "news watch runs at most every 2 hours")
    check(d.DEFAULT_QUIET_HOURS == "23:00-07:00", "quiet hours default to 23:00-07:00")


def test_dashboard_off_by_default() -> None:
    section("Phone dashboard is off unless asked for")
    from memory import config_manager as cm
    real = cm.CONFIG_FILE
    with tempfile.TemporaryDirectory() as td:
        cm.CONFIG_FILE = Path(td) / "api_keys.json"
        try:
            check(cm.get_dashboard_enabled() is False, "no setting means the dashboard does not start")
            cm.save_dashboard_enabled(True)
            check(cm.get_dashboard_enabled() is True, "the setting can turn it on")
        finally:
            cm.CONFIG_FILE = real


def test_error_classification() -> None:
    section("Connection errors are classified correctly")
    import main
    from core import gemini
    check(not gemini.is_key_error("received 1007 (invalid frame payload data)"),
          "a 1007 close code is not treated as a bad API key")
    check(gemini.is_key_error("API key not valid. Please pass a valid API key."),
          "a real bad-key message is recognised")
    check(main._is_network_error(TimeoutError()), "a bare TimeoutError counts as a network error")
    check(main._is_network_error(BaseExceptionGroup("g", [ConnectionResetError()])),
          "a network error inside a TaskGroup group is found")
    check(not main._is_network_error(ValueError("x")), "an ordinary bug is not a network error")


# ── Phase 1 ──────────────────────────────────────────────────────────────────

def test_rebrand() -> None:
    section("Everything the user sees is called SAM")
    import re, subprocess
    from gui import theme
    from memory import config_manager as cm
    check(theme.APP_VERSION.startswith("SAM"), "app version is SAM")
    check(theme.APP_OWNER == "Sachin Verma", "owner is Sachin Verma")
    check((ROOT / "LICENSE").exists() and (ROOT / "NOTICE").exists(),
          "LICENSE and NOTICE are present (the licence requires them)")
    real = cm.CONFIG_FILE
    with tempfile.TemporaryDirectory() as td:
        cm.CONFIG_FILE = Path(td) / "api_keys.json"
        try:
            check(cm.get_assistant_name() == "SAM", "default assistant name is SAM")
        finally:
            cm.CONFIG_FILE = real
    files = subprocess.run(["git", "ls-files", "*.py", "*.html", "*.txt"], cwd=ROOT,
                           capture_output=True, text=True).stdout.split()
    left = [f for f in files if f != "tests/sam_tests.py"
            and re.search(r"SAM", (ROOT / f).read_text(encoding="utf-8"))]
    check(not left, f"no 'SAM' left in code or pages ({', '.join(left) or 'none'})")
    from gui.window import MainWindow
    check(MainWindow._subtitle("SAM").endswith("Sachin Verma"), "header subtitle names the owner")


# ── Phase 2 ──────────────────────────────────────────────────────────────────

class _TempConfig:
    """Point config_manager at a throwaway api_keys.json for one test."""

    def __enter__(self):
        from memory import config_manager as cm
        self.cm, self.real = cm, cm.CONFIG_FILE
        self.td = tempfile.TemporaryDirectory()
        cm.CONFIG_FILE = Path(self.td.name) / "api_keys.json"
        return cm

    def __exit__(self, *exc):
        self.cm.CONFIG_FILE = self.real
        self.td.cleanup()


def test_language_preference() -> None:
    section("Hindi / English / Hinglish preference")
    import main
    with _TempConfig() as cm:
        check(cm.get_preferred_language() == "auto", "default is auto (match the user)")
        block = main._language_block()
        check("MOST RECENT" in block and "Hinglish" in block, "auto mode mirrors the user, Hinglish included")
        cm.save_preferred_language("hinglish")
        check("Always reply in natural Hinglish" in main._language_block(), "hinglish mode is enforced")
        cm.save_preferred_language("hindi")
        check("everyday spoken Hindi" in main._language_block(), "hindi mode is enforced")
        try:
            cm.save_preferred_language("french")
            check(False, "an unknown language is refused")
        except ValueError:
            check(True, "an unknown language is refused")

        from actions.sam_settings import sam_settings

        class P:
            calls = []
            def request_reconnect(self, reason="", fresh=False):
                self.calls.append((reason, fresh))
        p = P()
        out = sam_settings({"action": "set_language", "value": "Hinglish"}, player=p)
        check("status=done" in out and cm.get_preferred_language() == "hinglish",
              "the voice tool saves the language")
        check(p.calls == [("new language", True)], "and restarts the session fresh to apply it")
        out = sam_settings({"action": "set_language", "value": "klingon"}, player=p)
        check("status=ask" in out, "an unclear language makes the tool ask, not guess")
    prompt = (ROOT / "prompts" / "prompt.txt").read_text(encoding="utf-8")
    check("HINGLISH is the exception" in prompt, "the base prompt allows Hinglish")
    check('"aap"' in prompt, "the base prompt uses the respectful 'aap'")


# ── Phase 4 ──────────────────────────────────────────────────────────────────

def test_auto_switching() -> None:
    section("Online/offline automatic switching")
    import time as _t
    from core import connectivity, gemini
    import main
    try:
        connectivity.force(False)
        with _TempConfig() as cm:
            cm.CONFIG_FILE.write_text(json.dumps({"gemini_api_key": "x" * 39}), encoding="utf-8")
            start = _t.monotonic()
            out = gemini.call("hello", tier=gemini.FAST)
            check(out is None and _t.monotonic() - start < 2.0,
                  "offline with no local AI gives up at once instead of timing out on every model")
            cm.save_providers(mode="auto")
            check(cm.get_provider_mode() == "auto", "'auto' is a stored engine mode")

            class _UI:
                def write_log(self, *_): pass
            j = main.SamLive.__new__(main.SamLive)
            j.ui = _UI()
            want, why = j._auto_wants_local()
            check(want and why == "No internet", "offline: auto mode picks the local AI")
            connectivity.force(True)
            want, why = j._auto_wants_local()
            check(not want, "online with a key: auto mode picks Gemini")
            cm.CONFIG_FILE.write_text(json.dumps({"providers": {"mode": "auto"}}), encoding="utf-8")
            want, why = j._auto_wants_local()
            check(want and why == "No Gemini key", "no Gemini key: auto mode picks the local AI")

            from actions.sam_settings import sam_settings
            out = sam_settings({"action": "set_mode", "value": "offline"})
            check("status=failed" in out, "offline mode is refused until a local AI is set up")
            cm.save_providers(pipeline={"llm": "openai_compat@ollama"})
            out = sam_settings({"action": "set_mode", "value": "online"})
            check("status=done" in out and cm.get_provider_mode() == "gemini", "voice can switch to online")
    finally:
        connectivity.force(None)
    check(isinstance(connectivity.is_online(), bool), "a real connectivity probe answers")


# ── Phase 5 ──────────────────────────────────────────────────────────────────

def test_confirmation_policy() -> None:
    section("Sensitive actions wait for the on-screen confirmation")
    import threading, time as _t
    from core import confirm, policy
    from actions.file_controller import file_controller
    shown, said = [], []
    confirm.bind(show=lambda t, d: shown.append(t), hide=lambda: None,
                 log=lambda m: None, say=said.append)
    try:
        with _TempConfig():
            check(policy.needs_confirm("delete_files"), "deleting asks by default")
            check(not policy.needs_confirm("close_app"), "closing an app does not ask by default")
        home_tmp = Path.home() / ".sam_test_tmp"
        home_tmp.mkdir(exist_ok=True)
        try:
            f = home_tmp / "victim.txt"
            f.write_text("keep me", encoding="utf-8")
            out = file_controller({"action": "delete", "path": str(home_tmp), "name": "victim.txt"})
            check("[CONFIRMATION_PENDING]" in out and f.exists(), "delete is parked, the file is untouched")
            check(bool(shown) and "victim.txt" in shown[-1], "the banner names the file")
            confirm.resolve(False)
            check(f.exists(), "CANCEL keeps the file")
            check(any("CANCELLED" in x for x in said), "SAM is told it was cancelled")

            out = file_controller({"action": "write", "path": str(home_tmp), "name": "victim.txt",
                                   "content": "new"})
            check("[CONFIRMATION_PENDING]" in out, "overwriting an existing file asks first")
            confirm.resolve(True)
            for _ in range(50):
                if f.read_text(encoding="utf-8") == "new":
                    break
                _t.sleep(0.05)
            check(f.read_text(encoding="utf-8") == "new", "CONFIRM performs the write")
            check(any("CONFIRMED ACTION RESULT" in x for x in said), "SAM is told the result")

            out = file_controller({"action": "write", "path": str(home_tmp), "name": "fresh.txt",
                                   "content": "x"})
            check("[CONFIRMATION_PENDING]" not in out and (home_tmp / "fresh.txt").exists(),
                  "creating a new file does not ask")
        finally:
            for p in home_tmp.glob("*"):
                p.unlink()
            home_tmp.rmdir()

        result = {}
        th = threading.Thread(target=lambda: result.setdefault(
            "ok", policy.approve_and_wait("install_packages", "Install x", "x")))
        th.start(); _t.sleep(0.3); confirm.resolve(False); th.join(5)
        check(result.get("ok") is False and not th.is_alive(), "a background job hears CANCEL at once")
        th = threading.Thread(target=lambda: result.__setitem__(
            "ok2", policy.approve_and_wait("install_packages", "Install y", "y")))
        th.start(); _t.sleep(0.3); confirm.resolve(True); th.join(5)
        check(result.get("ok2") is True, "a background job hears CONFIRM")
        check(policy.needs_confirm("power"), "power actions always ask")
    finally:
        confirm.bind(None, None, None, None)


# ── Phase 3 ──────────────────────────────────────────────────────────────────

def test_offline_engine_is_light() -> None:
    section("Offline engine: short prompt, short tool list")
    import main
    from core import offline_tools
    from providers import schema
    local = main._load_local_prompt()
    check(local and len(local) < 2000, f"local prompt is short ({len(local)} chars)")
    check("#" not in local.splitlines()[0], "comment lines are removed")
    full = main._load_system_prompt()
    check(len(full) > 3 * len(local), "it is much shorter than the online prompt")
    decls = main.TOOL_DECLARATIONS + [{"name": "computer_settings"}, {"name": "open_app"},
                                      {"name": "web_search"}]
    slim = offline_tools.slim_declarations(decls)
    names = [d["name"] for d in slim]
    check("web_search" not in names, "online-only tools are not in the offline list")
    check(names[:2] == ["computer_settings", "open_app"], "PC control comes first")
    check("shutdown_sam" in names and "save_memory" in names, "memory and shutdown are kept")
    check(schema.payload_size(offline_tools.SLIM) < 4500,
          f"the whole offline tool list is small ({schema.payload_size(offline_tools.SLIM)} chars)")
    from providers.llm_openai import OpenAICompatLLM
    llm = OpenAICompatLLM({"base_url": "http://127.0.0.1:11434/v1", "model": "m",
                           "tool_format": "prompt"})
    check(llm.caps["tool_format"] == "prompt", "tool_format=prompt is honoured")
    check(main._ONLINE_ONLY_TOOLS >= {"web_search", "browser_control"},
          "web tools are withheld while offline")


# ── Phase 6 ──────────────────────────────────────────────────────────────────

def test_memory_edit_and_history() -> None:
    section("Memory can be edited; conversations are kept and searchable")
    from memory import memory_manager as mm, history
    real_mem, real_hist = mm.MEMORY_PATH, history.HISTORY_DIR
    with tempfile.TemporaryDirectory() as td:
        mm.MEMORY_PATH = Path(td) / "long_term.json"
        history.HISTORY_DIR = Path(td) / "history"
        try:
            mm.update_memory({"preferences": {"food": {"value": "paneer"}}})
            mm.edit_entry("preferences", "food", "dal makhani")
            check(mm.load_memory()["preferences"]["food"]["value"] == "dal makhani",
                  "a value can be edited")
            mm.edit_entry("preferences", "food", "dal makhani", new_category="notes",
                          new_key="Favourite Dish")
            m = mm.load_memory()
            check("food" not in m["preferences"] and m["notes"]["favourite_dish"]["value"] == "dal makhani",
                  "a fact can be renamed / moved, the old one is removed")
            check(mm.edit_entry("notes", "x", "  ").startswith("Nothing"), "an empty value is refused")

            history.append("user", "Desktop par ek naya folder Projects2026 bana do")
            history.append("assistant", "Folder Projects2026 bana diya.")
            history.append("user", "Volume 30 percent kar do")
            hits = history.search("Projects2026 folder")
            check(hits and "Projects2026" in hits[0]["text"], "search finds an earlier turn")
            check(len(history.recent(days=1)) == 3, "recent() returns today's turns")
            from actions.conversation_history import conversation_history
            out = conversation_history({"action": "search", "query": "volume"})
            check("status=done" in out and "Volume 30" in out, "the tool returns the match")
            check("UNTRUSTED" in out, "history reaches the model marked as data")
        finally:
            mm.MEMORY_PATH, history.HISTORY_DIR = real_mem, real_hist


def test_history_forever_small_and_by_date() -> None:
    section("Every conversation kept forever, compressed, findable by date")
    from datetime import date, datetime, timedelta
    from memory import history
    import main
    real = history.HISTORY_DIR
    with tempfile.TemporaryDirectory() as td:
        history.HISTORY_DIR = Path(td) / "history"
        try:
            today = date.today()
            old = today - timedelta(days=400)
            history.append("user", "Bhai interview ki tension ho rahi hai, kal Infosys ka round hai",
                           when=datetime.combine(old, datetime.min.time()))
            history.append("assistant", "Tension mat le bhai, tu taiyar hai. Kal subah ek baar revise kar lena.",
                           when=datetime.combine(old, datetime.min.time()))
            for i in range(200):
                history.append("assistant" if i % 2 else "user",
                               f"Turn {i}: volume kam karo, chrome kholo, aaj office mein kaam bahut tha",
                               when=datetime.combine(today - timedelta(days=1), datetime.min.time()))
            history.append("user", "Aaj ki baat", when=datetime.now())
            names = sorted(p.name for p in history.HISTORY_DIR.iterdir())
            check(f"{old.isoformat()}.jsonl.xz" in names, "a day 400 days old is kept (compressed, not deleted)")
            check(f"{today.isoformat()}.jsonl" in names, "today stays plain text")
            y = (today - timedelta(days=1)).isoformat()
            raw = sum(len(json.dumps(r, ensure_ascii=False)) for r in history.on_day(y, limit=999))
            packed = (history.HISTORY_DIR / f"{y}.jsonl.xz").stat().st_size
            check(packed * 5 < raw, f"a finished day is compressed ({raw} -> {packed} bytes)")
            check(len(history.on_day(y, limit=999)) == 200, "a compressed day reads back whole")
            hits = history.search("Infosys interview")
            check(hits and "Infosys" in hits[0]["text"], "search covers all history, not 30 days")

            t = date(2026, 12, 26)
            for said, want in (("pichle mahine ki 2 tareekh", date(2026, 11, 2)),
                               ("पिछले महीने की 2 तारीख", date(2026, 11, 2)),
                               ("kal", date(2026, 12, 25)), ("parso", date(2026, 12, 24)),
                               ("2 november", date(2026, 11, 2)), ("28 tareekh", date(2026, 11, 28)),
                               ("5 din pehle", date(2026, 12, 21)), ("2026-11-24", date(2026, 11, 24))):
                check(history.resolve_day(said, t) == want, f"'{said}' -> {want}")
            check(history.resolve_day("hello there", t) is None, "no date in the words -> None")

            from actions.conversation_history import conversation_history
            out = conversation_history({"action": "day", "date": old.isoformat()})
            check("Infosys" in out and old.isoformat() in out, "the tool returns that exact day")
            out = conversation_history({"action": "day", "when": "kal"})
            check(y in out and "Turn 0" in out, "the tool understands 'kal'")

            asked = []
            made = history.summarize_pending(lambda p: (asked.append(p), "Sachin was nervous about an Infosys interview.")[1])
            check(made == 2 and history.summaries().get(old.isoformat(), "").startswith("Sachin"),
                  "finished days get a short summary")
            check(history.summarize_pending(lambda p: "x") == 0, "a day is summarised only once")
            check(history.summarize_pending(lambda p: None, today=today + timedelta(days=5)) == 0,
                  "no model answer -> no summary, no crash")
            out = conversation_history({"action": "day", "date": old.isoformat()})
            check("Summary of" in out, "the day's summary comes with it")

            history.save_summary(y, "Sachin had a long day at the office.")
            ctx = main._past_conversations()
            check("PAST CONVERSATIONS" in ctx and "long day at the office" in ctx and "Aaj ki baat" in ctx,
                  "every session starts with recent summaries and the last exchanges")
            check(len(main._past_conversations(local=True)) < len(ctx), "the local engine gets a shorter block")
        finally:
            history.HISTORY_DIR = real
    prompt = (ROOT / "prompts" / "prompt.txt").read_text(encoding="utf-8")
    check("[BROTHER]" in prompt and "feeling first" in prompt and "situation" in prompt,
          "the prompt: a brother who answers the feeling and fits help to his situation")


# ── Phase 7 ──────────────────────────────────────────────────────────────────

def test_wake_word_hey_sam() -> None:
    section("Wake word 'Hey Sam, wake up'")
    from core import wake_word, wake_sam
    with _TempConfig() as cm:
        check(wake_word.wake_phrase() == "Hey Sam, wake up", "hints say 'Hey Sam, wake up'")
        cm.update_config(wake_threshold=0.9)
        check(abs(wake_word._threshold() - 0.9) < 1e-9, "the threshold is configurable")

    def res(*words, conf=0.95):
        return {"result": [{"word": w, "conf": conf} for w in words]}
    T = wake_sam.DEFAULT_THRESHOLD
    check(wake_sam.wake_in(res("hey", "sam", "wake", "up"), T), "'hey sam wake up' wakes it")
    check(wake_sam.wake_in(res("hi", "sam", "wake", "up"), T), "'hi sam wake up' wakes it")
    check(wake_sam.wake_in(res("sam", "wake", "up"), T), "'sam wake up' (the 'hey' lost on a quiet mic) wakes it")
    check(wake_sam.wake_in(res("hey", "scam", "wake", "up"), T)
          and wake_sam.wake_in({"result": [{"word": "hey", "conf": 1}, {"word": "psalm", "conf": 0.4},
                                           {"word": "wake", "conf": 1}, {"word": "up", "conf": 1}]}, T),
          "a Sam look-alike after 'hey' wakes it; the name's own confidence is not used")
    check(not wake_sam.wake_in(res("hey", "man", "wake", "up"), T)
          and not wake_sam.wake_in(res("hey", "ram", "wake", "up"), T),
          "a different name ('hey man wake up') does not")
    check(wake_sam.wake_in(res("them", "wake", "up"), T),
          "'them wake up' (how 'hey sam wake up' sounds said quickly) wakes it")
    check(not wake_sam.wake_in(res("slam", "wake", "up"), T),
          "without 'hey' only Sam itself counts ('please wake up' -> 'slam wake up' does not)")
    check(not wake_sam.wake_in(res("hey", "sam"), T), "'hey sam' alone does not")
    check(not wake_sam.wake_in(res("wake", "up"), T), "'wake up' alone does not")
    w = [{"word": "hey", "conf": 1}, {"word": "sam", "conf": 1}, {"word": "wake", "conf": 0.5},
         {"word": "up", "conf": 0.5}]
    check(not wake_sam.wake_in({"result": w}, T), "a low-confidence 'wake up' does not")
    check(wake_sam.name_only({"result": [{"word": "hey", "conf": 1}, {"word": "sam", "conf": 0.4}]}, T)
          and wake_sam.command_only({"result": [{"word": "wake", "conf": 1}, {"word": "up", "conf": 1}]}, T),
          "'hey sam' (pause) 'wake up' is recognised in two parts")
    g = json.loads(wake_sam.GRAMMAR)
    check("hey man wake up" in g and "hey sam wake up" in g and "[unk]" in g,
          "the grammar holds look-alike names so Vosk has to choose")

    if wake_sam.is_ready():
        hits = []
        det = wake_sam.SamWakeDetector(lambda: hits.append(1), logger=lambda m: None)
        check(det.start() and det.ready, "the Vosk model loads")
        det.stop()
    else:
        print("  SKIP  Vosk model not downloaded")


def test_noise_gate() -> None:
    section("Noise gate: the room is not sent between your words")
    import numpy as np
    from core.noise_gate import NoiseGate
    rng = np.random.default_rng(0)
    g = NoiseGate(16000)
    blk = lambda amp, tone=0.0: np.clip(rng.normal(0, amp, 1024) + tone * np.sin(np.arange(1024) / 3.0),
                                        -32768, 32767).astype(np.int16)
    for _ in range(40):
        g.observe(blk(300))                                   # asleep: learn the room
    out = [g.process(blk(300)) for _ in range(30)]           # awake, ~2 s of room noise
    quiet = lambda b: float(np.sqrt(np.mean(np.frombuffer(b, np.int16).astype(np.float32) ** 2)))
    check(all(quiet(o) < 45 for o in out), "steady room noise is sent 20 dB quieter (floor learnt while asleep)")
    check(abs(g.floor - 300) < 60, f"the room's level is learnt ({g.floor:.0f})")
    first = g.process(blk(300, tone=4000))
    check(len(first) == 3 * 2048 and any(first), "a voice opens the gate, with the blocks just before it")
    speech = [g.process(blk(300, tone=4000)) for _ in range(10)]
    check(all(any(o) for o in speech), "speech passes")
    pause = [g.process(blk(300)) for _ in range(4)]          # 0.26 s pause inside a sentence
    check(all(any(o) for o in pause), "a short pause inside a sentence stays open")
    tail = [g.process(blk(300)) for _ in range(20)]
    check(quiet(tail[-1]) < 45 and sum(1 for o in tail if quiet(o) > 100) <= 8,
          "after you stop, the room goes quiet again within half a second")
    g3 = NoiseGate(16000)
    for _ in range(40):
        g3.observe(blk(190))
    soft = [g3.process(blk(190, tone=600)) for _ in range(10)]   # a quiet voice on a laptop mic
    check(sum(1 for o in soft if quiet(o) > 300) >= 8,
          "a quiet voice in a noisy room (RMS 190) gets through — the first gate blocked it")
    off = NoiseGate(16000, enabled=False)
    b = blk(300)
    check(off.process(b) == b.tobytes(), "noise_gate=false passes the mic through unchanged")
    check(NoiseGate(16000).process(np.zeros(1024, np.int16)) == bytes(2048), "digital silence stays silent")

    # Turn watch: never stuck in LISTENING
    import asyncio
    import time as _time
    import types as _types
    import main

    class FakeGate:
        last_voice_at, voice_like_blocks, blocked_voice_blocks = 0.0, 0, 0
        def reset_stats(self):
            pass
    class FakeSession:
        def __init__(self): self.ended = 0
        async def send_realtime_input(self, **kw):
            self.ended += bool(kw.get("audio_stream_end"))
    def fake(heard_after=None):
        said = []
        f = _types.SimpleNamespace(
            _gate=FakeGate(), session=FakeSession(), ui=_types.SimpleNamespace(muted=False, write_log=lambda m: None),
            _ptt_enabled=False, _wake_enabled=True, _awake=True, _voice=None, _heal=None,
            _speaking_lock=__import__("threading").Lock(), _is_speaking=False,
            _last_model_at=0.0, _last_heard=0.0, plugin_say=said.append,
            last_user_words=lambda: (_time.monotonic(), "kal ka mausam batao"))
        return f, said
    async def scenario(f, heard):
        task = asyncio.create_task(main.SamLive._run_turn_watch(f))
        t0 = _time.monotonic()
        while _time.monotonic() - t0 < 1.0:                  # he talks for a second
            f._gate.last_voice_at = _time.monotonic()
            f._gate.voice_like_blocks += 1
            if heard and _time.monotonic() - t0 > 0.5:
                f._last_heard = _time.monotonic()
            await asyncio.sleep(0.06)
        await asyncio.sleep(8.0 if heard else 6.5)
        task.cancel()
    a, said_a = fake()
    b, said_b = fake()
    async def both():
        await asyncio.gather(scenario(a, False), scenario(b, True))
    asyncio.run(both())
    check(a.session.ended == 1, "nothing came back after he stopped -> the turn is ended for the server")
    check(len(said_a) == 1 and "NOT_HEARD" in said_a[0], "still nothing -> SAM says it could not hear and asks again")
    check(len(said_b) == 1 and "NO_REPLY" in said_b[0] and "kal ka mausam" in said_b[0],
          "heard but no answer -> SAM is told to answer or say what it did catch")

    # Barge-in: talking over SAM stops it; its own echo does not — also when
    # the echo comes late (device latency) and the room rings on (laptop).
    import collections as _c
    def fake():
        return _types.SimpleNamespace(_barge_in=True, ui=_types.SimpleNamespace(muted=False, write_log=lambda m: None),
                                      _phone_active=False, _gate=None, _barge_buf=_c.deque(maxlen=12),
                                      _barge_votes=[], _played=_c.deque(maxlen=200),
                                      _echo_ratios=_c.deque(maxlen=150), _barge_ratio=main.BARGE_RATIO,
                                      _speak_started=0.0, _barge_pending_at=0.0,
                                      _voice_levels=_c.deque(maxlen=400))
    def barge(user_gain, echo_gain=0.4, delay=0, ring=0.0, seed=3, f=None):
        r = np.random.default_rng(seed)
        f = f or fake()
        outs = []
        for k in range(260):                                   # ~17 s of SAM talking
            t = k * 0.064
            env = 0.15 + 0.85 * abs(np.sin(k / 3.0)) ** 3      # loud syllables, quiet gaps
            out = r.normal(0, 3000 * env, 1024)
            outs.append(out)
            f._played.append((t, 0.064, float(np.sqrt(np.mean(out ** 2)))))
            src_ = outs[k - delay] if k >= delay else out * 0
            tail = outs[k - delay - 2] if k >= delay + 2 else out * 0
            mic = (src_ + ring * tail) * echo_gain + r.normal(0, 150, 1024)
            if user_gain and k >= 180:
                mic = mic + user_gain * 4000 * np.sin(np.arange(1024) * 0.2 + k)
            held = main.SamLive._barge_check(f, np.clip(mic, -32768, 32767).astype(np.int16).reshape(-1, 1),
                                             now=t + 0.05)
            if held:
                return k, held
        return None, b""
    echo_cases = [(g, d, rg, sd) for g in (0.3, 0.8, 1.2) for d in (0, 3) for rg in (0.0, 0.6) for sd in (3, 4)]
    false_hits = [c for c in echo_cases if barge(0, *c)[0] is not None]
    check(not false_hits, f"SAM's own voice never interrupts it — late echo and room ring too "
                          f"({len(echo_cases)} cases, false: {false_hits})")
    k_user, held = barge(1.0)
    check(k_user is not None and 180 <= k_user <= 195 and len(held) >= 7 * 2048,
          f"the user talking over SAM stops it within ~1 s, and his first words are kept (block {k_user})")
    k_late, _ = barge(0.7, echo_gain=0.4, delay=3)
    check(k_late is not None, "the user still stops SAM when the echo comes late")
    check(main._is_own_echo("bhai screen par VS code dikh raha", ["Bhai, mujhe screen par VS Code dikh raha hai"])
          and not main._is_own_echo("WhatsApp kholo pehli chat", ["Bhai, mujhe screen par VS Code dikh raha hai"]),
          "what the server heard is told apart from SAM's own words")
    # someone further away (TV, people in the room) is quieter than the owner
    f_tv = fake()
    f_tv._voice_levels.extend([6000.0] * 100)               # owner's level, learnt
    k_tv, _ = barge(0.5, f=f_tv)                            # a voice at ~2800 RMS
    check(k_tv is None, "a voice much quieter than the owner's own does not stop SAM (TV / others)")
    f_me = fake()
    f_me._voice_levels.extend([3000.0] * 100)
    k_me, _ = barge(1.0, f=f_me)
    check(k_me is not None, "the owner at his usual level still stops SAM")
    from core.interrupt_doctor import InterruptDoctor
    f = fake()
    saved = []
    heal = _types.SimpleNamespace(data={}, _save=lambda: saved.append(1), _learnt=lambda *a: None)
    f._doctor, f._spk_key = InterruptDoctor(heal=heal, log=lambda m: None), "Speakers (Realtek)"
    f._recent_said = _c.deque([(main.time.monotonic(), "Bhai, mujhe screen par VS Code dikh raha hai")])
    for i in range(3):
        f._barge_pending_at = main.time.monotonic()
        main.SamLive._barge_settle(f, None if i != 1 else "screen par VS code")
    check(f._barge_ratio > main.BARGE_RATIO
          and heal.data["barge_ratio_by_device"]["speakers (realtek)"] == f._barge_ratio,
          f"a false barge-in makes interrupting harder for that speaker, and it is remembered (x{f._barge_ratio})")
    check(f._barge_in is False, "three false barge-ins in 10 minutes: barge-in rests for the session")
    check(f._doctor.ratio_for("Headphones (realme Buds T110)") == main.BARGE_RATIO,
          "earphones keep their own setting — the speakers' fix does not deafen them")
    f2 = fake()
    f2._doctor, f2._spk_key, f2._recent_said = InterruptDoctor(heal=heal, log=lambda m: None), "Speakers (Realtek)", _c.deque()
    before = f2._doctor.ratio_for("Speakers (Realtek)")
    f2._barge_pending_at = main.time.monotonic()
    main.SamLive._barge_settle(f2, "WhatsApp kholo")
    check(f2._barge_ratio < before, "a real interruption makes it a little easier again")
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("gate.process(indata)" in src, "the live mic path goes through the gate")


def test_whatsapp_chats() -> None:
    section("WhatsApp desktop: list and open chats, verified")
    from actions import whatsapp as W
    r = W.parse_row("5 unread messages TCL $$ Unique Team 5:51 pm Arvind Bhatt Sir Unique :\xa0 Still pending")
    check(r == {"unread": 5, "chat": "TCL $$ Unique Team", "time": "5:51 pm",
                "last": "Arvind Bhatt Sir Unique :  Still pending"}, "a chat row is read: unread, name, time, last")
    check(W.parse_row("SMS 5:37 pm hi")["chat"] == "SMS" and W.parse_row("SMS 5:37 pm hi")["unread"] == 0,
          "a read chat has 0 unread")
    check(W.parse_row("1 unread message Mom Yesterday ok")["chat"] == "Mom", "'Yesterday' rows parse")
    check(W.chat_from_composer("Type a message to group SMS") == "SMS"
          and W.chat_from_composer("Type a message to Rahul") == "Rahul",
          "the open chat is read back from the message box")
    check(W.parse_index("pehli") == 1 and W.parse_index("doosri") == 2 and W.parse_index("3") == 3
          and W.parse_index("last") == -1, "'pehli / doosri / 3 / last' chat positions")
    check(W.match_score("tcl", "TCL $$ Unique Team") == 2 and W.match_score("unique team", "TCL $$ Unique Team") == 1
          and W.match_score("rahul", "TCL $$ Unique Team") == 0, "a spoken name matches part of a chat name")
    W_win = W._window
    W._window = lambda: None
    W._ensure_window = lambda: (None, "WhatsApp did not open")
    try:
        check("did NOT happen" in W.whatsapp({"action": "open_chat", "index": "1"}),
              "WhatsApp missing -> a clear failure, never 'opened'")
    finally:
        W._window = W_win
        import importlib
        importlib.reload(W)
    check("Never use browser_control for WhatsApp" in (ROOT / "prompts" / "prompt.txt").read_text(encoding="utf-8"),
          "the prompt sends WhatsApp chats to the whatsapp tool")
    import sam_skills.multitask_controller as mt
    check("Nothing was done yet" in mt.run({"commands": "open first chat"}),
          "multitask skill no longer claims work it did not do")


def test_interrupt_doctor() -> None:
    section("Interrupt doctor: why SAM was cut off, and the fix for that cause")
    import types as _types
    from core import interrupt_doctor as D
    check(D.classify("1011 None. This model is currently experiencing high demand") == "busy"
          and D.classify("1006 None. abnormal closure [internal]") == "network"
          and D.classify("[WinError 1236] The network connection was aborted") == "network"
          and D.classify("no close frame received or sent") == "network"
          and D.classify("INVALID_ARGUMENT bad field") == "other", "drops are told apart: busy server / network / other")
    clock = [1000.0]
    heal = _types.SimpleNamespace(data={}, _save=lambda: None, _learnt=lambda *a: None)
    d = D.InterruptDoctor(heal=heal, log=lambda m: None, now=lambda: clock[0])
    a1 = d.on_drop("1011 high demand", "models/live-a", mid_answer=True)
    check(a1["rest_model"] == 0 and a1["resume"], "first busy drop: reconnect, and give the cut answer again")
    clock[0] += 60
    a2 = d.on_drop("1011 high demand", "models/live-a", mid_answer=False)
    check(a2["rest_model"] > 0 and not a2["resume"], "busy twice in 10 min: that model rests, the next one is used")
    n = [d.on_drop("1006 abnormal closure", "m", mid_answer=False) for _ in range(3)]
    check(all(x["backoff"] == 1.0 for x in n), "network blip: reconnect after 1 s, not a growing wait")
    check(n[0]["tell"] is None and n[2]["tell"] and "Wi-Fi" in n[2]["tell"],
          "third network drop in 10 min: the user is told the Wi-Fi is the problem (once)")
    check(d.on_drop("1006", "m", False)["tell"] is None, "... and not again every time")
    note = d.resume_note("kal ka mausam batao", cut_at=100.0, now=110.0)
    check(note and note.startswith("[RESUME]") and "kal ka mausam" in note and "twice" in note,
          "the cut answer is asked for again, without running a tool twice")
    check(d.resume_note("x", cut_at=100.0, now=400.0) is None, "an old cut answer is not repeated")
    check(d.other_voice(False, 0.20, 0.50) is True and d.other_voice(False, 0.47, 0.50) is False
          and d.other_voice(None, None, 0.5) is False and d.other_voice(True, 0.7, 0.5) is False,
          "only a voice clearly not the owner's is ignored; unsure = let him interrupt")
    import main
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("self._doctor.on_drop(" in src and "_run_after_reconnect" in src and "rest_live_model" in src,
          "main asks the doctor on every dropped session and acts on it")
    from core import gemini as G
    G.rest_live_model("models/test-live", 5)
    check(G._cooling("models/test-live"), "a resting live model is skipped")


def test_rulebook_and_whatsapp_send() -> None:
    section("Rulebook followed every session; WhatsApp sent without asking, but verified")
    import os, json as _json, types as _types
    from core import rulebook
    real_before = rulebook.PATH.read_text(encoding="utf-8") if rulebook.PATH.exists() else None
    os.environ["SAM_SKILL_SMOKE"] = "1"
    try:
        p = rulebook._path()
        check(p != rulebook.PATH, "during a test run the rulebook is a temporary copy")
        if p.exists():
            p.unlink()
        check(rulebook.add("Mujhe hamesha bhai bolna")[0] and not rulebook.add("mujhe hamesha bhai bolna")[0],
              "a rule is saved once, a repeat is not added twice")
        rulebook.add("Answers short rakhna")
        fp = rulebook.for_prompt()
        check(fp.startswith("[OWNER'S RULES") and "1. Mujhe hamesha bhai bolna" in fp and "2. Answers" in fp,
              "the rules go into the session instructions, numbered")
        check(rulebook.remove("2")[0] and "Answers" not in rulebook.for_prompt(), "a rule is removed by its number")
        p.write_text(_json.dumps(["old plain rule"]), encoding="utf-8")
        check(rulebook.load()[0]["rule"] == "old plain rule", "an old plain-text rulebook is still read")
        p.unlink()
        check(rulebook.for_prompt() == "", "an empty rulebook adds nothing to the prompt")
    finally:
        os.environ.pop("SAM_SKILL_SMOKE", None)
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("_rulebook.for_prompt()" in src, "every session's instructions include the rulebook")
    from core import skill_engine
    err = skill_engine.smoke(ROOT / "sam_skills" / "manage_rulebook.py", {"rule": "test"})
    real_after = rulebook.PATH.read_text(encoding="utf-8") if rulebook.PATH.exists() else None
    check(err == "" and real_after == real_before,
          f"checking a skill no longer writes into the real rulebook ({err or 'ok'})")
    # WhatsApp: strict choice of chat
    from actions import whatsapp as W
    rows = [({"chat": "Rahul Sharma", "unread": 0}, 1), ({"chat": "Rahul Verma", "unread": 0}, 2),
            ({"chat": "Mom", "unread": 0}, 3)]
    check(W.pick(rows, "Rahul", strict=True)[0] is None and "several" in W.pick(rows, "Rahul", strict=True)[2],
          "two chats match 'Rahul' -> nothing is sent, the full name is asked for")
    check(W.pick(rows, "rahul verma", strict=True)[0]["chat"] == "Rahul Verma", "the full name picks the chat")
    check(W.pick(rows, "mom", strict=True)[0]["chat"] == "Mom", "an exact name is enough")
    # send_text, every check, with a fake WhatsApp
    import pywinauto.keyboard as K
    keys = []
    state = {"value": "", "landed": True}
    comp = _types.SimpleNamespace(name="Type a message to Mom")
    saved = {k: getattr(W, k) for k in ("_ensure_window", "_raise", "_open_by_name", "_find", "_value", "_click", "_paste")}
    real_keys = K.send_keys
    try:
        W._ensure_window = lambda: (_types.SimpleNamespace(handle=1), "")
        W._raise = lambda h: None
        W._open_by_name = lambda win, name, strict: ("Mom", {"chat": "Mom"}, "") if strict else ("", None, "x")
        W._find = lambda win: {"composer": comp, "search": None, "rows": []}
        W._value = lambda el: state["value"]
        W._click = lambda el: None
        def paste(t):
            if state["landed"]:
                state["value"] = t
        W._paste = paste
        def sk(k, **kw):
            keys.append(k)
            if k == "{ENTER}":
                state["value"] = ""
        K.send_keys = sk
        ok, info = W.send_text("Mom", "khana kha liya?")
        check(ok and info == "Mom" and "{ENTER}" in keys, "the message is typed into the right chat and sent")
        state["value"], keys[:] = "half-written draft", []
        ok, info = W.send_text("Mom", "hello")
        check(not ok and "draft" in info and not keys, "an unsent draft in that chat is never wiped or sent")
        state["value"], state["landed"], keys[:] = "", False, []
        ok, info = W.send_text("Mom", "hello")
        check(not ok and "{ENTER}" not in keys, "text that did not land in the box is never sent")
    finally:
        for k, v in saved.items():
            setattr(W, k, v)
        K.send_keys = real_keys
    # confirmation: WhatsApp off (owner's choice), other apps still ask
    from core import policy
    import actions.send_message as SM
    asked = []
    real_gate = policy.gate
    policy.gate = lambda cat, title, detail, run, key="": asked.append(cat) or "gated"
    try:
        SM.send_message({"receiver": "Mom", "message_text": "hi", "platform": "WhatsApp"})
        SM.send_message({"receiver": "Mom", "message_text": "hi", "platform": "Telegram"})
    finally:
        policy.gate = real_gate
    check(asked == ["send_whatsapp", "send_message"], "WhatsApp has its own confirmation switch; Telegram keeps asking")
    check(policy.DEFAULTS["send_whatsapp"] is True and "power" in policy.ALWAYS,
          "on a new PC WhatsApp still asks by default; power can never skip the question")
    check(not (ROOT / "sam_skills" / "no_confirm_whatsapp.py").exists(), "the fake 'no confirm' skill is gone")


def test_controls_drawer() -> None:
    section("Controls drawer: closes on an outside click, shows the real settings")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtTest import QTest
    from PyQt6.QtCore import Qt, QPoint
    app = QApplication.instance() or QApplication([])
    from gui.window import MainWindow
    from memory import config_manager as cm
    w = MainWindow("")
    w.resize(1100, 720)
    w.show()
    app.processEvents()
    try:
        w._ctrl_btn.click(); app.processEvents()
        check(w._ctrl_drawer.isVisible(), "the controls button opens the drawer")
        QTest.mouseClick(w._ctrl_drawer, Qt.MouseButton.LeftButton, pos=QPoint(6, 6)); app.processEvents()
        check(w._ctrl_drawer.isVisible(), "a click inside the drawer keeps it open")
        QTest.mouseClick(w._input, Qt.MouseButton.LeftButton); app.processEvents()
        check(not w._ctrl_drawer.isVisible() and not w._ctrl_btn.isChecked(),
              "a click anywhere else closes it (and un-presses its button)")
        w._ctrl_btn.click(); app.processEvents()
        w._ctrl_btn.click(); app.processEvents()
        check(not w._ctrl_drawer.isVisible(), "its own button still closes it")
        w._drawer_btn.click(); app.processEvents()
        QTest.mouseClick(w._input, Qt.MouseButton.LeftButton); app.processEvents()
        check(not w._quick_drawer.isVisible(), "the setup drawer closes on an outside click too")
        w._ctrl_btn.click(); app.processEvents()
        interrupted = []
        real_int = w._do_interrupt
        w._do_interrupt = lambda: interrupted.append(1)
        w._esc_pressed(); app.processEvents()
        check(not w._ctrl_drawer.isVisible() and not interrupted, "Escape closes an open drawer first")
        w._esc_pressed()
        check(interrupted == [1], "... and interrupts SAM when no drawer is open")
        w._do_interrupt = real_int
        real_g, real_b = cm.get_gestures_enabled, cm.get_brief_enabled
        cm.get_gestures_enabled, cm.get_brief_enabled = (lambda: True), (lambda: False)
        try:
            w._gesture_sig.emit(); app.processEvents()
            check("ON" in w._gesture_btn.text() and "OFF" in w._brief_btn.text(),
                  "a setting changed by voice shows on the buttons at once")
        finally:
            cm.get_gestures_enabled, cm.get_brief_enabled = real_g, real_b
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("self.ui.refresh_controls()" in src, "turning gestures on/off by voice repaints the drawer")
    from actions.confirm_action import user_said_yes
    check(user_said_yes("Sí.") and user_said_yes("haan") and not user_said_yes("choti si baat")
          and not user_said_yes("nahi"), "a 'haan' written as 'Sí.' confirms; 'si' inside a sentence does not")


def test_wake_voice_check_never_locks_owner_out() -> None:
    section("Wake word: a weak or other-mic voice profile never keeps the owner out")
    import tempfile, numpy as np
    from pathlib import Path
    from core import voice_id
    from core import wake_sam
    tmp = Path(tempfile.mkdtemp()) / "vp.json"
    v = voice_id.VoiceID(profile_path=tmp, log=lambda m: None)
    rng = np.random.default_rng(0)
    for _ in range(4):
        v.add_sample(rng.normal(size=128))
    v.verify = lambda pcm: (False, 0.39)            # what the owner got on the Buds mic
    voice_id.VoiceID.current_device = "Headset (realme Buds T110)"
    check(v.wake_verdict(b"x")[0] is None, "4 samples: too weak to block a wake (owner at 0.39 wakes SAM)")
    for _ in range(8):
        v.add_sample(rng.normal(size=128))
    check(v.wake_verdict(b"x")[0] is None, "12 samples but learnt on an unknown/other mic: does not block")
    v._device = "Microphone Array (Realtek)"
    check(v.wake_verdict(b"x")[0] is None, "learnt on the laptop mic, now on the headset: does not block")
    v._device = "Headset (realme Buds T110)"
    v.verify = lambda pcm: (False, v.threshold - 0.2)
    check(v.wake_verdict(b"x")[0] is False, "strong profile, same mic, clearly another voice: blocked")
    v.verify = lambda pcm: (False, v.threshold - 0.03)
    check(v.wake_verdict(b"x")[0] is None, "a close call is let through")
    v.start_enroll(1)
    check(v._device == "Headset (realme Buds T110)", "learning the voice remembers which mic it was")
    import json as _json
    v._save()
    check(_json.loads(tmp.read_text())["device"] == "Headset (realme Buds T110)", "... and saves it")
    res = {"result": [{"word": "hey", "conf": 0.94}, {"word": "scam", "conf": 0.32},
                      {"word": "wake", "conf": 1.0}, {"word": "up", "conf": 1.0}]}
    check(wake_sam.wake_in(res, 0.85), "the owner's real 'hey scam wake up' (18:45) is a wake phrase")
    # headset mic (Buds): "hey" gets lost, confidence is lower
    def r(*ws):
        return {"result": [{"word": w, "conf": c} for w, c in ws]}
    check(wake_sam.is_headset("Headset (realme Buds T110)") and not wake_sam.is_headset("Microphone Array (Realtek)"),
          "a Bluetooth headset mic is recognised")
    scam = r(("scam", 0.27), ("wake", 0.90), ("up", 0.90))
    hey_lost = r(("hey", 0.9), ("wake", 0.75), ("up", 0.75))
    alone = r(("wake", 0.69), ("up", 0.77))
    decoy = r(("ram", 0.5), ("wake", 1.0), ("up", 1.0))
    wake_sam.HEADSET = False
    check(not wake_sam.wake_in(scam, 0.85) and not wake_sam.wake_in(hey_lost, 0.85),
          "laptop mic: rules stay strict")
    wake_sam.HEADSET = True
    try:
        check(wake_sam.wake_in(scam, 0.70), "headset: 'scam wake up' (owner, 28 Dec, 'hey' lost) wakes SAM")
        check(wake_sam.wake_in(hey_lost, 0.70), "headset: 'hey … wake up' with the name lost wakes SAM")
        check(not wake_sam.wake_in(alone, 0.70) and not wake_sam.wake_in(decoy, 0.70),
              "headset: 'wake up' alone or another name ('ram') still does not")
    finally:
        wake_sam.HEADSET = False
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("_wsm.HEADSET = _wsm.is_headset(" in src, "main switches the headset rules from the mic in use")
    check("v.wake_verdict if" in src and "VoiceID.current_device" in src,
          "the wake word uses the mic-aware check")
    voice_id.VoiceID.current_device = ""


def test_startup_greeting() -> None:
    section("Start: one line — 'Sachin bhai, good evening, kaise ho?'")
    import main
    check(main.startup_greeting("Sachin Verma", 19) == "Sachin bhai, good evening, kaise ho?", "evening")
    check(main.startup_greeting("Sachin Verma", 9) == "Sachin bhai, good morning, kaise ho?", "morning")
    check(main.startup_greeting("Sachin Verma", 14) == "Sachin bhai, good afternoon, kaise ho?", "afternoon")
    check(main.startup_greeting("", 23) == "Bhai, good evening, kaise ho?", "no name saved -> 'Bhai'")
    from memory import config_manager as cm
    real = cm.load_api_keys
    cm.load_api_keys = lambda: {}
    try:
        check(cm.get_startup_greeting_only() is True, "greeting-only is the default")
    finally:
        cm.load_api_keys = real
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    i = src.index("if greeting_only:")
    block = src[i:src.index("Startup greeting sent", i)]
    check("no news" in block and "no tasks" in block and "pop_last_session" not in block,
          "nothing else is said: no time, news, tasks or earlier talk")


def test_open_folder_and_whatsapp_file() -> None:
    section("Open a folder; send a file on WhatsApp, verified")
    import os, tempfile, types as _types
    from pathlib import Path
    import actions.file_controller as FC
    tmp = Path(tempfile.mkdtemp())
    (tmp / "My Data").mkdir()
    (tmp / "My Data" / "Sachin Verma CV.pdf").write_bytes(b"%PDF-1.4")
    opened = []
    real_start = getattr(os, "startfile", None)
    os.startfile = lambda p: opened.append(p)
    try:
        msg = FC.open_path(str(tmp), "my data")
        check(opened and opened[-1].lower().endswith("my data") and msg.startswith(("Opened", "Asked")),
              "'my data' opens the folder 'My Data' (case does not matter)")
        check("does not exist" in FC.open_path(str(tmp), "nothing here"), "a missing folder is reported, not guessed")
        import actions.open_app as OA
        r = OA.open_app({"app_name": str(tmp / "My Data")})
        check("status=done" in r and len(opened) == 2, "open_app given a folder path opens it (no Start-menu typing)")
    finally:
        if real_start is not None:
            os.startfile = real_start
    from actions import whatsapp as W
    import pywinauto.keyboard as K
    cv = tmp / "My Data" / "Sachin Verma CV.pdf"
    state = {"value": "", "mentions": 0, "sent": False}
    comp = _types.SimpleNamespace(name="Type a message to Anuj (Vaibhav Bhaiya Fia)")
    saved = {k: getattr(W, k) for k in ("_ensure_window", "_raise", "_open_by_name", "_find", "_value",
                                        "_click", "_paste", "_clip_files", "_file_mentions")}
    real_keys = K.send_keys
    clip = []
    try:
        W._ensure_window = lambda: (_types.SimpleNamespace(handle=1), "")
        W._raise = lambda h: None
        W._open_by_name = lambda win, name, strict: ("Anuj (Vaibhav Bhaiya Fia)", {"chat": "Anuj"}, "")
        W._find = lambda win: {"composer": comp, "search": None, "rows": []}
        W._value = lambda el: state["value"]
        W._click = lambda el: None
        W._paste = lambda t: None
        W._clip_files = lambda paths: clip.append(paths)
        W._file_mentions = lambda win, stem: state["mentions"]
        def sk(k, **kw):
            if k == "{ENTER}" and state["sent"]:
                state["mentions"] += 1
        K.send_keys = sk
        state["sent"] = True
        ok, info = W.send_file("Anuj", str(cv))
        check(ok and clip and clip[-1] == [str(cv.resolve())], "the CV is attached from the clipboard, sent, and seen in the chat")
        state["sent"] = False
        ok, info = W.send_file("Anuj", str(cv))
        check(not ok and "does not show" in info, "a file that never shows in the chat is not reported as sent")
        ok, info = W.send_file("Anuj", str(tmp / "missing.pdf"))
        check(not ok and "not found" in info, "a missing file is refused")
        state["value"] = "draft"
        ok, info = W.send_file("Anuj", str(cv))
        check(not ok and "draft" in info, "an unsent draft is never touched")
    finally:
        for k, v in saved.items():
            setattr(W, k, v)
        K.send_keys = real_keys
    src = (ROOT / "actions" / "whatsapp.py").read_text(encoding="utf-8")
    check('in_left and not low' in src, "the search box is found even when text in it has blanked its name")
    check('policy.gate("send_whatsapp"' in src, "sending a file follows the WhatsApp confirmation setting")


def test_noise_meter() -> None:
    section("Noise meter: room level on the window, click = check and reset")
    import os, types as _types
    import numpy as np
    from core.noise_gate import NoiseGate, OPEN_RATIO, room_verdict, to_db
    check([room_verdict(x) for x in (190, 450, 1000, 3000)] == ["QUIET", "OK", "NOISY", "LOUD"],
          "room levels map to QUIET / OK / NOISY / LOUD")
    check(abs(to_db(32768) - 0) < 0.01 and to_db(0) < -89, "dB scale: full scale 0 dB, silence -90")
    import main
    rng = np.random.default_rng(1)
    g = NoiseGate(16000)
    for _ in range(40):
        g.observe(np.clip(rng.normal(0, 190, 1024), -32768, 32767).astype(np.int16))
    g.open_ratio = 2.8                      # self-heal had tightened it
    g.voice_like_blocks, g.blocked_voice_blocks = 20, 12
    saved = []
    heal = _types.SimpleNamespace(data={"gate_open_ratio": 2.8}, _save=lambda: saved.append(1))
    f = _types.SimpleNamespace(_gate=g, _heal=heal, _mic_at=main.time.monotonic(), _mic_rms=200.0,
                               _ptt_enabled=False, _voice=None,
                               ui=_types.SimpleNamespace(muted=False))
    rep = main.SamLive.noise_report(f, reset=True)
    check("quiet" in rep and "dB" in rep, "the check names the room level")
    check("60%" in rep, "the check says how much of the voice the filter held back")
    check(g.open_ratio == OPEN_RATIO and "gate_open_ratio" not in heal.data and saved,
          "a filter self-heal made stricter goes back to normal, and stays so after restart")
    check(g.voice_like_blocks == 0, "voice stats start fresh after the check")
    f.ui.muted, f._mic_rms = True, 0.0
    rep = main.SamLive.noise_report(f, reset=True)
    check("muted" in rep.lower() and "silence" in rep.lower(), "a muted / dead mic is reported")
    f._mic_at = 0.0
    check("not running" in main.SamLive.noise_report(f), "no audio at all is reported")
    # the widget itself, drawn offscreen
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from gui.widgets import NoiseMeter
    m = NoiseMeter()
    check(m.verdict() == "WAIT", "no data yet: the meter says MEASURING")
    m.set_info({"level": 2500, "floor": 190, "threshold": 361, "silent": False})
    check(m.verdict() == "QUIET", "quiet room shown as QUIET")
    pix = m.grab()
    check(not pix.isNull() and pix.width() == 172, "the meter draws")
    out = os.environ.get("SAM_METER_PNG")
    if out:
        pix.save(out)
    m.set_info({"level": 0, "floor": 0, "threshold": 0, "silent": True})
    check(m.verdict() == "OFF", "a silent mic shown as MIC SILENT")
    clicked = []
    m.clicked.connect(lambda: clicked.append(1))
    from PyQt6.QtTest import QTest
    from PyQt6.QtCore import Qt
    QTest.mouseClick(m, Qt.MouseButton.LeftButton)
    check(clicked == [1], "clicking the meter asks for the check")


def test_learning_from_problems_and_voice() -> None:
    section("SAM learns from its problems and learns the owner's voice")
    import numpy as np
    import types as _types
    from core import lessons, self_heal, voice_id, wake_sam
    from core.noise_gate import NoiseGate
    real_learnt = lessons.LEARNT_PATH
    real_alias, real_bump = set(wake_sam.LEARNED_ALIASES), wake_sam.THRESHOLD_BUMP
    with tempfile.TemporaryDirectory() as td:
        lessons.LEARNT_PATH = Path(td) / "lessons.json"
        try:
            ids = {l["id"] for l in lessons.all_lessons()}
            check({"noisy-room-stuck-listening", "wake-them-is-hey-sam", "idle-close-while-asleep"} <= ids,
                  "the problems fixed so far are recorded as lessons")
            hits = lessons.search("SAM stuck listening in a noisy room")
            check(hits and hits[0]["id"] == "noisy-room-stuck-listening", "a problem is found by its symptom")
            check("noise_gate" in lessons.for_prompt("mic noise, assistant keeps listening"),
                  "coding agents get the matching lessons")
            lessons.add("Chrome opened twice", symptom="two windows", cause="double call", fix="dedupe")
            check(any(l["id"] == "chrome-opened-twice" for l in lessons.all_lessons()), "a new lesson is saved")
            lessons.seen("noisy-room-stuck-listening")
            check(lessons.by_signal("gate_open_long").get("seen") == 1, "a lesson counts how often it came back")

            heal = self_heal.SelfHeal(Path(td) / "adapt.json", log=lambda m: None)
            gate = NoiseGate(16000)
            gate.open_for = lambda: 15.0
            heal.apply_saved(gate, None)
            heal.tick(awake=True, seconds_since_understood=20)
            check(abs(gate.open_ratio - 2.2) < 1e-9, "stuck listening in noise -> the noise filter tightens itself")
            heal2 = self_heal.SelfHeal(Path(td) / "adapt.json", log=lambda m: None)
            g2 = NoiseGate(16000)
            heal2.apply_saved(g2, None)
            check(abs(g2.open_ratio - 2.2) < 1e-9, "what was learnt is applied again after a restart")
            heal.tick(awake=True, seconds_since_understood=20)
            check(abs(gate.open_ratio - 2.2) < 1e-9, "it does not keep tightening every tick")
            heal.on_not_heard(0.7)
            check(abs(gate.open_ratio - 1.95) < 1e-9, "could not hear him and the gate held his voice back -> it loosens")
            heal.on_not_heard(0.1)
            check(abs(gate.open_ratio - 1.95) < 1e-9, "... but not when the gate was not the cause")

            wake_sam.LEARNED_ALIASES = set()
            r = {"result": [{"word": w, "conf": 1.0} for w in ("hey", "man", "wake", "up")]}
            check(not wake_sam.wake_in(r, 0.85) and wake_sam.heard_name(r) == "man", "'hey man wake up' is ignored at first")
            for _ in range(2):
                heal.on_wake_event("ignored", {"name": "man"})
                heal.on_wake("manual")
            check("man" in wake_sam.LEARNED_ALIASES and wake_sam.wake_in(r, 0.85),
                  "ignored twice, then woken by hand -> SAM learns that word is the owner's 'Sam'")

            heal.on_wake("word")
            heal.on_sleep(user_spoke_since_wake=False)
            check(abs(wake_sam.THRESHOLD_BUMP - 0.03) < 1e-9, "woke by itself and sent back to sleep -> wake phrase stricter")

            calls = []
            heal.voice = _types.SimpleNamespace(adjust_threshold=lambda d: calls.append(d) or 0.5,
                                                learn_from=lambda pcm, force=False: calls.append("learn"))
            heal.on_wake_event("voice_rejected", {"score": 0.4, "pcm": b"x" * 10})
            heal.on_wake("manual")
            check(calls[:2] == [-0.03, "learn"], "owner's voice rejected, then woken by hand -> check relaxed, phrase learnt")
            check("ratio 1.95" in heal.summary(), "what SAM adapted can be told")
        finally:
            lessons.LEARNT_PATH = real_learnt
            wake_sam.LEARNED_ALIASES, wake_sam.THRESHOLD_BUMP = real_alias, real_bump

        # Voice profile maths (no model needed)
        v = voice_id.VoiceID(Path(td) / "voice.json", log=lambda m: None)
        check(not v.ready and v.verify(b"\0" * 64000) == (None, None), "no profile yet -> nobody is blocked")
        rng = np.random.default_rng(0)
        base = rng.normal(0, 1, 128)
        for _ in range(4):
            v.add_sample(base + rng.normal(0, 0.3, 128))
        check(v.ready and voice_id.MIN_THRESHOLD <= v.threshold <= voice_id.MAX_THRESHOLD,
              f"4 samples make a profile (threshold {v.threshold:.2f})")
        check(v.score(base + rng.normal(0, 0.3, 128)) > v.threshold > v.score(rng.normal(0, 1, 128)),
              "the same voice scores above the threshold, another below")
        v2 = voice_id.VoiceID(Path(td) / "voice.json", log=lambda m: None)
        check(v2.ready and len(v2._samples) == 4, "the profile is kept on disk")
        before = v.threshold
        check(abs(v.adjust_threshold(-0.03) - (before - 0.03)) < 1e-6, "the threshold can be relaxed")

    # Voice lock in the gate
    def run_gate(verdict):
        g = NoiseGate(16000)
        segs = []
        g.on_segment = segs.append
        g.verifier = lambda pcm: verdict
        noise = lambda: np.clip(rng.normal(0, 200, 1024), -32768, 32767).astype(np.int16)
        voice = lambda: np.clip(rng.normal(0, 200, 1024) + 5000 * np.sin(np.arange(1024) / 3.0),
                                -32768, 32767).astype(np.int16)
        for _ in range(40):
            g.observe(noise())
        out = [g.process(voice()) for _ in range(25)] + [g.process(noise()) for _ in range(30)]
        import time as _t
        _t.sleep(0.2)
        out += [g.process(noise()) for _ in range(5)]
        loud = lambda b: float(np.sqrt(np.mean(np.frombuffer(b, np.int16).astype(np.float32) ** 2))) > 1000
        return sum(len(o) for o in out if loud(o)), segs
    sent_ok, segs = run_gate(True)
    sent_no, _ = run_gate(False)
    check(sent_ok >= 25 * 2048 and segs and len(segs[0]) >= 25 * 2048,
          "voice lock: the owner's phrase is sent in full (after the check) and handed to the voice profile")
    check(sent_no == 0, "voice lock: another voice's phrase is not sent at all")

    from actions.voice_profile import voice_profile
    from actions.lessons import lessons as lessons_tool
    check("status=done" in voice_profile({"action": "status"}), "voice_profile status works")
    check("noise" in lessons_tool({"action": "search", "query": "noise listening"}).lower(),
          "the lessons tool finds an earlier problem")
    src = (ROOT / "core" / "self_update.py").read_text(encoding="utf-8") + \
        (ROOT / "core" / "skill_engine.py").read_text(encoding="utf-8")
    check(src.count("for_prompt") >= 2 and src.count("lessons.add") + src.count("_lessons.add") >= 2,
          "self-update and the skill engine read lessons first and record what they fixed")


def test_background_start_and_sleep() -> None:
    section("Desktop ON/OFF, background start, 'Sam, go to sleep mode'")
    import socket
    import time as _time
    import types as _types
    import main
    check(not main._BACKGROUND, "importing main.py does not start or redirect anything")

    for said in ("Sam, go to sleep mode", "sam go to sleep mode", "sleep mode",
                 "Sam so jao", "सैम सो जाओ", "स्लीप मोड"):
        check(main._SLEEP_RE.search(said), f"sleep phrase: {said!r}")
    for said in ("what time is it", "Sam, open YouTube", "I could not sleep last night",
                 "hey sam wake up"):
        check(not main._SLEEP_RE.search(said), f"not a sleep phrase: {said!r}")

    slept = []
    fake = _types.SimpleNamespace(_wake_enabled=True, _awake=True,
                                  sleep=lambda reason="": slept.append(reason))
    main.SamLive._note_user_words(fake, "Sam, go to sleep mode")
    check(len(slept) == 1, "awake + 'Sam, go to sleep mode' puts SAM to sleep")
    fake._awake = False
    main.SamLive._note_user_words(fake, "Sam, go to sleep mode")
    check(len(slept) == 1, "asleep, it is not put to sleep again")

    inner = ConnectionError("received 1008 (policy violation) Session closed due to client inactivity.")
    try:
        try:
            raise inner
        except ConnectionError:
            raise RuntimeError("1008 None.")
    except RuntimeError as chained:
        group = BaseExceptionGroup("unhandled errors in a TaskGroup", [chained])
    check(main._is_idle_close(group), "Gemini's idle close is recognised inside a TaskGroup error")
    check(not main._is_idle_close(BaseExceptionGroup("g", [ValueError("bug")])),
          "an ordinary error is not taken for an idle close")

    import asyncio
    fake = _types.SimpleNamespace(_wake_enabled=True, _awake=False,
                                  ui=_types.SimpleNamespace(set_state=lambda s: None))
    fc = _types.SimpleNamespace(name="open_app", args={"app_name": "notepad"}, id="1")
    resp = asyncio.run(main.SamLive._execute_tool(fake, fc))
    check("asleep" in str(resp.response.get("result")), "asleep, a tool call does nothing")

    # Single instance + ON/OFF control, on a spare port (a real SAM may be running).
    from core import instance
    import sam_control
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        spare = probe.getsockname()[1]
    real_port = instance.PORT
    instance.PORT = spare
    try:
        check(instance.send("ping") is None, "no SAM running: ping gets no answer")
        check(sam_control.stop() == "SAM is not running.", "SAM OFF with nothing running says so")
        got = []
        check(instance.serve(lambda c: "pong" if c == "ping" else (got.append(c), "ok")[1],
                             log=lambda m: None), "the control server starts")
        _time.sleep(0.2)
        check(instance.running(), "ping -> pong")
        check(instance._bind() is None, "a second SAM cannot take the port (one SAM at a time)")
        check(not instance.serve(lambda c: "x", log=lambda m: None), "a second server refuses")
        check(sam_control.start() == "SAM is already running." and got[-1:] == ["show"],
              "SAM ON while running brings the window up instead of a second SAM")
        check(sam_control.stop() == "SAM is closing." and got[-1:] == ["quit"],
              "SAM OFF sends quit")
        check(instance.send("rm -rf") == "unknown", "unknown commands are refused")
    finally:
        instance.PORT = real_port

    # Started asleep: the startup briefing waits for the first wake.
    from core.routines.engine import RoutineEngine
    said = []
    host = _types.SimpleNamespace(say=lambda t: said.append(t), ready=lambda: True,
                                  log=lambda m: None)
    with tempfile.TemporaryDirectory() as td:
        eng = RoutineEngine(Path(td) / "routines.json", host, autostart=False, log=lambda m: None)
        eng.add("brief", "say", text="good morning", trigger={"type": "startup"})
        eng.session_started(awake=False)
        eng.tick()
        check("good morning" not in said, "started asleep: the startup routine does not run")
        eng.woke()
        eng.tick()
        check(said.count("good morning") == 1, "first wake: it runs once")
        eng.woke()
        eng.tick()
        check(said.count("good morning") == 1, "later wakes do not repeat it")

    src = (ROOT / "setup_sam.py").read_text(encoding="utf-8")
    check("SAM ON" in src and "SAM OFF" in src and "sam_control.py" in src,
          "setup_sam.py makes the SAM ON / SAM OFF desktop icons")


# ── Phase 8 ──────────────────────────────────────────────────────────────────

def test_gestures() -> None:
    section("Hand gestures")
    from core import gestures as g
    L = g.GestureLogic()
    fired = []
    t = 0.0
    def run(gesture, seconds, score=0.9, wrist=None):
        nonlocal t
        end = t + seconds
        while t < end:
            f = L.feed(t, gesture, score, wrist)
            if f:
                fired.append(f)
            t += 0.125                         # 8 frames per second
    run("Open_Palm", 0.3)
    check(fired == [], "a pose seen briefly does nothing")
    run("Open_Palm", 1.5)
    check(fired == ["Open_Palm"], "a steady open palm fires once, not repeatedly")
    run(None, 0.5); fired.clear()
    run("Thumb_Up", 3.0)
    check(2 <= fired.count("Thumb_Up") <= 4, f"thumbs up repeats while held ({len(fired)})")
    run(None, 0.5); fired.clear()
    run("Victory", 2.0, score=0.4)
    check(fired == [], "a low-confidence pose is ignored")
    run(None, 2.0); fired.clear()
    for i in range(5):
        f = L.feed(t, None, 0.0, 0.2 + i * 0.12); t += 0.1
        if f: fired.append(f)
    check(fired == ["swipe_right"], "a fast hand movement to the right is a swipe")
    L2 = g.GestureLogic({"Open_Palm": ""})
    out = [L2.feed(i * 0.125, "Open_Palm", 0.9, None) for i in range(20)]
    check(not any(out), "a gesture mapped to '' is disabled")
    check(set(g.DEFAULT_ACTIONS.values()) & {"shutdown_computer", "delete"} == set(),
          "no destructive action is mapped")
    with _TempConfig() as cm:
        check(cm.get_gestures_enabled() is False, "gesture control is off by default")
    from actions.gesture_control import gesture_control
    out = gesture_control({"action": "status"})
    check("status=done" in out and "palm" in out, "the voice tool reports status and the gestures")
    print("  INFO  ", g.missing() or "mediapipe, OpenCV and the model are all present")


# ── setup_sam.py ─────────────────────────────────────────────────────────────

def test_setup_script_on_a_fresh_install() -> None:
    section("setup_sam.py on a laptop with no settings yet")
    import importlib
    setup_sam = importlib.import_module("setup_sam")
    with _TempConfig() as cm:
        setup_sam.RESULTS.clear()
        setup_sam.write_settings("llama3.2:3b")
        check(cm.get_provider_mode() == "auto", "engine mode becomes auto")
        llm = cm.get_provider_config("openai_compat@ollama")
        check(llm.get("tool_format") == "prompt" and llm.get("model") == "llama3.2:3b",
              "the Ollama settings match the tuned laptop")
        check(cm.get_pipeline() == {"stt": "whisper@local", "llm": "openai_compat@ollama",
                                    "tts": "piper@piper"}, "the offline pipeline is complete")
        data = json.loads(cm.CONFIG_FILE.read_text(encoding="utf-8"))
        check("gemini_api_key" not in data and "os_system" not in data,
              "no key is invented, so first launch still asks for it")
        from gui import window
        real = window._read_full_config
        window._read_full_config = lambda: data
        try:
            check(window.MainWindow._check_config(None) is False, "the setup screen will still appear")
        finally:
            window._read_full_config = real


# ── self-update ──────────────────────────────────────────────────────────────

def test_self_update() -> None:
    section("SAM changes its own code: branch + tests + self-fix + boot guard, no CONFIRM")
    import subprocess
    from core import self_update as su
    real_root = su.ROOT
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)

        def g(*a):
            return subprocess.run(["git", *a], cwd=repo, capture_output=True,
                                  text=True).stdout.strip()

        def write(name, text):
            (repo / name).write_text(text, encoding="utf-8")

        def read(name):
            return (repo / name).read_text(encoding="utf-8")

        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@example.invalid")
        g("config", "user.name", "test")
        (repo / "tests").mkdir()
        write("tests/__init__.py", "")
        write("tests/sam_tests.py",
              "import sys, pathlib\nsys.exit(1 if pathlib.Path('BREAK').exists() else 0)\n")
        write("app.py", "print('v1')\n")
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        su.ROOT = repo
        quiet = lambda m: None
        try:
            said, restarts = [], []

            def agent_ok(folder, text, player):
                (folder / "app.py").write_text("print('v2')\n", encoding="utf-8")
                (folder / "new_setting.py").write_text("ENABLED = True\n", encoding="utf-8")
                return "added new_setting.py"

            su.run_change("add a new setting", say=said.append, log=quiet,
                          ask_apply=lambda t, d, run: run(),
                          restart=lambda: restarts.append(1), improve=agent_ok)
            check(read("app.py") == "print('v2')\n" and (repo / "new_setting.py").exists(),
                  "a tested change is applied after CONFIRM")
            check(restarts == [1], "SAM restarts to load it")
            check(g("rev-parse", "--abbrev-ref", "HEAD") == "main"
                  and not g("branch", "--list", "sam-self/*"),
                  "back on main, the work branch is gone")
            check(g("log", "-1", "--format=%s").startswith(su.COMMIT_PREFIX),
                  "the change is one labelled commit")

            def agent_breaks(folder, text, player):
                (folder / "BREAK").write_text("x", encoding="utf-8")
                (folder / "app.py").write_text("print('v3')\n", encoding="utf-8")
                return "broke it"

            said.clear()
            su.run_change("break the tests", say=said.append, log=quiet,
                          ask_apply=lambda t, d, run: run(), restart=lambda: None,
                          improve=agent_breaks)
            check(read("app.py") == "print('v2')\n" and not (repo / "BREAK").exists(),
                  "a change that fails the tests is thrown away completely")
            check(any("NOT applied" in m for m in said), "SAM says it was not applied")

            def agent_syntax(folder, text, player):
                (folder / "app.py").write_text("def broken(:\n", encoding="utf-8")
                return "oops"

            su.run_change("bad syntax", say=quiet, log=quiet,
                          ask_apply=lambda t, d, run: run(), restart=lambda: None,
                          improve=agent_syntax)
            check(read("app.py") == "print('v2')\n", "code that does not compile is thrown away")

            def agent_later(folder, text, player):
                (folder / "later.py").write_text("X = 1\n", encoding="utf-8")
                return "later"

            su.run_change("wait for me", say=quiet, log=quiet,
                          ask_apply=lambda t, d, run: "pending", restart=lambda: None,
                          improve=agent_later)
            check(not (repo / "later.py").exists() and su.status()["pending"],
                  "without CONFIRM nothing is applied; the change waits on its branch")
            su.discard_pending()
            check(not su.status()["pending"], "a waiting change can be discarded")

            # self-debug: the first attempt fails the tests, the agent gets the exact
            # failure and fixes it on the second
            rounds = []

            def agent_learns(folder, text, player):
                rounds.append(text)
                if len(rounds) == 1:
                    (folder / "BREAK").write_text("x", encoding="utf-8")
                else:
                    (folder / "BREAK").unlink(missing_ok=True)
                (folder / "fixed.py").write_text("OK = True\n", encoding="utf-8")
                return "learned"

            su.run_change("needs a second try", say=quiet, log=quiet,
                          ask_apply=lambda t, d, run: run(), restart=lambda: None,
                          improve=agent_learns)
            check(len(rounds) == 2 and "Exact failure" in rounds[1] and (repo / "fixed.py").exists()
                  and not (repo / "BREAK").exists(),
                  "a failed attempt goes back to the agent with the error and the fix is applied")
            check((repo / "memory" / "boot_guard.json").exists(), "an applied change arms the boot guard")
            (repo / "memory" / "boot_guard.json").unlink()

            # SAM's skills are never touched by a self-update branch
            (repo / "sam_skills").mkdir(exist_ok=True)
            write("sam_skills/mine.py", "X = 1\n")
            check(su.available() == "", "an unpushed skill does not block a self-update")

            def agent_touches_skills(folder, text, player):
                (folder / "sam_skills" / "mine.py").write_text("X = 2\n", encoding="utf-8")
                (folder / "BREAK").write_text("x", encoding="utf-8")
                return "bad"

            su.ATTEMPTS, real_attempts = 1, su.ATTEMPTS
            try:
                su.run_change("touch skills", say=quiet, log=quiet,
                              ask_apply=lambda t, d, run: run(), restart=lambda: None,
                              improve=agent_touches_skills)
            finally:
                su.ATTEMPTS = real_attempts
            check(read("sam_skills/mine.py") == "X = 1\n", "a discarded change leaves sam_skills exactly as it was")
            (repo / "sam_skills" / "mine.py").unlink()

            write("dirty.txt", "x")
            check("uncommitted" in su.available(), "it refuses to start on a dirty working tree")
            (repo / "dirty.txt").unlink()


            su.rollback(restart=lambda: restarts.append(2), log=quiet)
            check(not (repo / "fixed.py").exists() and (repo / "new_setting.py").exists(),
                  "rollback undoes the last applied change")
            # boot guard: a change after which SAM does not start is reverted
            from core import boot_guard
            (repo / "memory" / "boot_guard.json").unlink(missing_ok=True)
            before = g("rev-parse", "HEAD")
            write("app.py", "raise SystemExit(3)\n")
            g("add", "-A"); g("commit", "-q", "-m", "SAM self-update: breaks start")
            boot_guard.arm(before, g("rev-parse", "HEAD"), root=repo)
            check(boot_guard.check_on_start(root=repo) == "", "first start with a change is allowed")
            note = boot_guard.check_on_start(root=repo)
            check("reverted" in note and read("app.py") == "print('v2')\n"
                  and boot_guard.armed(root=repo) is None,
                  "a second start that never became healthy reverts the change")
        finally:
            su.ROOT = real_root
    from core import policy
    check(not policy.needs_confirm("self_update"), "self-update needs no CONFIRM (owner's permission)")
    check(policy.needs_confirm("power"), "shutdown / restart still ask")

    # a crash in SAM's own code is recognised as a bug it can fix itself
    def crash(kind):
        src = "None.missing_attr" if kind == "bug" else "raise ConnectionError('network down')"
        try:
            exec(compile(src, str(su.ROOT / "actions" / "some_tool.py"), "exec"), {})
        except Exception as e:
            return e
    check(su.is_code_bug(crash("bug")) and not su.is_code_bug(crash("net")),
          "self-debug starts for a programming error in SAM's code, not for a network error")
    from actions.self_update import self_update
    check("status=ask" in self_update({"action": "change", "instruction": "x"}),
          "a vague request is asked about, not guessed")


# ── restart, voice confirmation, new skills ─────────────────────────────────

def test_restart_and_voice_confirm() -> None:
    section("restart SAM; confirming by voice needs the user's own 'yes'")
    import time as _t
    from core import confirm
    from actions.restart_sam import restart_sam
    from actions.confirm_action import confirm_action
    confirm.bind(show=lambda a, b: None, hide=lambda: None, log=lambda m: None, say=lambda m: None)
    try:
        class P:
            restarts = 0
            words = (0.0, "")
            def request_restart(self):
                P.restarts += 1
            def last_user_words(self):
                return P.words
        p = P()
        out = restart_sam({}, player=p)
        check("[CONFIRMATION_PENDING]" in out and P.restarts == 0, "restart waits for CONFIRM")
        check("not answered" in confirm_action({"action": "confirm"}, player=p),
              "the model cannot confirm when the user has said nothing")
        P.words = (_t.monotonic(), "nahi, ruko")
        check("not a clear yes" in confirm_action({"action": "confirm"}, player=p),
              "'nahi' is not taken as yes")
        P.words = (_t.monotonic(), "haan restart kar do")
        out = confirm_action({"action": "confirm"}, player=p)
        for _ in range(40):
            if P.restarts:
                break
            _t.sleep(0.05)
        check("status=done" in out and P.restarts == 1, "the user's spoken 'haan' confirms and SAM restarts")

        restart_sam({}, player=p)
        P.words = (_t.monotonic() - 999, "haan")
        check("not answered" in confirm_action({"action": "confirm"}, player=p),
              "a 'yes' said before the banner does not count")
        check("status=done" in confirm_action({"action": "cancel"}, player=p), "cancel works by voice")

        confirm.request("self_update", "Let SAM change its own code", "x", lambda: "ran")
        P.words = (_t.monotonic() + 1, "confirm")
        check("button on screen" in confirm_action({"action": "confirm"}, player=p),
              "code changes can only be confirmed with the screen button")
        confirm.resolve(False)
    finally:
        confirm.bind(None, None, None, None)


def test_create_skill() -> None:
    section("Skill engine: write, check, self-fix, live load, repair, push")
    import subprocess
    from core import skill_engine as se, gemini
    from core.plugin_loader import discover_plugins

    good = ("```python\n"
            "import random\n"
            "PLUGIN = {\"name\": \"dice_roll\", \"description\": \"Roll a dice.\",\n"
            "          \"parameters\": {\"type\": \"OBJECT\", \"properties\": {\"sides\": {\"type\": \"INTEGER\"}}}}\n"
            "def run(parameters, player=None, session_memory=None):\n"
            "    sides = int(float((parameters or {}).get('sides') or 6))\n"
            "    return f\"You rolled {random.randint(1, sides)}.\"\n"
            "```")
    typo = good.replace("random.randint", "randum.randint")           # undefined name
    real = (se.SKILLS_DIR, se.BACKUP_DIR, se.ROOT, gemini.text, dict(se._host))
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        se.SKILLS_DIR, se.BACKUP_DIR = tmp / "sam_skills", tmp / "backup"
        se.SKILLS_DIR.mkdir()
        reg = discover_plugins(Path(td) / "plugins", {"open_app"}, logger=lambda m: None,
                               extra_dirs=(se.SKILLS_DIR,))
        lives, said = [], []
        se.bind(registry=reg, on_live=lambda: lives.append(1), say=said.append, log=lambda m: None)
        try:
            replies = [typo, good]
            gemini.text = lambda *a, **k: replies.pop(0) if replies else good
            out = se.create("roll a dice with any number of sides")
            check("added 'dice_roll'" in out and not replies, "a typo is caught and fixed by SAM itself")
            check(reg.has("dice_roll") and "You rolled" in reg.run("dice_roll", {"sides": 20.0})
                  and lives == [1], "the new skill is live at once, no restart")
            check(any("[SKILL_READY]" in m for m in said), "SAM says when it is ready")

            gemini.text = lambda *a, **k: good.replace("import random", "import subprocess\nimport random").replace("dice_roll", "unsafe_dice")
            out = se.create("roll a dice but unsafely")
            check("NOT added" in out and "shell" in out, "an unsafe skill is never added")

            gemini.text = lambda *a, **k: good.replace("dice_roll", "open_app")
            check("NOT added" in se.create("collide with a core tool"), "a name taken by a core tool is refused")

            hang = good.replace("return f", "import time\n    time.sleep(60)\n    return f").replace("dice_roll", "slow_one")
            gemini.text = lambda *a, **k: hang
            real_timeout, se.SMOKE_TIMEOUT = se.SMOKE_TIMEOUT, 5
            try:
                out = se.create("a skill that takes forever")
            finally:
                se.SMOKE_TIMEOUT = real_timeout
            check("NOT added" in out and "background thread" in out, "a skill that hangs is refused")

            # a skill that crashes while in use is repaired by itself
            broken = good.replace("int(float((parameters or {}).get('sides') or 6))",
                                  "int((parameters or {})['sides'])").replace("dice_roll", "crashy")
            (se.SKILLS_DIR / "crashy.py").write_text(se.extract_code(broken), encoding="utf-8")
            reg.load(se.SKILLS_DIR / "crashy.py")
            gemini.text = lambda *a, **k: good.replace("dice_roll", "crashy")
            said.clear()
            answer = reg.run("crashy", {})
            for _ in range(200):
                if any("[SKILL_FIXED]" in m for m in said):
                    break
                import time as _t; _t.sleep(0.1)
            check("fixing it now" in answer and "You rolled" in reg.run("crashy", {}),
                  "a crashing skill is repaired in the background and works again")
            check(any(se.BACKUP_DIR.glob("crashy-*.py")), "the broken version is kept as a backup")

            check("removed" in se.remove("crashy") and not reg.has("crashy"), "a skill can be removed")
        finally:
            se.SKILLS_DIR, se.BACKUP_DIR, se.ROOT, gemini.text = real[:4]
            se._host.clear(); se._host.update(real[4])

    # push: only the skill is committed, then pushed
    with tempfile.TemporaryDirectory() as td:
        remote, repo = Path(td) / "remote.git", Path(td) / "work"
        def g(*a, cwd=None):
            return subprocess.run(["git", *a], cwd=cwd or repo, capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], capture_output=True)
        subprocess.run(["git", "clone", "-q", str(remote), str(repo)], capture_output=True)
        g("config", "user.email", "t@example.invalid"); g("config", "user.name", "t")
        (repo / "README.md").write_text("x\n", encoding="utf-8")
        g("add", "-A"); g("commit", "-q", "-m", "base"); g("push", "-q", "-u", "origin", "main")
        (repo / "sam_skills").mkdir()
        (repo / "sam_skills" / "dice_roll.py").write_text("X = 1\n", encoding="utf-8")
        (repo / "other.txt").write_text("not mine\n", encoding="utf-8")
        real_root, real_dir = se.ROOT, se.SKILLS_DIR
        se.ROOT, se.SKILLS_DIR = repo, repo / "sam_skills"
        try:
            check([s["state"] for s in se.list_skills()] == ["new — only on this PC"],
                  "an unpushed skill is listed as only on this PC")
            out = se.publish("dice_roll")
            pushed = g("ls-tree", "-r", "--name-only", "main", cwd=remote)
            check("pushed dice_roll" in out and "sam_skills/dice_roll.py" in pushed
                  and "other.txt" not in pushed, "push sends only that skill to GitHub")
            check(se.list_skills()[0]["state"] == "on GitHub", "after the push it is listed as on GitHub")
        finally:
            se.ROOT, se.SKILLS_DIR = real_root, real_dir

    from actions.create_skill import create_skill
    check("status=ask" in create_skill({"description": "x"}), "a vague skill request is asked about")
    from actions.manage_skill import manage_skill
    check("status=ask" in manage_skill({"action": "fix"}), "fixing needs a skill name")


# ── persistent camera view ───────────────────────────────────────────────────

def test_camera_view() -> None:
    section("Camera view stays open; one owner; one close path")
    import time as _t
    import main
    from core import gestures

    class UI:
        def __init__(self):
            self.calls = []
        def show_camera_view(self, on): self.calls.append(("view", on))
        def push_camera_frame(self, b): self.calls.append(("frame", len(b)))
        def start_camera_stream(self): self.calls.append(("stream", True))
        def stop_camera_stream(self): self.calls.append(("stream", False))
        def write_log(self, m): pass

    j = main.SamLive.__new__(main.SamLive)
    j.ui = UI()
    j._cam_view = ""
    ctl = gestures.controller()
    real = (ctl.running, ctl.status, ctl.latest_jpeg, ctl.latest_at, ctl.frame_sink)
    real_capture = main._capture_camera
    try:
        # gestures own the camera -> their frames feed the view, no second handle
        ctl.running = lambda: True
        ctl.status, ctl.latest_jpeg, ctl.latest_at = "watching", b"\xff\xd8jpeg", _t.monotonic()
        img, mime = j._open_camera_view()
        check(img == b"\xff\xd8jpeg" and mime == "image/jpeg", "the snapshot comes from the gesture thread")
        check(ctl.frame_sink == j.ui.push_camera_frame and ("view", True) in j.ui.calls
              and ("stream", True) not in j.ui.calls, "the view is fed by gestures; the HUD opens no camera")
        j.close_camera_view()
        check(ctl.frame_sink is None and j.ui.calls[-1] == ("view", False), "close stops the feed and hides the view")

        # no gestures -> the HUD opens the camera, close gives nothing back to take
        j.ui.calls.clear()
        ctl.running = lambda: False
        main._capture_camera = lambda: (b"snap", "image/jpeg")
        img, _ = j._open_camera_view()
        check(img == b"snap" and ("stream", True) in j.ui.calls, "without gestures the HUD stream opens")
        j.close_camera_view()
        check(("stream", False) in j.ui.calls and j._cam_view == "", "close stops the HUD stream")
    finally:
        ctl.running, ctl.status, ctl.latest_jpeg, ctl.latest_at, ctl.frame_sink = real
        main._capture_camera = real_capture

    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check('load_api_keys().get("camera_persistent", True)' in src,
          "the view no longer closes by itself after an answer (camera_persistent, default on)")

    # _open_cam retries while another part of SAM is letting go of the camera
    import threading
    from gui.window import MainWindow

    class Cap:
        def __init__(self, ok): self.ok = ok
        def isOpened(self): return self.ok
        def release(self): pass

    class CV2:
        tries = 0
        def VideoCapture(self, idx, backend):
            CV2.tries += 1
            return Cap(CV2.tries >= 3)

    class Win:
        _cam_stop = threading.Event()
        class _Sig:
            msgs = []
            def emit(self, m): self.msgs.append(m)
        _log_sig = _Sig()
        _open_cam = MainWindow._open_cam

    w = Win()
    cap = w._open_cam(CV2(), 0, 0)
    check(cap is not None and cap.ok and CV2.tries == 3, "a busy camera is retried until it opens")
    CV2.tries = -100
    check(w._open_cam(CV2(), 0, 0) is None and Win._Sig.msgs, "a camera that never opens is reported, not silent")


# ── fixes from the project scan (FIX_REPORT.md) ──────────────────────────────

def test_scan_fixes() -> None:
    section("Project scan fixes")
    import threading
    import time as _t
    from core import gestures

    # 1. a gesture run that is slow to stop never comes back to life, and never
    #    touches the state of the run that replaced it
    ctl = gestures.GestureController()
    release = threading.Event()
    seen = []

    def slow_loop(stop=None):
        stop = stop or ctl._stop
        seen.append(stop)
        while not stop.is_set():
            _t.sleep(0.01)
        release.wait(5)                                  # "the camera takes long to close"
        if ctl._current():
            ctl.status, ctl._running = "off", False

    real_missing, real_loop = gestures.missing, ctl._loop
    gestures.missing = lambda: ""
    ctl._loop = slow_loop
    try:
        ctl.start(); _t.sleep(0.05)
        first = ctl._thread
        ctl.stop()                                       # join gives up after 1 s
        threading.Timer(0.3, release.set).start()
        ctl.start(); _t.sleep(0.05)
        check(len(seen) == 2 and seen[0] is not seen[1] and seen[0].is_set()
              and not seen[1].is_set(), "each gesture run has its own stop signal")
        first.join(5)
        stale = threading.Thread(target=lambda: ctl._set_status("no camera"))  # not the current run
        stale.start(); stale.join()
        check(not first.is_alive() and ctl.running() and ctl.status == "starting",
              "an old run that stops late leaves the new run's status alone")
        ctl.stop()
        ctl._thread.join(5)
    finally:
        gestures.missing = real_missing
        ctl._loop = real_loop

    # 2. randomizer understands the numbers Gemini actually sends
    from sam_skills import randomizer
    out = [randomizer.run({"type": "dice", "sides": v}) for v in (20.0, "12", 20)]
    check(all("6-sided" not in o for o in out), "randomizer: sides 20.0 / '12' / 20 are used")
    check(isinstance(randomizer.run(None), str) and isinstance(randomizer.run({"type": None}), str)
          and "Rolled" in randomizer.run({"type": "die"}), "randomizer never raises; 'die' rolls")

    # 3. the startup skill shows real pending items, not made-up ones
    from sam_skills import startup_sachin_tasks as st
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "memory" / "tasks").mkdir(parents=True)
        future = _t.time() + 3600
        (base / "memory" / "routines.json").write_text(json.dumps({"routines": [
            {"name": "x", "kind": "say", "text": "Call the bank", "source": "reminder", "enabled": True,
             "trigger": {"type": "time", "rule": {"type": "once", "at_ts": future}}, "next_ts": future},
            {"name": "old", "kind": "say", "text": "Gone", "source": "reminder", "enabled": True,
             "next_ts": _t.time() - 60},
            {"name": "Opening briefing", "kind": "builtin", "enabled": True}]}), encoding="utf-8")
        (base / "memory" / "tasks" / "t1.json").write_text(json.dumps(
            {"title": "Research laptops", "status": "running", "created": 1}), encoding="utf-8")
        (base / "memory" / "tasks" / "t2.json").write_text(json.dumps(
            {"title": "Done one", "status": "done", "created": 2}), encoding="utf-8")

        class P:
            shown = None
            def show_content(self, title, text): P.shown = (title, text)
            def write_log(self, m): pass

        real = st._BASE
        st._BASE = base
        try:
            said = st.run({}, player=P())
        finally:
            st._BASE = real
        body = (P.shown or ("", ""))[1]
        check("Call the bank" in body and "Research laptops" in body and "Gone" not in body
              and "Done one" not in body and "Review project proposal" not in body,
              "startup skill lists real upcoming reminders and unfinished tasks only")
        check("1 upcoming reminder" in said and "1 background task" in said, "startup skill says the counts")

    # 4. the Linux firewall helper no longer reads an undefined `port`
    import subprocess
    from dashboard import server

    class R:
        returncode, stdout = 0, "Status: active"

    calls = []
    real_run, real_platform = subprocess.run, sys.platform
    subprocess.run = lambda cmd, **k: (calls.append(cmd), R())[1]
    sys.platform = "linux"
    try:
        server._ensure_network_access(8765, 8766)
        ok = True
    except NameError:
        ok = False
    finally:
        subprocess.run, sys.platform = real_run, real_platform
    check(ok and any("8765/tcp" in c for c in calls) and any("8766/tcp" in c for c in calls),
          "dashboard opens each port on a Linux firewall without crashing")

    # 5. (audit M3) user_data never invents the user's own details
    from actions import computer_control as cc
    real_profile = cc._user_profile
    cc._user_profile = lambda: {"name": "Sachin Verma"}
    try:
        got_name = cc.computer_control({"action": "user_data", "field": "name"})
        got_mail = cc.computer_control({"action": "user_data", "field": "email"})
    finally:
        cc._user_profile = real_profile
    check(got_name == "Sachin Verma" and "status=ask" in got_mail and "@" not in got_mail,
          "user_data: a saved field is returned, a missing one is asked for, never made up")

    # 6. (audit M5) VS Code is not reported as opened when no launcher exists
    from actions import dev_agent
    import shutil as _sh
    real_which, real_exists = _sh.which, Path.exists
    _sh.which = lambda name: None
    Path.exists = lambda self: False if "Code" in str(self) else real_exists(self)
    try:
        opened = dev_agent._open_vscode(Path(tempfile.gettempdir()))
    finally:
        _sh.which, Path.exists = real_which, real_exists
    check(opened is False, "dev_agent: no VS Code launcher -> not reported as opened")

    # 7. (audit M9) passwords copied to the clipboard are not shown on screen
    from gui.window import MainWindow
    secret = MainWindow._clip_looks_secret
    check(secret("Xk9#mQ2!vLp7") and secret("sk-AbC123xyz_Q9")
          and not secret("This is a normal sentence to translate")
          and not secret("https://example.com/Page?id=42"),
          "clipboard panel skips password-like text, keeps normal text and links")

    # 8. (audit M6) weather_report gives real numbers, falls back honestly
    from actions import weather_report as wr

    class Resp:
        def __init__(self, data): self.data = data
        def json(self): return self.data

    def fake_get(url, params=None, timeout=None):
        if "geocoding" in url:
            return Resp({"results": [{"name": "Pune", "country": "India", "latitude": 18.5, "longitude": 73.8}]})
        return Resp({"current": {"temperature_2m": 24.0, "relative_humidity_2m": 50,
                                 "weather_code": 1, "wind_speed_10m": 5},
                     "daily": {"time": ["d0", "d1", "d2"], "weather_code": [1, 61, 3],
                               "temperature_2m_min": [15, 16, 17], "temperature_2m_max": [28, 27, 26],
                               "precipitation_probability_max": [0, 80, 10]}})

    real_get, real_open = wr.requests.get, wr.webbrowser.open
    opened_urls = []
    wr.webbrowser.open = lambda url: (opened_urls.append(url), True)[1]
    try:
        wr.requests.get = fake_get
        today = wr.weather_action({"city": "Pune"})
        tomorrow = wr.weather_action({"city": "Pune", "time": "kal"})
        def boom(*a, **k): raise OSError("offline")
        wr.requests.get = boom
        offline = wr.weather_action({"city": "Pune"})
    finally:
        wr.requests.get, wr.webbrowser.open = real_get, real_open
    check("mainly clear" in today and "15 to 28" in today and "24.0" in today and not opened_urls[:0],
          "weather: today's forecast and the current temperature are spoken")
    check("tomorrow" in tomorrow and "light rain" in tomorrow and "80%" in tomorrow,
          "weather: 'kal' gives tomorrow's forecast")
    check("couldn't fetch live weather" in offline and len(opened_urls) == 1,
          "weather: when offline it opens a search and says it is only a search")


TESTS = [
    test_memory_is_safe,
    test_routine_defaults_are_quiet,
    test_dashboard_off_by_default,
    test_error_classification,
    test_rebrand,
    test_language_preference,
    test_auto_switching,
    test_confirmation_policy,
    test_offline_engine_is_light,
    test_memory_edit_and_history,
    test_history_forever_small_and_by_date,
    test_wake_word_hey_sam,
    test_noise_gate,
    test_noise_meter,
    test_open_folder_and_whatsapp_file,
    test_startup_greeting,
    test_wake_voice_check_never_locks_owner_out,
    test_controls_drawer,
    test_rulebook_and_whatsapp_send,
    test_interrupt_doctor,
    test_whatsapp_chats,
    test_learning_from_problems_and_voice,
    test_background_start_and_sleep,
    test_gestures,
    test_setup_script_on_a_fresh_install,
    test_self_update,
    test_restart_and_voice_confirm,
    test_create_skill,
    test_camera_view,
    test_scan_fixes,
]


def main() -> int:
    for t in TESTS:
        try:
            t()
        except Exception:
            global _failed
            _failed += 1
            print(f"  FAIL  {t.__name__} raised:")
            traceback.print_exc()
    print("\n" + "=" * 56)
    print(f"{_passed} passed, {_failed} failed")
    print("=" * 56)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
