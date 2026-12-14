# Lodestar's own window (optional)

## What you see

Lodestar normally opens in an Edge or Chrome "app" window. That window has the browser's own title bar, with the
plain minimize, maximize and X buttons, and a program cannot restyle it.

With the optional window installed, Lodestar opens in a window with **no Windows title bar** and draws its own: the
compass mark, the name, the page you are on ("Heroes", "Saved"...), and thin minimize, maximize and close buttons in
the maroon of the header. You can drag the bar to move the window, double-click it to maximize or restore, and drag
any edge or corner to resize.

## Turning it on

`Install Lodestar.bat` tries to add it for you (one extra install: `requirements-shell.txt`, which is pywebview).
If that step fails the installer says so and carries on; Lodestar then uses the usual window and everything else works.

To add it by hand, from the Lodestar folder:

    .venv\Scripts\python.exe -m pip install -r requirements-shell.txt

It also needs the Microsoft Edge WebView2 runtime. Windows 11 and current Windows 10 have it already.

`LODESTAR_SHELL=0` forces the usual window; `LODESTAR_SHELL=1` forces the custom one (if pywebview is installed).
Left unset, the custom window is used on Windows when pywebview and WebView2 are both found.

## How it fails safe

1. pywebview or WebView2 missing: the usual window opens, as before.
2. The window cannot be created, raises, or closes within a second or two of opening, or never showed the page:
   treated as a failure and the usual window opens instead, once. It never loops.
3. The page draws its title bar only when the window asks for it (`?shell=1`). In a normal browser tab or an
   Edge/Chrome app window nothing changes.
4. The page can ask the window only for: minimize, maximize/restore, close, read/set its size and position, and open
   an `https` link in your default browser. Links to other sites never load inside the window, and addresses that
   point at your own computer or network, `file:`, `javascript:` and `data:` are refused.

The launcher's log (`lodestar.log`, in the same `.deadlock-coach` folder in your user folder as the saved history)
says which window was chosen and why.

## What has not been confirmed

This was built and tested without Windows. The title bar was checked in a browser with a stand-in for pywebview's
bridge, and the Python side was tested against a stand-in for the `webview` module. Not confirmed on a real PC:

* pywebview 6.1 and `pythonnet` installing on your Python version.
* That the window opens with WebView2, and that the exact options used (`frameless`, `easy_drag`, `min_size`,
  `background_color`, `storage_path`, `private_mode`, and the `ALLOW_DOWNLOADS` and `OPEN_EXTERNAL_LINKS_IN_BROWSER`
  settings) are accepted by the version installed.
* Dragging by the title bar, the window events (`loaded`, `maximized`, `restored`), and `get_current_url` / `load_url`.
* Edge and corner resizing. pywebview does not resize frameless windows natively, so the page draws its own thin
  handles and asks Python to move and resize. How its sizes map to screen pixels at 125 % / 150 % display scaling is
  a best guess.
* A maximized frameless window may cover the taskbar.
* Saving a share card as a picture (a download) inside the window.
* The taskbar icon may be the Python one rather than Lodestar's.

If anything misbehaves, set `LODESTAR_SHELL=0` (or uninstall pywebview) and Lodestar goes back to the usual window.
