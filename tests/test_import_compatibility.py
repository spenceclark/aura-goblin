"""Synthetic release numbers exercise the format policy without claiming game coverage."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.compatibility import PACK
from aura_goblin.conversion import convert
from aura_goblin.diagnostics import diagnose
from aura_goblin.document import inspect
from aura_goblin.editing import Proposal, Resize
from aura_goblin.history import History
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import AuraError, equal

NESTED = (Path(__file__).parents[1] / "examples" / "m0-nested.txt").read_text(encoding="ascii")


@pytest.mark.parametrize(
    "version", ["1.0.0", "1.3.9", "1.4.72", "1.4.75", "1.4.100", "1.5", "1.5.0", "1.12.3.4"]
)
@pytest.mark.parametrize(
    "source", [RECIPES["druid"](), group_preset("paladin"), NESTED], ids=["icon", "flat", "nested"]
)
def test_unverified_release_preserves_all_but_selected_dimensions(source, version):
    data = {**decode(source), "s": version}
    target = "root"
    if "c" in data:
        index = len(data["c"])
        target = f"node_{index + 1}"
        child = {**data["c"][index], "futureSetting": {1: True, "nested": {2: "keep"}}}
        data["c"] = {**data["c"], index: child}
        expected = {**data, "c": {**data["c"], index: {**child, "width": 63, "height": 57}}}
    else:
        expected = {**data, "d": {**data["d"], "width": 63, "height": 57}}
    paste = encode(data)
    report = diagnose(paste)
    assert report.editable and report.provenance == "foreverauras" and not report.conversion
    assert report.addon_version == version and "unverified" in report.summary
    op = Resize(op="resize", target=target, width=63, height=57)
    edited = History.start(paste).apply(Proposal(base_revision=0, operations=(op,)))
    assert equal(decode(edited.current.paste), expected)
    assert edited.navigate("undo", 1).current.paste == paste


@pytest.mark.parametrize("version", [*PACK.accepted, "1.5.0"])
def test_all_releases_still_check_each_schema(version):
    data = {**decode(group_preset("paladin")), "s": version}
    report = diagnose(encode(data))
    assert report.editable
    assert ("unverified" in report.summary) == (version not in PACK.accepted)
    old = {**data["c"][1], "internalVersion": PACK.schema_version - 1}
    paste = encode({**data, "c": {**data["c"], 1: old}})
    report = diagnose(paste)
    assert report.highest_schema == PACK.schema_version and not report.editable
    assert "Display 2 uses schema 93" in report.summary
    assert report.conversion.findings[1].options == ["omit"]
    with pytest.raises(AuraError, match="schema 93"):
        History.start(paste)


def test_missing_schema_or_exporter_cannot_be_inferred_from_other_members():
    data = {**decode(group_preset("paladin")), "s": "1.4.75"}
    child = {k: v for k, v in data["c"][2].items() if k != "internalVersion"}
    report = diagnose(encode({**data, "c": {**data["c"], 2: child}}))
    assert not report.editable and "Display 3 has no schema version" in report.summary
    del data["s"]
    missing = diagnose(encode(data))
    assert not missing.editable and missing.addon_version is None and missing.conversion.blocked


@pytest.mark.parametrize(
    "version", ["1", "1..5", "1.4.", "1.4.７５", "1.4.75 private", "1.5-rc1", "5.19.2", "10.5.0"]
)
def test_matching_schema_cannot_establish_fa_provenance(version):
    paste = encode({**decode(group_preset("paladin")), "s": version})
    report = diagnose(paste)
    assert not report.editable and report.provenance != "foreverauras"
    assert "private" not in report.model_dump_json()
    assert all(f.verdict != "keep" for f in report.conversion.findings)
    with pytest.raises(AuraError):
        History.start(paste)


def test_extra_envelope_fields_cannot_be_discarded_by_conversion():
    report = diagnose(encode({**decode(group_preset("paladin")), "s": "1.5.0", "extra": True}))
    assert not report.editable and report.conversion.blocked
    assert "envelope" in report.summary


def test_new_minor_release_does_not_bypass_code_review_and_survives_conversion():
    data = {**decode(group_preset("paladin")), "s": "1.5.0"}
    child = {**data["c"][2], "customText": "private"}
    paste = encode({**data, "c": {**data["c"], 2: child}})
    report = diagnose(paste)
    assert not report.editable and "private" not in report.model_dump_json()
    assert [f.verdict for f in report.conversion.findings] == ["keep", "keep", "unsupported"]
    copy = convert(
        inspect(paste), {"node_2": "keep", "node_3": "omit"}, report.conversion.review_id
    )
    assert diagnose(copy.paste).editable and inspect(copy.paste).addon_version == data["s"]
    icon = decode(RECIPES["druid"]())
    blocked = encode({**icon, "s": data["s"], "d": {**icon["d"], "customText": "private"}})
    review = diagnose(blocked)
    assert not review.editable and review.rebuild == "druid"


@pytest.mark.parametrize("version", ["1.4.75", "1.5.0"])
def test_five_display_import_reports_exporter_and_reference_separately(tmp_path, version):
    data = decode(group_preset("paladin"))
    children = dict(data["c"])
    for index in (3, 4):
        children[index] = {**decode(RECIPES["druid"]())["d"], "id": f"Copy {index}"}
    paste = encode({**data, "s": version, "c": children})
    with TestClient(create_app(tmp_path / "imports.db")) as client:
        report = client.post("/inspect", json={"paste": paste}).json()
        assert report["editable"] and report["displays"] == 5
        assert report["transmission"] == 1421 and report["highest_schema"] == 94
        assert report["addon_version"] == version and report["pack_id"] == PACK.id
        session = client.post("/sessions", json={"mode": "edit", "paste": paste})
        assert session.status_code == 201
        assert version in session.json()["compatibility_warning"]


def test_unknown_transmission_gets_metadata_only_without_a_session(tmp_path):
    data = {**decode(group_preset("paladin")), "s": "1.5.0", "v": 2001}
    paste = encode(data)
    with TestClient(create_app(tmp_path / "imports.db")) as client:
        report = client.post("/inspect", json={"paste": paste}).json()
        assert not report["editable"] and not report["conversion"] and not report["rebuild"]
        assert report["highest_schema"] is None and report["displays"] is None
        assert report["transmission"] == data["v"] and report["addon_version"] == data["s"]
        response = client.post("/sessions", json={"mode": "edit", "paste": paste})
        assert response.status_code == 422 and response.json()["inspection"] == report
