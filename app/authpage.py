"""The small page Steam sends you back to when you sign in from your own browser."""

from __future__ import annotations

from html import escape

from fastapi.responses import HTMLResponse

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark"><title>Lodestar</title>
<link rel="icon" href="/static/brand/logo.svg">
<style>
html{{background:#060a17}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;box-sizing:border-box;
  background:#060a17;color:#e8ecf8;font:16px/1.55 "Segoe UI",system-ui,-apple-system,sans-serif}}
main{{max-width:30rem;width:100%;padding:32px 28px;border:1px solid #2c3b6c;border-top:3px solid #8c2234;
  border-radius:16px;background:#0d1530;text-align:center}}
svg{{width:56px;height:56px;margin-bottom:8px}}
h1{{margin:0 0 8px;font-size:1.4rem;color:{tone}}}
p{{margin:0 0 20px;color:#b9c3e6}}
a{{display:inline-block;padding:10px 18px;border-radius:10px;background:#e2b04a;color:#1a1204;font-weight:700;text-decoration:none}}
a:focus-visible{{outline:2px solid #f4d58a;outline-offset:3px}}
</style></head><body><main>
<svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="32" cy="32" r="25" fill="none" stroke="#e2b04a" stroke-width="2" opacity=".6"/>
<polygon points="32,3 27,27 32,32" fill="#c8922a"/><polygon points="32,3 37,27 32,32" fill="#f4d58a"/>
<polygon points="61,32 37,27 32,32" fill="#e2b04a"/><polygon points="61,32 37,37 32,32" fill="#c8922a"/>
<polygon points="32,61 37,37 32,32" fill="#e2b04a"/><polygon points="32,61 27,37 32,32" fill="#c8922a"/>
<polygon points="3,32 27,37 32,32" fill="#e2b04a"/><polygon points="3,32 27,27 32,32" fill="#c8922a"/>
<circle cx="32" cy="32" r="3.6" fill="#8c2234"/></svg>
<h1>{title}</h1>
<p>{message}</p>
<a href="/">Back to Lodestar</a>
</main></body></html>"""


def auth_page(ok: bool, message: str, status_code: int = 200) -> HTMLResponse:
    """Only fixed wording goes in, but it is escaped anyway."""
    title = "You're signed in" if ok else "Couldn't sign in"
    html = _PAGE.format(title=escape(title), message=escape(message), tone="#45cf9f" if ok else "#e5566a")
    return HTMLResponse(html, status_code=status_code, headers={"Cache-Control": "no-store"})
