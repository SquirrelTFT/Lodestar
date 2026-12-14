# Going live: the checklist

Written for putting Lodestar online as a public website. Nothing here has been tried on a real host or against the live Deadlock
API, so treat each line as something to check, not something that is known to work. The list is ordered by what stops the most
damage first.

## 1. Before anyone else can reach it

1. **Run in public mode.** Set `LODESTAR_MODE=public`. The server then refuses to start unless the settings below are right, and it
   tells you every problem at once.
2. **Set the exact address.** `LODESTAR_PUBLIC_URL=https://your.address` (https only). The only host name the site answers to
   comes from this, and the Steam sign-in return address is built from it. Never set `LODESTAR_ALLOWED_HOSTS` to `*` (the server
   refuses to start if you do).
3. **Set a secret.** `LODESTAR_SECRET` must be 32 or more random characters; it signs the visitor cookie. Make one with
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Keep it out of the repository. Changing it signs everyone out.
4. **Decide where the data lives** (see section 3). On a free host it is wiped on every restart.
5. **Check the limits are on.** In public mode the per-visitor request limits and the site-wide budget for calls to the Deadlock
   API are the main protection against someone using up the API's allowance (or getting the site banned). Look at
   `docs/budget.md` for the settings and confirm the numbers suit the host.
6. **Tell the host who the proxies are** (section 4). Without it every visitor looks like one address to the limiter.
7. **Know the kill switch.** Setting `LODESTAR_READONLY=1` and restarting makes the site refuse everything that changes anything
   (saving, goals, sign-in, deleting) while pages and stats keep working. Use it if something is being abused. `/api/health` keeps
   answering so the host does not think the site is down.

## 2. Ask the Deadlock API's maintainers

The free API states no rate limit and no attribution rule that anyone found, and a public site sends far more traffic than one
person's computer. Send `docs/email-to-api-maintainers.md` (edit it first) and wait for an answer before you tell people about the
site. If they give you a key, set `DEADLOCK_API_KEY` and keep it secret: activity under it is your responsibility.

## 3. Where the data lives

Lodestar keeps a small SQLite file (`coach.db`) in `LODESTAR_DATA_DIR`. It holds each visitor's saved players, goals, plans and
notes, plus the finished games it has collected for signed-in visitors.

| Host | What happens to the file |
| --- | --- |
| Render, free plan | No disk. The file is wiped on every restart, redeploy and idle spin-down (about 15 minutes). Everyone starts empty each time. Fine for trying it out; not for real use. |
| Render, paid plan with a disk | Mount the disk at `/data` and set `LODESTAR_DATA_DIR=/data`. History survives. Back it up (download the file now and then). |
| Any host with a mounted volume | Same idea. Make sure the folder is writable by the container's user (user id 10001 in the Dockerfile). |

If you stay on a free host, say so on the site: people should not rely on notes or plans surviving.

## 4. Visitor addresses

The limiter counts requests per visitor address. Behind a platform's proxy the address your server sees is the proxy's, so you
must say which proxies to believe:

- `LODESTAR_TRUSTED_PROXIES`: the addresses or ranges of your host's proxies, comma separated.
- `FORWARDED_ALLOW_IPS`: the same list, for the web server itself.

Find the ranges in your host's documentation. **Never set either to `*`**: then anyone can send a made-up `X-Forwarded-For` and
look like a different visitor every time, which switches the limits off. If you leave both empty the site is safe but strict,
because everyone shares one allowance.

## 5. Check it from the outside, once it is up

- The page loads and the browser console shows no "Content Security Policy" errors.
- `https://your.address/api/health` answers; `/docs` and `/openapi.json` return 404.
- Sign in with Steam on a phone and on a computer, sign out, and sign in again.
- Open the site in a private window: you are a fresh visitor and see none of the first window's saved players.
- Use **Delete my data** and confirm it is empty afterwards.
- Look at `/privacy` and make sure it matches what you actually run.
- Set `LODESTAR_READONLY=1`, restart, and confirm saving fails politely and reading still works. Then turn it off again.

## 6. Do not publish until

- [ ] You have set `LODESTAR_MODE`, `LODESTAR_PUBLIC_URL` and `LODESTAR_SECRET`, and the server starts.
- [ ] Sessions are on: a visitor cannot read or change another visitor's goal, favourites, plans or notes.
- [ ] The per-visitor limits and the site-wide API budget are on, and proxies are configured (section 4).
- [ ] You have decided where the data lives and have told visitors honestly whether it survives.
- [ ] The Deadlock API's maintainers have answered about rate limits and a public site.
- [ ] You can turn on `LODESTAR_READONLY` and you have tried it.
- [ ] The privacy page matches what the site does, and **Delete my data** works.

## Known limits of this setup

- One worker only. Visitor sessions, limits and the sign-in handshake live in that one process.
- Dependencies are exact versions (`requirements.txt`, and `requirements.lock` for the image), but they are not hash-locked; a
  hijacked package at that exact version would still be installed. A hash lock is platform specific and was not made.
- The security headers and the policy were checked in Chromium against fake data. Other browsers and the live site were not.
- Nothing stops people from taking screenshots or drawing fake cards in their own browser. Cards shown by the site are computed
  on the visitor's own screen; do not treat a screenshot as proof.
