from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin import layouts
from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.copies import make_copy
from aura_goblin.diagnostics import diagnose
from aura_goblin.document import inspect
from aura_goblin.editing import MakeCopy, Proposal, Resize
from aura_goblin.history import History, compare
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import AuraError, equal

NESTED = (Path(__file__).parents[1] / "examples" / "m0-nested.txt").read_text(encoding="ascii")
COPY = Proposal(base_revision=0, operations=(MakeCopy(op="make_copy"),))


def identities(paste):
    doc = inspect(paste)
    return {d.name for d in doc.displays}, {d.uid for d in doc.displays}


def test_fresh_uids_skip_existing_and_already_generated_ids(monkeypatch):
    taken = {"a" * 11}
    draws = iter("a" * 11 + "b" * 22 + "c" * 11)
    monkeypatch.setattr(layouts.secrets, "choice", lambda _: next(draws))
    assert layouts.fresh_uid(taken) == "b" * 11
    assert layouts.fresh_uid(taken) == "c" * 11
    assert taken == {char * 11 for char in "abc"}


def test_a05_fa_export_with_wa_prefix_needs_no_conversion():
    assert NESTED.strip().startswith("!WA:2!")
    report = diagnose(NESTED)
    assert report.provenance == "foreverauras" and report.editable
    assert report.summary.startswith("Exported by ForeverAuras 1.4.73. No conversion needed.")
    legacy = decode(NESTED)
    old = encode({**legacy, "s": "5.19.2", "d": {**legacy["d"], "internalVersion": 85}})
    assert diagnose(old).provenance == "weakauras"


@pytest.mark.parametrize("paste", [NESTED, group_preset("paladin"), RECIPES["druid"]()])
def test_a05_copy_has_distinct_ids_and_valid_references(paste):
    start = History.start(paste)
    copied = start.apply(COPY)
    names, uids = identities(paste)
    new_names, new_uids = identities(copied.current.paste)
    assert not names & new_names and not uids & new_uids
    assert len(new_uids) == len(uids) and len(new_names) == len(names)
    assert all(name.endswith(" (copy)") for name in new_names)
    before, after = start.current.displays, copied.current.displays
    by_name = {old.name: new.name for old, new in zip(before, after, strict=True)}
    for old, new in zip(before, after, strict=True):
        assert new.region == old.region and new.parent == by_name.get(old.parent or "")
    (summary, *rest) = compare(start.current, copied.current)
    assert summary.startswith("Separate copy: new names and UIDs") and rest == []
    assert copied.navigate("undo", 1).current.paste == paste
    edited = copied.apply(
        Proposal(
            base_revision=1,
            operations=(Resize(op="resize", target=f"node_{len(after)}", width=40, height=40),),
        )
    )
    changes = compare(start.current, edited.current)
    assert len(changes) == 2 and "Size changed from (48, 48) to (40, 40)." in changes[1]


def test_copy_of_copy_and_references():
    data = decode(group_preset("paladin"))
    root = {**data["d"], "regionType": "dynamicgroup", "sortHybridTable": {}}
    seal, judgement = data["c"][1], data["c"][2]
    root["sortHybridTable"] = {seal["id"]: True, "Elsewhere": True}
    judgement = {
        **judgement,
        "anchorFrameType": "SELECTFRAME",
        "anchorFrameFrame": "ForeverAuras:" + seal["id"],
    }
    seal = {**seal, "anchorFrameType": "SELECTFRAME", "anchorFrameFrame": "WeakAuras:Elsewhere"}
    paste = encode({**data, "d": root, "c": {1: seal, 2: judgement}})
    copied = make_copy(inspect(paste))
    out = decode(copied.paste)
    new_seal = out["c"][1]["id"]
    assert new_seal == seal["id"] + " (copy)"
    assert out["c"][2]["anchorFrameFrame"] == "ForeverAuras:" + new_seal
    assert out["c"][1]["anchorFrameFrame"] == "WeakAuras:Elsewhere"
    assert equal(out["d"]["sortHybridTable"], {new_seal: True, "Elsewhere": True})
    changes = compare(inspect(paste), copied)
    assert any("outside this export" in change for change in changes)
    again = make_copy(copied)
    assert decode(again.paste)["c"][1]["id"] == seal["id"] + " (copy 2)"


def test_copy_rules():
    start = History.start(group_preset("paladin"))
    with pytest.raises(AuraError, check=lambda error: "Make the copy first" in str(error)):
        start.apply(
            Proposal(
                base_revision=0,
                operations=(MakeCopy(op="make_copy"), Resize(op="resize", width=9, height=9)),
            )
        )
    data = decode(group_preset("paladin"))
    children = dict(data["c"])
    children[1] = {**children[1], "customText": "function() return WeakAuras.GetRegion('x') end"}
    with pytest.raises(AuraError, check=lambda error: "Copying is blocked" in str(error)):
        make_copy(inspect(encode({**data, "c": children})))


def test_copy_in_the_workspace(tmp_path):
    with TestClient(create_app(tmp_path / "copy.db")) as client:
        view = client.post("/sessions", json={"mode": "edit", "paste": NESTED}).json()
        url = "/sessions/" + view["id"]
        assert client.post(url + "/export", json={"base_revision": 0}).json()["mode"] == "update"
        turn = {"base_revision": 0, "turn_id": "c1", "text": "make a copy"}
        pending = client.post(url + "/turns", json=turn).json()["pending"]
        assert pending["changes"][0].startswith("Separate copy: new names and UIDs for 4")
        decision = {"base_revision": 0, "proposal_id": pending["id"], "accept": True}
        applied = client.post(url + "/decisions", json=decision).json()
        assert all(node["name"].endswith(" (copy)") for node in applied["nodes"])
        exported = client.post(url + "/export", json={"base_revision": 1}).json()
        assert exported["mode"] == "new" and "original stays unchanged" in exported["warning"]
        assert not identities(exported["paste"])[1] & identities(NESTED)[1]


def test_copy_rewrites_glow_targets_inside_the_export():
    data = decode(group_preset("paladin"))
    seal, judgement = data["c"][1], data["c"][2]
    target = "WeakAuras:" + seal["id"]
    glow = {"glow_action": "show", "glow_frame_type": "FRAMESELECTOR", "glow_frame": target}
    away = {**glow, "glow_frame": "ForeverAuras:Elsewhere"}
    judgement = {
        **judgement,
        "actions": {
            "start": dict(glow),
            "finish": {**glow, "glow_frame_type": "UNITFRAME"},
            "init": {},
        },
        "conditions": {
            1: {
                "check": {},
                "changes": {
                    1: {"property": "glowexternal", "value": away},
                    2: {"property": "glowexternal", "value": dict(glow)},
                    3: {"property": "alpha", "value": 0.5},
                },
            }
        },
    }
    paste = encode({**data, "c": {1: seal, 2: judgement}})
    out = decode(make_copy(inspect(paste)).paste)["c"][2]
    new = "WeakAuras:" + seal["id"] + " (copy)"
    assert out["actions"]["start"]["glow_frame"] == new
    assert out["actions"]["finish"]["glow_frame"] == new
    changes = out["conditions"][1]["changes"]
    assert changes[1]["value"]["glow_frame"] == "ForeverAuras:Elsewhere"
    assert changes[2]["value"]["glow_frame"] == new
    assert changes[3]["value"] == 0.5
    assert any(
        "outside this export" in c for c in compare(inspect(paste), make_copy(inspect(paste)))
    )


def test_undoing_a_copy_says_the_previous_names_are_back(tmp_path):
    with TestClient(create_app(tmp_path / "undo.db")) as client:
        view = client.post("/sessions", json={"mode": "edit", "paste": NESTED}).json()
        url = "/sessions/" + view["id"]
        turn = {"base_revision": 0, "turn_id": "c1", "text": "make a copy"}
        pending = client.post(url + "/turns", json=turn).json()["pending"]
        decision = {"base_revision": 0, "proposal_id": pending["id"], "accept": True}
        client.post(url + "/decisions", json=decision)
        undone = client.post(url + "/history", json={"base_revision": 1, "direction": "undo"})
        latest = undone.json()["latest"]
        assert latest[0].startswith("Previous names and UIDs back for 4")
        assert not any("Separate copy" in line for line in latest)
        assert not undone.json()["separate"]
        redone = client.post(url + "/history", json={"base_revision": 2, "direction": "redo"})
        assert redone.json()["latest"][0].startswith("Separate copy")


def test_fresh_names_avoid_names_the_export_mentions():
    data = decode(group_preset("paladin"))
    root = {**data["d"], "regionType": "dynamicgroup"}
    seal, judgement = data["c"][1], data["c"][2]
    root["sortHybridTable"] = {seal["id"] + " (copy)": True}
    judgement = {
        **judgement,
        "anchorFrameType": "SELECTFRAME",
        "anchorFrameFrame": "WeakAuras:" + judgement["id"] + " (copy)",
    }
    paste = encode({**data, "d": root, "c": {1: seal, 2: judgement}})
    out = decode(make_copy(inspect(paste)).paste)
    assert out["c"][1]["id"] == seal["id"] + " (copy 2)"
    assert out["c"][2]["id"] == judgement["id"] + " (copy 2)"
    assert out["c"][2]["anchorFrameFrame"] == "WeakAuras:" + judgement["id"] + " (copy)"
