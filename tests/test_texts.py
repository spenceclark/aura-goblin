"""Hiding and showing an icon's spell name and other text labels."""

import pytest

from aura_goblin.codec import decode
from aura_goblin.editing import Proposal, Texts, text_shown
from aura_goblin.history import History, compare
from aura_goblin.paladin import seal_icon, seal_tracker
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Start, Turn, Workspace


def regions(paste):
    return {
        r["text_text"]: r["text_visible"]
        for r in decode(paste)["d"]["subRegions"].values()
        if r["type"] == "subtext"
    }


def test_the_label_hides_without_touching_the_name_or_countdown():
    history = History.start(seal_icon())
    changed = history.apply(
        Proposal(base_revision=0, operations=(Texts(op="set_texts", label=False),))
    )
    assert regions(changed.current.paste) == {"%p": True, "YOU": False, "%n": True}
    assert compare(history.current, changed.current) == ("Hid the text label.",)
    both = changed.apply(
        Proposal(base_revision=1, operations=(Texts(op="set_texts", name=False, label=True),))
    )
    assert regions(both.current.paste) == {"%p": True, "YOU": True, "%n": False}
    assert text_shown(decode(both.current.paste)["d"], "name") is False


def test_members_of_a_group_and_local_commands():
    state = Workspace.start(Start(mode="edit", paste=seal_tracker()))
    state.turn(
        Turn(
            text="remove text label from Seal 2",
            turn_id="1",
            base_revision=0,
            selected_node="node_2",
            assisted=False,
        )
    )
    assert state.pending and any("Hid the text label." in c for c in state.pending.changes)


def test_icons_without_that_text_say_so():
    from aura_goblin.candidate import rejuvenation

    with pytest.raises(AuraError, check=lambda error: "no text label" in str(error)):
        History.start(rejuvenation()).apply(
            Proposal(base_revision=0, operations=(Texts(op="set_texts", label=False),))
        )
