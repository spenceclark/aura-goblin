"""Start the loopback development editor with LangSmith tracing when configured."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

import uvicorn

from aura_goblin import monitoring
from aura_goblin.api import create_app


def start_promotions(root: Path) -> None:
    """An explicit checkout opt-in starts the worker outside the editor process."""
    local = root / ".local"
    if not (local / "promotions.dataset").is_file() or not os.getenv("OPENROUTER_API_KEY"):
        return
    # The worker takes a checkout lock, so opening another editor is safe.
    # Separate processes keep evaluation budgets and environment patches isolated.
    with (local / "promotions.log").open("ab") as log:
        subprocess.Popen(
            [sys.executable, "-u", "tools/watch_promotions.py", "--live", "--managed"],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--no-tracing", action="store_true", help="Disable LangSmith for this process"
    )
    args = parser.parse_args()
    os.environ.setdefault("LANGSMITH_ENDPOINT", monitoring.EU)
    os.environ.setdefault(monitoring.PROJECT, "AuraGoblin")
    if args.no_tracing:
        os.environ.pop(monitoring.PROJECT, None)
    if target := monitoring.destination():
        print(f"Full LangSmith tracing for local AI turns enabled ({target[0]}, {target[1]}).")
        try:
            start_promotions(Path(__file__).resolve().parents[1])
        except OSError as exc:
            print(f"Could not start promotion worker ({type(exc).__name__}).")
    else:
        print("LangSmith tracing is off.")
    uvicorn.run(
        create_app(local_development=True),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
