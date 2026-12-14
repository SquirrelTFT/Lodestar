# Build check and build habits (README text)

**Where:** the **Build check** tile sits under Items on every match page, and **Build habits** is a tile in the **Coach** tab.

## Build check (one match)

For each item you bought, it shows when you bought it next to the time players at your rank typically buy it, as a
small line with two dots (typical, and you), a gap in plain words ("3 min 20 s later", "8 min earlier", "About typical")
and a one-line summary at the top ("3 of 5 items were bought 1 min 30 s or more later than typical. The biggest gap is
Fleetfoot, 23 min later."). Items are sorted by the biggest late gap first.

- **What "typical" is.** The API's item-stats data gives one average buy time per item across everyone at that rank who
  bought it, winners and losers together. Lodestar calls it "typical", never "winners". It looks at matches from the
  last 30 days at your rank and of about the same length as yours.
- **Too little data.** An item with fewer than 200 matches behind its average shows "Not enough data" and says how many
  matches there were. Nothing is guessed.
- **Late and early** means 90 seconds or more away from typical. Closer than that is "About typical".

## Build habits (your last games)

Looks at your last 12 normal matchmaking games (games you stayed in) and names a habit only when the evidence is there.
Each habit shows how many games it happened in, a one-line reason, up to three links to the games where it happened,
and a "How this is worked out" note with the exact rule.

- **Dying with a lot of souls unspent.** You died holding 1,500 or more souls you had not spent. Worked out from your net
  worth at the last souls reading before the death (within 150 seconds) minus the listed cost of the items you owned at
  that moment. It can only under-state the pile, and it is skipped for any death where an item cost or a purchase
  could not be read.
- **No Vitality item by minute 12.** In games that lasted past minute 12, you had bought no Vitality item (the API's
  own item category) by then.
- **No Vitality item in the final build.** You finished a game with at least 6 items and none were Vitality.

A habit needs at least 5 games where it could be checked and at least 3 games where it happened (or 25% of them,
whichever is more). Otherwise the tile says "nothing stands out yet" and shows the counts.

## What it costs

The audit reads at most 12 match records, at most 4 at a time, and keeps a small summary of each one in the local
database, so asking again costs no calls for games already read. Games that cannot be read are left out and counted
("2 games of the last 12 could not be read from the API"). The Build check costs at most one match record and one
item-stats request.

## Honest limits

- None of this has been seen against the real API. The match record (souls over time, item buy and sell times, death
  times) and the item-stats response are read defensively, and the exact fields they carry are assumptions taken from
  the SDK's schema. If a field is missing, the feature says what it could not check instead of guessing.
- Item categories (Weapon, Spirit, Vitality) come from the item list. If the list does not carry them, the Vitality
  habits say they cannot be checked.
- The cut-offs (1,500 souls, minute 12, 90 seconds, 6 items, 200 matches) are hand-picked constants at the top of
  `app/habits.py`, not tuned against real games.
