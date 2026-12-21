import asyncio
import os
import sqlite3
import subprocess
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from aura_goblin import imports, inference, throttle, worker_limits
from aura_goblin.api import create_app
from aura_goblin.codec import _printable, decode, encode
from aura_goblin.compatibility import PACK
from aura_goblin.recipes import RECIPES
from aura_goblin.serialization import MAX_BYTES, MAX_DEPTH, AuraError
from aura_goblin.throttle import IMPORT_BODY, SMALL_BODY, Admission, Buckets, network


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("AURAGOBLIN_AI", "0")
    return create_app(tmp_path / "test.db")


def create(client):
    r = client.post("/sessions", json={"mode": "create", "recipe": "druid"})
    assert r.status_code == 201
    return "/sessions/" + r.json()["id"]


def test_real_worker_normalizes_and_preserves_original(app, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "private-test-secret")
    monkeypatch.setenv("PYTHONPATH", "not-a-real-directory")
    raw = " \n" + RECIPES["druid"]().replace("!WA:", "!FA:") + "\n"
    from aura_goblin import document

    decode_doc = document.decode

    def guard(value):
        assert "!FA:" not in value, "Raw import reached the parent decoder"
        return decode_doc(value)

    monkeypatch.setattr(document, "decode", guard)
    with TestClient(app) as c:
        assert c.post("/inspect", json={"paste": raw}).json()["editable"]
        r = c.post("/sessions", json={"mode": "edit", "paste": raw})
        assert r.status_code == 201 and raw.strip() not in r.text
        url = "/sessions/" + r.json()["id"]
        assert c.get(url).json()["pack_id"] == PACK.id

        def export(rev):
            return c.post(url + "/export", json={"base_revision": rev}).json()["paste"]

        assert export(0) == raw.strip()
        prop = c.post(
            url + "/turns", json={"base_revision": 0, "turn_id": "edit", "text": "size 70"}
        ).json()["pending"]
        assert (
            c.post(
                url + "/decisions",
                json={"base_revision": 0, "proposal_id": prop["id"], "accept": True},
            ).status_code
            == 200
        )
        assert decode(export(1))["d"]["width"] == 70
        assert (
            c.post(url + "/history", json={"base_revision": 1, "direction": "undo"}).status_code
            == 200
        )
        assert export(2) == raw.strip()


def test_resource_and_input_limits(monkeypatch):
    runner = imports.ImportRunner(1)
    with pytest.raises(AuraError, check=lambda error: "256 KiB" in str(error)):
        runner.check("é" * 140000)
    source = decode(RECIPES["druid"]())
    huge = encode({**source, "d": {**source["d"], "id": "a" * 40000}})
    with pytest.raises(AuraError, check=lambda error: "editable display limit" in str(error)):
        runner.check(huge)
    with monkeypatch.context() as m:
        m.setattr(imports, "WALL_SECONDS", 0.001)
        with pytest.raises(imports.WorkerUnavailable):
            runner.check(RECIPES["druid"]())
    assert runner.check(RECIPES["druid"]()).report.editable


def test_native_worker_limits():
    # Read back the effective OS limits in a disposable child without stressing the host.
    program = """
import sys
from aura_goblin.worker_limits import restrict
restrict(sys.argv[1])
if sys.platform=='win32':
    import win32job as jobs
    handle=jobs.OpenJobObject(jobs.JOB_OBJECT_QUERY,False,sys.argv[1])
    limits=jobs.QueryInformationJobObject(handle,jobs.JobObjectExtendedLimitInformation)
    basic=limits["BasicLimitInformation"]
    for flag in (jobs.JOB_OBJECT_LIMIT_PROCESS_MEMORY,jobs.JOB_OBJECT_LIMIT_PROCESS_TIME,jobs.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE):
        assert basic["LimitFlags"] & flag
    print(basic["PerProcessUserTimeLimit"]//10_000_000,limits["ProcessMemoryLimit"])
else:
    import resource
    print(resource.getrlimit(resource.RLIMIT_CPU)[1], resource.getrlimit(resource.RLIMIT_AS)[1])
"""
    with worker_limits.lifetime() as job:
        output = subprocess.check_output(
            [sys.executable, "-I", "-B", "-c", program, job],
            env={k: v for k, v in os.environ.items() if k.lower() == "systemroot"},
            timeout=8,
        )
    assert list(map(int, output.split())) == [worker_limits.CPU_SECONDS, worker_limits.MEMORY_BYTES]


def test_bad_imports_leave_the_working_revision_and_meter_untouched(monkeypatch, tmp_path):
    provider = AsyncMock()
    monkeypatch.setattr(inference, "configured", lambda: provider)
    app = create_app(tmp_path / "test.db")

    def wire(data):
        return "!WA:2!" + _printable(zlib.compress(data, wbits=-15))

    source = decode(RECIPES["druid"]())
    newer = encode(
        {
            **source,
            "d": {
                **source["d"],
                "internalVersion": PACK.schema_version + 1,
                "width": {},
                "xOffset": {},
            },
        }
    )
    with TestClient(app) as c:
        url = create(c)
        before = c.get(url).json()
        original = c.post(url + "/export", json={"base_revision": 0}).json()["paste"]
        for paste, reason in [
            ("!WA:2!$$$$", "Invalid"),
            ("!WA:2!" + "a" * 262144, "256 KiB"),
            (wire(bytes(MAX_BYTES + 1)), "2 MiB"),
            (wire(bytes([1]) + bytes([26]) * MAX_DEPTH + bytes([6])), "nesting"),
            (newer, "No compatible"),
            ("https://example.invalid/", "Paste"),
        ]:
            response = c.post("/sessions", json={"mode": "edit", "paste": paste})
            assert response.status_code == 422 and reason in response.json()["detail"]
        assert c.get(url).json() == before
        assert c.post(url + "/export", json={"base_revision": 0}).json()["paste"] == original
        provider.respond.assert_not_called()
        with closing(sqlite3.connect(tmp_path / "test.db")) as conn:
            assert not conn.execute("select * from charges").fetchall()
            assert conn.execute("select count(*) from sessions").fetchone() == (1,)


@pytest.mark.parametrize(
    "broken", [b"not json", b"{}", subprocess.TimeoutExpired("private", 1), OSError("private")]
)
def test_no_fallback_on_failure(app, monkeypatch, broken):
    def fail(_):
        if isinstance(broken, Exception):
            raise broken
        return broken

    monkeypatch.setattr(imports, "_run", fail)
    with TestClient(app) as c:
        url = create(c)
        before = c.get(url).json()
        raw = RECIPES["druid"]()
        for route, extra in [
            ("/inspect", {}),
            ("/sessions", {"mode": "edit"}),
            ("/rebuild", {"review_id": "a" * 64, "approved_paths": ["d.customText"]}),
        ]:
            response = c.post(route, json={"paste": raw, **extra})
            assert response.status_code == 503
            assert raw not in response.text and "private" not in response.text
        assert c.get(url).json() == before


def test_worker_capacity_does_not_block_sessions(monkeypatch, tmp_path):
    monkeypatch.setenv("AURAGOBLIN_IMPORT_WORKERS", "1")
    monkeypatch.setenv("AURAGOBLIN_AI", "0")
    started = Event()
    release = Event()

    def slow(_):
        started.set()
        assert release.wait(8)
        return b'{"error":"Invalid export."}'

    monkeypatch.setattr(imports, "_run", slow)
    with TestClient(create_app(tmp_path / "db")) as c, ThreadPoolExecutor(1) as pool:
        url = create(c)
        work = pool.submit(c.post, "/inspect", json={"paste": "test"})
        try:
            assert started.wait(5)
            r = c.post("/inspect", json={"paste": "test"})
            assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0
            assert c.post(url + "/export", json={"base_revision": 0}).status_code == 200
        finally:
            release.set()
        assert work.result().status_code == 422
        assert c.post("/inspect", json={"paste": "test"}).status_code == 422


def test_network_prefixes():
    assert network("::ffff:192.0.2.1") == network("192.0.2.88")
    assert network("192.0.2.1") != network("192.0.3.1")
    assert network("2001:db8:abcd:1::1") == network("2001:db8:abcd:1::ff")
    assert network("2001:db8:abcd:2::1") != network("2001:db8:abcd:1::ff")


def test_refill_and_bound(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(throttle, "MAX_KEYS", 3)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    bucket = Buckets(2, 30)
    assert [bucket.retry("a") for _ in range(3)] == [0, 0, 2]
    clock[0] += 1
    assert bucket.retry("a") == 1
    clock[0] += 1
    assert bucket.retry("a") == 0
    for key in "bcde":
        bucket.retry(key)
    assert len(bucket.entries) == 3


def test_shared_network_throttle(app, monkeypatch):
    monkeypatch.setenv("AURAGOBLIN_NETWORK_BURST", "2")
    monkeypatch.setenv("AURAGOBLIN_NETWORK_PER_MINUTE", "1")
    with TestClient(app, client=("192.0.2.1", 4000)) as c:
        create(c)
        c.cookies.clear()
        assert c.get("/compatibility").status_code == 200
        with TestClient(app, client=("192.0.2.45", 5000)) as other:
            r = other.get("/compatibility", headers={"X-Forwarded-For": "192.0.3.7"})
            assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
            assert other.get("/").status_code == 200
        with TestClient(app, client=("192.0.3.1", 6000)) as other:
            assert other.get("/compatibility").status_code == 200


def test_throttle_precedes_workers_and_spend(tmp_path, monkeypatch):
    class Spy:
        calls = 0

        async def respond(self, prompt):
            self.calls += 1
            raise AssertionError("unexpected call")

    spy = Spy()
    monkeypatch.setattr(inference, "configured", lambda: spy)
    for key in ("IMPORT", "TURN"):
        monkeypatch.setenv(f"AURAGOBLIN_{key}_BURST", "1")
        monkeypatch.setenv(f"AURAGOBLIN_{key}_PER_MINUTE", "1")
    db = tmp_path / "db"
    with TestClient(create_app(db)) as c:
        url = create(c)
        assert c.post("/inspect", json={"paste": "test"}).status_code == 429
        turn = {"turn_id": "one", "base_revision": 0, "text": "explain"}
        assert c.post(url + "/turns", json=turn).status_code == 200
        before = c.get(url).json()
        limited = c.post(url + "/turns", json={**turn, "turn_id": "two", "assisted": True})
        assert limited.status_code == 429 and "Retry-After" in limited.headers
        assert spy.calls == 0 and c.get(url).json() == before
        assert c.post(url + "/export", json={"base_revision": 0}).status_code == 200
        with closing(sqlite3.connect(db)) as conn:
            assert not conn.execute("select * from charges").fetchall()
            assert conn.execute("select turn_id from turns").fetchall() == [("one",)]


def test_body_limits(app):
    with TestClient(app) as c:
        url = create(c)
        assert c.post("/sessions", content=b"a" * (IMPORT_BODY + 1)).status_code == 413
        assert c.post(url + "/turns", content=b"a" * (SMALL_BODY + 1)).status_code == 413

    async def stream():
        messages = []
        chunks = iter(
            [
                {"type": "http.request", "body": b"x" * IMPORT_BODY, "more_body": True},
                {"type": "http.request", "body": b"x"},
            ]
        )

        async def receive():
            return next(chunks)

        async def send(item):
            messages.append(item)

        async def unexpected(*args):
            raise AssertionError("oversize stream reached the app")

        scope = {"type": "http", "path": "/inspect", "method": "POST", "headers": []}
        await Admission(unexpected)(scope, receive, send)
        assert messages[0]["status"] == 413

    asyncio.run(stream())
