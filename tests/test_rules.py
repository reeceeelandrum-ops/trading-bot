"""Rule tests. They run before every trading run on GitHub: if one fails, the bot doesn't trade.

    .venv/bin/python -m unittest discover -s tests -v
"""

import contextlib
import io
import json
import unittest
from pathlib import Path

import pandas as pd

from bot import blocks_buy, momentum_ranking, plan_crypto, plan_stocks, stock_dollars
from signals import classify, combine

ROOT = Path(__file__).resolve().parent.parent
OK = lambda s: (True, "ok")  # noqa: E731
NEWS0 = lambda s: 0  # noqa: E731


def cfg(**kw):
    base = dict(stock_dollars=7000, max_positions=10, min_cash=20000, buffer_pct=1.0,
                crypto={"dollars": 1000, "symbols": ["BTC/USD", "ETH/USD"]},
                news_sell_score=-4, news_block_buy_score=None, reentry_rebound_pct=3, reentry_days=5)
    base.update(kw)
    return base


def plan(*a, **k):
    with contextlib.redirect_stdout(io.StringIO()):  # keep test output clean
        return plan_stocks(*a, **k)


def summary(trades):
    return [(t[0], t[1], t[2]) for t in trades]


class Config(unittest.TestCase):
    def test_live_config_is_sane(self):
        c = json.loads((ROOT / "config.json").read_text())
        self.assertTrue(c["universe"] and c["max_positions"] >= 1)
        self.assertGreaterEqual(c["min_cash"], 0)
        self.assertLess(c["short_window"], c["long_window"])
        self.assertIn(c["stock_dollars"], ("auto",)) if isinstance(c["stock_dollars"], str) else None
        self.assertLess(c["news_sell_score"], 0)

    def test_hands_off_positions_are_never_traded(self):
        from bot import load_config
        c = load_config()
        for sym in c["hands_off"]:
            self.assertNotIn(sym, c["universe"])  # never a target, never sold or trimmed
        self.assertIn("NVDA", c["hands_off"])
        # A hands-off stock held in the account is ignored even if the plan sees it held.
        t = plan(["A"], {"A"}, {"A": 70, "NVDA": 99}, {"A": 100.0, "NVDA": 151.0}, 1e5, cfg(), OK, NEWS0, {})
        self.assertNotIn("NVDA", [x[1] for x in t])

    def test_universe_size_is_deliberate(self):
        # The investable list must only change on purpose. If hands_off or the universe changes,
        # update EXPECTED here after re-running the backtests (2026-11-20 lesson).
        from bot import load_config
        c = load_config()
        raw = json.loads((ROOT / "config.json").read_text())
        EXPECTED = 29  # Dow 30 minus NVDA (on hands_off since 2026-11-19)
        self.assertEqual(len(c["universe"]), EXPECTED,
                         f"universe is {len(c['universe'])} stocks; hands_off={raw.get('hands_off')} — re-backtest and update EXPECTED")

    def test_paper_only(self):
        self.assertIn("paper=True", (ROOT / "bot.py").read_text())


class Sizing(unittest.TestCase):
    def test_auto_dollars(self):
        c = cfg(stock_dollars="auto")
        self.assertAlmostEqual(stock_dollars(c, 100_000), (100_000 - 20_000 - 2_000) / 10)
        self.assertEqual(stock_dollars(c, 10_000), 0.0)  # never negative

    def test_buys_whole_shares_by_dollars(self):
        t = plan(["A", "B"], {"A", "B"}, {}, {"A": 100.0, "B": 450.0}, 1e5, cfg(), OK, NEWS0, {})
        self.assertEqual(summary(t), [("buy", "A", 70), ("buy", "B", 15)])

    def test_share_price_above_budget_is_skipped(self):
        self.assertEqual(plan(["A"], {"A"}, {}, {"A": 9000.0}, 1e5, cfg(), OK, NEWS0, {}), [])

    def test_cash_floor_never_breached(self):
        t = plan(["A", "B"], {"A", "B"}, {}, {"A": 100.0, "B": 100.0}, 25_000, cfg(), OK, NEWS0, {})
        spent = sum(q * 100 for s, _, q, _ in [(x[0], x[1], x[2], x[3]) for x in t] if s == "buy")
        self.assertLessEqual(spent, 5_000)

    def test_top_up_and_trim(self):
        self.assertEqual(summary(plan(["A"], {"A"}, {"A": 10}, {"A": 100.0}, 1e5, cfg(), OK, NEWS0, {})), [("buy", "A", 60)])
        self.assertEqual(summary(plan(["A"], {"A"}, {"A": 60}, {"A": 100.0}, 1e5, cfg(), OK, NEWS0, {})), [])
        self.assertEqual(summary(plan(["A"], {"A"}, {"A": 100}, {"A": 100.0}, 1e5, cfg(), OK, NEWS0, {})), [("sell", "A", 30)])

    def test_trim_proceeds_fund_buys(self):
        t = plan(["A", "B"], {"A", "B"}, {"A": 140}, {"A": 100.0, "B": 100.0}, 20_000, cfg(crypto={"dollars": 0, "symbols": []}), OK, NEWS0, {})
        self.assertIn(("buy", "B", 70), summary(t))

    def test_dry_run_unlimited_cash_does_not_crash(self):
        plan(["A"], {"A"}, {}, {"A": 100.0}, float("inf"), cfg(), OK, NEWS0, {})


class Rules(unittest.TestCase):
    def test_sell_non_targets_but_never_outside_positions(self):
        t = summary(plan(["B"], {"A", "B"}, {"A": 70, "MU": 1}, {"A": 100.0, "B": 100.0}, 1e5, cfg(), OK, NEWS0, {}))
        self.assertIn(("sell", "A", 70), t)
        self.assertNotIn("MU", [x[1] for x in t])

    def test_earnings_check_delays_buy(self):
        t = plan(["A", "B"], {"A", "B"}, {}, {"A": 100.0, "B": 100.0}, 1e5, cfg(),
                 lambda s: (s != "A", "earnings soon"), NEWS0, {})
        self.assertEqual([x[1] for x in t], ["B"])

    def test_news_sell_and_buy_block_switch(self):
        self.assertEqual(summary(plan(["A"], {"A"}, {"A": 70}, {"A": 100.0}, 1e5, cfg(), OK, lambda s: -5, {})), [("sell", "A", 70)])
        self.assertEqual(len(plan(["A"], {"A"}, {}, {"A": 100.0}, 1e5, cfg(), OK, lambda s: -3, {})), 1)  # block off
        self.assertEqual(plan(["A"], {"A"}, {}, {"A": 100.0}, 1e5, cfg(news_block_buy_score=-2), OK, lambda s: -3, {}), [])
        self.assertFalse(blocks_buy(None, cfg(news_block_buy_score=-2)))

    def test_rebound_buyback(self):
        self.assertEqual(plan(["A"], {"A"}, {}, {"A": 102.0}, 1e5, cfg(), OK, lambda s: -3, {"A": 100.0}), [])
        self.assertEqual(len(plan(["A"], {"A"}, {}, {"A": 103.5}, 1e5, cfg(), OK, lambda s: -3, {"A": 100.0})), 1)

    def test_crypto(self):
        ct = pd.DataFrame({"gap_pct": [5.0, -3.0]}, index=["BTC/USD", "ETH/USD"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual([(t[0], t[1]) for t in plan_crypto(ct, {}, {}, 1e5, cfg(), NEWS0, {})], [("buy", "BTC/USD")])
            plan_crypto(ct, {}, {}, 20_500, cfg(), NEWS0, {})
        self.assertNotIn("ETH/USD", out.getvalue())  # a downtrend coin never reports a cash problem
        self.assertEqual([(t[0], t[1]) for t in plan_crypto(ct, {"ETHUSD": 0.5}, {}, 1e5, cfg(), NEWS0, {})][-1], ("sell", "ETH/USD"))

    def test_momentum_uses_last_month_end_only(self):
        idx = pd.bdate_range("2026-01-01", "2026-03-20")
        df = pd.DataFrame({"A": range(1, len(idx) + 1), "B": [10.0] * len(idx)}, index=idx, dtype=float)
        df.loc["2026-03-02":, "B"] = 1000.0  # a March spike must not affect March's ranking
        r = momentum_ranking(df, 20, pd.Timestamp("2026-03-15").date())
        self.assertEqual(r.index[0], "A")


class LongTermMode(unittest.TestCase):
    """Long-term mode switches on by itself on 2026-12-01: top 15, once a year, hold in between."""

    def test_dated_change_switches_on_dec_1(self):
        from datetime import date
        from bot import load_config
        before, after = load_config(date(2026, 11, 30)), load_config(date(2026, 12, 1))
        self.assertEqual((before["max_positions"], before["rebalance_months"], before["size_excludes_hands_off"]), (10, 1, False))
        self.assertEqual((after["max_positions"], after["rebalance_months"], after["size_excludes_hands_off"]), (15, 12, True))
        self.assertNotIn("changes", after)
        self.assertEqual(len(after["universe"]), 29)  # the change must not touch the stock list

    def test_yearly_schedule(self):
        from datetime import date
        from bot import load_config, rebalance_schedule
        c = load_config(date(2026, 12, 1))
        self.assertEqual(rebalance_schedule(c, date(2026, 12, 1)), (date(2026, 12, 1), True))
        self.assertEqual(rebalance_schedule(c, date(2026, 12, 31)), (date(2026, 12, 1), True))
        self.assertEqual(rebalance_schedule(c, date(2027, 3, 15)), (date(2026, 12, 1), False))   # targets frozen
        self.assertEqual(rebalance_schedule(c, date(2027, 11, 30)), (date(2026, 12, 1), False))
        self.assertEqual(rebalance_schedule(c, date(2027, 12, 1)), (date(2027, 12, 1), True))    # next year's rebalance
        monthly = load_config(date(2026, 11, 26))
        self.assertEqual(rebalance_schedule(monthly, date(2026, 11, 26)), (date(2026, 11, 1), True))

    def test_holds_between_rebalances(self):
        c = cfg(stock_dollars=5000)
        P = {"A": 100.0, "B": 100.0, "C": 100.0}
        # A far above target (would trim), B far below (would top up), C not held (would buy)
        t = plan(["A", "B", "C"], {"A", "B", "C"}, {"A": 100, "B": 10}, P, 1e5, c, OK, NEWS0, {}, rebalance_window=False)
        self.assertEqual(t, [])
        t = summary(plan(["A", "B", "C"], {"A", "B", "C"}, {"A": 100, "B": 10}, P, 1e5, c, OK, NEWS0, {}, rebalance_window=True))
        self.assertIn(("sell", "A", 50), t); self.assertIn(("buy", "B", 40), t); self.assertIn(("buy", "C", 50), t)

    def test_safety_valves_still_work_between_rebalances(self):
        c = cfg(stock_dollars=5000)
        self.assertEqual(summary(plan(["A"], {"A"}, {"A": 50}, {"A": 100.0}, 1e5, c, OK, lambda s: -5, {}, rebalance_window=False)),
                         [("sell", "A", 50)])
        self.assertEqual(len(plan(["A"], {"A"}, {}, {"A": 104.0}, 1e5, c, OK, NEWS0, {"A": 100.0}, rebalance_window=False)), 1)


class Scanner(unittest.TestCase):
    def test_grade_enters_next_open_and_signs_by_direction(self):
        from scanner_eval import grade
        days = pd.bdate_range("2026-11-16", periods=8)
        a_open = pd.Series([100, 100, 100, 110, 111, 112, 113, 114.0], index=days)
        a_close = pd.Series([100, 100, 110, 111, 112, 113, 114, 121.0], index=days)
        s_open = pd.Series([500.0] * 8, index=days)
        s_close = pd.Series([500, 500, 500, 505, 505, 505, 505, 510.0], index=days)
        found = pd.Timestamp("2026-11-18 10:00")  # during the session -> enters next day's open (110)
        a, s, x = grade(found, 5, "up", a_open, a_close, s_open, s_close)
        self.assertAlmostEqual(a, 121 / 110 - 1)   # never credits the move that already happened
        self.assertAlmostEqual(s, 510 / 500 - 1)
        self.assertAlmostEqual(x, a - s)
        _, _, x_down = grade(found, 5, "down", a_open, a_close, s_open, s_close)
        self.assertAlmostEqual(x_down, -(a - s))
        self.assertIsNone(grade(found, 6, "up", a_open, a_close, s_open, s_close))  # horizon not reached

    def test_grade_refuses_a_missing_session(self):
        """2026-12-23: Yahoo had no row for Dec 22 (a trading day), which silently shifts the graded window."""
        from scanner_eval import grade
        days = pd.to_datetime(["2026-12-18", "2026-12-21", "2026-12-23", "2026-12-24"])  # Dec 22 missing
        px = pd.Series([10.0, 11, 13, 14], index=days)
        self.assertIsNone(grade(pd.Timestamp("2026-12-18"), 3, "up", px, px, px, px))


class News(unittest.TestCase):
    def test_headline_points(self):
        self.assertEqual(classify("HD", "UBS Adjusts Price Target on Home Depot to $417 From $420"), ("", 0))  # follows the price
        self.assertEqual(classify("V", "Goldman upgrades Visa to Buy")[1], 1)
        self.assertEqual(classify("NKE", "Truist Securities Downgrades Nike to Hold From Sell")[1], 1)  # really an upgrade
        self.assertEqual(classify("VZ", "Verizon Announces NFL Stadium Network Upgrades")[1], 0)
        self.assertEqual(classify("AAPL", "Apple defines new strategy")[1], 0)


class NewsAttribution(unittest.TestCase):
    """2026-12-03: broker research notes and fraud-prevention news were scored against the wrong company."""

    def test_broker_note_about_another_company_is_skipped(self):
        from signals import is_broker_note
        self.assertTrue(is_broker_note("JPM", "JPMorgan Chase Downgrades Moog to Neutral"))
        self.assertTrue(is_broker_note("GS", "Goldman Sachs Maintains Buy on Walmart, Raises Price Target to $140"))
        self.assertFalse(is_broker_note("JPM", "Moody's Downgrades JPMorgan Chase Outlook"))  # about JPM itself
        self.assertFalse(is_broker_note("JPM", "JPMorgan Chase Faces Fraud Charges"))  # not an analyst note
        self.assertFalse(is_broker_note("WMT", "Goldman Sachs Maintains Buy on Walmart"))  # the rated company keeps it

    def test_fraud_needs_an_accusation(self):
        self.assertEqual(classify("V", "Visa Reports Holiday Fraud Prevention Data")[1], 0)
        self.assertEqual(classify("V", "Visa faces securities fraud lawsuit")[1], -1)

    def test_merck_kgaa_is_not_merck(self):
        """2026-12-22: Merck KGaA (a separate German company) headlines counted toward MRK's score."""
        from types import SimpleNamespace as NS
        from signals import NewsScorer
        s = NewsScorer(3)
        item = NS(symbols=["MRK"], headline="Jefferies Downgrades Merck KGaA to 'Hold'")
        s.client = NS(get_news=lambda request: NS(data={"news": [item]}))
        self.assertEqual(s.score("MRK")[0], 0)
        # News about the real Merck still counts.
        item.headline, s.cache = "Jefferies Downgrades Merck & Co. to 'Hold'", {}
        self.assertEqual(s.score("MRK")[0], -1)


class NewsScorerRebuild(unittest.TestCase):
    """2026-12-27: on unseen headlines the old scorer reached the -4 sell line on 27 stock-days, mostly from price-target trims."""

    def total(self, sym, *headlines):
        return combine([(*classify(sym, h), h) for h in headlines])

    def test_noise_cannot_sell(self):
        self.assertEqual(self.total("MCD", *[f"{b} Adjusts Price Target on McDonald's to $29{i} From $310" for i, b in enumerate(["RBC", "UBS", "BMO", "HSBC", "Baird"])]), 0)
        self.assertEqual(self.total("MSFT", *[f"{n} Class Action Lawsuit Filed Against Microsoft Corporation" for n in ["New", "Another", "Additional", "Securities", "Third"]]), -1)
        for sym, h in [("BA", "Jury Rules in Favor of Boeing in LOT Polish Airlines 737 MAX Lawsuit"),
                       ("UNH", "Federal Judge Dismisses Medicare-Fraud Lawsuit Against UnitedHealth Group"),
                       ("DIS", "Disney to Acquire Assets from Character.ai Following Bankruptcy Filing"),
                       ("KO", "Coca-Cola Europacific Partners Recalls Sprite Cans Due to Labeling Error"),
                       ("DIS", "Distil plc Places Main Operating Subsidiary into Administration and CEO Resigns"),
                       ("JPM", "JPMorgan Chase Strategists Warn of Increased Credit-Rating Downgrade Risk")]:
            self.assertEqual(classify(sym, h)[1], 0, h)

    def test_someone_elses_disaster_never_sells(self):
        for sym, *hs in [
            ("WMT", "Walmart Vendor Files for Bankruptcy", "Rite Aid Files For Bankruptcy; Walmart, Kroger Stand To Benefit"),
            ("UNH", "Luigi Mangione Indicted In UnitedHealthcare CEO Killing", "Mangione Faces Federal Criminal Charges In UnitedHealth Executive's Death"),
            ("V", "Visa Cuts Fraud Charges 30%", "Visa Tool Cuts Fraud Charges For Merchants"),
            ("PG", "Procter & Gamble Announces Voluntary Delisting From Euronext Paris", "Procter & Gamble Delisting From Euronext Paris Takes Effect"),
            ("GS", "Ex-Goldman Sachs Analyst Indicted For Insider Trading", "Former Goldman Banker Faces Criminal Charges"),
            ("MCD", "McDonald's Franchisee Files For Bankruptcy", "Large McDonald's Franchisee Files for Chapter 11 Bankruptcy"),
            ("AMZN", "Amazon Layoffs To Continue In 2026", "Amazon Recalls Power Banks", "FTC Antitrust Trial Against Amazon Begins", "Amazon Stock Slumps With Tech"),
            ("NVDA", "Nebius Breaks Ground on Missouri AI Factory Campus with NVIDIA Support")]:
            self.assertGreater(self.total(sym, *hs), -4, hs)

    def test_disasters_missed_before_2026_12_27(self):
        for sym, *hs in [
            ("BA", "FAA Orders Grounding of Boeing 737 MAX Aircraft", "FAA Grounds 737 MAX Fleet After Second Crash"),
            ("BA", "Boeing Files for Bankruptcy Protection to Resolve Crash Claims", "Boeing Suspends Dividend To Avoid Cash Crunch"),
            ("CAT", "Caterpillar Files Chapter 11", "SEC Charges Caterpillar With Fraud"),
            ("CAT", "Caterpillar to Restate Previously Issued Financial Statements", "Caterpillar Withdraws Full-Year 2026 Guidance"),
            ("KO", "Coca-Cola Suspends Its Quarterly Dividend", "Coca-Cola Under Criminal Investigation"),
            ("JPM", "JPMorgan Suspends Dividend After Fed Stress Test", "JPMorgan to Restate First-Quarter Results")]:
            self.assertLessEqual(self.total(sym, *hs), -4, hs)

    def test_real_disasters_still_sell(self):
        for sym, *hs in [("BA", "FAA Grounds All Boeing 737 MAX Jets After Second Crash", "Boeing Fleet Grounded Worldwide"),
                         ("UNH", "UnitedHealth Suspends 2025 Outlook as CEO Steps Down", "UnitedHealth Under Criminal Investigation for Possible Fraud"),
                         ("CRM", "Salesforce to Restate Results After Accounting Irregularities", "Salesforce Stock Drops After SEC Files Fraud Charges"),
                         ("GS", "Goldman Sachs Hit With Fraud Charges Over Client Accounts", "Goldman Sachs Files for Bankruptcy Protection"),
                         ("NKE", "Nike Cuts Full-Year Guidance", "Nike Shares Tumble After Outlook Cut", "Barclays Downgrades Nike to Underweight")]:
            self.assertLessEqual(self.total(sym, *hs), -4, hs)

    def test_one_severe_headline_is_not_enough_and_good_news_cannot_hide_two(self):
        a, b = "Salesforce to Restate Results", "SEC Files Fraud Charges Against Salesforce"
        self.assertEqual(self.total("CRM", a), -2)
        self.assertEqual(self.total("CRM", a, a), -2)  # the same headline twice is one report
        self.assertLessEqual(self.total("CRM", a, b, "Salesforce Raises Full-Year Guidance", "UBS Upgrades Salesforce to Buy"), -4)

    def test_every_live_stock_has_a_name_pattern(self):
        from bot import load_config
        from signals import COMPANY
        self.assertEqual([s for s in load_config()["universe"] if s not in COMPANY], [])


class BacktestDataTest(unittest.TestCase):
    """2026-11-28: yfinance dropped UNH and a backtest ran on 28 stocks without saying so."""

    def test_missing_symbol_is_caught(self):
        from backtest import missing_symbols
        closes = pd.DataFrame({"AAPL": [1.0, 2.0], "UNH": [float("nan")] * 2})
        self.assertEqual(missing_symbols(closes, ["AAPL", "UNH", "SPY"]), ["UNH", "SPY"])
        self.assertEqual(missing_symbols(closes, ["AAPL"]), [])

class NoCashFloor(unittest.TestCase):
    """2026-12-05: the user removed the $20k floor (min_cash 0). Buys may use all cash, never more."""

    def test_buys_never_spend_more_than_cash(self):
        c = cfg(min_cash=0, stock_dollars="auto", max_positions=3, crypto={"dollars": 0, "symbols": []})
        t = plan(["A", "B", "C"], {"A", "B", "C"}, {}, {"A": 100.0, "B": 100.0, "C": 100.0},
                 15_000.0, c, OK, NEWS0, {}, equity=30_000.0)
        spent = sum(q * 100.0 for side, _, q, _ in t if side == "buy")
        self.assertLessEqual(spent, 15_000.0)
        self.assertEqual(spent, 15_000.0)  # with no floor, all of it gets used

    def test_sizing_uses_all_managed_money(self):
        c = cfg(min_cash=0, stock_dollars="auto", max_positions=15)
        self.assertAlmostEqual(stock_dollars(c, 87_000.0), (87_000.0 - 2_000.0) / 15)

    def test_stock_buys_leave_the_crypto_budget(self):
        """2026-12-26: sizing sets the crypto budget aside, but buys may still spend it. A and B sit 10% over
        target (inside the 125% trim band), so buying C at full size uses the $2,000 meant for the coins."""
        c = cfg(min_cash=0, stock_dollars="auto", max_positions=3)
        t = plan(["A", "B", "C"], {"A", "B", "C"}, {"A": 110, "B": 110}, {"A": 100.0, "B": 100.0, "C": 100.0},
                 10_000.0, c, OK, NEWS0, {}, equity=32_000.0)
        spent = sum(q * 100.0 for side, _, q, _ in t if side == "buy")
        self.assertLessEqual(spent, 8_000.0)

class SessionKeeper(unittest.TestCase):
    """2026-12-12: GitHub's cron skipped whole sessions; session_keeper.py dispatches the bot all session."""

    def simulate(self, start, open_, close, day_next_open):
        """Replay decide() over one day with a fake clock. Returns (bot run times, handoffs)."""
        from datetime import timedelta
        from session_keeper import BUDGET, decide
        now, deadline, last, runs, handoffs = start, start + BUDGET, None, [], 0
        for _ in range(500):
            is_open = open_ <= now < close
            nxt = open_ if now < open_ else day_next_open
            action, secs = decide(now, is_open, nxt, close, last, deadline)
            if action == "stop":
                return runs, handoffs
            if action == "run":
                runs.append(now); last = now; now += timedelta(seconds=20)
            elif action == "handoff":
                handoffs += 1; now += timedelta(minutes=2); deadline = now + BUDGET
            else:
                now += timedelta(seconds=secs)
        self.fail("keeper never stopped")

    def test_full_day(self):
        from datetime import datetime, timedelta, timezone
        u = lambda h, m: datetime(2026, 12, 14, h, m, tzinfo=timezone.utc)  # a Monday
        runs, handoffs = self.simulate(u(11, 11), u(14, 30), u(21, 0), u(14, 30) + timedelta(days=1))
        self.assertTrue(u(14, 30) <= runs[0] <= u(14, 35))                 # first run just after the open
        self.assertTrue(all(u(14, 30) <= r < u(21, 0) for r in runs))      # only while open
        gaps = [(b - a).total_seconds() / 60 for a, b in zip(runs, runs[1:])]
        self.assertLessEqual(max(gaps), 31)                                 # never a long hole
        self.assertGreaterEqual(runs[-1], u(20, 50))                        # a last run near the close
        self.assertGreaterEqual(len(runs), 13)
        self.assertEqual(handoffs, 1)                                       # outlives the 6-hour job limit

    def test_half_day_and_weekend(self):
        from datetime import datetime, timedelta, timezone
        u = lambda d, h, m: datetime(2026, 11, d, h, m, tzinfo=timezone.utc)
        runs, _ = self.simulate(u(27, 12, 0), u(27, 14, 30), u(27, 18, 0), u(30, 14, 30))  # day after Thanksgiving
        self.assertTrue(runs and runs[-1] < u(27, 18, 0) and runs[-1] >= u(27, 17, 50))
        sat = u(28, 12, 0)  # Saturday: next open is Monday, so stop at once
        runs, handoffs = self.simulate(sat, u(30, 14, 30), u(30, 21, 0), u(30, 14, 30))
        self.assertEqual((runs, handoffs), ([], 0))


class NetworkRetry(unittest.TestCase):
    """2026-12-12: one connect timeout to Alpaca failed a whole run."""

    def test_reads_are_retried_then_give_up(self):
        import requests
        from bot import retry
        calls = []
        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise requests.exceptions.ConnectTimeout("timeout")
            return "ok"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(retry(flaky, wait=0), "ok")
            with self.assertRaises(requests.exceptions.ConnectionError):
                retry(lambda: (_ for _ in ()).throw(requests.exceptions.ConnectionError()), wait=0)


class RebalanceAnchor(unittest.TestCase):
    """2026-12-12: backtest_longterm.py rebalanced yearly in July while live rebalances in December.
    The rebalance-frequency backtest must trade only in the anchor month after the first buy."""

    def test_yearly_backtest_trades_only_in_december(self):
        import numpy as np
        import backtest_rebalfreq as rf
        days = pd.bdate_range("2020-01-01", "2023-12-31")
        rng = np.random.default_rng(0)
        closes = pd.DataFrame(np.exp(np.cumsum(rng.normal(0, 0.02, (len(days), 4)), axis=0)) * 100,
                              index=days, columns=list("ABCD"))
        log = []
        rf.run(closes, closes, 2, every_months=12, log=log)
        self.assertGreater(len(log), 2)
        self.assertTrue(all(d.month == 12 for d in log[1:]), [str(d.date()) for d in log])
        log6 = []
        rf.run(closes, closes, 2, every_months=6, log=log6)
        self.assertTrue(all(d.month in (6, 12) for d in log6[1:]))


class RiskCheck(unittest.TestCase):
    """2026-12-12: an independent pre-trade check with veto power (TradingAgents-style risk desk)."""

    def setUp(self):
        from bot import risk_check
        self.rc = risk_check
        self.cfg = cfg(universe=["A", "B", "C"], hands_off=["NVDA"])
        self.px = {"A": 100.0, "B": 50.0, "C": 10.0, "BTC/USD": 50_000.0}
        self.ref = {"A": 100.0, "B": 50.0, "C": 10.0}

    def check(self, trades, held=None, cash=10_000.0, window=True, px=None):
        return self.rc(trades, held or {}, px or self.px, self.ref, cash, 100_000.0, self.cfg, window)

    def test_normal_plan_passes(self):
        t = [("buy", "A", 50, "top-momentum target", False), ("sell", "B", 10, "no longer a top-momentum stock", False)]
        ok, bad = self.check(t, held={"B": 10})
        self.assertEqual((len(ok), bad), (2, []))

    def test_vetoes(self):
        cases = [
            (("buy", "NVDA", 1, "x", False), {}, "not on the bot"),          # hands_off / not in universe
            (("sell", "B", 20, "x", False), {"B": 10}, "go short"),           # more than held
            (("buy", "A", 300, "x", False), {}, "over 20%"),                  # $30k order on $100k
        ]
        for trade, held, words in cases:
            ok, bad = self.check([trade], held=held, cash=1e9)
            self.assertEqual(ok, []); self.assertIn(words, bad[0][1])

    def test_holds_outside_rebalance_window(self):
        t = [("buy", "A", 10, "top-up from 5 shares; top-momentum target", False),
             ("sell", "B", 10, "bad news, score -5", False),
             ("buy", "C", 10, "rebound: 11.00 is +5% above news-sale price", False)]
        ok, bad = self.check(t, held={"B": 10}, window=False)
        self.assertEqual([x[1] for x in ok], ["B", "C"]); self.assertEqual(bad[0][0][1], "A")

    def test_bad_price_data_is_vetoed(self):
        ok, bad = self.check([("buy", "A", 10, "x", False)], px={**self.px, "A": 140.0})
        self.assertIn("bad data", bad[0][1])

    def test_never_uses_margin(self):
        t = [("buy", "A", 60, "x", False), ("buy", "B", 100, "x", False)]   # $6k + $5k vs $10k cash
        ok, bad = self.check(t, cash=10_000.0)
        self.assertEqual([x[1] for x in ok], ["A"]); self.assertIn("margin", bad[0][1])
        ok, bad = self.check(t + [("sell", "C", 100, "x", False)], held={"C": 100}, cash=10_000.0)
        self.assertEqual(bad, [])                                              # a $1k sale funds the gap

    def test_kill_switch_on_too_many_orders(self):
        t = [("buy", "C", 1, "x", False)] * 41 + [("buy", "BTC/USD", 500.0, "uptrend", True)]
        ok, bad = self.check(t, cash=1e6)
        self.assertEqual([x[1] for x in ok], ["BTC/USD"]); self.assertEqual(len(bad), 41)


if __name__ == "__main__":
    unittest.main()
