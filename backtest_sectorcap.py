"""Sector cap: at most K stocks per sector among the momentum picks, vs the live rules and SPY.

Hypothesis: capping how many picks one sector can take avoids one-sector bets (e.g. five tech names
at once) and cuts the worst drop without giving up much return. Evidence is mixed: industry
momentum explains part of stock momentum (Moskowitz & Grinblatt 1999), so a cap may throw away
some of the signal; Ehsani, Harvey & Li ("Is Sector Neutrality in Factor Investing a Mistake?",
FAJ 2023) find sector-neutralising helps long-short factors more than long-only ones.

How the cap works: walk down the momentum ranking and skip a stock once its sector already has K
picks, until the slots are full. Sectors are today's GICS sectors (fixed; small look-ahead).

Setups tested:
  - Live from 2026-12-01: top 15, ranked once a year in December, held in between.
    Caps 2 / 3 / 4 per sector.
  - Pre-December live rules: top 10, monthly. Caps 2 / 3.
Next-open fills, 0.05% slippage, signals from completed bars (126-day return to last month-end),
2016+ and 2019+, vs buy-and-hold SPY. Re-uses backtest.py's download and stats.

    .venv/bin/python backtest_sectorcap.py
"""
import numpy as np
import pandas as pd

import backtest as bt
from bot import load_config

SECTOR = {
    "AAPL": "Tech", "CRM": "Tech", "CSCO": "Tech", "IBM": "Tech", "MSFT": "Tech", "NVDA": "Tech",
    "AXP": "Financials", "GS": "Financials", "JPM": "Financials", "TRV": "Financials", "V": "Financials",
    "AMGN": "Health", "JNJ": "Health", "MRK": "Health", "UNH": "Health",
    "BA": "Industrials", "CAT": "Industrials", "HON": "Industrials", "MMM": "Industrials",
    "AMZN": "Discretionary", "HD": "Discretionary", "MCD": "Discretionary", "NKE": "Discretionary",
    "KO": "Staples", "PG": "Staples", "WMT": "Staples",
    "DIS": "Communication", "VZ": "Communication",
    "CVX": "Energy", "SHW": "Materials",
}


def pick(ranked, slots, cap):
    out, count = [], {}
    for s in ranked:
        sec = SECTOR[s]
        if cap is not None and count.get(sec, 0) >= cap:
            continue
        out.append(s); count[sec] = count.get(sec, 0) + 1
        if len(out) == slots:
            break
    return out


def run(opens, closes, slots, yearly, cap, lookback=126, anchor_month=12):
    mom = (closes / closes.shift(lookback) - 1).shift(1)  # return to the last completed close
    cash, held, trades = bt.CASH, {}, 0
    curve, last_m, rebals, binds = [], None, 0, 0
    days = closes.index[lookback + 1:]
    for day in days:
        if day.month != last_m:
            last_m = day.month
            if not yearly or day.month == anchor_month or not held:
                o = opens.loc[day]
                ranked = [s for s in mom.loc[day].dropna().sort_values(ascending=False).index if not np.isnan(o[s])]
                chosen = pick(ranked, slots, cap)
                rebals += 1; binds += set(chosen) != set(ranked[:slots])
                for s in list(held):
                    if s not in chosen:
                        cash += held.pop(s) * o[s] * (1 - bt.SLIP); trades += 1
                value = cash + sum(q * o[k] for k, q in held.items())
                target = value / len(chosen)
                for s in chosen:
                    diff = target - held.get(s, 0) * o[s]
                    if abs(diff) > target * 0.25 or s not in held:
                        held[s] = held.get(s, 0) + diff / o[s]
                        cash -= diff + abs(diff) * bt.SLIP; trades += 1
        curve.append(cash + sum(q * closes.loc[day, k] for k, q in held.items()))
    return pd.Series(curve, index=days), trades, binds / max(rebals, 1)


def main():
    uni = load_config()["universe"]
    assert all(s in SECTOR for s in uni)
    setups = [("Top 15 yearly (live from Dec 1)", 15, True, None),
              ("Top 15 yearly, cap 2/sector", 15, True, 2),
              ("Top 15 yearly, cap 3/sector", 15, True, 3),
              ("Top 15 yearly, cap 4/sector", 15, True, 4),
              ("Top 10 monthly (live to Nov 30)", 10, False, None),
              ("Top 10 monthly, cap 2/sector", 10, False, 2),
              ("Top 10 monthly, cap 3/sector", 10, False, 3)]
    rows = []
    for start in ["2016-01-01", "2019-01-01"]:
        bt.START = start
        o, c = bt.download(uni + ["SPY"])
        missing = [s for s in uni + ["SPY"] if s not in c or c[s].isna().all()]
        if missing:  # yfinance sometimes drops a symbol; never report a smaller universe silently
            raise SystemExit(f"download failed for {missing}; re-run")
        for name, slots, yearly, cap in setups:
            eq, tr, bind = run(o[uni], c[uni], slots, yearly, cap)
            eq = eq[eq.index >= c.index[260]]
            s = bt.stats(name, eq / eq.iloc[0] * bt.CASH, tr, None)
            s["From"], s["Cap binds"] = start[:4], "—" if cap is None else f"{bind*100:.0f}%"
            rows.append(s)
        spy = c["SPY"].reindex(eq.index)
        s = bt.stats("Buy and hold SPY", spy / spy.iloc[0] * bt.CASH, 1, None)
        s["From"], s["Cap binds"] = start[:4], "—"
        rows.append(s)
    print(pd.DataFrame(rows)[["From", "Strategy", "Per year", "Worst drop", "Return/risk", "Trades", "Cap binds"]].to_string(index=False))


if __name__ == "__main__":
    main()
