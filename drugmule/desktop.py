"""DrugMule Desktop: the app in its own window (Windows uses the built-in
Edge WebView2).

Two safety nets, because a desktop app must open whatever the PC is like:
1. Files extracted from a downloaded zip carry Windows' "from the internet"
   mark, and .NET refuses to load DLLs that carry it (pywebview then fails
   with "Failed to resolve Python.Runtime.Loader.Initialize"). The app removes
   that mark from its own files before loading the window component.
2. If the window still cannot open (no WebView2, .NET missing, any other
   error), DrugMule opens in the default browser instead of crashing.
"""
from __future__ import annotations

import os
import sys
import time
import webbrowser
from pathlib import Path

from .config import DB_PATH
from .server import start_background


def _app_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def unblock_own_files(root: Path | None = None) -> int:
    """Remove the Windows 'Mark of the Web' (the Zone.Identifier stream) from
    the app's own files. Only touches files inside the app folder. Returns
    how many files were unblocked. Does nothing outside Windows."""
    if os.name != "nt":
        return 0
    root = root or _app_dir()
    count = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if name.lower().endswith((".dll", ".exe", ".pyd")):
                try:
                    os.remove(os.path.join(dirpath, name) + ":Zone.Identifier")
                    count += 1
                except OSError:
                    pass  # not marked, or not allowed: nothing to do
    return count


def _message(text: str, title: str = "DrugMule") -> None:
    """Show a message box on Windows (the desktop app has no console)."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)  # MB_ICONINFORMATION
            return
        except Exception:
            pass
    print(text)


def _browser_fallback(url: str, reason: str) -> None:
    webbrowser.open(url)
    _message("DrugMule is open in your web browser.\n\n"
             f"(Its own window could not start: {reason})\n\n"
             "Keep this box open while you use DrugMule. Click OK to quit DrugMule.")
    if os.name != "nt":  # no blocking box elsewhere: keep serving until Ctrl+C
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass


def main():
    url, _app = start_background(DB_PATH, port=0, edition="full")
    unblock_own_files()
    try:
        import webview  # pywebview
    except Exception as e:  # ImportError, or .NET failing while importing
        return _browser_fallback(url, f"{type(e).__name__}")
    try:
        webview.create_window("DrugMule", url, width=1180, height=860, min_size=(420, 600))
        webview.start()
    except Exception as e:  # e.g. pythonnet/.NET or WebView2 problems on this PC
        _browser_fallback(url, f"{type(e).__name__}: {str(e)[:120]}")


if __name__ == "__main__":
    main()
