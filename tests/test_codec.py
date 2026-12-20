import math
import zlib
from pathlib import Path

import pytest

from aura_goblin.codec import MAX_PASTE, _printable, decode, encode
from aura_goblin.serialization import (
    MAX_BYTES,
    MAX_DEPTH,
    AuraError,
    deserialize,
    equal,
    serialize,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("shape", ["icon", "flat", "nested"])
def test_pinned_exporter_fixtures(shape: str) -> None:
    paste = (FIXTURES / f"{shape}.txt").read_text(encoding="ascii")
    table = decode(paste)
    payload = table["d"]["payload"]
    assert equal(
        payload,
        {
            1: True,
            2: False,
            7: "Flamme 火",
            "7": -12.5,
            "x": 2**40,
            "y": 1e-7,
            "z": -9000,
            "binaryFloat": math.pi,
        },
    )
    assert not equal(payload, {**payload, 1: 1})
    changed = encode(table)
    assert changed.startswith("!WA:2!")
    assert equal(decode(changed), table)


def test_extended_lengths_and_references() -> None:
    values = {i: f"item {i}" for i in range(300)}
    values.update({"later": values[299], "long": "x" * 70000, -1.5: -(2**40), 0: 0})
    assert equal(decode(encode(values)), values)


@pytest.mark.parametrize(
    "paste, message",
    [
        ("https://example.org", "Paste"),
        ("!WA:1!abc", "Re-export"),
        ("!FA:3!abc", "Paste"),
        ("!WA:2!", "length"),
        ("!WA:2!ab c", "character"),
        ("!WA:2!a)", "trailing bits"),
        ("!WA:2!aaaa", "complete compressed"),
        (" " * MAX_PASTE + "a", "256 KiB"),
        ("火" * MAX_PASTE, "256 KiB"),
    ],
)
def test_invalid_paste(paste: str, message: str) -> None:
    with pytest.raises(AuraError, check=lambda error: message in str(error)):
        decode(paste)


def test_deflate_limit_and_trailing_data() -> None:
    compressed = zlib.compress(bytes(MAX_BYTES + 1), wbits=-15)
    with pytest.raises(AuraError, check=lambda error: "2 MiB" in str(error)):
        decode("!WA:2!" + _printable(compressed))
    valid = zlib.compress(serialize({"m": "d"}), wbits=-15)
    for broken in (valid[:-1], valid + valid):
        with pytest.raises(AuraError, check=lambda error: "complete compressed" in str(error)):
            decode("!WA:2!" + _printable(broken))


@pytest.mark.parametrize(
    "data, message",
    [
        (bytes([3, 6]), "version"),
        (bytes([1, 6, 6]), "single"),
        (bytes([1, 26, 0]), "nil"),
        (bytes([1, 22, 96, 1]), "keys"),
        (bytes([1, 38, 3, 3, 3, 5]), "Duplicate"),
        (bytes([1, 26, 208, 1]), "string reference"),
        (bytes([1, 26, 232, 1]), "cyclic"),
        (bytes([1, 26, 18, 255]), "UTF-8"),
        (bytes([1, 26, 72, 1]), "Truncated"),
        (bytes([1, 26, 80, 1, 97]), "numeric"),
        (bytes([1, 152, 255, 255, 255]), "entry limit"),
        (bytes([1]) + bytes([26]) * MAX_DEPTH + bytes([6]), "nesting"),
    ],
)
def test_malformed_serialization(data: bytes, message: str) -> None:
    with pytest.raises(AuraError, check=lambda error: message in str(error)):
        deserialize(data)


def test_reject_lossy_exports() -> None:
    shared = {"x": True}
    for data in ({1: shared, 2: shared}, {True: 1}, {1: math.inf}, {1: 2**53}):
        with pytest.raises(AuraError):
            encode(data)


def test_display_limit_precedes_reading_the_children() -> None:
    # A single map entry "c" declares 100 children. No child bytes follow.
    with pytest.raises(AuraError, check=lambda error: "100 displays" in str(error)):
        deserialize(bytes([1, 22, 18, ord("c"), 160, 100]))
