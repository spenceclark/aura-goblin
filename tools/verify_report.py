"""Read back a synthetic AuraGoblin turn and its player report from LangSmith."""

import argparse
import asyncio
import os
from contextlib import closing
from uuid import UUID

from langsmith import Client
from langsmith.schemas import Feedback

from aura_goblin.monitoring import PROJECT


async def read_turn(client: Client, project_id: str, run_id: str):
    run = await client.runs.retrieve(
        run_id, project_id=project_id, selects=["ID", "INPUTS", "OUTPUTS", "TRACE_ID"]
    )
    if run.id != run_id or not run.trace_id:
        raise ValueError("LangSmith returned a different run or omitted the trace ID.")
    link = await client.runs.get_url(run_id, project_id=project_id, trace_id=run.trace_id)
    if not link.url:
        raise ValueError("LangSmith omitted the run URL.")
    return run, link.url


def verify_report(client: Client, project: str, run_id: UUID, sample: str) -> None:
    project_id = str(client.read_project(project_name=project).id)
    run, url = asyncio.run(read_turn(client, project_id, str(run_id)))
    if run.inputs != {"request": sample}:
        raise ValueError("The delivered request differs from the synthetic turn.")
    match list(client.list_feedback(run_ids=[run_id])):
        case [Feedback(key="player_report", value="other")]:
            print(url, run.outputs, "delivery and feedback confirmed")
        case _:
            raise ValueError("Expected one player report with reason 'other'.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=UUID)
    parser.add_argument("sample", help="Expected synthetic request text")
    args = parser.parse_args()
    with closing(Client(auto_batch_tracing=False)) as client:
        verify_report(client, os.environ[PROJECT], args.run_id, args.sample)
