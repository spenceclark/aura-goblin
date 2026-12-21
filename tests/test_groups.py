from pathlib import Path

import pytest

from aura_goblin.codec import decode, encode
from aura_goblin.editing import Glow, Offset, Proposal, Resize
from aura_goblin.groups import nodes
from aura_goblin.history import History, compare
from aura_goblin.recipes import group_preset
from aura_goblin.serialization import AuraError, equal

NESTED = Path(__file__).parents[1] / "examples" / "m0-nested.txt"
UNFAMILIAR = {"zzFutureSetting": {1: "keep me", "depth": {"x": 7.5}}}


def tracker(**extra):
    data = decode(group_preset("paladin"))
    children = dict(data["c"])
    children[2] = {**children[2], **UNFAMILIAR, **extra}
    return encode({**data, "c": children})


def propose(*operations, revision=0):
    return Proposal(base_revision=revision, operations=operations)


def test_a04_resize_one_child_preserves_everything_else_and_undo_restores():
    paste = "  " + tracker() + "\n"
    start = History.start(paste)
    ids = [node.id for node in nodes(start.current)]
    assert ids == ["node_1", "node_2", "node_3"]
    edited = start.apply(propose(Resize(op="resize", target="node_3", width=52, height=40)))
    before, after = decode(paste), decode(edited.current.paste)
    assert edited.current.displays == start.current.displays
    assert equal(before["d"], after["d"]) and equal(before["c"][1], after["c"][1])
    changed = {k for k in before["c"][2] if not equal(before["c"][2][k], after["c"][2][k])}
    assert changed == {"width", "height"}
    assert (after["c"][2]["width"], after["c"][2]["height"]) == (52, 40)
    assert equal(after["c"][2]["zzFutureSetting"], UNFAMILIAR["zzFutureSetting"])
    assert equal(after["c"][2]["load"], before["c"][2]["load"])
    assert [row["uid"] for row in after["c"].values()] == [
        row["uid"] for row in before["c"].values()
    ]
    assert compare(start.current, edited.current) == (
        "Display 3: Size changed from (48, 48) to (52, 40).",
    )
    undone = edited.navigate("undo", 1)
    assert undone.current.paste == paste
    assert compare(start.current, undone.current) == ()


def test_nested_group_child_and_group_position():
    start = History.start(NESTED.read_text(encoding="ascii"))
    assert [node.display.region for node in nodes(start.current)] == [
        "group",
        "icon",
        "group",
        "icon",
    ]
    deep = start.apply(propose(Resize(op="resize", target="node_4", width=30, height=30)))
    assert decode(deep.current.paste)["c"][3]["width"] == 30
    assert (
        decode(deep.current.paste)["c"][3]["parent"]
        == decode(start.current.paste)["c"][3]["parent"]
    )
    moved = deep.apply(
        propose(Offset(op="set_screen_offset", target="root", x=5, y=-6), revision=1)
    )
    root = decode(moved.current.paste)["d"]
    assert (root["xOffset"], root["yOffset"]) == (5, -6)
    (change,) = compare(deep.current, moved.current)
    assert change.startswith("The group: Position changed") and change.endswith("to (5, -6).")


def test_recipe_edits_apply_only_to_matching_children():
    start = History.start(tracker())
    glowing = start.apply(propose(Glow(op="set_expiry_glow", target="node_2", below_seconds=3)))
    seal = decode(glowing.current.paste)["c"][1]
    assert seal["conditions"][1]["check"]["value"] == 3
    assert compare(start.current, glowing.current) == ("Display 2: Added a glow below 3 seconds.",)
    with pytest.raises(AuraError, check=lambda error: "size and position only" in str(error)):
        start.apply(propose(Glow(op="set_expiry_glow", target="node_3", below_seconds=3)))


@pytest.mark.parametrize(
    ("operations", "message"),
    [
        (
            (
                Resize(op="resize", target="node_2", width=50, height=50),
                Resize(op="resize", target="node_3", width=50, height=50),
            ),
            "one display",
        ),
        ((Resize(op="resize", target="node_9", width=50, height=50),), "Unknown display"),
        ((Resize(op="resize", target="root", width=50, height=50),), "fixed size"),
    ],
)
def test_invalid_group_edits_leave_history_unchanged(operations, message):
    start = History.start(tracker())
    with pytest.raises(AuraError, check=lambda error: message in str(error)):
        start.apply(Proposal(base_revision=0, operations=operations))
    assert start.revision == 0 and len(start.documents) == 1


def test_dynamic_group_members_cannot_move():
    data = decode(group_preset("paladin"))
    paste = encode({**data, "d": {**data["d"], "regionType": "dynamicgroup"}})
    start = History.start(paste)
    with pytest.raises(AuraError, check=lambda error: "Move the group" in str(error)):
        start.apply(propose(Offset(op="set_screen_offset", target="node_2", x=1, y=1)))
    start.apply(propose(Resize(op="resize", target="node_2", width=40, height=40)))


def test_groups_with_custom_code_or_missing_uids_are_inspection_only():
    with pytest.raises(AuraError, check=lambda error: "Custom code" in str(error)):
        History.start(tracker(customText="function() return 1 end"))
    data = decode(group_preset("paladin"))
    children = dict(data["c"])
    children[1] = {k: v for k, v in children[1].items() if k != "uid"}
    with pytest.raises(AuraError, check=lambda error: "UID" in str(error)):
        History.start(encode({**data, "c": children}))


def test_a04_group_session_through_the_api(tmp_path):
    from fastapi.testclient import TestClient

    from aura_goblin.api import create_app

    paste = tracker()
    with TestClient(create_app(tmp_path / "groups.db")) as client:
        assert client.post("/inspect", json={"paste": paste}).json()["editable"]
        view = client.post("/sessions", json={"mode": "edit", "paste": paste}).json()
        url = "/sessions/" + view["id"]
        assert [n["id"] for n in view["nodes"]] == ["node_1", "node_2", "node_3"]
        assert view["summary"] is None and view["selected"] == "node_1"
        assert view["nodes"][1]["summary"]["recipe"] == "rank"
        assert view["nodes"][2]["summary"] is None and view["nodes"][2]["width"] == 48
        turn = {"base_revision": 0, "turn_id": "t1", "text": "size 52x40"}
        pending = client.post(url + "/turns", json={**turn, "selected_node": "node_3"}).json()
        assert pending["selected"] == "node_3"
        assert pending["pending"]["changes"] == [
            "Display 3: Size changed from (48, 48) to (52, 40)."
        ]
        decision = {"base_revision": 0, "proposal_id": pending["pending"]["id"], "accept": True}
        applied = client.post(url + "/decisions", json=decision).json()
        assert applied["nodes"][2]["width"] == 52 and applied["nodes"][1]["width"] == 48
        exported = client.post(url + "/export", json={"base_revision": 1}).json()
        assert exported["mode"] == "update"
        after = decode(exported["paste"])
        assert equal(after["c"][2]["zzFutureSetting"], UNFAMILIAR["zzFutureSetting"])
        undone = client.post(
            url + "/history", json={"base_revision": 1, "direction": "undo"}
        ).json()
        assert undone["changes"] == []
        original = client.post(url + "/export", json={"base_revision": 2}).json()["paste"]
        assert original == paste
        bad = client.post(
            url + "/turns",
            json={**turn, "turn_id": "t2", "base_revision": 2, "selected_node": "node_7"},
        )
        assert bad.status_code == 422


def test_group_model_context_withholds_names():
    import json

    from aura_goblin.inference import context
    from aura_goblin.workspace import Start, Workspace

    draft = Workspace.start(Start(mode="edit", paste=tracker()))
    draft.select("node_3")
    prompt = context(draft, "make it bigger")
    assert "AuraGoblin" not in prompt and "zzFuture" not in prompt
    context_data = json.loads(prompt)
    assert context_data["selected_node"] == "node_3" and context_data["group"]
    assert any(node.get("recipe") == "rank" for node in context_data["group"])
