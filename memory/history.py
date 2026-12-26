"""
memory/history.py — every conversation, kept locally, forever, and small.

    memory/history/2026-12-26.jsonl       today, one line per turn
        {"t": "20:15:03", "role": "user" | "assistant", "text": "..."}
    memory/history/2026-12-25.jsonl.xz    an earlier day, LZMA-compressed
    memory/history/summaries.json         {"2026-12-25": "two or three lines"}

* Nothing is deleted. Delete a day's file yourself to forget that day.
* Today stays plain text so a turn is one cheap append. The first time SAM
  writes on a new day, every earlier day is compressed (checked by reading it
  back before the plain file goes). Chat text compresses about 6-8x: a heavy
  year — 300 turns every day — is under 10 MB, far inside the 100 MB budget.
* Each finished day gets a short summary (made by core.gemini when SAM is
  online, kept in summaries.json), so "what did we talk about on the 2nd of
  last month?" and the start of every session see the gist without reading
  the whole day.
* search() is a keyword ranking (no embeddings, no model, no extra RAM).
"""
from __future__ import annotations

import calendar
import json
import lzma
import os
import re
import threading
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

HISTORY_DIR = Path(__file__).resolve().parent / "history"
MAX_TEXT = 2000
BUDGET_BYTES = 100 * 1024 * 1024        # warn (never delete) past this
_XZ = ".jsonl.xz"

_lock = threading.Lock()
_compacted_on: date | None = None


# ── files ────────────────────────────────────────────────────────────────────

def _plain(day: date) -> Path:
    return HISTORY_DIR / f"{day.isoformat()}.jsonl"


def _packed(day: date) -> Path:
    return HISTORY_DIR / f"{day.isoformat()}{_XZ}"


def _summaries_path() -> Path:
    return HISTORY_DIR / "summaries.json"


def _day_of(p: Path) -> date | None:
    try:
        return date.fromisoformat(p.name[:10])
    except ValueError:
        return None


def append(role: str, text: str, when: datetime | None = None) -> None:
    """Record one turn. Never raises — history must not break a conversation."""
    text = " ".join(str(text or "").split())
    if not text:
        return
    when = when or datetime.now()
    line = json.dumps({"t": when.strftime("%H:%M:%S"),
                       "role": "user" if role == "user" else "assistant",
                       "text": text[:MAX_TEXT]}, ensure_ascii=False, separators=(",", ":"))
    try:
        with _lock:
            HISTORY_DIR.mkdir(parents=True, exist_ok=True)
            with open(_plain(when.date()), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        _compact_once(when.date())
    except Exception as e:
        print(f"[History] could not save a turn: {e}")


# ── compression ──────────────────────────────────────────────────────────────

def compact(today: date | None = None) -> int:
    """Compress every plain day before `today`. Returns how many were packed.
    A day already packed (SAM wrote to it again after midnight) is merged."""
    today = today or date.today()
    packed = 0
    with _lock:
        for p in sorted(HISTORY_DIR.glob("*.jsonl")):
            day = _day_of(p)
            if day is None or day >= today:
                continue
            try:
                raw = p.read_bytes()
                dst = _packed(day)
                if dst.exists():
                    raw = lzma.decompress(dst.read_bytes()) + raw
                blob = lzma.compress(raw, preset=9 | lzma.PRESET_EXTREME)
                if lzma.decompress(blob) != raw:      # never lose a day
                    continue
                tmp = dst.with_suffix(".tmp")
                tmp.write_bytes(blob)
                os.replace(tmp, dst)
                p.unlink()
                _read_packed.cache_clear()
                packed += 1
            except Exception as e:
                print(f"[History] could not compress {p.name}: {e}")
    return packed


def _compact_once(today: date) -> None:
    global _compacted_on
    if _compacted_on == today:
        return
    _compacted_on = today
    compact(today)
    total = storage_bytes()
    if total > BUDGET_BYTES:
        print(f"[History] conversation history is {total / 1e6:.0f} MB "
              f"(budget {BUDGET_BYTES / 1e6:.0f} MB) — nothing was deleted.")


def storage_bytes() -> int:
    try:
        return sum(p.stat().st_size for p in HISTORY_DIR.iterdir() if p.is_file())
    except Exception:
        return 0


# ── reading ──────────────────────────────────────────────────────────────────

@lru_cache(maxsize=64)
def _read_packed(path: str, mtime: float) -> tuple[str, ...]:
    return tuple(lzma.decompress(Path(path).read_bytes()).decode("utf-8").splitlines())


def _lines(day: date) -> list[str]:
    out: list[str] = []
    with _lock:
        pk = _packed(day)
        if pk.exists():
            try:
                out.extend(_read_packed(str(pk), pk.stat().st_mtime))
            except Exception as e:
                print(f"[History] could not read {pk.name}: {e}")
        pl = _plain(day)
        if pl.exists():
            out.extend(pl.read_text(encoding="utf-8").splitlines())
    return out


def _read_day(day: date) -> list[dict]:
    out = []
    for ln in _lines(day):
        try:
            row = json.loads(ln)
            row["date"] = day.isoformat()
            out.append(row)
        except Exception:
            continue
    return out


def days_available() -> list[str]:
    """Every day with saved conversation, newest first."""
    try:
        days = {d for p in HISTORY_DIR.iterdir()
                if p.name.endswith((".jsonl", _XZ)) and (d := _day_of(p))}
        return sorted((d.isoformat() for d in days), reverse=True)
    except Exception:
        return []


def recent(days: int = 1, limit: int = 30) -> list[dict]:
    """The last `limit` turns from the last `days` days, oldest first."""
    rows: list[dict] = []
    today = date.today()
    for i in range(max(1, days) - 1, -1, -1):
        rows.extend(_read_day(today - timedelta(days=i)))
    return rows[-limit:]


def on_day(day: str, limit: int = 200) -> list[dict]:
    try:
        return _read_day(date.fromisoformat(day))[:limit]
    except ValueError:
        return []


_WORD = re.compile(r"\w+", re.UNICODE)


def search(query: str, days: int = 0, limit: int = 8) -> list[dict]:
    """Turns that best match `query`, best first. `days` = 0 searches everything.

    Score = how many query words appear (whole words count double), with a
    small bonus for recency. Each hit carries the turn before and after it so
    the answer has context."""
    words = [w.lower() for w in _WORD.findall(query or "") if len(w) > 1]
    if not words:
        return []
    today = date.today()
    all_days = [date.fromisoformat(d) for d in days_available()]
    if days > 0:
        all_days = [d for d in all_days if (today - d).days < days]
    scored = []
    for day in all_days:
        age = (today - day).days
        lines = _lines(day)
        if not any(w in ln.lower() for ln in lines for w in words):   # cheap skip
            continue
        rows = []
        for ln in lines:
            try:
                rows.append({**json.loads(ln), "date": day.isoformat()})
            except Exception:
                continue
        for j, row in enumerate(rows):
            low = row.get("text", "").lower()
            toks = set(_WORD.findall(low))
            score = sum(2 if w in toks else 1 for w in words if w in low)
            if score:
                ctx = [r["text"] for r in rows[max(0, j - 1):j + 2]]
                scored.append((score - age * 0.001, {**row, "context": ctx}))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [r for _, r in scored[:limit]]


def format_rows(rows: list[dict], width: int = 300) -> str:
    """Rows as compact lines for a tool result."""
    return "\n".join(f"[{r.get('date', '')} {r.get('t', '')}] {r.get('role', '')}: "
                     f"{r.get('text', '')[:width]}" for r in rows)


# ── "pichle mahine ki 2 tareekh" → a date ────────────────────────────────────

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_MONTHS.update({"जनवरी": 1, "फरवरी": 2, "मार्च": 3, "अप्रैल": 4, "मई": 5, "जून": 6,
                "जुलाई": 7, "अगस्त": 8, "सितंबर": 9, "अक्टूबर": 10, "नवंबर": 11, "दिसंबर": 12})
_WEEKDAYS = {d.lower(): i for i, d in enumerate(calendar.day_name)}
_WEEKDAYS.update({"somvar": 0, "mangalvar": 1, "budhvar": 2, "guruvar": 3,
                  "shukravar": 4, "shanivar": 5, "ravivar": 6, "itvaar": 6, "itwar": 6})
# Word edges that also work for Devanagari (its vowel signs are not \w).
_L = r"(?<![\w\u0900-\u097F])"
_R = r"(?![\w\u0900-\u097F])"
_LAST = r"(pichhle|pichle|pichla|pichhla|last|previous|पिछले|पिछला)"
_NEXT_IGNORED = r"(is|iss|this|इस)"


def _shift_month(d: date, months: int) -> tuple[int, int]:
    m = d.month - 1 + months
    return d.year + m // 12, m % 12 + 1


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def resolve_day(text: str, today: date | None = None) -> date | None:
    """Turn how people say a day — English, Hinglish or Hindi — into a date.
    None if no day is recognisable. A date in the future is moved back a year
    or a month (the question is always about the past)."""
    today = today or date.today()
    s = " ".join(str(text or "").lower().replace(",", " ").split())
    if not s:
        return None
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        return _safe_date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"\b(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?\b", s)   # 2/11 = 2 Nov (India)
    if m:
        y = int(m[3]) if m[3] else today.year
        y = y + 2000 if y < 100 else y
        d = _safe_date(y, int(m[2]), int(m[1]))
        if d and d > today and not m[3]:
            d = _safe_date(y - 1, int(m[2]), int(m[1]))
        return d
    if re.search(rf"{_L}(today|aaj|आज){_R}", s):
        return today
    if re.search(rf"{_L}(day before yesterday|parso|parson|परसों){_R}", s):
        return today - timedelta(days=2)
    if re.search(rf"{_L}(yesterday|kal|कल){_R}", s):
        return today - timedelta(days=1)
    m = re.search(rf"{_L}(\d{{1,3}})\s*(din|days?|दिन)\s*(pehle|pahle|ago|पहले){_R}", s)
    if m:
        return today - timedelta(days=int(m[1]))

    num = re.search(rf"{_L}(\d{{1,2}})\s*(st|nd|rd|th|tareekh|tarikh|tarik|तारीख)?{_R}", s)
    month_named = next((v for k, v in _MONTHS.items() if re.search(rf"{_L}{re.escape(k)}{_R}", s)), None)
    if num and month_named:
        y = today.year
        d = _safe_date(y, month_named, int(num[1]))
        if d and d > today:
            d = _safe_date(y - 1, month_named, int(num[1]))
        return d
    if num and (num[2] or re.search(r"(mahine|month|महीने|tareekh|tarikh|तारीख)", s)):
        day = int(num[1])
        if re.search(rf"{_LAST}\s*(se\s*pichle\s*)?(mahine|month|महीने)", s):
            back = 2 if re.search(r"(pichle|last)\s*se\s*pichle|2\s*(mahine|months)\s*pehle", s) else 1
            y, mo = _shift_month(today, -back)
        else:                                  # "2 tareekh" / "is mahine ki 2"
            y, mo = today.year, today.month
            if day > today.day:
                y, mo = _shift_month(today, -1)
        return _safe_date(y, mo, day)
    wd = next((v for k, v in _WEEKDAYS.items() if re.search(rf"{_L}{k}{_R}", s)), None)
    if wd is not None:
        back = (today.weekday() - wd) % 7 or 7
        if re.search(_LAST, s) and back < 7:
            back += 7 if re.search(r"(last|pichle)\s*(week|hafte)", s) else 0
        return today - timedelta(days=back)
    return None


# ── day summaries ────────────────────────────────────────────────────────────

def summaries() -> dict[str, str]:
    try:
        return json.loads(_summaries_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_summary(day: str, text: str) -> None:
    text = " ".join(str(text or "").split())[:600]
    if not text:
        return
    with _lock:
        data = summaries()
        data[day] = text
        HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _summaries_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, _summaries_path())


_SUMMARY_PROMPT = (
    "Below is one day of conversation between Sachin (the user) and SAM, his "
    "assistant. Write 2-3 short sentences in English: what Sachin talked about or "
    "asked for, anything he decided or planned, and how he seemed to feel (stressed, "
    "happy, tired, worried...) if it shows. Facts only, no advice, no greeting.\n\n"
)


def summarize_pending(text_fn, max_days: int = 7, today: date | None = None) -> int:
    """Write summaries for finished days that lack one (newest first, at most
    `max_days` per call). `text_fn(prompt) -> str | None` is the model; a day it
    cannot summarise is simply tried again next time. Never raises."""
    today = today or date.today()
    done = summaries()
    made = 0
    for d in days_available():
        if made >= max_days:
            break
        if d in done or d >= today.isoformat():
            continue
        rows = on_day(d, limit=400)
        if len(rows) < 2:
            continue
        body = format_rows(rows, width=240)[-12000:]
        try:
            out = text_fn(_SUMMARY_PROMPT + body)
        except Exception:
            out = None
        if out and str(out).strip():
            save_summary(d, str(out))
            made += 1
    return made


# ── what the model is told at the start of every session ─────────────────────

def context_for_prompt(today: date | None = None, recent_chars: int = 3500,
                       summary_days: int = 14) -> str:
    """The last few exchanges and the gist of the last two weeks, so every
    answer follows on from what was said before — even after a restart."""
    today = today or date.today()
    lines: list[str] = []
    sums = summaries()
    recent_sums = [(d, sums[d]) for d in sorted(sums, reverse=True)
                   if d < today.isoformat()
                   and (today - date.fromisoformat(d)).days <= summary_days][:summary_days]
    if recent_sums:
        lines.append("Earlier days (summaries):")
        lines += [f"- {d}: {t}" for d, t in reversed(recent_sums)]
    rows: list[dict] = []
    for d in days_available()[:3]:
        rows = _read_day(date.fromisoformat(d)) + rows
        if sum(len(r.get("text", "")) for r in rows) > recent_chars:
            break
    picked: list[str] = []
    used = 0
    for r in reversed(rows):
        ln = f"[{r['date']} {r.get('t', '')[:5]}] {r.get('role')}: {r.get('text', '')[:300]}"
        if used + len(ln) > recent_chars:
            break
        picked.append(ln)
        used += len(ln)
    if picked:
        lines.append("Most recent exchanges:")
        lines += list(reversed(picked))
    return "\n".join(lines)
