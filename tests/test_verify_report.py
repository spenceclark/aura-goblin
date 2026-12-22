"""Exercise the local verification tool without sending traces or feedback."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from langsmith import NotFoundError
from langsmith.schemas import Feedback


@pytest.fixture
def verify(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools"))
    from verify_report import verify_report

    return verify_report


@pytest.fixture
def client():
    sdk = Mock()
    sdk.read_project.return_value.id = uuid4()
    sdk.runs.retrieve = AsyncMock(
        return_value=SimpleNamespace(
            id=str(uuid4()),
            trace_id=str(uuid4()),
            inputs={"request": "synthetic turn"},
            outputs={"outcome": "ask"},
        )
    )
    sdk.runs.get_url = AsyncMock(return_value=SimpleNamespace(url="https://example.test/run"))
    run = sdk.runs.retrieve.return_value
    now = datetime.now(UTC)
    sdk.list_feedback.return_value = [
        Feedback(
            id=uuid4(),
            run_id=run.id,
            trace_id=run.trace_id,
            key="player_report",
            value="other",
            created_at=now,
            modified_at=now,
        )
    ]
    return sdk


def test_verifies_report_in_named_project(verify, client, capsys):
    run = client.runs.retrieve.return_value
    project_id = str(client.read_project.return_value.id)
    run_id = UUID(run.id)
    verify(client, "verification", run_id, "synthetic turn")
    client.read_project.assert_called_once_with(project_name="verification")
    client.runs.retrieve.assert_awaited_once_with(
        run.id, project_id=project_id, selects=["ID", "INPUTS", "OUTPUTS", "TRACE_ID"]
    )
    client.runs.get_url.assert_awaited_once_with(
        run.id, project_id=project_id, trace_id=run.trace_id
    )
    client.list_feedback.assert_called_once_with(run_ids=[run_id])
    output = capsys.readouterr().out
    assert "https://example.test/run" in output and "ask" in output


def test_missing_run_fails_verification(verify, client):
    request = httpx.Request("GET", "https://example.test/missing")
    client.runs.retrieve.side_effect = NotFoundError(
        "missing run", response=httpx.Response(404, request=request), body=None
    )
    with pytest.raises(NotFoundError):
        verify(client, "verification", uuid4(), "synthetic turn")
    client.runs.get_url.assert_not_awaited()
    client.list_feedback.assert_not_called()


@pytest.mark.parametrize("missing", ["trace_id", "url", "inputs", "feedback"])
def test_incomplete_delivery_fails_verification(verify, client, missing):
    run = client.runs.retrieve.return_value
    if missing == "url":
        client.runs.get_url.return_value.url = None
    elif missing == "feedback":
        client.list_feedback.return_value = []
    else:
        setattr(run, missing, None)
    with pytest.raises(ValueError):
        verify(client, "verification", UUID(run.id), "synthetic turn")
