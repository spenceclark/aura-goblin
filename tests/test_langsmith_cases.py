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
from langsmith.schemas import Example, TracerSession
from langsmith.utils import LangSmithConflictError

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
        self.projects = {}
        self.closed = []

    def has_project(self, name):
        return name in self.projects

    def read_dataset(self, *, dataset_name):
        assert dataset_name == "AuraGoblin reviewed"
        return self

    def create_project(
        self,
        name,
        *,
        upsert,
        reference_dataset_id,
        metadata,
        num_examples,
        num_repetitions,
        evaluator_keys,
    ):
        assert reference_dataset_id == self.id and not upsert
        assert num_examples == 1 and num_repetitions == 10 and evaluator_keys == ["reviewed_checks"]
        if self.has_project(name):
            raise LangSmithConflictError("Already claimed")
        project = TracerSession(
            name=name,
            id=uuid4(),
            tenant_id=uuid4(),
            reference_dataset_id=self.id,
            extra={"metadata": metadata},
        )
        self.projects[name] = project
        return project

    def flush(self):
        pass

    def update_project(self, project_id, *, end_time):
        assert end_time
        self.closed.append(project_id)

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
        latest = next(row for row in client.rows if row.id == identifier)
        assert identifier == current.id and earlier <= as_of < latest.modified_at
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


@pytest.fixture
def promotion(suite, monkeypatch):
    import watch_promotions

    client = Dataset()
    client.add(suite, suite.CASES / "sample-0.json")
    prior, current = ui_approval(suite, client, ["draft"])
    monkeypatch.setattr(suite, "CASES", suite.CASES / "generated")
    suite.snapshot(client)
    monkeypatch.setattr(inference, "configured", object)
    batches = []

    def evaluate(target, **kwargs):
        project = kwargs["experiment"]
        assert project.id == client.projects[suite.approval_name(kwargs["data"][0])].id
        assert kwargs["num_repetitions"] == 10 and kwargs["max_concurrency"] == 0
        assert [example.id for example in kwargs["data"]] == [current.id]
        batches.append(project.id)
        return OfflineResults(
            {
                "run": SimpleNamespace(id=uuid4(), error=None),
                "example": current,
                "evaluation_results": {
                    "results": [SimpleNamespace(key="reviewed_checks", score=1)]
                },
            }
            for _ in range(10)
        )

    client.evaluate = evaluate
    return watch_promotions, client, prior, current, batches


def test_worker_promotes_once_refreshes_ci_and_skips_unchanged_files(suite, promotion, monkeypatch):
    worker, client, _, row, batches = promotion
    assert worker.watch(client, client.id, once=True) == 0
    assert client.updates == [row.id]
    assert suite.snapshot_data()["ui-case"] == suite.unpack(row)
    suite.snapshot(client, check=True)
    monkeypatch.setattr(suite, "verify_offline", lambda _: pytest.fail("unchanged snapshot"))
    assert worker.poll(client, client.id, set()) == 0
    assert len(batches) == 1 and client.closed == batches


@pytest.mark.parametrize("interrupted", [False, True])
def test_failed_batch_requires_new_review_even_after_restart(suite, promotion, interrupted):
    worker, client, _, row, batches = promotion
    success = client.evaluate

    def fail(*args, **kwargs):
        results = success(*args, **kwargs)
        if interrupted:
            raise ConnectionError
        results[4]["evaluation_results"]["results"][0].score = 0
        return results

    client.evaluate = fail
    handled = set()
    assert worker.poll(client, client.id, handled) == 1
    client.evaluate = success
    worker.poll(client, client.id, handled)
    worker.poll(client, client.id, set())
    assert row.metadata["dataset_split"] == ["capability"]
    assert not client.updates and list(suite.snapshot_data()) == ["sample-0"]
    with pytest.raises(suite.AlreadyAttempted):
        suite.promote(client, row.id)
    assert len(batches) == 1 and client.closed == batches
    # Another split-only approval after the reviewer returned the case to draft.
    client.rows[-1] = row.model_copy(update={"modified_at": row.modified_at + timedelta(seconds=1)})
    assert worker.poll(client, client.id, handled) == 0
    assert len(batches) == 2 and client.updates == [row.id]


def test_worker_recovers_snapshot_without_repeating_experiment(suite, promotion):
    worker, client, _, row, batches = promotion
    manifest = suite.CASES / "snapshot.sha256"
    original = manifest.read_bytes()
    manifest.write_bytes(b"local edits")
    assert worker.watch(client, client.id, once=True) == 1
    assert client.updates == [row.id] and manifest.read_bytes() == b"local edits"
    manifest.write_bytes(original)
    assert worker.watch(client, client.id, once=True) == 0
    assert len(batches) == 1
    suite.snapshot(client, check=True)


def test_snapshot_refresh_preserves_concurrent_edits(suite, promotion, monkeypatch):
    _, client, _, _, _ = promotion
    manifest = suite.CASES / "snapshot.sha256"
    monkeypatch.setattr(suite, "verify_offline", lambda data: manifest.write_bytes(b"changed"))
    with pytest.raises(suite.ReviewError, match="changed while validating"):
        suite.snapshot(client)
    assert manifest.read_bytes() == b"changed"


def test_worker_rejects_wrong_dataset_stale_or_edited_approval(suite, promotion):
    worker, client, prior, row, batches = promotion
    with pytest.raises(suite.ReviewError):
        worker.poll(client, uuid4(), set())
    name = suite.approval_name(row)
    client.rows[-1] = row.model_copy(update={"modified_at": row.modified_at + timedelta(seconds=1)})
    with pytest.raises(suite.ReviewError):
        suite.promote(client, row.id, expected_version=name)
    prior.outputs["criteria"] = "An older expectation."
    assert worker.poll(client, client.id, set()) == 1
    assert not client.projects and not batches and not client.updates


def test_json_split_move_allows_numeric_format_only(suite):
    assert suite.same_content({"icons": [32.0]}, {"icons": [32]})
    for value in (True, "1", 1.1, None):
        assert not suite.same_content({"icons": [1]}, {"icons": [value]})


def test_managed_worker_respects_local_opt_in(promotion, tmp_path, monkeypatch):
    import serve_monitored

    worker, client, _, _, batches = promotion
    marker = tmp_path / ".local" / "promotions.dataset"
    monkeypatch.setattr(worker, "ENABLED", marker)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake")
    launches = []
    monkeypatch.setattr(
        serve_monitored.subprocess, "Popen", lambda args, **kw: launches.append(args)
    )
    serve_monitored.start_promotions(tmp_path)
    assert not launches
    marker.parent.mkdir()
    marker.write_text(str(client.id))
    serve_monitored.start_promotions(tmp_path)
    assert launches[0][-3:] == ["tools/watch_promotions.py", "--live", "--managed"]
    monkeypatch.setattr(worker, "time", SimpleNamespace(sleep=lambda seconds: marker.unlink()))
    assert worker.watch(client, client.id, managed=True) == 0
    assert len(batches) == 1 and not marker.exists()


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
