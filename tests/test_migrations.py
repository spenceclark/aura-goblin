import sys
from pathlib import Path

import pytest

from aura_goblin.migrations import FLOOR, TARGET, migrate
from aura_goblin.serialization import AuraError, equal

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
from migration_cases import FEATURES, OLD_SOUND, SOUND, cases  # noqa: E402


def migrated(step: int) -> dict:
    return migrate(next(row for row in cases() if row["id"] == f"Migration {step}"))


def test_each_step_matches_the_reviewed_lua():
    unit = migrated(79)["triggers"]
    assert unit[1]["trigger"]["use_dead"] is False and "use_ignoreDead" not in unit[1]["trigger"]
    assert "use_dead" not in unit[2]["trigger"]
    regions = migrated(80)["subRegions"]
    assert regions[1] == {"type": "subborder", "anchor_area": "bar"}
    assert regions[2] == {"type": "subglow"}
    assert regions[3] == {"type": "subtext", "anchor_point": "CENTER"}
    assert "progressSource" in migrated(81)["subRegions"][1]
    options = migrated(82)["authorOptions"]
    assert "noMerge" not in options[1] and options[2]["noMerge"] is True
    change = migrated(83)["conditions"][1]["changes"][1]
    assert change["property"] == "cooldownTextDisabled"
    timers = migrated(84)["triggers"]
    assert timers[1]["trigger"]["use_isBarEnabled"] is True
    assert "use_isBarEnabled" not in timers[2]["trigger"]
    health = migrated(85)["triggers"][1]["trigger"]
    assert health["raidMarkIndex"] == {"single": 3} and "use_raidMarkIndex" not in health
    model = migrated(86)["subRegions"][1]
    assert model == {"type": "submodel", "bar_model_attach": True, "bar_model_stretch": True}
    assert migrated(87)["conditions"][1]["changes"][1]["property"] == "icon"
    sounds = migrated(88)
    forever = "Interface\\AddOns\\ForeverAuras\\"
    assert sounds["actions"]["start"]["sound"] == SOUND.replace(
        "Interface\\AddOns\\WeakAuras\\", forever
    )
    assert sounds["actions"]["finish"]["sound"] == OLD_SOUND.replace(
        "Interface\\Addons\\M33Auras\\", forever
    )
    assert sounds["conditions"][1]["changes"][1]["value"]["sound"].startswith(forever)
    assert migrated(90)["toolTipArea"] == "ICON"
    cdm = migrated(94)["triggers"][1]["trigger"]
    assert cdm == {"type": "cdm", "event": "Blizzard Cooldown Manager", "cdmSource": "cooldown"}


def test_every_case_reaches_the_target_without_touching_identity():
    for row in cases():
        result = migrate(row)
        assert result["internalVersion"] == TARGET
        assert (result["id"], result["uid"]) == (row["id"], row["uid"])
        assert equal(migrate(result), result)
    assert len(FEATURES) == 12


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"internalVersion": FLOOR - 1}, "predates the tested migrations"),
        ({"internalVersion": TARGET + 1}, "newer than supported"),
        ({"internalVersion": "80"}, "Invalid internal schema"),
        (
            {"triggers": {1: {"trigger": {"type": "secretAura"}}}, "internalVersion": 90},
            "Modern trigger",
        ),
        ({"conditions": {1: {"check": {}}}, "internalVersion": 80}, "without changes"),
    ],
)
def test_unknown_inputs_are_refused(fields, message):
    with pytest.raises(AuraError, check=lambda error: message in str(error)):
        migrate({**cases()[0], **fields})
