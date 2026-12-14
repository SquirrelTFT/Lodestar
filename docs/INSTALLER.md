# The Windows installer

`LodestarSetup.exe` is the only thing a person downloads. This page is for whoever builds and ships it.

## What a person sees

1. Double-click `LodestarSetup.exe`.
2. Click through three pages: welcome, installing, finish ("Open Lodestar" is ticked).
3. Lodestar opens in its own window. There is a Start menu entry and, if they leave the box ticked, a desktop icon.

It installs **for the current Windows user only** (into `%LOCALAPPDATA%\Programs\Lodestar`), so Windows never asks
"do you want to allow this app to make changes". The program listens on `127.0.0.1` only, which is why the Windows
Firewall does not pop up either. Saved history lives in `.deadlock-coach` in the user's folder, not in the program
folder, so updating never touches it. Uninstalling asks whether to delete it (the default is to keep it).

To update, run a newer `LodestarSetup.exe`. The installer has a fixed `AppId`, so it replaces the old copy in place.

## How it is built

A Windows machine has to build it; the Linux workspace this project was written in cannot. GitHub's free Windows
runners do it from `.github/workflows/build-windows.yml`:

1. Open the repository on GitHub, then **Actions**, then **Build Windows installer**, then **Run workflow**.
2. Tick **Publish a release** to also put the installer on the Releases page. That page has a permanent link that
   always serves the newest build: `https://github.com/<owner>/<repo>/releases/latest/download/LodestarSetup.exe`.
   (A private repository's releases need a GitHub login to download. Make the repository public if you want to send
   friends a plain link. The code contains no secrets; public mode reads its secret from the environment.)
3. Without that tick, the installer is attached to the run as an artifact called `LodestarSetup` (GitHub login needed).

What the build does, in order, and stops at the first real failure:

| Step | What it proves |
|---|---|
| Install dependencies | the pinned versions install on Windows |
| Install the custom window | pywebview and pythonnet install (allowed to fail; the app falls back to the Edge window) |
| Run the tests on Windows | informational, so a test that only fails on Windows does not block a release |
| Package with PyInstaller | `lodestar.spec` builds `build/dist/Lodestar/` (a folder, not a single self-unpacking file) |
| `tools/smoke_test.py` on the package | it starts, serves every page, script, font and feature route that needs no internet, refuses cross-site requests, and stops |
| Build with Inno Setup | `installer/lodestar.iss` makes `LodestarSetup.exe` |
| Silent install, smoke test, uninstall | the installed copy works, the Start menu entry appears, the uninstaller removes both |
| Open the real window and screenshot it | informational; the log lines say whether the custom title bar came up or it fell back |

The screenshot and the PyInstaller log are in the `window-evidence` artifact of every run.

The same `lodestar.spec` was also built and smoke-tested on Linux while writing this, which is what caught a missing-module
problem before it reached Windows. What cannot be checked on Linux is anything that is Windows-only: the custom window
(pywebview and WebView2), the installer itself, and how Defender and SmartScreen react.

## The blue "Windows protected your PC" page

SmartScreen warns about any program it has not seen many people run, and about every program that is not signed with
a code-signing certificate. This installer is **not signed yet**, so expect the warning on the first run for each new
person: **More info**, then **Run anyway**. Some antivirus programs also distrust anything built with PyInstaller; that is
a known false-positive pattern, and it is the reason this build is a folder with no compression (`upx=False`) and not
one self-extracting file, which is flagged far more often.

Things that reduce the warning, cheapest first:

1. **Report it as safe to Microsoft**: https://www.microsoft.com/en-us/wdsi/filesubmission, choose "Software developer".
   Do it for each release that gets flagged.
2. **Sign it** with Microsoft's Azure Artifact Signing (about $10 a month; individuals in the US and Canada only, with an
   identity check). A signature replaces "Unknown publisher" with a verified name. Microsoft says reputation still has to
   build up over time, so the blue page can persist for the first downloads. Signing is one extra step in the workflow
   after the PyInstaller step (sign `Lodestar.exe`) and after the Inno Setup step (sign `LodestarSetup.exe`).
3. **Microsoft Store**: Microsoft lists the Store as free with no warnings and one-click install. It needs a Store developer
   account, an MSIX package (the PyInstaller folder can be wrapped) and a review.

## Files

| File | Job |
|---|---|
| `lodestar.spec` | PyInstaller recipe: icon, no console, no compression, which files travel with the program |
| `tools/make_version_info.py` | fills in the exe's Details tab (name, version) from `app.__version__` |
| `tools/smoke_test.py` | starts a packaged copy and checks it; used on the package and on the installed copy |
| `installer/lodestar.iss` | Inno Setup script for `LodestarSetup.exe` |
| `.github/workflows/build-windows.yml` | the Windows build described above |
| `tests/test_installer.py` | keeps all of the above in agreement (version in four places, route list, per-user install, no console) |

## Changing the version

Change `__version__` in `app/__init__.py` and the footer text in `app/static/index.html` (a test fails if they differ),
then run the workflow. The installer, the exe's Details tab and the release name all follow.

## Building it yourself on Windows

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt -r requirements-shell.txt pyinstaller==6.22.3
.venv\Scripts\python tools\make_version_info.py build\version_info.txt
.venv\Scripts\pyinstaller --noconfirm --clean --distpath build\dist --workpath build\work lodestar.spec
.venv\Scripts\python tools\smoke_test.py build\dist\Lodestar\Lodestar.exe
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" /DAppVersion=5.1 /DAppVersionNumeric=5.1.0.0 installer\lodestar.iss
```

The installer appears in `build\installer\LodestarSetup.exe`.
