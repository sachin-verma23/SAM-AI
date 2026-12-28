"""
core/wake_sam.py — offline "Hey Sam" wake word, built on Vosk.

WHY VOSK AND NOT openWakeWord
    openWakeWord only ships a pretrained "Hey Sam". A new phrase means
    training a model — hours of synthetic data generation and training, more
    than a 4-core laptop should be asked to do. Vosk is a small offline speech
    recogniser that can be restricted to a GRAMMAR: it may only hear "hey sam",
    "hi sam", "okay sam" or "[unk]" (anything else). That turns it into a keyword
    spotter for any phrase, with no training.

    Model: vosk-model-small-en-in-0.4 (Indian English, 36 MB), so Indian
    pronunciation of "Sam" is what it was trained on.

HOW A DETECTION IS DECIDED
    The phrase is "Hey Sam, wake up" (2026-12-26: the owner wants SAM to stay
    asleep through everything else, "hey sam" alone included). The recogniser
    returns words with confidences. A wake is "hey" / "hi" / "okay", "sam",
    "wake", "up" in that order, the two halves each at or above the threshold
    (default 0.85, "wake_threshold" in config): "sam" for the name, the mean of
    "wake up" for the command. Anything less never wakes it.

    A grammar recogniser must pick one of its phrases, so with only "hey sam
    wake up" in it, "hey man, wake up" came out as the command at full
    confidence. The grammar therefore also holds look-alike names — "hey man
    wake up", "hey son wake up", "hey some wake up"… (DECOYS): Vosk has to
    choose, and only the "sam" choice wakes SAM. (A second pass through the
    free recogniser was tried first; on a quiet laptop mic it heard "" or
    "yes am" for a real "Hey Sam, wake up" and SAM never woke.)

    "Hey Sam … (pause) … wake up" counts too, within SPLIT_GAP seconds.
    The last few utterances containing "wake" are kept in memory/wake_debug/
    (local, git-ignored) to diagnose a miss.

    Measured on synthetic speech (Windows SAPI voice) with and without
    background noise: the phrase, "Hi Sam, wake up" and the paused form woke
    it; "Hey Sam", "Hey Sam, what time is it", "Sam, go to sleep mode",
    "wake up", "Hey man, wake up" and "Please wake up the system" did not.
    A real microphone
    in a real room is noisier: raise the threshold if it wakes by itself,
    lower it if it misses you.

INTERFACE
    Same as core/wake_word.WakeWordDetector: start(), stop(), ready, reset(),
    feed(frame) from the mic callback (cheap, non-blocking), on_detect() from
    this module's own thread.
"""
from __future__ import annotations

import collections
import json
import queue
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from typing import Callable

MODEL_NAME = "vosk-model-small-en-in-0.4"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
MODEL_DIR = MODELS_DIR / MODEL_NAME
SAMPLE_RATE = 16000
DEFAULT_THRESHOLD = 0.85
WAKE_WORDS = ("hey", "hi", "okay")
COMMAND = ("wake", "up")
PHRASE = "Hey Sam, wake up"
# The name slot. Vosk must pick one of these, so a different name ("hey man")
# lands on a decoy instead of on "sam". Words that sound like Sam on a real
# voice ("psalm" is pronounced the same) count as Sam.
SAM_ALIASES = ("sam", "psalm", "them", "scam", "same", "some", "sun", "sang", "slam", "son", "send")
# "psalm" is pronounced "sam"; "them" is "hey sam" said quickly ("(h)ey-sam"),
# heard on the owner's own voice — so neither needs the "hey" in front.
EXACT_SAM = ("sam", "psalm", "them")
DECOYS = ("man", "mam", "ram", "dan", "pam", "tam")
_NAMES = SAM_ALIASES + DECOYS
GRAMMAR = json.dumps([f"{w} {n} {' '.join(COMMAND)}" for w in WAKE_WORDS for n in _NAMES]
                     + [f"{n} {' '.join(COMMAND)}" for n in _NAMES]      # "hey" lost or not said
                     + [f"{w} {n}" for w in WAKE_WORDS for n in _NAMES]
                     + [" ".join(COMMAND), "[unk]"])
SPLIT_GAP = 4.0       # "Hey Sam … (pause) … wake up" still counts within this


MAX_UTTERANCE_SECONDS = 15.0

# Set at run time by core/self_heal and main.py (module level, so the detector
# needs no new constructor arguments):
LEARNED_ALIASES: set = set()     # name-slot words learnt as the owner's "sam"
THRESHOLD_BUMP = 0.0             # added to the "wake up" confidence needed
# A headset / earbud mic sits at the mouth: other people and the TV barely reach
# it, but its narrow-band Bluetooth audio makes Vosk drop "hey" and lowers the
# confidence (owner on realme Buds, 2026-12-28: "scam wake up" 0.90, "hey" lost).
# There, a Sam look-alike counts without "hey", "hey … wake up" counts when the
# name is lost, and "wake up" needs HEADSET_THRESHOLD. main sets HEADSET.
HEADSET = False
HEADSET_THRESHOLD = 0.70
HEADSET_WORDS = ("headset", "hands-free", "handsfree", "buds", "airpods", "earphone",
                 "earbud", "headphone", "bluetooth")


def is_headset(device_name: str) -> bool:
    n = (device_name or "").lower()
    return any(w in n for w in HEADSET_WORDS)
voice_check = None               # callable(pcm) -> (True/False/None, score)
on_event = None                  # callable(kind, info): 'ignored', 'voice_rejected', 'woke'


def _emit(kind: str, info: dict) -> None:
    cb = on_event
    if cb:
        try:
            cb(kind, info)
        except Exception:
            pass


def heard_name(result: dict) -> str:
    """The word in the name slot, just before 'wake up' ('' if none)."""
    words = [w.get("word") for w in result.get("result") or []]
    for i in range(1, len(words) - 1):
        if (words[i], words[i + 1]) == COMMAND:
            return words[i - 1] if words[i - 1] not in WAKE_WORDS else ""
    return ""
DEBUG_DIR = Path(__file__).resolve().parent.parent / "memory" / "wake_debug"
DEBUG_KEEP = 5


def _confident(words: list, want: tuple, threshold: float) -> bool:
    if tuple(w.get("word") for w in words) != want:
        return False
    return sum(float(w.get("conf", 0)) for w in words) / len(words) >= threshold


def name_only(result: dict, threshold: float) -> bool:
    """The utterance was just '<hey|hi|okay> sam'."""
    words = result.get("result") or []
    return (len(words) == 2 and words[0].get("word") in WAKE_WORDS
            and words[1].get("word") in SAM_ALIASES)


def command_only(result: dict, threshold: float) -> bool:
    """The utterance was just 'wake up'."""
    return _confident(result.get("result") or [], COMMAND, threshold)


def is_installed() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("vosk") is not None
    except Exception:
        return False


def is_ready() -> bool:
    """vosk importable and the model folder present (cheap, no model load)."""
    return is_installed() and (MODEL_DIR / "am").is_dir() and (MODEL_DIR / "conf").is_dir()


def install_and_download(logger: Callable[[str], None] = print,
                         notify: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """pip-install vosk if missing and download the 36 MB model. Never raises."""
    tell = notify or (lambda _m: None)
    try:
        if not is_installed():
            logger("Wake word: installing vosk (one-time)…")
            tell("Wake word: installing vosk (one-time)…")
            r = subprocess.run([sys.executable, "-m", "pip", "install", "vosk"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace")
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install vosk failed: {tail[0][:160]}"
        if not is_ready():
            logger("Wake word: downloading the Hey Sam model (36 MB)…")
            tell("Wake word: downloading the Hey Sam model (36 MB)…")
            import urllib.request
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = MODELS_DIR / f"{MODEL_NAME}.zip.part"
            urllib.request.urlretrieve(MODEL_URL, tmp)
            with zipfile.ZipFile(tmp) as z:
                z.extractall(MODELS_DIR)
            tmp.unlink(missing_ok=True)
        if not is_ready():
            return False, "downloaded, but the model folder is incomplete."
        logger("Wake word: Hey Sam ready.")
        return True, "Wake word installed and ready."
    except Exception as e:
        return False, f"setup error: {e}"


def wake_in(result: dict, threshold: float) -> bool:
    """True if a Vosk result holds '<hey|hi|okay> <sam> wake up', with "wake
    up" confident. The name must be Sam or sound like it (SAM_ALIASES); a
    decoy name ("hey man wake up") never wakes SAM. The name's own confidence
    is not used: with the look-alikes in the grammar it is split between them
    (0.3-0.5 for a clear "Sam"), which is the point of having them.

    "hey sam" is in the grammar too, so Vosk does not stretch a plain "hey sam"
    into the full command — but on its own it never wakes SAM."""
    words = result.get("result") or []
    n = 1 + len(COMMAND)                 # "<sam> wake up"
    for i in range(len(words) - n + 1):
        w = words[i:i + n]
        if not _confident(w[1:], COMMAND, threshold):
            continue
        name = w[0].get("word")
        greeted = i > 0 and words[i - 1].get("word") in WAKE_WORDS
        # With "hey" any Sam look-alike counts; without it ("hey" lost on a quiet
        # mic, or not said) only Sam itself — "please wake up" can land on "slam".
        # On a headset mic the look-alikes count without "hey" too.
        accepted = (set(SAM_ALIASES) if (greeted or HEADSET) else set(EXACT_SAM)) | LEARNED_ALIASES
        if name in accepted:
            return True
    if HEADSET:                          # "hey … wake up" with the name lost
        for i in range(len(words) - len(COMMAND)):
            if (words[i].get("word") in WAKE_WORDS
                    and _confident(words[i + 1:i + 1 + len(COMMAND)], COMMAND, threshold)):
                return True
    return False


class SamWakeDetector:
    def __init__(self, on_detect: Callable[[], None],
                 threshold: float = DEFAULT_THRESHOLD,
                 logger: Callable[[str], None] = print,
                 notify: Callable[[str], None] | None = None):
        self._on_detect = on_detect
        self._threshold = threshold
        self._logger = logger
        self._notify = notify or (lambda _m: None)
        self._queue: queue.Queue = queue.Queue(maxsize=100)
        self._thread: threading.Thread | None = None
        self._running = False
        self._model = None
        self._rec = None
        self._ready = False
        self._reset_pending = False
        self._utt: collections.deque = collections.deque()   # audio of this utterance
        self._utt_bytes = 0
        self._name_at = 0.0                                  # when 'hey sam' alone was heard

    def start(self) -> bool:
        if self._running:
            return True
        try:
            import vosk
            vosk.SetLogLevel(-1)
            self._model = vosk.Model(str(MODEL_DIR))
            self._rec = self._new_recognizer()
        except Exception as e:
            self._logger(f"Wake word: could not load the Hey Sam model — {e}")
            self._notify("Wake word unavailable — use the WAKE NOW button.")
            self._model = self._rec = None
            return False
        self._running = True
        self._ready = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SamWakeThread")
        self._thread.start()
        self._logger(f"Wake word: listening for '{PHRASE}'.")
        return True

    def _new_recognizer(self):
        import vosk
        rec = vosk.KaldiRecognizer(self._model, SAMPLE_RATE, GRAMMAR)
        rec.SetWords(True)
        return rec

    def stop(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        self._rec = self._model = None
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    def reset(self) -> None:
        self._reset_pending = True

    def feed(self, frame_int16) -> None:
        """Called from the mic callback: copy and queue, never block."""
        if not self._running:
            return
        try:
            data = (frame_int16[:, 0] if getattr(frame_int16, "ndim", 1) > 1
                    else frame_int16).tobytes()
            self._queue.put_nowait(data)
        except Exception:
            pass

    def _loop(self) -> None:
        import time
        while self._running:
            try:
                chunk = self._queue.get()
                if chunk is None or not self._running:
                    break
                if self._reset_pending:
                    self._reset_pending = False
                    self._rec = self._new_recognizer()
                    self._forget()
                self._remember(chunk)
                if not self._rec.AcceptWaveform(chunk):
                    continue
                result = json.loads(self._rec.Result())
                audio = b"".join(self._utt)
                now = time.monotonic()
                thr = min(0.97, self._threshold + THRESHOLD_BUMP)
                if HEADSET:
                    thr = min(thr, HEADSET_THRESHOLD + THRESHOLD_BUMP)
                hit = wake_in(result, thr) or (
                    command_only(result, thr)
                    and now - self._name_at <= SPLIT_GAP)        # "hey sam … wake up"
                if hit and voice_check is not None:
                    try:
                        ok, score = voice_check(audio)
                    except Exception:
                        ok, score = None, None
                    if ok is False:
                        hit = False
                        self._logger(f"Wake word: not your voice (match {score:.2f}) — ignored.")
                        _emit("voice_rejected", {"score": score, "pcm": audio})
                    else:
                        _emit("woke", {"score": score, "pcm": audio})
                if "wake" in (result.get("text") or ""):
                    self._keep_debug(audio, result, hit)
                    if not hit:
                        _emit("ignored", {"name": heard_name(result)})
                self._name_at = now if name_only(result, self._threshold) else self._name_at
                self._utt.clear()
                self._utt_bytes = 0
                if hit:
                    self._drain()
                    self._rec = self._new_recognizer()   # one utterance = one wake
                    self._forget()
                    try:
                        self._on_detect()
                    except Exception as e:
                        self._logger(f"Wake word: on_detect error — {e}")
            except Exception as e:
                self._logger(f"Wake word: recognition error — {e}")

    def _forget(self) -> None:
        self._utt.clear()
        self._utt_bytes = 0
        self._name_at = 0.0

    def _remember(self, chunk: bytes) -> None:
        """Keep this utterance's audio (capped) for the debug recording."""
        self._utt.append(chunk)
        self._utt_bytes += len(chunk)
        limit = int(MAX_UTTERANCE_SECONDS * SAMPLE_RATE * 2)
        while self._utt_bytes > limit and len(self._utt) > 1:
            self._utt_bytes -= len(self._utt.popleft())

    def _keep_debug(self, audio: bytes, result: dict, hit: bool) -> None:
        """Log what was heard and keep the last DEBUG_KEEP recordings. Never raises."""
        words = " ".join(f"{w.get('word')}({float(w.get('conf', 0)):.2f})"
                         for w in result.get("result") or [])
        self._logger(f"Wake word: {'woke' if hit else 'ignored'} — heard {words or repr(result.get('text'))}")
        try:
            import time
            import wave
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            name = time.strftime("%Y%m%d-%H%M%S") + ("-woke" if hit else "-ignored")
            with wave.open(str(DEBUG_DIR / f"{name}.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes(audio)
            (DEBUG_DIR / f"{name}.json").write_text(json.dumps(result), encoding="utf-8")
            old = sorted(DEBUG_DIR.glob("*.wav"))[:-DEBUG_KEEP]
            for p in old:
                p.unlink(missing_ok=True)
                p.with_suffix(".json").unlink(missing_ok=True)
        except Exception:
            pass

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass
