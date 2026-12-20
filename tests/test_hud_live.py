"""Compare full and incremental HUDs against the same decoded reference document."""

from time import monotonic

import pytest
from fastapi.testclient import TestClient

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.design import Create, compile_design
from aura_goblin.history import create_document
from aura_goblin.serialization import equal

LAST = {
    "judgement": "my own Judgement debuff on my target",
    "all": "a single icon tracking any of my own Judgement debuffs on my target (all variants)",
    "freedom": "my own Blessing of Freedom on me",
    "short": "my own Blessing of Freedom on me",
}


def requests(case, incremental):
    if not incremental:
        return [
            "Build me a Paladin HUD in a single horizontal row, 48px square icons with 8px gaps. "
            "Place the first icon 120px directly below screen centre. Left to right, I want "
            "Holy Strike only when ready, Blessing of Might on me from any caster only while "
            "active with a glow under 7 seconds, Divine Shield only while on cooldown, then "
            f"{LAST[case]} only while active with a glow under 3 seconds and an 18px countdown."
        ]
    return [
        "Start my Paladin HUD with a 48px square Holy Strike icon 120px directly below screen "
        "centre. Only show it when the ability is ready.",
        "Add a 48px square Blessing of Might icon on the right with an 8px gap. Track the buff "
        "on me from any caster, show only while active and glow under 7 seconds.",
        "Divine Shield next, only while on cooldown. Same size and gap."
        if case == "short"
        else "Append a 48px square Divine Shield icon to the right, only while on cooldown. "
        "Keep the row with 8px gaps.",
        f"Last, add {LAST[case]} at the right end, only while active. Glow under 3 seconds "
        "with an 18px countdown. "
        + (
            "Match the others for size and spacing."
            if case == "short"
            else "Same 48px square size and 8px gaps in the row."
        ),
    ]


def reference(case):
    target = case in ("judgement", "all")
    icons = [
        dict(type="cooldown", spell="paladin/Holy Strike", show="ready"),
        dict(
            type="aura",
            spell="paladin/Blessing of Might",
            unit="player",
            caster="any",
            visibility="active",
            glow_below=7,
        ),
        dict(type="cooldown", spell="paladin/Divine Shield", show="cooldown"),
        dict(
            type="aura",
            spell="paladin/Judgement" if target else "paladin/Blessing of Freedom",
            unit="target" if target else "player",
            caster="mine",
            visibility="active",
            glow_below=3,
            countdown=dict(size=18),
        ),
    ]
    design = Create.model_validate(
        dict(
            type="create",
            icons=[icon | dict(size=dict(width=48, height=48)) for icon in icons],
            position=dict(x=0, y=-120),
            layout=dict(direction="row", spacing=8),
        )
    )
    return create_document(
        compile_design(design, 0, {icon.spell for icon in design.icons})
    ).original


def without_identities(hud):
    def settings(row):
        assert row["id"].strip() and "AuraGoblin" not in row["id"]
        return {k: v for k, v in row.items() if k not in {"uid", "id"}}

    assert hud["d"]["id"] != "HUD"
    assert len({row["id"] for row in [hud["d"], *hud["c"].values()]}) == 5
    return {**hud, "d": settings(hud["d"]), "c": {i: settings(row) for i, row in hud["c"].items()}}


@pytest.mark.parametrize("case", LAST)
@pytest.mark.parametrize("incremental", [False, True], ids=["full", "incremental"])
def test_live_hud(tmp_path, monkeypatch, pytestconfig, case, incremental):
    if not pytestconfig.getoption("--hud-live"):
        pytest.skip("Opt in with --hud-live")
    provider = ai.configured()
    assert provider is not None, "Live HUD tests require the pinned model and server key."
    turns = requests(case, incremental)
    calls = []

    class Meter:
        async def respond(self, prompt):
            assert len(calls) < len(turns)
            started = monotonic()
            try:
                result = await provider.respond(prompt)
            except Exception as error:
                print(case, len(calls) + 1, type(error).__name__)
                raise
            calls.append(result)
            print(
                case,
                len(calls),
                result.reply.kind,
                result.tokens,
                result.cost,
                round(monotonic() - started, 2),
            )
            return result

    monkeypatch.setattr(ai, "configured", Meter)
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", "50000")
    monkeypatch.setenv("AURAGOBLIN_DAILY_USD", "0.05")
    with TestClient(create_app(tmp_path / "hud.db")) as client:
        blank = client.post("/sessions", json={"mode": "create"}).json()
        assert blank["empty"]
        url = "/sessions/" + blank["id"]
        for rev, text in enumerate(turns):
            response = client.post(
                url + "/turns",
                json=dict(
                    text=text,
                    base_revision=rev,
                    turn_id=str(rev),
                    assisted=True,
                ),
            )
            assert response.status_code == 200, response.json().get("detail")
            view = response.json()
            assert view["pending"], view["messages"][-1]["text"]
            design = calls[-1].reply.design
            assert all(icon.display_name for icon in design.icons)
            if not incremental or rev == 1:
                assert design.group_name
            print("Reviewed names", view["pending"]["names"])
            decision = client.post(
                url + "/decisions",
                json=dict(
                    proposal_id=view["pending"]["id"],
                    base_revision=rev,
                    accept=True,
                ),
            )
            assert decision.status_code == 200 and decision.json()["revision"] == rev + 1
            export = client.post(url + "/export", json={"base_revision": rev + 1})
            hud = decode(export.json()["paste"])
            if not incremental or rev == 1:
                assert hud["d"]["id"] == design.group_name
            rows = list(hud["c"].values()) if "c" in hud else [hud["d"]]
            assert [r["id"] for r in rows[-len(design.icons) :]] == [
                icon.display_name for icon in design.icons
            ]
            assert len(hud.get("c", {1: hud["d"]})) == (rev + 1 if incremental else 4)
    assert len(calls) == len(turns)
    assert (hud["d"]["xOffset"], hud["d"]["yOffset"]) == (0, -120)
    assert [(r["xOffset"], r["yOffset"]) for r in hud["c"].values()] == [
        (0, 0),
        (56, 0),
        (112, 0),
        (168, 0),
    ]
    assert equal(without_identities(hud), without_identities(reference(case)))
