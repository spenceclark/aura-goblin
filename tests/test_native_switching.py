"""A change of native aura source should leave a compatible layout intact."""

import pytest

from aura_goblin.aura_filters import AuraFilters
from aura_goblin.codec import decode
from aura_goblin.editing import (
    Countdown,
    Glow,
    Proposal,
    SetAuraFilters,
    Texts,
    TrackSpell,
    Visibility,
    check_icon_edit,
    trigger_of,
)
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Start, Workspace


def apply(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())["d"]


@pytest.mark.parametrize(
    ("first", "next_source"),
    [
        (
            dict(spells=["druid/Rejuvenation", "druid/Mark of the Wild"], unit="player"),
            dict(spells=["priest/Renew", "priest/Power Word: Shield"], unit="player"),
        ),
        (
            dict(spell="paladin/Judgement", unit="target"),
            dict(
                spell="paladin/Judgement",
                effect=["Judgement of Wisdom", "Judgement of Light"],
                unit="target",
            ),
        ),
    ],
)
def test_compatible_switch_keeps_custom_style_and_checks_approved_selection(first, next_source):
    state = Workspace.start(Start(mode="create"))
    before = apply(
        state,
        TrackSpell(op="track_spell", caster="mine", **first),
        Countdown(op="set_countdown", size=21),
        Glow(op="set_expiry_glow", below_seconds=7),
        Texts(op="set_texts", label=False),
        Visibility(op="set_visibility", mode="always"),
        SetAuraFilters(
            op="set_aura_filters", aura_filters=AuraFilters(include_dispel_types=["Magic"])
        ),
    )
    change = TrackSpell(op="track_spell", caster="any", **next_source)
    after = apply(state, change)
    assert before["uid"] == after["uid"]
    for field in ("conditions", "subRegions"):
        assert equal(before[field], after[field])
    assert trigger_of(after)["secretShowOn"] == "showAlways"
    summary = state.summary()
    assert summary.caster == "Any caster"
    assert tuple(summary.aura_filters.include_dispel_types) == ("Magic",)
    if "spells" in next_source:
        assert summary.spells == tuple(next_source["spells"]) and summary.player_class == "PRIEST"
    else:
        assert summary.effect == tuple(next_source["effect"])
    assert Workspace.start(Start(mode="edit", paste=state.export_paste())).summary() == summary
    with pytest.raises(AuraError, match="differ from the approved edit"):
        check_icon_edit(before, before, (change,))
