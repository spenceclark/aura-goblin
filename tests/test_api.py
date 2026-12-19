import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aura_goblin.api import COOKIE, create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "test.db")) as browser:
        yield browser


def create(client: TestClient, recipe: str = "druid") -> str:
    response = client.post("/sessions", json={"mode": "create", "recipe": recipe})
    assert response.status_code == 201
    assert "HttpOnly" in response.headers["set-cookie"]
    return "/sessions/" + response.json()["id"]


def test_workspace(client: TestClient):
    assert "AuraGoblin" in client.get("/").text
    assert client.get("/app.js").status_code == 200


@pytest.mark.parametrize("recipe", ["druid", "seal"])
def test_session_roundtrip(client: TestClient, recipe: str, tmp_path: Path):
    url = create(client, recipe)
    base = {"base_revision": 0}
    original = client.post(url + "/export", json=base).json()
    assert original["mode"] == "new"
    text = "size 64x52 and move to 10 -90"
    if recipe == "druid":
        text += ", glow below 4 seconds"
    turn = {**base, "turn_id": "first", "text": text}
    pending = client.post(url + "/turns", json=turn).json()
    assert client.post(url + "/turns", json=turn).json() == pending
    assert client.post(url + "/export", json=base).json() == original
    with TestClient(create_app(tmp_path / "test.db")) as reopened:
        reopened.cookies.set(COOKIE, client.cookies[COOKIE])
        assert reopened.get(url).json() == pending

    decision = {**base, "proposal_id": pending["pending"]["id"], "accept": True}
    assert client.post(url + "/decisions", json={**decision, "document": {}}).status_code == 422
    applied = client.post(url + "/decisions", json=decision).json()
    assert applied["revision"] == 1
    assert applied["pending"] is None
    assert applied["summary"]["width"] == 64
    assert applied["summary"]["height"] == 52
    assert applied["summary"]["y"] == -90
    if recipe == "druid":
        assert applied["summary"]["glow"] == 4
    assert client.post(url + "/turns", json=turn).json() == applied
    assert client.post(url + "/decisions", json=decision).status_code == 409
    assert client.post(url + "/export", json=base).status_code == 409
    updated = client.post(url + "/export", json={"base_revision": 1}).json()["paste"]
    assert updated.startswith("!WA:2!") and updated != original["paste"]
    imported = client.post("/sessions", json={"mode": "edit", "paste": updated}).json()
    assert imported["summary"] == applied["summary"]
    assert (
        client.post("/sessions/" + imported["id"] + "/export", json=base).json()["mode"] == "update"
    )
    for revision, direction, expected in [
        (1, "undo", original["paste"]),
        (2, "redo", updated),
        (3, "undo", original["paste"]),
    ]:
        view = client.post(
            url + "/history", json={"base_revision": revision, "direction": direction}
        ).json()
        assert view["revision"] == revision + 1
        assert (
            client.post(url + "/export", json={"base_revision": revision + 1}).json()["paste"]
            == expected
        )
    branch = client.post(
        url + "/turns", json={"turn_id": "branch", "base_revision": 4, "text": "size 72"}
    ).json()
    result = client.post(
        url + "/decisions",
        json={"base_revision": 4, "proposal_id": branch["pending"]["id"], "accept": True},
    ).json()
    assert result["revision"] == 5 and not result["can_redo"]


def test_atomic_decision(client: TestClient):
    url = create(client)
    pending = client.post(
        url + "/turns", json={"turn_id": "1", "base_revision": 0, "text": "size 60"}
    ).json()

    def accept(_: int):
        return client.post(
            url + "/decisions",
            json={"proposal_id": pending["pending"]["id"], "base_revision": 0, "accept": True},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(accept, range(2))) == [200, 409]
    assert client.get(url).json()["revision"] == 1


def test_failed_turn_and_discard(client: TestClient):
    url = create(client)
    original = client.get(url).json()
    turn = {"turn_id": "retry", "base_revision": 0, "text": "size 0"}
    assert client.post(url + "/turns", json=turn).status_code == 422
    assert client.get(url).json() == original
    response = client.post(
        url + "/turns", json={**turn, "text": "size 64 and delete everything"}
    ).json()
    assert response["pending"] is None and response["messages"] != original["messages"]
    pending = client.post(
        url + "/turns", json={**turn, "turn_id": "second", "text": "size 64"}
    ).json()
    decision = {"proposal_id": pending["pending"]["id"], "base_revision": 0, "accept": False}
    view = client.post(url + "/decisions", json=decision).json()
    assert view["pending"] is None and view["revision"] == 0
    assert view["summary"] == original["summary"]
    private = "user-private-input"
    bad = client.post("/sessions", json={"mode": "edit", "paste": private})
    assert bad.status_code == 422 and private not in bad.text


def test_ownership_delete_and_expiry(client: TestClient, tmp_path: Path):
    url = create(client)
    turn = {"turn_id": "first", "base_revision": 0, "text": "explain"}
    with TestClient(client.app) as other:
        create(other)
        assert other.get(url).status_code == 404
        assert other.post(url + "/turns", json=turn).status_code == 404
        assert other.delete(url).status_code == 404
    assert client.post(url + "/turns", json=turn).status_code == 200
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404
    expired = create(client)
    with closing(sqlite3.connect(tmp_path / "test.db")) as db:
        assert not db.execute("SELECT * FROM turns").fetchall()
        db.execute("UPDATE sessions SET expires=0")
        db.commit()
        assert client.get(expired).status_code == 404
        create_app(tmp_path / "test.db")
        assert not db.execute("SELECT * FROM sessions").fetchall()
