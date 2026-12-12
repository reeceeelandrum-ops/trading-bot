"""How often to rebalance momentum: every 2 weeks, 1, 2, 3, 6 or 12 months.

Queue idea "Rebalance frequency" (weekly routine 2026-12-12), plus the Dec-11 idea "twice a year
(June + December) vs once a year" (Lesyk, Monach & Chan, FTSE Russell, 2026-12-09).

Same engine as backtest_sectorcap.py (whose "Top 15 yearly" row is the live setup since 2026-12-01):
rank the live universe by 126-day return to the last completed close, buy the top N at the next
open, equal weight, re-weight a holding only when it is >25% off target, 0.05% slippage.
Month schedules are anchored so December is always a rebalance month, like live (anchor 2026-12).
Because a 6- or 12-month schedule depends on WHICH months it trades (rebalance timing luck), the
script also runs every possible anchor and reports the spread, so 6 vs 12 isn't judged on one draw.

Note: backtest_longterm.py (the test behind the 2026-11-20 choice of yearly) started its yearly
cycle in the first month after the lookback, i.e. July, not December.

    .venv/bin/python backtest_rebalfreq.py
"""
import numpy as np
import pandas as pd

import backtest as bt
from bot import load_config


def run(opens, closes, slots, every_months=None, every_days=None, anchor_month=12, lookback=126, log=None):
    """every_months: rebalance on the first trading day of months where (month - anchor) % N == 0.
    every_days: rebalance every N trading days instead. Always buys on the first day.
    log: optional list that receives each rebalance day."""
    mom = (closes / closes.shift(lookback) - 1).shift(1)  # return to the last completed close
    cash, held, trades, rebals = bt.CASH, {}, 0, 0
    curve, last_m = [], None
    days = closes.index[lookback + 1:]
    for i, day in enumerate(days):
        if every_days:
            due = i % every_days == 0
        else:
            due = day.month != last_m and ((day.month - anchor_month) % every_months == 0 or not held)
            last_m = day.month
        if due:
            rebals += 1
            if log is not None:
                log.append(day)
            o = opens.loc[day]
            chosen = [s for s in mom.loc[day].dropna().sort_values(ascending=False).index
                      if not np.isnan(o[s])][:slots]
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
    return pd.Series(curve, index=days), trades


def measure(eq, c):
    eq = eq[eq.index >= c.index[260]]  # same evaluation window as backtest_sectorcap.py
    return eq / eq.iloc[0] * bt.CASH


def main():
    uni = load_config()["universe"]
    setups = [("Top 15, every 12 months (live)", 15, dict(every_months=12)),
              ("Top 15, every 6 months (Jun+Dec)", 15, dict(every_months=6)),
              ("Top 15, every 3 months", 15, dict(every_months=3)),
              ("Top 15, every 2 months", 15, dict(every_months=2)),
              ("Top 15, monthly", 15, dict(every_months=1)),
              ("Top 15, every 2 weeks", 15, dict(every_days=10)),
              ("Top 10, every 2 months", 10, dict(every_months=2)),
              ("Top 10, monthly (live to Nov 30)", 10, dict(every_months=1)),
              ("Top 10, every 2 weeks", 10, dict(every_days=10)),
              ("Top 15, every 12 months, July anchor", 15, dict(every_months=12, anchor_month=7))]
    rows, spread = [], []
    for start in ["2016-01-01", "2019-01-01"]:
        bt.START = start
        o, c = bt.download(uni + ["SPY"])
        o, c = o[uni + ["SPY"]], c[uni + ["SPY"]]
        for name, slots, kw in setups:
            eq, tr = run(o[uni], c[uni], slots, **kw)
            s = bt.stats(name, measure(eq, c), tr, None)
            s["From"] = start[:4]
            rows.append(s)
        spy = c["SPY"].reindex(eq.index)
        s = bt.stats("Buy and hold SPY", measure(spy, c), 1, None); s["From"] = start[:4]
        rows.append(s)
        # timing luck: every anchor for the 6- and 12-month schedules
        for n in (6, 12):
            res = []
            for a in range(1, n + 1):
                eq, tr = run(o[uni], c[uni], 15, every_months=n, anchor_month=a)
                e = measure(eq, c)
                yrs = (e.index[-1] - e.index[0]).days / 365.25
                cagr = (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1
                r = e.pct_change().dropna()
                res.append((a, cagr * 100, r.mean() / r.std() * np.sqrt(252), (e / e.cummax() - 1).min() * 100, tr))
            df = pd.DataFrame(res, columns=["anchor", "cagr", "sharpe", "dd", "trades"])
            spread.append({"From": start[:4], "Schedule": f"top 15 every {n} mo, {len(df)} anchors",
                           "CAGR min": f"{df.cagr.min():+.1f}%", "median": f"{df.cagr.median():+.1f}%",
                           "max": f"{df.cagr.max():+.1f}%", "best anchor": int(df.anchor[df.cagr.idxmax()]),
                           "Return/risk median": f"{df.sharpe.median():.2f}",
                           "Worst drop median": f"{df.dd.median():.0f}%", "Trades median": int(df.trades.median())})
            print(start[:4], n, df.round(2).to_string(index=False))
    print(pd.DataFrame(rows)[["From", "Strategy", "Per year", "Worst drop", "Return/risk", "Trades"]].to_string(index=False))
    print()
    print(pd.DataFrame(spread).to_string(index=False))


if __name__ == "__main__":
    main()
