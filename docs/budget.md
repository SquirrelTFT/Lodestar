# Keeping one visitor from costing too much (README section)

Lodestar asks the community Deadlock API for almost everything it shows. On your own computer that is a few calls
when you press Analyse. On a public website, one visitor with a script could make thousands, use up the allowance the
whole site shares, and slow the page down for everyone else. These limits stop that. Nothing here changes how the app
behaves on your own computer unless you ask it to: **local mode has no rate limits and no call budget.** Public mode
(`LODESTAR_MODE=public`) turns them on.

## What was fixed, in plain words

- **The "last 30 days" window moved every second.** Every request for the same page asked the API a slightly different
  question ("since 1,794,530,411", then "...412"), so the saved answers were never reused. The window now starts on the
  hour, so everyone asking the same thing in the same hour shares one answer. This also helps you on your own computer:
  pressing Analyse twice no longer asks for the rank baseline twice.
- **A visitor can only ask so fast.** Each visitor (by address) gets a steady allowance per kind of request. Going over it
  gets a plain message and a "try again in N seconds" header instead of work being done.
- **The whole site has a budget of calls to the Deadlock API.** When it is used up, visitors get the same "the Deadlock API
  is rate limiting requests right now" answer a real rate limit gives, with a wait time, until the budget refills.
  Answers served from saved results cost nothing, so a popular page does not eat the budget.
- **Heavy work no longer freezes the site.** The big computations (building a report, a hero page, grading a match, the
  death-map grids) run in a worker thread, at most two at a time, so one person analysing 500 matches does not stop
  everyone else's pages from loading.
- **The death map reads a bounded number of new matches per visit** (12; the next visit reads the next 12, matches already
  read are free), all visitors together share four match downloads at a time, and a match the API just failed to return is
  not asked for again for a minute.
- **Impossible inputs get a clear "no".** A 25-digit player id, an id of 0 or one above 4,294,967,295, or a huge hero id used
  to cause a server error in places; they now answer 422 ("unprocessable"). Name search strips control characters and needs at
  least **3** characters (it was 2).
- **The saved-answer cache has bounds.** The SDK's in-memory cache holds at most 500 answers; whole match records, which are
  large, live in their own list of 48 so a few of them cannot push out the many small, much-reused answers.

## What a visitor sees

| Situation | Answer | What the page shows |
| --- | --- | --- |
| Over their own allowance | 429, `Retry-After: N`, "That is a lot of requests from one place in a short time. Wait N seconds and try again." | "Slow down for a moment" with that message |
| The site's call budget is used up | 429, `Retry-After: N`, "The Deadlock API is rate limiting requests right now. Wait a minute and try again." | the same screen |
| A name search under 3 characters | 422, "Type at least 3 characters to search by name." | the search box already says so before asking |
| An impossible player or hero id | 422 | "Not found" style error |
| Death map for 30 games, 12 read so far | the map for the 12, "18 games could not be read: not read yet, to keep each request small; open the map again to read more" | the existing "could not be read" note |

## Settings (all optional)

| Variable | Default | Meaning |
| --- | --- | --- |
| `LODESTAR_RATE_HEAVY` | public 20, local off | per visitor, per minute: analysis, hero pages, match pages, death maps, compare and the other multi-call pages |
| `LODESTAR_RATE_SEARCH` | public 20, local off | per visitor, per minute: player name search |
| `LODESTAR_RATE_LIGHT` | public 120, local off | per visitor, per minute: everything else under `/api` (`/api/health` is never limited) |
| `LODESTAR_TRUSTED_PROXIES` | none | comma-separated addresses or ranges (such as `10.0.0.0/8`) of your reverse proxy. Only requests from these may say who the visitor is, via `X-Forwarded-For`; without this the header is ignored, because anyone could write anything in it |
| `LODESTAR_UPSTREAM_PER_MIN` | public 300, local off | calls per minute from the whole server to the Deadlock API (a full minute can be used at once) |
| `LODESTAR_CPU_JOBS` | 2 | heavy computations running at once |
| `LODESTAR_SDK_CACHE_ENTRIES` | 500 (100 to 5000) | saved answers kept in memory |
| `LODESTAR_SDK_CACHE_MATCHES` | 48 (8 to 400) | saved whole-match records kept in memory |

Setting a rate to `0` switches that limit off. A burst allowance is 40% of the per-minute number (20 a minute: 8 at once),
so a person clicking around never notices. **Behind a host's proxy you must set `LODESTAR_TRUSTED_PROXIES`**; otherwise every
visitor looks like the proxy's own address and they share one allowance.

## Numbers (measured with a counting stand-in for the Deadlock API, `tests/test_budget.py::measure`)

Calls the app makes to its data source for one visit, then the same visit four seconds later. Two calls with the same
arguments are the same question to the API's saved-answer cache.

| | before (v4.6) | after |
| --- | --- | --- |
| Analysis, first look | 7 calls | 7 calls |
| Analysis, same look 4 s later | 7 calls, **1** a question the cache had not seen | 7 calls, **0** new questions |
| Hero page, first look | 10 calls | 10 calls |
| Hero page, same look 4 s later | 10 calls, **3** new questions | 10 calls, **0** new questions |

So a repeat look went from 1 (analysis) or 3 (hero page) real requests to the Deadlock API to none, and the saved answers
now last an hour instead of never matching. With the real Deadlock API a hero page also looks up each popular or proven
build and its recount, so the first-look figure is larger there (an estimate of up to about 22 calls); the stand-in has no
edited builds. The calls themselves did not get fewer on a first look; what changed is that the second and later looks are
nearly free, and that the total any one visitor or the whole site can cost is now capped.

## Honest limits

- Nothing here has run against the real Deadlock API. The call budget counts requests where the SDK sends them
  (`SdkSource.attach_budget` reaches one level into the SDK's transport); if a future SDK version changes that, the app falls
  back to counting every call, which is stricter but safe, and the unit tests will say so.
- The rate limiter and the call budget live in one process's memory. Run **one worker** (or add a shared store); two workers
  each allow the full amount.
- The limiter cannot tell two people behind the same address apart (a school, a mobile carrier). The defaults are generous
  for one person and meant to stop scripts, not to ration.
- When the call budget is empty the app does not serve older saved answers instead of refusing; the SDK's own cache already
  serves anything still fresh, and the store keeps finished matches.
