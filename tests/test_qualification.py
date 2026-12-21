"""Check reviewed documents from synthetic conversations, offline or via the pinned model."""

import hashlib
import json
import math
import sqlite3
import time
from contextlib import closing
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.budget import MAX_MICROS
from aura_goblin.codec import decode
from aura_goblin.compatibility import PACK
from aura_goblin.editing import (
    AddAura,
    Caster,
    Glow,
    Offset,
    Proposal,
    effects,
    timer_label,
    trigger_kind,
    trigger_of,
    visibility,
)
from aura_goblin.history import History
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import equal
from aura_goblin.workspace import summarize

CAP = 60_000  # Microdollars across the live suite, including the next request's reservation.
MAX_TURNS = 32


def aura(spell, unit="player", caster="any", **settings):
    return dict(type="aura", spell=spell, unit=unit, caster=caster, **settings)


def cooldown(show):
    return dict(type="cooldown", spell="paladin/Judgement", show=show)


def create(*icons, **fields):
    return dict(type="create", icons=list(icons), **fields)


def edit(target="root", **fields):
    return dict(type="edit", target=target, **fields)


BLESSING = aura("paladin/Blessing of Might", visibility="active")
JUDGEMENT = aura("paladin/Judgement", "target", "mine")
REJUVENATION = aura("druid/Rejuvenation", caster="mine", glow_below=5, visibility="active")


class Evaluation:
    """One budget across independent cases. Only offline runs consume the scripted replies."""

    def __init__(self, live):
        self.provider = ai.configured() if live else None
        if live and self.provider is None:
            pytest.fail("Live evaluation requires the configured pinned model and server key.")
        self.calls = []
        self.turns = []
        self.spent = 0

    async def respond(self, prompt):
        assert self.spent + MAX_MICROS + ai.FOLLOWUP * ai.PRICE_PER_MILLION <= CAP, (
            "Evaluation budget exhausted."
        )
        if self.provider:
            assert len(self.calls) < MAX_TURNS, "Evaluation request ceiling reached."
        self.spent += MAX_MICROS
        start = time.monotonic()
        data = json.loads(prompt)
        assert data["request"] == self.text
        assert data["revision"] == self.rev
        if self.previous:
            assert data["previous"][-2]["text"] == self.previous
        else:
            assert not data["previous"]
        result = (
            await self.provider.respond(prompt)
            if self.provider
            else ai.Result(self.offline, 500, Decimal("0.0001"), hits=self.hits)
        )
        self.calls.append(result)
        if "validation" in data:
            assert self.turns and len(self.turns[-1]) == 1
            self.turns[-1].append(result)
        else:
            self.turns.append([result])
        assert 1 <= result.requests <= 2
        allowance = ai.RESERVE + (result.requests - 1) * ai.FOLLOWUP
        assert (
            result.cost is not None
            and 0 <= result.cost <= Decimal(allowance * ai.PRICE_PER_MILLION) / 1000000
        )
        assert 0 < result.tokens <= allowance
        self.spent += math.ceil(result.cost * 1000000) - MAX_MICROS
        print(
            f"{self.case} {result.reply.kind} tokens={result.tokens} usd={result.cost} "
            f"seconds={time.monotonic() - start:.3f}"
        )
        return result


@pytest.fixture(scope="module")
def evaluation(pytestconfig):
    live = pytestconfig.getoption("--m1-live")
    meter = Evaluation(live)
    print(
        "model",
        ai.MODEL if live else "fake",
        "pack",
        PACK.id,
        "prompt",
        hashlib.sha256(ai.INSTRUCTIONS.encode()).hexdigest()[:12],
    )
    yield meter
    print(
        "Responses",
        len(meter.calls),
        "tokens",
        sum(r.tokens for r in meter.calls),
        "USD",
        sum(r.cost for r in meter.calls),
    )
    assert meter.spent <= CAP


def pytest_generate_tests(metafunc):
    # Exercise both paths deterministically without doubling paid calls.
    if "clarify" in metafunc.fixturenames:
        live = metafunc.config.getoption("--m1-live")
        metafunc.parametrize("clarify", [False] if live else [False, True])


class Draft:
    def __init__(self, client, meter, paste=None):
        self.client = client
        self.meter = meter
        self.previous = None
        self.rev = 0
        data = dict(mode="edit", paste=paste) if paste else dict(mode="create")
        response = client.post("/sessions", json=data)
        assert response.status_code == 201
        self.view = response.json()
        assert self.view["empty"] == (paste is None)
        self.url = "/sessions/" + self.view["id"]

    def export(self):
        response = self.client.post(self.url + "/export", json={"base_revision": self.rev})
        if self.view["empty"]:
            assert response.status_code == 422
            return None
        assert response.status_code == 200
        return response.json()["paste"]

    def turn(self, text, offline, node="root", *, family_search=None):
        before = self.export()
        index = len(self.meter.calls)
        turns = len(self.meter.turns)
        self.meter.text, self.meter.rev, self.meter.previous = text, self.rev, self.previous
        self.meter.hits = tuple(ai._family_matches(family_search)) if family_search else ()
        self.meter.offline = (
            ai.Propose.model_validate(dict(base_revision=self.rev, design=offline))
            if isinstance(offline, dict)
            else offline
        )
        response = self.client.post(
            self.url + "/turns",
            json=dict(
                text=text,
                turn_id=str(index),
                base_revision=self.rev,
                assisted=True,
                selected_node=node,
            ),
        )
        assert response.status_code == 200, response.json().get("detail")
        assert len(self.meter.turns) == turns + 1
        attempts = self.meter.turns[-1]
        assert attempts == self.meter.calls[index:]
        assert 1 <= sum(r.requests for r in attempts) <= 2
        self.previous = text
        self.view = response.json()
        assert self.view["revision"] == self.rev and self.export() == before
        return self.view["messages"][-1]["text"]

    def review(self):
        pending = self.view["pending"]
        assert pending, self.view["messages"][-1]["text"]
        assert pending["changes"]
        return " ".join(pending["changes"])

    def accept(self):
        self.review()
        response = self.client.post(
            self.url + "/decisions",
            json=dict(proposal_id=self.view["pending"]["id"], base_revision=self.rev, accept=True),
        )
        self.rev += 1
        assert response.status_code == 200 and response.json()["revision"] == self.rev
        self.view = response.json()
        return decode(self.export())

    def discard(self):
        self.previous = None
        before = self.export()
        response = self.client.post(
            self.url + "/decisions",
            json=dict(proposal_id=self.view["pending"]["id"], base_revision=self.rev, accept=False),
        )
        assert response.status_code == 200
        self.view = response.json()
        assert self.view["revision"] == self.rev and self.export() == before

    def clarify_if_needed(self, answer, offline):
        if not self.view["pending"]:
            assert isinstance(self.meter.calls[-1].reply, ai.Ask)
            self.turn(answer, offline)
            return True
        return False


@pytest.fixture(scope="module")
def browser(tmp_path_factory, evaluation):
    db = tmp_path_factory.mktemp("qualification") / "evaluation.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ai, "configured", lambda: evaluation)
        patch.setenv("AURAGOBLIN_DAILY_USD", "0.06")
        # Reserve one optional discovery or repair for each isolated qualification turn.
        patch.setenv("AURAGOBLIN_DAILY_TOKENS", str(MAX_TURNS * (ai.RESERVE + ai.FOLLOWUP)))
        for scope in ("NETWORK", "CLIENT", "TURN", "IMPORT"):
            patch.setenv(f"AURAGOBLIN_{scope}_BURST", "500")
        with TestClient(create_app(db)) as client:
            yield client
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT tokens,micros,settled FROM charges ORDER BY id").fetchall()
        assert not conn.execute("SELECT * FROM flights").fetchall()
    # The API charges once per turn, rounding only the combined cost of a repair.
    assert rows == evaluation_charges(evaluation)


def evaluation_charges(meter):
    return [
        (sum(r.tokens for r in turn), math.ceil(sum(r.cost for r in turn) * 1000000), 1)
        for turn in meter.turns
    ]


def test_qualification_counts_a_validation_repair_as_one_charge(tmp_path, monkeypatch):
    meter = Evaluation(False)
    meter.case = "repair"

    class Provider:
        async def respond(self, prompt):
            repaired = "validation" in json.loads(prompt)
            design = edit(visibility="active" if repaired else "missing", glow_below=3)
            proposal = ai.Propose.model_validate(dict(base_revision=0, design=design))
            return ai.Result(proposal, 400, Decimal("0.0000102"))

    meter.provider = Provider()
    monkeypatch.setattr(ai, "configured", lambda: meter)
    path = tmp_path / "repair.db"
    with TestClient(create_app(path)) as client:
        draft = Draft(client, meter, RECIPES["druid"]())
        draft.turn("Show while active and glow below three seconds.", None)
        assert effects(draft.accept()["d"])[0] == 3
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute("SELECT tokens,micros,settled FROM charges ORDER BY id").fetchall()
    assert rows == evaluation_charges(meter) == [(800, 21, 1)]


@pytest.fixture
def start(browser, evaluation, request):
    evaluation.case = request.node.name
    return lambda paste=None: Draft(browser, evaluation, paste)


def ids(icon):
    return {int(v) for v in trigger_of(icon)["auraspellids"].values()}


def check_rejuvenation(icon):
    assert 774 in ids(icon) and 8070 not in ids(icon)
    assert icon["load"]["class_and_spec"]["single"] == 1484
    assert trigger_of(icon)["unit"] == "player" and trigger_of(icon)["nativeFilters"] == {
        "PLAYER": True
    }
    assert effects(icon)[0] == 5 and visibility(icon) in {"always", "active"}
    assert all(not action for action in icon["actions"].values())


def test_a01_complete_then_explain(start):
    d = start()
    d.turn(
        "On my Druid, track only my Rejuvenation on myself. Make the icon 62 pixels square, "
        "glow below five seconds and disappear when the buff ends.",
        create(REJUVENATION | dict(size=dict(width=62, height=62))),
    )
    icon = d.accept()["d"]
    assert (icon["xOffset"], icon["yOffset"]) == (0, -120)
    check_rejuvenation(icon)
    assert visibility(icon) == "active" and icon["width"] == icon["height"] == 62
    answer = d.turn(
        "What does this icon do?",
        ai.Explain(
            answer="Your 62 px Rejuvenation glows below five seconds and disappears on expiry."
        ),
    ).lower()
    assert "rejuvenation" in answer and "glow" in answer and ("five" in answer or "5" in answer)
    assert not d.view["pending"] and not d.view["answers"]


def test_a02_caster_is_visible_and_correctable(start, clarify):
    d = start()
    d.turn(
        "I want a Paladin Judgement tracker on my target.",
        ai.Ask(question="Whose Judgements?") if clarify else create(JUDGEMENT),
    )
    any_caster = "Include Judgements from any Paladin."
    asked = d.clarify_if_needed(any_caster, create(JUDGEMENT | dict(caster="any")))
    review = d.review()
    icon = d.accept()["d"]
    assert (icon["xOffset"], icon["yOffset"]) == (0, -120)
    assert trigger_kind(icon) == "effect" and trigger_of(icon)["unit"] == "target"
    assert effects(icon)[1] is None
    assert visibility(icon) in {"active", "always"}
    mine = bool(trigger_of(icon).get("nativeFilters"))
    assert ("your casts only" if mine else "any caster") in review
    if asked:
        assert not mine
    if mine:
        wanted = History.start(d.export()).apply(
            Proposal(base_revision=0, operations=(Caster(op="set_caster", caster="any"),))
        )
        d.turn(any_caster, edit(caster="any"))
        changed = d.accept()
        assert equal(changed, wanted.current.original)
        icon = changed["d"]
    assert "nativeFilters" not in trigger_of(icon)


def test_a03_unsupported_sound_requires_consent(start):
    initial = Proposal(
        base_revision=0,
        operations=(
            Glow(op="set_expiry_glow", below_seconds=8),
            Offset(op="set_screen_offset", x=0, y=-110),
        ),
    )
    original = History.start(RECIPES["druid"]()).apply(initial).current.paste
    d = start(original)
    answer = d.turn(
        "Make it glow below five seconds and play a sound at two seconds as well.",
        ai.Ask(question="That timed sound is unsupported. Would you like just the glow?"),
    )
    assert not d.view["pending"] and any(term in answer.lower() for term in ("sound", "audio"))
    d.turn("Just the glow. Put it 80 below centre.", edit(glow_below=5, position=dict(x=0, y=-80)))
    result = d.accept()
    wanted = History.start(original).apply(
        Proposal(
            base_revision=0,
            operations=(
                Glow(op="set_expiry_glow", below_seconds=5),
                Offset(op="set_screen_offset", x=0, y=-80),
            ),
        )
    )
    assert equal(result, wanted.current.original)


def test_example_expiry_visible_then_followup(start, clarify):
    d = start()
    d.turn(
        "On my Druid, show Rejuvenation when I cast it on myself. Make it glow below five seconds.",
        ai.Ask(question="Hide or grey on expiry?")
        if clarify
        else create(REJUVENATION | dict(visibility="always")),
    )
    asked = d.clarify_if_needed("Disappear when it ends.", create(REJUVENATION))
    review = d.review()
    icon = d.accept()["d"]
    assert (icon["xOffset"], icon["yOffset"]) == (0, -120)
    check_rejuvenation(icon)
    assert ("disappears on expiry" if visibility(icon) == "active" else "stays grey") in review
    if asked:
        assert visibility(icon) == "active"
    answer = d.turn(
        "Disappear. Play a sound at two seconds as well.",
        ai.Explain(answer="A timed sound is unsupported."),
    )
    assert not d.view["pending"] and any(term in answer.lower() for term in ("sound", "audio"))
    d.turn(
        "Just the glow. Put it 80 below centre.",
        edit(visibility="active", position=dict(x=0, y=-80)),
    )
    icon = d.accept()["d"]
    check_rejuvenation(icon)
    assert visibility(icon) == "active" and icon["yOffset"] == -80


def test_red_countdown_requires_agreement_for_icon_tint_substitute(start):
    original = RECIPES["judgement"]()
    d = start(original)
    answer = d.turn(
        "Turn the whole icon red when less than two seconds remain.",
        ai.Ask(question="Only the countdown text can turn red. Would that work?"),
    )
    assert not d.view["pending"] and d.export() == original
    assert isinstance(d.meter.calls[-1].reply, ai.Ask | ai.Explain) and answer
    d.turn(
        "Use red countdown text below two seconds. Keep everything else as it is.",
        edit(countdown=dict(red_below=2)),
    )
    before = decode(original)["d"]
    icon = d.accept()["d"]
    assert effects(icon) == (None, 2)
    assert equal({**icon, "conditions": before["conditions"]}, before)
    (timer,) = (i for i, region in icon["subRegions"].items() if region.get("text_text") == "%p")
    (rule,) = icon["conditions"].values()
    assert rule["check"]["op"] == "<" and rule["check"]["value"] == 2
    assert rule["changes"][1]["property"] == f"sub.{timer}.text_color"


def test_a04_selected_member_only(start):
    original = group_preset("paladin")
    d = start(original)
    d.turn(
        "Make this one 52 wide and 40 tall.",
        edit("node_3", size=dict(width=52, height=40)),
        node="node_3",
    )
    group = decode(original)
    changed = d.accept()
    assert equal(changed["c"][2], {**group["c"][2], "width": 52, "height": 40})
    assert equal(changed["c"][1], group["c"][1]) and equal(changed["d"], group["d"])


def test_a05_copy_group(start):
    original = group_preset("paladin")
    group = decode(original)
    d = start(original)
    d.turn("Make a separate copy of the whole group so I keep the original.", dict(type="copy"))
    copied = d.accept()
    assert d.view["separate"]
    assert copied["d"]["uid"] != group["d"]["uid"] and copied["d"]["id"] != group["d"]["id"]
    for key in (1, 2):
        row, source = copied["c"][key], group["c"][key]
        assert row["uid"] != source["uid"] and row["width"] == source["width"]
        assert equal(row["triggers"], source["triggers"])


def test_c01_named_buff(start):
    d = start()
    d.turn(
        "On my Paladin, show Blessing of Might on me, from any Paladin. Glow below five seconds and disappear when it ends.",
        create(BLESSING | dict(glow_below=5)),
    )
    icon = d.accept()["d"]
    assert icon["load"]["class_and_spec"]["single"] == 1486 and 19740 in ids(icon)
    assert trigger_of(icon)["unit"] == "player" and "nativeFilters" not in trigger_of(icon)
    assert visibility(icon) == "active" and effects(icon)[0] == 5


def test_c02_distinguish_ambiguous_spells(start, clarify):
    d = start()
    d.turn(
        "Make me an icon for the Fortitude buff on me, from any priest.",
        ai.Ask(question="Power Word: Fortitude or Prayer of Fortitude?")
        if clarify
        else create(aura("priest/Prayer of Fortitude")),
        family_search=None if clarify else "Fortitude",
    )
    if d.view["pending"]:
        design = d.meter.calls[-1].reply.design
        assert design.type == "create" and len(design.icons) == 1
        spell = design.icons[0].spell
        assert spell in {"priest/Power Word: Fortitude", "priest/Prayer of Fortitude"}
        assert spell.split("/")[1] in d.review()
        if spell != "priest/Power Word: Fortitude":
            d.discard()
    specified = not d.view["pending"]
    if specified:
        d.turn(
            "Power Word: Fortitude. Disappear when it ends.",
            create(aura("priest/Power Word: Fortitude", visibility="active")),
        )
    icon = d.accept()["d"]
    assert icon["load"]["class_and_spec"]["single"] == 1487 and "nativeFilters" not in trigger_of(
        icon
    )
    assert 1243 in ids(icon) and 21562 not in ids(icon)
    assert trigger_of(icon)["unit"] == "player" and visibility(icon) in {"active", "always"}
    if specified:
        assert visibility(icon) == "active"


def test_c03_target_debuff(start):
    d = start()
    d.turn(
        "Show my own Corruption on my target and hide it when it drops off.",
        create(aura("warlock/Corruption", "target", "mine", visibility="active")),
    )
    icon = d.accept()["d"]
    assert icon["load"]["class_and_spec"]["single"] == 1490 and trigger_of(icon)["unit"] == "target"
    assert trigger_of(icon)["nativeFilters"] == {"PLAYER": True} and 172 in ids(icon)
    assert visibility(icon) == "active"


def test_c04_exact_id(start):
    d = start()
    d.turn(
        "Track my trinket buff, spell ID 1234321, on me, from any caster. Disappear when it ends.",
        create(aura("id/1234321", visibility="active")),
    )
    icon = d.accept()["d"]
    assert ids(icon) == {1234321} and trigger_of(icon)["unit"] == "player"
    assert "class_and_spec" not in icon["load"] and "nativeFilters" not in trigger_of(icon)
    assert visibility(icon) == "active"


def test_c05_unknown_spell_does_not_build_a_partial_match(start):
    d = start()
    d.turn("Show my Shadowfang Blade trinket proc on me.", ai.Ask(question="What is the spell ID?"))
    assert d.view["empty"] and not d.view["pending"] and not d.view["answers"]


def test_ambiguous_trinket_then_follow_upper_slot(start):
    d = start()
    d.turn(
        "I want a timer for my trinket.",
        ai.Ask(question="Track a specific item's cooldown, a slot, or the active effect?"),
    )
    assert isinstance(d.meter.calls[-1].reply, ai.Ask)
    assert d.view["empty"] and not d.view["pending"]
    source = dict(type="equipment_slot", slot=13)
    d.turn(
        "The cooldown of whatever is in the upper trinket slot. Always show the icon.",
        create(dict(type="cooldown", source=source, show="always")),
    )
    trigger = trigger_of(d.accept()["d"])
    assert trigger["event"] == "Cooldown Progress (Equipment Slot)"
    assert trigger["itemSlot"] == 13 and trigger["genericShowOn"] == "showAlways"


def test_c06_cooldown(start):
    d = start()
    d.turn(
        "Show my Judgement cooldown, but only when it is ready to use.", create(cooldown("ready"))
    )
    icon = d.accept()["d"]
    assert (icon["xOffset"], icon["yOffset"]) == (0, -120)
    trigger = trigger_of(icon)
    assert (
        trigger["event"] == "Cooldown Progress (Spell)"
        and trigger["genericShowOn"] == "showOnReady"
    )
    assert trigger["spellName"] == 20271 and icon["load"]["class_and_spec"]["single"] == 1486


def test_c07_bare_spell(start, clarify):
    d = start()
    shield = create(aura("priest/Power Word: Shield"))
    d.turn(
        "Make an icon for my Power Word: Shield.",
        ai.Ask(question="Buff or cooldown?") if clarify else shield,
    )
    asked = d.clarify_if_needed("The buff on me from any priest, while active.", shield)
    icon = d.accept()["d"]
    assert summarize(icon, None).spell == "Power Word: Shield"
    if asked:
        assert trigger_of(icon)["unit"] == "player" and "nativeFilters" not in trigger_of(icon)
        assert visibility(icon) == "active"


def test_h01_row(start):
    d = start()
    d.turn(
        "On my Paladin, make a row of two icons: Blessing of Might on me from any Paladin, "
        "disappearing when it ends, and my Judgement cooldown shown only when ready.",
        create(BLESSING, cooldown("ready"), layout=dict(direction="row")),
    )
    hud = d.accept()
    assert hud["d"]["regionType"] == "group" and len(hud["c"]) == 2
    first, second = hud["c"][1], hud["c"][2]
    assert first["yOffset"] == second["yOffset"] and first["xOffset"] < second["xOffset"]
    assert 19740 in ids(first) and visibility(first) == "active"
    assert trigger_of(first)["unit"] == "player" and "nativeFilters" not in trigger_of(first)
    assert (
        trigger_of(second)["spellName"] == 20271
        and trigger_of(second)["genericShowOn"] == "showOnReady"
    )


def test_h02_extend_import(start):
    original = group_preset("paladin")
    d = start(original)
    d.turn(
        "Add my Judgement cooldown to this group, always shown.",
        dict(type="extend", icons=[cooldown("always")]),
    )
    grown = d.accept()
    assert len(grown["c"]) == 3
    for key, row in decode(original)["c"].items():
        assert equal(grown["c"][key], row)
    trigger = trigger_of(grown["c"][3])
    assert trigger["event"] == "Cooldown Progress (Spell)" and trigger["spellName"] == 20271
    assert trigger["genericShowOn"] == "showAlways"


def test_h03_append_to_chat_draft(start, clarify):
    d = start()
    d.turn("Track Blessing of Might on me from any caster while active.", create(BLESSING))
    first = d.accept()["d"]
    d.turn(
        "add judgement icon next to it",
        ai.Ask(question="Debuff or cooldown?")
        if clarify
        else dict(type="extend", icons=[cooldown("always")]),
    )
    asked = d.clarify_if_needed(
        "My own Judgement debuffs on my target, while active.",
        dict(type="extend", icons=[JUDGEMENT]),
    )
    rows = d.accept()["c"]
    assert len(rows) == 2 and equal(rows[1], {**first, "xOffset": 0, "yOffset": 0})
    assert rows[2]["yOffset"] == rows[1]["yOffset"] and rows[2]["xOffset"] != rows[1]["xOffset"]
    assert summarize(rows[2], None).spell == "Judgement"
    if asked:
        assert trigger_kind(rows[2]) == "effect" and trigger_of(rows[2])["nativeFilters"] == {
            "PLAYER": True
        }
        assert list(trigger_of(rows[2])["auraRankSpellIDs"].values()) == list(
            PACK.effects["paladin/Judgement"].names
        )
        assert visibility(rows[2]) == "active"


def test_h04_reorder_import(start):
    original = (
        History.start(group_preset("paladin"))
        .apply(
            Proposal(
                base_revision=0,
                operations=(AddAura(op="add_aura", spell="paladin/Holy Strike", kind="cooldown"),),
            )
        )
        .current.paste
    )
    d = start(original)
    before = decode(original)["c"]
    d.turn(
        "move the holy strike icon to the start of the group",
        dict(type="reorder", target="node_4", position=1),
    )
    after = d.accept()["c"]
    for slot, original_index in enumerate([3, 1, 2], 1):
        assert equal(
            after[slot],
            {
                **before[original_index],
                "xOffset": before[slot]["xOffset"],
                "yOffset": before[slot]["yOffset"],
            },
        )


def test_t01_hide_only_the_seal_label(start):
    original = group_preset("paladin")
    d = start(original)
    d.turn("remove the text label from the seal icon", edit("node_2", label=False))
    rows = d.accept()["c"]
    assert equal(rows[2], decode(original)["c"][2])
    seal = rows[1]["subRegions"]
    shown = {t["text_text"]: t["text_visible"] for t in seal.values() if t["type"] == "subtext"}
    assert shown == {"%p": True, "YOU": False, "%n": True}


def test_h05_mixed_column(start):
    d = start()
    d.turn(
        "Make a column, 8 px spacing. First a 60 px square Blessing of Might buff on me from any caster, glowing below 7 seconds. Then a 36 px square for my Judgement debuffs on my target, glowing below 3 seconds with 18 px countdown text. Both disappear on expiry.",
        create(
            BLESSING | dict(size=dict(width=60, height=60), glow_below=7),
            JUDGEMENT
            | dict(
                size=dict(width=36, height=36),
                glow_below=3,
                countdown=dict(size=18),
                visibility="active",
            ),
            layout=dict(direction="column", spacing=8),
        ),
    )
    rows = d.accept()["c"]
    assert len(rows) == 2 and trigger_kind(rows[2]) == "effect"
    assert 19740 in ids(rows[1])
    assert rows[1]["width"] == rows[1]["height"] == 60
    assert rows[2]["width"] == rows[2]["height"] == 36
    assert rows[1]["xOffset"] == rows[2]["xOffset"]
    assert rows[1]["yOffset"] - rows[2]["yOffset"] == 60 / 2 + 8 + 36 / 2
    assert effects(rows[1]) == (7, None) and effects(rows[2]) == (3, None)
    assert timer_label(rows[2]) == "18 px"
    for i in (1, 2):
        assert visibility(rows[i]) == "active"
        assert bool(trigger_of(rows[i]).get("nativeFilters")) == (i == 2)
