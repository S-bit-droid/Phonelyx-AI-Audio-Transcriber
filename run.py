import argparse
import threading
import webbrowser

import uvicorn
from app import create_app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Start Interview Studio locally.")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data-dir", help="Optional local interview directory (for isolated testing).")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    url = f"http://127.0.0.1:{args.port}"
    print(f"Interview Studio: {url}\nKeep this process running; Ctrl+C stops the app.", flush=True)
    if not args.no_browser:
        timer = threading.Timer(1.5, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    uvicorn.run(create_app(data_root=args.data_dir), host="127.0.0.1", port=args.port, access_log=False)
