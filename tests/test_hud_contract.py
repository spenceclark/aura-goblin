"""Checked object-model capabilities and revision-specific HUD layouts."""

import asyncio
import json

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from aura_goblin import cooldowns
from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import VISIBILITY, effects, timer_label, trigger_of
from aura_goblin.recipes import group_preset
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Navigate, Start, Turn, Workspace

READY = dict(type="cooldown", spell="paladin/Judgement", show="ready")
AURA = dict(type="aura", spell="paladin/Judgement", unit="target", caster="mine")


def propose(state, **design):
    reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Judgement"), reply)
    assert state.pending


def decide(state, accept=True):
    state.decide(
        Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=accept)
    )
    return decode(state.export_paste())


@pytest.mark.parametrize("icons", [[READY], [AURA], [READY, AURA]])
@pytest.mark.parametrize("position", [None, {"x": 0, "y": 0}, {"x": -17, "y": 34}])
def test_create_position_is_a_screen_default_and_can_be_overridden(icons, position):
    state = Workspace.start(Start(mode="create"))
    data = json.loads(ai.context(state, "Judgement"))
    default = data["capabilities"]["creation_defaults"]["position"]
    assert default == {"x": 0, "y": -120}
    assert data["capabilities"]["creation_defaults"]["aura"] == {
        "countdown": None,
        "glow_below": None,
    }
    propose(state, type="create", icons=icons, **({"position": position} if position else {}))
    result = decide(state)
    root = result["d"]
    assert {"x": root["xOffset"], "y": root["yOffset"]} == (position or default)
    if "c" in result:
        first = result["c"][1]
        assert (first["xOffset"], first["yOffset"]) == (0, 0)
    assert "creation_defaults" not in json.loads(ai.context(state, "Change it"))["capabilities"]
    propose(
        state,
        type="edit",
        target="node_2" if "c" in result else "root",
        size={"width": 54, "height": 54},
    )
    changed = decide(state)["d"]
    assert (changed["xOffset"], changed["yOffset"]) == (root["xOffset"], root["yOffset"])


def test_red_warning_belongs_to_countdown_text_and_can_be_cleared_independently():
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[AURA | dict(countdown=dict(size=22, red_below=3))])
    icon = decide(state)["d"]
    assert effects(icon) == (None, 3) and timer_label(icon) == "22 px"
    data = json.loads(ai.context(state, "Change it"))
    assert "time_threshold_icon_tint" in data["capabilities"]["unsupported"]
    assert data["capabilities"]["red_warning"] == {
        "icon": False,
        "aura_countdown_text": True,
        "cooldown": False,
    }
    assert "red_below" not in data["capabilities"]["selected_fields"]
    assert "red_below" not in data["icon"]
    assert data["icon"]["countdown"] == {
        "visible": True,
        "size": 22,
        "red_below": 3,
        "time_format": "compact",
    }
    propose(state, type="edit", target="root", countdown={"red_below": 0})
    cleared = decide(state)["d"]
    assert effects(cleared) == (None, None) and timer_label(cleared) == "22 px"
    propose(state, type="edit", target="root", countdown={"visible": False})
    assert timer_label(decide(state)["d"]) == "Off"
    # A colour-only reset on an already hidden timer is a no-op.
    reply = ai.Propose.model_validate(
        dict(
            base_revision=state.revision,
            design=dict(type="edit", target="root", countdown={"red_below": 0}),
        )
    )
    ai.handle_reply(state, ai.context(state, "Clear warning"), reply)
    assert not state.pending and state.summary().countdown == "Off"


def test_invalid_warning_targets_cannot_be_compiled_as_text_changes():
    state = Workspace.start(Start(mode="create"))
    for icon in (AURA | dict(red_below=2), READY | dict(countdown=dict(red_below=2))):
        with pytest.raises(ValidationError):
            propose(state, type="create", icons=[icon])
    with pytest.raises(AuraError):
        propose(
            state, type="create", icons=[AURA | dict(countdown=dict(visible=False, red_below=2))]
        )
    assert state.empty and not state.pending


def test_group_text_fields_are_attached_to_their_members():
    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    root, seal, other = json.loads(ai.context(state, "Show the labels"))["group"]
    assert seal["name"] is True and seal["label"] is True
    assert "label" not in root and "label" not in other
    propose(state, type="edit", target=seal["id"], label=False, countdown={"red_below": 2})
    decide(state)
    root, seal, other = json.loads(ai.context(state, "Show the labels"))["group"]
    assert seal["label"] is False and seal["name"] is True
    assert seal["countdown"] == {
        "red_below": 2,
        "visible": True,
        "size": 16,
        "time_format": "compact",
    }
    assert "countdown" not in root and "countdown" not in other


def test_relative_font_edits_use_each_mixed_group_members_own_size():
    state = Workspace.start(Start(mode="create"))
    icons = [
        dict(type="cooldown", source=dict(type="equipment_slot", slot=13), show="always"),
        AURA,
    ]
    propose(state, type="create", icons=icons)
    decide(state)
    data = json.loads(ai.context(state, "Reduce the countdown fonts by one pixel"))
    assert "unknown" in data["capabilities"]["icon_text"]["countdown.size"]
    assert "countdown" not in data["group"][1]
    assert data["group"][2]["countdown"]["size"] == 16
    assert "style_all" in data["capabilities"]["designs"]
    with pytest.raises(AuraError, match="inventory count"):
        propose(state, type="style_all", countdown={"size": 14}, count_text={"size": 12})
    assert not state.pending
    propose(state, type="style_all", countdown={"size": 14})
    assert [timer_label(row) for row in decide(state)["c"].values()] == ["14 px", "14 px"]
    propose(state, type="edit", target="node_3", countdown={"size": 16})
    decide(state)
    data = json.loads(ai.context(state, "One pixel smaller again"))
    group = data["group"][1:]
    assert [row["countdown"]["size"] for row in group] == [14, 16]
    propose(
        state,
        type="revise",
        edits=[
            dict(type="edit", target=row["id"], countdown={"size": row["countdown"]["size"] - 1})
            for row in group
        ],
    )
    icons = decide(state)["c"]
    assert [timer_label(row) for row in icons.values()] == ["13 px", "15 px"]


def test_coverage_matches_the_complete_trigger_and_choices_are_distinct():
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Judgement")
    data = json.loads(prompt)
    types = data["capabilities"]["tracking"]
    assert types["cooldown"]["show"] == cooldowns.SHOW_LABEL
    assert types["aura"]["visibility"] == VISIBILITY
    entry = next(x for x in data["spells"] if x["key"] == READY["spell"])
    question = ai.Ask.model_validate(
        dict(
            question="Which effect?",
            choices=[
                dict(label=label, design=dict(type="create", icons=[icon]))
                for label, icon in [("First", AURA), ("Second", AURA), ("Cooldown", READY)]
            ],
        )
    )
    ai.handle_reply(state, prompt, question)
    assert [choice.label for choice in state.choices] == ["Cooldown"]
    assert state.messages[-1].text == question.question
    assert state.empty and not state.pending
    propose(state, type="create", icons=[AURA])
    trigger = trigger_of(decide(state)["d"])
    names = list(trigger["auraRankSpellIDs"].values())
    assert len(names) == 7
    assert entry["aura"] == dict(
        unit=trigger["unit"],
        one_icon_matches_any_of=names,
        default_effect="any",
    )


@pytest.mark.parametrize(
    ("layout", "third"),
    [
        (dict(direction="row", spacing=8), (112, 0)),
        (dict(direction="column", spacing=0), (0, -96)),
        (dict(direction="grid", spacing=8, columns=2), (0, -56)),
    ],
)
def test_append_inherits_approved_layout_on_reload_and_branch(layout, third):
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[READY, AURA], layout=layout)
    assert state.layout is None
    decide(state)
    state = Workspace.model_validate_json(state.model_dump_json())
    assert json.loads(ai.context(state, "Another"))["layout"] == layout
    propose(state, type="extend", icons=[READY], layout=dict(direction="column", spacing=19))
    decide(state, False)
    assert json.loads(ai.context(state, "Another"))["layout"] == layout
    propose(state, type="extend", icons=[READY])
    icon = decide(state)["c"][3]
    assert (icon["xOffset"], icon["yOffset"]) == third

    propose(state, type="arrange", layout=dict(direction="row", spacing=11))
    decide(state)
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert json.loads(ai.context(state, "Another"))["layout"] == layout
    state.navigate(Navigate(base_revision=state.revision, direction="redo"))
    assert state.layout.spacing == 11
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    propose(state, type="extend", icons=[AURA], layout=dict(direction=layout["direction"]))
    decide(state)
    assert json.loads(ai.context(state, "Another"))["layout"] == layout
    assert not state.view("session").can_redo


def test_zero_gap_grid_centers_shorter_rows_and_inherits_alignment_after_reload():
    state = Workspace.start(Start(mode="create"))
    small = AURA | {"size": {"width": 36, "height": 36}}
    layout = dict(direction="grid", columns=3, spacing=0, alignment="center")
    propose(state, type="create", icons=[READY] * 3 + [small] * 2, layout=layout)
    rows = decide(state)["c"]
    assert [(r["xOffset"], r["yOffset"]) for r in rows.values()] == [
        (0, 0),
        (48, 0),
        (96, 0),
        (30, -42),
        (66, -42),
    ]
    state = Workspace.model_validate_json(state.model_dump_json())
    assert json.loads(ai.context(state, "Another"))["layout"] == layout
    propose(state, type="extend", icons=[small], layout=dict(direction="grid"))
    rows = decide(state)["c"]
    assert [rows[i]["xOffset"] for i in (4, 5, 6)] == [12, 48, 84]
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    propose(state, type="arrange", layout=dict(direction="grid", alignment="left"))
    rows = decide(state)["c"]
    assert [rows[i]["xOffset"] for i in (4, 5)] == [-6, 30]


@pytest.mark.parametrize("with_grey", [False, True])
def test_model_uses_grid_for_shorter_rows(pytestconfig, with_grey):
    state = Workspace.start(Start(mode="create"))
    timer = READY | {"show": "always"}
    small = AURA | {"size": {"width": 36, "height": 36}}
    propose(
        state,
        type="create",
        icons=[timer] * 3 + [small] * 2,
        layout=dict(direction="grid", columns=3, spacing=0),
    )
    decide(state)
    state.select("node_2")
    text = "Give row two left padding so the icons look centred. Keep the icons touching."
    if with_grey:
        text = "Grey all three cooldown icons when ready. " + text
    prompt = ai.context(state, text)
    layout = {"direction": "grid", "alignment": "center"}
    assert json.loads(prompt)["capabilities"]["group_layout"]["center_rows"] == layout
    with pytest.raises(AuraError, match="group layout"):
        propose(
            state,
            type="revise",
            edits=[
                dict(type="edit", target=target, position=dict(x=x, y=-42))
                for target, x in (("node_5", 6), ("node_6", 42))
            ],
        )
    assert not state.pending and state.layout.alignment == "left"

    def model(messages, info):
        (tool,) = info.output_tools
        definitions = tool.parameters_json_schema["$defs"]
        edits = definitions["Revise"]["properties"]["edits"]["items"]
        assert {"not": {"required": ["position"]}} in edits["allOf"]
        assert "position" in definitions["Edit"]["properties"]
        for owner in ("Edit", "Cooldown"):
            props = definitions[owner]["properties"]
            assert "grey_when_ready" not in props
            assert {
                v["const"]: v["title"] for v in props["grey_when"]["oneOf"]
            } == cooldowns.GREY_LABEL
        design = dict(type="arrange", layout=layout)
        if with_grey:
            design.update(
                type="revise",
                edits=[dict(type="edit", target=f"node_{n}", grey_when="ready") for n in (2, 3, 4)],
            )
        reply = dict(
            kind="propose", unmet_request=None, base_revision=state.revision, design=design
        )
        return ModelResponse(parts=[ToolCallPart(tool.name, {"result": reply})])

    if pytestconfig.getoption("--m1-live"):
        agent = ai.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
    else:
        agent = ai.DeepSeek("offline")
        with agent.agent.override(model=FunctionModel(model)):
            result = asyncio.run(agent.respond(prompt))
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert state.pending
    rows = decide(state)["c"]
    assert state.layout.alignment == "center" and state.layout.spacing == 0
    assert [(rows[i]["xOffset"], rows[i]["yOffset"]) for i in (4, 5)] == [(30, -42), (66, -42)]
    assert all(
        cooldowns.grey_when(rows[i]) == ("ready" if with_grey else "never") for i in (1, 2, 3)
    )


def test_layout_change_with_identical_first_row_is_reviewable():
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[READY, AURA], layout=dict(direction="row", spacing=8))
    original = decide(state)
    propose(state, type="arrange", layout=dict(direction="grid", columns=2))
    assert "2 columns" in state.pending.changes[0]
    assert decide(state) == original
    propose(state, type="arrange", layout=dict(direction="grid", alignment="center"))
    assert "centred rows" in state.pending.changes[0]
    assert decide(state) == original
    propose(state, type="extend", icons=[READY])
    third = decide(state)["c"][3]
    assert (third["xOffset"], third["yOffset"]) == (28, -56)


def test_manual_member_move_stops_automatic_arrangement_but_moving_group_keeps_it():
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[READY, AURA], layout=dict(direction="column", spacing=9))
    decide(state)
    propose(state, type="edit", target="node_1", position=dict(x=10, y=-80))
    decide(state)
    state.turn(
        Turn(
            base_revision=state.revision,
            turn_id="local",
            text="add paladin/Judgement as cooldown ready",
        )
    )
    assert decide(state)["c"][3]["yOffset"] == -114
    propose(state, type="edit", target="node_3", position=dict(x=30, y=5))
    decide(state)
    assert "layout" not in json.loads(ai.context(state, "Another"))
    propose(state, type="extend", icons=[READY])
    rows = decide(state)["c"]
    assert (rows[2]["xOffset"], rows[2]["yOffset"]) == (30, 5)
