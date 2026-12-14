# Lodestar, public mode. One worker, one unprivileged user, exact package versions.
#
#   docker build -t lodestar .
#   docker run -p 8000:8000 -e LODESTAR_PUBLIC_URL=https://your.site -e LODESTAR_SECRET=... -v lodestar-data:/data lodestar
#
# The server refuses to start unless LODESTAR_PUBLIC_URL (https) and LODESTAR_SECRET (32+ characters) are set; see .env.example.
# It trusts no X-Forwarded-For address by default. Tell uvicorn which proxies to believe with FORWARDED_ALLOW_IPS and tell the
# rate limiter with LODESTAR_TRUSTED_PROXIES (docs/LAUNCH.md says how to pick them). Never set either to *.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LODESTAR_MODE=public \
    LODESTAR_DATA_DIR=/data \
    PORT=8000

WORKDIR /srv/lodestar

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY app ./app

RUN useradd --system --uid 10001 --no-create-home lodestar \
    && mkdir -p /data \
    && chown lodestar /data
USER lodestar

EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8000'), timeout=4)"]

# One worker on purpose: visitor sessions, rate limits and the sign-in handshake are kept in this one process.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
