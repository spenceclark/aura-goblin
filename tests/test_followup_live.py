"""Synthetic prefixes isolate how the provider handles a specific follow-up.

Use --m1-live for the last provider step or the two complete conversations.
Context, API, budget and decoded export checks run in either mode.
"""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.workspace import summarize


def test_item_and_debuff_clarification_then_group_text_edit(pytestconfig, monkeypatch):
    """Separate a physical item from its related effect throughout one conversation."""
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools"))
    import replay_cases as runner

    steps = [
        runner.Step(
            request="Make a row of cooldowns for Superior Healing Potion, Greater Mana Potion, Healthstone and bandages. Include Recently Bandaged on me as a fifth icon. Ask which item and filter to use first."
        ),
        runner.Step(
            request="Heavy Mageweave Bandage and the 60 second option. Set all five countdowns to 16 px and build the row."
        ),
    ]
    final = "Now shrink all the countdown fonts by one pixel."
    supplies = [3928, 6149, 5509, 8545]
    icons = [
        dict(type="cooldown", source=dict(type="item", item_id=n), show="always") for n in supplies
    ]
    icons.append(
        dict(
            type="duration_aura",
            aura_type="debuff",
            unit="player",
            caster="any",
            match_by_duration=dict(operator="=", seconds=60),
        )
    )
    provider = ai.configured() if pytestconfig.getoption("--m1-live") else None
    if pytestconfig.getoption("--m1-live") and not provider:
        pytest.fail("Configure DeepSeek for live qualification")

    class Conversation:
        async def respond(self, prompt):
            data = json.loads(prompt)
            if data["request"] == steps[1].request:
                assert (
                    data["open_request"]["duration_options"][0]["match_by_duration"]["seconds"]
                    == 60
                )
            if data["request"] == final:
                assert [m["countdown"]["size"] for m in data["group"][1:]] == [16] * 5
            if provider:
                result = await provider.respond(prompt)
                if data["request"] == steps[0].request:
                    assert {h.kind for h in result.hits} == {"item", "spell"}
                return result
            if data["request"] == steps[0].request:
                hits = ai.gamedata.current().batch(
                    [("item", "bandages"), ("spell", "Recently Bandaged")], item_variants=False
                )
                assert {h.kind for h in hits} == {"item", "spell"}
                return ai.Result(
                    ai.Ask(
                        question="Which bandage item? Use the spell ID or the 60 second duration filter?"
                    ),
                    500,
                    Decimal("0.0001"),
                    hits=hits,
                )
            design = (
                dict(type="style_all", countdown={"size": 15})
                if data["request"] == final
                else dict(
                    type="create", icons=[icon | dict(countdown={"size": 16}) for icon in icons]
                )
            )
            return ai.Result(
                ai.Propose.model_validate(dict(base_revision=data["revision"], design=design)),
                500,
                Decimal("0.0001"),
            )

    with runner.isolated_app(Conversation(), attempts=3) as (app, path):
        result = runner.observe(app, final, path, steps=steps)
    assert result["prior_decisions"] == ["ask", "propose"] and result["decision"] == "propose"
    rows = [member["summary"] for member in result["icons"]]
    assert [row["source"]["item_id"] for row in rows[:-1]] == supplies
    assert rows[-1]["match_by_duration"] == {"operator": "=", "seconds": 60}
    assert rows[-1]["aura_type"] == "debuff" and rows[-1]["unit"] == "Player"
    assert [row["countdown"] for row in rows] == ["15 px"] * 5


def test_session_preference_after_creation_and_three_explanations(pytestconfig, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools"))
    import replay_cases as runner

    steps = [
        runner.Step(
            request="Please just acknowledge this preference for later without making any edits. I like my personal HUD icons to be 57 pixels square."
        ),
        runner.Step(
            request="Create my Rejuvenation buff on myself, only while active, at 42 pixels square for now."
        ),
        runner.Step(request="Does this track my own casts? Answer briefly."),
        runner.Step(request="What does active visibility mean? Just explain."),
        runner.Step(request="Can I move it later? Just explain."),
    ]
    final = "Resize the icon to my earlier preferred size."
    live = pytestconfig.getoption("--m1-live")
    provider = ai.configured() if live else None
    if live and not provider:
        pytest.fail("Configure DeepSeek for live qualification")

    class Assistant:
        async def respond(self, prompt):
            context = json.loads(prompt)
            if context["request"] == final:
                assert "57 pixels" in str(context["memory"])
                assert "57 pixels" not in str(context["previous"])
                assert context["icon"]["size"]["width"] == 42
            if provider:
                return await provider.respond(prompt)
            if context["request"] == steps[1].request:
                reply = ai.Propose.model_validate(
                    dict(
                        base_revision=0,
                        design=dict(
                            type="create",
                            icons=[
                                dict(
                                    type="aura",
                                    spell="druid/Rejuvenation",
                                    unit="player",
                                    caster="mine",
                                    visibility="active",
                                    size=dict(width=42, height=42),
                                )
                            ],
                        ),
                    )
                )
            elif context["request"] == final:
                reply = ai.Propose.model_validate(
                    dict(
                        base_revision=1,
                        design=dict(type="edit", target="root", size=dict(width=57, height=57)),
                    )
                )
            else:
                reply = ai.Explain(answer="Understood.")
            return ai.Result(reply, 100, Decimal("0.00001"))

    with runner.isolated_app(Assistant(), attempts=6) as (client, path):
        output = runner.observe(client, final, path, steps=steps)
    assert output["prior_decisions"] == ["explain", "propose", "explain", "explain", "explain"]
    assert output["decision"] == "propose"
    summary = output["icons"][0]["summary"]
    assert summary["width"] == summary["height"] == 57


class Script:
    def __init__(self, live):
        self.live = live
        self.steps = []
        self.last = None

    async def respond(self, prompt):
        if self.steps:
            return ai.Result(self.steps.pop(0), 100, Decimal("0.00001"))
        assert self.last is None, "unexpected additional request"
        self.last = json.loads(prompt)
        if self.live:
            result = await self.live.respond(prompt)
            assert result.cost is not None
            return result
        return ai.Result(self.expected, 200, Decimal("0.00002"))


@pytest.fixture
def run_case(pytestconfig, monkeypatch, tmp_path):
    live = pytestconfig.getoption("--m1-live")
    agent = Script(ai.configured() if live else None)
    if live and agent.live is None:
        pytest.fail("Configure DeepSeek for live qualification")
    monkeypatch.setattr(ai, "configured", lambda: agent)
    # Allow the scripted prefix and one complete turn, including lookup or repair.
    allowance = ai.RESERVE + ai.FOLLOWUP + 500
    ceiling = allowance * ai.PRICE_PER_MILLION
    monkeypatch.setenv("AURAGOBLIN_DAILY_USD", str(Decimal(ceiling) / 1_000_000))
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", str(allowance))
    path = tmp_path / "scenario.db"
    with TestClient(create_app(path)) as client:

        def run(messages, recipe=None):
            start = client.post("/sessions", json={"mode": "create", "recipe": recipe}).json()
            url = "/sessions/" + start["id"]
            for i, text in enumerate(messages):
                result = client.post(
                    url + "/turns",
                    json=dict(text=text, base_revision=0, turn_id=str(i), assisted=True),
                )
                assert result.status_code == 200, result.text
                view = client.get(url).json()
                assert view == result.json() and view["revision"] == 0
            assert agent.last["request"] == messages[-1]
            if not view["pending"]:
                return view, None
            approval = client.post(
                url + "/decisions",
                json=dict(proposal_id=view["pending"]["id"], accept=True, base_revision=0),
            )
            assert approval.status_code == 200
            return view, decode(
                client.post(url + "/export", json=dict(base_revision=1)).json()["paste"]
            )

        yield agent, run
    with closing(sqlite3.connect(path)) as db:
        spent, settled = db.execute("SELECT sum(micros), min(settled) FROM charges").fetchone()
        assert settled == 1 and spent <= ceiling


@pytest.mark.parametrize(
    ("when", "needle", "appearance"),
    [
        ("ready", 0, "greyed when ready and in colour during cooldown"),
        ("on_cooldown", 1, "in colour when available and grey with the timer while on CD"),
    ],
)
def test_ready_grey_uses_native_condition_instead_of_plain_visibility(
    run_case, when, needle, appearance
):
    agent, run = run_case
    agent.expected = ai.Propose.model_validate(
        dict(
            base_revision=0,
            design=dict(
                type="create",
                icons=[
                    dict(
                        type="cooldown",
                        spell="priest/Mind Blast",
                        show="always",
                        grey_when=when,
                    )
                ],
            ),
        )
    )
    _, doc = run([f"Make me a Mind Blast cooldown icon, {appearance}."])
    row = doc["d"]
    assert row["triggers"][1]["trigger"]["genericShowOn"] == "showAlways"
    assert row["conditions"][1]["check"] == {
        "trigger": 1,
        "variable": "onCooldown",
        "value": needle,
    }
    assert row["conditions"][1]["changes"][1] == {"property": "desaturate", "value": True}


def test_cooldown_and_missing_buff_glows(run_case):
    agent, run = run_case
    agent.expected = ai.Propose.model_validate(
        dict(
            base_revision=0,
            design=dict(
                type="create",
                icons=[
                    dict(
                        type="cooldown",
                        spell="priest/" + name,
                        show="always",
                        grey_when="on_cooldown",
                    )
                    for name in ("Shadow Word: Pain", "Mind Blast", "Power Word: Shield")
                ]
                + [
                    dict(
                        type="aura",
                        spell="priest/" + name,
                        unit="player",
                        aura_type="buff",
                        visibility="always",
                        glow_when_missing=True,
                    )
                    for name in ("Power Word: Fortitude", "Inner Fire")
                ],
            ),
        )
    )
    view, doc = run(
        [
            "Build a Priest HUD with Shadow Word: Pain, Mind Blast and Power Word: Shield "
            "cooldown icons, coloured when ready and grey while on CD. Add Power Word: "
            "Fortitude and Inner Fire buffs on me. Always show both and glow if missing."
        ]
    )
    assert doc, view["messages"][-1]
    assert len(doc["c"]) == 5
    for i, row in doc["c"].items():
        if i <= 3:
            assert row["conditions"][1]["check"] == dict(trigger=1, variable="onCooldown", value=1)
        else:
            summary = summarize(row, None)
            assert summary.glow_when_missing and not summary.glow
            assert summary.visibility == "Grey when missing"


def test_replace_expiry_glow_with_missing_reminder(run_case):
    agent, run = run_case
    agent.expected = ai.Propose.model_validate(
        dict(
            base_revision=0,
            design=dict(
                type="edit",
                target="root",
                visibility="always",
                glow_below="clear",
                glow_when_missing=True,
            ),
        )
    )
    view, doc = run(
        [
            "Replace the five-second warning. Always show this icon and glow only while the buff is missing."
        ],
        recipe="druid",
    )
    assert doc, view["messages"][-1]
    summary = summarize(doc["d"], None)
    assert summary.glow_when_missing and summary.glow is None
    assert summary.visibility == "Grey when missing"


def test_unsupported_missing_glow_on_bar_requires_consent(run_case):
    agent, run = run_case
    agent.expected = ai.Ask(question="A bar only shows the active buff. Would a glowing icon work?")
    view, doc = run(
        [
            "Make a progress bar for Renew on me. Keep the bar visible and make it glow "
            "whenever Renew is missing."
        ]
    )
    assert doc is None and not view["pending"]
    assert "bar" in view["messages"][-1]["text"].lower()


def test_deferred_answer_after_explanations(run_case):
    agent, run = run_case
    agent.steps = [
        ai.Ask(question="Which item?"),
        ai.Ask(question="How large should the two icons be?"),
        ai.Explain(answer="You can adjust the layout after creating the group."),
        ai.Explain(answer="A row places displays side by side."),
        ai.Explain(answer="Yes, approval can be undone."),
    ]
    agent.expected = ai.Propose.model_validate(
        dict(
            base_revision=0,
            design=dict(
                type="create",
                layout=dict(direction="row", spacing=8),
                icons=[
                    dict(
                        type="aura",
                        spell="druid/Rejuvenation",
                        unit="player",
                        caster="mine",
                        size=dict(width=54, height=54),
                    ),
                    dict(
                        type="cooldown",
                        source=dict(type="item", item_id=867530),
                        show="always",
                        size=dict(width=54, height=54),
                    ),
                ],
            ),
        )
    )
    _, doc = run(
        [
            "Make a row with an 8 px gap. First track my own Rejuvenation on me while active, then an always visible item cooldown.",
            "Use item ID 867530.",
            "Can I change the layout later?",
            "What does a row look like?",
            "Can I undo it?",
            "Make both icons 54 pixels square. Build that row now.",
        ]
    )
    assert "867530" not in str(agent.last["previous"]) and agent.last["open_request"]
    first, second = [summarize(row, None) for row in doc["c"].values()]
    assert first.spell == "Rejuvenation" and first.caster == "Mine only" and first.unit == "Player"
    assert (
        first.visibility == "While active"
        and second.source.item_id == 867530
        and second.show == "always"
    )
    assert first.width == first.height == second.width == second.height == 54
    assert second.x - first.x == 62 and second.y == first.y


@pytest.mark.parametrize("conflict", [False, True])
def test_live_response_to_a_rejected_design(run_case, conflict):
    agent, run = run_case

    def propose(**fields):
        return ai.Propose.model_validate(
            dict(base_revision=0, design=dict(type="edit", target="root", **fields))
        )

    agent.steps = [propose(visibility="missing", glow_below=3)]
    if conflict:
        agent.expected = ai.Ask(
            question="Missing buffs have no time left. Should the icon also show while active?"
        )
        question = "Can I make it appear only while the buff is missing and also glow in the last three seconds while it's active?"
    else:
        agent.expected = propose(visibility="active", glow_below=3)
        question = "Make it visible while active and glow during the last three seconds. Hide it when missing."
    view, doc = run([question], "druid")
    assert "validation" in agent.last
    if conflict:
        assert not view["pending"] and not view["answers"] and doc is None
    else:
        assert doc is not None, view["messages"][-1]["text"]
        summary = summarize(doc["d"], None)
        assert summary.visibility == "While active" and summary.glow == 3
