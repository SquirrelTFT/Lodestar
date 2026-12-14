# Draft email to the Deadlock API maintainers

Not sent. Edit the brackets, then send it yourself to **info@deadlock-api.com**.

---

**Subject:** Question about running a public site on the Deadlock API

Hi,

I'm building Lodestar, a free stats site for Deadlock players. It looks up a player's recent matches and hero stats from the
Deadlock API and shows what they should work on next, with a grade for each stat and a plain explanation of how it was worked
out. It has so far only run on my own computer, and I'd like to put it online for other players. Before I do, I'd like to be a
good neighbour. Could you tell me:

1. **Rate limits.** What is the limit for the free API, per address and overall? The site makes about [10 to 20] calls to open a
   hero page and [7] to analyse a player. I cache answers and I'm putting a ceiling on how many calls the whole site can make per
   minute. What ceiling would you be comfortable with? Is there a key or a higher tier I should use for a public site?
2. **Whether a public site is welcome**, and anything you'd rather it did not do (for example searching by name as people type,
   or looking up many players at once).
3. **Attribution.** How would you like the API to be credited? The site currently says "Data from the community Deadlock API" with
   a link to deadlock-api.com.
4. **Opt-outs.** When a player has opted out, what does the API return, and how should a site tell the difference between
   "no data yet" and "opted out"? I want to delete anything I saved about a player as soon as they opt out, so what I can rely on
   matters.
5. **Anything I should know** about stability, breaking changes, or endpoints I should avoid (the lane endpoints are marked as
   subject to change, so I'm treating those as optional).

What the site stores: each visitor's own saved players, goals and notes, plus the finished games of players who sign in with
Steam, kept so progress can be shown. It does not sell or share anything, shows no ads and has no tracking scripts. There is a
button to delete all of it.

Thank you for the API; it's what makes this possible.

[Your name]
[A link to the site, once it exists, or a short description]
