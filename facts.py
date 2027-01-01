"""Numbers that change by the minute, fetched here in half a second instead of searched for: stocks, the market, the weather.
Claude gets them with his question."""
import json
import logging
import re
import urllib.parse
import urllib.request
from datetime import datetime

logger = logging.getLogger(__name__)
_MONEY = re.compile(r"\b(stocks?|stock market|the market|markets|shares?|share price|nasdaq|s&p|s and p|dow(?: jones)?|bitcoin|btc|ethereum|ticker|etf)\b", re.I)
_INDEXES = (("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^DJI", "Dow"))
_KNOWN = ((r"nasdaq", "^IXIC"), (r"s&p|s and p", "^GSPC"), (r"\bdow\b", "^DJI"), (r"bitcoin|\bbtc\b", "BTC-USD"), (r"ethereum", "ETH-USD"))
_COMPANY = re.compile(r"(?:how(?:'s| is| did| are)?|what(?:'s| is| about)?|check|and)\s+(?:the |my )?(.+?)(?:'s)?\s+(?:stocks?|shares?|share price|ticker|etf)\b", re.I)


def _get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=4) as r:
        return json.load(r)


def _quote(symbol, name, get):
    meta = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=1d&interval=1d")["chart"]["result"][0]["meta"]
    price, before = meta["regularMarketPrice"], meta.get("chartPreviousClose") or meta.get("previousClose")
    change = f", {100 * (price / before - 1):+.2f}% on the day" if before else ""
    return (f"{name or meta.get('shortName') or symbol}: {price:,.2f} {meta.get('currency') or ''}{change}, "
            f"as of {datetime.fromtimestamp(meta['regularMarketTime']):%a %b %d %H:%M}")


_WEATHER = re.compile(r"\b(weather|forecast|rain(?:ing|y)?|snow(?:ing|y)?|storm(?:y)?|temperature|how (?:hot|cold|warm)|umbrella|wind[yi]?)\b", re.I)
_PLACE = re.compile(r"\b(?:in|at|for|up in|over in) (?:the )?([A-Za-z][\w'.]+(?: [A-Za-z][\w'.]+){0,2})", re.I)
_NO_PLACE = re.compile(r"^(?:the |my )?(?:morning|afternoon|evening|night|weekend|week|day|today|tomorrow|tonight|now|an?|general|here|monday|tuesday|wednesday|thursday|friday|"
                       r"saturday|sunday|next|this|celsius|fahrenheit)\b", re.I)
_SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "fog", 48: "fog", 51: "drizzle", 53: "drizzle", 55: "drizzle", 61: "light rain", 63: "rain",
        65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow", 80: "showers", 81: "showers",
        82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}
_here = {}


def _where(text, get):
    """(name, latitude, longitude): the place he names, else where this computer is."""
    found = _PLACE.search(text)
    if found and not _NO_PLACE.match(found[1]):
        name = re.sub(r"\s+(?:today|tomorrow|tonight|now|right|this|next|on|at|for)\b.*", "", found[1], flags=re.I)
        for guess in dict.fromkeys((name, re.sub(r"(?<=[a-z])head\b", " Head", name), name.split()[0])):
            places = get(f"https://geocoding-api.open-meteo.com/v1/search?count=1&name={urllib.parse.quote(guess)}").get("results")
            if places:
                return f"{places[0]['name']}, {places[0].get('admin1') or places[0].get('country') or ''}", places[0]["latitude"], places[0]["longitude"]
        return None
    if not _here:
        me = get("https://ipwho.is/")
        _here.update(name=me["city"], at=(me["latitude"], me["longitude"]))
    return _here["name"], *_here["at"]


def weather(text, get):
    place = _where(text, get)
    if place is None:
        return ""
    name, north, east = place
    w = get(f"https://api.open-meteo.com/v1/forecast?latitude={north}&longitude={east}&timezone=auto&forecast_days=7&temperature_unit=fahrenheit&wind_speed_unit=mph"
            "&precipitation_unit=inch&current=temperature_2m,weather_code,wind_gusts_10m"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum,precipitation_probability_max,wind_gusts_10m_max")
    now, d = w["current"], w["daily"]

    def line(i, day):
        snow = f", {d['snowfall_sum'][i]:.0f} in snow" if d["snowfall_sum"][i] else ""
        return (f"{datetime.fromisoformat(day):%a %b %d}: {_SKY.get(d['weather_code'][i], '')}, {d['temperature_2m_min'][i]:.0f} to {d['temperature_2m_max'][i]:.0f} F, "
                f"{d['precipitation_probability_max'][i] or 0}% chance, {d['precipitation_sum'][i] or 0:.1f} in water{snow}, gusts {d['wind_gusts_10m_max'][i]:.0f} mph")
    return (f"Carmen looked this up just now, so no search is needed. Weather in {name}, now {now['temperature_2m']:.0f} F and {_SKY.get(now['weather_code'], '')}. "
            + "; ".join(line(i, day) for i, day in enumerate(d["time"])) + ".")


def look_up(text, get=None):
    """What is known about it, as one line for Claude, or ""."""
    text, get = str(text or ""), get or _get
    if _WEATHER.search(text):
        try:
            return weather(text, get)
        except Exception:
            logger.info("no weather", exc_info=True)
            return ""
    if not _MONEY.search(text):
        return ""
    wanted = [(symbol, "") for words, symbol in _KNOWN if re.search(words, text, re.I)]
    company = _COMPANY.search(text)
    try:
        if not wanted and company and not re.search(r"\b(?:stock market|the market|markets)\b", text, re.I):
            found = get(f"https://query1.finance.yahoo.com/v1/finance/search?quotesCount=3&newsCount=0&q={urllib.parse.quote(company[1])}")["quotes"]
            wanted = [(q["symbol"], q.get("shortname") or "") for q in found if q.get("quoteType") in ("EQUITY", "ETF", "INDEX", "CRYPTOCURRENCY")][:1]
        wanted = wanted or list(_INDEXES)
        return "Carmen looked this up just now, so no search is needed: " + "; ".join(_quote(s, n, get) for s, n in wanted[:3]) + "."
    except Exception:
        logger.info("no quote", exc_info=True)
        return ""
