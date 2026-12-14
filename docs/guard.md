# What is locked down, and why

This is the text for the README's security section. It is written for the person running Lodestar, not for a developer.

## On your own computer

The Windows app only ever listens on your own computer, so nobody on your network can reach it. The risk that remained was
other websites open in your browser: a page can ask your browser to fetch `http://127.0.0.1:8000/...`, and before this version
Lodestar would obey. It could not read the answers, but it could make Lodestar spend your Deadlock API allowance and fill its
database. Now:

- **Requests that another website caused are refused**, including plain image tags. The browser tells Lodestar where a request
  came from; anything from another site (or another page on a different port) gets a "403". Lodestar's own pages, an address you
  typed, and the OBS stream overlay are unaffected.
- **Every page carries browser safety rules** (a Content-Security-Policy). Only Lodestar's own scripts can run on its pages,
  nothing is loaded from other sites except pictures, no other site can put Lodestar in a frame (so nobody can trick a click on
  "Sign out" or "End goal"), and no page can ask for your camera, microphone or location. The intro's tiny start-up script moved
  into its own file, `gate.js`, so the strict script rule could be kept.
- **The interactive API pages (`/docs`, `/openapi.json`) are off.** They are for developers and pulled code from the internet.
- **Install packages are pinned** to the exact versions Lodestar was tested with, instead of "whatever is newest today". The
  newest FastAPI needs **Python 3.11**, so the installer now asks for 3.11 or newer (3.10 reaches the end of its life in 2026).
- **Two Windows users on one computer no longer meet.** Every account on a PC shares the same local addresses, so a second
  person's Lodestar could find the first person's running copy and open it, showing their saved players. Each copy now reports a
  short fingerprint of its own data folder, and Lodestar only reuses a running copy with the same fingerprint. The fingerprint is a
  hash; it does not reveal the folder's name.

## On the public website

- **It refuses to start in an unsafe setup**: it needs an https address, a long secret, and no wildcard host name. All problems are
  listed at once.
- **It answers only to its own address**, taken from the public address you set. The hosting platform's health check is the one
  exception and only for `/api/health`.
- **`/api` answers are marked "do not index"**, sign-in answers are never cached, and `/robots.txt` keeps search engines away from
  `/api`, `/overlay` and the sign-in pages.
- **A read-only switch** (`LODESTAR_READONLY=1`) refuses everything that changes anything, for emergencies.
- **A privacy page** at `/privacy` says what is kept and how to delete it, in plain words. It is linked from every page's footer.
- **Deploy files** (`Dockerfile`, `render.yaml`, `.env.example`) set it up with one unprivileged worker and no trust in forwarded
  addresses by default. `docs/LAUNCH.md` is the go-live checklist.

Per-visitor sessions, request limits and the budget for calls to the Deadlock API are separate pieces; see their own sections.

## Honest limits

- The browser rules were tested in Chromium (the engine Edge and Chrome use) against made-up data: every tab, the hero page, the
  match page, the overlay and its preview frame, with no violations. Firefox, Safari, the live Deadlock API, real Steam sign-in and
  a real host were not tried.
- Pinned packages are exact versions, not hash-checked, so a hijacked package at that exact version would still install.
- The cross-site rule relies on the browser sending its origin hints. Every current browser does, and an old one that does not
  falls back to the earlier checks (host name and, for changes, origin).
- Free hosts wipe the database on every restart. That is a hosting fact, not something Lodestar can fix.
- If someone on your own computer can run programs as you, none of this matters; it protects against websites and the network.
