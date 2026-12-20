"""Paid requests require an explicit local pytest switch."""

import gzip
import json
import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def client_names(tmp_path_factory, pytestconfig):
    """Small isolated format-1 fixture. Never ship player data or require a game install in CI."""
    if (
        os.getenv("AURAGOBLIN_GAME_DATA")
        or pytestconfig.getoption("--m1-live")
        or pytestconfig.getoption("--hud-live")
    ):
        yield
        return
    path = tmp_path_factory.mktemp("client") / "fixture.json.gz"
    data = dict(
        format=1,
        build="synthetic",
        items={
            "diamond flask": ["Diamond Flask", [20130]],
            "shadowfang": ["Shadowfang", [1482]],
            "major healing potion": ["Major Healing Potion", [13446]],
            "major mana potion": ["Major Mana Potion", [13444]],
            "heavy runecloth bandage": ["Heavy Runecloth Bandage", [14530]],
            "superior healing potion": ["Superior Healing Potion", [3928, 288896]],
            "greater mana potion": ["Greater Mana Potion", [6149]],
            "heavy mageweave bandage": ["Heavy Mageweave Bandage", [8545]],
            "healthstone": ["Healthstone", [5509, 19008, 19009]],
            "greater healthstone": ["Greater Healthstone", [5510]],
        },
        spells={
            "forbearance": ["Forbearance", [25771]],
            "healthstone": ["Healthstone", [5720]],
            "recently bandaged": ["Recently Bandaged", [11196, 1305047]],
        },
        debuff_ids=[11196, 25771],
        spell_aura_secrecy={11196: "unmarked", 1305047: "unmarked", 25771: "unmarked"},
        spell_durations_ms={11196: 60000, 1305047: "indefinite", 25771: 60000},
    )
    path.write_bytes(gzip.compress(json.dumps(data).encode()))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("AURAGOBLIN_GAME_DATA", str(path))
        yield


@pytest.fixture(autouse=True)
def disable_external_telemetry(monkeypatch):
    for key in (
        "AURAGOBLIN_LANGSMITH_PROJECT",
        "LANGSMITH_API_KEY",
        "LANGSMITH_ENDPOINT",
        "AURAGOBLIN_OTLP_TRACES_URL",
    ):
        monkeypatch.delenv(key, raising=False)


def pytest_addoption(parser):
    parser.addoption(
        "--hud-live",
        action="store_true",
        help="Run the blank HUD comparisons through OpenRouter (20 turns, up to 40 requests)",
    )
    parser.addoption(
        "--m1-live",
        action="store_true",
        help="Run the synthetic M1 conversations through OpenRouter (up to $0.06 per run)",
    )
