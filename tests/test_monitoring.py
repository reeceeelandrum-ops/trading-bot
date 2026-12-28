"""Scoreboard arithmetic and the missed-run alert. No network."""
import unittest
from datetime import date, datetime, timedelta, timezone

import pandas as pd

import scoreboard as sb
from watchdog import problem

DAYS = [date(2026, 12, d) for d in (1, 2, 3)]


def frame(values):
    return pd.DataFrame({"A": values}, index=DAYS, dtype=float)


class Scoreboard(unittest.TestCase):
    def test_profit_counts_sales_and_dividends(self):
        flows = [(DAYS[0], "A", 10, 1000.0), (DAYS[2], "A", -5, -600.0)]
        r = sb.replay(flows, frame([100, 110, 120]), frame([1, 2, 0]), frame([0, 0, 0]))
        # bought on day 1, so only day 2's dividend counts: 10 x $2
        self.assertEqual(list(r.profit), [0.0, 120.0, 5 * 120 + 600 + 20 - 1000])

    def test_a_split_changes_nothing(self):
        r = sb.replay([(DAYS[0], "A", 10, 1000.0)], frame([100, 25, 25]), frame([0, 0, 0]), frame([0, 4, 0]))
        self.assertEqual(list(r.profit), [0.0, 0.0, 0.0])

    def test_worst_drop_starts_from_zero_profit(self):
        r = pd.DataFrame({"profit": [-50.0, 100.0, 20.0]})
        self.assertAlmostEqual(sb.worst_drop(r, 1000.0), -8.0)
        self.assertAlmostEqual(sb.worst_drop(r[:1], 1000.0), -5.0)

    def test_nothing_passes_early_and_every_mark_is_needed(self):
        good, drop = {"bot": 3, "SPY": 2, "equal": 1}, {"bot": -10.0, "SPY": -6.0}
        self.assertIsNone(sb.verdict(date(2027, 11, 30), good, drop)[0][1])
        self.assertTrue(all(t[1] for t in sb.verdict(date(2027, 12, 1), good, drop)))
        self.assertFalse(all(t[1] for t in sb.verdict(date(2027, 12, 1), {**good, "equal": 4}, drop)))
        self.assertFalse(all(t[1] for t in sb.verdict(date(2027, 12, 1), good, {**drop, "bot": -11.5})))


class EarlyNewsOnGitHub(unittest.TestCase):
    """2026-12-27: serious SEC filings by held companies fail the GitHub run (= an email), without needing the Mac."""

    def run_cloud(self, filings):
        import early_news as e
        keep = e.held_symbols, e.fetch
        e.held_symbols, e.fetch = lambda: {"AAPL", "ZZZZ"}, lambda since, only=None: (filings if only == {"AAPL"} else [], [])
        try:
            return e.cloud(datetime(2026, 12, 28, 18, tzinfo=timezone.utc))
        finally:
            e.held_symbols, e.fetch = keep

    def test_only_serious_filings_alert(self):
        f = dict(symbol="AAPL", accepted_utc="x", url="u")
        self.assertEqual(self.run_cloud([]), 0)
        self.assertEqual(self.run_cloud([{**f, "kind": "earnings"}]), 0)
        self.assertEqual(self.run_cloud([{**f, "kind": "BANKRUPTCY"}]), 1)

    def test_first_run_covers_the_weekend(self):
        from early_news import cloud_window
        monday_open = datetime(2026, 12, 28, 14, 35, tzinfo=timezone.utc)
        self.assertLess(cloud_window(monday_open), datetime(2026, 12, 25, tzinfo=timezone.utc))
        midday = datetime(2026, 12, 28, 18, tzinfo=timezone.utc)
        self.assertEqual(midday - cloud_window(midday), timedelta(minutes=40))

    def test_brief_window_and_repeats(self):
        from news_brief import dedupe, last_close
        self.assertEqual(last_close(datetime(2026, 12, 28, 14, tzinfo=timezone.utc)).strftime("%m-%d %H"), "12-25 16")  # Monday morning -> Friday
        got = dedupe([(1, "Boeing Awarded $197.3 Million Special Operations Aircraft Contract"), (2, "Boeing Awarded Special Operations Aircraft Contract"),
                      (3, "Nike Cuts Guidance")])
        self.assertEqual([n for _, n in got], [2, 1])


class OfficePage(unittest.TestCase):
    def test_template_takes_the_data_once_and_nothing_private_is_in_the_repo(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        page = (root / "office_template.html").read_text()
        self.assertEqual(page.count("/*DATA*/null"), 1)
        self.assertIn("paper account", page)  # practice money must always be labelled
        self.assertIn("dashboard_data/", (root / ".gitignore").read_text())

    def test_famous_investors_are_never_traded(self):
        from bot import load_config
        cfg = load_config()
        self.assertFalse(set(sb.LEADERS) & {*cfg["universe"], cfg["park_symbol"]})


class Watchdog(unittest.TestCase):
    OPEN = datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc)
    CLOSE = datetime(2026, 12, 28, 21, 0, tzinfo=timezone.utc)

    def check(self, minutes, *runs):
        rs = [dict(createdAt=(self.OPEN + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ"), conclusion=c) for m, c in runs]
        return problem(self.OPEN + timedelta(minutes=minutes), self.OPEN, self.CLOSE, rs)

    def test_alerts_only_when_it_should(self):
        self.assertIsNone(self.check(30))                                  # too early to say
        self.assertIn("not run", self.check(65))
        self.assertIn("not run", self.check(65, (-60, "success")))         # before the open doesn't count
        self.assertIn("not run", self.check(65, (10, "failure")))
        self.assertIsNone(self.check(65, (10, "success")))
        self.assertIn("170 minutes", self.check(180, (10, "success")))
        self.assertIsNone(self.check(180, (10, "success"), (178, "")))     # one is running now
        self.assertIsNone(self.check(400))                                 # after the close


if __name__ == "__main__":
    unittest.main()
