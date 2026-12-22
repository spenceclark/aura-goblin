"""Synthetic flagged runs, isolated offline replay and a simulated LangSmith dataset."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4, uuid5

import pytest
from langsmith.schemas import Example

ROOT = Path(__file__).parents[1]


@pytest.fixture
def suite(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import langsmith_cases

    return langsmith_cases


def sample(name):
    return json.loads((ROOT / "tests" / "reviewed" / f"{name}.json").read_bytes())


def candidate(suite, data):
    return suite.draft_cases.Candidate.model_validate(
        {
            k: v
            for k, v in data.items()
            if k in ("request", "criteria", "starter", "offline", "offline_queries")
        }
    )


def test_flagged_followup_publishes_one_hosted_draft(suite, monkeypatch):
    dc = suite.draft_cases
    example = sample("consumable-revision")
    request = "Synthetic follow-up with a private original wording"
    project = uuid4()
    dataset = uuid4()
    run = uuid4()
    text = dict(
        request=request,
        mode="edit",
        previous=["history-marker"],
        open_request="earlier",
        group=example["starter"]["icons"],
        capabilities={"internal": "private"},
        selected_node="node_1",
    )
    root = SimpleNamespace(
        id=run,
        name="assisted.turn",
        tags=["shared"],
        inputs={"request": request},
        outputs={"reply": "wrong-answer"},
        feedback_stats={"player_report": SimpleNamespace(avg=1)},
    )

    async def query(**kwargs):
        assert kwargs["project_ids"] == [str(project)]
        if kwargs.get("is_root"):
            assert kwargs["filter"] == "feedback.player_report.score:1"
            yield SimpleNamespace(**(vars(root) | {"id": uuid4(), "tags": ["metadata-only"]}))
            yield SimpleNamespace(**(vars(root) | {"id": uuid4(), "feedback_stats": {}}))
            yield root
        else:
            assert kwargs["trace_id"] == str(run) and kwargs["run_type"] == "LLM"
            for i, prompt in ((2, dict(request="wrong-answer")), (1, text)):
                yield SimpleNamespace(
                    start_time=i,
                    inputs={
                        "messages": [
                            {"role": "system", "content": "private instructions"},
                            {"role": "user", "content": json.dumps(prompt)},
                        ]
                    },
                )

    calls = []

    async def write(data):
        calls.append(data)
        return candidate(suite, example)

    monkeypatch.setattr(dc, "suggest", write)
    client = Mock()
    client.runs.query = query
    client.read_dataset.return_value.id = dataset
    client.read_project.return_value.id = project
    rows = []

    def create(*, dataset_id, example_id, inputs, reference_outputs, split, metadata):
        row = Example(
            dataset_id=dataset_id,
            id=example_id,
            inputs=inputs,
            outputs=reference_outputs,
            metadata=metadata | {"dataset_split": [split]},
        )
        rows.append(row)
        return row

    client.create_example.side_effect = create
    client.list_examples.return_value = rows
    for _ in range(2):
        dc.collect(client, suite.DATASET, "test", 1, None, publish=suite.publish_draft)
    assert calls == [
        dict(request=request, mode="edit", group=text["group"], selected_node="node_1")
    ]
    (row,) = rows
    identifier = uuid5(dataset, f"report:{project}:{run}")
    assert row.id == identifier and row.dataset_id == dataset
    assert not suite.approved(row) and "approved_case_sha256" not in row.metadata
    with pytest.raises(suite.ReviewError):
        suite.unpack(row)
    draft = suite.unpack(row, reviewing=True)
    assert draft["stage"] == "draft"
    assert draft["starter"] == example["starter"]
    assert [m["source"]["item_id"] for m in draft["members"]] == [3928, 6149, 8545, 5509]
    assert draft["members"][3]["summary"]["inventory_count"] == 5509
    assert all(v not in str(draft) for v in (request, str(run), "wrong-answer", "history-marker"))
    assert row.inputs == {"request": draft["request"], "starter": draft["starter"]}
    assert "offline" not in row.outputs
    assert row.metadata["replay"]["offline"] == draft["offline"]
    client.create_example.assert_called_once()
    client.update_example.assert_not_called()


def test_watch_polls_until_bounded_number_of_attempts(suite, monkeypatch):
    dc = suite.draft_cases
    remaining = []

    async def scan(client, project, dataset, seen, limit, run_id, publish):
        remaining.append(limit)
        assert seen == set(range(len(remaining) - 1))
        seen.add(len(remaining) - 1)
        return (0, 0) if len(remaining) == 1 else (1, 1)

    async def pause(seconds):
        assert seconds == 60 and len(remaining) < 3

    monkeypatch.setattr(dc, "_collect", scan)
    monkeypatch.setattr(dc.asyncio, "sleep", pause)
    client = Mock()
    client.list_examples.return_value = []
    dc.collect(client, suite.DATASET, "test", 2, None, publish=suite.publish_draft, watch=True)
    assert remaining == [2, 2, 1]


@pytest.mark.parametrize(
    "key", ["zoom-edge", "rejuvenation", "potion-stock", "mixed-displays", "trinket-load"]
)
def test_generated_export_checks_replay_offline(suite, key):
    dc = suite.draft_cases
    data = dc.build(candidate(suite, sample(key)), uuid4())
    suite.verify_offline(data)
    if key == "zoom-edge":
        assert data["properties"]["zoom"] == 0.2
        data["properties"]["zoom"] = 0.4
        with pytest.raises(suite.ReplayFailure):
            suite.verify_offline(data)


@pytest.mark.parametrize(
    "message", ["!FA:2!private", "my-key@example.test", "sk-or-credential", "https://example.org"]
)
def test_sensitive_or_missing_prompt_stays_out_of_draft_model(suite, message):
    request = message
    dc = suite.draft_cases
    root = SimpleNamespace(inputs={"request": request})
    calls = [
        SimpleNamespace(
            start_time=1,
            inputs={
                "messages": [
                    {"role": "user", "content": json.dumps({"request": request, "mode": "create"})}
                ]
            },
        )
    ]
    assert dc.scenario(root, calls) is None
    assert dc.scenario(SimpleNamespace(inputs={"request": "Make an icon"}), []) is None


def test_nested_secrets_block_even_manually_edited_drafts(suite):
    data = sample("zoom-edge")
    data["offline"]["design"]["icons"][0]["display_name"] = "private@example.org"
    with pytest.raises(ValueError):
        suite.fields("valid-name", data)


def test_copied_messages_in_draft_scripts_and_criteria_are_blocked(suite):
    originals = {"keep this original message private", "yes please"}
    for text in ["YES   please", "They asked to keep this original message private."]:
        assert not suite.draft_cases.safe_values(
            {"steps": [{"offline": {"answer": text}}]}, originals=originals
        )
        assert not suite.draft_cases.safe_values({"criteria": text}, originals=originals)


def test_only_valid_replayable_drafts_can_be_uploaded(suite):
    client = Mock()
    identifier = uuid4()
    data = sample("zoom-edge")
    data["source"] = "synthetic:" + suite.draft_cases.name(identifier)
    with pytest.raises(suite.ReviewError):
        suite.publish_draft(client, uuid4(), identifier, data)
    data["stage"] = "draft"
    data["properties"]["zoom"] = 0.3
    with pytest.raises(suite.ReplayFailure):
        suite.publish_draft(client, uuid4(), identifier, data)
    client.create_example.assert_not_called()


def test_reconstruction_includes_only_earlier_shared_roots_in_one_thread(suite):
    thread = str(uuid4())
    root = SimpleNamespace(id=uuid4(), thread_id=thread, tags=["shared"], start_time=8)

    async def query(**kwargs):
        assert kwargs["filter"] == f'thread_id:"{thread}"' and kwargs["is_root"]
        assert kwargs["max_start_time"] == 8
        for n in reversed(range(1, 10)):
            yield SimpleNamespace(
                id=uuid4(),
                thread_id=str(uuid4()) if n == 5 else thread,
                name="other" if n == 6 else "assisted.turn",
                start_time=n,
                tags=["shared"] if n != 3 else ["local-development"],
                inputs={"request": "private@example.test" if n == 4 else f"request {n}"},
                outputs={"reply": {"kind": "ask", "question": f"question {n}"}},
            )

    client = SimpleNamespace(runs=SimpleNamespace(query=query))
    earlier = asyncio.run(suite.draft_cases.earlier_turns(client, "project", root, 0))
    assert earlier == [{"request": f"request {n}", "assistant": f"question {n}"} for n in [1, 2, 7]]


def test_threaded_case_keeps_answers_out_of_inputs_and_grades_recall(suite):
    dc = suite.draft_cases
    candidate = dc.Candidate.model_validate(
        dict(
            steps=[
                dict(
                    request="My preferred width is 57 pixels.",
                    offline=dict(kind="explain", answer="I will remember."),
                )
            ],
            request="Which width did I prefer?",
            criteria="Recall the earlier preference.",
            offline=dict(kind="explain", answer="You chose 57 pixels."),
            answer_contains=["57 pixels"],
        )
    )
    data = dc.build(candidate, uuid4())
    suite.verify_offline(data)
    fields = suite.fields("remember-size", data)
    assert fields["inputs"]["steps"] == [{"request": "My preferred width is 57 pixels."}]
    assert "offline" not in str(fields["inputs"]) and "57 pixels" not in fields["inputs"]["request"]
    assert (
        fields["metadata"]["replay"]["offline_steps"][0]["offline"]["answer"] == "I will remember."
    )
    assert fields["outputs"]["expected_steps"] == ["explain"]
    for earlier, answer, score in [
        ("explain", "57 Pixels", 1),
        ("ask", "57 pixels", 0),
        ("explain", "44 pixels", 0),
    ]:
        result = dict(decision="explain", prior_decisions=[earlier], answer=answer)
        assert suite.grade(fields["inputs"], result, fields["outputs"])["score"] == score


def test_multi_turn_script_applies_and_discards_before_final_export(suite):
    dc = suite.draft_cases
    case = sample("zoom-edge")

    def resize(width):
        return dict(
            kind="propose",
            base_revision=1,
            design=dict(type="edit", target="root", size=dict(width=width, height=width)),
        )

    data = dc.build(
        dc.Candidate.model_validate(
            dict(
                steps=[
                    dict(
                        request="My preferred size is 57 pixels.",
                        offline=dict(kind="explain", answer="Understood."),
                    ),
                    dict(request=case["request"], offline=case["offline"]),
                    dict(request="Try 66 pixels.", accept=False, offline=resize(66)),
                ],
                request="Actually use my preferred size.",
                criteria="The earlier preferred size wins.",
                offline=resize(57),
            )
        ),
        uuid4(),
    )
    assert data["expected_steps"] == ["explain", "propose", "propose"]
    assert data["summary"]["width"] == 57
    suite.verify_offline(data)
    data["steps"][2]["accept"] = True
    with pytest.raises(suite.ReplayFailure):
        suite.verify_offline(data)


def test_threaded_draft_discovers_a_family_and_checks_rank_coverage(suite):
    dc = suite.draft_cases
    lookup = {"use": "aura", "query": "Power Word: Fortitude"}
    draft = dc.Candidate.model_validate(
        {
            "steps": [
                {
                    "request": "Show Power Word: Fortitde on me.",
                    "offline_queries": [lookup],
                    "offline": {
                        "kind": "propose",
                        "base_revision": 0,
                        "design": {
                            "type": "create",
                            "icons": [
                                {
                                    "type": "aura",
                                    "spell": "priest/Power Word: Fortitude",
                                    "unit": "player",
                                    "caster": "any",
                                    "visibility": "active",
                                }
                            ],
                        },
                    },
                }
            ],
            "request": "Resize that icon to 36 pixels.",
            "criteria": "Keep all ranks from any caster.",
            "offline": {
                "kind": "propose",
                "base_revision": 1,
                "design": {
                    "type": "edit",
                    "target": "root",
                    "size": {"width": 36, "height": 36},
                },
            },
        }
    )
    data = dc.build(draft, uuid4())
    values = suite.fields("rank-lookup", data)
    assert "offline_queries" not in str(values["inputs"])
    script = values["metadata"]["replay"]["offline_steps"][0]
    assert script["offline_queries"] == [lookup]
    summary = values["outputs"]["summary"]
    assert summary["spell"] == "Power Word: Fortitude"
    assert summary["caster"] == "Any caster" and summary["player_class"] == "PRIEST"
    assert summary["width"] == summary["height"] == 36
    suite.verify_offline(data)
    # A single rank can have the same display name as a complete family.
    script["offline_queries"] = ["1243"]
    script["offline"]["design"]["icons"][0]["spell"] = "id/1243"
    data["steps"][0]["request"] = "Track spell ID 1243 on me."
    with pytest.raises(suite.ReplayFailure, match="unexpected exported spell"):
        suite.verify_offline(data)
