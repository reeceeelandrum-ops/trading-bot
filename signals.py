"""Rule-based checks on upcoming earnings, company figures, and recent news.

Every check is a fixed, transparent rule with thresholds from config.json.
Missing data never blocks a trade on its own; it's reported as "unknown".
"""

import os
import re
import time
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
    "AAPL": r"apple", "AMGN": r"amgen", "AMZN": r"amazon|\baws\b", "AXP": r"american express|\bamex\b", "BA": r"boeing|737 max",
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
# A bank's market commentary isn't news about the bank, unless it is about its own results
_OWN_RESULTS = re.compile(r"\b(miss(es|ed)?|beats?|tops)\b.*(estimate|expectation)|\b(profit|earnings|revenue|full-year|annual) (guidance|outlook|forecast)", re.I)
_MACRO = re.compile(r"\b(federal reserve|fed|rate cuts?|gdp|s&p|oil|gold|bitcoin|stoxx|nasdaq|economy|recession)\b", re.I)
_COMMENTARY = re.compile(r"\b(strategists?|economists?|analysts?|federal reserve|rate cut|fed|forecasts?|sees|dimon warns)\b", re.I)
_PRODUCT_NEWS = re.compile(r"\b(defen[sc]e|protection|prevention|detection|solution|platform|capabilit\w+|partners? with|law firm|levi & korsinsky|webinar|investigations report|amicus|clients|supporting|"
                           r"llp|lead plaintiff|investors reminded|reminds|sold at|strategists|"
                           r"rosen law|pomerantz|shareholder alert|investor alert|biosimilars?)\b", re.I)
_RULED_OUT = re.compile(r"\b(den(y|ies|ied)|dismiss\w*|rejects?|rejected|cleared|clears|(drops?|dropped|ends|closes) (\w+ ){0,3}(lawsuit|suit|case|probe|charges|investigation|claims)|settle\w*|reaches .*settlement|wins|won(?!')|no evidence|unfounded|averts?|avoids?|recovers? from|resumes?|resolves?d?|in favor of|victory|decertif\w+|sets? aside|set aside|overturn\w*|concludes?|withdrawn|easing)\b", re.I)
# SEVERE news: the company itself must be the one in trouble, as the subject ("Boeing Files for Bankruptcy") or the
# target ("SEC Charges Boeing With Fraud"). Its name merely appearing ("Walmart Vendor Files for Bankruptcy") is not enough.
_ORG = r"(?:{name})[\w.&'-]*(?: (?:sachs|chase|depot|& co\.?|& gamble|& johnson|group|inc\.?|corp\.?|company|companies|co\.?|international))*"
_GAP = (r"(?: (?!(?:vendors?|suppliers?|customers?|clients?|partners?|rivals?|franchisees?|resellers?|retailers?|bottlers?|distributors?|contractors?|"
        r"lenders?|employees?|workers?|analysts?|bankers?|traders?|engineers?|actors?|drivers?|users?|patients?|members?|tool|data|watch|helps?|managers?|sellers?|thief|thieves|shoppers?|staffers?|executives?|driver|as|after|amid|"
        r"with|and|sues|gains|advises|completes|takes|exposed|retail|sapphire|pilots?|probe|says fraud|wins)\b)[\w.$%/'-]+){0,4}?")
_DID = "|".join([
    r"files? (?:for )?(?:voluntary )?(?:chapter (?:11|7)|bankruptcy|insolvency)", r"seeks? (?:chapter 11|bankruptcy|\$?\S* ?billion (?:government )?(?:aid|bailout))",
    r"(?:to )?restat(?:e|es|ing)\b.*(?:earnings|results|financial|statements|years|quarter|accounts)", r"(?:prior|previous\w*) (?:issued )?financial statements\b.*relied",
    r"(?:withdraws?|suspends?|pulls?|scraps?|abandons?) (?:[\w-]+ ){0,4}(?:guidance|outlook|forecast)", r"(?:to )?(?:suspends?|halts?|eliminates?|scraps?|slash(?:es)?|cuts?) (?:its )?(?:quarterly )?dividend",
    r"(?:is |was |has been )?(?:indicted|arrested|convicted)\b(?! of patent)", r"(?:is |was |has been )?charged (?:with|by|over)\b.*(?:fraud|brib|crim|corrupt|conspir)", r"(?:to )?pleads? guilty",
    r"(?:is |are )?(?:under|faces?|facing|hit with|discloses?) (?:[\w.]+ ){0,2}(?:criminal|fraud) (?:investigation|probe|charges?|inquiry)",
    r"receives? .*delisting notice", r"auditor .*(?:resigns|quits)", r"(?:discloses?|finds?|reveals?|admits?) (?:\w+ ){0,2}(?:accounting irregularities|material weakness|accounting fraud)",
    r"(?:faces? |raises? |warns? of )?going[- ]concern", r"delays? (?:\w+ ){0,2}(?:10-[kq]|annual report)", r"withdraws? .* from (?:the )?(?:us |u\.s\. )?market", r"announces? .*(?:market|worldwide) withdrawal",
    r"halts? .*production", r"(?:fleet|jets|planes|aircraft) grounded(?! (?:at|in) )", r"(?:shares |stock )?(?:trading )?halted"])
_DONE_TO = "|".join([
    r"{org} (?:stock|shares) \w+ (?:\S+ )?after (?:the )?(?:sec|doj|justice department|prosecutors) (?:files?|brings?) (?:\w+ )?(?:fraud|criminal) charges",
    r"(?:charges|indicts|accuses) {org}\b.*(?:fraud|crim|brib|corrupt)", r"(?:fraud|criminal|bribery|felony) charges? (?:\w+ )?against {org}", r"accounting (?:fraud|irregularities|scandal|probe) (?:at|by|against) {org}",
    r"criminal (?:probe|investigation|inquiry) (?:of|into|against) {org}", r"(?:doj|justice department|prosecutors?|fbi)\b.*{org}\b.*criminal", r"(?:nyse|nasdaq) (?:halts|delists|to delist|suspends) {org}", r"trading (?:in|of) {org}\b.*halted",
    r"\b(?:faa|u\.?s\.?|china|easa|europe|regulators?|world|airlines|president\b.*)\b.*(?<!breaks )(?<!break )\bground(?:s|ing)?\b(?! on\b).*(?:{org}|737 max)", r"orders {org} to (?:suspend|halt|stop|pull)", r"orders {org}\b.* (?:off|from) (?:the )?market"])
# Somebody else's trouble, or trouble that is over
_NOT_THEIRS = re.compile(r"\b(ex-|former\b|killing\b|killed\b|murder|suspect\b|voluntar(y|ily)\b.*\bdelist|delist\w*\b.*\bvoluntar|scams?\b|trade secrets|charges (are )?dropped|drops (?!after|as |on ).*charges|dismiss(es|ed)\b|"
                         r"cleared of|acquitted|reinstates|den(y|ies|ied) .*(rumou?r|report of)|no plans? to|won't)", re.I)
_SEVERE_CACHE: dict[str, re.Pattern] = {}


def is_severe(symbol: str, h: str) -> bool:
    if symbol not in COMPANY or _NOT_THEIRS.search(h):
        return False
    if symbol not in _SEVERE_CACHE:
        org = _ORG.replace("{name}", COMPANY[symbol])
        _SEVERE_CACHE[symbol] = re.compile(rf"\b{org}(?:,? (?:ceo|cfo|chair\w*)(?: \w+){{0,2}})?{_GAP},? (?:{_DID})|{_DONE_TO.replace('{org}', org)}", re.I)
    if symbol in BROKER_NAMES and _MACRO.search(h) and re.search(r"guidance|outlook|forecast", h, re.I):
        return False
    if symbol in OTHER_COMPANY:
        h = re.sub(OTHER_COMPANY[symbol], " ", h, flags=re.I)
    return bool(_SEVERE_CACHE[symbol].search(h))


TOPICS = [  # (topic, points, pattern), checked in order; the first match wins
    ("outlook", -2, r"(cuts?|lowers?|lowered|slashes|trims|reduces|withdraws) (its |full-year |annual |fy ?\d* |q\d |quarterly |profit |sales |revenue |earnings )*(guidance|outlook|forecast)|profit warning|"
                    r"warns? (of|on|about) .*(margin|profit|sales|revenue|demand|earnings|loss)"),
    ("results", -1, r"\bmiss(es|ed)?\b.*(estimate|expectation|forecast|revenue|earnings|eps|sales)|(earnings|revenue|sales|profit|eps|guidance) miss|falls short"),
    ("legal", -1, r"\b(probe|investigation|subpoena\w*|antitrust|fined|penalt(y|ies)|raided)\b"),
    ("safety", -1, r"\b(recalls?|data breach|hacked|ransomware)\b"),
    ("jobs", -1, r"\b(layoffs?|lays off|job cuts)\b"),
    ("leadership", -1, r"\b(ceo|cfo|chief executive|chief financial officer|chair(man|woman)?)\b.*\b(resigns|ousted|steps down|stepping down|fired(?! up))\b|\bfires (its )?(ceo|cfo)\b"),
    ("price", -1, r"\b(shares|stock)\b.*\b(plunges?|tumbles?|slumps?|sinks?|crash\w*|plummet\w*|nosedives?|tumbling|worst day)\b"),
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
    if is_severe(symbol, h):
        return "severe", -2
    if symbol in BROKER_NAMES and _COMMENTARY.search(h) and (_MACRO.search(h) or not _OWN_RESULTS.search(h)):
        return "", 0
    if _TARGET.search(h) and not TOPICS[0][2].search(h):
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
            return ("", 0) if topic in ("legal", "safety") and _RULED_OUT.search(h) else (topic, points)
    return "", 0


def combine(scored: list[tuple[str, int, str]]) -> int:
    """Total for one stock from (topic, points, headline): each topic once, severe news up to twice."""
    severe = {h.lower() for t, _, h in scored if t == "severe"}
    worst, best = {}, {}
    for topic, points, _ in scored:
        if topic and topic != "severe":
            worst[topic], best[topic] = min(worst.get(topic, 0), points), max(best.get(topic, 0), points)
    total = -2 * min(2, len(severe)) + sum(worst.values()) + (0 if severe else sum(best.values()))
    # Small troubles alone (a recall, layoffs, a downgrade, a lawsuit) never add up to an emergency.
    return total if severe or min(worst.values(), default=0) <= -2 else max(total, -3)


class NewsScorer:
    def __init__(self, lookback_days: int, since: datetime | None = None):
        from alpaca.data.historical.news import NewsClient

        key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
        self.client = NewsClient(key, secret) if key and secret and not key.startswith("your_") else None
        # `since` reaches back to the last session's close, so news before a long weekend still counts (2026-12-27).
        self.start = min(filter(None, [datetime.now(timezone.utc) - timedelta(days=lookback_days), since]))
        self.failed: set[str] = set()  # stocks whose news couldn't be read: the emergency sell is blind for them
        self.cache: dict[str, tuple[int, list[str]]] = {}

    def score(self, symbol: str) -> tuple[int | None, list[str]]:
        """Sum of headline scores over the lookback window, plus the scored headlines."""
        if "/" in symbol:  # crypto: Alpaca's feed has none, so use Yahoo Finance headlines
            return self._crypto_score(symbol)
        if self.client is None:
            return None, []
        if symbol not in self.cache:
            from alpaca.data.requests import NewsRequest
            if symbol in self.failed:
                return None, []
            for attempt in (1, 2, 3):
                try:
                    items = self.client.get_news(NewsRequest(symbols=symbol, start=self.start, limit=100)).data["news"]
                    break
                except Exception as e:
                    if attempt == 3 or len(self.failed) >= 3:  # the feed is down: don't wait for every stock
                        print(f"  {symbol}: news could not be read ({type(e).__name__})")
                        self.failed.add(symbol)
                        return None, []
                    time.sleep(attempt)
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
            cutoff = self.start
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
