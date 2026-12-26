"""
core/noise_gate.py — send the user's voice to Gemini, not the room.

WHY
    Gemini Live decides that you have finished speaking when the audio goes
    quiet. In a noisy room — a fan, traffic, a TV, people talking — it never
    goes quiet: the noise keeps streaming, the server keeps waiting for the end
    of your sentence, and SAM sits in LISTENING without answering. Noise that
    does get through is also "heard" as words (a real log: "Verdad? 25,0", and
    SAM rolled a die).

WHAT IT DOES
    Every mic block (1024 samples, 64 ms) is measured. The room's own level —
    the noise floor — is learnt continuously as a low percentile of the last
    few seconds, so it follows the room as it changes. A block clearly louder
    than the floor (your voice, close to the mic) opens the gate; it stays open
    through short pauses inside a sentence (HANGOVER) and the two blocks before
    the opening are sent too, so the first syllable is not cut. While closed,
    the room is sent 20 dB quieter (not cut: a voice the gate misjudges still
    gets through faintly), so the stream keeps its timing and the server sees
    the end of your turn. If it still does not, main's turn watch ends the turn
    and SAM says it could not hear.

    Pure numpy, no model, a few microseconds per block.
"""
from __future__ import annotations

import collections
import concurrent.futures
import math
import time
from typing import Callable, Optional

import numpy as np

BLOCK_HISTORY = 80          # ~5 s of 64 ms blocks to learn the floor from
FLOOR_PERCENTILE = 20
OPEN_RATIO = 1.9            # open when a block is this much louder than the floor
CLOSE_RATIO = 1.4           # inside a sentence, stay open down to this
MIN_OPEN_RMS = 120.0        # never open on a level a voice cannot be (int16 RMS)
VOICE_LIKE_RATIO = 1.35     # louder than the room: maybe a voice (for the stats below)
ATTENUATION = 0.1           # closed: the room is sent 20 dB quieter, not cut — a voice
                            # the gate misjudged still reaches the server, faintly
# 2026-12-26: first version (ratio 2.6, closed = zeros) blocked the owner's voice on
# a laptop mic in a room at RMS ~190 — SAM heard nothing (lesson gate-blocked-quiet-voice).
HANGOVER_S = 0.45           # pause inside a sentence that keeps the gate open
PREROLL_BLOCKS = 2
VERIFY_S = 1.0              # voice lock: speech held back this long to check the voice
MAX_SEGMENT_S = 12.0        # a phrase handed to on_segment is capped at this


# The room's noise floor (int16 RMS) → a verdict for the noise meter on the
# window. Measured on a laptop mic: a quiet room ~150-250, a fan or TV nearby
# ~400-700, a market / traffic / loud music above ~1500.
ROOM_LEVELS = ((300.0, "QUIET"), (700.0, "OK"), (1500.0, "NOISY"))


def room_verdict(floor: float) -> str:
    """QUIET | OK | NOISY | LOUD for a noise floor (int16 RMS)."""
    for limit, name in ROOM_LEVELS:
        if floor < limit:
            return name
    return "LOUD"


def to_db(rms: float) -> float:
    """int16 RMS → dBFS (silence is -90)."""
    return 20.0 * math.log10(max(rms, 1.0) / 32768.0)


def _rms(block: np.ndarray) -> float:
    a = block.astype(np.float32).ravel()
    return float(np.sqrt(np.mean(a * a))) if a.size else 0.0


class NoiseGate:
    """`open_ratio` can be raised at run time (core/self_heal tightens it in a
    room that keeps the gate open). `on_segment(pcm)` receives each finished
    phrase. `verifier(pcm) -> True/False/None` turns on the voice lock: a phrase
    is held for VERIFY_S, checked on a worker thread, then sent or dropped."""

    def __init__(self, sample_rate: int = 16000, enabled: bool = True,
                 open_ratio: float = OPEN_RATIO):
        self.sample_rate = sample_rate
        self.enabled = enabled
        self.open_ratio = open_ratio
        self.on_segment: Optional[Callable[[bytes], None]] = None
        self.verifier: Optional[Callable[[bytes], Optional[bool]]] = None
        self._levels: collections.deque = collections.deque(maxlen=BLOCK_HISTORY)
        self._pre: collections.deque = collections.deque(maxlen=PREROLL_BLOCKS)
        self._open = False
        self._hold = 0.0
        self._opened_at = 0.0
        self._seg: list[bytes] = []
        self._seg_bytes = 0
        # voice lock
        self._state = "free"          # free | pending | pass | drop
        self._held: list[bytes] = []
        self._job: Optional[concurrent.futures.Future] = None
        self._pool: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self.rejected = 0
        # what main's turn watch and core/self_heal read
        self.last_voice_at = 0.0          # last block that was open or voice-like
        self.voice_like_blocks = 0        # voice-like blocks since reset_stats()
        self.blocked_voice_blocks = 0     # ... of which the gate held back

    def reset_stats(self) -> None:
        self.voice_like_blocks = self.blocked_voice_blocks = 0

    @property
    def floor(self) -> float:
        if not self._levels:
            return 0.0
        return float(np.percentile(np.fromiter(self._levels, float), FLOOR_PERCENTILE))

    @property
    def is_open(self) -> bool:
        return self._open

    def open_for(self) -> float:
        """Seconds the gate has been open without a break (0 when closed)."""
        return time.monotonic() - self._opened_at if self._open else 0.0

    def observe(self, block: np.ndarray) -> None:
        """Learn the room's level without sending anything — called while SAM
        is asleep, so the floor is already known the moment it wakes."""
        try:
            self._levels.append(_rms(block))
        except Exception:
            pass

    # ── per block ────────────────────────────────────────────────────────────
    def process(self, block: np.ndarray) -> bytes:
        """One int16 mic block in; the bytes to send out. Never raises — on any
        error the block passes through unchanged."""
        try:
            raw = block.tobytes()
            if not self.enabled:
                return raw
            level = _rms(block)
            floor = self.floor
            self._levels.append(level)
            seconds = len(block) / float(self.sample_rate)
            loud = level >= max(MIN_OPEN_RMS, floor * self.open_ratio)
            still = level >= max(MIN_OPEN_RMS * 0.7, floor * CLOSE_RATIO)
            if loud or (self._open and still):
                self._hold = HANGOVER_S
            else:
                self._hold -= seconds
            was_open, self._open = self._open, self._hold > 0
            if self._open or level >= max(MIN_OPEN_RMS * 0.6, floor * VOICE_LIKE_RATIO):
                self.last_voice_at = time.monotonic()
                self.voice_like_blocks += 1
                if not self._open:
                    self.blocked_voice_blocks += 1
            silence = (block.astype(np.float32) * ATTENUATION).astype(np.int16).tobytes()

            if self._open and not was_open:                 # a phrase starts
                self._opened_at = time.monotonic()
                chunk = b"".join(self._pre) + raw           # the first syllable too
                self._pre.clear()
                self._seg, self._seg_bytes = [chunk], len(chunk)
                if self.verifier is None:
                    self._state = "free"
                    return chunk
                self._state, self._held, self._job = "pending", [chunk], None
                return bytes(len(chunk))

            if self._open:                                  # inside a phrase
                self._keep(raw)
                return self._voice_lock(raw, silence, closing=False)

            if was_open:                                    # the phrase just ended
                self._finish_segment()
                out = self._voice_lock(b"", silence, closing=True)
                self._pre.append(raw)
                return out
            self._pre.append(raw)
            return self._voice_lock(b"", silence, closing=True) if self._state == "pending" else silence
        except Exception:
            return block.tobytes()

    def _keep(self, raw: bytes) -> None:
        if self._seg_bytes < MAX_SEGMENT_S * self.sample_rate * 2:
            self._seg.append(raw)
            self._seg_bytes += len(raw)

    def _finish_segment(self) -> None:
        cb, seg = self.on_segment, b"".join(self._seg)
        self._seg, self._seg_bytes = [], 0
        if cb and seg:
            try:
                cb(seg)
            except Exception:
                pass

    # ── voice lock ───────────────────────────────────────────────────────────
    def _voice_lock(self, raw: bytes, silence: bytes, closing: bool) -> bytes:
        if self._state == "free":
            return raw if raw else silence
        if self._state == "pass":
            out = raw if raw else silence
            if closing:
                self._state = "free"
            return out
        zero = bytes(len(silence))           # voice lock: another voice is not even faint
        if self._state == "drop":
            if closing:
                self._state = "free"
            return zero
        # pending: hold the phrase until the voice is checked
        if raw:
            self._held.append(raw)
        held = sum(len(b) for b in self._held)
        if self._job is None and (held >= VERIFY_S * self.sample_rate * 2 or closing):
            if self._pool is None:
                self._pool = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="voice-lock")
            self._job = self._pool.submit(self.verifier, b"".join(self._held))
        if self._job is not None and self._job.done():
            try:
                ok = self._job.result()
            except Exception:
                ok = None
            if ok is False:
                self.rejected += 1
                self._state, self._held = ("free" if closing else "drop"), []
                return zero
            out = b"".join(self._held)
            self._held = []
            self._state = "free" if closing else "pass"
            # the held phrase goes out now; the stream keeps its length because
            # the blocks sent while holding were silence of the same size.
            return out
        return zero
