# Hero pool, patches and the "since you last opened" recap

These three small features share one set of routes (`app/routes/extras.py`). None of them writes anything on a GET.

## Hero pool (Coach tab)

Which heroes to keep playing, which to rest, and which to try, with the numbers behind every line.

- **Keep playing:** a hero you have played at least 10 times and win 3 or more points above what players at your rank win on that hero. Up to 3 are shown, best record first (a long record outranks a short lucky one).
- **Rest for now:** a hero you have played at least 12 times and win 6 or more points below what players at your rank win on it. It needs more games and a bigger gap than "keep" because telling someone to stop playing a hero on a few games is the worse mistake. Up to 2.
- **Worth a try:** a hero that players at your rank win with clearly more than half the time (at least 1,000 games on record, and the pessimistic win rate still above 50%) that you have played fewer than 5 times lately. Only heroes that can be played right now. A hero you lost every time over 3 or more games is never suggested. Up to 3.
- A line says "Clear gap" when even the pessimistic end of your win rate is on the same side of the typical win rate, and "A lean" otherwise, so a small sample is never presented as settled.
- It needs 20 counted games. Below that the tile says how many more it needs.
- The "typical" numbers are the rank baseline the report card already uses (the same API call, one extra baseline request, shared through the upstream cache).

Route: `GET /api/pool/{account_id}`. Rules live in `app/pool.py`, constants at its top.

## Patches (Coach tab, and markers on the Progress trend)

- Lists the patches since you last looked (or the latest three on a first visit), with a "New" tag, a link to the notes, and which of your heroes the text names.
- A hero is matched to a patch **by name**: the hero's name has to appear in the patch text as a whole word. Heroes whose names are ordinary words are matched more strictly. The tile says so, and reading the notes is still the real check.
- "Since this patch" shows your record in the games after the patch date once there are 5 or more of them, next to your record before it, and your record on the heroes the patch names.
- Patch dates are drawn as gold diamonds on the Progress tab's trend (hover or Tab to one to read its name). A patch before the first block of ten games or after the last has nowhere to go and is left off.
- The patch list comes from the API's patch feed (v1, then v2 if v1 is empty). It is cached for 30 minutes; a failed lookup is retried after a minute. If the feed cannot be read the tile says so and nothing else is affected.

Route: `GET /api/patches/{account_id}`. Parsing lives in `app/patches.py`.

## Since you last opened (top of the Overview)

A small tile showing what happened in the games you had not seen yet: games, wins, losses, win rate, your best hero of those games (only when it has 2 or more of them), and progress on your focus goal or practice plan if you have one.

- **A first visit** gets a plain line saying there is nothing to compare yet. Nothing is invented.
- **The visit is only remembered** when you press Dismiss or leave the page, never just by looking, so looking at it twice shows the same summary.
- The last-visit time is stored per person (`last_open:<account id>` in the per-person store, with the 120 most recent players kept). On the public site only the signed-in person's own account has a recap; anyone else's gets none.
- Route: `GET /api/recap/{account_id}` and `POST /api/recap/seen`.

## Limits, honestly

- None of this has been run against the live Deadlock API. The patch feed's field names are an assumption (the parser accepts several spellings and skips rows it cannot read). The hero-pool numbers use the same baseline and per-hero statistics the rest of Lodestar uses.
- Hero advice is measured only over the games the API still lists for you, which is a window, not your whole history.
- Patch matching is by name, so a patch that changes a hero without naming it is not flagged.
