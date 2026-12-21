from pathlib import Path

import pytest

from aura_goblin.codec import encode
from aura_goblin.document import inspect
from aura_goblin.recipes import RECIPES
from aura_goblin.serialization import AuraError, equal

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(shape: str) -> str:
    return (FIXTURES / f"{shape}.txt").read_text(encoding="ascii").strip()


def test_flat_inspection_preserves_original() -> None:
    paste = "  " + fixture("flat").replace("!WA:", "!FA:") + "\n"
    doc = inspect(paste)
    assert doc.paste == paste
    assert doc.transmission == 1421
    assert doc.addon_version == "1.4.73"
    assert doc.highest_schema == 94
    assert [(node.name, node.parent) for node in doc.displays] == [
        ("A", None),
        ("B", "A"),
        ("C", "A"),
    ]
    assert "parent" not in doc.original["c"][1]
    assert "controlledChildren" not in doc.original["d"]
    with pytest.raises(TypeError):
        doc.original["c"][1]["width"] = 99


def test_nested_inspection_and_narrow_change() -> None:
    doc = inspect(fixture("nested"))
    assert doc.transmission == 2000
    assert [(node.name, node.parent) for node in doc.displays] == [
        ("A", None),
        ("B", "A"),
        ("D", "B"),
        ("C", "A"),
    ]
    original = doc.original
    children = original["c"]
    edited = {**original, "c": {**children, 2: {**children[2], "width": 80}}}
    after = inspect(encode(edited))
    assert equal(edited, after.original)
    assert doc.displays == after.displays
    assert children[2]["width"] == 48


@pytest.mark.parametrize(
    "change, message",
    [
        ({"internalVersion": -1}, "schema"),
        ({"internalVersion": True}, "schema"),
        ({"uid": "testUID000A"}, "Duplicate"),
        ({"parent": "C"}, "parent"),
        ({"id": "C"}, "order"),
        ({"controlledChildren": {1: "A"}}, "Only groups"),
    ],
)
def test_invalid_nested_child(change: dict, message: str) -> None:
    root = inspect(fixture("nested")).original
    children = dict(root["c"])
    children[2] = {**children[2], **change}
    with pytest.raises(AuraError, check=lambda error: message in str(error)):
        inspect(encode({**root, "c": children}))


def test_group_integrity() -> None:
    root = inspect(fixture("nested")).original
    for names in ({1: "B", 2: "A"}, {1: "C", 2: "B"}, {1: "B", 3: "C"}, {1: "B", 2: "C", 3: "C"}):
        with pytest.raises(AuraError):
            inspect(encode({**root, "d": {**root["d"], "controlledChildren": names}}))


def test_display_limit() -> None:
    root = inspect(fixture("flat")).original
    children = {i: {"id": str(i), "regionType": "icon"} for i in range(1, 101)}
    with pytest.raises(AuraError, check=lambda error: "100 displays" in str(error)):
        inspect(encode({**root, "c": children}))
    del children[100]
    assert len(inspect(encode({**root, "c": children})).displays) == 100


@pytest.mark.parametrize("changes", [{"m": "dR"}, {"d": 1}, {"v": 2001}, {"c": {}}, {"v": True}])
def test_invalid_envelope(changes: dict) -> None:
    root = inspect(fixture("icon")).original
    with pytest.raises(AuraError):
        inspect(encode({**root, **changes}))


def test_candidate_matches_example_without_rejected_sound() -> None:
    icon = inspect(RECIPES["druid"]()).original["d"]
    assert icon["uid"] != inspect(RECIPES["druid"]()).original["d"]["uid"]
    assert icon["load"]["use_class_and_spec"] is True
    assert icon["load"]["class_and_spec"]["single"] == 1484
    assert (icon["width"], icon["height"], icon["xOffset"], icon["yOffset"]) == (48, 48, 0, -80)
    trigger = icon["triggers"][1]["trigger"]
    assert trigger["unit"] == "player" and trigger["debuffType"] == "HELPFUL"
    assert trigger["secretShowOn"] == "showOnActive" and "secretUseRem" not in trigger
    assert trigger["nativeFilters"] == {"PLAYER": True}
    assert trigger["secretUseSpellIDs"] is True
    assert list(trigger["auraspellids"].values()) == [
        "774",
        "1058",
        "1430",
        "2090",
        "2091",
        "3627",
        "8910",
        "9839",
        "9840",
        "9841",
        "25299",
    ]
    assert all(not phase for phase in icon["actions"].values())
    assert len(icon["conditions"]) == 1
    condition = icon["conditions"][1]
    assert condition["check"] == {
        "variable": "faAuraRemaining",
        "trigger": 1,
        "op": "<",
        "value": 5,
    }
    assert condition["changes"] == {1: {"property": "sub.2.glow", "value": True}}
    assert icon["subRegions"][2]["glow"] is False
    assert icon["blizzardAuraDisplay"]["sharedDisplay"] is True
