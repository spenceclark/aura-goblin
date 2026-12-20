"""Start the loopback development editor with LangSmith tracing when configured."""

import argparse
import os

import uvicorn

from aura_goblin import monitoring
from aura_goblin.api import create_app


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
