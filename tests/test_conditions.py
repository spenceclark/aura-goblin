"""General FA rule behaviour through the same create, revise and approval paths as the model."""

import asyncio
import json

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue, conditions
from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import SetConditions, check_icon_edit, trigger_kind
from aura_goblin.serialization import AuraError, equal
from aura_goblin.validation import DesignError, UnsupportedBehaviour
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

AURA = dict(type="aura", spell="druid/Rejuvenation", unit="player")
CD = dict(type="cooldown", source=dict(type="item", item_id=13446), show="always")


def rule(when, op=None, value=None, **effects):
    data = dict(when=when, effects=[dict(property=k, value=v) for k, v in effects.items()])
    if op is not None:
        data.update(op=op, value=value)
    return data


def commit(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())["d"]


def change(state, design):
    proposal = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Rejuvenation or item 13446"), proposal)
    return commit(state)


def create(source=AURA, **fields):
    state = Workspace.start(Start(mode="create"))
    return state, change(state, dict(type="create", icons=[source | fields]))


def edit(state, **fields):
    return change(state, dict(type="edit", target="root", **fields))


def reopen(state):
    return Workspace.start(Start(mode="edit", paste=state.export_paste()))


def test_order_reopen_partial_edit_clear_and_undo():
    rules = [
        rule("remaining_percent", "<", 50, timer_color="#FFFF00", timer_visible=True),
        rule("remaining_percent", "<", 20, timer_color="#FF0000"),
        rule("missing", alpha=0.4, border_color="#00BBFF"),
    ]
    state, row = create(
        conditions=rules,
        countdown=dict(size=18),
        glow_below=4,
        glow_when_missing=True,
        visibility="always",
        border=dict(visible=True),
    )
    assert len(row["conditions"]) == 6
    assert [row["conditions"][n]["check"]["value"] for n in (4, 5)] == [50, 20]
    for n, kind in ((4, "subtext"), (5, "subtext"), (6, "subborder")):
        path = row["conditions"][n]["changes"][2 if n == 6 else 1]["property"]
        assert row["subRegions"][int(path.split(".")[1])]["type"] == kind
    state = reopen(state)
    assert json.loads(ai.context(state, "Explain"))["icon"]["conditions"] == rules
    assert state.summary().glow_when_missing
    styled = edit(state, countdown=dict(font="Arial Narrow"))
    assert equal(styled["conditions"], row["conditions"])
    cleared = edit(state, conditions=[])
    assert len(cleared["conditions"]) == 3 and state.summary().glow == 4
    assert "Cleared conditional effects" in " ".join(state.latest)
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert equal(decode(state.export_paste())["d"], styled)


def test_cooldown_layer_rebinding_and_shortcut_preservation():
    state, before = create(
        CD,
        grey_when="ready",
        countdown=dict(size=14),
        conditions=[rule("on_cooldown", timer_color="#FFAABB", alpha=0.6)],
    )
    state = reopen(state)
    assert state.summary().grey_when == "ready"
    after = edit(state, inventory_count=13446)
    for row, index in ((before, 2), (after, 3)):
        assert row["conditions"][2]["changes"][1]["property"] == f"sub.{index}.text_color"
        assert row["subRegions"][index]["text_text"] == "%p"
        assert row["conditions"][1]["check"]["value"] == 0
    counted = edit(state, conditions=[rule("ready", count_color="#AAAAAA")])
    assert counted["conditions"][2]["changes"][1]["property"] == "sub.2.text_color"
    with pytest.raises(DesignError):
        edit(state, inventory_count="clear")
    assert not state.pending and equal(decode(state.export_paste())["d"], counted)
    assert len(edit(state, inventory_count="clear", conditions=[])["conditions"]) == 1


@pytest.mark.parametrize("when", conditions.TIMES)
def test_standalone_timer(when):
    state, row = create(
        display=dict(type="text", format="remaining"),
        conditions=[rule(when, ">=", 10, text_color="#112233")],
    )
    assert row["conditions"][1]["check"] == dict(
        variable=conditions.TIMES[when], op=">=", value=10, trigger=1
    )
    assert row["conditions"][1]["changes"][1]["property"] == "color"
    assert equal(
        edit(reopen(state), display=dict(type="text", font_size=20))["conditions"],
        row["conditions"],
    )


def test_group_rules_keep_targets_after_revise():
    state = Workspace.start(Start(mode="create"))
    change(state, dict(type="create", icons=[AURA, CD]))
    change(
        state,
        dict(
            type="revise",
            edits=[
                dict(type="edit", target="node_2", conditions=[rule("present", alpha=0.65)]),
                dict(
                    type="edit", target="node_3", conditions=[rule("ready", icon_color="#00FFFF")]
                ),
            ],
        ),
    )
    rows = decode(reopen(state).export_paste())["c"]
    assert [rows[i]["conditions"][1]["check"]["variable"] for i in (1, 2)] == [
        "faAuraActive",
        "onCooldown",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        rule("ready", "<", 10, alpha=0.5),
        rule("remaining_percent", "<", 101, timer_visible=True),
        rule("elapsed_seconds", ">", 20, timer_visible=False),
        rule("remaining_seconds", timer_visible=False),
        rule("ready", icon_color="blue"),
        rule("present", alpha=2),
        rule("ready", desaturate=1),
        rule("missing", **{"sub.2.glow": True}),
        rule("ready", customcode="anything"),
        dict(when="ready", effects=[]),
        dict(when="ready", effects=[dict(property="alpha", value=0.4)] * 2),
    ],
)
def test_no_arbitrary_properties_or_invalid_values(bad):
    with pytest.raises(ValidationError):
        conditions.Rule.model_validate(bad)


@pytest.mark.parametrize(
    "source,fields,expected",
    [
        (AURA, dict(conditions=[rule("ready", alpha=0.25)]), UnsupportedBehaviour),
        (
            CD,
            dict(conditions=[rule("remaining_seconds", "<", 5, timer_visible=True)]),
            UnsupportedBehaviour,
        ),
        (AURA, dict(conditions=[rule("missing", alpha=0.25)]), DesignError),
        (AURA, dict(conditions=[rule("present", border_visible=True)]), DesignError),
        (
            AURA,
            dict(conditions=[rule("remaining_seconds", "<", 5, icon_color="#000000")]),
            UnsupportedBehaviour,
        ),
        (
            AURA,
            dict(
                countdown=dict(red_below=4),
                conditions=[rule("remaining_seconds", "<", 3, timer_color="#FFAA00")],
            ),
            DesignError,
        ),
        (
            AURA,
            dict(
                countdown=dict(red_below=4),
                conditions=[rule("remaining_percent", "<", 30, timer_visible=False)],
            ),
            UnsupportedBehaviour,
        ),
        (
            AURA,
            dict(
                countdown=dict(size=14),
                conditions=[
                    rule("elapsed_seconds", "<", 3, timer_visible=True),
                    rule("remaining_seconds", "<", 3, timer_color="#FFAA00"),
                ],
            ),
            UnsupportedBehaviour,
        ),
        (
            CD,
            dict(grey_when="ready", conditions=[rule("on_cooldown", desaturate=True)]),
            DesignError,
        ),
    ],
)
def test_reject_incompatible_requests(source, fields, expected):
    with pytest.raises(expected):
        create(source, **fields)


def test_unknown_native_rules_and_tampered_edits_are_rejected():
    state, row = create(conditions=[rule("present", alpha=0.7)])
    entry = row["conditions"][1]
    for tamper in (
        dict(linked=True),
        dict(check=entry["check"] | {"trigger": 2}),
        dict(changes={1: dict(property="sub.9.text_visible", value=True)}),
        dict(extra=True),
    ):
        with pytest.raises(AuraError):
            trigger_kind(row | dict(conditions={1: entry | tamper}))
    op = SetConditions(op="set_conditions", conditions=state.summary().conditions)
    with pytest.raises(AuraError):
        check_icon_edit(row, row | dict(width=100), (op,))
    with pytest.raises(AuraError):
        check_icon_edit(row, row | dict(conditions={}), (op,))


def test_rule_arrays_and_threshold_constraints_in_the_model_schema():
    definitions = ai.Response.model_json_schema()["$defs"]
    assert definitions["Rules"]["maxItems"] == 8
    spec = definitions["Rule"]
    assert spec["properties"]["effects"]["minItems"] == 1
    assert spec["properties"]["effects"]["maxItems"] == 8
    assert set(spec["if"]["properties"]["when"]["enum"]) == set(conditions.TIMES)
    assert spec["then"]["required"] == ["op", "value"]
    with pytest.raises(ValidationError):
        SetConditions.model_validate(
            dict(op="set_conditions", conditions=[rule("ready", alpha=0.5)] * 9)
        )


def test_discovery_scopes_time_and_state_effects():
    for when, native in conditions.TIMES.items():
        match = catalogue.discover("condition", native, selected="aura", region="bar")["matches"][0]
        assert match["writable"] and match["when"] == when and match["comparisons"] == ["<", ">="]
        assert match["properties"] == ["timer_color", "timer_visible"]
        assert not catalogue.discover("condition", native, selected="cooldown")["matches"][0][
            "writable"
        ]
    result = catalogue.discover("condition", "on_cooldown", selected="cooldown", region="bar")
    assert "bar_color" in result["matches"][0]["properties"]
    assert len(json.dumps(result).encode()) <= catalogue.MAX_LOOKUP


@pytest.mark.parametrize("case", ["thresholds", "bar", "unsupported"])
def test_rule_conversation(case, pytestconfig):
    if case == "bar":
        state, before = create(CD, display=dict(type="bar"))
        request = "Make this bar green (#00FF00) when ready and blue (#0000FF) while on cooldown. Leave its base colour alone."
        rules = [rule("ready", bar_color="#00FF00"), rule("on_cooldown", bar_color="#0000FF")]
    else:
        state, before = create(countdown=dict(size=14))
        request = "Make the countdown digits yellow (#FFFF00) below 50% remaining and red (#FF0000) below 20% remaining."
        rules = [
            rule("remaining_percent", "<", 50, timer_color="#FFFF00"),
            rule("remaining_percent", "<", 20, timer_color="#FF0000"),
        ]
        if case == "unsupported":
            request = "Tint the whole icon purple when less than 30 percent remains."
            rules = [rule("remaining_percent", "<", 30, icon_color="#800080")]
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
        row = commit(state)
    elif case == "unsupported":
        with pytest.raises(UnsupportedBehaviour):
            edit(state, conditions=rules)
        return
    else:
        row = edit(state, conditions=rules)
    assert equal(before["triggers"], row["triggers"])
    parsed = [
        r.model_dump(mode="json", exclude_none=True) for r in reopen(state).summary().conditions
    ]
    assert parsed == rules or (case == "bar" and parsed == rules[::-1])
    if case == "bar":
        assert equal(before["barColor"], row["barColor"])
