# Sessions, your data, and storage safety

This is README text for the public site. On your own computer nothing here changes: Lodestar is still one person, one
database, no sign-in needed (Steam sign-in just adds your name and a "My stats" shortcut).

## Who is who on the public site

Set `LODESTAR_MODE=public` and every visitor gets a **session**: a cookie called `lodestar_session`, signed with
`LODESTAR_SECRET` (at least 32 random characters, kept secret). It says who the visitor is and when the cookie was made, and
nothing else; everything they saved is looked up on the server.

- **A visitor** who has not signed in is `anon:<random token>`. The first time they *change* something (save a player,
  start a goal) they get a cookie. Reading pages, and crawlers, never create sessions.
- **Someone signed in with Steam** is `steam:<account id>`. Signing in swaps the cookie, and whatever they saved as a visitor
  moves across. If the account already had the same thing, the more recently changed one stays and nothing is overwritten
  silently.

The cookie is HttpOnly (page scripts cannot read it), SameSite=Lax (another site cannot make the browser send it along with a
request it triggers), and Secure when `LODESTAR_PUBLIC_URL` is https. It lasts 30 days and is renewed the next time its owner
changes something. A cookie that was edited, signed with another secret, expired, or made for another purpose is simply "no
session". Signing out ends only that browser's session.

## Steam sign-in

The address Steam sends people back to is built from `LODESTAR_PUBLIC_URL`, never from the request, so it cannot be tricked into
sending Steam's answer somewhere else. The one-use `state` is signed and tied to the visitor's session, so it works only in the
browser that started the sign-in and only for ten minutes, and it needs no memory on the server (more than one worker is fine).
Steam still has to confirm the answer, which is what stops a replay.

## What belongs to whom

Saved players, goals, small settings and every feature's notes and plans carry an owner and are only read and written for the
person asking. Goals (and the saved match history behind them) are for **the account you signed in with**: on the public site
looking someone else up never saves or shows back their games. When the Deadlock API says a player opted out of tracking,
Lodestar deletes everything it saved about that account (games, snapshots, cached matches, goals, plans) on both the public site
and your computer.

Stream overlays have no cookie, so the public site's overlay address carries a key (`&key=...`) that only the signed-in owner of
that account is shown (Share tab). It is a signature of the account id and cannot be worked out for another account.
Search results leave out people's real names on the public site.

## Your data

"Your data" (in the footer and the account menu) lets anyone **download** everything stored for them as a file, or **delete** it
after a second, deliberate step. Deleting removes their rows from every table, including those added by features, and their
saved match history, and ends the session. On your own computer it is the whole database.

## Keeping storage small

- The database runs in write-ahead mode, so reads do not block writes; its folder is private to the user where the system allows.
- Visitors who never came back are forgotten with everything they saved after `LODESTAR_ANON_TTL_DAYS` days (default 30), checked
  each hour. At most `LODESTAR_MAX_OWNERS` (default 50,000) anonymous visitors are kept; the longest unseen go first.
- Each person keeps at most 200 small values and 200 saved players; each feature table keeps at most 5,000 rows per person
  (the newest survive). `LODESTAR_MAX_GAME_ROWS` (default 500,000) caps saved match history; accounts nobody signed in as go
  first, oldest games first.

## Upgrading from 4.6

An existing `coach.db` is upgraded in place the first time it is opened: saved players, goals and settings are kept as "your"
data. The upgrade is one transaction, so if it fails the old file is left exactly as it was.

## Honest limits

- Nothing here was run against the real Steam sign-in or the real Deadlock API, or in a real browser over https.
- It assumes one server process (the in-memory pieces are the rate limiter and call budget from the budget work; sign-in itself
  no longer needs memory).
- A signed cookie cannot be revoked before it expires; "Delete my data" ends the session in that browser, but a copy of the
  cookie elsewhere would simply start an empty one.
- Saved history for someone who signed in is kept until they delete it; there is no automatic expiry for signed-in people.
