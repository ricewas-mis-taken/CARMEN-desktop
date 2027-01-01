"""Numbers that change by the minute, fetched here in half a second instead of searched for: what a stock or the market does.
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


def look_up(text, get=None):
    """What is known about it, as one line for Claude, or ""."""
    text, get = str(text or ""), get or _get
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
