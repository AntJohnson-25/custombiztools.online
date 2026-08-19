"""
Entry point for both dev/testing and the eventual PyInstaller build.

PyInstaller usage (run this yourself once you're ready to package):
    pyinstaller --name SentimentInsights --onefile ^
        --add-data "frontend;frontend" ^
        run.py

(On Windows, --add-data uses ';' as separator; on Mac/Linux it's ':'.)
"""
import os
import socket
import sys
import threading
import time
import webbrowser

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))

import uvicorn

HOST = "127.0.0.1"
PORT = 8731  # chosen to reduce collision odds; consider a free-port scan for production

STARTUP_TIMEOUT = 120  # generous: first run imports a lot from a cold disk


def open_browser():
    """Wait until the server is actually accepting connections, then open it.

    A fixed sleep raced startup and lost: on a cold first run the browser
    opened to a refused connection, which looks exactly like a crashed app.
    """
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((HOST, PORT), timeout=1):
                webbrowser.open(f"http://{HOST}:{PORT}")
                return
        except OSError:
            time.sleep(0.5)
    print(f"Server did not start within {STARTUP_TIMEOUT}s; not opening a browser.")


def main():
    if "--no-browser" not in sys.argv:
        threading.Thread(target=open_browser, daemon=True).start()

    from main import app  # noqa: E402  (backend/main.py's FastAPI app)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
