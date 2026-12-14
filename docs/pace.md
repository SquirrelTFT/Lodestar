# Pace (Coach tab)

**What it does.** The Pace tile on the Coach tab draws your souls through a match against what is typical at your rank, and says in one
sentence where you start to fall behind, for example "You keep pace for the first 30% of a match, then fall behind. By the end you are
about 2,000 souls under typical." If you never fall behind it says "You keep pace all match." You can look at all heroes or one hero, and
back 30, 60 or 90 days. It follows the My rank / One rank up switch at the top of the page.

**How it works.** The Deadlock API can average a stat at every 10% of a match's length (the "player performance curve"). Lodestar asks
twice, once for you and once for everyone in your rank bracket (same window, same hero), and lines the two curves up point by point. Souls
means net worth, the souls you have earned whether or not you have spent them.

- You count as **behind** at a point when you are under typical by more than the biggest of three things: the normal wobble of the two
  averages (one standard error of each, combined), 3% of typical, and 100 souls.
- You **fall behind** at the first point where you are behind and stay behind for the next two points as well. The last two points of a
  match can't start a fall-behind, and a dip that comes and goes is reported as "no clear pattern", not as a weakness.
- It needs at least 10 of your matches in the window (the API reports how many snapshots fed each point, and each match has one at 100%).
  With fewer, the tile says how many it found and how many are needed, and offers a longer window.
- Under the chart, "How this is worked out" lists the rules and the numbers behind the sentence; "View as a table" lists every point.

**Cost and limits.** Two upstream calls per question (plus one for your rank if the page doesn't pass it). The curve is only fetched when
the Coach tab is opened, answers are kept for ten minutes, and the time window is rounded down to the hour so repeats hit the cache.

**Honest limitations.**
- Nothing has been run against the live Deadlock API. The field names (`game_time`, `net_worth_avg`, `net_worth_std`, `samples`) come from the
  installed SDK's schema; the live data may differ, and the code treats anything odd as "not enough to compare".
- "Typical" is everyone at your rank bracket in the window; matches of very different lengths share a percent axis, so a stomp and a long
  game are averaged together.
- The check compares your average, not each of your games, so it says where you usually fall behind, not why.
