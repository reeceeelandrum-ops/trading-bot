"""Morning news shortlist for the pre-market routine: what companies told the SEC, and headlines that matter, ranked.

Read-only and never used by bot.py. It covers the ~51 large companies in early_news.CIK, since the last market close.

    .venv/bin/python news_brief.py              # since the last close (weekends included)
    .venv/bin/python news_brief.py --hours 24
"""
import argparse
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

from early_news import CIK, NY, SERIOUS, fetch, held_symbols
from signals import classify, combine, is_about


def last_close(now: datetime) -> datetime:
    """The latest market close, from Alpaca's calendar (knows holidays and early closes)."""
    from alpaca.trading.requests import GetCalendarRequest

    from bot import get_trading_client
    days = get_trading_client().get_calendar(GetCalendarRequest(start=(now - timedelta(days=10)).date(), end=now.astimezone(NY).date()))
    closes = [d.close if d.close.tzinfo else d.close.replace(tzinfo=NY) for d in days]
    return max(c for c in closes if c <= now)


def key(headline: str) -> frozenset:
    return frozenset(re.findall(r"[a-z0-9]{4,}", headline.lower()))


def dedupe(items: list[tuple]) -> list[tuple]:
    """(time, headline, ...) oldest first; drop a headline sharing most of its words with an earlier one, and count it."""
    kept = []
    for it in sorted(items, key=lambda i: i[0]):
        k = key(it[1])
        same = next((x for x in kept if len(k & x[1]) >= 0.6 * max(1, min(len(k), len(x[1])))), None)
        if same:
            same[2] += 1
        else:
            kept.append([it, k, 1])
    return [(it, n) for it, _, n in kept]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float)
    args = ap.parse_args()
    load_dotenv(Path(__file__).with_name(".env"))
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=args.hours) if args.hours else last_close(now)
    held = held_symbols() & set(CIK)
    print(f"Since {since.astimezone(NY):%a %b %d %H:%M} ET. * = held in the account\n\nSEC FILINGS (8-K, straight from the source)")
    filings, failed = fetch(since)
    for f in sorted(filings, key=lambda f: (f["kind"] not in SERIOUS, f["symbol"] not in held, f["accepted_utc"])):
        print(f"  {'*' if f['symbol'] in held else ' '}{f['symbol']:5} {f['kind']:26} {f['accepted_utc']}  {f['url']}")
    print("  none" if not filings else "", f"\n  could not read: {', '.join(failed)}" if failed else "")

    from alpaca.data.historical.news import NewsClient
    from alpaca.data.requests import NewsRequest
    client = NewsClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
    by, missed = defaultdict(list), []

    def headlines(sym):
        try:
            return sym, client.get_news(NewsRequest(symbols=sym, start=since, end=now, limit=200)).data["news"]
        except Exception as e:
            return sym, type(e).__name__

    with ThreadPoolExecutor(4) as pool:  # Alpaca allows 200 requests a minute; this makes ~51
        for sym, news in pool.map(headlines, CIK):
            if isinstance(news, str):
                missed.append(f"{sym} ({news})")
                continue
            for n in news:
                if len(n.symbols) <= 3 and is_about(sym, n.headline):
                    by[sym].append((n.created_at, n.headline, *classify(sym, n.headline)))
    scored = []
    for sym, items in by.items():
        for (t, h, topic, pts), copies in dedupe([i for i in items if i[3]]):
            scored.append((abs(pts), sym in held, t, sym, topic, pts, h, copies))
    print("HEADLINES THAT MATTER (biggest first; [topic, points] as the bot scores them)")
    for _, h_, t, sym, topic, pts, h, copies in sorted(scored, key=lambda x: (-x[0], not x[1], x[2])):
        print(f"  {'*' if h_ else ' '}{sym:5} {pts:+d} {topic:11} {t.astimezone(NY):%a %H:%M}  {h}{f'  (x{copies})' if copies > 1 else ''}")
    print("  none" if not scored else "")
    totals = {s: combine([(topic, pts, h) for _, h, topic, pts in i]) for s, i in by.items()}
    low = {s: v for s, v in totals.items() if v <= -2}
    print("Totals at -2 or lower (the bot sells a holding at -4 over 3 days):", low or "none")
    print(f"Read {sum(map(len, by.values()))} headlines about {len(by)} companies.", f"Could not read: {', '.join(missed)}" if missed else "")


if __name__ == "__main__":
    main()
