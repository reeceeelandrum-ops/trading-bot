"""Keep the bot running through every market session.

GitHub's cron is unreliable during market hours (2026-12-10: zero runs while the market was open;
most weekdays 1-2 runs, all in the first two hours). A *dispatched* run, though, starts within
seconds. So one morning cron start is enough: this script waits for the open, then dispatches the
trading-bot workflow every `EVERY` minutes until the close. A GitHub job may last at most 6 hours,
so before its budget runs out it dispatches a fresh copy of this workflow to carry on.

It never places orders itself; it only asks GitHub to run bot.py, whose own guards (one buy and
one sell per symbol per day, sells before buys) make extra runs harmless.

    python session_keeper.py            # used by .github/workflows/session-keeper.yml
"""

import functools
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
EVERY = timedelta(minutes=30)          # time between bot runs while the market is open
BUDGET = timedelta(hours=5, minutes=20)  # leave margin under GitHub's 6-hour job limit
HANDOFF = timedelta(minutes=10)        # hand off this long before the budget ends
MAX_CLOCK_FAILURES = 12                # 12 tries 5 min apart: give up after an hour of no Alpaca


def decide(now: datetime, is_open: bool, next_open: datetime, next_close: datetime,
           last_run: datetime | None, deadline: datetime) -> tuple[str, float]:
    """What to do next: ("run", 0), ("sleep", seconds), ("handoff", 0) or ("stop", 0).

    - Market open: run the bot if the last run was `EVERY` ago (or never), else sleep until then.
    - Market closed but opens later today (New York date): sleep until 2 minutes after the open.
    - Market closed and not opening again today: stop (session over, weekend or holiday).
    - Whenever more session remains than this job's budget: hand off to a fresh job in time.
    """
    session_left = is_open or next_open.astimezone(NY).date() == now.astimezone(NY).date()
    if not session_left:
        return "stop", 0
    if now >= deadline - HANDOFF:
        return "handoff", 0
    if not is_open:
        wake = next_open + timedelta(minutes=2)
        return "sleep", max(1.0, min((wake - now).total_seconds(), (deadline - HANDOFF - now).total_seconds()))
    if last_run is None:
        return "run", 0
    # next run: EVERY after the last, but no later than 5 minutes before the close
    due = min(last_run + EVERY, next_close - timedelta(minutes=5))
    if now >= due and last_run < due:
        return "run", 0
    if due > now:
        wake = due
    else:  # the last run was already within 5 minutes of the bell: wait for the close
        wake = next_close + timedelta(minutes=1)
    return "sleep", max(1.0, min((wake - now).total_seconds(), (deadline - HANDOFF - now).total_seconds()))


def clock():
    from alpaca.trading.client import TradingClient

    from bot import retry
    c = TradingClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"], paper=True)
    c._session.request = functools.partial(c._session.request, timeout=30)  # a hung call must not hold the keeper
    k = retry(c.get_clock)
    return k.is_open, k.next_open, k.next_close


def dispatch(workflow: str, *fields: str, tries: int = 3) -> bool:
    cmd = ["gh", "workflow", "run", workflow]
    for f in fields:
        cmd += ["-f", f]
    for attempt in range(tries):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                return True
            why = r.stderr.strip()[:200]
        except subprocess.TimeoutExpired:
            why = "no answer in 60 s"
        print(f"  dispatch of {workflow} failed: {why}")
        if attempt < tries - 1:
            time.sleep(30)
    return False


def main():
    start = datetime.now(timezone.utc)
    deadline = start + BUDGET
    last_run, failures = None, 0
    while True:
        now = datetime.now(timezone.utc)
        try:
            is_open, next_open, next_close = clock()
            failures = 0
        except Exception as e:  # a bad minute at Alpaca shouldn't end the session...
            failures += 1
            if failures > MAX_CLOCK_FAILURES:  # ...but an outage (2026-12-12 maintenance) shouldn't hold a runner
                print(f"{now:%H:%M} UTC  Alpaca unreachable for an hour; stopping (a later scheduled start takes over)")
                sys.exit(1)
            print(f"{now:%H:%M} UTC  could not read the market clock ({type(e).__name__}); trying again in 5 min")
            time.sleep(300)
            continue
        action, secs = decide(now, is_open, next_open, next_close, last_run, deadline)
        print(f"{now:%H:%M} UTC  open={is_open}  -> {action}" + (f" {secs/60:.0f} min" if secs else ""))
        if action == "run":
            if dispatch("trading-bot.yml", "dry_run=false"):
                last_run = now
            else:
                time.sleep(120)
        elif action == "sleep":
            time.sleep(secs)
        elif action == "handoff":
            ok = dispatch("session-keeper.yml", tries=16)  # up to ~24 min: if this fails, nobody carries on
            print("  handed off to a fresh session keeper" if ok else "  HANDOFF FAILED")
            sys.exit(0 if ok else 1)
        else:
            print("  no more market session today; done")
            return


if __name__ == "__main__":
    main()
