"""Exercise newer FA schemas with synthetic field changes on real editor layouts."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin.api import create_app
from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import decode, encode
from aura_goblin.compatibility import PACK
from aura_goblin.conversion import assess
from aura_goblin.cooldowns import cooldown_icon
from aura_goblin.diagnostics import diagnose
from aura_goblin.document import inspect
from aura_goblin.editing import (
    CooldownShow,
    MakeCopy,
    Offset,
    Proposal,
    Resize,
    Visibility,
)
from aura_goblin.history import History
from aura_goblin.inference import context
from aura_goblin.paladin import seal_tracker
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Start, Workspace

NEW = PACK.schema_version + 1
EXTRA = {"futureOptions": {1: True, "details": {2: "private extension data"}}}
SIZE = Resize(op="resize", width=61, height=57)
MOVE = Offset(op="set_screen_offset", x=4, y=-25)
SHOW = Visibility(op="set_visibility", mode="always")


def newer(source=None, **changes):
    data = decode(source or rejuvenation())
    return {**data, "d": {**data["d"], "internalVersion": NEW, **EXTRA, **changes}}


def proposal(*operations):
    return Proposal(base_revision=0, operations=operations)


@pytest.mark.parametrize("version", [PACK.addon, "1.5.0"])
def test_matching_layout_keeps_controls_and_preserves_extensions(version):
    data = {**newer(), "s": version}
    paste = encode(data)
    report = diagnose(paste)
    assert report.editable and f"unverified schema {NEW}" in report.summary
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert state.view("demo").newer_schema and state.view("demo").summary.recipe == "druid"
    prompt = context(state, "grey when missing")
    assert "private extension" not in prompt
    assert "visibility" in json.loads(prompt)["capabilities"]["selected_fields"]
    assert "display_name" not in json.loads(prompt)["capabilities"]["selected_fields"]
    edit = History.start(paste).apply(proposal(SHOW))
    after = edit.current.original
    assert after["d"]["triggers"][1]["trigger"]["secretShowOn"] == "showAlways"
    assert after["s"] == version and after["d"]["internalVersion"] == NEW
    assert equal(after["d"]["futureOptions"], EXTRA["futureOptions"])
    assert edit.navigate("undo", 1).current.paste == paste


def test_cooldown_keeps_compatible_trigger_edits():
    data = newer(cooldown_icon("Shield", "PRIEST", (17,)))
    state = Workspace.start(Start(mode="edit", paste=encode(data)))
    assert state.view("demo").summary.recipe == "cooldown"
    updated = decode(state.apply(proposal(CooldownShow(op="set_cooldown_show", show="ready"))))
    assert updated["d"]["internalVersion"] == NEW
    assert equal(updated["d"]["futureOptions"], EXTRA["futureOptions"])
    assert not equal(updated["d"]["triggers"], data["d"]["triggers"])


@pytest.mark.parametrize(
    "changes,allowed,valid,invalid",
    [
        ({"triggers": {1: {"unknown": "private"}}}, {"position", "size"}, SIZE, SHOW),
        ({"width": {"auto": True}}, {"position"}, MOVE, SIZE),
        ({"xOffset": False}, {"size"}, SIZE, MOVE),
    ],
)
def test_partial_support_is_independent_and_atomic(changes, allowed, valid, invalid):
    data = newer(**changes)
    paste = encode(data)
    state = Workspace.start(Start(mode="edit", paste=paste))
    view = state.view("demo")
    assert view.summary is None and view.nodes[0].summary is None
    prompt = context(state, "edit")
    assert "private" not in prompt and "group" not in json.loads(prompt)
    scope = json.loads(prompt)["capabilities"]
    assert set(scope["selected_fields"]) == allowed and scope["designs"] == ["edit"]
    with pytest.raises(AuraError):
        state.propose(proposal(valid, invalid))
    assert not state.pending and state.export_paste() == paste
    changes = {"width": 61, "height": 57} if valid == SIZE else {"xOffset": 4, "yOffset": -25}
    result = decode(state.apply(proposal(valid)))
    assert equal(result, {**data, "d": {**data["d"], **changes}})


def test_mixed_nested_group_validates_only_the_selected_operation():
    data = decode((Path(__file__).parents[1] / "examples" / "m0-nested.txt").read_text())
    changed = {**data["c"][3], "internalVersion": NEW, "triggers": {"next": True}, **EXTRA}
    data = {**data, "c": {**data["c"], 3: changed}}
    paste = encode(data)
    assert diagnose(paste).editable
    history = History.start(paste)
    with pytest.raises(AuraError, match="unverified"):
        history.apply(proposal(SHOW.model_copy(update={"target": "node_4"})))
    resized = history.apply(proposal(SIZE.model_copy(update={"target": "node_4"})))
    expected = {**changed, "height": 57, "width": 61}
    assert equal(resized.current.original, {**data, "c": {**data["c"], 3: expected}})


def test_unverified_schemas_cannot_rebuild_or_rewrite_identity():
    data = newer(seal_tracker())
    paste = encode(data)
    with pytest.raises(AuraError, match="identities"):
        History.start(paste).apply(proposal(MakeCopy(op="make_copy")))
    with pytest.raises(AuraError, match="Conversion"):
        assess(inspect(paste))
    for source in (rejuvenation(), seal_tracker()):
        unsafe = encode(newer(source, customText="private"))
        report = diagnose(unsafe)
        assert (
            not report.editable and report.findings and not report.rebuild and not report.conversion
        )
        with pytest.raises(AuraError):
            History.start(unsafe)


@pytest.mark.parametrize("version", ["5.19.2", "9.0.0"])
def test_newer_schemas_do_not_establish_provenance(version):
    report = diagnose(encode({**newer(seal_tracker()), "s": version}))
    assert not report.editable and not report.conversion and report.provenance != "foreverauras"


def test_partial_edit_through_import_worker_and_session(tmp_path):
    data = newer(triggers={1: {"trigger": {"type": "another", "next": 12}}})
    paste = encode(data)
    with TestClient(create_app(tmp_path / "future.db")) as client:
        report = client.post("/inspect", json={"paste": paste}).json()
        assert report["editable"] and report["highest_schema"] == NEW
        view = client.post("/sessions", json={"mode": "edit", "paste": paste}).json()
        assert view["newer_schema"] and "unverified" in view["compatibility_warning"]
        url = "/sessions/" + view["id"]
        turn = {"base_revision": 0, "turn_id": "size", "text": "size 64"}
        review = client.post(url + "/turns", json=turn).json()["pending"]
        assert "Size changed" in review["changes"][0]
        decision = {"base_revision": 0, "proposal_id": review["id"], "accept": True}
        assert client.post(url + "/decisions", json=decision).status_code == 200
        result = client.post(url + "/export", json={"base_revision": 1}).json()
        assert equal(
            decode(result["paste"]), {**data, "d": {**data["d"], "width": 64, "height": 64}}
        )
