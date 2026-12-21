import sys
from collections.abc import Mapping
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.conversion import assess, convert
from aura_goblin.custom_code import findings
from aura_goblin.document import inspect
from aura_goblin.recipes import group_preset
from aura_goblin.serialization import AuraError

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
from conversion_cases import BUFF, mixed_foreverauras_group, weakauras_group  # noqa: E402


def approve(conversion, **overrides):
    choices = {
        f.node: "omit" if f.options == ["omit"] else f.options[0] for f in conversion.findings[1:]
    }
    for finding in conversion.findings[1:]:
        if choices[finding.node] == "omit":
            choices.update(dict.fromkeys(finding.forces, "omit"))
    choices.update(overrides)
    return choices


def test_a06_reports_every_display_with_its_dependencies():
    conversion = assess(inspect(weakauras_group()))
    assert conversion.provenance == "weakauras" and conversion.blocked is None
    verdicts = [f.verdict for f in conversion.findings]
    assert verdicts == ["rebuild", "unsupported", "choose", "choose", "choose"]
    text, active, missing, badge = conversion.findings[1:]
    assert text.options == ["omit"] and badge.node in text.forces
    assert badge.depends_on == [text.node]
    assert any("alive" in r for r in active.reasons)
    assert any("while missing" in r for r in missing.reasons)
    assert conversion.counts == {"rebuild": 1, "unsupported": 1, "choose": 3}
    # Labels only: no imported name reaches the report.
    assert "Fury" not in conversion.model_dump_json()


def test_a06_approved_partial_copy_has_no_unresolved_dependency():
    doc = inspect(weakauras_group())
    conversion = assess(doc)
    keep_badge = approve(conversion, node_5="rebuild")
    with pytest.raises(
        AuraError, check=lambda error: "Display 5 is anchored to or glows Display 2" in str(error)
    ):
        convert(doc, keep_badge, conversion.review_id)
    result = convert(doc, approve(conversion), conversion.review_id)
    assert result.omitted == ["Display 2", "Display 5"]
    assert result.rebuilt == ["Display 3", "Display 4"]
    out = inspect(result.paste)
    assert [d.region for d in out.displays] == ["group", "icon", "icon"]
    assert not next(findings(out), None)
    original = {d.uid for d in doc.displays} | {d.name for d in doc.displays}
    assert not original & ({d.uid for d in out.displays} | {d.name for d in out.displays})
    data = decode(result.paste)
    icons = [data["c"][1], data["c"][2]]
    assert [i["triggers"][1]["trigger"]["auraspellids"][1] for i in icons] == [str(BUFF)] * 2
    assert [i["triggers"][1]["trigger"]["secretShowOn"] for i in icons] == [
        "showOnActive",
        "showOnMissing",
    ]
    assert [i["xOffset"] for i in icons] == [-30, 30]


def test_conversion_rejects_stale_or_invalid_choices():
    doc = inspect(weakauras_group())
    conversion = assess(doc)
    choices = approve(conversion)
    with pytest.raises(AuraError, check=lambda error: "exact import" in str(error)):
        convert(doc, choices, "0" * 64)
    with pytest.raises(AuraError, check=lambda error: "cannot be set to rebuild" in str(error)):
        convert(doc, {**choices, "node_2": "rebuild"}, conversion.review_id)
    with pytest.raises(AuraError, check=lambda error: "every display" in str(error)):
        convert(doc, {"node_2": "omit"}, conversion.review_id)
    everything = dict.fromkeys(choices, "omit")
    with pytest.raises(AuraError, check=lambda error: "nothing to copy" in str(error)):
        convert(doc, everything, conversion.review_id)


def test_foreverauras_group_keeps_code_free_displays_and_copies():
    data = decode(group_preset("paladin"))
    judgement = {**data["c"][2], "customText": "function() return '' end"}
    doc = inspect(encode({**data, "c": {1: data["c"][1], 2: judgement}}))
    conversion = assess(doc)
    assert [f.verdict for f in conversion.findings] == ["keep", "keep", "unsupported"]
    result = convert(doc, approve(conversion), conversion.review_id)
    out = inspect(result.paste)
    assert len(out.displays) == 2 and all(d.name.endswith(" (copy)") for d in out.displays)
    assert result.omitted == ["Display 3"]


def test_unrecognised_or_unbuildable_groups_are_blocked():
    data = decode(weakauras_group())
    dynamic = {**data, "d": {**data["d"], "regionType": "dynamicgroup"}}
    assert "Dynamic group" in assess(inspect(encode(dynamic))).blocked
    unknown = assess(inspect(encode({**data, "s": "6.0.0"})))
    assert unknown.provenance == "unknown" and unknown.blocked


def test_convert_endpoint_creates_a_new_copy_session(tmp_path):
    with TestClient(create_app(tmp_path / "convert.db")) as client:
        report = client.post("/inspect", json={"paste": weakauras_group()}).json()
        conversion = report["conversion"]
        assert len(conversion["findings"]) == 5 and not report["editable"]
        choices = {
            f["node"]: "omit" if f["node"] in ("node_2", "node_5") else f["options"][0]
            for f in conversion["findings"][1:]
        }
        body = {"paste": weakauras_group(), "review_id": conversion["review_id"]}
        bad = client.post("/convert", json={**body, "choices": {**choices, "node_5": "rebuild"}})
        assert bad.status_code in (400, 409, 422) and "Display 5" in bad.text
        view = client.post("/convert", json={**body, "choices": choices}).json()
        assert view["converted"] and view["separate"]
        assert view["omitted"] == ["Display 2", "Display 5"] and len(view["nodes"]) == 3
        exported = client.post(f"/sessions/{view['id']}/export", json={"base_revision": 0})
        assert exported.json()["mode"] == "new"


def test_omitting_the_only_subgroup_keeps_parent_links_valid():
    nested = (Path(__file__).parents[1] / "examples" / "m0-nested.txt").read_text(encoding="ascii")
    doc = inspect(nested)
    conversion = assess(doc)
    sub = next(f for f in conversion.findings[1:] if f.container)
    choices = approve(conversion, **{sub.node: "omit"})
    choices.update(dict.fromkeys(sub.forces, "omit"))
    out = inspect(convert(doc, choices, conversion.review_id).paste)
    assert out.transmission == 1421 and doc.transmission == 2000
    assert len(out.displays) == len(doc.displays) - 1 - len(sub.forces)


def _thaw(value):
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    return value


def _variant(**trigger_or_row):
    data = _thaw(decode(weakauras_group()))
    icon = data["c"][4]
    icon.pop("anchorFrameFrame")
    icon["anchorFrameType"] = "SCREEN"
    trigger = icon["triggers"][1]["trigger"]
    for key, value in trigger_or_row.items():
        if key.startswith("row_"):
            icon[key[4:]] = value
        else:
            trigger[key] = value
    return assess(inspect(encode(data))).findings[4]


def test_a_clean_buff_icon_rebuilds_without_losses():
    clean = _variant()
    assert clean.verdict == "rebuild" and any("any caster" in r for r in clean.reasons)
    assert _variant(ownOnly=True).verdict == "rebuild"


@pytest.mark.parametrize(
    ("change", "verdict", "reason"),
    [
        ({"useStacks": True}, "unknown", "useStacks"),
        ({"ownOnly": False}, "unknown", "cast by others"),
        ({"useName": True}, "unknown", "by name"),
        ({"row_load": {"use_talent": False, "talent": {"multi": {48: True}}}}, "choose", "talent"),
        ({"row_load": {"use_class": False, "class": {"multi": {"PALADIN": True}}}}, "rebuild", ""),
        ({"row_selfPoint": "TOPLEFT"}, "choose", "position may differ"),
        ({"row_actions": {"start": {"do_sound": True}}}, "choose", "sounds"),
    ],
)
def test_unmapped_options_are_reported_not_dropped(change, verdict, reason):
    finding = _variant(**change)
    assert finding.verdict == verdict
    assert any(reason in r for r in finding.reasons)


def test_a06_one_group_keeps_rebuilds_and_omits():
    doc = inspect(mixed_foreverauras_group())
    conversion = assess(doc)
    assert [f.verdict for f in conversion.findings] == ["keep", "keep", "unsupported", "rebuild"]
    assert conversion.findings[3].options == ["rebuild", "keep", "omit"]
    result = convert(doc, approve(conversion), conversion.review_id)
    assert result.omitted == ["Display 3"] and result.rebuilt == ["Display 4"]
    data = decode(result.paste)
    rebuilt = data["c"][2]
    assert rebuilt["triggers"][1]["trigger"]["type"] == "secretAura"
    assert rebuilt["xOffset"] == 60 and rebuilt["id"].endswith(" (copy)")
    assert data["c"][1]["triggers"] == decode(group_preset("paladin"))["c"][1]["triggers"]
    kept_as_is = convert(doc, approve(conversion, node_4="keep"), conversion.review_id)
    assert decode(kept_as_is.paste)["c"][2]["triggers"][1]["trigger"]["type"] == "aura2"
