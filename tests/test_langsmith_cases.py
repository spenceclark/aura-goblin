"""Exercise the real LangSmith evaluator with uploads disabled and synthetic local data."""

import json
import os
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langsmith import Client
from langsmith.schemas import Example

from aura_goblin import inference, traces


@pytest.fixture
def suite(monkeypatch, tmp_path):
    tools = Path(__file__).parents[1] / "tools"
    monkeypatch.syspath_prepend(str(tools))
    import langsmith_cases

    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AURAGOBLIN_LANGSMITH_PROJECT", "must-not-run")
    monkeypatch.setenv(traces.ENDPOINT, "https://collector.invalid")
    monkeypatch.setattr(inference, "configured", lambda: pytest.fail("unapproved model request"))
    for index, stage in enumerate(("regression", "capability", "capability")):
        data = json.loads((langsmith_cases.CASES / "zoom-edge.json").read_bytes())
        data["stage"] = stage
        data["request"] += f" Example {index}."
        if index == 2:
            data["source"] = "trace:private"
        (tmp_path / f"sample-{index}.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(langsmith_cases, "CASES", tmp_path)
    return langsmith_cases


class Dataset:
    def __init__(self):
        self.id = uuid4()
        self.rows = []
        self.updates = []

    def add(self, suite, path):
        data = json.loads(path.read_bytes())
        values = suite.fields(path.stem, data)
        values["metadata"]["dataset_split"] = [values.pop("split")]
        row = Example(dataset_id=self.id, id=uuid4(), **values)
        self.rows.append(row)
        return row

    def list_examples(self, *, dataset_name, splits=None, include_attachments, example_ids=None):
        assert dataset_name == "AuraGoblin reviewed" and include_attachments
        return [
            row
            for row in self.rows
            if (splits is None or row.metadata["dataset_split"] == splits)
            and (not example_ids or row.id in example_ids)
        ]

    def update_example(self, key, *, dataset_id, metadata, split):
        assert dataset_id == self.id
        row = next(r for r in self.rows if r.id == key)
        row.metadata.update(metadata | {"dataset_split": [split]})
        self.updates.append(key)


def ui_approval(suite, client, previous_splits):
    data = json.loads((suite.CASES / "sample-1.json").read_bytes())
    data.update(stage="draft", criteria="Check the edge and zoom after a reviewer edit.")
    values = suite.fields("ui-case", data)
    assert values.pop("split") == "draft"
    earlier = datetime.now(UTC)
    values["metadata"]["dataset_split"] = previous_splits
    prior = Example(dataset_id=client.id, id=uuid4(), modified_at=earlier, **values)
    current = prior.model_copy(deep=True, update={"modified_at": earlier + timedelta(seconds=1)})
    current.metadata["dataset_split"] = ["capability"]
    client.rows.append(current)

    def read(identifier, *, as_of):
        assert identifier == current.id and earlier <= as_of < current.modified_at
        return prior

    client.read_example = read
    return prior, current


@pytest.mark.parametrize("previous_splits", [["draft"], ["draft", "capability"]])
def test_ui_review_is_bound_to_the_latest_split_change(suite, monkeypatch, previous_splits):
    client = Dataset()
    prior, current = ui_approval(suite, client, previous_splits)
    assert not suite.approved(prior)
    with pytest.raises(suite.ReviewError):
        suite.experiment(client, [prior], "capability")
    reviewed = suite.single(client, current.id)
    assert suite.unpack(reviewed)["criteria"] == prior.outputs["criteria"]
    assert not client.updates and "approved_case_sha256" not in current.metadata

    def experiment(client, rows, split, *, repetitions):
        assert repetitions == 10 and split == "promotion"
        assert suite.unpack(rows[0]) == suite.unpack(reviewed)
        return True

    monkeypatch.setattr(suite, "experiment", experiment)
    assert suite.promote(client, current.id)
    assert suite.unpack(current)["stage"] == "regression"
    assert client.updates == [current.id]


@pytest.mark.parametrize(
    "fault",
    ["stale", "input", "output", "script", "mixed", "regression", "attachment", "raw", "invalid"],
)
def test_ui_shortcuts_and_stale_approvals_are_blocked(suite, fault):
    client = Dataset()
    prior, current = ui_approval(suite, client, ["draft"])
    if fault == "stale":
        prior.metadata["dataset_split"] = ["capability"]
    elif fault == "input":
        current.inputs["request"] = "Change the icon"
    elif fault == "output":
        current.outputs["criteria"] = "Unreviewed change"
    elif fault == "script":
        current.metadata["replay"]["offline_queries"] = ["Changed"]
    elif fault == "mixed":
        current.metadata["dataset_split"].append("draft")
    elif fault == "regression":
        current.metadata["dataset_split"] = ["regression"]
    elif fault == "attachment":
        current = current.model_copy(update={"attachments": {"private": {}}})
    elif fault == "raw":
        current = current.model_copy(update={"source_run_id": uuid4()})
    else:
        prior.outputs["properties"] = current.outputs["properties"] = {"zoom": 0.3}
    with pytest.raises((suite.ReviewError, suite.ReplayFailure)):
        suite.reviewed_version(client, current)
    assert not client.updates


def test_snapshot_is_one_way_and_checks_integrity(suite, monkeypatch):
    client = Dataset()
    row = client.add(suite, suite.CASES / "sample-0.json")
    client.add(suite, suite.CASES / "sample-1.json")
    folder = suite.CASES / "generated"
    monkeypatch.setattr(suite, "CASES", folder)
    suite.snapshot(client)
    suite.snapshot(client, check=True)
    assert list(suite.snapshot_data()) == ["sample-0"]
    assert suite.snapshot_data()["sample-0"] == suite.unpack(row)
    original = (folder / "sample-0.json").read_bytes()
    row.outputs["criteria"] = "Edited after approval"
    with pytest.raises(ValueError):
        suite.snapshot(client)
    assert (folder / "sample-0.json").read_bytes() == original
    (folder / "sample-0.json").write_text("{}")
    with pytest.raises(ValueError):
        suite.check_snapshot()
    assert not client.updates


def test_hosted_edit_needs_review_and_new_promotion(suite, capsys):
    client = Dataset()
    row = client.add(suite, suite.CASES / "sample-0.json")
    row.outputs["criteria"] = "Recheck the zoom setting."
    assert not suite.approved(row)
    suite.hosted_review(client, row.id)
    sha = capsys.readouterr().out.split()[-1]
    with pytest.raises(ValueError):
        suite.hosted_review(client, row.id, "wrong")
    assert not client.updates
    suite.hosted_review(client, row.id, sha)
    assert suite.unpack(row)["stage"] == "capability"


@pytest.mark.parametrize("fault", ["failed", "missing", "duplicate", "changed", None])
def test_promotion_requires_ten_unique_successes_and_same_review(suite, monkeypatch, fault):
    client = Dataset()
    row = client.add(suite, suite.CASES / "sample-1.json")
    case = suite.ReviewedCase.model_validate(suite.unpack(row))
    monkeypatch.setattr(inference, "configured", lambda: case)

    def evaluate(target, **kwargs):
        assert kwargs["num_repetitions"] == 10 and kwargs["data"] == [row]
        attempts = OfflineResults()
        for i in range(9 if fault == "missing" else 10):
            actual = target(row.inputs)
            if fault == "failed" and i == 4:
                actual["icons"][0]["properties"]["zoom"] = 0.3
            check = suite.grade(row.inputs, actual, row.outputs)
            attempts.append(
                {
                    "example": row,
                    "run": SimpleNamespace(id=0 if fault == "duplicate" else i, error=None),
                    "evaluation_results": {"results": [SimpleNamespace(**check)]},
                }
            )
        if fault == "changed":
            row.inputs["request"] = "Changed"
        return attempts

    client.evaluate = evaluate
    if fault == "changed":
        with pytest.raises(ValueError):
            suite.promote(client, row.id)
    else:
        assert suite.promote(client, row.id) == (fault is None)
    assert client.updates == ([row.id] if fault is None else [])
    if not fault:
        assert suite.unpack(row)["stage"] == "regression"


def test_starter_is_bound_to_approval_and_used_by_the_hosted_target(suite, monkeypatch):
    path = Path(__file__).parent / "reviewed" / "consumable-revision.json"
    client = Dataset()
    row = client.add(suite, path)
    assert suite.approved(row)
    case = suite.ReviewedCase.model_validate_json(path.read_bytes())

    def evaluate(target, **kwargs):
        result = target(row.inputs)
        assert suite.grade(row.inputs, result, row.outputs)["score"] == 1
        return OfflineResults(
            [
                {
                    "run": SimpleNamespace(id=uuid4(), error=None),
                    "example": row,
                    "evaluation_results": {
                        "results": [SimpleNamespace(key="reviewed_checks", score=1)]
                    },
                }
            ]
        )

    monkeypatch.setattr(inference, "configured", lambda: case)
    client.evaluate = evaluate
    assert suite.experiment(client, [row], "capability")
    row.inputs["starter"]["icons"][0]["show"] = "cooldown"
    assert not suite.approved(row)
    del row.inputs["starter"]
    assert not suite.approved(row)


def test_preflight_rejects_stale_approval_private_fields_and_oversized_runs(suite):
    client = Dataset()
    row = client.add(suite, suite.CASES / "sample-0.json")
    for changes in (
        {"metadata": {}},
        {"metadata": row.metadata | {"case": "../unsafe"}},
        {"metadata": row.metadata | {"dataset_split": ["capability"]}},
        {
            "metadata": row.metadata
            | {"replay": row.metadata["replay"] | {"offline_queries": ["extra"]}}
        },
        {"outputs": row.outputs | {"criteria": "Unapproved criteria"}},
        {"metadata": row.metadata | {"synthetic": False}},
        {"metadata": row.metadata | {"reviewed": False}},
        {"source_run_id": uuid4()},
        {"inputs": {"request": "Changed without review"}},
        {"inputs": row.inputs | {"user": "private"}},
        {"outputs": row.outputs | {"offline": {}}},
    ):
        with pytest.raises(ValueError):
            suite.experiment(client, [row.model_copy(update=changes)], "regression")
    for rows in ([], [row] * (suite.MAX_CASES + 1)):
        with pytest.raises(ValueError):
            suite.experiment(client, rows, "regression")


class OfflineResults(list):
    experiment_name = "offline"
    experiment_id = uuid4()


@pytest.mark.filterwarnings("ignore:'upload_runs' parameter is in beta")
def test_native_evaluator_grades_cloud_additions_and_writes_no_app_traces(suite, monkeypatch):
    client = Dataset()
    first = client.add(suite, suite.CASES / "sample-0.json")
    path = suite.CASES / "sample-1.json"
    data = json.loads(path.read_bytes())
    earlier = "I prefer 20 percent zoom. Just acknowledge."
    data.update(
        steps=[{"request": earlier}],
        expected_steps=["explain"],
        offline_steps=[{"offline": {"kind": "explain", "answer": "Understood."}}],
    )
    path.write_text(json.dumps(data), encoding="utf-8")
    cloud = client.add(suite, path)
    assert suite.unpack(cloud) == data
    suite.verify_offline(data)
    conversation = suite.ReviewedCase.model_validate(data)
    scripted = suite.ReviewedCase.model_validate_json((suite.CASES / "sample-0.json").read_bytes())
    calls = []

    class Agent:
        async def respond(self, prompt):
            assert not os.getenv("AURAGOBLIN_LANGSMITH_PROJECT") and not os.getenv(traces.ENDPOINT)
            request = json.loads(prompt)["request"]
            calls.append(request)
            if request == earlier:
                assert not json.loads(prompt).get("previous")
                return await conversation.offline_steps[0].respond(prompt)
            if request == cloud.inputs["request"]:
                assert earlier in prompt
            return await scripted.respond(prompt)

    def evaluate(target, **kwargs):
        assert kwargs["num_repetitions"] in (1, 10) and kwargs["max_concurrency"] == 0
        with closing(
            Client(api_url="http://127.0.0.1:1", api_key="offline", auto_batch_tracing=False)
        ) as sdk:
            results = OfflineResults(sdk.evaluate(target, **kwargs, upload_runs=False))
        for row in results:
            outputs = row["run"].outputs
            assert "paste" not in outputs and "messages" not in outputs
            assert outputs["icons"][0]["properties"]["zoom"] == 0.2
        return results

    monkeypatch.setattr(inference, "configured", Agent)
    monkeypatch.setattr(
        Client, "request_with_retries", lambda *args, **kwargs: pytest.fail("network")
    )
    client.evaluate = evaluate
    assert suite.experiment(client, [first, cloud], "regression")
    assert calls == [first.inputs["request"], earlier, cloud.inputs["request"]]
    assert suite.promote(client, cloud.id)
    assert calls[3:] == [earlier, cloud.inputs["request"]] * 10
    cloud.inputs["steps"][0]["request"] = "A different preference."
    assert not suite.approved(cloud)
    cloud.inputs["steps"][0]["request"] = earlier
    assert suite.approved(cloud)
    cloud.outputs["properties"] = {"zoom": 0.3}
    with pytest.raises(ValueError):
        suite.experiment(client, [cloud], "capability")
    assert os.getenv("AURAGOBLIN_LANGSMITH_PROJECT") == "must-not-run"


@pytest.mark.parametrize(
    "display",
    [
        dict(type="bar", direction="vertical", progress="elapsed", color="#AA0033"),
        dict(type="text", format="remaining", font_size=23, color="#CCDDFF"),
    ],
)
def test_display_checks_use_decoded_bar_or_text_settings(suite, display):
    data = json.loads((suite.CASES / "sample-0.json").read_bytes())
    del data["properties"]
    icon = data["offline"]["design"]["icons"][0]
    del icon["native"]
    icon["display"] = display
    data["summary"]["display"] = display
    case = suite.ReviewedCase.model_validate(data)
    with suite.isolated_app(case) as (client, path):
        output = suite.observe(client, case.request, path)
    inputs = {"request": case.request}
    expected = {"expected": "propose", "criteria": case.criteria, "summary": data["summary"]}
    assert suite.grade(inputs, output, expected)["score"] == 1
    expected["summary"]["display"] = display | {"color": "#AAAAAA"}
    assert suite.grade(inputs, output, expected)["score"] == 0
    del expected["summary"]["display"]
    assert suite.grade(inputs, output, expected)["score"] == 0
