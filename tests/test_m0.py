from pathlib import Path

from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import encode
from aura_goblin.document import inspect
from aura_goblin.serialization import equal

EXAMPLES = Path(__file__).parents[1] / "examples"


def test_druid_import_matches_current_candidate() -> None:
    saved = inspect((EXAMPLES / "rejuvenation.txt").read_text(encoding="ascii"))
    fresh = inspect(rejuvenation())
    assert saved.transmission == 1421
    assert len(saved.displays) == 1
    assert saved.displays[0].uid != fresh.displays[0].uid
    assert fresh.displays[0].name == "Rejuvenation"
    assert equal(
        saved.original["d"],
        {**fresh.original["d"], "uid": saved.displays[0].uid, "id": "Rejuvenation • AuraGoblin"},
    )


def test_nested_example_is_a_separate_copy_with_valid_links() -> None:
    flat = inspect((EXAMPLES / "paladin-seals.txt").read_text(encoding="ascii"))
    nested = inspect((EXAMPLES / "m0-nested.txt").read_text(encoding="ascii"))
    assert nested.transmission == 2000
    root, seal, branch, target = nested.displays
    assert root.region == branch.region == "group"
    assert seal.region == target.region == "icon"
    assert seal.parent == branch.parent == root.name
    assert target.parent == branch.name
    combined = flat.displays + nested.displays
    assert len({node.name for node in combined}) == len(combined)
    assert len({node.uid for node in combined if node.uid}) == len(combined)
    for old, new in ((1, 1), (2, 3)):
        source = flat.original["c"][old]
        copy = nested.original["c"][new]
        for key, value in source.items():
            if key not in {"id", "uid"}:
                assert equal(copy[key], value)
    assert inspect(encode(nested.original)).displays == nested.displays
