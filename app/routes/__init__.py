"""Feature routes. Every module in this folder that defines ``router`` (an ``APIRouter``) is mounted automatically.

That keeps ``main.py`` free of one-line edits for every new feature. A route module gets what it needs from
``app.deps`` (``get_source``, ``get_store``, ``current_owner``), never from ``app.main``.
"""

from __future__ import annotations

import importlib
import pkgutil

from fastapi import FastAPI

# The packaged Windows app (PyInstaller) cannot always list a package's modules by scanning a folder, so it also reads
# this list. tests/test_frozen.py fails when a route module exists that is missing here, so a new feature cannot ship
# in the installer without its routes.
KNOWN_MODULES = ("extras", "habits", "notes", "pace", "pages", "people", "practice", "privacy")


def _module_names() -> list[str]:
    found = {info.name for info in pkgutil.iter_modules(__path__)}
    return sorted(found or set(KNOWN_MODULES))


def include_all(app: FastAPI) -> list[str]:
    mounted: list[str] = []
    for name in _module_names():
        module = importlib.import_module(f"{__name__}.{name}")
        router = getattr(module, "router", None)
        if router is not None:
            app.include_router(router)
            mounted.append(name)
    return mounted
