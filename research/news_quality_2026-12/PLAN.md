# News scorer rebuild: plan (written 2026-12-27, before testing on the unseen headlines)

**Problem.** Reading 60 days of headlines (Oct 29 to Dec 27) showed that about a third of the old "bad news" was small price-target
changes. Some was about other companies, or was good news ("judge dismisses lawsuit"). Repeats of one story also added up toward the -4 sale.

**Change.** Each headline gets a topic and points; it must name the company; price targets score 0; a topic counts once per stock;
only severe news (bankruptcy, accounting fraud, restatement...) counts twice. The sell line stays at -4.

**Data.** Development: Oct 29 to Dec 27 (already seen). Test: cached headlines before Oct 29 (not looked at while writing the rules).

**Pass marks, on the test period**
1. Of the headlines scored negative, at least 80% are really bad news about that company, judged by reading them, and more than the old scorer's share.
2. Made-up severe cases (bankruptcy, fraud charges, restatement, each reported twice) reach -4.
3. Every stock-day the new scorer puts at -4 is read and listed.
4. Returns after signals are reported but are not a pass mark: 7 months has too few events. No claim of extra profit either way.

**Prediction.** Fewer sale signals than before, better accuracy, no measurable change in return.
Any rule changed after seeing the test headlines makes the accuracy figure optimistic, and the results must say so.
