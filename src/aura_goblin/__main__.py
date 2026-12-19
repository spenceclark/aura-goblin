"""Local compatibility spike commands."""

import argparse
import sys

from pydantic import ValidationError

from .candidate import moonfire, rejuvenation
from .codec import MAX_PASTE
from .editing import (
    Caster,
    Countdown,
    Glow,
    Offset,
    Operation,
    Proposal,
    Resize,
    Visibility,
    WarningColor,
)
from .history import History, compare
from .imports import ImportRunner, WorkerBusy, WorkerUnavailable
from .paladin import judgement_icon, seal_icon, seal_tracker
from .serialization import AuraError


def main() -> None:
    parser = argparse.ArgumentParser(description="AuraGoblin offline engine")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("druid", "candidate", "paladin", "seal", "moonfire", "judgement", "inspect"):
        commands.add_parser(name)
    edit = commands.add_parser("edit", help="Read an icon or group from standard input")
    edit.add_argument(
        "--target", default="root", metavar="NODE", help="Display in a group, such as node_3"
    )
    edit.add_argument("--size", nargs=2, type=int, metavar=("WIDTH", "HEIGHT"))
    edit.add_argument("--offset", nargs=2, type=int, metavar=("X", "Y"))
    edit.add_argument("--glow", type=int, metavar="SECONDS")
    edit.add_argument("--visibility", choices=["active", "missing", "always"])
    edit.add_argument("--caster", choices=["mine", "any"])
    edit.add_argument("--countdown", type=int, metavar="PX", help="6 to 80 pixels, 0 hides text")
    edit.add_argument("--red-below", type=int, metavar="SECONDS", help="0 removes red warning")
    args = parser.parse_args()
    try:
        if args.command in ("druid", "candidate"):
            print("Druid Rejuvenation. Review before importing.", file=sys.stderr)
            print(rejuvenation())
        elif args.command in ("moonfire", "judgement"):
            print(moonfire() if args.command == "moonfire" else judgement_icon())
        elif args.command == "paladin":
            print("Paladin seal tracker. Review before importing.", file=sys.stderr)
            print(seal_tracker())
        elif args.command == "seal":
            print("Standalone Paladin Seal. Review before importing.", file=sys.stderr)
            print(seal_icon())
        elif args.command == "edit":
            operations: list[Operation] = []
            if args.size:
                operations.append(Resize(op="resize", width=args.size[0], height=args.size[1]))
            if args.offset:
                operations.append(
                    Offset(op="set_screen_offset", x=args.offset[0], y=args.offset[1])
                )
            if args.glow is not None:
                operations.append(Glow(op="set_expiry_glow", below_seconds=args.glow))
            if args.visibility:
                operations.append(Visibility(op="set_visibility", mode=args.visibility))
            if args.caster:
                operations.append(Caster(op="set_caster", caster=args.caster))
            if args.countdown is not None:
                operations.append(
                    Countdown(
                        op="set_countdown", visible=args.countdown != 0, size=args.countdown or None
                    )
                )
            if args.red_below is not None:
                operations.append(
                    WarningColor(op="set_red_countdown", below_seconds=args.red_below)
                )
            if not operations:
                edit.error("Choose at least one edit.")
            proposal = Proposal(
                base_revision=0,
                operations=tuple(
                    op.model_copy(update={"target": args.target}) for op in operations
                ),
            )
            original = sys.stdin.read(MAX_PASTE + 1)
            checked = ImportRunner().check(original)
            if not checked.normalized:
                raise AuraError(checked.report.summary)
            history = History.start(checked.normalized).apply(proposal)
            for change in compare(history.documents[0], history.current) or ("No changes.",):
                print(change, file=sys.stderr)
            print(
                "Keeps the existing UIDs. Back up the original before importing.", file=sys.stderr
            )
            print((history.current.paste if history.cursor else original).strip())
        else:
            report = ImportRunner().check(sys.stdin.read(MAX_PASTE + 1)).report
            print(report.model_dump_json(indent=2, exclude={"review_id"}))
    except WorkerUnavailable, WorkerBusy:
        parser.exit(1, "Isolated import check failed or exceeded a resource limit.\n")
    except ValidationError as exc:
        edit.error(exc.errors(include_input=False)[0]["msg"])
    except AuraError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
