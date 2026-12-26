"""
voice_profile — teach SAM the owner's voice.

    "meri aawaz pehchanna seekho"        -> action=learn   (downloads the model once,
                                            then 45 s of reading aloud; SAM stays quiet)
    "meri aawaz ka status batao"          -> action=status
    "sirf meri aawaz suno" / "voice lock on"  -> action=lock_on
    "voice lock band karo"                -> action=lock_off
    "aawaz wala check band karo"          -> action=wake_check_off / wake_check_on
    "meri aawaz bhool jao"                -> action=reset

See core/voice_id.py. Local only: the voice print stays in memory/voice_profile.json.
"""
from __future__ import annotations

import threading

from core import outcome

READ_ALOUD = (
    "Read this aloud in your normal voice, at your normal distance from the mic:\n\n"
    "Hey Sam, wake up. Aaj ka din kaisa rahega? Mujhe kal subah nau baje yaad dilana. "
    "Chrome kholo aur YouTube par gaana chalao. Volume thoda kam karo. "
    "What is the weather in my city today? Open my projects folder on the desktop. "
    "Bhai, mera mood thoda off hai, kuch achha sunao. Remind me to call home in the evening. "
    "Sam, go to sleep mode.\n\n"
    "Keep talking until the 45 seconds are over — any words are fine."
)


def voice_profile(parameters: dict, player=None) -> str:
    from core import voice_id
    from memory.config_manager import save_voice_check_wake, save_voice_lock
    action = str(parameters.get("action") or "status").strip().lower()
    v = voice_id.get()
    try:
        if action in ("learn", "enroll", "setup"):
            if not voice_id.is_ready():
                def _setup():
                    ok, msg = voice_id.install()
                    if player is not None:
                        player.write_log(f"SYS: {msg}")
                    if ok:
                        voice_id.rewire()
                        _start(v, player)
                threading.Thread(target=_setup, daemon=True, name="voice-setup").start()
                return outcome.done("voice_profile", started="downloading the 13 MB voice model first",
                                    note="when it is ready the reading text appears on screen; tell the "
                                         "user to read it aloud. Do not reply while they read.")
            _start(v, player)
            return outcome.done("voice_profile", listening_seconds=voice_id.ENROLL_SECONDS,
                                samples_so_far=v.status()["samples"],
                                note="the text to read is on screen. Tell the user in one short sentence "
                                     "to read it aloud now; you are muted while they read, and do not "
                                     "reply to what they read.")
        if action == "status":
            st = v.status()
            from memory.config_manager import get_voice_check_wake, get_voice_lock
            return outcome.done("voice_profile", **st, wake_check=get_voice_check_wake(),
                                voice_lock=get_voice_lock())
        if action == "reset":
            v.reset()
            voice_id.rewire()
            return outcome.done("voice_profile", note="voice profile deleted; any voice can wake SAM again")
        if action in ("lock_on", "lock_off"):
            if action == "lock_on" and not v.ready:
                return outcome.failed("voice_profile", "I don't know your voice yet — say "
                                      "'meri aawaz pehchanna seekho' first")
            save_voice_lock(action == "lock_on")
            voice_id.rewire()
            return outcome.done("voice_profile", voice_lock=action == "lock_on",
                                note="while awake only the owner's phrases reach you; each is held about "
                                     "a second to check the voice" if action == "lock_on" else "")
        if action in ("wake_check_on", "wake_check_off"):
            save_voice_check_wake(action == "wake_check_on")
            voice_id.rewire()
            return outcome.done("voice_profile", wake_check=action == "wake_check_on")
        return outcome.failed("voice_profile", f"unknown action '{action}'")
    except Exception as e:
        return outcome.failed("voice_profile", f"voice profile error: {e}")


def _start(v, player) -> None:
    v.start_enroll()
    if player is not None:
        player.show_content("TEACH SAM YOUR VOICE — 45 s", READ_ALOUD)
        player.write_log("SYS: Learning your voice — read the text aloud. I am muted for 45 seconds.")


TOOL = {
    "name": "voice_profile",
    "description": (
        "Teach SAM the owner's voice so it reacts to him and not to the TV or other people. "
        "action='learn' when he asks you to learn / recognise his voice (shows a text to read "
        "aloud; you are muted for 45 s); 'status'; 'lock_on' / 'lock_off' (while awake, only "
        "his voice reaches you); 'wake_check_on' / 'wake_check_off' (only his voice can wake "
        "you); 'reset' to forget his voice."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "learn | status | lock_on | lock_off | wake_check_on | wake_check_off | reset"},
        },
        "required": ["action"],
    },
    "handler": voice_profile,
    "tier": "core",
}
