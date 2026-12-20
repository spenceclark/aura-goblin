import pytest
from pydantic import ValidationError

from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import decode, encode
from aura_goblin.editing import Glow, Offset, Proposal, Resize, review, verify_reexport
from aura_goblin.history import History
from aura_goblin.paladin import judgement_icon, seal_icon
from aura_goblin.serialization import AuraError, equal

RESIZE = Resize(op="resize", width=64, height=64)
MOVE = Offset(op="set_screen_offset", x=20, y=-90)
GLOW = Glow(op="set_expiry_glow", below_seconds=4)


def test_reexport_allows_defaults_but_rejects_drift() -> None:
    original = History.start(rejuvenation()).current
    data = decode(original.paste)

    def modified(**fields):
        return History.start(encode({**data, "d": {**data["d"], **fields}})).current

    verify_reexport(original, modified(alpha=1))
    with pytest.raises(AuraError, check=lambda error: "Size" in str(error)):
        verify_reexport(original, modified(width=77))
    with pytest.raises(AuraError, check=lambda error: "different icons" in str(error)):
        verify_reexport(original, modified(uid="different01"))
    with pytest.raises(AuraError):
        verify_reexport(original, modified(alpha=0))


def test_batch_is_one_revision_and_preserves_original() -> None:
    paste = "  " + rejuvenation().replace("!WA:", "!FA:") + "\n"
    start = History.start(paste)
    proposal = Proposal(base_revision=0, operations=(RESIZE, MOVE, GLOW))
    changed = start.apply(Proposal.model_validate_json(proposal.model_dump_json()))
    assert changed.revision == 1 and len(changed.documents) == 2
    assert changed.current.displays == start.current.displays
    assert len(review(start.current, changed.current)) == 3
    assert changed.current.paste.startswith("!WA:2!")
    assert start.current.paste == paste
    undone = changed.navigate("undo", 1)
    assert undone.current.paste == paste
    assert undone.navigate("redo", 2).current.paste == changed.current.paste
    with pytest.raises(AuraError, check=lambda error: "Stale" in str(error)):
        undone.apply(proposal)
    with pytest.raises(AuraError, check=lambda error: "Stale" in str(error)):
        undone.navigate("redo", 1)
    branch = undone.apply(Proposal(base_revision=2, operations=(MOVE,)))
    assert branch.revision == 3
    with pytest.raises(AuraError, check=lambda error: "direction" in str(error)):
        branch.navigate("redo", 3)
    assert review(start.current, branch.current) == (
        "Screen offset changed from (0, -80) to (20, -90).",
    )


def test_paladin_glow_append_reuse_and_noop() -> None:
    before = History.start(seal_icon())
    first = before.apply(Proposal(base_revision=0, operations=(GLOW,)))
    assert first.apply(Proposal(base_revision=1, operations=(GLOW,))) is first
    second = first.apply(
        Proposal(base_revision=1, operations=(Glow(op="set_expiry_glow", below_seconds=8),))
    )
    row = decode(second.current.paste)["d"]
    assert len(row["subRegions"]) == 5 and len(row["conditions"]) == 1
    for i in range(1, 5):
        assert equal(before.current.original["d"]["subRegions"][i], row["subRegions"][i])
    assert row["conditions"][1]["changes"][1]["property"] == "sub.5.glow"
    assert row["conditions"][1]["check"]["value"] == 8
    assert review(first.current, second.current) == ("Glow threshold changed from 4 to 8 seconds.",)


def test_existing_unused_glow_is_reused_in_its_actual_position() -> None:
    source = decode(seal_icon())
    icon = source["d"]
    regions = icon["subRegions"]
    moved = {
        1: regions[1],
        2: {"type": "subglow", "glow": False, "glowType": "buttonOverlay"},
        3: regions[2],
        4: regions[3],
        5: regions[4],
    }
    history = History.start(encode({**source, "d": {**icon, "subRegions": moved}}))
    result = history.apply(Proposal(base_revision=0, operations=(GLOW,)))
    updated = result.current.original["d"]
    assert equal(updated["subRegions"], moved)
    assert updated["conditions"][1]["changes"][1]["property"] == "sub.2.glow"


def test_resize_keeps_addon_defaults_and_changes_only_dimensions() -> None:
    source = decode(rejuvenation())
    icon = {**source["d"], "alpha": 1, "authorOptions": {}, "xOffset": -12.25}
    game = {**source, "d": icon, "s": "1.4.74"}
    h = History.start(encode(game))
    edited = h.apply(Proposal(base_revision=0, operations=(RESIZE,)))
    assert equal(edited.current.original, {**game, "d": {**icon, "width": 64, "height": 64}})


@pytest.mark.parametrize(
    "operation",
    [
        {"op": "patch", "path": "load", "value": "x"},
        {"op": "resize", "width": False, "height": 12},
        {"op": "resize", "width": 32, "height": "48"},
        {"op": "set_screen_offset", "x": 1, "y": 2, "target": "other"},
        {"op": "set_expiry_glow", "below_seconds": 0},
        {"op": "set_expiry_glow", "below_seconds": 5, "custom": "code"},
    ],
)
def test_invalid_operations(operation: dict) -> None:
    with pytest.raises(ValidationError):
        Proposal.model_validate({"base_revision": 0, "operations": (operation,)})


@pytest.mark.parametrize(
    "change",
    [
        {"triggers": {1: {"trigger": {"type": "custom", "custom": "private"}}}},
        {"actions": {"init": {"do_custom": True, "custom": "private"}}},
        {"conditions": {1: {"custom": "private"}}},
        {"animation": {"start": {"type": "custom"}}},
        {"customText": "private"},
        {"unknown": True},
        {"anchorFrameType": "SELECTFRAME"},
        {"internalVersion": 93},
        {"width": -1},
        {"subRegions": {2: {"type": "subtext"}}},
    ],
)
def test_other_imports_are_inspection_only(change: dict) -> None:
    source = decode(rejuvenation())
    paste = encode({**source, "d": {**source["d"], **change}})
    with pytest.raises(AuraError) as exc:
        History.start(paste)
    assert "private" not in str(exc.value)


def test_invalid_batch_fails_without_commit() -> None:
    start = History.start(rejuvenation())
    with pytest.raises(AuraError):
        start.apply(Proposal(base_revision=0, operations=(MOVE, RESIZE, RESIZE)))
    assert start.revision == 0 and len(start.documents) == 1


def test_never_load_is_preserved_and_reported() -> None:
    data = decode(judgement_icon())
    disabled = {**data, "d": {**data["d"], "load": {**data["d"]["load"], "use_never": True}}}
    start = History.start(encode(disabled))
    changed = start.apply(Proposal(base_revision=0, operations=(RESIZE,)))
    assert decode(changed.current.paste)["d"]["load"]["use_never"] is True
    assert review(start.current, changed.current) == ("Size changed from (48, 48) to (64, 64).",)
    enabled = History.start(encode(data)).current
    assert review(enabled, start.current) == ("Never load switched on.",)
    with pytest.raises(AuraError, check=lambda error: "Never load" in str(error)):
        verify_reexport(enabled, start.current)
    broken = {**data, "d": {**data["d"], "load": {**data["d"]["load"], "use_never": 1}}}
    with pytest.raises(AuraError, check=lambda error: "load settings" in str(error)):
        History.start(encode(broken))
