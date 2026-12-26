"""
core/self_heal.py — SAM notices a problem it has had before and fixes it itself.

Each detector below watches for the SIGNAL of a lesson in knowledge/lessons.json
and runs its REMEDY. What a remedy changes is saved in memory/adaptations.json
(local), applied again at every start, and counted on the lesson
(core/lessons.seen), so SAM — and the user — can see what it learnt and how
often the problem came back.

    signal                        remedy                what it changes
    gate_open_long                tighten_gate          noise gate open ratio +0.3 (max 3.2)
    not_heard_gate_blocked        loosen_gate           noise gate open ratio -0.25 (min 1.4)
    wake_ignored_then_manual      learn_wake_alias      the word Vosk heard instead of "sam"
                                                        becomes the owner's "sam" (2 times)
    voice_rejected_then_manual    relax_voice_check     voice threshold -0.03, phrase learnt
    woke_then_slept_unused        raise_wake_threshold  "wake up" confidence +0.03 (max 3x)

"manual" means the owner woke SAM by hand (header button / WAKE NOW) right
after SAM ignored him — the clearest evidence that SAM got it wrong.
Every method is cheap and never raises.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
ADAPT_PATH = ROOT / "memory" / "adaptations.json"

GATE_OPEN_LONG_S = 12.0      # gate open this long with nothing understood
GATE_RATIO_STEP, GATE_RATIO_MAX = 0.3, 3.2
GATE_RATIO_MIN, LOOSEN_STEP = 1.4, 0.25
BLOCKED_SHARE = 0.4          # the gate held back this much of a phrase SAM could not hear
MANUAL_WINDOW_S = 20.0       # a hand wake this soon after an ignore counts against it
ALIAS_AFTER = 2              # times before a misheard word is learnt
VOICE_STEP = 0.03
WAKE_STEP, WAKE_MAX_BUMPS = 0.03, 3
UNUSED_WAKE_S = 10.0


class SelfHeal:
    def __init__(self, path: Path = ADAPT_PATH, log: Callable[[str], None] = print,
                 notify: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.path = Path(path)
        self._log = log
        self._notify = notify or (lambda m: None)
        self._clock = clock
        self._lock = threading.RLock()
        self.data = self._load()
        self.gate = None
        self.voice = None
        self._last_ignore: Optional[tuple[float, str]] = None
        self._last_reject: Optional[tuple[float, bytes]] = None
        self._woke_by_word_at = 0.0
        self._last_tighten = 0.0

    # ── saved adaptations ────────────────────────────────────────────────────
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as e:
            self._log(f"[SelfHeal] could not save: {e}")

    def apply_saved(self, gate=None, voice=None) -> None:
        """Put what was learnt before back in place (at start)."""
        from core import wake_sam
        self.gate, self.voice = gate, voice
        if gate is not None and self.data.get("gate_open_ratio"):
            gate.open_ratio = float(self.data["gate_open_ratio"])
        wake_sam.LEARNED_ALIASES = set(self.data.get("wake_aliases", []))
        wake_sam.THRESHOLD_BUMP = float(self.data.get("wake_threshold_bump", 0.0))

    def _learnt(self, lesson_id: str, what: str) -> None:
        from core import lessons
        n = lessons.seen(lesson_id, what)
        self._log(f"[SelfHeal] {what} (lesson '{lesson_id}', seen {n}x)")
        self._notify(f"SYS: Learnt — {what}")
        hist = self.data.setdefault("history", [])
        hist.append({"at": time.strftime("%Y-%m-%d %H:%M"), "lesson": lesson_id, "what": what})
        self.data["history"] = hist[-50:]
        self._save()

    # ── detectors ────────────────────────────────────────────────────────────
    def tick(self, awake: bool, seconds_since_understood: float) -> None:
        """Called every couple of seconds by main. `seconds_since_understood`:
        how long since the server last transcribed anything the user said."""
        try:
            g = self.gate
            if g is None or not awake or not getattr(g, "enabled", False):
                return
            now = self._clock()
            if (g.open_for() >= GATE_OPEN_LONG_S
                    and seconds_since_understood >= GATE_OPEN_LONG_S
                    and now - self._last_tighten > 30):
                self._last_tighten = now
                self.tighten_gate()
        except Exception as e:
            self._log(f"[SelfHeal] tick: {e}")

    def on_wake_event(self, kind: str, info: dict | None = None) -> None:
        """From core/wake_sam: 'ignored' {name}, 'voice_rejected' {score, pcm}."""
        info = info or {}
        now = self._clock()
        if kind == "ignored" and info.get("name"):
            self._last_ignore = (now, str(info["name"]))
        elif kind == "voice_rejected":
            self._last_reject = (now, info.get("pcm") or b"")
        elif kind == "woke" and self.voice is not None and info.get("pcm"):
            self.voice.submit_segment(info["pcm"])     # learns it if clearly the owner

    def on_wake(self, how: str) -> None:
        """SAM woke: how = 'word' (wake word) or 'manual' (button)."""
        now = self._clock()
        if how == "word":
            self._woke_by_word_at = now
            return
        self._woke_by_word_at = 0.0
        if self._last_reject and now - self._last_reject[0] <= MANUAL_WINDOW_S:
            pcm = self._last_reject[1]
            self._last_reject = None
            self.relax_voice_check(pcm)
        elif self._last_ignore and now - self._last_ignore[0] <= MANUAL_WINDOW_S:
            word = self._last_ignore[1]
            self._last_ignore = None
            self._count_alias(word)

    def on_sleep(self, user_spoke_since_wake: bool) -> None:
        now = self._clock()
        if (self._woke_by_word_at and not user_spoke_since_wake
                and now - self._woke_by_word_at <= UNUSED_WAKE_S):
            self.raise_wake_threshold()
        self._woke_by_word_at = 0.0

    # ── remedies ─────────────────────────────────────────────────────────────
    def tighten_gate(self) -> None:
        g = self.gate
        if g is None:
            return
        new = round(min(GATE_RATIO_MAX, g.open_ratio + GATE_RATIO_STEP), 2)
        if new <= g.open_ratio:
            return
        g.open_ratio = new
        self.data["gate_open_ratio"] = new
        self._learnt("noisy-room-stuck-listening",
                     f"the room kept my mic open, so I tightened the noise filter (ratio {new})")

    def on_not_heard(self, blocked_share: float) -> None:
        """SAM could not hear the user. If the gate held back much of what
        sounded like a voice, it is too strict for this mic — loosen it."""
        g = self.gate
        if g is None or blocked_share < BLOCKED_SHARE:
            return
        new = round(max(GATE_RATIO_MIN, g.open_ratio - LOOSEN_STEP), 2)
        if new >= g.open_ratio:
            return
        g.open_ratio = new
        self.data["gate_open_ratio"] = new
        self._learnt("gate-blocked-quiet-voice",
                     f"my noise filter was holding back your voice, so I loosened it (ratio {new})")

    def _count_alias(self, word: str) -> None:
        from core import wake_sam
        counts = self.data.setdefault("alias_counts", {})
        counts[word] = int(counts.get(word, 0)) + 1
        self._save()
        if counts[word] >= ALIAS_AFTER and word not in wake_sam.LEARNED_ALIASES:
            aliases = sorted(set(self.data.get("wake_aliases", [])) | {word})
            self.data["wake_aliases"] = aliases
            wake_sam.LEARNED_ALIASES = set(aliases)
            self._learnt("wake-them-is-hey-sam",
                         f"when you say 'Sam' I sometimes hear '{word}', so '{word}' now wakes me too")

    def relax_voice_check(self, pcm: bytes) -> None:
        v = self.voice
        if v is None:
            return
        thr = v.adjust_threshold(-VOICE_STEP)
        if pcm:
            try:
                v.learn_from(pcm, force=True)
            except Exception:
                pass
        self._learnt("voice-rejected-owner",
                     f"I did not recognise your voice, so I relaxed the voice check (threshold {thr:.2f}) and learnt that phrase")

    def raise_wake_threshold(self) -> None:
        from core import wake_sam
        bumps = int(self.data.get("wake_bumps", 0))
        if bumps >= WAKE_MAX_BUMPS:
            return
        self.data["wake_bumps"] = bumps + 1
        self.data["wake_threshold_bump"] = round((bumps + 1) * WAKE_STEP, 3)
        wake_sam.THRESHOLD_BUMP = self.data["wake_threshold_bump"]
        self._learnt("false-wake", f"I woke up without being called, so the wake phrase must now be clearer "
                                   f"(+{self.data['wake_threshold_bump']:.2f})")

    def summary(self) -> str:
        d = self.data
        parts = []
        if d.get("gate_open_ratio"):
            parts.append(f"noise filter ratio {d['gate_open_ratio']}")
        if d.get("wake_aliases"):
            parts.append(f"extra 'Sam' words: {', '.join(d['wake_aliases'])}")
        if d.get("wake_threshold_bump"):
            parts.append(f"wake phrase stricter by {d['wake_threshold_bump']}")
        return "; ".join(parts) or "nothing adapted yet"
