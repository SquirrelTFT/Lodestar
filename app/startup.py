"""Checks made when the app starts, and the id that tells two Lodestar copies on one computer apart.

Public mode refuses to start with unsafe settings instead of starting and being quietly weak. All the problems are listed
together so one failed start tells you everything to fix.
"""

from __future__ import annotations

import hashlib
import logging
import os
from typing import Mapping
from urllib.parse import urlsplit

from .config import is_public
from .store import default_db_path

log = logging.getLogger("lodestar.startup")

MIN_SECRET_LENGTH = 32


def public_problems(env: Mapping[str, str] | None = None) -> list[str]:
    """What is wrong with the public-mode settings, one plain sentence each. Empty means it is safe to start."""
    env = os.environ if env is None else env
    problems: list[str] = []

    url = (env.get("LODESTAR_PUBLIC_URL") or "").strip()
    parts = urlsplit(url) if url else None
    if not url:
        problems.append("LODESTAR_PUBLIC_URL is not set. Set it to the address the site is served at, for example https://lodestar.example.com.")
    elif parts is None or parts.scheme != "https" or not parts.hostname:
        problems.append("LODESTAR_PUBLIC_URL must be an https address with a host name, for example https://lodestar.example.com.")

    secret = env.get("LODESTAR_SECRET") or ""
    if len(secret) < MIN_SECRET_LENGTH:
        problems.append(
            f"LODESTAR_SECRET must be at least {MIN_SECRET_LENGTH} characters. Make one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )

    hosts = [part.strip() for part in (env.get("LODESTAR_ALLOWED_HOSTS") or "").split(",")]
    if "*" in hosts:
        problems.append("LODESTAR_ALLOWED_HOSTS must not contain *. List the real host names, or leave it empty to use the public address.")
    return problems


def check_public_settings(env: Mapping[str, str] | None = None) -> None:
    """Raise RuntimeError, naming every problem, when public mode would start unsafely. A no-op in local mode."""
    if env is None and not is_public():
        return
    problems = public_problems(env)
    if problems:
        raise RuntimeError("Lodestar will not start in public mode:\n  - " + "\n  - ".join(problems))
    environ = os.environ if env is None else env
    if not (environ.get("LODESTAR_DATA_DIR") or environ.get("DEADLOCK_COACH_DB")):
        log.warning(
            "LODESTAR_DATA_DIR is not set, so saved history goes in the home folder, which most hosts wipe on every restart."
        )


def data_folder_id() -> str:
    """A short fingerprint of the folder this copy keeps its data in.

    Two Windows users on one computer share the loopback address, so a second person's Lodestar could find the first
    person's running copy and open it. The launcher only reuses a copy whose fingerprint matches its own. It is a hash, so the
    folder's name is not given away.
    """
    return hashlib.sha256(str(default_db_path().parent.resolve()).encode("utf-8")).hexdigest()[:12]
