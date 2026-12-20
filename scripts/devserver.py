"""The local preview server, with caching turned off.

`python -m http.server` sends Last-Modified and no Cache-Control. A browser
then falls back to heuristic caching -- it reuses a file for a fraction of
its age without asking the server -- so an edit can be live on disk, served
correctly, and still invisible in the tab. That cost real time twice while
R1 was being built, each occasion spent debugging code that was already
right.

Nothing here ships. The deployed bundle is static files on Amplify and is
unaffected; this only governs what the local preview is allowed to keep.

    python scripts/devserver.py [port] [directory]
"""
from __future__ import annotations

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class NoCacheHandler(SimpleHTTPRequestHandler):
    """Serve the tree, and forbid every cache from keeping any of it."""

    def end_headers(self) -> None:
        self.send_header("Cache-Control",
                         "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def log_message(self, fmt: str, *args: object) -> None:
        # One line per request, without the date noise.
        sys.stderr.write("  %s\n" % (fmt % args))


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5173
    root = sys.argv[2] if len(sys.argv) > 2 else "web"
    handler = partial(NoCacheHandler, directory=root)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"RailDrishti preview: http://localhost:{port}/  (serving {root}/, "
          f"no-store)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
