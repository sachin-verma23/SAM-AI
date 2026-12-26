"""
Interrupt doctor — SAM works out WHY it was cut off and fixes that cause,
for the situation it is in.

On 2026-12-26 SAM was cut off mid-answer ~95 times in one evening, for three
different reasons that each need a different fix:

    cause                         seen    what fixes it
    ----------------------------  ------  -------------------------------------
    its own echo (false barge-in)   55    make interrupting harder — for THIS
                                          speaker/headphone (each learns its own)
    someone else talking (TV,       ?     ignore voices that are clearly not the
      people in the room)                 owner's (only with a voice profile)
    the connection dropped          39    server busy (1011) twice → rest that
      (network 1006 / server 1011)        model, use the next; network blips
                                          → reconnect at once; either way, if
                                          an answer was cut, give it again

Everything learnt is saved in memory/adaptations.json (through core/self_heal)
and re-applied at start; each fix is logged as a lesson (core/lessons), so
"tumne khud se kya seekha?" lists it.

Pure logic — main.py calls it and carries out what it returns. Never raises.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

BASE_RATIO = 2.0             # barge-in: mic must be this x the learnt echo coupling
RATIO_UP, RATIO_DOWN = 1.3, 0.93
RATIO_MAX = 6.0
FALSE_LIMIT, FALSE_WINDOW = 3, 600.0      # false barge-ins in 10 min → pause for the session
OTHER_VOICE_MARGIN = 0.08    # reject a barge-in only when clearly below the owner's threshold
BUSY_LIMIT, BUSY_WINDOW = 2, 600.0        # server-busy drops of one model in 10 min → rest it
BUSY_REST_S = 600.0
NET_LIMIT, NET_WINDOW = 3, 600.0          # network drops in 10 min → tell the user once
RESUME_MAX_AGE_S = 60.0      # a cut answer older than this is not worth repeating


def classify(err: str) -> str:
    """'busy' (server overloaded), 'network' (the line dropped) or 'other'."""
    e = (err or "").lower()
    if any(k in e for k in ("1011", "high demand", "overloaded", "unavailable", "503")):
        return "busy"
    if any(k in e for k in ("1006", "1236", "abnormal closure", "no close frame",
                            "connectionclosed", "connection reset", "timed out",
                            "timeout", "network", "getaddrinfo", "connection aborted")):
        return "network"
    return "other"


class InterruptDoctor:
    def __init__(self, heal=None, log: Callable[[str], None] = print,
                 now: Callable[[], float] = time.monotonic):
        self.heal = heal               # core.self_heal.SelfHeal (data + _save + _learnt) or None
        self._log = log
        self._now = now
        self._false: list[float] = []
        self._busy: dict[str, list[float]] = {}
        self._net: list[float] = []
        self._told_net = False
        self.barge_paused = False

    # ── storage (self_heal's adaptations file) ───────────────────────────────
    def _data(self) -> dict:
        return self.heal.data if self.heal is not None else {}

    def _save(self) -> None:
        if self.heal is not None:
            try:
                self.heal._save()
            except Exception:
                pass

    def _learn(self, lesson: str, what: str) -> None:
        self._log(f"[InterruptDoctor] {what}")
        if self.heal is not None:
            try:
                self.heal._learnt(lesson, what)
            except Exception:
                pass

    # ── barge-in: per output device ──────────────────────────────────────────
    @staticmethod
    def _key(device: Optional[str]) -> str:
        return (device or "default").strip().lower()[:80] or "default"

    def ratio_for(self, device: Optional[str]) -> float:
        """The barge-in ratio learnt for this speaker / headset."""
        by = self._data().get("barge_ratio_by_device") or {}
        try:
            return max(BASE_RATIO, min(RATIO_MAX, float(by.get(self._key(device), BASE_RATIO))))
        except (TypeError, ValueError):
            return BASE_RATIO

    def _set_ratio(self, device: Optional[str], value: float) -> float:
        value = round(max(BASE_RATIO, min(RATIO_MAX, value)), 2)
        d = self._data()
        d.setdefault("barge_ratio_by_device", {})[self._key(device)] = value
        self._save()
        return value

    def on_barge(self, real: bool, device: Optional[str]) -> float:
        """A barge-in was proven real (the owner spoke) or false (nothing new
        was heard, or only SAM's own words). False → harder for this device;
        real → a little easier again, so a fix made in a loud moment does not
        stay forever. Returns the new ratio."""
        cur = self.ratio_for(device)
        if real:
            new = self._set_ratio(device, cur * RATIO_DOWN) if cur > BASE_RATIO else cur
            return new
        new = self._set_ratio(device, cur * RATIO_UP)
        now = self._now()
        self._false = [t for t in self._false if now - t < FALSE_WINDOW] + [now]
        self._learn("false-barge-in",
                    f"I stopped for my own echo on '{self._key(device)}', so interrupting me "
                    f"there is now harder (x{new})")
        if len(self._false) >= FALSE_LIMIT and not self.barge_paused:
            self.barge_paused = True
            self._learn("false-barge-in",
                        "my own voice kept interrupting me, so I paused interrupting for this "
                        "session — earphones fix this for good")
        return new

    def other_voice(self, verdict: Optional[bool], score: Optional[float],
                    threshold: Optional[float]) -> bool:
        """True when a barge-in voice is clearly NOT the owner (and should be
        ignored). Unsure (no profile, too short, close call) → False: the owner
        must always be able to interrupt."""
        if verdict is not False or score is None or threshold is None:
            return False
        if score < threshold - OTHER_VOICE_MARGIN:
            self._learn("other-voice-barge-in",
                        f"someone else's voice tried to interrupt me (match {score:.2f}), so I kept going")
            return True
        return False

    # ── connection drops ─────────────────────────────────────────────────────
    def on_drop(self, err: str, model: str, mid_answer: bool) -> dict:
        """The live session died. Returns what main should do:
        {kind, rest_model: seconds (0 = no), backoff: seconds or None,
         resume: bool, tell: str or None}"""
        kind = classify(err)
        now = self._now()
        out = {"kind": kind, "rest_model": 0.0, "backoff": None,
               "resume": bool(mid_answer and kind in ("busy", "network")), "tell": None}
        if kind == "busy":
            hits = [t for t in self._busy.get(model, []) if now - t < BUSY_WINDOW] + [now]
            self._busy[model] = hits
            out["backoff"] = 2.0
            if len(hits) >= BUSY_LIMIT:
                self._busy[model] = []
                out["rest_model"] = BUSY_REST_S
                out["backoff"] = 0.0
                self._learn("live-server-busy",
                            f"Google's server kept dropping me ({model.split('/')[-1]} busy), "
                            f"so I switched to another voice model for {int(BUSY_REST_S // 60)} minutes")
        elif kind == "network":
            self._net = [t for t in self._net if now - t < NET_WINDOW] + [now]
            out["backoff"] = 1.0                       # a blip: come straight back
            if len(self._net) >= NET_LIMIT and not self._told_net:
                self._told_net = True
                out["tell"] = ("The internet connection keeps dropping (several times in a few "
                               "minutes); that is what cuts me off. Tell the user in one short "
                               "sentence, and suggest checking the Wi-Fi.")
                self._learn("network-drops", "the internet kept dropping and cutting me off; "
                                             "I now reconnect at once and finish the cut answer")
        return out

    @staticmethod
    def resume_note(last_request: str, cut_at: float, now: float) -> Optional[str]:
        """What to tell the model after reconnecting so the cut answer is not lost."""
        if not cut_at or now - cut_at > RESUME_MAX_AGE_S:
            return None
        req = (last_request or "").strip()
        about = f" The user's last request was: \"{req[:300]}\"." if req else ""
        return ("[RESUME] The connection dropped while you were answering." + about +
                " Do not greet. In the user's language say in a few words that the line "
                "dropped, then give the answer again briefly. If it needed a tool that "
                "already ran, do not run it twice — just report.")
