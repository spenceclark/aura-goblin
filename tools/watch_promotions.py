"""Run isolated promotion experiments when reviewers approve LangSmith examples."""

import argparse
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import langsmith_cases as suite
from langsmith import Client

from aura_goblin import gamedata, inference, monitoring

LOCAL = Path(__file__).resolve().parents[1] / ".local"
ENABLED = LOCAL / "promotions.dataset"
INTERVAL = 60


def report(message):
    print(datetime.now(UTC).isoformat(timespec="seconds"), message, flush=True)


def poll(client, dataset_id, handled):
    """One serial pass. LangSmith owns the durable experiment claims."""
    if client.read_dataset(dataset_name=suite.DATASET).id != dataset_id:
        raise suite.ReviewError("The configured review dataset changed.")
    rows = suite.split_rows(client, "capability")
    handled.intersection_update(suite.approval_name(row) for row in rows)
    failures = 0
    for row in rows:
        if row.dataset_id != dataset_id or (row.metadata or {}).get("dataset_split") != [
            "capability"
        ]:
            continue
        name = suite.approval_name(row)
        if name in handled:
            continue
        try:
            if client.has_project(name):
                report(f"Already attempted {name}. Move through draft again for a new attempt.")
            else:
                report(f"Checking {row.id} for {name}")
                if not suite.promote(client, row.id, expected_version=name):
                    report(f"Failed checks in {name}. Kept in capability.")
                    failures += 1
            handled.add(name)
        except (suite.ReviewError, suite.ReplayFailure, ValueError, TypeError, KeyError) as exc:
            # Stale, invalid and duplicate approvals require a new reviewer action.
            handled.add(name)
            failures += 1
            report(f"Blocked {row.id} ({type(exc).__name__}). Check the example and its split.")
        except Exception as exc:
            # A connection failure can precede or follow project creation. The
            # next pass checks for a hosted claim before any new model call.
            failures += 1
            report(f"Could not finish {name} ({type(exc).__name__}).")
    # Reconcile independently so a crash after promotion or a local write
    # failure only retries the snapshot, never a paid evaluation.
    suite.snapshot(client, if_changed=True, dataset_id=dataset_id)
    return failures


def watch(client, dataset_id, *, once=False, managed=False):
    handled = set()
    synced = False
    report(f"Watching {suite.DATASET} ({dataset_id}) every {INTERVAL}s")
    while not managed or (
        ENABLED.is_file() and ENABLED.read_text(encoding="utf-8-sig").strip() == str(dataset_id)
    ):
        try:
            failures = poll(client, dataset_id, handled)
            if not synced:
                report(f"Initial sync complete. {failures} blocked or failed approvals.")
                synced = True
            if once:
                return int(bool(failures))
        except Exception as exc:
            # SDK errors may include untrusted example content or headers.
            report(
                f"Poll or snapshot failed ({type(exc).__name__}). Check access and the local snapshot."
            )
            if once:
                return 1
        time.sleep(INTERVAL)
    report("Automatic promotions disabled.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("--once", action="store_true", help="Check current approvals and exit")
    parser.add_argument(
        "--managed", action="store_true", help="Stop when the local opt-in file is removed"
    )
    args = parser.parse_args()
    os.environ.setdefault("LANGSMITH_ENDPOINT", monitoring.EU)
    if (
        not os.getenv("LANGSMITH_API_KEY")
        or not inference.configured()
        or not gamedata.current().build
    ):
        raise SystemExit("Configure LangSmith, the pinned model and game data before watching.")
    LOCAL.mkdir(exist_ok=True)
    # One worker per checkout. This lock uses its own empty database and is
    # released by the OS on exit, including after an abrupt termination.
    with closing(sqlite3.connect(LOCAL / "promotions.lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            report("The promotion lock is busy.")
            return 1
        with closing(Client()) as client:
            dataset_id = (
                UUID(ENABLED.read_text(encoding="utf-8-sig").strip())
                if args.managed
                else client.read_dataset(dataset_name=suite.DATASET).id
            )
            return watch(client, dataset_id, once=args.once, managed=args.managed)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit(f"{type(exc).__name__} starting promotion worker.") from None
