import pytest

from aura_goblin.codec import decode
from aura_goblin.document import inspect
from aura_goblin.editing import AddAura, Arrange, Proposal, Resize, TrackSpell
from aura_goblin.history import History
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Start, Turn, Workspace


def accept(state):
    state.decide(Decision(proposal_id=state.pending.id, base_revision=state.revision, accept=True))


def propose(state, *operations):
    state.propose(Proposal(base_revision=state.revision, operations=operations))
    assert state.pending
    return state.pending.changes


def test_a_new_draft_grows_into_a_group_one_aura_at_a_time():
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        TrackSpell(
            op="track_spell", spell="paladin/Seal of Righteousness", unit="player", caster="mine"
        ),
    )
    assert state.empty
    accept(state)
    first = decode(state.export_paste())["d"]
    changes = propose(
        state, AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown", show="ready")
    )
    assert changes[0] == "Started a new group with the icon as Display 2."
    assert changes[1].startswith("Added Display 3: This icon shows the cooldown of Judgement")
    accept(state)
    doc = state.document()
    assert [d.region for d in doc.displays] == ["group", "icon", "icon"]
    group, rows = doc.original["d"], doc.original["c"]
    assert (group["xOffset"], group["yOffset"]) == (0, -120)
    kept = {**first, "xOffset": 0, "yOffset": 0}
    assert equal(rows[1], kept)
    assert rows[2]["xOffset"] == 52 and type(rows[2]["xOffset"]) is int and rows[2]["yOffset"] == 0
    changes = propose(
        state,
        AddAura(op="add_aura", spell="paladin/Blessing of Might", unit="player", caster="any"),
    )
    assert changes == (
        "Added Display 4: This icon tracks Blessing of Might on yourself (any caster). "
        "It disappears on expiry. Countdown: Client default. Loads only for Paladin characters. "
        "Size 48 x 48 px at (104, 0) in the group.",
    )
    accept(state)
    rows = state.document().original["c"]
    assert rows[1]["conditions"] == rows[3]["conditions"] == {}
    assert rows[3]["xOffset"] == 104 and type(rows[3]["xOffset"]) is int and equal(rows[1], kept)
    # Members are editable like single icons, and undo removes the addition.
    state.select("node_4")
    propose(state, Resize(op="resize", target="node_4", width=40, height=40))
    accept(state)
    assert len(state.document().displays) == 4


def test_adding_to_flat_and_nested_imports_keeps_every_existing_display():
    for paste in (group_preset("paladin"),):
        doc = inspect(paste)
        state = Workspace.start(Start(mode="edit", paste=paste))
        propose(
            state, AddAura(op="add_aura", spell="warlock/Corruption", unit="target", caster="mine")
        )
        result = inspect(state.apply(state.proposal))
        assert result.displays[:3] == doc.displays and result.displays[3].region == "icon"
        for i in (1, 2):
            assert equal(result.original["c"][i], doc.original["c"][i])
        assert equal(result.original["d"], doc.original["d"])
    standalone = Workspace.start(Start(mode="edit", paste=decode_paste_icon()))
    with pytest.raises(AuraError, check=lambda error: "Import a group" in str(error)):
        standalone.propose(
            Proposal(
                base_revision=0, operations=(AddAura(op="add_aura", spell="warlock/Corruption"),)
            )
        )


def decode_paste_icon():
    return RECIPES["druid"]()


def test_arrange_moves_only_member_positions():
    paste = group_preset("paladin")
    doc = inspect(paste)
    history = History.start(paste)
    for layout, positions in (("row", [(0, 0), (54, 0)]), ("column", [(0, 0), (0, -54)])):
        result = history.apply(
            Proposal(base_revision=0, operations=(Arrange(op="arrange", layout=layout, spacing=6),))
        ).current
        rows = result.original["c"]
        assert [(rows[i]["xOffset"], rows[i]["yOffset"]) for i in (1, 2)] == positions
        for i in (1, 2):
            rest = {k: v for k, v in rows[i].items() if k not in ("xOffset", "yOffset")}
            assert equal(
                rest,
                {k: v for k, v in doc.original["c"][i].items() if k not in ("xOffset", "yOffset")},
            )
    with pytest.raises(AuraError, check=lambda error: "separate turn" in str(error)):
        history.apply(
            Proposal(
                base_revision=0,
                operations=(
                    Arrange(op="arrange", layout="row"),
                    Resize(op="resize", target="node_2", width=30, height=30),
                ),
            )
        )


def test_local_command_arranges_a_group():
    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.turn(Turn(text="arrange in a row with 10 px spacing", turn_id="t", base_revision=0))
    assert state.pending and any("Position" in c for c in state.pending.changes)


def test_nested_import_gains_a_root_member_and_undo_takes_it_back():
    from pathlib import Path

    from aura_goblin.history import compare

    paste = (Path(__file__).parents[1] / "examples" / "m0-nested.txt").read_text(encoding="ascii")
    start = History.start(paste)
    grown = start.apply(
        Proposal(
            base_revision=0,
            operations=(AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"),),
        )
    )
    before, after = start.current, grown.current
    assert after.transmission == 2000 and after.displays[:4] == before.displays
    new = after.original["c"][4]
    assert new["parent"] == before.displays[0].name
    listed = after.original["d"]["controlledChildren"]
    assert list(listed.values()) == [
        *before.original["d"]["controlledChildren"].values(),
        new["id"],
    ]
    assert compare(before, after)[0].startswith("Added Display 5: This icon shows the cooldown")
    undone = grown.navigate("undo", 1)
    assert undone.current.paste == start.current.paste
    assert compare(after, undone.current, undo=True) == ("Took back the added display.",)


def test_since_start_lists_member_edits_with_additions():
    from aura_goblin.history import compare

    paste = group_preset("paladin")
    start = History.start(paste)
    resized = start.apply(
        Proposal(
            base_revision=0, operations=(Resize(op="resize", target="node_2", width=40, height=40),)
        )
    )
    grown = resized.apply(
        Proposal(
            base_revision=1,
            operations=(AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"),),
        )
    )
    lines = compare(start.current, grown.current)
    assert lines[0] == "Display 2: Size changed from (48, 48) to (40, 40)."
    assert lines[1].startswith("Added Display 4:")


def test_one_proposal_builds_a_whole_bar_from_blank():
    state = Workspace.start(Start(mode="create"))
    changes = propose(
        state,
        TrackSpell(
            op="track_spell", spell="paladin/Seal of Righteousness", unit="player", caster="mine"
        ),
        AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown", show="always"),
        AddAura(op="add_aura", spell="paladin/Blessing of Might"),
        Arrange(op="arrange", layout="row", spacing=2),
    )
    assert state.empty and changes[0].startswith("HUD with 3 icons")
    assert "Seal of Righteousness" in changes[1]
    accept(state)
    rows = state.document().original["c"]
    assert [rows[i]["xOffset"] for i in (1, 2, 3)] == [0, 50, 100]
    with pytest.raises(AuraError, check=lambda error: "Arrange once" in str(error)):
        state.apply(
            Proposal(
                base_revision=1,
                operations=(
                    Arrange(op="arrange", layout="row"),
                    AddAura(op="add_aura", spell="paladin/Judgement"),
                ),
            )
        )


def test_picker_command_adds_to_the_current_aura():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    state.turn(
        Turn(text="add rogue/Slice and Dice as buff from mine", turn_id="a", base_revision=0)
    )
    assert state.pending.changes[1].startswith("Added Display 3: This icon tracks Slice and Dice")
    accept(state)
    state.turn(Turn(text="add id/1234321 as cooldown ready", turn_id="b", base_revision=1))
    assert "cooldown of Spell 1234321" in state.pending.changes[-1]


@pytest.mark.parametrize("order", ["add-copy", "copy-add", "draft"])
def test_copies_and_additions_mix_without_breaking_the_session(order):
    from aura_goblin.editing import MakeCopy

    if order == "draft":
        state = Workspace.start(Start(mode="create", recipe="seal"))
    else:
        state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    steps = [
        AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"),
        MakeCopy(op="make_copy"),
    ]
    if order == "copy-add":
        steps.reverse()
    for op in steps:
        propose(state, op)
        accept(state)
    changes = state.view("s").changes
    assert changes[0].startswith("Separate copy") and changes[1].startswith("1 added display")


def test_large_huds_fit_the_chat_context_and_stop_at_the_limit():
    import json

    from aura_goblin import inference
    from aura_goblin.hud import MAX_MEMBERS

    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.select("root")
    while len(state.document().displays) < MAX_MEMBERS:
        propose(state, AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"))
        accept(state)
    with pytest.raises(AuraError, check=lambda error: "at most" in str(error)):
        state.propose(
            Proposal(
                base_revision=state.revision,
                operations=(AddAura(op="add_aura", spell="paladin/Blessing of Might"),),
            )
        )
    text = (
        "add my Blessing of Might, Blessing of Wisdom and Seal of Righteousness, then arrange them in a grid of four columns with six pixels between them please "
        * 2
    )
    prompt = json.loads(inference.context(state, text[:300]))
    assert len(prompt["group"]) == MAX_MEMBERS and len(prompt["spells"]) >= 3


def test_structural_changes_refuse_subgroup_targets_and_mixed_anchors():
    from pathlib import Path

    paste = (Path(__file__).parents[1] / "examples" / "m0-nested.txt").read_text(encoding="ascii")
    history = History.start(paste)
    for target in ("node_3", "node_4"):
        with pytest.raises(AuraError, check=lambda error: "top-level group" in str(error)):
            history.apply(
                Proposal(
                    base_revision=0,
                    operations=(AddAura(op="add_aura", target=target, spell="paladin/Judgement"),),
                )
            )
    tracker = decode(group_preset("paladin"))
    children = dict(tracker["c"])
    children[2] = {**children[2], "selfPoint": "LEFT"}
    from aura_goblin.codec import encode

    mixed = History.start(encode({**tracker, "c": children}))
    with pytest.raises(AuraError, check=lambda error: "anchor points" in str(error)):
        mixed.apply(Proposal(base_revision=0, operations=(Arrange(op="arrange", layout="row"),)))


def test_a_new_hud_never_repeats_a_display_name():
    state = Workspace.start(Start(mode="create", recipe="spell", spell="paladin/Blessing of Might"))
    propose(state, AddAura(op="add_aura", spell="paladin/Blessing of Might", unit="target"))
    names = [d.name for d in inspect(state.apply(state.proposal)).displays]
    assert len(set(names)) == len(names)


def test_judgement_debuffs_use_the_tested_judgement_tracker():
    from aura_goblin.editing import trigger_kind

    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        TrackSpell(
            op="track_spell", spell="paladin/Blessing of Might", unit="player", caster="any"
        ),
    )
    accept(state)
    propose(state, AddAura(op="add_aura", spell="paladin/Judgement", unit="target", caster="any"))
    rows = inspect(state.apply(state.proposal)).original["c"]
    added = rows[2]
    assert (
        trigger_kind(added) == "effect" and "nativeFilters" not in added["triggers"][1]["trigger"]
    )
    assert "20271" not in str(dict(added["triggers"][1]["trigger"]))
    with pytest.raises(AuraError, match="linked aura"):
        propose(state, AddAura(op="add_aura", spell="paladin/Judgement", unit="player"))
    draft = Workspace.start(Start(mode="create"))
    propose(
        draft, TrackSpell(op="track_spell", spell="paladin/Judgement", unit="target", caster="mine")
    )
    icon = decode(draft.apply(draft.proposal))["d"]
    assert trigger_kind(icon) == "effect" and icon["width"] == 48


def test_moving_an_icon_to_the_start_keeps_the_row_shape():
    from aura_goblin.editing import Reorder

    state = Workspace.start(Start(mode="create", recipe="seal"))
    propose(
        state,
        AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"),
        AddAura(op="add_aura", spell="paladin/Holy Strike", kind="cooldown"),
    )
    accept(state)
    before = state.document()
    names = [d.name for d in before.displays[1:]]
    places = [(r["xOffset"], r["yOffset"]) for r in before.original["c"].values()]
    changes = propose(state, Reorder(op="reorder", target="node_4", position=1))
    assert changes[0].startswith("Display order: " + names[2])
    accept(state)
    after = state.document()
    assert [d.name for d in after.displays[1:]] == [names[2], names[0], names[1]]
    assert [(r["xOffset"], r["yOffset"]) for r in after.original["c"].values()] == places
    assert state.view("s").changes[1].startswith("Display order:")
    from aura_goblin.workspace import Navigate

    state.navigate(Navigate(direction="undo", base_revision=state.revision))
    assert [d.name for d in state.document().displays[1:]] == names


def test_moving_works_in_flat_imports_and_locally_and_refuses_subgroups():

    history = History.start(group_preset("paladin"))
    from aura_goblin.editing import Reorder

    moved = history.apply(
        Proposal(base_revision=0, operations=(Reorder(op="reorder", target="node_3", position=1),))
    )
    rows = moved.current.original["c"]
    assert [rows[1]["id"], rows[2]["id"]] == [
        history.current.original["c"][2]["id"],
        history.current.original["c"][1]["id"],
    ]
    with pytest.raises(AuraError, check=lambda error: "already in that place" in str(error)):
        history.apply(
            Proposal(
                base_revision=0, operations=(Reorder(op="reorder", target="node_2", position=1),)
            )
        )

    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.turn(
        Turn(text="move it to the start", turn_id="1", base_revision=0, selected_node="node_3")
    )
    assert state.pending and state.pending.changes[0].startswith("Display order:")
