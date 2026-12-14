"""Writes the Windows "Details" tab for Lodestar.exe (product name, version, publisher).

An exe with no version information looks anonymous in Task Manager and in the file's Properties window. This fills it in
from ``app.__version__`` so the exe, the installer and the footer in the page all say the same thing.

    python tools/make_version_info.py build/version_info.txt
    python tools/make_version_info.py --numeric      # prints 5.1.0.0
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import __version__  # noqa: E402

PRODUCT = "Lodestar"
DESCRIPTION = "Lodestar, a stats coach for Deadlock"


def version_tuple(version: str) -> "tuple[int, int, int, int]":
    """'5.1' -> (5, 1, 0, 0); '5.1.2' -> (5, 1, 2, 0). Anything that is not a number counts as 0."""
    parts = []
    for piece in version.split(".")[:4]:
        lead = re.match(r"\d+", piece)
        parts.append(int(lead.group()) if lead else 0)
    parts += [0] * (4 - len(parts))
    return (parts[0], parts[1], parts[2], parts[3])


def render(version: str = __version__) -> str:
    """The text PyInstaller reads. Written by hand because PyInstaller's own helper only imports on Windows."""
    numbers = version_tuple(version)
    dotted = ".".join(str(n) for n in numbers)
    fields = [
        ("CompanyName", PRODUCT),
        ("FileDescription", DESCRIPTION),
        ("FileVersion", dotted),
        ("InternalName", PRODUCT),
        ("OriginalFilename", f"{PRODUCT}.exe"),
        ("ProductName", PRODUCT),
        ("ProductVersion", dotted),
        ("LegalCopyright", "Not affiliated with Valve. Deadlock is a trademark of Valve."),
    ]
    strings = ",\n          ".join(f"StringStruct({k!r}, {v!r})" for k, v in fields)
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={numbers!r},
    prodvers={numbers!r},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          {strings}
        ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main(argv: "list[str]") -> int:
    if argv[1:] == ["--numeric"]:  # for the build script: 5.1 -> 5.1.0.0
        print(".".join(str(n) for n in version_tuple(__version__)))
        return 0
    if len(argv) != 2:
        print("usage: make_version_info.py <output file>", file=sys.stderr)
        return 2
    out = Path(argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(), encoding="utf-8")
    print(f"wrote {out} for version {__version__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
