# People tab: duos, nemeses and compare

README text for the lead to place under the Share/Matches area. Everything below is rule-based arithmetic on what the Deadlock API
returns; nothing is guessed and no player is ranked as "bad".

## Duos and opponents you have lost to

The **People** tab opens with two tiles for the player you are looking at.

**Your duos** lists up to five teammates you have played at least **5 games** with. For each one it shows your win rate with
them and your win rate in the games without them, counted from the same list of games so the two numbers describe the same
stretch of play, and a bar with a tick for the "without" rate. The gap is called *bigger than chance usually explains* only when
the 95% range (Wilson) of the "with them" win rate does not contain the "without" rate; otherwise the page says it could be
chance. Under **20 games** a row is labelled a small sample. Teammates in your saved list carry a tag with their group. A switch
chooses **Queued with me** (the API's "same party" filter, so Steam friends on your team) or **Anyone on my team**.

**Opponents you have lost to** lists up to three opponents you have faced at least **8 times** and beaten in **under 40%** of
those games, worded neutrally: "You have lost 9 of 12 games against X." It is a record, never a ranking of people.

Names come from your saved list, otherwise from one profile lookup per person (at most eight, kept for an hour). Without a
name the row shows "Player 12345" and an Analyse button.

## Compare

Pick a saved friend or pro and press Compare. The page grades both players the way their own report cards are graded (last 30 days,
25 to 45 minute games, against players at **their own rank**) and lays the two grade tables side by side, line by line, with the
win record last, then the heroes you both play. The line where one player is further above their own rank is highlighted. When
the two ranks differ the page says so: the same grade means the same distance above that player's own rank, not the same level
of play. A player who cannot be graded (private profile, rank unknown, too few games) is explained instead of left blank.

Cost: a first compare makes about 11 upstream calls (rank, history, hero stats and profile for each player, one baseline per rank
when the ranks differ, plus hero names and rank art once). The built card for each player is kept for ten minutes, so comparing
again, or comparing with a second player, only fetches what is new.

## Public mode

- Compare needs a Steam sign-in, compares only your own account, and only with a player you saved.
- Duos and opponents are shown only for your own account or a player you saved, never for a stranger.

## Honest limitations

- No mate-stats or enemy-stats response has been seen against the live API. Fields are read defensively and malformed rows are
  skipped. The "same party" filter and the `matches` lists are read from the SDK's schema.
- The "without them" record is limited to the games the match-history call returns; games the API has but the history does not
  show are left out of both sides.
- Opponent records come from the API's totals, not from your saved history.
