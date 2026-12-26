"""
core/voice_id.py — SAM learns the owner's voice.

HOW
    Vosk's speaker model (vosk-model-spk-0.4, 13 MB, offline) turns a stretch
    of speech into a 128-number "voice print" (an x-vector). Prints of the same
    person point the same way; the match is the cosine between a new print and
    the average of the owner's saved prints.

    Measured with two synthetic female voices (the hard case): same voice
    0.59-0.76, the other voice 0.34-0.64. A real owner against a TV or another
    person differs more — but this is a filter, not a lock.

LEARNING
    * Enrolment: "meri aawaz pehchanna seekho" starts ENROLL_SECONDS in which
      every phrase the user says becomes a sample. 3 samples make a profile.
    * After that it keeps learning: a phrase that matches clearly (well above
      the threshold) is added too, so the print follows a cold, a new mic, a
      different room. At most MAX_SAMPLES are kept, newest win.
    * The threshold is the owner's own spread: the average match of the saved
      samples minus a margin, kept within [MIN_THRESHOLD, MAX_THRESHOLD]; the
      self-heal loop (core/self_heal.py) lowers it when it wrongly rejected him.

USED BY
    * the wake word: "Hey Sam, wake up" in another voice does not wake SAM
      (setting voice_check_wake, on once a profile exists);
    * the noise gate, if "voice lock" is on: while awake only the owner's
      phrases reach Gemini (setting voice_lock, off by default).

Profile: memory/voice_profile.json (local only, git-ignored). Never raises.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable, Optional

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SPK_NAME = "vosk-model-spk-0.4"
SPK_URL = f"https://alphacephei.com/vosk/models/{SPK_NAME}.zip"
SPK_DIR = ROOT / "models" / SPK_NAME
PROFILE_PATH = ROOT / "memory" / "voice_profile.json"
SAMPLE_RATE = 16000
MIN_SPEECH_S = 0.8
MIN_SAMPLES = 3
STRONG_SAMPLES = 10          # fewer than this: the profile may filter, never block a wake
BLOCK_MARGIN = 0.08          # block only when this far below the threshold
MAX_SAMPLES = 40
ENROLL_SECONDS = 45
MIN_THRESHOLD, MAX_THRESHOLD = 0.40, 0.68
MARGIN = 0.14
LEARN_ABOVE = 0.08        # a phrase this far above the threshold is learnt from


def is_ready() -> bool:
    return (SPK_DIR / "final.ext.raw").exists()


def install(logger: Callable[[str], None] = print) -> tuple[bool, str]:
    """Download the 13 MB speaker model. Never raises."""
    if is_ready():
        return True, "Voice model already installed."
    try:
        import urllib.request
        SPK_DIR.parent.mkdir(parents=True, exist_ok=True)
        tmp = SPK_DIR.parent / f"{SPK_NAME}.zip.part"
        logger("Voice ID: downloading the speaker model (13 MB)…")
        urllib.request.urlretrieve(SPK_URL, tmp)
        with zipfile.ZipFile(tmp) as z:
            z.extractall(SPK_DIR.parent)
        tmp.unlink(missing_ok=True)
        return (True, "Voice model installed.") if is_ready() else \
            (False, "downloaded, but the model folder is incomplete.")
    except Exception as e:
        return False, f"could not download the voice model: {e}"


def _unit(v) -> np.ndarray:
    a = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n else a


class VoiceID:
    def __init__(self, profile_path: Path = PROFILE_PATH, log: Callable[[str], None] = print):
        self.path = Path(profile_path)
        self._log = log
        self._lock = threading.RLock()
        self._models = None
        self._enroll_until = 0.0
        self._queue: queue.Queue = queue.Queue(maxsize=20)
        self._worker: Optional[threading.Thread] = None
        self._samples: list[np.ndarray] = []
        self._threshold_adjust = 0.0
        self._device = ""
        self._load()

    # ── profile ──────────────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self._samples = [_unit(v) for v in d.get("samples", [])][-MAX_SAMPLES:]
            self._threshold_adjust = float(d.get("threshold_adjust", 0.0))
            self._device = str(d.get("device") or "")
        except Exception:
            self._samples, self._threshold_adjust, self._device = [], 0.0, ""

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "samples": [[round(float(x), 5) for x in v] for v in self._samples],
                "threshold_adjust": round(self._threshold_adjust, 3),
                "device": getattr(self, "_device", ""),
                "updated": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as e:
            self._log(f"[VoiceID] could not save the profile: {e}")

    @property
    def ready(self) -> bool:
        return len(self._samples) >= MIN_SAMPLES

    def _mean(self) -> np.ndarray:
        return _unit(np.mean(self._samples, axis=0))

    @property
    def threshold(self) -> float:
        if not self.ready:
            return MAX_THRESHOLD
        m = self._mean()
        spread = float(np.mean([float(s @ m) for s in self._samples]))
        base = min(MAX_THRESHOLD, max(MIN_THRESHOLD, spread - MARGIN))
        # what self-heal learnt applies on top of the clamp, so it always has an effect
        return float(min(MAX_THRESHOLD + 0.1, max(MIN_THRESHOLD - 0.1, base + self._threshold_adjust)))

    def adjust_threshold(self, delta: float) -> float:
        with self._lock:
            self._threshold_adjust = max(-0.25, min(0.15, self._threshold_adjust + delta))
            self._save()
            return self.threshold

    def add_sample(self, vec) -> int:
        with self._lock:
            self._samples.append(_unit(vec))
            self._samples = self._samples[-MAX_SAMPLES:]
            self._save()
            return len(self._samples)

    def reset(self) -> None:
        with self._lock:
            self._samples, self._threshold_adjust, self._device = [], 0.0, ""
            self._save()

    def status(self) -> dict:
        return {"model_installed": is_ready(), "samples": len(self._samples),
                "ready": self.ready, "threshold": round(self.threshold, 3),
                "enrolling": self.enrolling()}

    def score(self, vec) -> Optional[float]:
        if not self.ready or vec is None:
            return None
        return float(_unit(vec) @ self._mean())

    # ── voice prints ─────────────────────────────────────────────────────────
    def _ensure_models(self) -> bool:
        if self._models is not None:
            return True
        if not is_ready():
            return False
        try:
            import vosk
            from core import wake_sam
            vosk.SetLogLevel(-1)
            self._models = (vosk.Model(str(wake_sam.MODEL_DIR)), vosk.SpkModel(str(SPK_DIR)))
            return True
        except Exception as e:
            self._log(f"[VoiceID] could not load the models: {e}")
            return False

    def embed(self, pcm: bytes) -> Optional[np.ndarray]:
        """The voice print of 16 kHz int16 speech, or None (too short / no model)."""
        if len(pcm) < int(MIN_SPEECH_S * SAMPLE_RATE * 2) or not self._ensure_models():
            return None
        try:
            import vosk
            asr, spk = self._models
            rec = vosk.KaldiRecognizer(asr, SAMPLE_RATE)
            rec.SetSpkModel(spk)
            rec.AcceptWaveform(pcm)
            v = json.loads(rec.FinalResult()).get("spk")
            return _unit(v) if v else None
        except Exception as e:
            self._log(f"[VoiceID] embed failed: {e}")
            return None

    def verify(self, pcm: bytes) -> tuple[Optional[bool], Optional[float]]:
        """(True / False, score) — or (None, None) when there is no profile or
        the speech is too short to judge; callers treat None as 'allow'."""
        if not self.ready:
            return None, None
        s = self.score(self.embed(pcm))
        if s is None:
            return None, None
        return s >= self.threshold, s

    # ── enrolment and continuous learning ────────────────────────────────────
    # ── which microphone ─────────────────────────────────────────────────────
    current_device = ""          # set by main: the mic SAM is listening on now

    def same_mic(self) -> bool:
        """Was the profile learnt on the microphone in use now? A voice print
        from the laptop mic does not match the same voice through a Bluetooth
        headset (narrow-band audio): 0.39 for the owner, seen 2026-12-26."""
        dev = getattr(self, "_device", "")
        return bool(dev) and dev.strip().lower() == (self.current_device or "").strip().lower()

    def wake_verdict(self, pcm: bytes) -> tuple[Optional[bool], Optional[float]]:
        """For the wake word: False only when the profile is strong (enough
        samples, same mic) and the voice is clearly someone else's. A weak or
        other-mic profile never keeps the owner from waking SAM."""
        ok, score = self.verify(pcm)
        if ok is not False:
            return ok, score
        strong = len(self._samples) >= STRONG_SAMPLES and self.same_mic()
        if strong and score is not None and score < self.threshold - BLOCK_MARGIN:
            return False, score
        return None, score

    def start_enroll(self, seconds: float = ENROLL_SECONDS) -> None:
        self._device = self.current_device or getattr(self, "_device", "")
        self._enroll_until = time.monotonic() + seconds
        self._ensure_worker()

    def enrolling(self) -> bool:
        return time.monotonic() < self._enroll_until

    def submit_segment(self, pcm: bytes) -> None:
        """A finished phrase from the mic (the noise gate calls this). Cheap:
        queued for the worker thread; dropped when the queue is full."""
        if len(pcm) < int(MIN_SPEECH_S * SAMPLE_RATE * 2):
            return
        if not (self.enrolling() or self.ready):
            return
        self._ensure_worker()
        try:
            self._queue.put_nowait(pcm)
        except queue.Full:
            pass

    def learn_from(self, pcm: bytes, force: bool = False) -> Optional[float]:
        """Add this phrase to the profile if it is clearly the owner (or always
        while enrolling / when `force`). Returns its score."""
        vec = self.embed(pcm)
        if vec is None:
            return None
        s = self.score(vec)
        if force or self.enrolling() or not self.ready:
            if force or self.enrolling():
                n = self.add_sample(vec)
                self._log(f"[VoiceID] learnt a sample ({n} saved)")
        elif s is not None and s >= self.threshold + LEARN_ABOVE:
            self.add_sample(vec)
        return s

    def _ensure_worker(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run, daemon=True, name="voice-id")
        self._worker.start()

    def _run(self) -> None:
        while True:
            pcm = self._queue.get()
            try:
                self.learn_from(pcm)
            except Exception as e:
                self._log(f"[VoiceID] {e}")


# main.py sets this to re-connect the voice profile to the wake word and the
# noise gate (after the model is installed or a setting changes, no restart).
rewire_hook: Optional[Callable[[], None]] = None


def rewire() -> None:
    if rewire_hook:
        try:
            rewire_hook()
        except Exception as e:
            print(f"[VoiceID] rewire: {e}")


_instance: Optional[VoiceID] = None
_inst_lock = threading.Lock()


def get() -> VoiceID:
    global _instance
    with _inst_lock:
        if _instance is None:
            _instance = VoiceID()
        return _instance
