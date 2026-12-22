"""Static unit progress through the public design and proposal paths."""

import asyncio
import json

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue, resources
from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import SetResource, check_icon_edit, trigger_kind
from aura_goblin.serialization import AuraError, equal
from aura_goblin.validation import UnsupportedBehaviour
from aura_goblin.workspace import Decision, Navigate, Start, Workspace


def commit(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def change(state, **design):
    proposal = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Health, mana and Rejuvenation"), proposal)
    return commit(state)


def member(kind="mana", region="bar", **settings):
    return dict(
        type="resource",
        resource=dict(kind=kind, **settings),
        display=dict(type=region, color="#0000FF"),
    )


def create(**entry):
    state = Workspace.start(Start(mode="create"))
    return state, change(state, type="create", icons=[entry])["d"]


def edit(state, **fields):
    return change(state, type="edit", target="root", **fields)["d"]


@pytest.mark.parametrize(
    "kind,code",
    [
        ("health", None),
        ("primary", None),
        ("mana", 0),
        ("rage", 1),
        ("focus", 2),
        ("energy", 3),
        ("combo_points", 4),
    ],
)
@pytest.mark.parametrize("region", ["bar", "text"])
def test_native_resources(kind, code, region):
    state, row = create(**member(kind, region))
    trigger = row["triggers"][1]["trigger"]
    expected = dict(
        type="unit", unit="player", use_unit=True, event="Health" if kind == "health" else "Power"
    )
    if code is not None:
        expected.update(use_powertype=True, powertype=code)
    assert equal(trigger, expected) and row["triggers"]["activeTriggerMode"] == -10
    if region == "bar":
        assert row["progressSource"] == {1: -1, 2: ""} and not row["inverse"]
        assert row["barColor"] == {1: 0, 2: 0, 3: 1, 4: 1}
        layer = row["subRegions"][3]
        assert layer["text_text"] == "%value" and layer["text_visible"]
        assert layer["anchor_point"] == layer["text_selfPoint"] == "CENTER"
        assert layer["text_anchorXOffset"] == layer["text_anchorYOffset"] == 0
    else:
        assert row["displayText"] == "%value" and row["fixedWidth"] == row["width"]
    opened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    data = json.loads(ai.context(opened, "Explain"))
    assert data["icon"]["resource"]["kind"] == kind
    metrics = data["capabilities"]["selected_trigger"]["allowed_metrics"]
    assert metrics == (
        ["current", "percent", "deficit", "maximum"] if kind == "combo_points" else ["maximum"]
    )
    assert "spell" not in data["icon"] and "conditions" in data["capabilities"]["selected_fields"]
    assert "remaining time" not in opened.summary().description


@pytest.mark.parametrize("region", ["bar", "text"])
def test_rebind_preserving_style_and_undo(region):
    state, initial = create(**member("health", region, unit="target", value="percent"))

    def binding(row):
        return row["displayText"] if region == "text" else row["subRegions"][3]["text_text"]

    assert binding(initial) == "%percenthealth%%"
    settings = dict(kind="primary")
    if region == "bar":
        settings.update(value_text=dict(size=18, anchor="RIGHT", color="#FFABCD"))
    styled = edit(state, resource=settings, display=dict(type=region, alpha=0.6))
    assert binding(styled) == "%percentpower%%" and styled["uid"] == initial["uid"]
    assert "percenthealth" not in str(styled)
    if region == "bar":
        assert styled["subRegions"][3]["text_fontSize"] == 18
    checkpoint = state.export_paste()
    state = Workspace.start(Start(mode="edit", paste=checkpoint))
    fixed = edit(state, resource=dict(kind="mana", value="maximum"), load=dict(combat=True))
    assert binding(fixed) == "%total" and "percentpower" not in str(fixed)
    assert fixed["triggers"][1]["trigger"]["unit"] == "target"
    assert fixed["load"]["use_combat"] and fixed["alpha"] == 0.6
    if region == "bar":
        assert fixed["subRegions"][3]["anchor_point"] == "RIGHT"
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert state.export_paste() == checkpoint
    both = edit(state, resource=dict(value="current_max"))
    assert binding(both) == "%value / %total"


def test_mixed_hud_and_revise():
    state = Workspace.start(Start(mode="create"))
    old = change(
        state,
        type="create",
        icons=[
            dict(type="aura", spell="druid/Rejuvenation", unit="player"),
            member("health"),
            member("primary", "text"),
        ],
    )
    after = change(
        state,
        type="revise",
        edits=[dict(type="edit", target="node_3", resource=dict(value="percent"))],
    )
    assert equal(old["c"][1], after["c"][1]) and equal(old["c"][3], after["c"][3])
    assert after["c"][2]["subRegions"][3]["text_text"] == "%percenthealth%%"
    assert json.loads(ai.context(state, "edit"))["group"][2]["resource"]["kind"] == "health"


@pytest.mark.parametrize(
    "bad",
    [
        dict(countdown=dict(size=14)),
        dict(visibility="always"),
        dict(glow_below=3),
        dict(conditions=[dict(when="present", effects=[dict(property="alpha", value=0.5)])]),
        dict(display=dict(type="bar", progress="elapsed")),
        dict(display=dict(type="bar", time_text=dict(size=16))),
        dict(display=dict(type="bar", icon=True)),
        dict(resource=dict(kind="combo_points", unit="target")),
    ],
)
def test_no_timer_or_threshold_substitution(bad):
    state, row = create(**member())
    with pytest.raises(UnsupportedBehaviour):
        edit(state, **bad)
    assert not state.pending and equal(decode(state.export_paste())["d"], row)


def test_unknown_native_data_and_tampering():
    state, row = create(**member())
    for update in (
        {"use_powertype": False},
        {"powertype": False},
        {"use_power": True},
        {"unit": "focus"},
    ):
        entry = row["triggers"][1]
        changed = entry | dict(trigger=entry["trigger"] | update)
        with pytest.raises(AuraError):
            trigger_kind(row | dict(triggers=row["triggers"] | {1: changed}))
    with pytest.raises(AuraError):
        trigger_kind(row | dict(inverse=True))
    op = SetResource(op="set_resource", resource=resources.ResourceSettings(value="maximum"))
    edited = edit(state, resource=dict(value="maximum"))
    with pytest.raises(AuraError):
        check_icon_edit(row, edited | dict(width=19), (op,))
    with pytest.raises(ValidationError):
        create(**member("alternate"))


def test_discovery():
    for word, event in [("mana", "Power"), ("health", "Health")]:
        result = catalogue.discover("trigger", word)
        assert any(
            m["id"] == event and m["writable"] and m["via"] == "resource" for m in result["matches"]
        )
    for region, kind, variable, effect in (
        ("bar", "mana", "percentpower", "bar_color"),
        ("text", "health", "percenthealth", "text_color"),
    ):
        results = catalogue.discover(
            "condition", "", selected="resource", region=region, resource={"kind": kind}
        )
        assert len(json.dumps(results).encode()) <= catalogue.MAX_LOOKUP
        assert {m["when"] for m in results["matches"]} == {
            "resource_current",
            "resource_percent",
            "resource_deficit",
        }
        match = next(m for m in results["matches"] if m["id"] == variable)
        assert match["writable"] and match["properties"] == ["alpha", effect]
        assert catalogue.discover("condition", variable)["matches"][0]["when"] == "resource_percent"
    assert ai.RESERVE + ai.FOLLOWUP <= 30_000
    assert resources.controls()["kind"] == ("health", "primary", *resources.POWER)


@pytest.mark.parametrize("case", ["mana", "target", "switch", "unsupported"])
def test_resource_conversation(case, pytestconfig):
    state = Workspace.start(Start(mode="create"))
    if case in ("switch", "unsupported"):
        state, before = create(**member())
    request, design = {
        "mana": (
            "Create a blue (#0000FF) mana bar showing my current mana as a number centred on it.",
            dict(type="create", icons=[member()]),
        ),
        "target": (
            "Show my target's health percentage as standalone text.",
            dict(type="create", icons=[member("health", "text", unit="target", value="percent")]),
        ),
        "switch": (
            "Change this same bar to follow my active power type as I change forms. Keep the colour and label.",
            dict(type="edit", target="root", resource=dict(kind="primary")),
        ),
        "unsupported": (
            "Make the mana trigger itself inactive at or above 30% mana. Hiding the bar with opacity is not acceptable.",
            None,
        ),
    }[case]
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider
        prompt = ai.context(state, request)
        result = asyncio.run(provider.respond(prompt))
        ai.handle_reply(state, prompt, result.reply, result.hits)
        if case == "unsupported":
            assert isinstance(result.reply, ai.Ask | ai.Explain) and not state.pending
            return
        assert state.pending, result.reply.model_dump(exclude_none=True)
        row = commit(state)["d"]
    elif design:
        row = change(state, **design)["d"]
    else:
        with pytest.raises(ValidationError):
            edit(state, resource=dict(below_percent=30))
        return
    trigger = row["triggers"][1]["trigger"]
    if case == "target":
        assert trigger["unit"] == "target" and row["displayText"] == "%percenthealth%%"
    else:
        assert row["barColor"] == {1: 0, 2: 0, 3: 1, 4: 1}
        layer = row["subRegions"][3]
        assert (
            layer["text_text"] == "%value"
            and layer["anchor_point"] == "CENTER"
            and layer["text_visible"]
        )
        if case == "switch":
            assert row["uid"] == before["uid"] and "powertype" not in trigger
        else:
            assert trigger["powertype"] == 0 and trigger["use_powertype"]


def threshold(metric, op, value, **effects):
    return dict(
        when="resource_" + metric,
        op=op,
        value=value,
        effects=[dict(property=k, value=v) for k, v in effects.items()],
    )


def test_layer_resource_conditions_across_turns(pytestconfig):
    state = Workspace.start(Start(mode="create"))
    provider = ai.configured() if pytestconfig.getoption("--m1-live") else None
    if pytestconfig.getoption("--m1-live"):
        assert provider
    colours = [
        threshold("percent", "<", 50, bar_color="#FFFF00"),
        threshold("percent", "<", 20, bar_color="#FF0000"),
    ]
    hide = threshold("percent", ">=", 100, alpha=0)
    with asyncio.Runner() as runner:
        for index, (question, design) in enumerate(
            (
                (
                    "Make a blue (#0000FF) mana bar with my current mana as a number. Turn the fill yellow (#FFFF00) under 50%, red (#FF0000) under 20%.",
                    dict(type="create", icons=[member() | dict(conditions=colours)]),
                ),
                (
                    "Keep those colours and hide the entire bar visually when at full mana. Keep the trigger active.",
                    dict(type="edit", target="root", conditions=[*colours, hide]),
                ),
            )
        ):
            prompt = ai.context(state, question)
            if provider:
                result = runner.run(provider.respond(prompt))
                ai.handle_reply(state, prompt, result.reply, result.hits)
            else:
                reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
                ai.handle_reply(state, prompt, reply)
            row = commit(state)["d"]
            rules = [r.model_dump(mode="json") for r in state.summary().conditions]
            assert row["barColor"] == {1: 0, 2: 0, 3: 1, 4: 1}
            if index == 0:
                assert rules == colours
                initial = row
            else:
                assert row["uid"] == initial["uid"] and equal(row["triggers"], initial["triggers"])
                hidden = [r for r in rules if r["effects"][0]["property"] == "alpha"]
                assert hidden in ([hide], [hide | dict(op="==")])
                assert [r for r in rules if r not in hidden] == colours


def test_threshold_order_rebinding_and_undo():
    rules = [
        threshold("percent", "<", 50, bar_color="#FFFF00"),
        threshold("percent", "<", 20.5, bar_color="#FF0000", alpha=0.9),
        threshold("current", "==", 0, alpha=0),
        threshold("deficit", ">=", 250, alpha=0.6),
    ]
    state, row = create(**member("health"), conditions=rules)
    assert row["conditions"][2] == dict(
        linked=False,
        check=dict(trigger=1, variable="percenthealth", op="<", value=20.5),
        changes={
            1: dict(property="barColor", value={1: 1, 2: 0, 3: 0, 4: 1}),
            2: dict(property="alpha", value=0.9),
        },
    )
    assert row["conditions"][3]["check"]["value"] == 0
    paste = state.export_paste()
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert "still tracking" in state.summary().description
    assert "20.5%" in state.summary().description
    assert json.loads(ai.context(state, "explain"))["icon"]["conditions"] == rules
    updated = edit(
        state,
        resource=dict(kind="primary", value="percent"),
        display=dict(type="bar", color="#00FF00"),
    )
    assert [updated["conditions"][i]["check"]["variable"] for i in range(1, 5)] == [
        "percentpower",
        "percentpower",
        "power",
        "deficit",
    ]
    assert updated["barColor"] == {1: 0, 2: 1, 3: 0, 4: 1}
    assert updated["uid"] == row["uid"]
    assert not edit(state, conditions=[])["conditions"]
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert equal(decode(state.export_paste())["d"], updated)
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert state.export_paste() == paste


def test_target_conditions_check_final_load_and_rule_together():
    absolute = [threshold("deficit", ">", 100, text_color="#FF0000")]
    state, row = create(
        **member("health", "text", unit="target"), load={"combat": False}, conditions=absolute
    )
    assert row["conditions"][1]["changes"][1]["property"] == "color"
    for combat in (True, "clear"):
        with pytest.raises(UnsupportedBehaviour):
            edit(state, load={"combat": combat})
        assert not state.pending
    safe = [threshold("percent", "~=", 100, text_color="#AAAAAA")]
    edited = edit(state, load={"combat": True}, conditions=safe)
    assert edited["load"]["use_combat"]
    with pytest.raises(UnsupportedBehaviour):
        edit(state, conditions=absolute)
    edit(state, resource=dict(unit="player"), conditions=absolute)
    with pytest.raises(UnsupportedBehaviour):
        edit(state, resource=dict(unit="target"))
    assert not state.pending


def test_scoped_threshold_schema():
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    def check(messages, info):
        (tool,) = info.output_tools
        defs = tool.parameters_json_schema["$defs"]
        assert defs["Edit"]["properties"]["conditions"]["$ref"] == "#/$defs/ResourceRules"
        assert defs["ResourceRules"]["items"] == {"$ref": "#/$defs/ResourceRule"}
        assert defs["ResourceRules"]["maxItems"] == 8
        assert "time_text" not in defs["ResourceBar"]["properties"]
        assert "progress" not in defs["ResourceBar"]["properties"]
        assert "time_format" not in defs["ResourceText"]["properties"]
        assert set(defs["ResourceRule"]["required"]) == {"when", "op", "value", "effects"}
        assert set(defs["Comparison"]["enum"]) == {"==", "~=", ">", ">=", "<", "<="}
        return ModelResponse(
            parts=[ToolCallPart(tool.name, {"result": {"kind": "explain", "answer": "Checked"}})]
        )

    agent = ai.DeepSeek("offline-placeholder")
    state, _ = create(**member())
    with agent.agent.override(model=FunctionModel(check)):
        asyncio.run(agent.respond(ai.context(state, "Explain")))


def test_resource_trigger_filter_roundtrip_and_removal():
    filters = [
        dict(metric="maximum", op=">=", value=100),
        dict(metric="maximum", op="<", value=900),
    ]
    state, row = create(
        **member("health", filters=filters), conditions=[threshold("percent", ">", 90, alpha=0.3)]
    )
    trigger = row["triggers"][1]["trigger"]
    assert trigger["use_maxhealth"] and trigger["maxhealth"] == {1: "100", 2: "900"}
    assert trigger["maxhealth_operator"] == {1: ">=", 2: "<"}
    assert "Active only when" in state.summary().description
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert json.loads(ai.context(state, "explain"))["icon"]["resource"]["filters"] == filters
    rebound = edit(state, resource=dict(kind="mana"))
    assert rebound["triggers"][1]["trigger"]["maxpower"] == trigger["maxhealth"]
    with pytest.raises(UnsupportedBehaviour):
        edit(state, resource=dict(unit="target"))
    edited = edit(state, resource=dict(filters=[], unit="target"))
    assert "maxpower" not in edited["triggers"][1]["trigger"] and edited["conditions"]


def test_combo_points_in_hud():
    filters = [
        dict(metric="current", op=">=", value=3),
        dict(metric="percent", op="<=", value=80.5),
        dict(metric="deficit", op="==", value=1),
    ]
    state = Workspace.start(Start(mode="create"))
    rules = [threshold("current", ">=", 4, text_color="#00FF00")]
    row = change(
        state,
        type="create",
        icons=[
            member("health"),
            member("combo_points", "text", filters=filters) | dict(conditions=rules),
        ],
    )
    trigger = row["c"][2]["triggers"][1]["trigger"]
    assert (
        trigger["power"] == {1: "3"}
        and trigger["percentpower"] == {1: "80.5"}
        and trigger["deficit"] == {1: "1"}
    )
    group = json.loads(ai.context(state, "explain"))["group"]
    assert group[2]["conditions"] == rules and group[2]["resource"]["filters"] == filters
    updated = change(
        state, type="revise", edits=[dict(type="edit", target="node_3", conditions=[])]
    )
    assert equal(row["c"][1], updated["c"][1])
    assert not updated["c"][2]["conditions"] and equal(
        updated["c"][2]["triggers"], row["c"][2]["triggers"]
    )


@pytest.mark.parametrize(
    "rule",
    [
        threshold("percent", "<", -1, alpha=0),
        threshold("percent", ">", 100.01, alpha=0),
        threshold("current", "<", 1.5, alpha=0),
        threshold("deficit", "=", 10, alpha=0),
        threshold("percent", "==", True, alpha=0),
        threshold("percent", "<", 1, background_color="#000000"),
        threshold("current", "<", 10, alpha=1.01),
        threshold("percent", "<", 10),
    ],
)
def test_invalid_thresholds(rule):
    with pytest.raises(ValidationError):
        create(**member(), conditions=[rule])


def test_reject_incompatible_effects_filters_and_malformed_imports():
    state, row = create(**member(), conditions=[threshold("current", "<", 10, alpha=0)])
    with pytest.raises(UnsupportedBehaviour):
        edit(state, conditions=[threshold("current", "<", 2, text_color="#00FF00")])
    low = dict(metric="percent", op="<", value=30)
    with pytest.raises(UnsupportedBehaviour):
        edit(state, resource=dict(filters=[low]))
    with pytest.raises(AuraError):
        edit(state, resource=dict(kind="combo_points", filters=[low] * 3))
    assert not state.pending
    cond = row["conditions"][1]
    for patch in (dict(trigger=2), dict(variable="health"), dict(extra=True), dict(value="10")):
        with pytest.raises(AuraError):
            trigger_kind(row | dict(conditions={1: cond | dict(check=cond["check"] | patch)}))
    with pytest.raises(AuraError):
        trigger_kind(row | dict(conditions={1: cond | dict(linked=True)}))


@pytest.mark.parametrize("case", ["low", "hide", "target_text", "points"])
def test_threshold_conversation(case, pytestconfig):
    member_spec, request, expected = {
        "low": (
            member("health"),
            "Turn the health bar fill red (#FF0000) below 25% health.",
            dict(conditions=[threshold("percent", "<", 25, bar_color="#FF0000")]),
        ),
        "hide": (
            member(),
            "Hide this mana bar visually at or above 30% mana. Keep tracking it.",
            dict(conditions=[threshold("percent", ">=", 30, alpha=0)]),
        ),
        "target_text": (
            member("health", "text", unit="target"),
            "Make the target health text yellow (#FFFF00) at or below 40% health.",
            dict(conditions=[threshold("percent", "<=", 40, text_color="#FFFF00")]),
        ),
        "points": (
            member("combo_points"),
            "Only activate the trigger with 3 or more combo points.",
            dict(resource=dict(filters=[dict(metric="current", op=">=", value=3)])),
        ),
    }[case]
    state, before = create(**member_spec)
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider
        prompt = ai.context(state, request)
        result = asyncio.run(provider.respond(prompt))
        ai.handle_reply(state, prompt, result.reply, result.hits)
        assert state.pending, result.reply.model_dump(exclude_none=True)
        row = commit(state)["d"]
    else:
        row = edit(state, **expected)
    assert before["uid"] == row["uid"]
    if "conditions" in expected:
        assert equal(before["triggers"], row["triggers"])
        assert [r.model_dump(mode="json") for r in state.summary().conditions] == expected[
            "conditions"
        ]
    else:
        assert not row["conditions"]
        assert (
            json.loads(ai.context(state, "explain"))["icon"]["resource"]["filters"]
            == expected["resource"]["filters"]
        )
