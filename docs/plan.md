## Practice plan (Coach tab)

The **Practice plan** tile picks the stat on your report card that is furthest below typical and turns it into ten games of
work: "Your weakest stat is Deaths (F). You average 9.4 a game; players at Oracle average 6.1. The plan: your next 10 games,
averaging 6.1 or fewer a game."

- **It never has numbers of its own.** The stat, your value, the typical value and the letter are the report card's own lines,
  saved with each analysis, so the plan cannot disagree with the card on screen. The target is the typical value rounded the
  way the card shows it. If the page is showing an older report than the server holds, starting the plan is refused with a
  "reload" message instead of using a different stat.
- **Which stat.** The biggest clear gap graded D or F. A gap too small to tell from luck is never picked, and the win record is
  never picked (you can't practise winning). Shot accuracy is a lifetime average, so it can't be counted game by game; if it is
  your weakest stat the tile says so and uses the weakest stat it can count. If nothing is clearly weak, the tile says so and
  offers the stat furthest under typical only as an optional extra, and only if it really is under typical.
- **Counting.** Games that start after the plan does, in order, the same kind of games the report card uses (the same match
  modes, length window, no abandoned games). A match is counted once. Only the first ten count; later games are mentioned but
  not counted. New games are counted when you analyse again, because that is when they are saved.
- **Verdict.** The plan is met when the ten-game average, rounded the way it is shown, is at the target or better (at or under
  for deaths, at or over for the rest). The tile shows each game as met or missed, the running average, how many games met the
  target, and a plain sentence such as "7 of 10 games were at or under 6.1; the 10-game average was 6.4, so this plan is not
  met; the gap was 0.3." While the plan is running it also says whether the target is still open (and what the remaining
  games must average), already secured, or out of reach.
- **History.** Finished plans (met, not met, stopped early) are kept, newest first, ten at most. A plan dropped before any game
  was counted leaves no entry.
- **Your focus goal.** The Progress tab's goal is untouched. If you already have one on the same stat the tile says so.
- **Whose plan.** Plans are stored per person. On your own computer any analysed account can have one. On the public site you
  can only plan for the account you signed in with, and nobody else can read or change your plan.

Routes: `GET /api/plan/{account_id}`, `POST /api/plan` (account id, optional stat the page is showing, optional replace flag; any
other field is refused), `DELETE /api/plan/{account_id}`. Logic is in `app/practice.py`.

Limits: the plan is only as good as the report card behind it, which compares you with players on the same heroes at your rank;
ten games is a small sample, so a plan that is "not met" by a little may be luck, and one that is "met" by a little may be too.
Nothing here has been run against the live Deadlock API.
