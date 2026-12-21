import pytest

from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import cooldown_icon
from aura_goblin.document import inspect
from aura_goblin.editing import (
    CooldownShow,
    Glow,
    Proposal,
    Resize,
    TrackCooldown,
    TrackSpell,
    trigger_kind,
)
from aura_goblin.recipes import RECIPES
from aura_goblin.serialization import AuraError
from aura_goblin.spells import by_key
from aura_goblin.workspace import Start, Workspace, summarize


def thaw(value):
    if hasattr(value, "items"):
        return {k: thaw(v) for k, v in value.items()}
    return value


def propose(state, *operations):
    state.propose(Proposal(base_revision=state.revision, operations=operations))
    assert state.pending
    return state.pending.changes, decode(state.apply(state.proposal))["d"]


def test_optional_recipes_can_switch_to_the_lowest_rank_cooldown():
    for recipe in ("druid", "seal", "judgement", "moonfire"):
        state = Workspace.start(Start(mode="create", recipe=recipe))
        op = TrackCooldown(op="track_cooldown", spell="paladin/Judgement", show="cooldown")
        changes, icon = propose(state, op, Resize(op="resize", width=40, height=40))
        assert changes[:2] == ("Now shows the cooldown of Judgement.", "Shows: While on cooldown.")
        trigger = icon["triggers"][1]["trigger"]
        assert trigger["spellName"] == min(by_key()["paladin/Judgement"].ids)
        assert trigger["genericShowOn"] == "showOnCooldown" and "use_exact_spellName" not in trigger
        assert icon["width"] == 40 and icon["load"]["class_and_spec"]["single"] == 1486
        summary = summarize(icon, None)
        assert (summary.recipe, summary.spell, summary.visibility) == (
            "cooldown",
            "Judgement",
            "While on cooldown",
        )
        assert "only while the spell is on cooldown" in summary.description


def test_cooldown_icons_edit_size_position_and_when_to_show_only():
    state = Workspace.start(Start(mode="create"))
    propose(state, TrackCooldown(op="track_cooldown", spell="id/1234321", show="always"))
    from aura_goblin.workspace import Decision

    state.decide(Decision(proposal_id=state.pending.id, base_revision=0, accept=True))
    changes, icon = propose(state, CooldownShow(op="set_cooldown_show", show="ready"))
    assert changes == ("Shows: When ready.",)
    assert icon["triggers"][1]["trigger"]["genericShowOn"] == "showOnReady"
    assert summarize(icon, None).spell == "Spell 1234321" and "class_and_spec" not in icon["load"]
    with pytest.raises(AuraError, check=lambda error: "Cooldown icons support" in str(error)):
        state.propose(
            Proposal(base_revision=1, operations=(Glow(op="set_expiry_glow", below_seconds=3),))
        )
    changes, icon = propose(
        state,
        TrackSpell(
            op="track_spell", spell="paladin/Blessing of Might", unit="player", caster="any"
        ),
    )
    assert changes[0] == "Now tracks Blessing of Might on yourself."
    assert summarize(icon, None).recipe == "spell"


def test_cooldowns_are_refused_outside_new_drafts_and_unknown_fields_block_edits():
    state = Workspace.start(Start(mode="edit", paste=RECIPES["druid"]()))
    with pytest.raises(AuraError, check=lambda error: "new aura" in str(error)):
        state.propose(
            Proposal(
                base_revision=0,
                operations=(
                    TrackCooldown(op="track_cooldown", spell="warlock/Corruption", show="ready"),
                ),
            )
        )
    icon = thaw(decode(cooldown_icon("Shield", "PRIEST", (17,)))["d"])
    assert trigger_kind(icon) == "cooldown"
    for change in (
        {"use_exact_spellName": True},
        {"spellName": "Power Word: Shield"},
        {"genericShowOn": "showOnSomething"},
    ):
        bad = {
            **icon,
            "triggers": {
                **icon["triggers"],
                1: {"trigger": {**icon["triggers"][1]["trigger"], **change}, "untrigger": {}},
            },
        }
        with pytest.raises(AuraError):
            trigger_kind(bad)
    extra = {**icon, "subRegions": {1: {"type": "subbackground"}, 2: {"type": "subborder"}}}
    assert trigger_kind(extra) == "cooldown"
    extra["subRegions"][2]["unreviewed"] = True
    with pytest.raises(AuraError):
        trigger_kind(extra)
    # Imported cooldown icons edit like created ones.
    edit = Workspace.start(
        Start(
            mode="edit",
            paste=encode(
                {
                    "m": "d",
                    "v": 1421,
                    "s": decode(cooldown_icon("Shield", "PRIEST", (17,)))["s"],
                    "d": icon,
                }
            ),
        )
    )
    assert edit.summary().recipe == "cooldown"
    assert inspect(edit.versions[0]).displays[0].region == "icon"


def test_the_picker_creates_cooldown_icons():
    state = Workspace.start(
        Start(mode="create", recipe="spell", spell="priest/Power Word: Shield", track="cooldown")
    )
    summary = state.summary()
    assert (summary.recipe, summary.spell, summary.visibility, summary.player_class) == (
        "cooldown",
        "Power Word: Shield",
        "Always shown",
        "PRIEST",
    )
    assert decode(state.versions[0])["d"]["yOffset"] == -120
    with pytest.raises(AuraError):
        Workspace.start(Start(mode="create", recipe="druid", track="cooldown"))


def test_local_commands_change_when_a_cooldown_shows():
    from aura_goblin.workspace import Turn

    state = Workspace.start(
        Start(mode="create", recipe="spell", spell="priest/Power Word: Shield", track="cooldown")
    )
    state.turn(Turn(text="When ready and size 40", turn_id="t1", base_revision=0))
    assert state.pending.changes == (
        "Shows: When ready.",
        "Size changed from (48, 48) to (40, 40).",
    )


def test_class_less_icons_accept_the_empty_choices_the_game_adds_on_export():
    from aura_goblin.spells import spell_icon

    game = {k: {"multi": {}} for k in ("talent", "spec", "class", "size")}
    for paste in (
        cooldown_icon("Spell 1234321", None, (1234321,)),
        spell_icon(None, 1234321, target=False, own_only=False),
    ):
        icon = thaw(decode(paste)["d"])
        assert icon["load"] == {}
        exported = {**icon, "load": game}
        assert trigger_kind(exported) in ("cooldown", "spell")
        with pytest.raises(AuraError):
            trigger_kind({**icon, "load": {**game, "class": {"multi": {"PRIEST": True}}}})
        with pytest.raises(AuraError):
            trigger_kind({**icon, "load": {**game, "use_class": False}})


def test_partial_words_do_not_inject_unrelated_spell_candidates():
    import json

    from aura_goblin import inference

    state = Workspace.start(Start(mode="create"))
    # A single word in a fictional item name is insufficient evidence of a spell.
    spells = json.loads(inference.context(state, "Show my Thimblesocks Blade trinket proc on me."))[
        "spells"
    ]
    assert not spells
    spells = json.loads(inference.context(state, "Track Fortitude, or spell 1234321"))["spells"]
    assert spells == [{"key": "id/1234321", "player_supplied": True}]


def test_clarification_buttons_require_identified_sources():
    from aura_goblin import inference as ai

    state = Workspace.start(Start(mode="create"))
    question = "Which buff do you mean?"
    suggestion = ai.Choice(
        label="Track Blade Flurry",
        design=dict(
            type="create",
            icons=[dict(type="aura", spell="rogue/Blade Flurry", unit="player", caster="mine")],
        ),
    )
    other = ai.Choice(
        label="A trinket",
        design=dict(
            type="create",
            icons=[dict(type="cooldown", source=dict(type="item", item_id=18820), show="always")],
        ),
    )
    reply = ai.Ask(question=question, choices=[suggestion, other])
    with pytest.raises(AuraError, match="offered"):
        ai.handle_reply(state, ai.context(state, "Show my Thimblesocks Blade proc"), reply)
    assert not state.choices and not state.pending
    ai.handle_reply(
        state, ai.context(state, "Blade Flurry"), ai.Ask(question=question, choices=[suggestion])
    )
    assert [choice.label for choice in state.choices] == [suggestion.label]
