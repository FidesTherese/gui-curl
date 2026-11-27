"""Launch GUI Curl from a checkout of the project."""

import argparse
from pathlib import Path
import webbrowser

from .server import create_server


ASSETS_DIR = Path(__file__).resolve().parents[1] / "web" / "dist"


def run_app() -> None:
    """Open the app on the loopback address and serve until Ctrl+C.

    The printed address also works without a browser launcher. An unbuilt
    interface or port error exits with a message instead of opening a blank page.

    Raises:
        SystemExit: If the launch options, build files, or local port are invalid.
    """
    parser = argparse.ArgumentParser(
        description="Open the GUI Curl workbench on this computer."
    )
    parser.add_argument(
        "--port", type=int, default=0, help="Local port (default: choose a free port)"
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the address without opening a tab",
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    if not (ASSETS_DIR / "index.html").is_file():
        parser.error(
            "Build the interface first: npm --prefix web ci && npm --prefix web run build"
        )
    try:
        server = create_server(args.port, ASSETS_DIR)
    except OSError as error:
        parser.error(f"Could not open the local port: {error}")

    with server:
        print(f"GUI Curl: {server.origin}/ (press Ctrl+C to stop)", flush=True)
        try:
            if not args.no_browser:
                try:
                    webbrowser.open(f"{server.origin}/")
                except webbrowser.Error:
                    print("Open the address above in your browser.", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    run_app()
