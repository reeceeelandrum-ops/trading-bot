"""Real-money scoreboard: has the bot earned a try with real money?

Every bot trade is copied, same dollars at the same minute, into three simple alternatives: SPY, an equal
split of the bot's own stock list, and SPMO (an S&P 500 momentum fund). Dividends count for all four; the
paper account doesn't pay them. The user's own trades are left out. The pass marks were fixed on 2026-12-28,
before the results: changing them later would defeat the purpose. Runs with the daily Obsidian refresh.

    .venv/bin/python scoreboard.py          # print it
"""
import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

NY = ZoneInfo("America/New_York")
START = date(2026, 11, 19)        # the bot's first trade: its weak first weeks count too
JUDGE_ON = date(2027, 12, 1)      # after one full yearly cycle
MAX_EXTRA_DROP = 5.0              # worst drop may be at most this many points deeper than SPY's
# Tracked but never traded: top 15 of the whole S&P 500 by the bot's own ranking on Nov 30, 2026. It failed the pass
# rules of research/upgrades_2026-12, so it is watched on new data only. Chosen on Dec 27, before the next session.
SHADOW_FROM = date(2026, 12, 24)
SHADOW = ["MRNA", "CRL", "REGN", "OKTA", "RVTY", "BDX", "ALLE", "MCK", "BAX", "LH", "CAH", "MPC", "MTD", "SWK", "AMGN"]  # TECH ranked 14th but had stopped trading
# "Copy the famous investors", tracked but never traded (test #11 and #12 rejected copying). List fixed on Dec 27, 2026.
LEADERS = {"BRK-B": "Berkshire Hathaway (Buffett's company)", "GVIP": "Hedge funds' favorite stocks (GVIP)", "GURU": "Top hedge fund picks (GURU)",
           "NANC": "Democrats in Congress (NANC)", "GOP": "Republicans in Congress (GOP)", "ARKK": "Cathie Wood (ARKK)"}
NAMES = {"bot": "The bot", "SPY": "S&P 500 fund (SPY)", "equal": "Equal split of its stock list", "SPMO": "Momentum fund (SPMO)"}


def replay(flows: list[tuple], closes: pd.DataFrame, divs: pd.DataFrame, splits: pd.DataFrame) -> pd.DataFrame:
    """Daily profit and capital from (day, symbol, shares) flows with their dollars.

    flows: (day, symbol, shares, dollars), shares and dollars positive for buys, negative for sells.
    closes: unadjusted. divs: cash per share as paid that day. splits: ratio that day (0 or 1 = none)."""
    held, spent, income, rows = {}, 0.0, 0.0, []
    for day in closes.index:
        for s in held:
            r = splits.at[day, s]
            if r and r > 0:
                held[s] *= r
            income += held[s] * divs.at[day, s]  # held since before today, so entitled to it
        for d, s, q, usd in flows:
            if d == day:
                held[s] = held.get(s, 0.0) + q
                spent += usd
        value = sum(q * closes.at[day, s] for s, q in held.items())
        rows.append((value + income - spent, value))
    return pd.DataFrame(rows, index=closes.index, columns=["profit", "value"])


def worst_drop(r: pd.DataFrame, capital: float) -> float:
    """Deepest fall in profit from its high, % of the most money ever put in."""
    return float((r.profit - r.profit.cummax().clip(lower=0)).min() / capital * 100)


def verdict(today: date, profit: dict, drop: dict) -> list[tuple[str, bool | None, str]]:
    """(test, passed, detail). passed is None until it can be judged."""
    due = today >= JUDGE_ON
    return [("A full yearly cycle has finished", due or None, f"on {JUDGE_ON:%B %-d, %Y}"),
            ("Ahead of SPY", profit["bot"] > profit["SPY"], f"{profit['bot'] - profit['SPY']:+,.0f} dollars"),
            ("Ahead of an equal split of its own list", profit["bot"] > profit["equal"], f"{profit['bot'] - profit['equal']:+,.0f} dollars"),
            (f"Worst drop no more than {MAX_EXTRA_DROP:g} points deeper than SPY's", drop["bot"] >= drop["SPY"] - MAX_EXTRA_DROP,
             f"{drop['bot']:.1f}% vs {drop['SPY']:.1f}%")]


def build() -> dict:
    import yfinance as yf
    from alpaca.data.enums import Adjustment
    from alpaca.data.historical.stock import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    from bot import get_trading_client, load_config, recent_orders, retry
    client, uni = get_trading_client(), load_config()["universe"]
    data = StockHistoricalDataClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
    orders = retry(recent_orders, client, datetime(START.year, START.month, START.day, tzinfo=timezone.utc))
    if len(orders) >= 500:
        raise RuntimeError("500+ orders: page through them before trusting this")
    fills = [o for o in orders if (o.client_order_id or "").startswith(("bot-", "news-", "rebound-", "park-"))
             and o.filled_at and float(o.filled_qty or 0) > 0 and "/" not in o.symbol]
    syms = sorted({*uni, *(o.symbol for o in fills), "SPY", "SPMO", *SHADOW, *(k.replace("-", ".") for k in LEADERS)})
    now = datetime.now(timezone.utc)

    def bars(symbols, frame, start, end):
        return retry(data.get_stock_bars, StockBarsRequest(symbol_or_symbols=symbols, timeframe=frame, start=start,
                                                           end=min(end, now - timedelta(minutes=16)), adjustment=Adjustment.RAW)).df
    b = bars(syms, TimeFrame.Day, datetime(START.year, START.month, START.day, tzinfo=timezone.utc), now)
    closes = b.close.unstack(0)
    closes.index = closes.index.tz_convert(NY).date
    leaders = {k.replace("-", "."): v for k, v in LEADERS.items()}  # Alpaca writes BRK.B, Yahoo BRK-B
    core = [s for s in syms if s in {*uni, 'SPY', 'SPMO'} or s in {o.symbol for o in fills}]
    if gone := [s for s in core if s not in closes or closes[s].isna().any()]:
        raise RuntimeError(f"missing closes: {gone}")
    closes = closes.reindex(columns=syms).ffill()  # an untraded stock that stops trading keeps its last price
    y = yf.download([s.replace(".", "-") for s in syms], start=START.isoformat(), actions=True, auto_adjust=False, progress=False, threads=False)
    y.index = [d.date() for d in y.index]
    y = y.rename(columns=lambda c: c.replace("-", ".") if c in LEADERS else c, level=1)
    if gone := [s for s in core if s not in y["Close"] or y["Close"][s].isna().all()]:
        raise RuntimeError(f"no dividend data: {gone}")
    splits = y["Stock Splits"].reindex(index=closes.index, columns=syms).fillna(0.0)
    later = splits.where(splits > 0, 1.0)[::-1].cumprod()[::-1].shift(-1).fillna(1.0)  # Yahoo restates dividends for later splits
    divs = y["Dividends"].reindex(index=closes.index, columns=syms).fillna(0.0) * later

    bench = sorted({*uni, "SPY", "SPMO"})
    flows = {k: [] for k in NAMES}
    minutes = {}
    for o in fills:
        t = o.filled_at.replace(second=0, microsecond=0)
        if t not in minutes:
            m = bars(bench, TimeFrame.Minute, t - timedelta(minutes=30), t + timedelta(seconds=59))
            minutes[t] = m.close.groupby(level=0).last()
            if gone := set(bench) - set(minutes[t].index):
                raise RuntimeError(f"no price at {t} for {sorted(gone)}")
        px, day = minutes[t], o.filled_at.astimezone(NY).date()
        sign = 1 if o.side.value == "buy" else -1
        q = sign * float(o.filled_qty)
        usd = q * float(o.filled_avg_price)
        flows["bot"].append((day, o.symbol, q, usd))
        for k in ("SPY", "SPMO"):
            flows[k].append((day, k, usd / px[k], usd))
        flows["equal"] += [(day, s, usd / len(uni) / px[s], usd / len(uni)) for s in uni]
    res = {k: replay(f, closes, divs, splits) for k, f in flows.items()}
    net = pd.Series([f[3] for f in flows["bot"]], index=[f[0] for f in flows["bot"]]).groupby(level=0).sum().cumsum()
    capital = float(net.max())
    held = {}
    for _, s, q, _ in flows["bot"]:
        held[s] = held.get(s, 0) + q
    recent = [d for d in closes.index if d >= SHADOW_FROM]
    first, sub = recent[0], [x.loc[recent] for x in (closes, divs, splits)]

    def since(names):
        flows = [(first, s, 1 / len(names) / closes.at[first, s], 1 / len(names)) for s in names]
        return float(replay(flows, *sub).profit.iloc[-1] * 100)
    wide = [s for s in SHADOW if pd.notna(closes.at[first, s])]  # one without a price then was never buyable
    b0 = res["bot"].loc[first]
    shadow = {"The bot": float((res["bot"].profit.iloc[-1] - b0.profit) / b0.value * 100),
              "Wide list (not traded)": since(wide), "SPY": since(["SPY"])}
    famous = {name: since([s]) for s, name in leaders.items() if pd.notna(closes.at[first, s])}
    famous |= {"The bot": shadow["The bot"], "S&P 500 fund (SPY)": shadow["SPY"]}
    return {"shadow": shadow, "famous": famous, "day": closes.index[-1], "capital": capital, "results": res, "held": held,
            "profit": {k: float(r.profit.iloc[-1]) for k, r in res.items()},
            "drop": {k: worst_drop(r, capital) for k, r in res.items()}}


def markdown(s: dict) -> str:
    p, tests = s["profit"], verdict(s["day"], s["profit"], s["drop"])
    ok = [t[1] for t in tests]
    status = "PASSED" if all(ok) else "Too early to judge" if ok[0] is None else "NOT PASSED"
    mark = {True: "✅", False: "❌", None: "⏳"}
    lines = [f"# Real-money scoreboard\n\n**{status}** · through {s['day']:%B %-d, %Y}\n",
             "Same dollars, same minutes, dividends included:\n", "| | Profit | Return on money used | Worst drop | Bot is ahead by |", "|---|---|---|---|---|"]
    lines += [f"| {n} | ${p[k]:,.0f} | {p[k] / s['capital'] * 100:+.2f}% | {s['drop'][k]:.1f}% | {'' if k == 'bot' else f'{p['bot'] - p[k]:+,.0f}'} |"
              for k, n in NAMES.items()]
    lines += ["\n## Pass marks (fixed December 28, 2026)\n"]
    lines += [f"- {mark[ok]} **{name}**: {d}" for name, ok, d in tests]
    lines += ["\nThe ✅ and ❌ marks move daily and only count from the judging date. All four are needed. A pass means the bot hasn't "
              "been ruled out, not that it is proven: one good year can be luck. The momentum fund is shown for comparison only.",
              "\nThe bot's dividends are estimated, because the paper account doesn't pay them."]
    if s.get("shadow"):
        lines += [f"\n## Experiment: a wider stock list\n\nReturn since the {SHADOW_FROM:%B %-d, %Y} close. The wide list is the bot's own rule applied "
                  "to the whole S&P 500. It is tracked, never traded, and judged on the same date.\n", "| | Return |", "|---|---|"]
        lines += [f"| {k} | {v:+.2f}% |" for k, v in s["shadow"].items()]
    if s.get("famous"):
        lines += [f"\n## Experiment: copying famous investors\n\nReturn since the {SHADOW_FROM:%B %-d, %Y} close, dividends included. Funds anyone can buy that hold or copy "
                  "what they own. Tracked, never traded.\n", "| | Return |", "|---|---|"]
        lines += [f"| {k} | {v:+.2f}% |" for k, v in sorted(s["famous"].items(), key=lambda x: -x[1])]
    return "\n".join(lines)


if __name__ == "__main__":
    print(markdown(build()))
