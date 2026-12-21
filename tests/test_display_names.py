from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aura_goblin import inference
from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.design import Create, Edit, Extend, MoveMember, Revise, compile_design
from aura_goblin.document import inspect
from aura_goblin.recipes import group_preset
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

SPELL = "druid/Rejuvenation"
AURA = dict(type="aura", spell=SPELL, unit="player", caster="mine")
ITEM = dict(type="cooldown", source=dict(type="item", item_id=13446), show="always")


def accept(state, **names):
    state.decide(
        Decision(
            base_revision=state.revision, proposal_id=state.pending.id, accept=True, names=names
        )
    )


def test_live_tool_requires_names_only_when_creating_displays_or_groups():
    named = dict(ITEM, display_name="Heal")

    def response(design, group=False):
        return inference.Response.model_validate(
            dict(result=dict(kind="propose", unmet_request=None, base_revision=0, design=design)),
            context={"has_group": group},
        )

    with pytest.raises(ValidationError, match="display_name"):
        response(dict(type="create", icons=[ITEM]))
    with pytest.raises(ValidationError, match="group_name"):
        response(dict(type="create", icons=[named, named]))
    with pytest.raises(ValidationError, match="group_name"):
        response(dict(type="extend", icons=[named]))
    with pytest.raises(ValidationError, match="display_name"):
        response(
            dict(
                type="revise", edits=[dict(type="edit", target="node_2", show="always")], add=[ITEM]
            ),
            True,
        )
    response(dict(type="extend", icons=[named]), True)
    response(dict(type="create", icons=[named]))
    response(dict(type="edit", target="root", show="always"))


def retarget(state, target, number, name=None):
    edit = Edit.model_validate(
        dict(
            type="edit", target=target, source=dict(type="item", item_id=number), display_name=name
        )
    )
    state.propose(compile_design(edit, state.revision, set()))
    assert state.pending


def test_source_names_survive_reorder_manual_override_undo_and_branch():
    state = Workspace.start(Start(mode="create"))
    creation = Create.model_validate(
        dict(
            type="create",
            group_name="Supplies",
            icons=[
                dict(ITEM, display_name="Panic button", player_named=True),
                dict(ITEM, display_name="Healing Potion"),
            ],
        )
    )
    state.propose(compile_design(creation, 0, set()))
    accept(state)
    state.propose(compile_design(MoveMember(type="reorder", target="node_3", position=1), 1, set()))
    accept(state)
    state = Workspace.model_validate_json(state.model_dump_json())
    retarget(state, "node_3", 6149, "Suggested mana")
    assert not state.pending.names
    accept(state)
    retarget(state, "node_2", 3928)
    assert state.pending.names == {"node_2": "Superior Healing Potion"}
    accept(state, node_2="My heals")
    assert [d.name for d in state.document().displays] == ["Supplies", "My heals", "Panic button"]
    state.navigate(Navigate(base_revision=4, direction="undo"))
    state.navigate(Navigate(base_revision=5, direction="redo"))
    retarget(state, "node_2", 13444)
    assert not state.pending.names
    accept(state)
    for _ in range(2):
        state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    retarget(state, "node_2", 13444)
    assert state.pending.names == {"node_2": "Major Mana Potion"}
    accept(state)
    assert not state.view("test").can_redo
    assert [d.name for d in state.document().displays] == [
        "Supplies",
        "Major Mana Potion",
        "Panic button",
    ]


def test_rename_and_legacy_sessions_protect_names_on_later_source_changes():
    state = Workspace.start(Start(mode="create"))
    state.propose(
        compile_design(Create.model_validate(dict(type="create", icons=[ITEM])), 0, set())
    )
    accept(state)
    old = Workspace.model_validate_json(state.model_dump_json(exclude={"automatic_names"}))
    retarget(old, "root", 3928)
    assert not old.pending.names
    rename = Edit(type="edit", target="root", display_name="Potion key")
    state.propose(compile_design(rename, 1, set()))
    accept(state)
    retarget(state, "root", 3928, "Heal")
    assert not state.pending.names
    accept(state)
    assert state.document().displays[0].name == "Potion key"


def test_automatic_names_disambiguate_duplicates_and_follow_slot_changes():
    state = Workspace.start(Start(mode="create"))
    creation = Create.model_validate(
        dict(
            type="create",
            group_name="My supplies",
            icons=[
                dict(ITEM, display_name="Greater Mana Potion"),
                dict(ITEM, display_name="Healing Potion"),
            ],
        )
    )
    state.propose(compile_design(creation, 0, set()))
    accept(state)
    retarget(state, "node_3", 6149)
    assert state.pending.names == {"node_3": "Greater Mana Potion 2"}
    accept(state)
    slot = Edit.model_validate(
        dict(type="edit", target="node_3", source=dict(type="equipment_slot", slot=13))
    )
    state.propose(compile_design(slot, 2, set()))
    assert "trinket" in state.pending.names["node_3"].lower()
    accept(state)
    assert state.document().displays[0].name == "My supplies"


def test_model_suggestions_amended_in_one_review_then_preserved_on_extend():
    state = Workspace.start(Start(mode="create"))
    design = Create.model_validate(
        dict(
            type="create",
            group_name="Healing",
            icons=[dict(AURA, display_name="My HoT"), dict(ITEM, display_name="Potion")],
        )
    )
    inference.handle_reply(
        state,
        inference.context(state, "Rejuvenation and item 13446"),
        inference.Propose(base_revision=0, design=design),
    )
    assert state.pending.names == {"node_1": "Healing", "node_2": "My HoT", "node_3": "Potion"}
    state = Workspace.model_validate_json(state.model_dump_json())
    accept(state, node_1="Raid healing", node_2="Rejuv")
    before = state.document().displays
    assert [d.name for d in before] == ["Raid healing", "Rejuv", "Potion"]
    addition = Extend.model_validate(
        dict(type="extend", group_name="Ignored", icons=[dict(AURA, display_name="Rejuv")])
    )
    state.propose(compile_design(addition, 1, {SPELL}))
    assert state.pending.names == {"node_4": "Rejuv 2"}
    with pytest.raises(AuraError):
        accept(state, node_1="Not offered")
    with pytest.raises(AuraError):
        accept(state, node_4="Potion")
    assert state.revision == 1
    accept(state)
    assert state.document().displays[:3] == before
    assert state.document().displays[-1].name == "Rejuv 2"


def test_mixed_displays_can_swap_names_and_resize_in_one_revision():
    state = Workspace.start(Start(mode="create"))
    design = Create.model_validate(
        dict(
            type="create",
            group_name="Restoration",
            icons=[
                dict(AURA, display={"type": "bar"}, display_name="Duration"),
                dict(AURA, display={"type": "text"}, display_name="Remaining"),
            ],
        )
    )
    state.propose(compile_design(design, 0, {SPELL}))
    accept(state)
    before = state.document().displays
    assert [d.name for d in before] == ["Restoration", "Duration", "Remaining"]
    swap = Revise.model_validate(
        dict(
            type="revise",
            edits=[
                dict(
                    type="edit",
                    target="node_2",
                    display_name="Remaining",
                    size={"width": 190, "height": 24},
                ),
                dict(type="edit", target="node_3", display_name="Duration"),
            ],
        )
    )
    state.propose(compile_design(swap, 1, set()))
    accept(state)
    after = state.document()
    assert [d.uid for d in after.displays] == [d.uid for d in before]
    assert [d.name for d in after.displays] == ["Restoration", "Remaining", "Duration"]
    assert after.original["c"][1]["width"] == 190
    assert len(state.latest) >= 3


def test_default_names_and_source_switch_keep_the_players_name():
    state = Workspace.start(Start(mode="create"))
    first = Create.model_validate(dict(type="create", icons=[AURA]))
    state.propose(compile_design(first, 0, {SPELL}))
    assert state.pending.names == {"node_1": "Rejuvenation"}
    accept(state, node_1="Emergency")
    original = state.document().displays[0]
    replacement = Create.model_validate(
        dict(type="create", icons=[dict(ITEM, display_name="Potion")])
    )
    state.propose(compile_design(replacement, 1, set()))
    assert not state.pending.names
    accept(state)
    assert state.document().displays[0] == original
    state.propose(
        compile_design(Extend.model_validate(dict(type="extend", icons=[AURA])), 2, {SPELL})
    )
    assert state.pending.names == {"node_1": "Emergency & Rejuvenation", "node_3": "Rejuvenation"}
    accept(state)
    assert state.document().displays[1].uid == original.uid


def test_nested_group_chat_rename_rewrites_links_and_history_without_leaking_names():
    paste = (Path(__file__).parents[1] / "examples/m0-nested.txt").read_text(encoding="ascii")
    state = Workspace.start(Start(mode="edit", paste=paste))
    before = state.document()
    state.select("node_4")
    names = ["Paladin", "Seal", "Debuffs", "My Judgements"]
    design = Revise(
        type="revise",
        edits=[
            Edit(type="edit", target=f"node_{i}", display_name=name)
            for i, name in enumerate(names, 1)
        ],
    )
    prompt = inference.context(state, "Rename the group and all members")
    inference.handle_reply(state, prompt, inference.Propose(base_revision=0, design=design))
    assert len(state.pending.changes) == 4
    accept(state, node_4="Raid debuffs")
    after = inspect(state.export_paste())
    assert [d.uid for d in after.displays] == [d.uid for d in before.displays]
    assert [d.name for d in after.displays] == [*names[:3], "Raid debuffs"]
    assert [d.parent for d in after.displays] == [None, "Paladin", "Paladin", "Debuffs"]
    assert after.original["d"]["controlledChildren"] == {1: "Seal", 2: "Debuffs"}
    assert after.original["c"][2]["controlledChildren"] == {1: "Raid debuffs"}
    assert not state.separate() and state.selected == "node_4"
    assert "Raid debuffs" not in inference.context(state, "what is this?")
    state.navigate(Navigate(direction="undo", base_revision=1))
    assert state.document().paste == before.paste
    state.navigate(Navigate(direction="redo", base_revision=2))
    assert state.document().paste == after.paste


def test_rename_retargets_glows_sort_and_anchors_but_cannot_capture_external_names():
    data = decode(group_preset("paladin"))
    root, first, second = dict(data["d"]), dict(data["c"][1]), dict(data["c"][2])
    data = {**data, "d": root, "c": {1: first, 2: second}}
    root["regionType"] = "dynamicgroup"
    root["sortHybridTable"] = {first["id"]: True, "Outside": True}
    first["anchorFrameFrame"] = "WeakAuras:Outside"
    second["anchorFrameFrame"] = "ForeverAuras:" + first["id"]
    second["actions"] = dict(second["actions"])
    second["actions"]["start"] = {
        "glow_action": "show",
        "glow_frame_type": "FRAMESELECTOR",
        "glow_frame": "WeakAuras:" + first["id"],
    }
    state = Workspace.start(Start(mode="edit", paste=encode(data)))
    for name in ("Outside", second["id"]):
        with pytest.raises(AuraError):
            state.propose(
                compile_design(Edit(type="edit", target="node_2", display_name=name), 0, set())
            )
    state.propose(
        compile_design(Edit(type="edit", target="node_2", display_name="Active"), 0, set())
    )
    accept(state)
    out = decode(state.export_paste())
    assert out["d"]["sortHybridTable"] == {"Active": True, "Outside": True}
    assert out["c"][1]["anchorFrameFrame"] == "WeakAuras:Outside"
    assert out["c"][2]["anchorFrameFrame"] == "ForeverAuras:Active"
    assert out["c"][2]["actions"]["start"]["glow_frame"] == "WeakAuras:Active"


@pytest.mark.parametrize("name", ["", "  ", "x\ny", "|cffff0000red", "x" * 81])
def test_invalid_names_are_rejected(name):
    with pytest.raises(ValidationError):
        Edit(type="edit", target="root", display_name=name)


def test_inspector_and_review_rename_single_import_without_changing_settings(tmp_path):
    with TestClient(create_app(tmp_path / "names.db")) as client:
        draft = client.post("/sessions", json={"mode": "create", "recipe": "druid"}).json()
        path = "/sessions/" + draft["id"]
        initial = client.post(path + "/export", json={"base_revision": 0}).json()["paste"]
        draft = client.post("/sessions", json={"mode": "edit", "paste": initial}).json()
        path = "/sessions/" + draft["id"]
        pending = client.post(
            path + "/customize",
            json=dict(
                base_revision=0,
                catalogue_id=draft["catalogue_id"],
                design=dict(type="edit", target="root", display_name="Rejuv"),
            ),
        ).json()["pending"]
        assert pending["names"] == {"node_1": "Rejuv"}
        view = client.post(
            path + "/decisions",
            json=dict(
                base_revision=0,
                proposal_id=pending["id"],
                accept=True,
                names={"node_1": "My Rejuv"},
            ),
        ).json()
        assert view["root_name"] == "My Rejuv"
        result = client.post(path + "/export", json={"base_revision": 1}).json()
        assert result["mode"] == "update"
        assert decode(result["paste"])["d"] == {**decode(initial)["d"], "id": "My Rejuv"}
