"""Early-news watcher: new SEC 8-K filings from large US companies, straight from the source.

Companies must report major events (earnings, deals, executive changes) in an 8-K, public and free the
moment the SEC accepts it. In a 2026-12-27 check, earnings 8-Ks came a median of ~30 minutes before the
first matching headline in the bot's news feed (42 of 111 filings could be matched). See
research/early_news_2026-12/: by the next open, or within a minute during the session, the price had
already moved, so this LOGS AND ALERTS ONLY. It never trades and bot.py does not read it.

    .venv/bin/python early_news.py              # check once: log new filings, alert for held stocks
    .venv/bin/python early_news.py --hours 72   # just list the last 72 hours
    python early_news.py --cloud                # on GitHub after each bot run: opens an issue (= email) for a serious filing
"""
import argparse
import csv
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
STATE = Path.home() / ".trading-bot"
# SEC company numbers; each was checked against the ticker in the SEC's own record on 2026-12-27.
CIK = dict(
    AAPL=320193, AMGN=318154, AMZN=1018724, AXP=4962, BA=12927, CAT=18230, CRM=1108524, CSCO=858877, CVX=93410,
    DIS=1744489, GS=886982, HD=354950, HON=773840, IBM=51143, JNJ=200406, JPM=19617, KO=21344, MCD=63908, MMM=66740,
    MRK=310158, MSFT=789019, NKE=320187, NVDA=1045810, PG=80424, SHW=89800, TRV=86312, UNH=731766, V=1403161,
    VZ=732712, WMT=104169, GOOGL=1652044, META=1326801, TSLA=1318605, AVGO=1730168, LLY=59478, MA=1141391,
    COST=909832, NFLX=1065280, ORCL=1341439, AMD=2488, BAC=70858, ABBV=1551152, PEP=77476, ADBE=796343, INTC=50863,
    QCOM=804328, PFE=78003, T=732717, WFC=72971, MU=723125)
# 8-K item numbers, most important first. Anything else (votes, exhibits) is routine and skipped.
KINDS = [("1.03", "BANKRUPTCY"), ("4.02", "PAST ACCOUNTS UNRELIABLE"), ("1.05", "CYBERSECURITY INCIDENT"),
         ("2.02", "earnings"), ("2.01", "deal completed"), ("1.01", "major agreement"), ("2.05", "restructuring"),
         ("2.06", "write-down"), ("5.02", "executive or board change"), ("7.01", "company update"), ("8.01", "company update")]


def kind(items: str) -> str | None:
    have = set((items or "").split(","))
    return next((name for code, name in KINDS if code in have), None)


def parse(symbol: str, submissions: dict, since: datetime) -> list[dict]:
    """Non-routine 8-Ks accepted after `since`, from one company's SEC submissions record."""
    r, out = submissions["filings"]["recent"], []
    for form, when, items, acc, doc in zip(r["form"], r["acceptanceDateTime"], r["items"], r["accessionNumber"], r["primaryDocument"]):
        t = datetime.fromisoformat(when.replace("Z", "+00:00"))
        if t <= since:
            break  # newest first
        if form == "8-K" and kind(items):
            out.append(dict(id=acc, symbol=symbol, accepted_utc=t.strftime("%Y-%m-%dT%H:%M:%SZ"), kind=kind(items),
                            url=f"https://www.sec.gov/Archives/edgar/data/{int(submissions['cik'])}/{acc.replace('-', '')}/{doc}"))
    return out


def fetch(since: datetime, only: set[str] | None = None) -> tuple[list[dict], list[str]]:
    import requests
    s, found, failed = requests.Session(), [], []
    s.headers["User-Agent"] = "trading-research-script/1.0"
    for sym, cik in CIK.items():
        if only is not None and sym not in only:
            continue
        try:
            r = s.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", timeout=20)
            r.raise_for_status()
            found += parse(sym, r.json(), since)
        except Exception as e:
            failed.append(f"{sym} ({type(e).__name__})")
            if len(failed) >= 5 and not found:
                break  # SEC or network down: stop asking
        time.sleep(0.15)  # the SEC allows at most 10 requests a second
    return sorted(found, key=lambda f: f["accepted_utc"]), failed


SERIOUS = {"BANKRUPTCY", "PAST ACCOUNTS UNRELIABLE", "CYBERSECURITY INCIDENT"}


def reported_titles() -> set[str]:
    r = subprocess.run(["gh", "issue", "list", "--state", "all", "--limit", "200", "--json", "title"], capture_output=True, text=True, timeout=60, check=True)
    return {i["title"] for i in json.loads(r.stdout)}


def open_issue(title: str, body: str):
    subprocess.run(["gh", "issue", "create", "--title", title, "--body", body], capture_output=True, text=True, timeout=60, check=True)


def cloud(now: datetime, dry_run: bool = False) -> int:
    """For GitHub: open one issue, which GitHub emails to the owner, per serious filing by a held company.

    Looks back 4 days every time, because runs can start late or be hours apart, and skips filings that already
    have an issue. Returns 1 only when the check itself failed."""
    held = held_symbols() & set(CIK)
    found, failed = fetch(now - timedelta(days=4), held)
    read = len(held) - len(failed)
    print(f"SEC filings: read {read} of {len(held)} held companies" + (f"; could not read {', '.join(failed)}" if failed else ""))
    for f in found:
        print(f"  {f['symbol']} {f['kind']} {f['accepted_utc']} {f['url']}")
    serious = [f for f in found if f["kind"] in SERIOUS]
    if serious and not dry_run:
        known = reported_titles()
        for f in serious:
            title = f"SEC filing: {f['symbol']} {f['kind']} ({f['id']})"
            if title not in known:
                open_issue(title, f"@{os.environ.get('GITHUB_REPOSITORY_OWNER', '')} {f['symbol']} told the SEC: {f['kind']}.\n\n{f['url']}\n\nThe bot does not trade on this. Please read it.")
    return 1 if failed and (len(failed) >= 5 or read <= 0) else 0


def held_symbols() -> set[str]:
    """Stocks in the account; every watched stock if the broker can't be read, so no alert is lost."""
    try:
        from dotenv import load_dotenv
        from bot import get_trading_client
        load_dotenv(Path(__file__).with_name(".env"))
        return {p.symbol for p in get_trading_client().get_all_positions()}
    except (Exception, SystemExit) as e:
        print(f"could not read holdings ({type(e).__name__}): alerting for every watched stock")
        return set(CIK)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, help="only list filings from the last N hours")
    ap.add_argument("--cloud", action="store_true", help="for GitHub: open an issue if a held company files something serious")
    ap.add_argument("--dry-run", action="store_true", help="with --cloud: open no issues")
    args = ap.parse_args()
    now = datetime.now(timezone.utc)
    if args.cloud:
        raise SystemExit(cloud(now, args.dry_run))
    found, failed = fetch(now - timedelta(hours=args.hours or 24))
    if failed:
        print("could not read:", ", ".join(failed[:8]))
    seen_file, log = STATE / "early_news_seen.json", STATE / "early_news.csv"
    new = found
    if not args.hours:
        STATE.mkdir(exist_ok=True)
        first_run = not seen_file.exists()
        seen = [] if first_run else json.loads(seen_file.read_text())
        new = [f for f in found if f["id"] not in seen]
        if len(failed) < 5:  # also written when nothing is new: its date shows the watcher is alive
            seen_file.write_text(json.dumps((seen + [f["id"] for f in new])[-500:]))
    for f in new:
        t = datetime.fromisoformat(f["accepted_utc"].replace("Z", "+00:00"))
        print(f"{t.astimezone(NY):%a %b %d %H:%M} ET  {f['symbol']:5} {f['kind']:26} {f['url']}")
    if args.hours or not new:
        return
    if not log.exists():
        log.write_text("seen_utc,minutes_after_filing,symbol,kind,accepted_utc,url\n")
    with open(log, "a", newline="") as h:
        for f in new:
            t = datetime.fromisoformat(f["accepted_utc"].replace("Z", "+00:00"))
            csv.writer(h).writerow([now.strftime("%Y-%m-%dT%H:%M:%SZ"), round((now - t).total_seconds() / 60, 1),
                                    f["symbol"], f["kind"], f["accepted_utc"], f["url"]])
    mine = [] if first_run else [f for f in new if f["symbol"] in held_symbols()]
    if mine:
        mine.sort(key=lambda f: f["kind"] not in SERIOUS)  # serious first
        text = "; ".join(f"{f['symbol']}: {f['kind']}" for f in mine[:4])
        subprocess.run(["osascript", "-e", "on run a\ndisplay notification (item 1 of a) with title (item 2 of a)\nend run",
                        text, "SERIOUS SEC filing" if mine[0]["kind"] in SERIOUS else "New SEC filing"])


if __name__ == "__main__":
    main()
