"""
whatsapp — open and list chats in the WhatsApp desktop app (Windows).

    "WhatsApp ki chats batao / kitne unread hain"   -> action=list_chats
    "pehli chat kholo" / "teesri chat kholo"         -> action=open_chat, index=1 / 3
    "TCL wali chat kholo" / "Rahul ki chat kholo"    -> action=open_chat, name="TCL" / "Rahul"

How: the WhatsApp desktop app (WinUI + WebView2) exposes its chat list to
Windows UI Automation: a DataGrid named "Chat list" whose rows are named
"<n unread messages> <chat> <time> <last message>", a search box named
"Search or start a new chat", and a message box named "Type a message to
[group] <chat>". The message box's name is the proof of which chat is open,
so "opened" is only said after reading it back.

Before this, SAM tried WhatsApp Web selectors through the browser tool on the
desktop app (5 failures, 8-15 s each) and a self-made skill that only said
"executing in background". Reading the messages themselves is left to
screen_process: WhatsApp does not expose message text reliably.

The tree is walked breadth-first with duplicates skipped by runtime id —
pywinauto's descendants() revisits WebView2 nodes and took 23 s for 21,000
elements; this takes ~0.3 s.
"""
from __future__ import annotations

import re
import time

from core import outcome

SEARCH_NAME = "search or start a new chat"
COMPOSER_PREFIX = "type a message to "
LEFT_PANEL_MAX_X_SHARE = 0.55        # chat list lives in the left part of the window
_TIME = (r"(\d{1,2}:\d{2}\s?(?:[ap]\.?m\.?)?|Yesterday|Today|Monday|Tuesday|Wednesday|Thursday|"
         r"Friday|Saturday|Sunday|\d{1,2}/\d{1,2}/\d{2,4})")
_ROW = re.compile(r"^(?:(\d+) unread messages? )?(.*?) " + _TIME + r"(?: (.*))?$", re.I | re.S)


# ── pure helpers (tested without WhatsApp) ───────────────────────────────────
def parse_row(name: str) -> dict | None:
    """'5 unread messages TCL $$ Unique Team 5:51 pm Arvind: hi' ->
    {unread: 5, chat: 'TCL $$ Unique Team', time: '5:51 pm', last: 'Arvind: hi'}"""
    text = (name or "").replace("\xa0", " ").strip()
    for prefix in ("Pinned ", "Muted chat ", "Archived "):
        if text.startswith(prefix):
            text = text[len(prefix):]
    m = _ROW.match(text)
    if not m or not m.group(2).strip():
        return None
    return {"unread": int(m.group(1) or 0), "chat": m.group(2).strip(),
            "time": m.group(3), "last": (m.group(4) or "").strip()}


def fold(s: str) -> str:
    return re.sub(r"[^\w]+", " ", (s or "").lower()).strip()


def match_score(query: str, chat: str) -> int:
    """How well a spoken name matches a chat name: 3 exact, 2 starts with,
    1 every word found, 0 no."""
    q, c = fold(query), fold(chat)
    if not q or not c:
        return 0
    if q == c:
        return 3
    if c.startswith(q):
        return 2
    return 1 if all(w in c.split() or w in c for w in q.split()) else 0


def pick(rows: list, name: str, strict: bool = False):
    """The row for a spoken name: (info, element, error). With strict (sending
    without confirmation) two equally good matches are refused, and a loose
    'every word found' match must be the only one."""
    scored = sorted(((match_score(name, r["chat"]), r, e) for r, e in rows),
                    key=lambda x: -x[0])
    if not scored or scored[0][0] == 0:
        return None, None, f"no chat named '{name}'"
    top = scored[0][0]
    best = [x for x in scored if x[0] == top]
    if len(best) > 1 and (strict or top < 3):
        names = ", ".join(x[1]["chat"] for x in best[:4])
        return None, None, f"'{name}' matches several chats ({names}) — say the full name"
    if strict and top == 1 and len([x for x in scored if x[0] > 0]) > 1:
        return None, None, f"'{name}' is not clear enough — say the full chat name"
    return best[0][1], best[0][2], ""


def chat_from_composer(name: str) -> str:
    """'Type a message to group SMS' -> 'SMS'."""
    n = (name or "").strip()
    if not n.lower().startswith(COMPOSER_PREFIX):
        return ""
    n = n[len(COMPOSER_PREFIX):]
    return n[6:].strip() if n.lower().startswith("group ") else n.strip()


INDEX_WORDS = {"pehli": 1, "pahli": 1, "first": 1, "doosri": 2, "dusri": 2, "second": 2,
               "teesri": 3, "tisri": 3, "third": 3, "chauthi": 4, "fourth": 4,
               "paanchvi": 5, "panchvi": 5, "fifth": 5, "last": -1, "aakhri": -1}


def parse_index(value) -> int:
    if value in (None, ""):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return INDEX_WORDS.get(fold(str(value)).split(" ")[0] if str(value).strip() else "", 0)


# ── WhatsApp window ──────────────────────────────────────────────────────────
def _window():
    from pywinauto import Desktop
    for w in Desktop(backend="uia").windows():
        try:
            if (w.window_text() or "").strip().lower() == "whatsapp":
                return w
        except Exception:
            continue
    return None


def _raise(hwnd: int) -> None:
    """Bring the window in front (restore if minimized). Windows refuses
    SetForegroundWindow to a background process, so borrow the foreground
    thread's input queue for the call (same trick as core/appidentity)."""
    import ctypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    if user32.SetForegroundWindow(hwnd):
        return
    fore = user32.GetForegroundWindow()
    their = user32.GetWindowThreadProcessId(fore, None) if fore else 0
    ours = kernel32.GetCurrentThreadId()
    if their and their != ours and user32.AttachThreadInput(ours, their, True):
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            user32.AttachThreadInput(ours, their, False)


def _walk(win, limit: int = 6000):
    """Breadth-first over the UIA tree, each node once."""
    seen, queue, n = set(), [win.element_info], 0
    while queue and n < limit:
        e = queue.pop(0)
        try:
            rid = tuple(e.runtime_id or ())
        except Exception:
            rid = (id(e),)
        if rid in seen:
            continue
        seen.add(rid)
        n += 1
        yield e
        try:
            queue.extend(e.children())
        except Exception:
            pass


def _find(win) -> dict:
    """search box, composer, and the rows of the chat list (or search results)."""
    found = {"search": None, "composer": None, "rows": []}
    try:
        right_edge = win.rectangle().left + win.rectangle().width() * LEFT_PANEL_MAX_X_SHARE
    except Exception:
        right_edge = 10 ** 6
    for e in _walk(win):
        ct, name = e.control_type, (e.name or "")
        low = name.lower()
        if ct == "Edit" and low.startswith(COMPOSER_PREFIX):
            if found["composer"] is None:
                found["composer"] = e
        elif ct == "Edit" and found["search"] is None:
            # The search box is named "Search or start a new chat" only while it
            # is empty; with text in it the name is "" (seen 2026-12-28, after
            # opening a chat by search) — so it is also known by where it is.
            try:
                in_left = e.rectangle.left < right_edge
            except Exception:
                in_left = False
            if low.startswith(SEARCH_NAME) or (in_left and not low):
                found["search"] = e
        elif ct == "DataGrid" and not found["rows"]:
            try:
                if e.rectangle.left > right_edge:
                    continue
                rows = [k for k in e.children() if k.control_type in ("DataItem", "ListItem")]
            except Exception:
                rows = []
            if rows:
                found["rows"] = rows
    return found


def _rows(found: dict) -> list[tuple[dict, object]]:
    out = []
    for e in found["rows"]:
        info = parse_row(e.name or "")
        if info:
            out.append((info, e))
    return out


def _click(info_el) -> None:
    from pywinauto.controls.uiawrapper import UIAWrapper
    UIAWrapper(info_el).click_input()


def _open_chat_now(win) -> str:
    f = _find(win)
    return chat_from_composer(f["composer"].name) if f["composer"] is not None else ""


def _paste(text: str) -> None:
    """Type via the clipboard (names with $, &, emoji), then put the old
    clipboard text back."""
    from pywinauto.keyboard import send_keys
    try:
        import pyperclip
        old = None
        try:
            old = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        send_keys("^a{BACKSPACE}^v")
        time.sleep(0.15)
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass
    except ImportError:
        send_keys("^a{BACKSPACE}")
        send_keys(re.sub(r"([+^%~(){}\[\]])", r"{\1}", text), with_spaces=True)


def _confirm(win, want: str, timeout: float = 3.0) -> str:
    """Wait until the message box names the chat; return the open chat's name."""
    end = time.monotonic() + timeout
    now_open = ""
    while time.monotonic() < end:
        now_open = _open_chat_now(win)
        if now_open and (not want or match_score(want, now_open) or match_score(now_open, want)):
            return now_open
        time.sleep(0.25)
    return now_open if not want else ""


# ── actions ──────────────────────────────────────────────────────────────────
def _ensure_window():
    win = _window()
    if win is not None:
        return win, ""
    try:                                      # not running: start it and wait
        import subprocess
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"])
    except Exception as e:
        return None, f"WhatsApp is not open and could not be started ({e})"
    for _ in range(20):
        time.sleep(0.5)
        win = _window()
        if win is not None:
            time.sleep(1.5)                   # let the chat list load
            return win, ""
    return None, "WhatsApp did not open within 10 seconds — is the WhatsApp desktop app installed?"


def list_chats(limit: int = 8) -> str:
    win, why = _ensure_window()
    if win is None:
        return outcome.failed("whatsapp", why)
    rows = _rows(_find(win))
    if not rows:
        return outcome.failed("whatsapp", "could not read the chat list — is WhatsApp logged in and showing chats?")
    unread = sum(r["unread"] for r, _ in rows)
    lines = [f"{i}. {r['chat']} — {r['time']}" + (f" — {r['unread']} unread" if r["unread"] else "")
             + (f" — last: {r['last'][:80]}" if r["last"] else "")
             for i, (r, _) in enumerate(rows[:limit], 1)]
    return (outcome.done("whatsapp", chats=len(rows), unread_total=unread, open_now=_open_chat_now(win) or "none")
            + "\n" + outcome.untrusted("whatsapp", "\n".join(lines)))


def open_chat(name: str = "", index: int = 0) -> str:
    win, why = _ensure_window()
    if win is None:
        return outcome.failed("whatsapp", why)
    try:
        _raise(win.handle)
        time.sleep(0.3)
    except Exception:
        pass
    f = _find(win)
    if index and f["search"] is not None and _value(f["search"]).strip():
        _clear_search(f["search"])            # positions mean the chat list, not search results
        f = _find(win)
    if index:
        rows = _rows(f)
        if not rows:
            return outcome.failed("whatsapp", "could not read the chat list")
        if index == -1:
            index = len(rows)
        if not 1 <= index <= len(rows):
            return outcome.failed("whatsapp", f"only {len(rows)} chats are visible; there is no chat number {index}")
        info, el = rows[index - 1]
        _click(el)
        got = _confirm(win, info["chat"])
        if not got:
            return outcome.failed("whatsapp", f"clicked chat {index} ({info['chat']}) but it did not open")
        return outcome.done("whatsapp", opened=got, position=index, unread=info["unread"],
                            verified=True, next="to read it, call screen_process on the screen")
    name = (name or "").strip()
    if not name:
        return outcome.ask("whatsapp", "which chat — a name, or its position like 'first'")
    got, info, err = _open_by_name(win, name, strict=False)
    if not got:
        return outcome.failed("whatsapp", err)
    return outcome.done("whatsapp", opened=got, unread=info["unread"], verified=True,
                        next="to read it, call screen_process on the screen")


def _open_by_name(win, name: str, strict: bool):
    """Open a chat by name (visible list first, then the search box).
    Returns (open chat name, row info, error)."""
    from pywinauto.keyboard import send_keys
    f = _find(win)
    info, el, err = pick(_rows(f), name, strict)
    if info is None or match_score(name, info["chat"]) < 2:
        if f["search"] is None:
            return "", None, "could not find WhatsApp's search box"
        _click(f["search"])
        time.sleep(0.2)
        _paste(name)
        time.sleep(1.2)                       # results replace the chat list
        info, el, err = pick(_rows(_find(win)), name, strict)
        if info is None:
            send_keys("{ESC}")
            return "", None, err + " in WhatsApp"
    _click(el)
    got = _confirm(win, info["chat"])
    if not got:
        return "", None, f"found '{info['chat']}' but the chat did not open"
    return got, info, ""


def _clear_search(search) -> None:
    from pywinauto.keyboard import send_keys
    try:
        _click(search)
        time.sleep(0.15)
        send_keys("^a{BACKSPACE}{ESC}")
        time.sleep(0.6)
    except Exception:
        pass


def _clip_files(paths: list[str]) -> None:
    """Put files on the clipboard the way Explorer's Copy does (CF_HDROP), so
    Ctrl+V in WhatsApp attaches them."""
    import struct
    import win32clipboard
    import win32con
    data = struct.pack("IiiII", 20, 0, 0, 0, 1) + ("\0".join(paths) + "\0\0").encode("utf-16-le")
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_HDROP, data)
    finally:
        win32clipboard.CloseClipboard()


def _file_mentions(win, stem: str) -> int:
    """How many items in the open chat mention this file (sent files show as
    a button named '<file name> <TYPE> · <size> <time>')."""
    n = 0
    st = stem.lower()
    for e in _walk(win, limit=8000):
        try:
            if e.control_type == "Button" and st in (e.name or "").lower():
                n += 1
        except Exception:
            continue
    return n


def send_file(receiver: str, file_path: str, caption: str = "") -> tuple[bool, str]:
    """Send a file (PDF, photo, document) to a chat, checked: the right chat is
    open (strict name), no unsent draft is touched, the file is pasted from
    the clipboard, sent, and then seen in the chat. (sent?, chat or reason)"""
    import os
    from pathlib import Path
    from pywinauto.keyboard import send_keys
    p = Path(os.path.expanduser(file_path or "")).resolve()
    if not p.is_file():
        return False, f"the file {file_path} was not found"
    if p.stat().st_size > 2 * 1024 ** 3:
        return False, "the file is over 2 GB, WhatsApp will not take it"
    win, why = _ensure_window()
    if win is None:
        return False, why
    try:
        _raise(win.handle)
        time.sleep(0.3)
    except Exception:
        pass
    chat, info, err = _open_by_name(win, receiver, strict=True)
    if not chat:
        return False, err
    comp = _find(win)["composer"]
    if comp is None or match_score(chat, chat_from_composer(comp.name)) < 2:
        return False, "the message box of that chat could not be found"
    if _value(comp).strip():
        return False, f"there is an unsent draft in {chat}'s chat — I did not touch it"
    before = _file_mentions(win, p.stem)
    old_clip = None
    try:
        import pyperclip
        old_clip = pyperclip.paste()
    except Exception:
        pass
    try:
        _clip_files([str(p)])
        _click(comp)
        time.sleep(0.2)
        send_keys("^v")
        time.sleep(2.0)                        # the preview with its own caption box opens
        if caption:
            _paste(caption)
            time.sleep(0.2)
        send_keys("{ENTER}")
        end = time.monotonic() + 15.0          # upload time for a big file
        while time.monotonic() < end:
            time.sleep(0.8)
            if _file_mentions(win, p.stem) > before:
                return True, chat
        return False, (f"pasted {p.name} into {chat}'s chat and pressed send, but it does not "
                       f"show in the chat yet — check WhatsApp")
    finally:
        if old_clip is not None:
            try:
                import pyperclip
                pyperclip.copy(old_clip)
            except Exception:
                pass


def _value(el) -> str:
    from pywinauto.controls.uiawrapper import UIAWrapper
    try:
        return UIAWrapper(el).iface_value.CurrentValue or ""
    except Exception:
        return ""


def send_text(receiver: str, text: str) -> tuple[bool, str]:
    """Send a WhatsApp message, checked at every step: the right chat is open
    (read back from the message box), the box was empty (an unsent draft is
    never wiped), the text landed in it, and it emptied after Enter.
    (sent?, chat name or the reason it was not sent)."""
    from pywinauto.keyboard import send_keys
    text = (text or "").strip()
    if not receiver or not text:
        return False, "who to send to and what to say are both needed"
    win, why = _ensure_window()
    if win is None:
        return False, why
    try:
        _raise(win.handle)
        time.sleep(0.3)
    except Exception:
        pass
    chat, info, err = _open_by_name(win, receiver, strict=True)
    if not chat:
        return False, err
    comp = _find(win)["composer"]
    if comp is None or match_score(chat, chat_from_composer(comp.name)) < 2:
        return False, "the message box of that chat could not be found"
    if _value(comp).strip():
        return False, f"there is an unsent draft in {chat}'s chat — I did not touch it"
    _click(comp)
    time.sleep(0.15)
    _paste(text)
    time.sleep(0.3)
    typed = _value(comp)
    if fold(text)[:30] not in fold(typed):
        send_keys("^a{BACKSPACE}")
        return False, "the text did not land in the message box, so nothing was sent"
    send_keys("{ENTER}")
    end = time.monotonic() + 4.0
    while time.monotonic() < end:
        time.sleep(0.3)
        if not _value(comp).strip():
            return True, chat
    return False, f"pressed Enter in {chat}'s chat but the message box did not empty — check WhatsApp"


def whatsapp(parameters: dict, player=None) -> str:
    action = str(parameters.get("action") or "").strip().lower()
    try:
        if action in ("list", "list_chats", "chats", "unread"):
            return list_chats(int(parameters.get("limit") or 8))
        if action in ("open", "open_chat", "chat"):
            idx = parse_index(parameters.get("index"))
            name = str(parameters.get("name") or "").strip()
            if not idx and name:
                idx = parse_index(name) if fold(name) in INDEX_WORDS else 0
                if idx:
                    name = ""
            return open_chat(name=name, index=idx)
        if action in ("send", "send_message"):
            ok, msg = send_text(str(parameters.get("name") or ""), str(parameters.get("message") or ""))
            if ok:
                return outcome.done("whatsapp", sent_to=msg, verified=True)
            return outcome.failed("whatsapp", msg)
        if action in ("send_file", "file", "attach"):
            from core import policy
            name = str(parameters.get("name") or "")
            path = str(parameters.get("file") or parameters.get("path") or "")

            def go() -> str:
                ok, msg = send_file(name, path, str(parameters.get("message") or ""))
                if ok:
                    return outcome.done("whatsapp", sent_file=path.split("\\")[-1], to=msg, verified=True)
                return outcome.failed("whatsapp", msg)
            return policy.gate("send_whatsapp", f"Send a file on WhatsApp to {name}", path, go)
        if action in ("current", "which"):
            win = _window()
            if win is None:
                return outcome.failed("whatsapp", "WhatsApp is not open")
            return outcome.done("whatsapp", open_now=_open_chat_now(win) or "no chat open")
        return outcome.failed("whatsapp", f"unknown action '{action}' (list_chats | open_chat | current)")
    except ImportError as e:
        return outcome.failed("whatsapp", f"a needed library is missing ({e})")
    except Exception as e:
        return outcome.failed("whatsapp", f"WhatsApp could not be controlled: {e}")


TOOL = {
    "name": "whatsapp",
    "description": (
        "Control the WhatsApp DESKTOP app on this PC (use this, never browser_control, for WhatsApp chats). "
        "action='list_chats': the chats on screen with unread counts and last messages. "
        "action='open_chat' with index (1 = first/pehli chat, 2 = second, -1 = last) or name "
        "(a contact or group, part of the name is fine): opens it and confirms which chat opened. "
        "action='current': which chat is open. action='send_file' with name and file (full path; find it "
        "with file_controller first) and optional message: attaches and sends a file (PDF, photo, document) "
        "and confirms it appears in the chat — never click the attach icon by hand. To read or summarise an "
        "open chat, call screen_process afterwards. To send a text message use send_message."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "list_chats | open_chat | send_file | current"},
            "file": {"type": "STRING", "description": "full path of the file to send (send_file)"},
            "message": {"type": "STRING", "description": "caption to send with the file (send_file)"},
            "name": {"type": "STRING", "description": "chat / contact / group name (open_chat)"},
            "index": {"type": "STRING", "description": "position in the chat list: 1 = first, -1 = last (open_chat)"},
            "limit": {"type": "STRING", "description": "how many chats to list (default 8)"},
        },
        "required": ["action"],
    },
    "handler": whatsapp,
    "tier": "core",
}
