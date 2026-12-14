## Notes and tags

Add tags and a short note to any game, or to a player, and Lodestar tells you what your tags say about how you play.

**On a match page** there is a "Your notes" tile under the match header. Pick from ten tags (tilted, bad lane, good lane,
bad team, good team, new hero, warm up, tired, smurf, great game) or add up to three of your own, then write up to 500
characters. A note is saved for the player whose side of the game you were looking at, so the same game can carry a different
note when you open it from a friend's page.

**In the People tab** the Notes section has three tiles:

- **What your tags say.** For each tag that is on at least five of a player's saved games, it shows how many of those games
  were lost and how that compares with all of the player's games: "tilted: lost 7 of 9, you lose 48% overall". Whether a game
  was won or lost comes from the history Lodestar saved, never from the note, so a tag can't be made to say something that
  did not happen. With fewer than 20 tagged games the page says it may be chance and shows the range the real loss rate could be
  in (a 95% Wilson interval, for example "anywhere from 45% to 94%"). With 20 or more games, a loss rate 10 points or more away
  from the overall one is called out as "clearly more" or "clearly less". Only normal matchmaking games that were not abandoned
  count, and a game with several tags counts once under each of them.
- **Notes about players.** A note and tags about a player: the one on screen or anyone you saved with the bookmark on their
  card. Saving someone first is how you write about a person you just met.
- **Your latest notes.** The most recent eight, with a button for up to fifty. Match notes link back to the match.

**Private and capped.** Notes belong to the person who wrote them. Nobody else can read, change or delete them, and they are
removed with the rest of a person's data when "delete my data" is used. At most 2,000 notes per person; when you reach that,
Lodestar asks you to remove some instead of dropping old ones. Notes are plain text: control and invisible characters are
dropped, runs of whitespace become one space, and the page only ever shows them as text.

**Honest limits.**

- On the public site the history needed to judge tagged games is kept only for the signed-in player, so "what your tags say"
  works for your own account; for anyone else the tile says so.
- Tags are your own labels, so the analysis shows association, not cause. "Tilted" may be the result of losing as much as the
  cause.
- The rules, the 5 and 20 game thresholds and the 10 point gap are choices made for this app, not taken from any source.
- The page was checked against fixtures and fake data in a browser at desktop and phone widths; it has not been run against the
  live Deadlock API.
