"""Review flagged LangSmith runs, promote examples and generate the offline CI snapshot."""

import argparse
import hashlib
import json
import ntpath
import os
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import draft_cases
from langsmith import Client
from langsmith.schemas import Example
from langsmith.utils import LangSmithConflictError
from replay_cases import (
    CASES,
    ExpectedCase,
    ReplayFailure,
    ReviewedCase,
    Scenario,
    check_output,
    isolated_app,
    observe,
)

from aura_goblin import catalogue, gamedata, inference, monitoring
from aura_goblin.compatibility import PACK

DATASET = "AuraGoblin reviewed"
MAX_CASES = 16
PROMOTION_RUNS = 10


class ReviewError(ValueError):
    """Safe operator guidance without untrusted text from a run or example."""


class AlreadyAttempted(ReviewError):
    """An experiment already owns this approval, including after a restart."""


def approval_name(row: Example) -> str:
    version = row.modified_at or row.created_at
    key = digest([str(row.dataset_id), str(row.id), version.astimezone(UTC).isoformat()])
    return f"AuraGoblin-promotion-{row.id.hex[:8]}-{key[:20]}"


def digest(value: dict | list) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def valid_name(name: str) -> bool:
    return (
        isinstance(name, str)
        and 0 < len(name) <= 80
        and name.isascii()
        and name[0].isalnum()
        and all(c.islower() or c.isdigit() or c == "-" for c in name)
        and not ntpath.isreserved(name)
    )


def validate_case(data):
    if (
        not isinstance(data.get("source"), str)
        or not data["source"].startswith("synthetic:")
        or not valid_name(data["source"].removeprefix("synthetic:"))
        or not draft_cases.safe_values({k: v for k, v in data.items() if k != "source"})
    ):
        raise ReviewError("Check the synthetic case for sensitive fields.")
    return ReviewedCase.model_validate(data)


def fields(name: str, data: dict) -> dict:
    """Only inputs reach the model. The synthetic CI reply belongs to the example metadata."""
    if not valid_name(name):
        raise ReviewError("Use a synthetic case and a short lowercase case name.")
    validate_case(data)
    inputs = {k: data[k] for k in ("request", *Scenario.model_fields) if k in data}
    replay = {
        k: data[k] for k in ("source", "offline_queries", "offline", "offline_steps") if k in data
    }
    outputs = {k: v for k, v in data.items() if k not in {*inputs, *replay, "stage"}}
    reference(inputs, outputs)
    metadata = dict(case=name, synthetic=True, replay=replay)
    if data["stage"] != "draft":
        metadata.update(reviewed=True, approved_case_sha256=digest(data))
    return dict(
        inputs=inputs,
        outputs=outputs,
        split=data["stage"],
        metadata=metadata,
    )


def unpack(row: Example, *, reviewing=False) -> dict:
    """Fail closed on changed checks, fixtures, stage or input. Never copy unrelated metadata."""
    m = row.metadata or {}
    split = m.get("dataset_split")
    if (
        not valid_name(m.get("case"))
        or m.get("synthetic") is not True
        or (not reviewing and m.get("reviewed") is not True)
        or row.source_run_id is not None
        or row.attachments
        or split not in (["regression"], ["capability"], ["draft"])
        or (not reviewing and split == ["draft"])
        or not isinstance(m.get("replay"), dict)
        or not {"source", "offline"}
        <= set(m["replay"])
        <= {"source", "offline", "offline_queries", "offline_steps"}
        or not isinstance(m["replay"]["source"], str)
        or not m["replay"]["source"].startswith("synthetic:")
        or not row.inputs
        or not row.outputs
    ):
        raise ReviewError("Missing or invalid review metadata.")
    reference(row.inputs, row.outputs)
    data = dict(stage=split[0], **row.inputs, **row.outputs, **m["replay"])
    if not reviewing and m.get("approved_case_sha256") != digest(data):
        raise ReviewError("The approved case has changed.")
    validate_case(data)
    return data


def approved(row: Example) -> bool:
    try:
        unpack(row)
    except ValueError, TypeError, KeyError:
        return False
    return True


def verify_offline(data: dict) -> None:
    case = validate_case(data)
    with isolated_app(case) as (app, path):
        check_output(
            case,
            observe(
                app,
                case.request,
                path,
                case.starter,
                steps=case.steps,
                selected_node=case.selected_node,
            ),
        )


def publish_draft(client, dataset_id, identifier, data):
    """Create only. A retry must never replace a reviewer's edits or split."""
    if data.get("stage") != "draft" or data.get("source") != "synthetic:" + draft_cases.name(
        identifier
    ):
        raise ReviewError("Expected a synthetic draft matching the report ID.")
    values = fields(draft_cases.name(identifier), data)
    verify_offline(data)
    row = client.create_example(
        dataset_id=dataset_id,
        example_id=identifier,
        reference_outputs=values.pop("outputs"),
        **values,
    )
    if (
        row.id != identifier
        or row.dataset_id != dataset_id
        or unpack(row, reviewing=True) != data
        or "approved_case_sha256" in row.metadata
        or row.metadata.get("reviewed")
    ):
        raise ReviewError("Check the draft in LangSmith. The saved version differs.")
    return row


def reviewed_version(client, row: Example) -> Example:
    """Accept only a final, content-preserving UI move from draft to capability.

    Keep the digest on this evaluation snapshot. The dataset itself is only
    updated on promotion. A later edit must pass the split transition again.
    """
    if approved(row):
        return row
    if (row.metadata or {}).get("dataset_split") != ["capability"] or not row.modified_at:
        raise ReviewError("Choose an approved capability or regression.")
    data = unpack(row, reviewing=True)
    previous = client.read_example(row.id, as_of=row.modified_at - timedelta(microseconds=1))
    old = previous.metadata or {}
    # The UI can add capability before removing draft. Both together are pending.
    if (
        previous.id != row.id
        or previous.dataset_id != row.dataset_id
        or not previous.modified_at
        or previous.modified_at >= row.modified_at
        or set(old.get("dataset_split") or []) not in ({"draft"}, {"draft", "capability"})
        or old.get("case") != row.metadata["case"]
    ):
        raise ReviewError("Save edits in draft, then move the example to capability.")
    prior = previous.model_copy(update={"metadata": old | {"dataset_split": ["draft"]}})
    if not same_content(unpack(prior, reviewing=True) | {"stage": "capability"}, data):
        raise ReviewError("The case changed during approval. Review it in draft again.")
    verify_offline(data)
    metadata = row.metadata | {"reviewed": True, "approved_case_sha256": digest(data)}
    return row.model_copy(update={"metadata": metadata})


def same_content(before, after):
    """Split edits may serialize whole JSON numbers as integers. Keep booleans distinct."""
    if isinstance(before, dict):
        return (
            isinstance(after, dict)
            and before.keys() == after.keys()
            and all(same_content(value, after[key]) for key, value in before.items())
        )
    if isinstance(before, list):
        return (
            isinstance(after, list)
            and len(before) == len(after)
            and all(same_content(a, b) for a, b in zip(before, after, strict=True))
        )
    return isinstance(before, bool) == isinstance(after, bool) and before == after


def split_rows(client, split, *, example_id=None):
    kwargs = {"example_ids": [example_id]} if example_id else {}
    return list(
        client.list_examples(
            dataset_name=DATASET, splits=[split], include_attachments=True, **kwargs
        )
    )


def single(client, example_id):
    rows = split_rows(client, "capability", example_id=example_id)
    if len(rows) != 1 or rows[0].id != example_id:
        raise ReviewError("Choose one approved capability example.")
    return reviewed_version(client, rows[0])


def promote(client, example_id, *, expected_version=None):
    row = single(client, example_id)
    if expected_version and approval_name(row) != expected_version:
        raise ReviewError("Approval changed before the experiment started.")
    data = unpack(row)
    verify_offline(data)
    if not experiment(client, [row], "promotion", repetitions=PROMOTION_RUNS):
        return False
    current = single(client, example_id)
    if (
        unpack(current) != data
        or current.metadata != row.metadata
        or current.modified_at != row.modified_at
    ):
        raise ReviewError("Case changed during promotion.")
    data["stage"] = "regression"
    metadata = {k: v for k, v in current.metadata.items() if k != "dataset_split"}
    metadata["approved_case_sha256"] = digest(data)
    client.update_example(
        example_id, dataset_id=row.dataset_id, split="regression", metadata=metadata
    )
    print(f"Promoted {example_id}.")
    return True


def hosted_review(client, identifier, sha256=None):
    """Edits to an existing example return to capability before another promotion."""
    rows = list(
        client.list_examples(
            dataset_name=DATASET, example_ids=[identifier], include_attachments=True
        )
    )
    if len(rows) != 1 or rows[0].id != identifier:
        raise ReviewError("Choose one hosted example.")
    row = rows[0]
    data = unpack(row, reviewing=True)
    data["stage"] = "capability"
    verify_offline(data)
    fingerprint = digest(data)
    if sha256 is None:
        print(
            f"Check the hosted request, reference outputs and replay metadata. SHA256 {fingerprint}"
        )
        return
    if fingerprint != sha256:
        raise ReviewError("The reviewed example changed.")
    metadata = {k: v for k, v in row.metadata.items() if k != "dataset_split"}
    metadata["reviewed"] = True
    metadata["approved_case_sha256"] = fingerprint
    client.update_example(
        identifier, dataset_id=row.dataset_id, split="capability", metadata=metadata
    )
    print(f"Approved capability {identifier}")


def snapshot_data():
    if CASES.is_symlink() or any(p.is_symlink() for p in CASES.glob("*.json")):
        raise ReviewError("Linked snapshot paths are unsafe.")
    return {p.stem: json.loads(p.read_bytes()) for p in sorted(CASES.glob("*.json"))}


def check_snapshot():
    data = snapshot_data()
    if not data or digest(data) != (CASES / "snapshot.sha256").read_text().strip():
        raise ReviewError("Generated cases changed. Refresh from LangSmith.")


def snapshot(client, *, check=False, if_changed=False, dataset_id=None):
    cases = {}
    for row in split_rows(client, "regression"):
        if dataset_id is not None and row.dataset_id != dataset_id:
            raise ReviewError("Snapshot belongs to a different dataset.")
        data = unpack(row)
        name = row.metadata["case"]
        if name in cases or data["stage"] != "regression":
            raise ReviewError("Duplicate or invalid regression.")
        cases[name] = data
    if not cases:
        raise ReviewError("Refusing an empty regression snapshot.")
    current = snapshot_data()
    manifest = CASES / "snapshot.sha256"
    if manifest.is_symlink():
        raise ReviewError("Linked manifest.")
    original_manifest = manifest.read_bytes() if manifest.exists() else None
    if check:
        check_snapshot()
        if digest(current) != digest(cases):
            raise ReviewError("Snapshot is out of date.")
        print(f"Verified {len(cases)} regressions against LangSmith.")
        return
    if original_manifest is not None:
        check_snapshot()
    elif current and digest(current) != digest(cases):
        raise ReviewError("Unmanaged local fixtures. Back them up before regenerating.")
    if if_changed and original_manifest is not None and digest(current) == digest(cases):
        return
    for data in cases.values():
        verify_offline(data)
    CASES.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=CASES) as folder:
        for name, data in cases.items():
            (Path(folder) / f"{name}.json").write_text(
                json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                encoding="utf-8",
                newline="\n",
            )
        (Path(folder) / manifest.name).write_text(
            digest(cases) + "\n", encoding="ascii", newline="\n"
        )
        if (
            digest(snapshot_data()) != digest(current)
            or manifest.is_symlink()
            or (manifest.read_bytes() if manifest.exists() else None) != original_manifest
        ):
            raise ReviewError("Local snapshot changed while validating the hosted cases.")
        for name in cases:
            path = Path(folder) / f"{name}.json"
            path.replace(CASES / path.name)
        for name in current.keys() - cases.keys():
            (CASES / f"{name}.json").unlink()
        (Path(folder) / manifest.name).replace(manifest)
    print(f"Generated {len(cases)} approved regressions.")


def reference(inputs: dict, outputs: dict) -> ExpectedCase:
    if (
        not {"request"} <= set(inputs) <= {"request", *Scenario.model_fields}
        or {"source", "request", *Scenario.model_fields} & outputs.keys()
    ):
        raise ReviewError("Unexpected dataset fields.")
    return ExpectedCase.model_validate(dict(source="synthetic:langsmith", **inputs, **outputs))


def grade(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Native LangSmith evaluator. Inputs and expected values never reach the target together."""
    try:
        if "error" in outputs:
            raise ReplayFailure("Turn failed or usage was incomplete.")
        check_output(reference(inputs, reference_outputs), outputs)
    except ReplayFailure as exc:
        return {"key": "reviewed_checks", "score": 0, "comment": str(exc)}
    return {"key": "reviewed_checks", "score": 1}


def experiment(client: Client, rows: list[Example], split: str, *, repetitions=1) -> bool:
    """Run a single bounded pass against the exact validated snapshot."""
    if not 0 < len(rows) <= MAX_CASES:
        raise ReviewError(f"Select a split with 1–{MAX_CASES} examples.")
    if not all(approved(row) for row in rows):
        raise ReviewError("Unapproved or invalid examples. Run list and review the split.")
    agent = inference.configured()
    if agent is None:
        raise ReviewError("Configure the pinned model before live evaluation.")
    attempts = sum(1 + len(row.inputs.get("steps", [])) for row in rows) * repetitions
    with isolated_app(agent, attempts=attempts) as (app, path):

        def target(inputs: dict) -> dict:
            try:
                scenario = Scenario.model_validate(
                    {k: v for k, v in inputs.items() if k != "request"}
                )
                return observe(
                    app,
                    inputs["request"],
                    path,
                    scenario.starter,
                    steps=scenario.steps,
                    selected_node=scenario.selected_node,
                )
            except ReplayFailure as exc:
                return {"error": str(exc)}
            except Exception:
                # Provider errors and validation exceptions may contain unsafe details.
                return {"error": "incomplete attempt"}

        metadata = {
            "model": inference.MODEL,
            "pack": PACK.id,
            "catalogue": catalogue.ID,
            "items": gamedata.current().release,
        }
        project = None
        if split == "promotion":
            (row,) = rows
            name = approval_name(row)
            metadata.update(
                example_id=str(row.id), approved_case_sha256=row.metadata["approved_case_sha256"]
            )
            # Claim the exact review before spending. The SDK's default prefix
            # path would generate a fresh name on conflict and bill twice.
            try:
                project = client.create_project(
                    name,
                    upsert=False,
                    reference_dataset_id=row.dataset_id,
                    metadata=metadata,
                    num_examples=1,
                    num_repetitions=repetitions,
                    evaluator_keys=["reviewed_checks"],
                )
            except LangSmithConflictError as exc:
                raise AlreadyAttempted(
                    "This approval has already been evaluated. Review it again to retry."
                ) from exc
        try:
            results = client.evaluate(
                target,
                data=rows,
                evaluators=[grade],
                experiment=project,
                experiment_prefix=None if project else f"AuraGoblin-{split}",
                metadata=metadata,
                max_concurrency=0,
                num_repetitions=repetitions,
                blocking=True,
                disable_evaluator_tracing=True,
            )
        finally:
            if project:
                # evaluate only closes experiments it creates itself.
                client.flush()
                client.update_project(project.id, end_time=datetime.now(UTC))
        expected = {row.id: repetitions for row in rows}
        seen = set()
        passed = 0
        total = 0
        for result in results:
            total += 1
            checks = result["evaluation_results"]["results"]
            run = result["run"]
            key = result["example"].id
            if (
                not run.error
                and run.id not in seen
                and expected.get(key, 0) > 0
                and [c.score for c in checks if c.key == "reviewed_checks"] == [1]
            ):
                expected[key] -= 1
                passed += 1
            seen.add(run.id)
        required = len(rows) * repetitions
        print(f"{results.experiment_name} ({results.experiment_id}) passed {passed}/{required}")
        return total == passed == required


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("snapshot").add_argument("--check", action="store_true")
    draft = actions.add_parser("draft", help="Create LangSmith drafts from eligible player reports")
    draft.add_argument("--project", default=os.environ.get(monitoring.PROJECT, "AuraGoblin"))
    draft.add_argument("--limit", type=int, choices=range(1, 11), default=1)
    selection = draft.add_mutually_exclusive_group()
    selection.add_argument("--run", type=UUID)
    selection.add_argument(
        "--watch", action="store_true", help="Poll every minute until the attempt limit is reached"
    )
    draft.add_argument("--live", action="store_true", required=True)
    for name in ("review", "approve", "promote"):
        sub = actions.add_parser(name)
        sub.add_argument("id", type=UUID)
        if name != "promote":
            sub.add_argument(
                "--hosted",
                action="store_true",
                help=argparse.SUPPRESS,
            )
        if name == "approve":
            sub.add_argument("--sha256", required=True)
        if name == "promote":
            sub.add_argument("--live", action="store_true", required=True)
    for name in ("list", "evaluate"):
        sub = actions.add_parser(name)
        splits = ("capability", "regression")
        sub.add_argument(
            "--split",
            choices=(*splits, "draft") if name == "list" else splits,
            default="regression",
        )
        if name == "evaluate":
            sub.add_argument("--live", action="store_true", required=True)
            sub.add_argument("--id", type=UUID)
    args = parser.parse_args()
    os.environ.setdefault("LANGSMITH_ENDPOINT", monitoring.EU)
    with closing(Client()) as client:
        if args.action in ("review", "approve"):
            hosted_review(client, args.id, getattr(args, "sha256", None))
        elif args.action == "snapshot":
            snapshot(client, check=args.check)
        elif args.action == "draft":
            draft_cases.collect(
                client,
                DATASET,
                args.project,
                args.limit,
                args.run,
                publish=publish_draft,
                watch=args.watch,
            )
        elif args.action == "promote":
            return 0 if promote(client, args.id) else 1
        elif args.action == "list":
            for row in split_rows(client, args.split):
                status = "draft"
                if args.split != "draft":
                    try:
                        reviewed_version(client, row)
                        status = "approved"
                    except ValueError, ReplayFailure, TypeError, KeyError:
                        status = "blocked"
                print(f"{row.url or row.id} {status}")
        else:
            rows = split_rows(client, args.split, example_id=args.id)
            if args.split == "capability":
                rows = [reviewed_version(client, row) for row in rows]
            return 0 if experiment(client, rows, args.split) else 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ReviewError as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        # SDK errors and validation errors may include raw messages.
        raise SystemExit(
            f"{type(exc).__name__} during review. Check setup, approvals and the selected cases."
        ) from None
