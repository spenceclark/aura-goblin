"""Local compatibility spike commands."""

import argparse
import sys

from .candidate import rejuvenation
from .codec import MAX_PASTE
from .document import inspect
from .paladin import seal_tracker
from .serialization import AuraError


def main() -> None:
    parser = argparse.ArgumentParser(description="AuraGoblin offline compatibility spike")
    parser.add_argument("command", choices=("druid", "candidate", "paladin", "inspect"))
    args = parser.parse_args()
    try:
        if args.command in ("druid", "candidate"):
            print("Druid Rejuvenation. Review before importing.", file=sys.stderr)
            print(rejuvenation())
        elif args.command == "paladin":
            print("Paladin seal tracker. Review before importing.", file=sys.stderr)
            print(seal_tracker())
        else:
            document = inspect(sys.stdin.read(MAX_PASTE + 1))
            print(f"Transmission {document.transmission}, highest schema {document.highest_schema}")
            for node in document.displays:
                print(node.model_dump_json(ensure_ascii=True))
            print("Structure only. Custom code and gameplay compatibility have not been checked.")
    except AuraError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
