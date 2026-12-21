"""Native FA Name(s) selection depends on catalogue records and reviewed mappings."""

import pytest

from aura_goblin import class_load, spells
from aura_goblin.codec import decode
from aura_goblin.compatibility import PACK, EffectGroup
from aura_goblin.editing import trigger_kind, trigger_of
from aura_goblin.recipes import RECIPES
from aura_goblin.serialization import AuraError


def test_all_pinned_rank_seeds_recover_the_same_family():
    for key, family in spells.by_key().items():
        if key in PACK.effects:
            continue
        row = decode(spells.rank_icon((key,), target=False, own_only=True))["d"]
        trigger = trigger_of(row)
        assert int(trigger["auraRankSpellIDs"][1]) in family.ids
        selected = spells.native_selection(trigger)
        assert selected and selected.kind == "rank" and selected.keys == (key,)
        assert selected.ids == family.ids


@pytest.mark.parametrize(
    "keys, expected_class",
    [
        (("paladin/Blessing of Might", "paladin/Seal of Fury"), "PALADIN"),
        (("druid/Rejuvenation", "paladin/Blessing of Might"), None),
    ],
)
def test_families_share_a_display_without_assuming_a_class(keys, expected_class):
    row = decode(spells.rank_icon(keys, target=True, own_only=False, aura_type="buff"))["d"]
    assert trigger_kind(row) == "rank"
    assert class_load.read(row["load"]) == expected_class
    trigger = trigger_of(row)
    assert trigger["unit"] == "target" and trigger["debuffType"] == "HELPFUL"
    assert "nativeFilters" not in trigger and not trigger["auraspellids"]
    selected = spells.native_selection(trigger)
    assert selected.keys == keys
    assert selected.ids == tuple(i for key in keys for i in spells.by_key()[key].ids)


@pytest.mark.parametrize(
    "keys",
    [
        (),
        ("druid/Rejuvenation",) * 2,
        ("id/774",),
        ("druid/Made Up",),
        ("paladin/Judgement",),
        tuple(spells.by_key())[:65],
    ],
)
def test_rank_filters_reject_unknown_exact_duplicate_or_mapped_casts(keys):
    with pytest.raises(AuraError):
        spells.rank_icon(keys, target=False, own_only=True)


@pytest.mark.parametrize(
    "changes",
    [
        {"secretUseSpellIDs": True},
        {"auraspellids": {1: "774"}},
        {"auraRankSpellIDs": {1: "0774"}},
        {"auraRankSpellIDs": {1: "20271"}},
        {"auraRankSpellIDs": {1: "774", 2: "774"}},
        {"auraRankSpellIDs": {1: "774", 2: "Judgement of Light"}},
        {"auraRankSpellIDs": {1: "774", 3: "20375"}},
        {"auraRankSpellIDs": {1: "Rejuvenation"}},
    ],
)
def test_imports_require_a_single_unambiguous_match_strategy(changes):
    trigger = trigger_of(decode(RECIPES["seal"]())["d"])
    assert spells.native_selection({**trigger, **changes}) is None


def test_another_cast_uses_reviewed_effects_without_a_preset(monkeypatch):
    # Synthetic links exercise a player buff with overlapping effect IDs.
    key = "paladin/Blessing of Might"
    mapping = EffectGroup(
        unit="player",
        filter="HELPFUL",
        names={"First": (1, 2), "Second": (2, 3), "Third": (4,)},
    )
    monkeypatch.setitem(PACK.effects, key, mapping)
    assert spells.effect_names(key) == ("First", "Second", "Third")
    row = decode(spells.mapped_icon(key, ("Second", "First"), target=False, own_only=True))["d"]
    assert trigger_kind(row) == "effect"
    trigger = trigger_of(row)
    assert trigger["auraRankSpellIDs"] == {1: "Second", 2: "First"}
    selected = spells.native_selection(trigger)
    assert selected.keys == (key,) and selected.effects == ("Second", "First")
    assert selected.ids == (2, 3, 1)
    assert not set(selected.ids).intersection(spells.by_key()[key].ids)
    cast_id = spells.by_key()[key].ids[0]
    exact = decode(spells.spell_icon(None, cast_id, target=False, own_only=True))["d"]
    assert trigger_of(exact)["auraspellids"] == {1: str(cast_id)}
    for selection in ((), ("First", "First"), ("First", "Judgement of Light"), str(cast_id)):
        with pytest.raises(AuraError):
            spells.mapped_icon(key, selection, target=False, own_only=True)
    with pytest.raises(AuraError):
        spells.mapped_icon(key, target=True, own_only=True)
    with pytest.raises(AuraError):
        spells.mapped_icon(key, target=False, own_only=True, aura_type="debuff")
    with pytest.raises(AuraError):
        spells.rank_icon((key,), target=False, own_only=True)
