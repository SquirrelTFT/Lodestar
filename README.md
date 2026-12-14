# Lodestar

*Your guide to a higher rank.* A stats coach for Deadlock.

Search a player by name (or paste their id), get a visual dashboard of what to work on: recent games with hero portraits, win-rate and KDA
gauges, a short "work on this" list, and one tile per stat showing where you sit against your rank.

Version 4 adds the things that make it worth coming back to: **saved history with a focus goal and progress
tracking**, **win-condition and tilt insights**, a **User card** and a **report card for each hero** you can post, a **stream overlay** for OBS,
a **match page** with a souls graph, and **death maps**. They are described below.

Version 4.3 adds a short **intro** (the compass spins and zooms into its maroon centre, then the home page
appears), **Steam sign-in**, and **saved players** you can bookmark and group. Version 4.4 adds **search by
name**. They are described under "Intro, Steam sign-in and saved players" below. Version 4.5 grades **every player in
a match** (see "Matches: the match page") and makes the **win record** a graded line on the report cards.

Version 5.1 adds a **real installer**: one `LodestarSetup.exe` you double-click, with no Python, no command window
and no second download (see "Install it (the easy way)" and `docs/INSTALLER.md`).

Version 5 adds a **Coach** tab (a practice plan for your weakest stat, a pace curve, build habits, hero-pool advice and
patch notes), a **People** tab (duos and nemeses, head-to-head compare, notes and tags), a **since you last opened**
recap, **item timing** on the match page, Lodestar's **own window** with its own title bar, and a **public mode** with
the protection a website needs. They are described under "Coach and People" and "Putting it online" below, and in more
detail in the `docs` folder.

There is also a **Heroes** page: a grid of every hero's portrait. Click one for its stats at a chosen rank,
popular items by game stage, builds with a proven win record, and its best and worst matchups.

It compares your recent games with what players in your rank bracket average **on the same heroes and in
similarly long matches**, then ranks the gaps by size, importance and how much evidence backs them. It is
rule-based (no AI key needed) and uses only the free community [Deadlock API](https://deadlock-api.com).

## Install it (the easy way)

Download **LodestarSetup.exe**, double-click it, and click through. It installs for you alone (no "allow this app to make
changes" prompt), adds Lodestar to the Start menu and the desktop, and opens it. Nothing else to download, no Python,
no command window. Updating is the same: run the newer LodestarSetup.exe and your saved history carries over. To remove
it, use Windows Settings, Apps, Lodestar; it asks whether to keep your history.

Windows may show a blue **Windows protected your PC** page the first time, because the installer is not code-signed yet.
Choose **More info**, then **Run anyway**. `docs/INSTALLER.md` says why, what is checked before every release, and what
signing it would take. The installer is built on GitHub (see that file), not on anyone's laptop.

## Run it as an app from the project folder (Windows)

This is the older way, for people who want the source. Use the installer above if you just want the app.

1. Install Python 3.11 or newer from https://www.python.org/downloads/ if you don't have it. In its installer,
   tick **Add python.exe to PATH** before you click Install.
2. Unzip Lodestar somewhere you will keep it (not the Downloads folder if you tidy that out).
3. Double-click **Install Lodestar.bat**. It sets up a private Python folder inside the project, installs what
   Lodestar needs (a minute or two) and adds a **Lodestar** icon to your desktop and Start menu. Windows may warn
   that the file is from an unknown publisher; choose "More info" then "Run anyway".
4. Open Lodestar from the icon. It starts by itself and opens in its own window, with no address bar and no
   black console window. **Closing the window stops it**, so nothing keeps running in the background.

The window is Microsoft Edge (or Chrome if there is no Edge) in app mode, with a profile of its own, so it doesn't
touch your normal browser. If it can't open that window it opens your default browser and shows a small box;
click OK on that box when you are done to stop Lodestar. Starting Lodestar a second time just opens another window
on the copy that is already running. It uses http://127.0.0.1:8000 unless something else has that port, and then
the next free one. A copy from an **older download** that is still running (for example from a terminal you left
open) is not reused: the new one starts on the next port instead, so you always see the version you just
installed. The footer of every page says which version it is.

If something goes wrong, a message box says so and `lodestar.log` (next to your saved history, see below) has the
detail. To use a different Chromium browser, set the `LODESTAR_BROWSER` environment variable to its .exe path.

**To update**, unzip the new version and run its **Install Lodestar.bat**. The icons then point at the new
folder, and your saved history carries over. **To remove it**, delete the two Lodestar shortcuts and the folder.
Your history stays in `.deadlock-coach` in your user folder until you delete that too.

## Run it from a terminal

Needs Python 3.11 or newer. This is the way to go if you are changing the code.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

`python -m app.launcher` does what the desktop icon does (add `--no-window` to only run the server).

On Windows, use `python -m pip install -r requirements.txt` and `python -m uvicorn app.main:app` if `pip` or
`uvicorn` is not found.

Open http://127.0.0.1:8000 and type a Steam name (see "Find a player by name" below), or paste a player id.
Accepted id formats:

- a `steamcommunity.com/profiles/<number>` URL
- a SteamID64 (17 digits) or a `[U:1:123456]` id
- a Deadlock account id (the short number)

A custom `steamcommunity.com/id/<name>` link can't be turned into an id, so Lodestar searches for that name
instead and lets you pick the right player.

Optional: set `DEADLOCK_API_KEY` to raise your rate limits (the API hands out keys for free).

**Your history is stored on your computer**, in a small SQLite file at `~/.deadlock-coach/coach.db` (on Windows,
`C:\Users\<you>\.deadlock-coach\coach.db`). It is outside the project folder on purpose, so unpacking a newer
version of the app keeps it. The folder keeps its old name from before the app was called Lodestar, so history you
already saved is still there. Set `DEADLOCK_COACH_DB` to a file path to keep it somewhere else. If the file can't
be opened, the dashboard still works and the history tabs say so.

## Intro, Steam sign-in and saved players

### The intro

When Lodestar opens, the compass fades in, spins, and zooms until the maroon dot in its centre fills the screen,
which then fades into the home page. It takes about three seconds and plays **once per window**: reloading the
page or moving between tabs doesn't replay it, and opening Lodestar again does. Click, tap or press any key to
skip it.

- **In the Lodestar window it always plays**, even if Windows has animation effects switched off (that setting
  makes the browser report "reduce motion", and many PCs have it off without their owner knowing). The window
  opens on `/?splash=1`, and the page removes that from the address again so a reload doesn't replay it.
- **In an ordinary browser tab** it follows your system's reduce-motion setting and is skipped if that is on.
  Add `?splash=0` to the address to skip it, or `?splash=1` to force it.
- **To watch it again**, use "Replay the intro" in the page footer.

The code is `app/static/splash.js`, with the decision in the first script in `app/static/index.html`.

### Updates show up straight away

The pages, scripts and stylesheets are served with `Cache-Control: no-cache`, so the window checks for a newer file
every time (an unchanged one costs a short "not modified" reply) instead of showing a saved copy from before an
update.

### Steam sign-in

**Sign in with Steam** (top right, and on the home page) lets Lodestar know which account is yours. After that
the home page offers **Analyse my games**, the account menu has **My stats**, and your own profile card carries a
**You** tag.

- Sign-in uses Steam's own sign-in page (OpenID). **Lodestar never sees your Steam password.** Steam only tells
  it which account you are, and the server checks that answer with Steam before believing it. Forged or replayed
  answers are refused (`app/steamauth.py`, tested in `tests/test_steamauth.py`).
- It proves who you are and nothing more. It does **not** unlock extra Deadlock data: the stats come from the same
  public API as before, so signing in is a convenience, not a way to see more.
- In the Lodestar window, Steam opens in your normal browser (the window has no address bar to sign in with). Finish
  there, then come back to the Lodestar window; it notices on its own. **Cancel** stops waiting.
- Who you are signed in as is kept in the same history file as everything else, so it survives restarts. **Sign
  out** is in the account menu. One account per installation: Lodestar is a single-user app that runs on your
  computer.

### Saved players

Click the bookmark on any player's card to save them. Pick a group, **Friend**, **Pro player** or **Other**, and
optionally a nickname ("Mira", "my duo"). The **Saved** tab lists everyone you saved, grouped and filterable, with
when you last analysed them; click a card to open that player, or the sliders icon to edit or remove them. Up to
200 players can be saved. Names and pictures refresh each time you analyse the player. Saved players are kept in
your history file on your computer.

To save someone without analysing them first, use the search box at the top of the Saved page (below).

### Find a player by name

Type a Steam name into the search box at the top (or the one on the Saved page) and the closest matches appear
underneath after a short pause, best guess first: picture, name, real name and country if their profile shows
them, rank, and how many games they played in the last 30 days. Arrow keys and Enter work, and so does clicking.

- **In the top box**, choosing a match analyses that player. Press Analyse again later to refresh the same player.
- **On the Saved page**, choosing a match opens the save window (group and nickname). Matches you have already
  saved are tagged **Saved**, and your own account is tagged **You**.
- Matches are ranked by how similar the name is, with a nudge toward players who play a lot. The Deadlock API's
  search leaves out players with almost no games in the last 30 days by default. If someone you know is missing
  (a pro on a break, say), press **Include players with no recent games**.
- Pasting an id or a profile link into the Saved page's box looks that player up directly.
- Searches are kept for a minute, so retyping a name doesn't ask the API again. A name needs at least 3 characters.

### Protection against other websites

Lodestar only answers requests addressed to `127.0.0.1`, `localhost` or `[::1]`. A web page you have open in another
tab can still send requests to your own computer, so Lodestar also:

- refuses any `/api` request the browser marks as coming from another website (reads as well as changes), and any
  change sent with a foreign `Origin`;
- sends browser security headers on every page, including a content policy that only lets the page run its own scripts
  and only lets Lodestar itself frame it (OBS loads the overlay directly, so it is not affected);
- switches off the automatic API documentation pages;
- uses exact, tested versions of the packages it installs, so a hijacked newer release is not pulled in;
- only reuses an already-running copy of itself that belongs to your own Windows user.

What this does and does not protect is explained in `docs/guard.md`.

## The tabs

Overview, Insights, Progress, Coach, Matches, Death map, Your heroes, People and Share work from the same player.
**Saved** (top bar) is your list of bookmarked players.

### Coach: what to work on next

- **Practice plan** (`docs/plan.md`): picks your weakest graded stat from the report card, shows what you average against
  what your rank averages, and sets a 10-game plan to reach the typical value. Per-game dots show each game met or
  missed, and the verdict after 10 games says plainly by how much. Your focus goal is left alone.
- **Pace** (`docs/pace.md`): your souls through the match against your rank's, with one sentence about where you start
  to fall behind, and the working underneath. It says "not enough games" instead of guessing.
- **Build habits** (`docs/habits.md`): across your last 12 matches, whether you often die holding lots of unspent
  souls or never get a defensive item. A habit is shown only when it clears a stated bar. The match page also gets a
  **Build check**: when you bought each item against the typical buy time at your rank.
- **Hero pool and patches** (`docs/extras.md`): heroes to keep, rest or try with the numbers behind each; patches since
  your last visit with your heroes flagged and markers on the Progress trend.

### People: friends, rivals and notes

- **Duos and nemeses** (`docs/people.md`): your win rate with each frequent teammate against without them, and the
  opponents you have lost to most. Small samples are labelled.
- **Compare**: you against a saved player in the same grade table, each against their own rank.
- **Notes and tags** (`docs/notes.md`): tags and a short note on any match or player, and "what your tags say": your
  win rate in the games you tagged "tilted", for example. Win or loss is always taken from saved games, never from
  what the page sends.
- **Since you last opened**: a short recap at the top of Overview, saved only when you dismiss it.

### Progress: saved history and a focus goal

Every time you analyse a player, the games the API returned are saved. The API only lists recent games, so over
time your saved history grows past it. Progress uses that history in three ways:

- **Pick one thing to work on** (for example "fewer deaths") and a number of games (3 to 50, default 10). The app
  remembers your average for that stat over your last 50 qualifying games, then counts every game you play
  **after** that moment. When the games are done it tells you how much the average changed, and whether the
  change is big enough to be unlikely luck (a z-score of about 1.64 against your own game-to-game swings). A
  change under 5% either way is reported as no change. At least 8 saved games are needed to start a goal.
- **A trend line** of any stat in blocks of ten games, with a table view for screen readers.
- **Gaps** that are closing or steady between your analyses. Baselines move with each patch, so each analysis is
  saved as it was.

Accuracy is a lifetime average in the API, not a per-game number, so it can't be tracked as a goal.
Press "Analyse" again after you play to pull in new games.

### Insights: win conditions and tilt

Needs at least 20 qualifying games. Each insight compares the win rate of two groups of games, and it is shown
only when the gap is at least 10 points and unlikely to be luck. Searches that try several cut-offs (how many
deaths, how long the match was) must clear a stricter bar, because picking the best cut-off flatters the result.

- **Win conditions:** a cut-off in deaths, in kills plus assists, and in match length that lines up with winning,
  for example "you win 69% of games when you die 7 times or fewer".
- **Tilt and timing:** what happens after a loss, after two losses in a row, from the fourth game of a sitting
  onward, and at which time of day you win most (that one needs a 15 point gap). A sitting ends after a 45
  minute break.
- **This sitting:** the record, streak and kills, deaths and assists of the games you have just played (shown only
  if the last game finished within 3 hours).

If nothing clears the bar, the tab says so rather than inventing a pattern. These are patterns in your own
history, not proof of cause: you may die more in games that were already going badly.

### Share: User card, hero report cards and stream overlay

Both cards are pictures with a grade for each stat against your rank, drawn in the browser and saved as a PNG
(2400 by 1260). Nothing is uploaded.

- **User card:** your overall play across all the games analysed, against what players at your rank average on
  the same heroes.
- **Hero report card:** the same grades for one hero at a time, against players at your rank **on that hero**.
  Pick the hero from the row of portraits (most played first, up to 12). A hero needs at least 5 games in the
  analysed window to get a card. With fewer than 15 games the card says it is a small sample, and stats without
  enough evidence show "No clear gap" and a neutral C instead of a real grade. Shot accuracy uses your lifetime average on that hero,
  so it needs at least 30 lifetime matches on the hero to be graded.
- **How the grades work:** A is 15% better than typical or more, B is 8% to 15% better, C is within 8% either
  way, D is 8% to 20% worse, F is worse than that. A C is what an average player at your rank gets. A stat with
  too few games gets no grade, and the overall grade needs at least three graded stats.
- **The win record counts for more.** Your win rate used to be shown on the cards but not graded. It is now a
  graded line ("Win record") on the user card and on every hero card, on the same scale as the skills, against the
  typical win rate for your rank on the same heroes. It counts for **a quarter of the overall grade** (the graded
  skills share the other three quarters), so a strong record against a poor one is worth a full letter. It needs
  **20 or more games** (on that hero, for a hero card): below that, or when the gap is no bigger than luck, it shows
  "No clear gap" and a C. It never appears as a strength or a weakness, because "win more" is not something to
  practise. The weights are `RESULT_SHARE` and `MIN_RECORD_GAMES` at the top of `app/reportcard.py`.
- **How your grade adds up.** Under each card is a table of every line of the grade, so you can see where it comes
  from. The overall grade is an average of points (A is 4, B is 3, C is 2, D is 1, F is 0). Each line shows its
  **weight** (its share of the overall grade: the win record's quarter, the rest split equally between the graded
  skills) and its **effect**, which is its weight times how far its points sit above or below 2, the points of a
  typical C. The effects add up to the overall points minus 2, so the most negative one is what weighs the grade
  down most. The table is sorted with the heaviest drag first, and above it three plain sentences say:
  - **the biggest drag**, with what it costs and **what the overall grade would be if that line were typical**
    (for example "As an F it counts for 11% of the grade and takes 0.21 points off. At a typical C the grade would
    still be a C");
  - **the biggest lift**;
  - **how far the next letter is**, and which single lines would get you there with one letter better.
  Lines with no grade (too few games) are listed as "Not counted". A gap too small to tell from luck is graded as
  a typical C and shows "No clear gap", so it neither helps nor hurts. The working is calculated on the server
  (`weigh` in `app/reportcard.py`); the page only words it (`app/static/features/gradework.js`).
- **Stream overlay:** copy the address into an OBS or Streamlabs **Browser source**, set the size to **460 by 520**
  and keep Lodestar running on the same computer (leave its window open; minimised is fine). The background is transparent. It shows this sitting's record,
  your streak and your active goal, and refreshes by itself about once a minute. Add `?goal=0` to hide the goal
  or `&scale=1.35` for a larger card, for example `http://127.0.0.1:8000/overlay?player=22202&goal=0`.
  If the connection drops it keeps the last numbers on screen and shows "Reconnecting".

### Matches: the match page

Click a game in the Matches tab. The match page shows your souls against your teammates' and the enemy team's
average over time with your deaths marked, which team was ahead and by how much, what you bought and when
(with sells), and both scoreboards. If the API did not record souls over time for that match, or does not say when
you died, the page says so and leaves out the graph or markers. Very recent games can take a while to appear in
the API.

**Match grades.** The top of the page is a **Match grade** tile that grades **all 12 players**, you included.

- **Yardstick:** players of the lobby's own average rank (taken from the match record), on the hero each player
  actually played, in matches of about the same length (a 15 minute window around the match, because longer games
  mean more of everything), from the last 30 days. If the match record doesn't say what rank the lobby was, your
  rank is used and the page says so. The comparison comes from one extra baseline request per match, and the
  grades are saved with the match, so they don't move around when you look again later.
- **Your grade shows its working,** the same way the report cards do: your letter and points, three sentences
  (the biggest drag, the biggest lift, how far the next letter is) and a table of every line with its weight and
  effect. In a match the result counts for a quarter, so a loss can be the biggest drag, and the page then says
  that a result can't be practised and points you at the skills.
- **Six skills:** deaths, final souls, last hits, kills, assists and denies. Each gets a letter, and **the result
  counts for a quarter** of the overall letter (a win and a loss are worth about one letter apart). Shot accuracy
  isn't in match records, so it isn't graded here.
- **Wider lines than the report cards.** One match swings much more than an average over many, so the cut-offs are
  stretched (deaths, kills, assists and denies by three times, souls and last hits by two). Even a strong player
  will see the odd D. These widths are hand-picked, not fitted to real data, and sit in `SKILLS` in
  `app/matchgrade.py`.
- **When there is no grade:** a player who left early is not graded, and neither is a hero with too little data at
  that rank (the row says so). If the lobby has no rank and yours is unknown, or the API can't be reached, the
  tile says why and the rest of the page still works. A failed lookup isn't saved, so the next visit tries again.

### Death map

Two pictures on the map, brighter meaning more deaths:

- **Players at your rank** (blue) loads by itself. It comes from the API's kill-death statistics, a 128 by 128
  grid of deaths from the last 30 days at your rank.
- **Your deaths** (gold) is on request: choose a hero if you like and 10, 20 or 30 of your latest saved games, then
  press "Show my deaths". Each game is one request to the API, a few at a time, and results are remembered.

Each picture is scaled to itself, so compare where the bright areas are, not how bright they are. "See it as a
table" gives the share of deaths in each ninth of the picture. Each map has a "Flip up and down" box, remembered
in your browser.

**Please read the limits:** this part could not be tested against the live API.

- The API describes the rank grid but not how its cells line up with the map picture. We assume the grid covers
  the whole picture with the top at the top. If a map looks mirrored, use Flip up and down, and tell me so the
  default can be fixed.
- The API does not document the layout of the position data inside a single match record. The reader in
  `app/heatmap.py` looks in the places the docs hint at (`match_paths`, per player slot, with `x_pos`, `y_pos`,
  `health` and the map bounds) and takes the spot where your health reached zero. If a match isn't in that shape,
  it is skipped and the page tells you how many were skipped, why, and which field names the API did send.
  Send those names and the reader can be adjusted.
- When a match has no recorded death times, deaths are taken from drops in health, and the page says so. A revive
  can look like a death there.

## The Lodestar window

On Windows Lodestar can open in its own window with its own title bar and minimize, maximize and close buttons instead
of the standard Edge bar. It needs one optional extra package (`pywebview`, in `requirements-shell.txt`). The installer
tries to add it and carries on if it cannot. If the package, WebView2 or the window itself fails, Lodestar opens the
same app window as before. `LODESTAR_SHELL=0` forces the standard window and `LODESTAR_SHELL=1` forces the new one.
`docs/shell.md` lists what could not be confirmed without Windows (resizing, the taskbar icon, display scaling).

## Putting it online (public mode)

Set `LODESTAR_MODE=public` and the same code runs as a website: every visitor gets a signed session cookie and their
own saved players, goals, plans and notes; goals and saved history are kept only for the account you signed in with;
the Steam sign-in return address comes from `LODESTAR_PUBLIC_URL`; each visitor and the whole site have request
and Deadlock API call budgets; and Lodestar refuses to start unless the public address is https, the secret is long
enough and no wildcard host is allowed. Visitors can download or delete everything stored about them from the
**Your data** dialog, a player who opts out at the Deadlock API is removed, and `/privacy` says all of this in plain
words. `LODESTAR_READONLY=1` is a kill switch. Files for deploying: `Dockerfile`, `render.yaml`, `.env.example`.

Read `docs/LAUNCH.md` first: it is the checklist, in order, and ends with what must be done before you publish.
Free hosts such as Render wipe the database on every restart, so on one of those everyone's saved data is lost each
time; a small paid disk fixes that. `docs/email-to-api-maintainers.md` is a draft email to ask the Deadlock API's
maintainers about limits before you launch. More detail: `docs/guard.md`, `docs/sessions.md`, `docs/budget.md`.

## Reading the dashboard

- **Gold is you. Blue is "typical at this rank on the same heroes".** On every bar, the blue tick is typical
  and the gold dot is you. A dot to the right of the tick is better, to the left is worse (for deaths too:
  fewer deaths moves the dot right).
- **Green and red only ever mean better or worse than typical.**
- **Work on this** lists up to three gaps in priority order. Tap one to read the advice.
- **My rank / One rank up** switches the comparison bracket. **Filters** changes how many games, the match-length
  window, the baseline window, or forces a rank (useful if the player's rank is unknown).
- The **Your heroes** tab shows each hero with 5+ analysed games (click one to open its hero page). The Matches
  tab lists the most recent 30.

## The Heroes pages

Open **Heroes** in the top bar (or `http://127.0.0.1:8000/#/heroes`). Filter by name or by type
(Assassin, Brawler, Marksman, Mystic) and click a portrait.

A hero page shows:

- **Win rate, KDA and pick rate** at the chosen rank, plus the same seven per-match stats as the dashboard.
  Here the bars compare the hero with the *average hero* at that rank, and never say good or bad: a tank is
  meant to die less and a marksman to hit more.
- **My rank / All ranks.** Once you have analysed a player the page defaults to their rank. Before that it
  shows all ranks.
- **Your games**, when a player has been analysed: their win rate on this hero against the typical one.
- **Popular items** by early, mid and late game, with pick rate and win rate.
- **Builds**, with a **Proven / Most popular** switch. Nothing is generated: every build was made by a player.
  - **Proven**: real player builds that have a win record behind them, drawn as item icons. A build shows
    only if it has **at least 1,000 recorded games, a win rate of 50% or more, and at least 20 different players**.
    They are ranked by a confidence-adjusted win rate, so 56% over 20,000 games outranks 58% over 1,000. A build is
    never put here for being popular or favourited. If none qualifies, the tile says so and, when a rank is
    selected, offers All ranks.
  - **Most popular**: the builds players run most, ranked by **games on record** (needs **300+ games from 20+
    different players**, so one person grinding can't top it), whatever their win rate. Each one says plainly
    whether it is also proven or, if not, what it misses (win rate under 50%, under 1,000 games). Played a lot is not
    the same as winning, so this view always shows the win rate next to the number of games.
    The page opens on Proven, or on Most popular when nothing is proven yet.
- **Strong against / Struggles against**: the matchups with the most reliable edge, ranked by a confidence
  bound so a 60% win rate over 60 games doesn't outrank 55% over 3,000.

Any section the API can't supply shows a dashed "nothing to show yet" tile instead of breaking the page.

**Written guides:** the Deadlock API has no endpoint for written guides, so there are none here. The hero page
covers the same ground with the hero's role and playstyle text, popular items, proven builds and matchups.

## Look and feel

Everything the page needs is in `app/static/` (`index.html`, `app.css`, `app.js`, plus two bundled open-licence
fonts in `fonts/`). It works offline apart from the API calls, and uses no build step or external CDN.
The palette is deep navy surfaces, maroon for structure (the header band, active tabs and toggles) and gold
for accents. Every colour is a variable at the top of `app.css`.

Hero portraits, item icons, the Steam avatar and rank badges are loaded from the Deadlock API and Steam. If one
fails to load, a lettered tile takes its place. If hero portraits look badly cropped or are the wrong art, change
the order of `HERO_ART_FIELDS` in `app/heroes.py` (item art is `ITEM_ART_FIELDS`), or adjust `object-position` on
`.portrait.sq img` in `app.css`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

About 1,500 tests, including one that checks every script on the page only uses element ids and icons that exist.

The tests run offline against fixtures shaped like the real API rows. Steam is replaced by a stand-in in the
sign-in tests, which cover forged, replayed, cancelled and expired sign-ins. `tests/test_source.py` also checks that the
paths and query parameters we send exist in the OpenAPI-generated types that ship with `deadlock-sdk`.

## How the analysis works

1. Keep your recent unranked/ranked normal-mode games that fall inside the match-length window (default 25 to 45
   minutes) and that you did not abandon.
2. Fetch per-hero averages for players in the chosen rank bracket (`/v1/analytics/hero-stats`, same window,
   last 30 days). Heroes with fewer than 200 baseline matches are ignored.
3. Pair every game with its own hero's baseline, so your hero mix is already accounted for.
4. For each metric (deaths, final souls, last hits, kills, assists, denies, shot accuracy) work out the gap, and
   a z-score from your own game-to-game variation to label the evidence strong, moderate or weak.
5. Rank gaps by `size x metric importance x evidence`. The top three become "Work on this first".

Shot accuracy comes from your lifetime per-hero stats, so it is not limited to the recent-games window.

## How builds are chosen

The API records, for every community build a player had loaded when a match started, whether that player won
(`/v1/analytics/hero-build-stats`). The thresholds live at the top of `app/heroes.py`
(`MIN_BUILD_MATCHES`, `MIN_BUILD_WIN_RATE`, `MIN_BUILD_PLAYERS`) if you want them stricter or looser. The popular view
has its own bar (`MIN_POPULAR_MATCHES`, and the same player minimum), and uses the same records, so everything below
applies to both views.

- Only ranked and unranked matches count, never bot games, and the record follows the page's rank and 30-day
  window, so it can change when you switch between All ranks and your rank.
- If an author edits a build inside the window, its record is recounted from the edit onward, so a win rate is
  never credited to items the players didn't have.
- The record is for players who *started* the match with the build selected. They may have changed items during
  the game. At 1,000 games the win rate still wobbles by about 3 points either way, so treat 50 to 55% as
  "holds up", not as proof one build beats another.
- Only matches the API has a processed replay for record a build, so some builds show fewer games than were
  really played.

## Honest limitations

- **Not yet run against the live API.** It was built and tested where the API was unreachable. The first live
  run is the real test. Things most likely to need a tweak: the death map (see above), the scale of the `accuracy` field (the code accepts
  both 0.37 and 37), which players the API has match history for, which hero art field crops best, whether
  the popular-item percentages arrive as 0 to 100 or 0 to 1 (both are handled), and whether builds'
  `ability_id` values resolve to items (a build that doesn't resolve can't be drawn, so it is left out and counted).
- **Name search has not been run against the live Deadlock API.** It uses the player-search endpoint that the
  API's own published description lists, with the parameters that description gives, but the fields it returns and
  how well it ranks names are untested here. If it misbehaves, pasting an id still works.
- **Popular builds have not been run against the live API.** They use the same build records as the proven ones, which
  were not seen here either, and cost a few extra build lookups per hero page.
- **None of the Version 5 data features have been run against the live API.** The pace curve, item timing, duos and
  nemeses, patch notes and hero pool read endpoints the SDK describes but whose real answers were never seen here.
  Each parses defensively and says what it could not read, and `docs/*.md` lists the assumptions per feature.
- **The custom window has not been run on Windows.** If it cannot start, Lodestar opens the normal window (see
  "The Lodestar window").
- **Public mode has not been run on a real host.** `docs/LAUNCH.md` lists what must be true before you publish.
- **Match grades have not been run against the live API.** They rely on the match record's rank fields and on
  the baseline request for each rank, hero and match length, none of which was seen here. Mixed-rank lobbies are
  graded against their average, and players on rarely played heroes may come back without a grade.
- **Steam sign-in has not been run against the real Steam.** It follows Steam's published OpenID 2.0 flow and is
  tested against a stand-in, so the first real sign-in is the true test. If it fails, the page says why. The
  Windows installer, shortcut and app window were likewise written and tested without a Windows machine.
- The API only knows games it has ingested, so a new or low-activity player can have thin data. Players can
  help by running the API project's open-source ingest tool.
- Averages are not targets. Treat gaps as places to look, not verdicts.
- Deadlock is still being patched. Baselines use the last 30 days, so a big patch can skew them for a while.

## Ideas for next steps

- Replay analysis for positioning, movement and aim, using a demo parser such as
  [Boon](https://github.com/pnxenopoulos/boon) (Python bindings, per-tick positions and damage).
- A Claude-written coaching summary on top of the metrics (needs an Anthropic API key).
- Compare a player's item choices against a hero's popular items.

## Name and logo

The mark is a compass star: eight faceted gold points on a navy tile, with a maroon centre. The files are in
`app/static/brand/`: `mark.svg` (the star alone), `logo.svg` and `avatar.svg` (on the tile), PNG icons for the
browser tab and home screen, `avatar-1024.png` for a YouTube or social avatar, and `lockup.png` (mark, name and
tagline). The name is set in one place, `BRAND_NAME` at the top of `app/static/app.js`.

## Fonts

Big Shoulders Display and Figtree, both under the SIL Open Font License 1.1. Licence texts sit next to the font
files in `app/static/fonts/`.

## Credit

All data comes from the community-run [Deadlock API](https://deadlock-api.com). It is not affiliated with or
endorsed by Valve. Deadlock is a trademark of Valve Corporation.
