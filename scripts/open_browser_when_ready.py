"""Poll MediaArker /api/v1/health until ready, then open the default browser."""

from __future__ import annotations

import sys
import time
import urllib.request
import webbrowser


def main() -> None:
    port = sys.argv[1] if len(sys.argv) > 1 else "8787"
    url = f"http://127.0.0.1:{port}"
    health_url = f"{url}/api/v1/health"

    # Poll every 0.25s for up to 25 seconds until FastAPI is accepting requests
    for _ in range(100):
        try:
            with urllib.request.urlopen(health_url, timeout=1) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


if __name__ == "__main__":
    main()
