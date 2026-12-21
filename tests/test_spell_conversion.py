"""Rebuild only spell cooldowns that have a checked native equivalent."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin import cooldowns
from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.conversion import assess, convert
from aura_goblin.custom_code import findings
from aura_goblin.diagnostics import diagnose
from aura_goblin.document import inspect
from aura_goblin.editing import check_icon, load_filters
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Start, Workspace

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
from conversion_cases import _thaw, cooldown_group, weakauras_group  # noqa: E402


def group():
    return _thaw(decode(cooldown_group()))


def single(row):
    return encode({"d": row, "m": "d", "v": 1421, "s": "5.22.1"})


def test_three_timers_survive_as_independent_editable_cooldowns():
    original = cooldown_group()
    doc = inspect(original)
    review = assess(doc)
    assert not review.blocked and review.counts == {"rebuild": 4}
    assert "Timer 1" not in review.model_dump_json()
    choices = {f.node: "rebuild" for f in review.findings[1:]}
    result = convert(doc, choices, review.review_id)
    assert result.rebuilt == ["Display 2", "Display 3", "Display 4"]
    assert not result.omitted and doc.paste == original and equal(doc.original, decode(original))
    converted = inspect(result.paste)
    assert not list(findings(converted))
    for key in ("name", "uid"):
        assert {getattr(d, key) for d in doc.displays}.isdisjoint(
            getattr(d, key) for d in converted.displays
        )
    draft = Workspace.start(Start(mode="edit", paste=result.paste))
    for index, mode in enumerate(("cooldown", "ready", "always"), 1):
        before = doc.original["c"][index]
        row = converted.original["c"][index]
        check_icon(row)
        assert cooldowns.show(row) == mode
        assert cooldowns.spell_id(row) == before["triggers"][1]["trigger"]["spellName"]
        assert draft.summary(f"node_{index + 1}").show == mode
        assert before["load"]["class"]["single"] == "PALADIN"
        assert row["load"] == {
            "use_class_and_spec": True,
            "class_and_spec": {"single": 1486, "multi": {}},
        }
        for field in ("width", "height", "xOffset", "yOffset"):
            assert equal(row[field], before[field])


@pytest.mark.parametrize(
    "change",
    [
        {"spellName": True},
        {"spellName": "20271"},
        {"spellName": 0},
        {"spellName": 2147483647},
        {"spellName": 17.5},
        {"spellName": {1: 20271}},
        {"unit": "target"},
        {"use_track": False},
        {"genericShowOn": "notSupported"},
        {"use_exact_spellName": True},
        {"use_ignoreSpellKnown": True},
        {"use_showgcd": True},
        {"use_trackcharge": True},
        {"use_matchedRune": True},
        {"use_showlossofcontrol": True},
        {"track": "charges"},
        {"use_ignoreoverride": True},
        {"use_remaining": False},
        {"event": "Cooldown Ready (Spell)"},
        {"type": "item"},
        {"futureFlag": 0},
    ],
)
def test_unverified_cooldowns_never_become_ordinary_spell_timers(change):
    data = group()
    row = data["c"][1]
    row["triggers"][1]["trigger"].update(change)
    review = assess(inspect(encode(data)))
    assert review.findings[1].options == ["omit"]
    assert diagnose(single(row)).conversion.blocked
    with pytest.raises(AuraError):
        convert(
            inspect(encode(data)),
            dict.fromkeys(("node_2", "node_3", "node_4"), "rebuild"),
            review.review_id,
        )


@pytest.mark.parametrize("field", ["untrigger", "second", "combination", "invalid_load", "custom"])
def test_non_equivalent_rules_stay_blocked(field):
    row = group()["c"][1]
    if field == "untrigger":
        row["triggers"][1]["untrigger"] = {"spellName": 100}
    elif field == "second":
        row["triggers"][2] = _thaw(row["triggers"][1])
    elif field == "combination":
        row["triggers"]["disjunctive"] = "custom"
    elif field == "invalid_load":
        row["load"]["use_alive"] = 1
    else:
        row["actions"]["start"] = {"do_custom": True, "custom": "do_not_echo()"}
    review = diagnose(single(row)).conversion
    assert review.blocked and "do_not_echo" not in review.model_dump_json()


def test_losses_dependencies_and_omissions_are_checked_before_rebuild():
    mixed = _thaw(decode(weakauras_group()))
    row = group()["c"][1]
    row.update(anchorFrameType="SELECTFRAME", anchorFrameFrame="WeakAuras:Fury Text")
    row["actions"]["start"] = {"do_sound": True}
    row["conditions"] = {1: {"changes": {1: {"property": "color"}}}}
    row["load"]["use_talent"] = False
    row["animation"] = {"start": {"type": "preset"}}
    row["subRegions"] = {1: {"type": "subtext", "text_text": "Private label"}}
    mixed["c"][4] = row
    doc = inspect(encode(mixed))
    review = assess(doc)
    finding = review.findings[4]
    assert finding.verdict == "choose" and finding.depends_on == ["node_2"]
    assert "node_5" in review.findings[1].forces
    reasons = " ".join(finding.reasons)
    assert all(
        word in reasons
        for word in ("talent", "sounds", "colour", "animations", "labels", "anchor", "combat")
    )
    assert "Private label" not in review.model_dump_json()
    choices = dict(node_2="omit", node_3="rebuild", node_4="rebuild", node_5="rebuild")
    with pytest.raises(AuraError, match="anchored"):
        convert(doc, choices, review.review_id)
    result = convert(doc, choices | {"node_5": "omit"}, review.review_id)
    assert result.omitted == ["Display 2", "Display 5"]
    assert len(decode(result.paste)["c"]) == 2


def test_standalone_requires_approval_and_preserves_load_and_identity_settings(tmp_path):
    row = group()["c"][1]
    row["triggers"][1]["trigger"].update(track="auto", use_exact_spellName=False)
    row["load"].update(use_alive=True, use_mounted=False, use_never=True, use_combat=False)
    row["actions"]["finish"] = {"do_sound": True}
    paste = single(row)
    with TestClient(create_app(tmp_path / "standalone.db")) as client:
        report = client.post("/inspect", json=dict(paste=paste)).json()
        review = report["conversion"]
        assert not report["editable"] and not review["blocked"]
        (finding,) = review["findings"]
        assert finding["verdict"] == "choose" and finding["options"] == ["rebuild"]
        assert "Never load" in " ".join(finding["reasons"])
        body = dict(paste=paste, review_id=review["review_id"], choices={"node_1": "rebuild"})
        for bad in (dict(choices={}), dict(choices={"node_1": "keep"}), dict(review_id="0" * 64)):
            assert client.post("/convert", json=body | bad).status_code in (400, 409, 422)
        response = client.post("/convert", json=body)
        assert response.status_code == 201, response.text
        draft = response.json()
        assert draft["separate"] and draft["converted"] and draft["rebuilt"] == ["Display 1"]
        exported = client.post(
            "/sessions/" + draft["id"] + "/export", json=dict(base_revision=0)
        ).json()
        assert exported["mode"] == "new"
        assert "Cast your learned rank" in exported["instructions"]
        doc = decode(exported["paste"])
        assert "c" not in doc
        icon = doc["d"]
        assert icon["id"] != row["id"] and icon["uid"] != row["uid"]
        assert icon["load"]["use_class_and_spec"] is True
        assert icon["load"]["class_and_spec"]["single"] == 1486
        assert icon["load"]["use_never"] is True and "use_class" not in icon["load"]
        assert load_filters(icon) == dict(alive=True, mounted=False, combat=False)
        assert not icon["actions"]["finish"] and icon["xOffset"] == 0 and icon["yOffset"] == 2
        assert cooldowns.spell_id(icon) == 20271 and cooldowns.show(icon) == "cooldown"


def test_inspection_and_export_share_only_relevant_client_checks(tmp_path):
    examples = Path(__file__).parents[1] / "examples"
    data = _thaw(decode((examples / "m2-spell-timers.txt").read_text().strip()))
    assert len(diagnose(encode(data)).client_checks) == 1
    data["c"][1]["triggers"][1]["trigger"] = {
        "type": "cdm",
        "event": "Blizzard Cooldown Manager",
        "private": "do_not_echo",
    }
    data["c"][2] = decode((examples / "m2-judgement-wisdom.txt").read_text().strip())["d"]
    paste = encode(data)
    with TestClient(create_app(tmp_path / "checks.db")) as client:
        report = client.post("/inspect", json={"paste": paste}).json()
        assert report["editable"] and len(report["client_checks"]) == 3
        draft = client.post("/sessions", json=dict(mode="edit", paste=paste)).json()
        out = client.post(f"/sessions/{draft['id']}/export", json=dict(base_revision=0)).json()
        assert out["paste"] == paste
        for check in report["client_checks"]:
            assert check in out["instructions"]
        assert all(
            s in out["instructions"]
            for s in ("Cooldown Manager", "selected effect", "learned rank")
        )
        assert "do_not_echo" not in out["instructions"]
