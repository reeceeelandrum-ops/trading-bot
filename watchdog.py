"""Alert when the bot isn't running during market hours (run by launchd on the Mac, weekdays).

GitHub can start scheduled jobs hours late and says nothing. If the market has been open an hour with no
bot run, or the last run is over 100 minutes old, this shows a Mac notification and runs kick.sh to start
one. It can't help while the Mac is asleep. It never talks to the broker except to read the market hours.
"""
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE, STATE, NY = Path(__file__).resolve().parent, Path.home() / ".trading-bot", ZoneInfo("America/New_York")
GRACE, STALE = timedelta(minutes=60), timedelta(minutes=100)


def problem(now: datetime, opened: datetime, closes: datetime, runs: list[dict]) -> str | None:
    """What is wrong, or None. runs: GitHub's list, each with createdAt and conclusion."""
    if not opened + GRACE <= now < closes:
        return None
    good = [t for r in runs if r["conclusion"] in ("success", "", None)
            and (t := datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00"))) >= opened]
    if not good:
        return "The bot has not run since the market opened."
    if now - max(good) > STALE:
        return f"The bot's last run was {(now - max(good)).total_seconds() / 60:.0f} minutes ago."
    return None


def notify(text: str):
    script = 'on run a\ndisplay notification (item 1 of a) with title "Trading bot alert" sound name "Basso"\nend run'
    subprocess.run(["osascript", "-e", script, text])


def look():
    from alpaca.trading.requests import GetCalendarRequest

    from bot import get_trading_client
    today = datetime.now(NY).date()
    cal = [c for c in get_trading_client().get_calendar(GetCalendarRequest(start=today, end=today)) if c.date == today]
    if not cal:
        return None
    r = subprocess.run([str(HERE / ".tools/gh"), "run", "list", "--workflow", "trading-bot.yml", "-L", "40", "--json",
                        "createdAt,conclusion"], capture_output=True, text=True, cwd=HERE, timeout=60, check=True)
    at = lambda t: (t if t.tzinfo else t.replace(tzinfo=NY)).astimezone(timezone.utc)
    return at(cal[0].open), at(cal[0].close), json.loads(r.stdout)


def main():
    for attempt in range(5):
        try:
            seen = look()
            break
        except (Exception, SystemExit) as e:
            print(f"{datetime.now():%F %T} could not check ({type(e).__name__})", flush=True)
            time.sleep(60)
    else:
        notify("Couldn't reach Alpaca or GitHub to check the trading bot.")
        sys.exit(1)
    why = problem(datetime.now(timezone.utc), *seen) if seen else None
    print(f"{datetime.now():%F %T} {why or ('ok' if seen else 'no session today')}", flush=True)
    if why:
        notify(why + " Trying to start it now.")
        sys.exit(subprocess.run([str(STATE / "kick.sh")]).returncode)


if __name__ == "__main__":
    main()
