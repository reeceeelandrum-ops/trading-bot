"""League table: the live bot vs strategies that other trading bots and robo-advisors commonly run.

Same harness as backtest_longterm.py (next-open fills, 0.05% slippage, signals from completed bars),
over 2016+ and 2019+:
  - Live rule: momentum top 15 of the 29-stock universe, rebalanced once a year in December (like live).
  - Buy and hold SPY / QQQ (what most "AI stock bots" end up matching or trailing).
  - Equal-weight all 29 universe stocks, rebalanced yearly (the bot's own universe, no picking).
  - 60/40 SPY/AGG rebalanced yearly (the classic robo-advisor portfolio).
  - Dual momentum "GEM" (Antonacci 2014): each month hold SPY or EFA, whichever has the higher
    12-month return, if SPY beats T-bills (BIL) over 12 months; otherwise hold bonds (AGG).
Three of these (QQQ, 60/40, GEM) are new trials; record them in the experiment log.

    .venv/bin/python backtest_bots.py
"""
import pandas as pd

import backtest as bt
from backtest_rebalfreq import run as run_momentum  # December-anchored like live (2026-12-12 lesson)
from bot import load_config


def run_weights(opens, closes, weights_for, every_months=1):
    """Hold ETF weights chosen at each rebalance month start (signal uses the day before)."""
    cash, held, trades, curve, months_seen, last_m = bt.CASH, {}, 0, [], 0, None
    days = closes.index[253:]  # leave a year for 12-month signals
    for day in days:
        if day.month != last_m:
            last_m = day.month
            if months_seen % every_months == 0:
                o = opens.loc[day]
                hist = closes.loc[:day].iloc[:-1]  # completed bars only
                w = weights_for(hist)
                value = cash + sum(q * o[k] for k, q in held.items())
                for s in set(held) | set(w):
                    target = value * w.get(s, 0.0)
                    diff = target - held.get(s, 0.0) * o[s]
                    if (s in held and w.get(s, 0.0) == 0) or abs(diff) > 0.02 * value:  # exit, or drift > 2%
                        held[s] = held.get(s, 0.0) + diff / o[s]
                        cash -= diff + abs(diff) * bt.SLIP
                        trades += 1
                        if abs(held[s]) < 1e-9:
                            held.pop(s)
            months_seen += 1
        curve.append(cash + sum(q * closes.loc[day, k] for k, q in held.items()))
    return pd.Series(curve, index=days), trades


def gem(hist):
    r = hist.iloc[-1] / hist.iloc[-253] - 1
    if r["SPY"] <= r["BIL"]:
        return {"AGG": 1.0}
    return {"SPY": 1.0} if r["SPY"] >= r["EFA"] else {"EFA": 1.0}


def main():
    uni = load_config()["universe"]
    etfs = ["SPY", "QQQ", "AGG", "EFA", "BIL"]
    rows = []
    for start in ["2015-01-01", "2018-01-01"]:  # a year of warm-up, so results start 2016 / 2019
        bt.START = start
        o, c = bt.download(uni + etfs)
        curves = {}
        curves["Live bot: momentum top 15, yearly (Dec)"] = run_momentum(o[uni], c[uni], 15, every_months=12)
        eq, tr = run_momentum(o[uni], c[uni], len(uni), every_months=12)
        curves[f"Equal-weight all {len(uni)} universe stocks, yearly (Dec)"] = (eq, tr)
        curves["60/40 SPY/AGG, yearly (robo-advisor)"] = run_weights(o[etfs], c[etfs], lambda h: {"SPY": .6, "AGG": .4}, 12)
        curves["Dual momentum GEM, monthly"] = run_weights(o[etfs], c[etfs], gem, 1)
        # common start: the first trading day of the next year, once every strategy is invested
        first = c.index[c.index >= max([pd.Timestamp(str(int(start[:4]) + 1))] + [e.index[0] for e, _ in curves.values()])][0]
        for name, (eq, tr) in curves.items():
            eq = eq[eq.index >= first]
            s = bt.stats(name, eq / eq.iloc[0] * bt.CASH, tr, None); s["From"] = first.year; rows.append(s)
        for etf in ["SPY", "QQQ"]:
            p = c[etf][c.index >= first]
            s = bt.stats(f"Buy and hold {etf}", p / p.iloc[0] * bt.CASH, 1, None); s["From"] = first.year; rows.append(s)
    print(pd.DataFrame(rows)[["From", "Strategy", "Per year", "Worst drop", "Return/risk", "Trades"]].to_string(index=False))


if __name__ == "__main__":
    main()
