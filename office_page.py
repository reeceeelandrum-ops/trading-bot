"""Build the private "executive office" page from the daily dashboard data. Run after dashboard_data.py and obsidian_sync.py.

Writes dashboard_data/office.html (gitignored: it shows balances). No account number goes into the page.

    .venv/bin/python office_page.py
"""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from dashboard_data import OUT
from scoreboard import LEADERS

NAMES = dict(AAPL="Apple", AMGN="Amgen", AMZN="Amazon", AXP="American Express", BA="Boeing", CAT="Caterpillar", CRM="Salesforce", CSCO="Cisco",
             CVX="Chevron", DIS="Disney", GS="Goldman Sachs", HD="Home Depot", HON="Honeywell", IBM="IBM", JNJ="Johnson & Johnson", JPM="JPMorgan",
             KO="Coca-Cola", MCD="McDonald's", MMM="3M", MRK="Merck", MSFT="Microsoft", MU="Micron", NKE="Nike", NVDA="Nvidia", PG="Procter & Gamble",
             SHW="Sherwin-Williams", SPY="S&P 500 fund", TRV="Travelers", UNH="UnitedHealth", V="Visa", VZ="Verizon", WMT="Walmart")


def rows(name):
    return json.loads((OUT / f"{name}.json").read_text())["rows"]


def track_records() -> list[dict]:
    """Yearly return and worst fall over 5 years for each followable investor and SPY; None when the fund is younger."""
    import pandas as pd
    import yfinance as yf
    names = {"SPY": "S&P 500 fund", **LEADERS}
    p = yf.download(list(names), period="6y", auto_adjust=True, progress=False, threads=False)["Close"].ffill()
    start = p.index[-1] - pd.DateOffset(years=5)
    out = []
    for s, n in names.items():
        c = p[s].dropna()
        old = len(c) and c.index[0] <= start
        c = c[c.index >= start]
        out.append(dict(name=n, spy=s == "SPY", rate=round(float((c.iloc[-1] / c.iloc[0]) ** .2 - 1) * 100, 1) if old else None,
                        drop=round(float((c / c.cummax() - 1).min()) * 100) if old else None))
    return sorted(out, key=lambda r: (r["rate"] is None, -(r["rate"] or 0)))


def data() -> dict:
    a, board = rows("account")[0], json.loads((OUT / "scoreboard.json").read_text())
    pos = sorted(rows("positions"), key=lambda r: -r["market_value"])
    snap = datetime.fromisoformat(a["snapshot_at"]).astimezone(ZoneInfo("America/Los_Angeles"))
    last = next((d for d in reversed(rows("daily")) if d["day_pl"]), None)  # weekends and holidays show no change
    runs = rows("bot_runs")
    return {"asof": f"{snap:%A, %B %-d, %Y at %-I:%M %p} Pacific", "account": {k: a[k] for k in ("equity", "cash", "invested", "total_pl", "total_pl_pct")},
            "pos": [dict(s=p["symbol"], n=NAMES.get(p["symbol"], p["symbol"]), v=p["market_value"], pl=p["unrealized_pl"], pc=p["unrealized_pl_pct"], bot=p["managed_by_bot"]) for p in pos],
            "last": last and {"date": last["date"], "pl": last["day_pl"]}, "board": board, "leaders": track_records(), "runs": [len(runs), sum(r["result"] == "success" for r in runs)]}


def main():
    blob = json.dumps(data()).replace("<", "\\u003c")
    page = (OUT.parent / "office_template.html").read_text()
    assert page.count("/*DATA*/null") == 1
    (OUT / "office.html").write_text(page.replace("/*DATA*/null", blob))
    print("Wrote dashboard_data/office.html")


if __name__ == "__main__":
    main()
