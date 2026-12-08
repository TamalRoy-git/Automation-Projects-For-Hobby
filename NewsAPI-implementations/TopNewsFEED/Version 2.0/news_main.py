"""
secondary.py  -  data layer for the NEO//NEWS dashboard (updated version of your script)

What changed compared with the original script
  * Everything is wrapped in functions, so interface.py can import it safely
    (importing no longer fires API calls).
  * World headlines come from a curated list of international newspapers, plus
    Tech / Science / Sports / Health category tabs.  No trading news.
  * Error handling for network failures, bad API keys and rate limits.
  * Disk cache + daily request counter, so the free NewsAPI quota is not burned.
  * Weather from Open-Meteo (free, no API key) and a daily quote with a
    portrait fetched from Wikipedia/Wikimedia Commons.
  * Still works as a terminal program:  python secondary.py [--all]

Requires:  pip install requests python-dotenv pillow
Key file:  .env  ->  NEWS_API_KEY=your_key_here
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote as url_quote

import requests
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("NEWS_API_KEY")

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
SETTINGS_FILE = BASE_DIR / "config.json"

NEWSAPI_BASE = "https://newsapi.org/v2/"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
WIKI_SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/"

# Wikimedia asks every client to identify itself.
USER_AGENT = "NeoNewsDashboard/1.0 (personal desktop project; python-requests)"

DAILY_LIMIT = 100          # NewsAPI free plan: requests per day
MAX_WORLD_SOURCES = 20     # NewsAPI allows up to 20 sources per request

DEFAULT_SETTINGS = {
    "city": "Dhaka",             # change here or from the dashboard's location box
    "country": "us",             # country used by the Tech/Science/Sports/Health tabs
    "units": "metric",           # "metric" (°C, km/h) or "imperial" (°F, mph)
    "news_ttl_minutes": 60,      # how long cached news is reused
    "page_size": 15,             # stories shown per tab
}

# Tab name -> how it is fetched.  WORLD has no NewsAPI category, so it is built
# from many newspapers at once.
NEWS_TABS = {
    "WORLD": {"world": True},
    "TECH": {"category": "technology"},
    "SCIENCE": {"category": "science"},
    "SPORTS": {"category": "sports"},
    "HEALTH": {"category": "health"},
}

# NewsAPI source ids.  The list is validated against NewsAPI's own sources
# endpoint (cached for a week), so ids that do not exist are skipped.
PREFERRED_WORLD_SOURCES = [
    "bbc-news", "reuters", "associated-press", "al-jazeera-english", "cnn",
    "the-guardian-uk", "the-washington-post", "abc-news", "nbc-news", "cbs-news",
    "npr", "cbc-news", "abc-news-au", "the-times-of-india", "the-hindu",
    "independent", "time", "newsweek", "politico", "usa-today",
]


# --------------------------------------------------------------------------- #
#  Small helpers
# --------------------------------------------------------------------------- #
class NewsError(Exception):
    """Anything that goes wrong while talking to NewsAPI."""


class WeatherError(Exception):
    """Anything that goes wrong while fetching weather."""


def hyperlink(text: str, url: str) -> str:
    """Clickable link for terminals that support OSC 8 (kept from the original script)."""
    return f"\033]8;;{url}\033\\{text}\033]8;;\033\\"


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data) -> None:
    try:
        _ensure_dir(path.parent)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # a failed cache write must never break the app


def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    saved = _read_json(SETTINGS_FILE)
    if isinstance(saved, dict):
        settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
    return settings


def save_settings(settings: dict) -> None:
    _write_json(SETTINGS_FILE, {k: settings[k] for k in DEFAULT_SETTINGS if k in settings})


def time_ago(iso_time: str | None) -> str:
    """'2026-12-08T09:30:00Z' -> '3h ago'."""
    if not iso_time:
        return ""
    try:
        published = datetime.fromisoformat(iso_time.replace("Z", "+00:00"))
    except ValueError:
        return ""
    seconds = (datetime.now(timezone.utc) - published).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


# --------------------------------------------------------------------------- #
#  NewsAPI usage counter (so the dashboard can show your daily quota)
# --------------------------------------------------------------------------- #
def _usage_path() -> Path:
    return CACHE_DIR / "usage.json"


def _record_request() -> None:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage = _read_json(_usage_path()) or {}
    count = usage.get("count", 0) if usage.get("date") == today else 0
    _write_json(_usage_path(), {"date": today, "count": count + 1})


def get_usage() -> tuple[int, int]:
    """(requests used today, daily limit)."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage = _read_json(_usage_path()) or {}
    return (usage.get("count", 0) if usage.get("date") == today else 0), DAILY_LIMIT


# --------------------------------------------------------------------------- #
#  News
# --------------------------------------------------------------------------- #
@dataclass
class FetchResult:
    articles: list
    source: str            # "live" | "cache" | "stale" | "error"
    fetched_at: float
    error: str | None = None


_FRIENDLY_ERRORS = {
    "apiKeyInvalid": "Your NewsAPI key was rejected. Check NEWS_API_KEY in .env.",
    "apiKeyMissing": "NEWS_API_KEY is missing. Add it to your .env file.",
    "apiKeyDisabled": "Your NewsAPI key has been disabled.",
    "rateLimited": "NewsAPI daily request limit reached. Cached stories are shown when available.",
    "maximumResultsReached": "NewsAPI result limit reached for the free plan.",
}


def _newsapi_get(endpoint: str, params: dict) -> dict:
    if not API_KEY:
        raise NewsError("NEWS_API_KEY not found. Create a .env file next to the scripts "
                        "containing:  NEWS_API_KEY=your_key_here")
    try:
        response = requests.get(
            NEWSAPI_BASE + endpoint,
            params=params,
            headers={"X-Api-Key": API_KEY},   # header auth, as in the original script
            timeout=15,
        )
    except requests.exceptions.Timeout:
        raise NewsError("NewsAPI timed out. Check your connection and try again.")
    except requests.exceptions.RequestException as exc:
        raise NewsError(f"Network error ({exc.__class__.__name__}). Are you online?")

    _record_request()
    try:
        payload = response.json()
    except ValueError:
        raise NewsError(f"NewsAPI sent an unreadable reply (HTTP {response.status_code}).")

    if payload.get("status") != "ok":
        code = payload.get("code", "unknown")
        raise NewsError(_FRIENDLY_ERRORS.get(code, f"{code}: {payload.get('message', 'request failed')}"))
    return payload


def resolve_world_sources() -> list[str]:
    """Keep only the preferred newspapers that NewsAPI actually offers (cached 7 days)."""
    path = CACHE_DIR / "sources.json"
    cached = _read_json(path)
    if cached and cached.get("ids") and time.time() - cached.get("t", 0) < 7 * 86400:
        return cached["ids"]
    try:
        payload = _newsapi_get("top-headlines/sources", {"language": "en"})
    except NewsError:
        if cached and cached.get("ids"):
            return cached["ids"]
        raise
    available = {s["id"] for s in payload.get("sources", []) if s.get("id")}
    ids = [s for s in PREFERRED_WORLD_SOURCES if s in available][:MAX_WORLD_SOURCES]
    if len(ids) < 3:                       # preferred list unusable -> any English sources
        ids = sorted(available)[:MAX_WORLD_SOURCES]
    if not ids:
        raise NewsError("NewsAPI returned no usable news sources.")
    _write_json(path, {"t": time.time(), "ids": ids})
    return ids


def _normalize(raw_articles: list) -> list[dict]:
    """Drop removed/duplicate stories and tidy titles ('Headline - BBC News' -> 'Headline')."""
    cleaned, seen = [], set()
    for raw in raw_articles or []:
        title = (raw.get("title") or "").strip()
        url = raw.get("url") or ""
        if not title or not url or "[Removed]" in title or "[Removed]" in url:
            continue
        source = (raw.get("source") or {}).get("name") or "Unknown"
        title = re.sub(rf"\s+[-–|]\s+{re.escape(source)}\s*$", "", title, flags=re.I)
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        description = re.sub(r"<[^>]+>", "", raw.get("description") or "").strip()
        cleaned.append({
            "title": title,
            "source": source,
            "description": description,
            "url": url,
            "image": raw.get("urlToImage"),
            "published_at": raw.get("publishedAt"),
        })
    return cleaned


def _diversify(articles: list[dict], limit: int, per_source: int = 3) -> list[dict]:
    """Mix newspapers: at most `per_source` stories from each outlet."""
    counts, picked, overflow = {}, [], []
    for article in articles:
        used = counts.get(article["source"], 0)
        if used < per_source:
            picked.append(article)
            counts[article["source"]] = used + 1
        else:
            overflow.append(article)
        if len(picked) >= limit:
            break
    if len(picked) < limit:
        picked += overflow[: limit - len(picked)]
    return picked[:limit]


def _fetch_tab(tab: str, settings: dict) -> list[dict]:
    spec = NEWS_TABS[tab]
    if spec.get("world"):
        params = {"sources": ",".join(resolve_world_sources()), "pageSize": 100}
    else:
        params = {"category": spec["category"], "country": settings["country"], "pageSize": 40}
    payload = _newsapi_get("top-headlines", params)
    return _diversify(_normalize(payload.get("articles")), settings["page_size"])


def get_news(tab: str = "WORLD", force: bool = False, settings: dict | None = None) -> FetchResult:
    """Cached fetch. Never raises: problems come back inside FetchResult."""
    settings = settings or load_settings()
    ttl = float(settings["news_ttl_minutes"]) * 60
    key = "world" if NEWS_TABS[tab].get("world") else f"{tab.lower()}_{settings['country']}"
    path = CACHE_DIR / f"news_{key}.json"
    cached = _read_json(path)
    cached_ok = isinstance(cached, dict) and isinstance(cached.get("articles"), list)

    if cached_ok and not force and time.time() - cached["t"] < ttl:
        return FetchResult(cached["articles"], "cache", cached["t"])
    try:
        articles = _fetch_tab(tab, settings)
    except NewsError as exc:
        if cached_ok:
            return FetchResult(cached["articles"], "stale", cached["t"], str(exc))
        return FetchResult([], "error", time.time(), str(exc))
    except Exception as exc:  # unexpected shape of data etc.
        return FetchResult(cached["articles"] if cached_ok else [], "stale" if cached_ok else "error",
                           cached["t"] if cached_ok else time.time(), f"Unexpected error: {exc}")
    now = time.time()
    _write_json(path, {"t": now, "articles": articles})
    return FetchResult(articles, "live", now)


# --------------------------------------------------------------------------- #
#  Weather (Open-Meteo, no key needed)
# --------------------------------------------------------------------------- #
WMO_CODES = {
    0: ("Clear sky", "clear"), 1: ("Mainly clear", "clear"), 2: ("Partly cloudy", "partly"),
    3: ("Overcast", "cloud"), 45: ("Fog", "fog"), 48: ("Rime fog", "fog"),
    51: ("Light drizzle", "rain"), 53: ("Drizzle", "rain"), 55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "rain"), 57: ("Freezing drizzle", "rain"),
    61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "rain"), 67: ("Freezing rain", "rain"),
    71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"), 77: ("Snow grains", "snow"),
    80: ("Rain showers", "rain"), 81: ("Rain showers", "rain"), 82: ("Violent showers", "rain"),
    85: ("Snow showers", "snow"), 86: ("Snow showers", "snow"),
    95: ("Thunderstorm", "storm"), 96: ("Thunderstorm, hail", "storm"), 99: ("Thunderstorm, hail", "storm"),
}


def _geocode(city: str) -> dict:
    try:
        response = requests.get(GEOCODE_URL, params={"name": city, "count": 1, "language": "en", "format": "json"},
                                headers={"User-Agent": USER_AGENT}, timeout=10)
        response.raise_for_status()
        results = response.json().get("results") or []
    except (requests.RequestException, ValueError) as exc:
        raise WeatherError(f"Location lookup failed ({exc.__class__.__name__}).")
    if not results:
        raise WeatherError(f"Location '{city}' was not found.")
    top = results[0]
    return {"name": top.get("name", city), "country": top.get("country", ""),
            "lat": top["latitude"], "lon": top["longitude"]}


def get_weather(city: str | None = None, units: str | None = None) -> dict:
    """Current weather + 5-day forecast. Raises WeatherError if nothing usable is available."""
    settings = load_settings()
    city = (city or settings["city"]).strip()
    units = units or settings["units"]
    metric = units == "metric"

    cache_path = CACHE_DIR / "weather.json"
    store = _read_json(cache_path) or {}
    cache_key = f"{city.lower()}|{units}"
    entry = store.get(cache_key)
    if entry and time.time() - entry["t"] < 20 * 60:      # 20-minute cache
        return entry["data"]

    try:
        place = _geocode(city)
        response = requests.get(FORECAST_URL, params={
            "latitude": place["lat"], "longitude": place["lon"],
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,"
                       "weather_code,wind_speed_10m,pressure_msl",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max,sunrise,sunset",
            "timezone": "auto", "forecast_days": 5,
            "temperature_unit": "celsius" if metric else "fahrenheit",
            "wind_speed_unit": "kmh" if metric else "mph",
        }, headers={"User-Agent": USER_AGENT}, timeout=12)
        response.raise_for_status()
        raw = response.json()
        cur, daily = raw["current"], raw["daily"]
    except WeatherError:
        if entry:
            return entry["data"]
        raise
    except (requests.RequestException, ValueError, KeyError) as exc:
        if entry:
            return entry["data"]
        raise WeatherError(f"Weather service unavailable ({exc.__class__.__name__}).")

    label, icon = WMO_CODES.get(cur.get("weather_code", 0), ("Unknown", "cloud"))
    forecast = []
    for i, day in enumerate(daily["time"]):
        _, day_icon = WMO_CODES.get(daily["weather_code"][i], ("", "cloud"))
        forecast.append({
            "day": "TODAY" if i == 0 else datetime.strptime(day, "%Y-%m-%d").strftime("%a").upper(),
            "icon": day_icon,
            "hi": round(daily["temperature_2m_max"][i]),
            "lo": round(daily["temperature_2m_min"][i]),
            "rain": daily["precipitation_probability_max"][i] or 0,
        })
    data = {
        "city": place["name"], "country": place["country"], "lat": place["lat"], "lon": place["lon"],
        "temp": round(cur["temperature_2m"]), "feels": round(cur["apparent_temperature"]),
        "humidity": round(cur["relative_humidity_2m"]), "wind": round(cur["wind_speed_10m"]),
        "pressure": round(cur.get("pressure_msl") or 0), "label": label, "icon": icon,
        "is_day": bool(cur.get("is_day", 1)),
        "unit": "°C" if metric else "°F", "wind_unit": "km/h" if metric else "mph",
        "sunrise": daily["sunrise"][0][-5:], "sunset": daily["sunset"][0][-5:],
        "updated": datetime.now().strftime("%H:%M"), "daily": forecast,
    }
    store[cache_key] = {"t": time.time(), "data": data}
    _write_json(cache_path, store)
    return data


# --------------------------------------------------------------------------- #
#  Daily quote + portrait
# --------------------------------------------------------------------------- #
# Quotes below come from documented speeches, books and letters.  Many quotes
# online are misattributed, so check a source before adding your own.
# "wiki" is the Wikipedia article title used to fetch a portrait.
QUOTES = [
    {"text": "Imagination is more important than knowledge.",
     "author": "Albert Einstein", "role": "Theoretical physicist", "wiki": "Albert Einstein"},
    {"text": "I learned that courage was not the absence of fear, but the triumph over it.",
     "author": "Nelson Mandela", "role": "Anti-apartheid leader, President of South Africa", "wiki": "Nelson Mandela"},
    {"text": "Life is not easy for any of us. But what of that? We must have perseverance and above all confidence in ourselves.",
     "author": "Marie Curie", "role": "Physicist and chemist, two-time Nobel laureate", "wiki": "Marie Curie"},
    {"text": "Injustice anywhere is a threat to justice everywhere.",
     "author": "Martin Luther King Jr.", "role": "Civil rights leader", "wiki": "Martin Luther King Jr."},
    {"text": "The only way to do great work is to love what you do.",
     "author": "Steve Jobs", "role": "Co-founder of Apple", "wiki": "Steve Jobs"},
    {"text": "Never give in, except to convictions of honour and good sense.",
     "author": "Winston Churchill", "role": "British Prime Minister", "wiki": "Winston Churchill"},
    {"text": "If I have seen further, it is by standing on the shoulders of giants.",
     "author": "Isaac Newton", "role": "Mathematician and physicist", "wiki": "Isaac Newton"},
    {"text": "The unexamined life is not worth living.",
     "author": "Socrates", "role": "Philosopher, as recorded by Plato", "wiki": "Socrates"},
    {"text": "Faith is the bird that feels the light and sings when the dawn is still dark.",
     "author": "Rabindranath Tagore", "role": "Poet, Nobel laureate in Literature", "wiki": "Rabindranath Tagore"},
    {"text": "Look up at the stars and not down at your feet.",
     "author": "Stephen Hawking", "role": "Theoretical physicist", "wiki": "Stephen Hawking"},
    {"text": "One child, one teacher, one book, one pen can change the world.",
     "author": "Malala Yousafzai", "role": "Education activist, Nobel Peace Prize laureate", "wiki": "Malala Yousafzai"},
    {"text": "Be water, my friend.",
     "author": "Bruce Lee", "role": "Martial artist and actor", "wiki": "Bruce Lee"},
    {"text": "You must do the thing you think you cannot do.",
     "author": "Eleanor Roosevelt", "role": "Diplomat and human rights advocate", "wiki": "Eleanor Roosevelt"},
    {"text": "That's one small step for man, one giant leap for mankind.",
     "author": "Neil Armstrong", "role": "Astronaut, first person on the Moon", "wiki": "Neil Armstrong"},
    {"text": "Genius is one per cent inspiration, ninety-nine per cent perspiration.",
     "author": "Thomas Edison", "role": "Inventor", "wiki": "Thomas Edison"},
    {"text": "Although the world is full of suffering, it is full also of the overcoming of it.",
     "author": "Helen Keller", "role": "Author and disability rights advocate", "wiki": "Helen Keller"},
    {"text": "Well done is better than well said.",
     "author": "Benjamin Franklin", "role": "Writer, scientist and statesman", "wiki": "Benjamin Franklin"},
    {"text": "If there is no struggle, there is no progress.",
     "author": "Frederick Douglass", "role": "Abolitionist and writer", "wiki": "Frederick Douglass"},
    {"text": "We are a way for the cosmos to know itself.",
     "author": "Carl Sagan", "role": "Astronomer and science communicator", "wiki": "Carl Sagan"},
    {"text": "I have learned over the years that when one's mind is made up, this diminishes fear.",
     "author": "Rosa Parks", "role": "Civil rights activist", "wiki": "Rosa Parks"},
    {"text": "I've failed over and over and over again in my life. And that is why I succeed.",
     "author": "Michael Jordan", "role": "Basketball player", "wiki": "Michael Jordan"},
    {"text": "Dream, dream, dream. Dreams transform into thoughts and thoughts result in action.",
     "author": "A. P. J. Abdul Kalam", "role": "Aerospace scientist, President of India", "wiki": "A. P. J. Abdul Kalam"},
]


def get_daily_quote(offset: int = 0) -> dict:
    """Same quote all day; `offset` lets the dashboard's NEXT button step through the list."""
    index = (date.today().toordinal() + offset) % len(QUOTES)
    return dict(QUOTES[index], index=index)


def fetch_portrait(wiki_title: str) -> Path | None:
    """Download (and cache) the Wikipedia lead image for `wiki_title`. Returns None when offline."""
    folder = _ensure_dir(CACHE_DIR / "portraits")
    slug = re.sub(r"\W+", "_", wiki_title).strip("_").lower()
    path = folder / f"{slug}.img"
    if path.exists() and path.stat().st_size > 1000:
        return path
    headers = {"User-Agent": USER_AGENT}
    try:
        summary = requests.get(WIKI_SUMMARY_URL + url_quote(wiki_title.replace(" ", "_"), safe=""),
                               headers=headers, timeout=10)
        summary.raise_for_status()
        thumb = (summary.json().get("thumbnail") or {}).get("source")
        if not thumb:
            return None
        # Wikimedia only serves fixed thumbnail widths; 500px is one of them.
        candidates = [re.sub(r"/\d+px-", "/500px-", thumb), thumb]
        for url in candidates:
            image = requests.get(url, headers=headers, timeout=15)
            if image.ok and image.headers.get("content-type", "").startswith("image") and len(image.content) > 1000:
                path.write_bytes(image.content)
                return path
    except (requests.RequestException, ValueError, OSError):
        pass
    return None


# --------------------------------------------------------------------------- #
#  Generic image download (news thumbnails) + cache housekeeping
# --------------------------------------------------------------------------- #
def download_image(url: str | None, subdir: str = "thumbs", max_bytes: int = 3_000_000) -> Path | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    folder = _ensure_dir(CACHE_DIR / subdir)
    path = folder / (hashlib.md5(url.encode("utf-8")).hexdigest() + ".img")
    if path.exists() and path.stat().st_size > 500:
        return path
    try:
        with requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=8, stream=True) as response:
            response.raise_for_status()
            if not response.headers.get("content-type", "").lower().startswith("image"):
                return None
            data = bytearray()
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > max_bytes:
                    return None
        path.write_bytes(bytes(data))
        return path
    except (requests.RequestException, OSError):
        return None


def prune_cache(subdir: str = "thumbs", keep: int = 300) -> None:
    """Keep only the newest `keep` files of a cache folder."""
    folder = CACHE_DIR / subdir
    try:
        files = sorted(folder.glob("*.img"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
#  Terminal mode (the original behaviour, upgraded)
# --------------------------------------------------------------------------- #
def _print_tab(tab: str, limit: int = 5) -> None:
    result = get_news(tab)
    print(f"\n{'=' * 18} {tab} ({result.source}) {'=' * 18}")
    if result.error:
        print("Note:", result.error)
    for article in result.articles[:limit]:
        print("Title:", article["title"])
        print("Source:", article["source"])
        print("Description:", article["description"])
        print("URL:", hyperlink("LINK", article["url"]))
        print("Published At:", article["published_at"])
        print("-" * 50)


def main() -> None:
    tabs = list(NEWS_TABS) if "--all" in sys.argv else ["WORLD"]
    for tab in tabs:
        _print_tab(tab)
    try:
        w = get_weather()
        print(f"\nWEATHER  {w['city']}: {w['temp']}{w['unit']}, {w['label']} "
              f"(feels {w['feels']}{w['unit']}, humidity {w['humidity']}%)")
    except WeatherError as exc:
        print("\nWEATHER  unavailable:", exc)
    q = get_daily_quote()
    print(f"\nQUOTE OF THE DAY\n\"{q['text']}\"\n  - {q['author']}, {q['role']}")


if __name__ == "__main__":
    main()