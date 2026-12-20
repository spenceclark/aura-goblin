"""Run the generated LangSmith regression snapshot without network access by default."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aura_goblin import inference

ROOT = Path(__file__).parents[1]
CASES = sorted((ROOT / "tests" / "reviewed").glob("*.json"))


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import replay_cases

    return replay_cases


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_reviewed_regression(runner, path, pytestconfig):
    case = runner.ReviewedCase.model_validate_json(path.read_bytes())
    assert case.stage == "regression"
    assert runner.replay(path, live=pytestconfig.getoption("--m1-live"))


def test_snapshot_integrity(runner):
    import langsmith_cases

    langsmith_cases.check_snapshot()


def test_answer_examples_require_distinct_real_catalogue_items(runner):
    case = runner.ExpectedCase(
        source="synthetic:discovery",
        request="What options are there?",
        expected="ask",
        criteria="Present a choice of two real items.",
        answer_item_examples={"potion": 2},
    )
    runner.check_output(
        case, dict(decision="ask", answer="Major Healing Potion or Greater Mana Potion?")
    )
    runner.check_output(
        case,
        dict(
            decision="ask",
            answer="Which one?",
            answer_labels=["Major Healing Potion", "Greater Mana Potion"],
        ),
    )
    for answer in (
        "No matching items exist.",
        "Major Healing Potion or Major Healing Potion?",
        "Healthstone or Major Healing Potion?",
        "Major Healing Potion or Imaginary Violet Potion?",
    ):
        with pytest.raises(runner.ReplayFailure, match="distinct"):
            runner.check_output(case, dict(decision="ask", answer=answer))


@pytest.fixture
def capability(tmp_path, runner, monkeypatch):
    data = json.loads((runner.CASES / "zoom-edge.json").read_bytes())
    data["stage"] = "capability"
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(runner, "CASES", tmp_path)
    return path


def test_replay_detects_a_spell_masquerading_as_an_item(runner, monkeypatch, capsys):
    path = runner.CASES / "item-versus-spell.json"
    wrong = json.loads(path.read_bytes())
    wrong["offline"]["design"]["icons"][1]["source"] = {"type": "spell", "spell": "id/87654"}
    agent = runner.ReviewedCase.model_validate(wrong)
    monkeypatch.setattr(inference, "configured", lambda: agent)
    assert not runner.replay(path, live=True)
    assert "unexpected exported source" in capsys.readouterr().out


POTION = {"type": "item", "item_id": 13446}
STOCK = {"type": "item_count", "item_id": 13446, "minimum": 2}
EQUIPPED = {"type": "item_equipped", "item_id": 20130, "slot": 13}
SLOT = {"type": "equipment_slot", "slot": 13}


def test_local_draft_cannot_start_paid_replay(runner, capability, monkeypatch):
    data = json.loads(capability.read_bytes())
    data["stage"] = "draft"
    capability.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(inference, "configured", lambda: pytest.fail("unreviewed live call"))
    with pytest.raises(ValueError, match="Review this draft"):
        runner.replay(capability, live=True)


def test_standalone_checks_activation_independent_of_filter_order(runner, capability, capsys):
    case = json.loads(capability.read_bytes())
    case.update(
        source="synthetic:stock",
        request="Show Major Healing Potion when I have two and Diamond Flask is equipped in slot 13.",
        criteria="Require both stock and the equipped item.",
        item_source=POTION,
        activation={"filters": [STOCK, EQUIPPED]},
        summary={"show": "always"},
        properties={},
    )
    case["offline"]["design"]["icons"] = [
        dict(
            type="cooldown", source=POTION, show="always", activation={"filters": [EQUIPPED, STOCK]}
        )
    ]
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert runner.replay(capability)
    case["activation"] = {"filters": [STOCK | {"minimum": 3}, EQUIPPED]}
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported activation" in capsys.readouterr().out
    del case["activation"]
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported activation" in capsys.readouterr().out


def test_hud_checks_activation_on_the_right_member(runner, capability, capsys):
    case = json.loads(capability.read_bytes())
    for key in ("summary", "properties"):
        del case[key]
    case.update(
        source="synthetic:filtered-hud",
        request="Show Major Healing Potion and slot 13 only when it holds Diamond Flask.",
        criteria="Restrict only the second icon.",
        members=[dict(source=POTION), dict(source=SLOT, activation={"filters": [EQUIPPED]})],
    )
    case["offline"]["design"]["icons"] = [
        dict(type="cooldown", show="always", **member) for member in case["members"]
    ]
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert runner.replay(capability)
    case["members"][1]["activation"] = {"filters": [EQUIPPED | {"slot": 14}]}
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported activation" in capsys.readouterr().out
    with pytest.raises(ValidationError):
        runner.ReviewedCase.model_validate(case | {"item_source": POTION})


@pytest.mark.parametrize("hud", [False, True])
def test_visible_count_is_separate_from_stock_filter(runner, capability, capsys, hud):
    case = json.loads(capability.read_bytes())
    del case["properties"], case["summary"]
    case.update(
        source="synthetic:quantity",
        request="Track Major Healing Potion and show its bag count when I have two or more.",
        criteria="Check the visible item count independently of any minimum quantity.",
    )
    expected = {"summary": {"inventory_count": 13446}, "activation": {"filters": [STOCK]}}
    icons = [
        dict(
            type="cooldown",
            source=POTION,
            show="always",
            inventory_count=13446,
            activation={"filters": [STOCK]},
        )
    ]
    if hud:
        case["request"] += " Put the upper trinket timer first."
        icons.insert(0, dict(type="cooldown", source=SLOT, show="always"))
        case["members"] = [dict(source=SLOT), dict(source=POTION, **expected)]
    else:
        case.update(item_source=POTION, **expected)
    case["offline"]["design"]["icons"] = icons
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert runner.replay(capability)
    expected["summary"]["inventory_count"] = 13444
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported inventory_count" in capsys.readouterr().out
    expected["summary"]["inventory_count"] = True
    with pytest.raises(ValidationError):
        runner.ReviewedCase.model_validate(case)
    expected["summary"]["inventory_count"] = 13446
    del icons[-1]["inventory_count"]
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported inventory_count" in capsys.readouterr().out


@pytest.mark.parametrize("hud", [False, True])
def test_load_requires_exact_flags_including_false(runner, capability, capsys, hud):
    case = json.loads(capability.read_bytes())
    case["request"] += " Load this only in combat and while dead."
    icons = case["offline"]["design"]["icons"]
    icons[0]["load"] = {"combat": True, "alive": False}
    expected = {"spell": "Judgement", "load": {"alive": False, "combat": True}}
    del case["properties"], case["summary"]
    if hud:
        case["request"] += " Add a separate upper trinket timer without those restrictions."
        icons.append(dict(type="cooldown", source=SLOT, show="always"))
        case["members"] = [dict(summary=expected), dict(source=SLOT)]
    else:
        case["summary"] = expected
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert runner.replay(capability)
    del expected["load"]["alive"]
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported load" in capsys.readouterr().out
    del expected["load"]
    capability.write_text(json.dumps(case), encoding="utf-8")
    assert not runner.replay(capability)
    assert "unexpected exported load" in capsys.readouterr().out


@pytest.mark.parametrize("load", [None, "clear", {"alive": "clear"}, {"alive": 1}, {"bad": True}])
def test_load_checks_reject_unknown_flags_and_edit_commands(runner, load):
    with pytest.raises(ValidationError):
        runner.IconChecks(summary={"spell": "Judgement", "load": load})
