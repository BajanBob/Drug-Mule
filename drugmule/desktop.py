"""DrugMule Desktop: the app in its own window (Windows uses the built-in
Edge WebView2). Falls back to the default browser if no web view is available."""
from __future__ import annotations

import sys
import time
import webbrowser

from .config import DB_PATH
from .server import start_background


def main():
    url, app = start_background(DB_PATH, port=0, edition="full")
    try:
        import webview  # pywebview
    except ImportError:
        webview = None
    if webview is not None:
        webview.create_window("DrugMule", url, width=1180, height=860, min_size=(420, 600))
        webview.start()
        return
    webbrowser.open(url)
    print(f"DrugMule is open in your browser at {url}. Close this window to quit.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
