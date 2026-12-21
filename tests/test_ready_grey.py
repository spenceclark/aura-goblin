"""The ready condition belongs to the primary timer and never changes stock or aura rules."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue, cooldowns, inference
from aura_goblin.codec import decode
from aura_goblin.design import Create, Edit, Revise, compile_design
from aura_goblin.editing import CooldownShow, Proposal, check_icon_edit, trigger_kind, trigger_of
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

SPELL = {"type": "spell", "spell": "paladin/Judgement"}
ITEM = {"type": "item", "item_id": 13446}
SLOT = {"type": "equipment_slot", "slot": 13}
GREY = {
    1: {
        "check": {"trigger": 1, "variable": "onCooldown", "value": 0},
        "changes": {1: {"property": "desaturate", "value": True}},
    }
}
ON_COOLDOWN = {1: {**GREY[1], "check": {**GREY[1]["check"], "value": 1}}}


def apply(state, design):
    state.propose(compile_design(design, state.revision, {SPELL["spell"]}))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize("source", [SPELL, ITEM, SLOT])
@pytest.mark.parametrize(("when", "rules"), [("ready", GREY), ("on_cooldown", ON_COOLDOWN)])
def test_ready_grey_round_trip_with_filters_and_text(source, when, rules):
    state = Workspace.start(Start(mode="create"))
    icon = dict(
        type="cooldown",
        source=source,
        show="always",
        grey_when=when,
        countdown={"size": 18},
        inventory_count=13446,
        activation={"filters": [{"type": "item_count", "item_id": 13446, "minimum": 2}]},
    )
    old = apply(state, Create(type="create", icons=[icon]))["d"]
    assert equal(old["conditions"], rules)
    assert trigger_of(old)["genericShowOn"] == "showAlways"
    assert old["subRegions"][2]["text_text"] == "%2.stacks"
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert (
        state.summary().grey_when == when
        and cooldowns.GREY_LABEL[when] in state.summary().description
    )
    context = json.loads(inference.context(state, "What happens when ready?"))
    assert (
        context["icon"]["grey_when"] == when
        and "grey_when" in context["capabilities"]["selected_fields"]
    )
    edit = dict(type="edit", target="root")
    plain = apply(state, Edit(**edit, grey_when="never"))["d"]
    assert equal(plain, {**old, "conditions": {}})
    with pytest.raises(AuraError, match="greying"):
        check_icon_edit(old, plain, (CooldownShow(op="set_cooldown_show", show="always"),))
    assert equal(apply(state, Edit(**edit, grey_when=when))["d"], old)
    hidden = apply(state, Edit(**edit, show="cooldown"))["d"]
    assert hidden["conditions"] == {} and trigger_of(hidden)["genericShowOn"] == "showOnCooldown"
    assert equal(apply(state, Edit(**edit, grey_when=when))["d"], old)
    if source == ITEM:
        changed = apply(state, Edit(**edit, source=SLOT))["d"]
        assert equal(changed["conditions"], rules)


def test_mixed_hud_revise_only_cooldowns_and_undo(pytestconfig):
    paste = (Path(__file__).parents[1] / "examples/priest-tracker.txt").read_text().strip()
    state = Workspace.start(Start(mode="edit", paste=paste))
    before = decode(paste)["c"]
    design = Revise(
        type="revise",
        edits=[dict(type="edit", target=f"node_{n}", grey_when="on_cooldown") for n in (2, 3, 4)],
    )
    prompt = inference.context(
        state, "Can the top row be COLOURED while available and GREY when on CD?"
    )
    assert (
        json.loads(prompt)["capabilities"]["grey_when"]["on_cooldown"]
        == cooldowns.GREY_LABEL["on_cooldown"]
    )
    if pytestconfig.getoption("--m1-live"):
        import asyncio

        agent = inference.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
        inference.handle_reply(state, prompt, result.reply, result.hits)
    else:
        inference.handle_reply(state, prompt, inference.Propose(base_revision=0, design=design))
    assert state.pending and "grey during cooldown" in " ".join(state.pending.changes)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    after = decode(state.export_paste())["c"]
    for index in (1, 2, 3):
        assert equal(before[index]["conditions"], GREY)
        assert equal(after[index], {**before[index], "conditions": ON_COOLDOWN})
    for index in (4, 5):
        assert equal(before[index], after[index])
    state.navigate(Navigate(base_revision=1, direction="undo"))
    assert state.export_paste() == paste
    members = json.loads(inference.context(state, "Which ones grey out?"))["group"]
    assert [m["id"] for m in members if m.get("grey_when") == "ready"] == [
        "node_2",
        "node_3",
        "node_4",
    ]


def test_legacy_grey_operation_and_design_keep_the_original_direction():
    assert (
        Edit.model_validate(dict(type="edit", target="root", grey_when_ready=True)).grey_when
        == "ready"
    )
    assert (
        Edit.model_validate(dict(type="edit", target="root", grey_when_ready=False)).grey_when
        == "never"
    )
    proposal = Proposal.model_validate_json(
        '{"base_revision":0,"operations":[{"op":"set_ready_grey","enabled":true}]}'
    )
    assert proposal.operations[0].when == "ready"
    assert Proposal.model_validate_json(proposal.model_dump_json()) == proposal
    assert "grey_when_ready" not in Edit.model_json_schema()["properties"]


def test_grey_and_centre_in_one_revision_without_overwriting_offsets():
    state = Workspace.start(Start(mode="create"))
    timer = dict(type="cooldown", source=SPELL, show="cooldown")
    other = dict(
        type="aura",
        spell=SPELL["spell"],
        unit="target",
        caster="mine",
        size={"width": 36, "height": 36},
    )
    grid = dict(direction="grid", columns=3, spacing=0)
    apply(state, Create(type="create", icons=[timer] * 3 + [other] * 2, layout=grid))
    edits = [dict(type="edit", target=f"node_{i}", grey_when_ready=True) for i in (2, 3, 4)]
    centred = grid | {"alignment": "center"}
    manual = dict(type="edit", target="node_5", position={"x": 0, "y": -42})
    with pytest.raises(AuraError, match="individual positions"):
        apply(state, Revise(type="revise", edits=[*edits, manual], layout=centred))
    rows = apply(state, Revise(type="revise", edits=edits, layout=centred))["c"]
    assert all(equal(rows[i]["conditions"], GREY) for i in (1, 2, 3))
    assert [(rows[i]["xOffset"], rows[i]["yOffset"]) for i in (4, 5)] == [(30, -42), (66, -42)]


def test_ready_grey_discovery_and_guardrails():
    for selected, region, allowed in (
        ("cooldown", "icon", True),
        ("aura", "icon", False),
        ("cooldown", "aurabar", False),
    ):
        match = catalogue.discover(
            "condition", "grey when ready", selected=selected, region=region
        )["matches"][0]
        assert match["writable"] is allowed
        if allowed:
            assert match["via"] == "grey_when" and "on_cooldown" in match["values"]
    spec = dict(type="cooldown", source=SPELL, show="always", grey_when_ready=True)
    for change in (
        dict(show="ready"),
        dict(show="cooldown"),
        dict(display={"type": "bar"}),
        dict(display={"type": "text"}),
    ):
        with pytest.raises(ValidationError, match="Conditional greying"):
            Create(type="create", icons=[spec | change])
    state = Workspace.start(Start(mode="create", recipe="druid"))
    with pytest.raises(AuraError, match="requires a cooldown icon"):
        apply(state, Edit(type="edit", target="root", grey_when_ready=True))
    row = decode(cooldowns.cooldown_icon("Judgement", "PALADIN", (20271,)))["d"]
    for patch in (
        dict(trigger=2),
        dict(value=False),
        dict(value=True),
        dict(value=2),
        dict(variable="anything"),
    ):
        rule = {**GREY[1], "check": GREY[1]["check"] | patch}
        with pytest.raises(AuraError):
            trigger_kind({**row, "conditions": {1: rule}})
    with pytest.raises(AuraError):
        trigger_kind({**row, "conditions": {**GREY, 2: GREY[1]}})
