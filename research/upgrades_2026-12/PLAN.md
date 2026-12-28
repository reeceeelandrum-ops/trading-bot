# Set 2026-12-27, before any result was seen
A. WIDER LIST. Universe: S&P 500 members on the first of the month, from the Wikipedia version of that date. Prices: Alpaca daily,
   symbols resolved as of that date, delisted companies included. Rank by 126-day return, buy at next open, hold 12 months, equal weight,
   0.10% cost per side. A company that stops trading becomes cash at its last price (SIVB and SBNY: total loss).
   Variants: top 15 (primary), 30, 50. Anchors: Mar, Jun, Sep, Dec. Compare: SPY, equal-weight members, the live 29-stock rule, random 15s.
   ADOPT only if the primary's 4-anchor average beats BOTH the equal-weight members and the live rule by 2+ points a year, in both halves,
   beats 90% of random picks, and its worst drop is no more than 5 points deeper than SPY's.
B. EARNINGS DRIFT. Sample: S&P 500 members at the time, EXCLUDING the 50 companies already looked at. Event: 8-K item 2.02 outside market hours.
   Primary (the bot can't short): opening gap vs SPY > +3%, buy at that open, hold 20 sessions, 0.05% cost per side.
   Measure: calendar-time portfolio, daily return minus beta x SPY. ADOPT only if t >= 2 after costs AND positive in both halves.
C. IDLE CASH. After a holding is sold on a random day, until the next December: cash vs SPY vs the next-ranked stock. Live rule, 2016+.
   Default SPY unless the next stock is clearly better (t >= 2), since stock picking is unproven.
