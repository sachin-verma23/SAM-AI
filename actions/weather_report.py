"""weather_report — the real weather for a city, spoken and shown on screen.

It used to open a Google search and say "Showing the weather", so SAM could
never say the forecast. Now it asks Open-Meteo (free, no API key): the city's
coordinates from its geocoding API, then current conditions and a 3-day
forecast. Only the city name is sent. If that fails, the browser search is
still the fallback, and the answer says it is only a search.
"""
import webbrowser
from urllib.parse import quote_plus

import requests

_GEO = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST = "https://api.open-meteo.com/v1/forecast"
_TIMEOUT = 6

# WMO weather codes -> words
_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rain",
    65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow",
    73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
    82: "violent showers", 85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with heavy hail",
}


def _words(code) -> str:
    try:
        return _CODES.get(int(code), "unknown conditions")
    except (TypeError, ValueError):
        return "unknown conditions"


def _day_index(when: str) -> int:
    w = (when or "").lower()
    if "day after" in w or "parso" in w:
        return 2
    if "tomorrow" in w or "kal" in w:
        return 1
    return 0


def fetch(city: str, when: str = "today") -> tuple[str, str]:
    """(spoken summary, panel text). Raises when the weather cannot be fetched."""
    geo = requests.get(_GEO, params={"name": city, "count": 1, "format": "json"},
                       timeout=_TIMEOUT).json()
    places = geo.get("results") or []
    if not places:
        raise LookupError(f"no place called {city!r} was found")
    p = places[0]
    name = ", ".join(x for x in (p.get("name"), p.get("admin1"), p.get("country")) if x)
    data = requests.get(_FORECAST, params={
        "latitude": p["latitude"], "longitude": p["longitude"], "timezone": "auto",
        "forecast_days": 3,
        "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    }, timeout=_TIMEOUT).json()
    cur, daily = data.get("current") or {}, data.get("daily") or {}
    days = daily.get("time") or []
    if not cur and not days:
        raise ValueError("the weather service sent no data")

    lines = []
    if cur:
        lines.append(f"Now: {cur.get('temperature_2m')}°C, {_words(cur.get('weather_code'))}, "
                     f"humidity {cur.get('relative_humidity_2m')}%, wind {cur.get('wind_speed_10m')} km/h")
    for i, day in enumerate(days):
        rain = (daily.get("precipitation_probability_max") or [None] * 3)[i]
        lines.append(f"{day}: {_words(daily['weather_code'][i])}, "
                     f"{daily['temperature_2m_min'][i]}–{daily['temperature_2m_max'][i]}°C"
                     + (f", rain chance {rain}%" if rain is not None else ""))

    i = min(_day_index(when), max(len(days) - 1, 0))
    label = ("today", "tomorrow", "the day after tomorrow")[i]
    if days:
        rain = (daily.get("precipitation_probability_max") or [None] * 3)[i]
        spoken = (f"Weather in {name} {label}: {_words(daily['weather_code'][i])}, "
                  f"{daily['temperature_2m_min'][i]} to {daily['temperature_2m_max'][i]} °C"
                  + (f", {rain}% chance of rain" if rain is not None else "") + ".")
        if i == 0 and cur:
            spoken += f" Right now it is {cur.get('temperature_2m')} °C."
    else:
        spoken = f"Weather in {name} now: {lines[0][5:]}."
    return spoken, "\n".join(lines)


def weather_action(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    city = str(params.get("city") or "").strip()
    when = str(params.get("time") or params.get("when") or "today").strip() or "today"
    if not city:
        msg = "The city is missing for the weather report."
        _log(msg, player)
        return msg

    try:
        spoken, panel = fetch(city, when)
        _log(spoken, player)
        if player:
            try:
                player.show_content(f"WEATHER — {city}", panel)
            except Exception:
                pass
        _remember(session_memory, f"weather in {city} {when}", spoken)
        return spoken
    except Exception as e:
        _log(f"Live weather unavailable ({e}); opening a search instead.", player)

    search_query = f"weather in {city} {when}"
    try:
        if not webbrowser.open(f"https://www.google.com/search?q={quote_plus(search_query)}"):
            raise RuntimeError("webbrowser.open returned False")
    except Exception as e:
        msg = f"I couldn't get the weather for {city}: {e}"
        _log(msg, player)
        return msg
    msg = (f"I couldn't fetch live weather data for {city}, so I opened a weather search "
           f"in the browser instead.")
    _remember(session_memory, search_query, msg)
    return msg


def _remember(session_memory, query: str, response: str) -> None:
    if session_memory:
        try:
            session_memory.set_last_search(query=query, response=response)
        except Exception:
            pass


def _log(message: str, player=None) -> None:
    print(f"[Weather] {message}")
    if player:
        try:
            player.write_log(f"SAM: {message}")
        except Exception:
            pass


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "weather_report",
    "description": ("Gets the real weather for a city: current conditions and the forecast for "
                    "today, tomorrow or the day after. Say the result to the user; the details "
                    "are also shown on screen."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "city": {
                "type": "STRING",
                "description": "City name"
            },
            "time": {
                "type": "STRING",
                "description": "today (default), tomorrow, or day after tomorrow"
            }
        },
        "required": [
            "city"
        ]
    },
    "handler": weather_action,
}
