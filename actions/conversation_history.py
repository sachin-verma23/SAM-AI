"""
conversation_history — let SAM look up what was said in earlier conversations.

    "kal humne kis baare mein baat ki thi?"          -> action=day, when="kal"
    "pichle mahine ki 2 tareekh ko kya baat hui?"    -> action=day, when="pichle mahine ki 2 tareekh"
    "what was that folder name I told you?"          -> action=search, query="folder"
    "aaj humne kya kya baat ki?"                     -> action=recent, days=1

Reads memory/history/ (memory/history.py): every conversation, kept forever,
earlier days compressed. Local only, no model call.
"""
from __future__ import annotations

from datetime import date

from core import outcome


def _day_from(parameters: dict) -> date | None:
    from memory import history
    for key in ("date", "when"):
        raw = str(parameters.get(key) or "").strip()
        if raw:
            d = history.resolve_day(raw)
            if d:
                return d
    return None


def conversation_history(parameters: dict, player=None) -> str:
    from memory import history
    action = str(parameters.get("action") or "search").strip().lower()
    try:
        if action == "search":
            query = str(parameters.get("query") or "").strip()
            if not query:
                return outcome.ask("conversation_history", "what should I look for")
            days = int(parameters.get("days") or 0)          # 0 = all history
            rows = history.search(query, days=days, limit=8)
            if not rows:
                span = f"the last {days} days" if days else "any saved conversation"
                return outcome.done("conversation_history", found=0,
                                    note=f"nothing matching '{query}' in {span}")
            return outcome.done("conversation_history", found=len(rows)) + "\n" + \
                outcome.untrusted("history", history.format_rows(rows))
        if action == "recent":
            days = int(parameters.get("days") or 1)
            rows = history.recent(days=days, limit=40)
            if not rows:
                return outcome.done("conversation_history", found=0,
                                    note="no saved conversation in that period")
            return outcome.done("conversation_history", found=len(rows)) + "\n" + \
                outcome.untrusted("history", history.format_rows(rows))
        if action == "day":
            day = _day_from(parameters)
            if day is None:
                return outcome.ask("conversation_history",
                                   "which day — say a date like '2 November' or 'kal'")
            iso = day.isoformat()
            rows = history.on_day(iso, limit=150)
            summary = history.summaries().get(iso, "")
            if not rows:
                return outcome.done("conversation_history", found=0, date=iso,
                                    weekday=day.strftime("%A"),
                                    note=f"no conversation saved on {iso}",
                                    days_with_history=", ".join(history.days_available()[:10]))
            body = (f"Summary of {iso}: {summary}\n\n" if summary else "") + \
                history.format_rows(rows, width=220)
            return outcome.done("conversation_history", found=len(rows), date=iso,
                                weekday=day.strftime("%A")) + "\n" + \
                outcome.untrusted("history", body)
        return outcome.failed("conversation_history", f"unknown action '{action}'")
    except Exception as e:
        return outcome.failed("conversation_history", f"could not read the history: {e}")


TOOL = {
    "name": "conversation_history",
    "description": (
        "Look up what the user and you said in EARLIER conversations — every conversation "
        "is saved on this PC, forever. action='day' with when=<the user's own words for the "
        "day, e.g. 'pichle mahine ki 2 tareekh', 'kal', '2 November'> or date YYYY-MM-DD, for "
        "'what did we talk about on <day>'; action='search' with query when they ask about "
        "something said before (searches all history); action='recent' with days (1 = today). "
        "Answer from what it returns, with the date, in your own words; never read the log out, "
        "never guess when it found nothing."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "day | search | recent"},
            "when": {"type": "STRING", "description": "the day in the user's words (day)"},
            "date": {"type": "STRING", "description": "YYYY-MM-DD (day), if you already know it"},
            "query": {"type": "STRING", "description": "words to look for (search)"},
            "days": {"type": "INTEGER", "description": "limit search to the last N days (default: all); recent: how many days"},
        },
        "required": ["action"],
    },
    "handler": conversation_history,
    "tier": "core",
}
