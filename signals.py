"""Rule-based checks on upcoming earnings, company figures, and recent news.

Every check is a fixed, transparent rule with thresholds from config.json.
Missing data never blocks a trade on its own; it's reported as "unknown".
"""

import os
import re
from datetime import date, datetime, timedelta, timezone

import yfinance as yf

# ---------- upcoming earnings ----------

def next_earnings_date(symbol: str) -> date | None:
    try:
        dates = yf.Ticker(symbol).calendar.get("Earnings Date") or []
    except Exception:
        return None
    upcoming = [d for d in dates if d >= date.today()]
    return min(upcoming) if upcoming else None


def earnings_check(symbol: str, blackout_days: int) -> tuple[bool, str]:
    d = next_earnings_date(symbol)
    if d is None:
        return True, "earnings date unknown"
    days = (d - date.today()).days
    if days <= blackout_days:
        return False, f"earnings in {days} day(s) on {d}"
    return True, f"earnings {d}"


# ---------- company figures ----------

def company_check(symbol: str, require_profitable: bool, min_revenue_growth_pct: float) -> tuple[bool | None, str]:
    """(passes, note). None means the data could not be read, which is neither a pass nor a fail."""
    try:
        info = yf.Ticker(symbol).info or {}
    except Exception:
        return None, "company data unavailable"
    margin, growth = info.get("profitMargins"), info.get("revenueGrowth")
    if margin is None and growth is None:
        return None, "company data unavailable"
    notes = []
    if margin is None:
        notes.append("margin unknown")
    else:
        notes.append(f"margin {margin*100:.1f}%")
        if require_profitable and margin <= 0:
            return False, f"not profitable (margin {margin*100:.1f}%)"
    if growth is None:
        notes.append("revenue growth unknown")
    else:
        notes.append(f"revenue growth {growth*100:+.1f}%")
        if growth * 100 < min_revenue_growth_pct:
            return False, f"revenue growth {growth*100:+.1f}% below {min_revenue_growth_pct:+g}%"
    return True, ", ".join(notes)


# ---------- recent news ----------

# Rebuilt 2026-12-27 after reading 60 days of scored headlines: a third of the "bad news" was small price-target
# changes, and some was about other companies or was good news (a lawsuit being dismissed).
#
# Each headline gets a topic and points. A topic counts once per stock however many headlines repeat it, except
# SEVERE news, where a second headline is confirmation. So the -4 emergency sale needs either severe news reported
# twice, or four different kinds of trouble in three days.

# The headline must name the company itself. Text matched by the second pattern is a different company.
COMPANY = {
    "AAPL": r"apple", "AMGN": r"amgen", "AMZN": r"amazon|\baws\b", "AXP": r"american express|\bamex\b", "BA": r"boeing",
    "CAT": r"caterpillar", "CRM": r"salesforce", "CSCO": r"cisco", "CVX": r"chevron", "DIS": r"disney", "GS": r"goldman",
    "HD": r"home depot", "HON": r"honeywell", "IBM": r"\bibm\b", "JNJ": r"johnson & johnson|johnson and johnson|\bj&j\b",
    "JPM": r"jp ?morgan|j\.p\. ?morgan", "KO": r"coca-cola|coca cola", "MCD": r"mcdonald", "MMM": r"\b3m\b", "MRK": r"merck",
    "MSFT": r"microsoft", "NKE": r"\bnike\b", "NVDA": r"nvidia", "PG": r"procter|\bp&g\b", "SHW": r"sherwin", "TRV": r"travelers",
    "UNH": r"unitedhealth|\boptum", "V": r"\bvisa\b", "VZ": r"verizon", "WMT": r"walmart", "MU": r"micron"}
OTHER_COMPANY = {
    "MRK": r"merck kgaa", "KO": r"coca-cola (europacific|consolidated|hbc|femsa|bottl\w+|icecek|içecek|beverages|embonor|andina)",
    "HON": r"honeywell aerospace", "MCD": r"mcdonald'?s (holdings|franchise operators?)", "TRV": r"travelers (say|report|face|stranded)",
    "V": r"visa (applica|rule|polic|ban|fee|holder|program|requirement|interview|restriction)"}

BROKER_NAMES = {"JPM": ["jpmorgan", "jp morgan", "j.p. morgan"], "GS": ["goldman sachs", "goldman"]}
_ANALYST_ACTION = re.compile(
    r"^(?P<who>.+?)\s+(upgrades|downgrades|maintains|initiates|reiterates|resumes|raises|lowers|cuts|boosts|adjusts|trims)\b", re.I)


def is_broker_note(symbol: str, headline: str) -> bool:
    """True when the headline is `symbol`'s own analysts rating some other company. Alpaca tags those with the broker."""
    m = _ANALYST_ACTION.match(headline)
    if not m or symbol not in BROKER_NAMES:
        return False
    who, rest = m.group("who").lower(), headline[m.end():].lower()
    return any(n in who for n in BROKER_NAMES[symbol]) and not any(n in rest for n in BROKER_NAMES[symbol])


def is_about(symbol: str, headline: str) -> bool:
    """The headline names this company (not a namesake) and isn't its analysts writing about someone else."""
    h = headline.lower().replace("\u2019", "'")
    if symbol in OTHER_COMPANY:
        h = re.sub(OTHER_COMPANY[symbol], " ", h)
    return symbol not in COMPANY or (bool(re.search(COMPANY[symbol], h)) and not is_broker_note(symbol, headline))


_RATINGS = [("sell", 0), ("underweight", 0), ("underperform", 0), ("reduce", 0), ("hold", 1), ("neutral", 1), ("equal", 1),
            ("market perform", 1), ("peer perform", 1), ("sector perform", 1), ("in line", 1), ("buy", 2), ("overweight", 2), ("outperform", 2)]
_FROM_TO = re.compile(r"\bto ([a-z -]+?) from ([a-z -]+)", re.I)
_TARGET = re.compile(r"price target", re.I)
# "Barclays Upgrades X to Overweight", not "Verizon Announces Stadium Network Upgrades"
_RATING_CHANGE = re.compile(r"\b(up|down)grade[sd]?\b.*\b(to|rating|outlook|from)\b|\b(rating|debt|credit)\b.*\b(up|down)graded?\b|\bdowngrade[sd]?\b", re.I)
# "Disney to Acquire Assets from Character.ai Following Bankruptcy Filing": the disaster is somebody else's
_SOMEONE_ELSE = re.compile(r"\b(acquir\w+|assets (from|of)|supplier|rival|exposure to|creditor|lender|loan to|scam\w*)\b", re.I)
# A bank's market commentary isn't news about the bank
_COMMENTARY = re.compile(r"\b(strategists?|economists?|analysts?|federal reserve|rate cut|fed|forecasts?|sees|dimon warns)\b", re.I)
_PRODUCT_NEWS = re.compile(r"\b(defen[sc]e|protection|prevention|detection|solution|platform|capabilit\w+|partners? with|law firm|levi & korsinsky|webinar|investigations report|amicus|clients|supporting|"
                           r"llp|lead plaintiff|investors reminded|reminds|sold at|strategists|"
                           r"rosen law|pomerantz|shareholder alert|investor alert|biosimilars?)\b", re.I)
_RULED_OUT = re.compile(r"\b(den(y|ies|ied)|dismiss\w*|rejects?|rejected|cleared|clears|(drops?|dropped|ends|closes) (\w+ ){0,3}(lawsuit|suit|case|probe|charges|investigation|claims)|settle\w*|reaches .*settlement|wins|won|no evidence|unfounded|averts?|avoids?|recovers? from|resumes?|resolves?d?|in favor of|victory|decertif\w+|sets? aside|set aside|overturn\w*|concludes?|withdrawn|easing)\b", re.I)
SEVERE = re.compile(
    r"\b(files? for (chapter 11|bankruptcy)|bankruptcy (filing|protection)|accounting (irregularities|fraud|probe|scandal)|"
    r"criminal (probe|investigation)|restat(es?|ement|ing) (of |its |earnings|results|financ)|securities fraud charges|fraud charges|charged with fraud|indict(ed|ment)|"
    r"criminal charges|delist(ed|ing)|trading halted|going concern|auditor resigns|suspends? (its )?dividend|(withdraws?|suspends?|pulls?) (its )?(\w+[- ]?\w* )?(guidance|outlook|forecast)|"
    r"fleet grounded|grounds? (all|entire|the) .*(fleet|jets|planes|aircraft)|market withdrawal|massive data breach)\b", re.I)
TOPICS = [  # (topic, points, pattern), checked in order; the first match wins
    ("outlook", -2, r"(cuts?|lowers?|lowered|slashes|trims|reduces|withdraws) (its |full-year |annual |fy ?\d* |q\d |quarterly |profit |sales |revenue |earnings )*(guidance|outlook|forecast)|profit warning|"
                    r"warns? (of|on|about) .*(margin|profit|sales|revenue|demand|earnings|loss)"),
    ("results", -1, r"\bmiss(es|ed)?\b.*(estimate|expectation|forecast|revenue|earnings|eps|sales)|(earnings|revenue|sales|profit|eps|guidance) miss|falls short"),
    ("legal", -1, r"\b(probe|investigation|subpoena\w*|antitrust|fined|penalt(y|ies)|raided)\b"),
    ("safety", -1, r"\b(recalls?|data breach|hacked|ransomware)\b"),
    ("jobs", -1, r"\b(layoffs?|lays off|job cuts)\b"),
    ("leadership", -1, r"\b(ceo|cfo|chief executive|chief financial officer|chair(man|woman)?)\b.*\b(resigns|ousted|steps down|fired)\b"),
    ("price", -1, r"\b(shares|stock)\b.*\b(plunges?|tumbles?|slumps?|sinks?|crash\w*)\b"),
    ("legal", -1, r"\b(lawsuit|sued|class action)\b"),
    ("short seller", -1, r"\bshort[- ]seller\b"),
    ("outlook", 2, r"(raises?|raised|lifts|boosts|hikes) (its |full-year |annual |fy ?\d* |q\d |quarterly |profit |sales |revenue |earnings )*(guidance|outlook|forecast)"),
    ("results", 1, r"\b(beats?|tops?|exceed(s|ed|ing)?)\b.*(estimate|expectation|forecast)|record (revenue|profit|earnings|sales)"),
    ("approval", 1, r"\b(fda|ec|eu|regulator\w*)\b.*\bapprov(al|es|ed)\b"),
    ("payout", 1, r"\b(buyback|repurchase program|(raises|increases|boosts|hikes) (its )?(quarterly )?dividend|dividend increase)\b"),
    ("contract", 1, r"\b(wins?|awarded|secures?)\b.*\b(contract|order)\b"),
    ("price", 1, r"\b(shares|stock)\b.*\b(surges?|soars?|jumps?|rall(y|ies))\b"),
]
TOPICS = [(t, n, re.compile(rx, re.I)) for t, n, rx in TOPICS]


def classify(symbol: str, headline: str) -> tuple[str, int]:
    """(topic, points) for one headline about `symbol`. ("", 0) when it isn't news that hurts or helps the company."""
    h = headline.replace("\u2019", "'")
    if not is_about(symbol, h):
        return "", 0
    ruled_out = bool(_RULED_OUT.search(h))
    if SEVERE.search(h) and not ruled_out and not _SOMEONE_ELSE.search(h):
        return "severe", -2
    if symbol in BROKER_NAMES and _COMMENTARY.search(h):
        return "", 0
    if _TARGET.search(h):
        return "", 0  # price targets mostly follow the price
    if _RATING_CHANGE.search(h):
        m = _FROM_TO.search(h)
        rank = [next((r for k, r in _RATINGS if k in x.lower()), None) for x in m.groups()] if m else [None, None]
        if None not in rank:
            return "analyst", (rank[0] > rank[1]) - (rank[0] < rank[1])
        return "analyst", 1 if re.search(r"upgrade", h, re.I) else -1
    name = COMPANY.get(symbol, "$^")
    if re.search(rf"({name})[^,;]*?((?:'s)? (\w+ ){{0,4}}(lawsuit|case|appeal) against|\bsues\b|files? (a )?(\w+ )?lawsuit)", h, re.I):
        return "", 0  # the company is the one suing
    for topic, points, rx in TOPICS:
        if rx.search(h):
            if topic in ("safety", "legal", "results", "approval") and _PRODUCT_NEWS.search(h):
                return "", 0  # a security product, a law firm looking for clients, or a rival's copy of a drug
            return ("", 0) if points < 0 and ruled_out else (topic, points)
    return "", 0


def combine(scored: list[tuple[str, int, str]]) -> int:
    """Total for one stock from (topic, points, headline): each topic once, severe news up to twice."""
    severe = {h.lower() for t, _, h in scored if t == "severe"}
    worst, best = {}, {}
    for topic, points, _ in scored:
        if topic and topic != "severe":
            worst[topic], best[topic] = min(worst.get(topic, 0), points), max(best.get(topic, 0), points)
    return -2 * min(2, len(severe)) + sum(worst.values()) + (0 if severe else sum(best.values()))


class NewsScorer:
    def __init__(self, lookback_days: int):
        from alpaca.data.historical.news import NewsClient

        key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
        self.client = NewsClient(key, secret) if key and secret and not key.startswith("your_") else None
        self.lookback_days = lookback_days
        self.cache: dict[str, tuple[int, list[str]]] = {}

    def score(self, symbol: str) -> tuple[int | None, list[str]]:
        """Sum of headline scores over the lookback window, plus the scored headlines."""
        if "/" in symbol:  # crypto: Alpaca's feed has none, so use Yahoo Finance headlines
            return self._crypto_score(symbol)
        if self.client is None:
            return None, []
        if symbol not in self.cache:
            from alpaca.data.requests import NewsRequest
            try:
                start = datetime.now(timezone.utc) - timedelta(days=self.lookback_days)
                items = self.client.get_news(NewsRequest(symbols=symbol, start=start, limit=50)).data["news"]
            except Exception:
                return None, []
            # Only count stories mainly about this company, not roundups naming many tickers.
            scored = [(*classify(symbol, n.headline), n.headline) for n in items if len(n.symbols) <= 3]
            self.cache[symbol] = (combine(scored), [f"{p:+d} [{t}] {h}" for t, p, h in scored if p])
        return self.cache[symbol]

    def _crypto_score(self, symbol: str) -> tuple[int | None, list[str]]:
        if symbol not in self.cache:
            try:
                items = yf.Ticker(symbol.replace("/", "-")).news or []
            except Exception:
                return None, []
            cutoff = datetime.now(timezone.utc) - timedelta(days=self.lookback_days)
            scored = []
            for item in items:
                c = item.get("content", item)
                title, when = c.get("title") or "", c.get("pubDate")
                try:
                    if when and datetime.fromisoformat(when.replace("Z", "+00:00")) < cutoff:
                        continue
                except ValueError:
                    pass
                scored.append((*classify(symbol, title), title))
            self.cache[symbol] = (combine(scored), [f"{p:+d} [{t}] {h}" for t, p, h in scored if p])
        return self.cache[symbol]
