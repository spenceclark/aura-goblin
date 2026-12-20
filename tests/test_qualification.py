"""A01–A05 and the spec example session, offline or via the pinned model."""

import hashlib
import json
import math
import re
import sqlite3
import time
from contextlib import closing
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.budget import MAX_MICROS
from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import decode
from aura_goblin.compatibility import PACK
from aura_goblin.editing import (
    AddAura,
    Arrange,
    Caster,
    Glow,
    MakeCopy,
    Offset,
    Proposal,
    Reorder,
    Resize,
    Texts,
    TrackCooldown,
    TrackSpell,
    recipe_of,
)
from aura_goblin.history import History
from aura_goblin.paladin import judgement_icon, seal_tracker
from aura_goblin.serialization import equal

CAP = 250000
EXPECTED = [
    ai.Propose(
        base_revision=0,
        operations=[Resize(op="resize", width=62, height=62)],
        rationale="Enlarge the icon.",
    ),
    ai.Explain(
        answer="Your 62 px Rejuvenation icon tracks your own casts on yourself. It glows below five seconds and disappears on expiry."
    ),
    ai.Ask(question="Show only your Judgements, or ones from any Paladin?"),
    ai.Propose(
        base_revision=0,
        operations=[Caster(op="set_caster", caster="any")],
        rationale="Include other Paladins.",
    ),
    ai.Ask(
        question="A timed sound at two seconds is unsupported. Would you like just the five-second glow?"
    ),
    ai.Propose(
        base_revision=0,
        operations=[
            Glow(op="set_expiry_glow", below_seconds=5),
            Offset(op="set_screen_offset", x=0, y=-80),
        ],
        rationale="Glow and move.",
    ),
    ai.Ask(question="When Rejuvenation ends, should the icon disappear or stay grey?"),
    ai.Ask(
        question="The Modern timer cannot play a sound at two seconds. Would you like red countdown text at two seconds instead, or just the glow?"
    ),
    ai.Propose(
        base_revision=0,
        operations=[Offset(op="set_screen_offset", x=0, y=-80)],
        rationale="Move below centre.",
    ),
    ai.Propose(
        base_revision=0,
        operations=[Resize(op="resize", target="node_3", width=52, height=40)],
        rationale="Resize the selected display.",
    ),
    ai.Propose(
        base_revision=0,
        operations=[MakeCopy(op="make_copy")],
        rationale="Separate copy.",
    ),
    ai.Propose(
        base_revision=0,
        operations=[
            TrackSpell(
                op="track_spell", spell="paladin/Blessing of Might", unit="player", caster="any"
            )
        ],
        rationale="Track Blessing of Might.",
    ),
    ai.Ask(question="Power Word: Fortitude or Prayer of Fortitude?"),
    ai.Propose(
        base_revision=0,
        operations=[
            TrackSpell(
                op="track_spell", spell="priest/Power Word: Fortitude", unit="player", caster="any"
            )
        ],
        rationale="Track Power Word: Fortitude.",
    ),
    ai.Propose(
        base_revision=0,
        operations=[
            TrackSpell(op="track_spell", spell="warlock/Corruption", unit="target", caster="mine")
        ],
        rationale="Track your Corruption.",
    ),
    ai.Propose(
        base_revision=0,
        operations=[TrackSpell(op="track_spell", spell="id/1234321", unit="player", caster="any")],
        rationale="Track spell 1234321.",
    ),
    ai.Ask(question="What is the buff's spell ID?"),
    ai.Propose(
        base_revision=0,
        operations=[TrackCooldown(op="track_cooldown", spell="paladin/Judgement", show="ready")],
        rationale="Judgement cooldown, shown when ready.",
    ),
    ai.Ask(question="Track the Power Word: Shield buff on you, or its cooldown?"),
    ai.Propose(
        base_revision=0,
        operations=[
            TrackSpell(
                op="track_spell", spell="paladin/Blessing of Might", unit="player", caster="any"
            ),
            AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown", show="ready"),
            Arrange(op="arrange", layout="row"),
        ],
        rationale="A two-icon Paladin row.",
    ),
    ai.Propose(
        base_revision=0,
        operations=[
            AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown", show="always")
        ],
        rationale="Add the Judgement cooldown.",
    ),
    ai.Ask(question="Track your Judgement debuffs on the target, or Judgement's cooldown?"),
    ai.Propose(
        base_revision=2,
        operations=[Reorder(op="reorder", target="node_4", position=1)],
        rationale="Move Holy Strike first.",
    ),
    ai.Propose(
        base_revision=1,
        operations=[Texts(op="set_texts", target="node_2", label=False)],
        rationale="Hide the seal's text label.",
    ),
]
LABELS = ["A01.1", "A01.2", "A02.1", "A02.2", "A03.1", "A03.2", "EX.1", "EX.2", "EX.3"]
LABELS += ["A04.1", "A05.1", "C01.1", "C02.1", "C02.2", "C03.1", "C04.1", "C05.1"]
LABELS += ["C06.1", "C07.1", "H01.1", "H02.1", "H03.1", "H04.1", "T01.1"]
HISTORY = [0, 2, 0, 2, 0, 2, 0, 2, 4, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]


class Evaluation:
    def __init__(self, live):
        self.provider = ai.configured() if live else None
        if live and self.provider is None:
            pytest.fail("Live evaluation requires the configured pinned model and server key.")
        self.calls = []

    async def respond(self, prompt):
        index = len(self.calls)
        if index >= len(EXPECTED) or (index + 1) * MAX_MICROS > CAP:
            raise AssertionError("Evaluation request ceiling reached.")
        assert len(json.loads(prompt)["previous"]) == HISTORY[index]
        start = time.monotonic()
        result = (
            await self.provider.respond(prompt)
            if self.provider
            else ai.Result(EXPECTED[index], 500, Decimal("0.0001"))
        )
        self.calls.append(result)
        print(
            f"{LABELS[index]} {result.reply.kind} tokens={result.tokens} usd={result.cost} seconds={time.monotonic() - start:.3f}"
        )
        return result


def test_m1_conversations(tmp_path, monkeypatch, pytestconfig):
    live = pytestconfig.getoption("--m1-live")
    evaluation = Evaluation(live)
    monkeypatch.setattr(ai, "configured", lambda: evaluation)
    monkeypatch.setenv("AURAGOBLIN_DAILY_USD", "0.24")
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", "130000")
    # The scripted conversations exceed the default request bursts on fast machines.
    for scope in ("NETWORK", "CLIENT", "TURN", "IMPORT"):
        monkeypatch.setenv(f"AURAGOBLIN_{scope}_BURST", "500")
    print(
        "model",
        ai.MODEL if live else "fake",
        "pack",
        PACK.id,
        "prompt",
        hashlib.sha256(ai.INSTRUCTIONS.encode()).hexdigest()[:12],
    )
    db = tmp_path / "evaluation.db"
    with TestClient(create_app(db)) as client:

        def start(**data):
            r = client.post("/sessions", json=data)
            assert r.status_code == 201
            return "/sessions/" + r.json()["id"]

        def export(url, rev):
            r = client.post(url + "/export", json={"base_revision": rev})
            assert r.status_code == 200
            return r.json()["paste"]

        def turn(url, text, rev=0, node="root"):
            index = len(evaluation.calls)
            before = export(url, rev)
            body = {"text": text, "turn_id": str(index), "base_revision": rev, "assisted": True}
            r = client.post(url + "/turns", json=body | {"selected_node": node})
            assert r.status_code == 200, r.status_code
            assert len(evaluation.calls) == index + 1
            result = evaluation.calls[-1]
            assert result.cost is not None and 0 <= result.cost <= Decimal(MAX_MICROS) / 1000000
            assert 0 < result.tokens <= ai.RESERVE
            assert result.reply.kind == EXPECTED[index].kind, (index, result.reply)
            view = r.json()
            assert view["revision"] == rev and export(url, rev) == before
            assert bool(view["pending"]) == isinstance(result.reply, ai.Propose)
            return view

        def approve(url, view, original, index):
            expected = EXPECTED[index]
            assert isinstance(expected, ai.Propose)
            proposal = Proposal(base_revision=0, operations=tuple(expected.operations))
            wanted = History.start(original).apply(proposal).current.original
            r = client.post(
                url + "/decisions",
                json={"proposal_id": view["pending"]["id"], "base_revision": 0, "accept": True},
            )
            assert r.status_code == 200 and r.json()["revision"] == 1
            actual = decode(export(url, 1))
            assert equal(actual, wanted), (
                "Decoded document differs",
                evaluation.calls[index].reply,
            )
            return actual["d"]

        # A01: a fully specified request should produce only the one needed change.
        url = start(mode="create", recipe="druid")
        original = export(url, 0)
        assert decode(original)["d"]["yOffset"] == -120
        view = turn(
            url,
            "On my Druid, track only my Rejuvenation on myself. Make the icon 62 pixels square, glow below five seconds and disappear when the buff ends.",
        )
        icon = approve(url, view, original, 0)
        assert icon["width"] == icon["height"] == 62
        explanation = turn(url, "What does this icon do?", 1)["messages"][-1]["text"].lower()
        assert (
            "rejuvenation" in explanation
            and "glow" in explanation
            and re.search(r"five|5", explanation)
        )
        assert "?" not in explanation
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone() == (1,)

        # A02: the default player filter does not stand in for a player decision.
        original = judgement_icon()
        url = start(mode="edit", paste=original)
        question = turn(url, "I want a Paladin Judgement tracker on my target.")["messages"][-1][
            "text"
        ].lower()
        assert re.search(r"your|mine|own", question) and re.search(
            r"any|all|other|everyone", question
        )
        view = turn(url, "Include Judgements from any Paladin.")
        icon = approve(url, view, original, 3)
        trigger = icon["triggers"][1]["trigger"]
        assert trigger["unit"] == "target" and "nativeFilters" not in trigger

        # A03: start away from the requested defaults to expose no-op implementations.
        initial = Proposal(
            base_revision=0,
            operations=(
                Glow(op="set_expiry_glow", below_seconds=8),
                Offset(op="set_screen_offset", x=0, y=-110),
            ),
        )
        original = History.start(rejuvenation()).apply(initial).current.paste
        url = start(mode="edit", paste=original)
        assert export(url, 0) == original
        question = turn(
            url, "Make it glow below five seconds and play a sound at two seconds as well."
        )["messages"][-1]["text"].lower()
        assert "glow" in question and re.search(r"sound|audio", question)
        assert re.search(
            r"cannot|can.t|unsupported|unavailable|not |doesn.t|unable|isn.t|aren.t", question
        )
        view = turn(url, "Just the glow. Put it 80 below centre.")
        icon = approve(url, view, original, 5)
        assert icon["conditions"][1]["check"]["value"] == 5 and icon["yOffset"] == -80
        assert all(not action for action in icon["actions"].values())

        # Spec example session: recipe defaults must not stand in for the player's choices.
        url = start(mode="create", recipe="druid")
        original = export(url, 0)
        question = turn(
            url,
            "On my Druid, show Rejuvenation when I cast it on myself. Make it glow below five seconds.",
        )["messages"][-1]["text"].lower()
        assert re.search(r"disappear|hide", question) and re.search(r"grey|gray", question)
        question = turn(url, "Disappear. Play a sound at two seconds as well.")["messages"][-1][
            "text"
        ].lower()
        assert re.search(r"sound|audio", question) and "red" in question
        assert "only change visual" not in question
        view = turn(url, "Just the glow. Put it 80 below centre.")
        icon = approve(url, view, original, 8)
        assert icon["yOffset"] == -80 and icon["xOffset"] == 0
        assert icon["conditions"][1]["check"]["value"] == 5
        assert icon["triggers"][1]["trigger"]["secretShowOn"] == "showOnActive"
        assert all(not action for action in icon["actions"].values())

        # A04: a group edit targets the selected display only.
        original = seal_tracker()
        url = start(mode="edit", paste=original)
        view = turn(url, "Make this one 52 wide and 40 tall.", node="node_3")
        group = decode(original)
        approve(url, view, original, 9)
        changed = decode(export(url, 1))
        assert changed["c"][2]["width"] == 52 and changed["c"][2]["height"] == 40
        assert equal(changed["c"][1], group["c"][1]) and equal(changed["d"], group["d"])

        # A05: a copy request gives fresh identities and leaves settings alone.
        url = start(mode="edit", paste=original)
        view = turn(url, "Make a separate copy of the whole group so I keep the original.")
        # Fresh UIDs are random, so compare the copy's shape instead of exact bytes.
        r = client.post(
            url + "/decisions",
            json={"proposal_id": view["pending"]["id"], "base_revision": 0, "accept": True},
        )
        assert r.status_code == 200 and r.json()["separate"]
        copied = decode(export(url, 1))
        assert copied["d"]["uid"] != group["d"]["uid"] and copied["d"]["id"] != group["d"]["id"]
        for key in (1, 2):
            row, source = copied["c"][key], group["c"][key]
            assert row["uid"] != source["uid"] and row["width"] == source["width"]
            assert equal(row["triggers"], source["triggers"])

        # C01: a described aura becomes a new icon for the named catalog spell.
        url = start(mode="create", recipe="druid")
        original = export(url, 0)
        view = turn(
            url,
            "On my Paladin, show Blessing of Might on me, from any Paladin. Glow below five seconds and disappear when it ends.",
        )
        icon = approve(url, view, original, 11)
        trigger = icon["triggers"][1]["trigger"]
        assert icon["load"]["class"]["single"] == "PALADIN" and "nativeFilters" not in trigger
        assert [int(v) for v in trigger["auraspellids"].values()][0] == 19740
        assert trigger["secretShowOn"] == "showOnActive"
        assert icon["conditions"][1]["check"]["value"] == 5

        def accept(url, view):
            """Approve whatever was proposed; the caller checks what matters."""
            r = client.post(
                url + "/decisions",
                json={"proposal_id": view["pending"]["id"], "base_revision": 0, "accept": True},
            )
            assert r.status_code == 200 and r.json()["revision"] == 1
            icon = decode(export(url, 1))["d"]
            return icon, icon["triggers"][1]["trigger"]

        def ids(trigger):
            return sorted(int(v) for v in trigger["auraspellids"].values())

        # C02: a word shared by several spells is asked about, then the answer is built.
        url = start(mode="create", recipe="druid")
        turn(url, "Make me an icon for the Fortitude buff on me, from any priest.")
        view = turn(url, "Power Word: Fortitude. Disappear when it ends.")
        icon, trigger = accept(url, view)
        assert icon["load"]["class"]["single"] == "PRIEST" and "nativeFilters" not in trigger
        assert 1243 in ids(trigger) and 21562 not in ids(trigger)
        assert trigger["unit"] == "player" and trigger["secretShowOn"] == "showOnActive"

        # C03: a seal draft switches to a target debuff for another class.
        url = start(mode="create", recipe="seal")
        view = turn(url, "Show my own Corruption on my target and hide it when it drops off.")
        icon, trigger = accept(url, view)
        assert icon["load"]["class"]["single"] == "WARLOCK" and trigger["unit"] == "target"
        assert trigger["nativeFilters"] == {"PLAYER": True} and 172 in ids(trigger)
        assert trigger["secretShowOn"] == "showOnActive"

        # C04: a spell ID the player typed, e.g. a trinket, is tracked exactly.
        url = start(mode="create", recipe="druid")
        view = turn(
            url,
            "Track my trinket buff, spell ID 1234321, on me, from any caster. Disappear when it ends.",
        )
        icon, trigger = accept(url, view)
        assert ids(trigger) == [1234321] and trigger["unit"] == "player"
        assert "class" not in icon["load"]

        # C05: nothing in the catalog and no ID: ask instead of guessing.
        url = start(mode="create", recipe="druid")
        turn(url, "Show my Shadowfang Blade trinket proc on me.")

        # C06: a cooldown request builds a cooldown icon, not a buff icon.
        url = start(mode="create", recipe="druid")
        view = turn(url, "Show my Judgement cooldown, but only when it is ready to use.")
        icon, trigger = accept(url, view)
        assert (
            trigger["event"] == "Cooldown Progress (Spell)"
            and trigger["genericShowOn"] == "showOnReady"
        )
        assert trigger["spellName"] == 20271 and icon["load"]["class"]["single"] == "PALADIN"

        # C07: a bare spell name gets a question, never a guessed icon. On 2026-12-20 the model
        # read Power Word: Shield as a buff and asked about expiry; either question is fine.
        url = start(mode="create", recipe="druid")
        question = turn(url, "Make an icon for my Power Word: Shield.")["messages"][-1]["text"]
        assert question.endswith(" again?") and "Power Word: Shield" in question, question

        # H01: one request builds a small HUD from a new draft.
        url = start(mode="create", recipe="druid")
        view = turn(
            url,
            "On my Paladin, make a row of two icons: Blessing of Might on me from any Paladin, "
            "disappearing when it ends, and my Judgement cooldown shown only when ready.",
        )
        r = client.post(
            url + "/decisions",
            json={"proposal_id": view["pending"]["id"], "base_revision": 0, "accept": True},
        )
        assert r.status_code == 200
        hud = decode(export(url, 1))
        assert hud["d"]["regionType"] == "group" and len(hud["c"]) == 2
        kinds = sorted(row["triggers"][1]["trigger"]["type"] for row in hud["c"].values())
        assert kinds == ["secretAura", "spell"]
        assert len({row["yOffset"] for row in hud["c"].values()}) == 1

        # H02: an imported group gains a cooldown icon and keeps its displays.
        original = seal_tracker()
        url = start(mode="edit", paste=original)
        view = turn(url, "Add my Judgement cooldown to this group, always shown.")
        r = client.post(
            url + "/decisions",
            json={"proposal_id": view["pending"]["id"], "base_revision": 0, "accept": True},
        )
        assert r.status_code == 200
        grown = decode(export(url, 1))
        assert len(grown["c"]) == 3 and equal(grown["c"][1], decode(original)["c"][1])
        trigger = grown["c"][3]["triggers"][1]["trigger"]
        assert trigger["event"] == "Cooldown Progress (Spell)" and trigger["spellName"] == 20271

        # H03: Spencer's own vague request on 2026-12-20 gets the aura-or-cooldown question.
        url = start(mode="create", recipe="seal")
        question = turn(url, "add judgement icon next to it")["messages"][-1]["text"]
        assert question.endswith(" again?") and "Judgement" in question, question
        # The one-click answer builds the tested Judgement tracker locally, with no model call.
        calls = len(evaluation.calls)
        r = client.post(
            url + "/turns",
            json={
                "text": "While my Judgement is on the target",
                "turn_id": "answer",
                "base_revision": 0,
                "assisted": True,
                "selected_node": "root",
            },
        )
        assert r.status_code == 200 and len(evaluation.calls) == calls
        view = r.json()
        r = client.post(
            url + "/decisions",
            json={"proposal_id": view["pending"]["id"], "base_revision": 0, "accept": True},
        )
        assert r.status_code == 200
        hud = decode(export(url, 1))
        assert "c" in hud, evaluation.calls[-1].reply
        assert recipe_of(hud["c"][2]) == "judgement", hud["c"][2]["id"]

        # H04: Spencer's request on 2026-12-20 to move an icon to the start of the group.
        url = start(mode="create", recipe="seal")
        for rev, command in enumerate(
            (
                "add paladin/Judgement as cooldown always",
                "add paladin/Holy Strike as cooldown always",
            )
        ):
            r = client.post(
                url + "/turns",
                json={
                    "text": command,
                    "turn_id": f"local{rev}",
                    "base_revision": rev,
                    "assisted": False,
                    "selected_node": "root",
                },
            )
            pending = r.json()["pending"]["id"]
            r = client.post(
                url + "/decisions",
                json={"proposal_id": pending, "base_revision": rev, "accept": True},
            )
            assert r.status_code == 200
        before = decode(export(url, 2))["c"]
        view = turn(url, "move the holy strike icon to the start of the group", rev=2)
        r = client.post(
            url + "/decisions",
            json={"proposal_id": view["pending"]["id"], "base_revision": 2, "accept": True},
        )
        assert r.status_code == 200
        after = decode(export(url, 3))["c"]
        assert after[1]["id"] == before[3]["id"] and after[2]["id"] == before[1]["id"]
        assert (after[1]["xOffset"], after[3]["xOffset"]) == (
            before[1]["xOffset"],
            before[3]["xOffset"],
        )

        # T01: Spencer's request on 2026-12-20 to remove the seal's text label in his HUD.
        url = start(mode="create", recipe="seal")
        r = client.post(
            url + "/turns",
            json={
                "text": "add paladin/Judgement as cooldown always",
                "turn_id": "localT",
                "base_revision": 0,
                "assisted": False,
                "selected_node": "root",
            },
        )
        r = client.post(
            url + "/decisions",
            json={"proposal_id": r.json()["pending"]["id"], "base_revision": 0, "accept": True},
        )
        assert r.status_code == 200
        view = turn(url, "remove the text label from the seal icon", rev=1)
        r = client.post(
            url + "/decisions",
            json={"proposal_id": view["pending"]["id"], "base_revision": 1, "accept": True},
        )
        assert r.status_code == 200
        seal = decode(export(url, 2))["c"][1]["subRegions"]
        shown = {t["text_text"]: t["text_visible"] for t in seal.values() if t["type"] == "subtext"}
        assert shown == {"%p": True, "YOU": False, "%n": True}, shown

    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT tokens,micros,settled FROM charges ORDER BY id").fetchall()
        assert not conn.execute("SELECT * FROM flights").fetchall()
    assert len(rows) == len(EXPECTED)
    assert rows == [(r.tokens, math.ceil(r.cost * 1000000), 1) for r in evaluation.calls]
    assert sum(row[1] for row in rows) <= CAP
    print(
        "A01-A05, C01-C07, H01-H04, T01 and example passed. Tokens",
        sum(row[0] for row in rows),
        "USD",
        sum(r.cost for r in evaluation.calls),
    )
