"""Small offline command grammar for the command guide and local controls only."""

from .editing import (
    AddAura,
    Arrange,
    Caster,
    CooldownShow,
    Countdown,
    Glow,
    MakeCopy,
    Offset,
    Operation,
    Reorder,
    Resize,
    Texts,
    Visibility,
    WarningColor,
)
from .validation import digits


def _add(text: str) -> AddAura | None:
    key, separator, options = text.removeprefix("add ").rpartition(" as ")
    if not separator or "/" not in key:
        return None
    match options.split():
        case ["cooldown", ("cooldown" | "ready" | "always") as show]:
            return AddAura(op="add_aura", spell=key, kind="cooldown", show=show)
        case [("buff" | "debuff") as unit, "from", ("mine" | "any") as caster]:
            return AddAura(
                op="add_aura",
                spell=key,
                unit="player" if unit == "buff" else "target",
                caster=caster,
            )
        case _:
            return None


def _command(phrase: str, target: str) -> Operation | None:
    match phrase.split():
        case ["size" | "resize", *args]:
            raw = " ".join(args).removeprefix("to ").removesuffix("px").strip()
            width, sep, height = raw.replace("×", "x").partition("x")
            width, height = width.strip(), height.strip() if sep else width.strip()
            if digits(width, 4) and digits(height, 4):
                return Resize(op="resize", target=target, width=int(width), height=int(height))
        case ["move" | "offset", *args]:
            match args:
                case [n, ("below" | "above") as direction, "centre" | "center"] if digits(n, 5):
                    return Offset(
                        op="set_screen_offset",
                        target=target,
                        x=0,
                        y=int(n) * (-1 if direction == "below" else 1),
                    )
                case ["to", x, y] | [x, y] if all(digits(i.removeprefix("-"), 5) for i in (x, y)):
                    return Offset(op="set_screen_offset", target=target, x=int(x), y=int(y))
                case ["it", "to", *where] | ["to", *where]:
                    place = " ".join(where).removeprefix("the ").removesuffix(" of the group")
                    if place in ("start", "first", "end", "last"):
                        return Reorder(
                            op="reorder",
                            target=target,
                            position=1 if place in ("start", "first") else 24,
                        )
                    if place.startswith("position ") and digits(place[9:], 2):
                        return Reorder(op="reorder", target=target, position=int(place[9:]))
                case _:
                    return None
        case [("glow" | "red") as effect, *args]:
            raw = " ".join(args).removeprefix("below ")
            if raw == "off" and effect == "red":
                return WarningColor(op="set_red_countdown", target=target, below_seconds=0)
            seconds = raw.removesuffix(" seconds").removesuffix(" second")
            if seconds == raw:
                seconds = raw.removesuffix("s").strip()
            if digits(seconds, 4):
                if effect == "red":
                    return WarningColor(
                        op="set_red_countdown", target=target, below_seconds=int(seconds)
                    )
                return Glow(op="set_expiry_glow", target=target, below_seconds=int(seconds))
        case ["countdown" | "timer", *args]:
            value = " ".join(args).removesuffix("px").strip()
            if value in ("on", "off") or digits(value, 3):
                return Countdown(
                    op="set_countdown",
                    target=target,
                    visible=value != "off",
                    size=int(value) if value.isdecimal() else None,
                )
        case ["arrange", *args]:
            words = " ".join(args).removeprefix("in a ").split()
            match words:
                case [("row" | "column" | "grid") as layout, *tail]:
                    gap = (
                        " ".join(tail)
                        .removeprefix("with ")
                        .removesuffix(" spacing")
                        .removesuffix("px")
                        .strip()
                    )
                    if not tail or digits(gap, 3):
                        return Arrange(
                            op="arrange", target=target, layout=layout, spacing=int(gap or "4")
                        )
                case _:
                    return None
        case [("hide" | "remove" | "show") as verb, *args]:
            kind = " ".join(args).removeprefix("the ").partition(" from ")[0]
            visible = verb == "show"
            if kind in (
                "name",
                "spell name",
                "label",
                "labels",
                "text label",
                "text labels",
                "text",
            ):
                return Texts(
                    op="set_texts",
                    target=target,
                    name=visible if kind in ("name", "spell name", "text") else None,
                    label=None if kind in ("name", "spell name") else visible,
                )
        case _:
            pass  # Fall through to exact phrases.
    match phrase:
        case "active only" | "while active":
            return Visibility(op="set_visibility", target=target, mode="active")
        case "missing only" | "only when missing":
            return Visibility(op="set_visibility", target=target, mode="missing")
        case "grey when missing" | "gray when missing" | "always":
            return Visibility(op="set_visibility", target=target, mode="always")
        case "while on cooldown" | "on cooldown" | "when ready" | "always shown":
            return CooldownShow(
                op="set_cooldown_show",
                target=target,
                show="ready"
                if phrase == "when ready"
                else "always"
                if phrase == "always shown"
                else "cooldown",
            )
        case "make a copy" | "copy" | "separate copy" | "make a separate copy":
            return MakeCopy(op="make_copy", target=target)
        case "mine only" | "any caster":
            return Caster(
                op="set_caster", target=target, caster="mine" if phrase == "mine only" else "any"
            )
        case _:
            return None


def interpret(text: str, target: str = "root") -> list[Operation]:
    text = text.strip()
    if text.startswith("add ") and (addition := _add(text)):
        return [addition]
    operations: list[Operation] = []
    for phrase in text.lower().rstrip(".").replace(" and ", ",").split(","):
        operation = _command(phrase.strip(), target)
        if operation is None:
            return []
        operations.append(operation)
    return operations
