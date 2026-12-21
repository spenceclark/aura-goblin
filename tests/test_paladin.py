from pathlib import Path

from aura_goblin.document import inspect
from aura_goblin.recipes import group_preset
from aura_goblin.serialization import equal


def test_paladin_import_matches_recipe_with_fresh_uids() -> None:
    path = Path(__file__).parents[1] / "examples/paladin-seals.txt"
    saved = inspect(path.read_text(encoding="ascii"))
    fresh = inspect(group_preset("paladin"))
    assert saved.transmission == fresh.transmission == 1421
    assert [node.region for node in saved.displays] == ["group", "icon", "icon"]
    assert len({node.uid for doc in (saved, fresh) for node in doc.displays}) == 6

    def records(doc):
        return [doc.original["d"], *doc.original["c"].values()]

    for a, b in zip(records(saved), records(fresh), strict=True):
        expected = {**b, "uid": a["uid"], "id": "AuraGoblin - " + b["id"]}
        if b["regionType"] == "icon":
            # The saved example predates compact timers. Preserve its original seconds format.
            parts = dict(b["subRegions"])
            assert parts[2]["text_text_format_p_time_format"] == -3
            parts[2] = {**parts[2], "text_text_format_p_time_format": -2}
            expected["subRegions"] = parts
        assert equal(a, expected)
        assert a["load"]["use_class_and_spec"] is True
        assert a["load"]["class_and_spec"]["single"] == 1486
        assert not any(a["actions"].values())


def test_rows_are_independent_active_effects() -> None:
    rows = inspect(group_preset("paladin")).original["c"]
    for index, unit, kind, label in [
        (1, "player", "HELPFUL", "YOU"),
        (2, "target", "HARMFUL", "TARGET"),
    ]:
        row = rows[index]
        trigger = row["triggers"][1]["trigger"]
        assert (trigger["unit"], trigger["debuffType"]) == (unit, kind)
        assert trigger["type"] == "secretAura"
        assert trigger["secretShowOn"] == "showOnActive"
        assert trigger["secretUseRankSpellIDs"] is True
        assert len(trigger["auraRankSpellIDs"]) == 7
        assert "nativeFilters" not in trigger
        text = [
            part["text_text"] for part in row["subRegions"].values() if part["type"] == "subtext"
        ]
        assert text == ["%p", label, "%n"]
        assert row["cooldownSwipe"] is True
    assert rows[1]["yOffset"] - rows[2]["yOffset"] > rows[1]["height"]
