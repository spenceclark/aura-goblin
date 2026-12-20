"""Bounded LibSerialize v1/v2 reader and v1 writer for data-only Lua tables."""

import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

type Key = str | int | float
type Value = Key | bool | Table
type Table = Mapping[Key, Value]
type MutableTable = dict[Key, Value]

MAX_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 100_000
MAX_DEPTH = 64
MAX_DISPLAYS = 100
MAX_INTEGER = 2**53 - 1


def _numeric_string(raw: bytes) -> bool:
    mantissa, marker, exponent = raw.lower().partition(b"e")
    if marker:
        if exponent.startswith((b"+", b"-")):
            exponent = exponent[1:]
        if not exponent.isdigit():
            return False
    whole, _, fraction = mantissa.partition(b".")
    return whole.isdigit() and (not fraction or fraction.isdigit())


class AuraError(ValueError):
    """A diagnostic safe to display without including the pasted data."""


def _number(value: int | float) -> int | float:
    if isinstance(value, int):
        if abs(value) > MAX_INTEGER:
            raise AuraError("Integer is outside Lua's exact range.")
    elif not math.isfinite(value):
        raise AuraError("Non-finite numbers are unsupported.")
    return value


@dataclass
class _Reader:
    data: bytes
    offset: int = 0
    entries: int = 0
    strings: list[str] = field(default_factory=list[str])

    def take(self, size: int) -> bytes:
        start = self.offset
        self.offset += size
        if self.offset > len(self.data):
            raise AuraError("Truncated value. Paste the complete export.")
        return self.data[start : self.offset]

    def uint(self, width: int = 1) -> int:
        return int.from_bytes(self.take(width), "big")

    def string(self, size: int) -> str:
        try:
            value = self.take(size).decode()
        except UnicodeDecodeError:
            raise AuraError("Only UTF-8 strings are supported.") from None
        if size > 2:
            self.strings.append(value)
        return value

    def table(self, depth: int, array: int, pairs: int, *, children: bool) -> Table:
        # Reject an oversized display list before materializing any child records.
        if children and array + pairs >= MAX_DISPLAYS:
            raise AuraError(f"An export may contain at most {MAX_DISPLAYS} displays.")
        self.entries += array + pairs
        if depth >= MAX_DEPTH or self.entries > MAX_ENTRIES:
            raise AuraError("Table nesting or entry limit exceeded.")
        result: MutableTable = {}
        for index in range(1, array + 1):
            result[index] = self.read(depth + 1)
        for _ in range(pairs):
            key = self.read(depth + 1)
            if isinstance(key, bool) or not isinstance(key, str | int | float):
                raise AuraError("Only numeric and string table keys are supported.")
            if key in result:
                raise AuraError("Duplicate table key.")
            result[key] = self.read(depth + 1, children=depth == 0 and key == "c")
        return MappingProxyType(result)

    def read(self, depth: int = 0, *, children: bool = False) -> Value:
        tag = self.uint()
        if tag & 1:
            return tag >> 1
        if tag & 2:
            # Four embedded count bits. Mixed tables split them into two counts.
            count, kind = tag >> 4, (tag >> 2) & 3
            if kind == 0:
                return self.string(count)
            if kind == 1:
                return self.table(depth, 0, count, children=children)
            if kind == 2:
                return self.table(depth, count, 0, children=children)
            return self.table(depth, (count & 3) + 1, (count >> 2) + 1, children=children)
        if tag & 4:
            magnitude = (self.uint() << 4) | (tag >> 4)
            return -magnitude if tag & 8 else magnitude

        kind = tag >> 3
        if kind == 0:
            raise AuraError("Explicit nil values are unsupported.")
        if kind <= 8:
            magnitude = self.uint((2, 3, 4, 7)[(kind - 1) // 2])
            return _number(magnitude if kind % 2 else -magnitude)
        if kind == 9:
            return _number(struct.unpack(">d", self.take(8))[0])
        if kind in (10, 11):
            raw = self.take(self.uint())
            if not _numeric_string(raw):
                raise AuraError("Invalid numeric string.")
            return _number(float(raw) * (1 if kind == 10 else -1))
        if kind <= 13:
            return kind == 12

        # The remaining types occur in triples with 1, 2 or 3 byte lengths.
        family, width_index = divmod(kind - 14, 3)
        width = width_index + 1
        count = self.uint(width)
        match family:
            case 0:
                return self.string(count)
            case 1:
                return self.table(depth, 0, count, children=children)
            case 2:
                return self.table(depth, count, 0, children=children)
            case 3:
                return self.table(depth, count, self.uint(width), children=children)
            case 4:
                if not 1 <= count <= len(self.strings):
                    raise AuraError("Invalid string reference.")
                return self.strings[count - 1]
            case _:
                raise AuraError("Shared or cyclic tables are unsupported.")


def deserialize(data: bytes) -> Table:
    if len(data) > MAX_BYTES:
        raise AuraError("Inflated export exceeds 2 MiB.")
    reader = _Reader(data)
    if reader.uint() not in (1, 2):
        raise AuraError("Unsupported LibSerialize version.")
    result = reader.read()
    if reader.offset != len(data) or not isinstance(result, Mapping):
        raise AuraError("Expected a single serialized table.")
    return result


@dataclass
class _Writer:
    output: bytearray = field(default_factory=lambda: bytearray([1]))
    strings: dict[str, int] = field(default_factory=dict[str, int])
    tables: set[int] = field(default_factory=set[int])
    entries: int = 0

    def header(self, kind: int, count: int) -> None:
        width = max(1, (count.bit_length() + 7) // 8)
        self.output.append((kind + width - 1) << 3)
        self.output.extend(count.to_bytes(width, "big"))

    def write(self, value: Value, depth: int = 0) -> None:
        if isinstance(value, bool):
            self.output.append((12 if value else 13) << 3)
        elif isinstance(value, int):
            _number(value)
            if 0 <= value < 128:
                self.output.append(2 * value + 1)
            else:
                width = next(w for w in (2, 3, 4, 7) if abs(value) < 1 << (8 * w))
                kind = {2: 1, 3: 3, 4: 5, 7: 7}[width] + int(value < 0)
                self.output.append(kind << 3)
                self.output.extend(abs(value).to_bytes(width, "big"))
        elif isinstance(value, float):
            self.output.append(9 << 3)
            self.output.extend(struct.pack(">d", _number(value)))
        elif isinstance(value, str):
            if value in self.strings:
                self.header(26, self.strings[value])
                return
            raw = value.encode()
            if len(raw) > MAX_BYTES:
                raise AuraError("String exceeds 2 MiB.")
            if len(raw) > 2:
                self.strings[value] = len(self.strings) + 1
            self.header(14, len(raw))
            self.output.extend(raw)
        else:
            if id(value) in self.tables:
                raise AuraError("Shared or cyclic tables are unsupported.")
            self.tables.add(id(value))
            self.entries += len(value)
            if depth >= MAX_DEPTH or self.entries > MAX_ENTRIES:
                raise AuraError("Table nesting or entry limit exceeded.")
            # A map can express sparse, sequential and mixed tables without coercion.
            self.header(17, len(value))
            for key, child in value.items():
                if isinstance(key, bool):
                    raise AuraError("Boolean table keys are unsupported.")
                self.write(key, depth + 1)
                self.write(child, depth + 1)
        if len(self.output) > MAX_BYTES:
            raise AuraError("Serialized export exceeds 2 MiB.")


def serialize(table: Table) -> bytes:
    writer = _Writer()
    writer.write(table)
    return bytes(writer.output)


def equal(left: Value, right: Value) -> bool:
    """Python equates True with 1, but a Lua boolean is never a number."""
    if isinstance(left, Mapping):
        return (
            isinstance(right, Mapping)
            and left.keys() == right.keys()
            and all(equal(child, right[key]) for key, child in left.items())
        )
    return type(left) is type(right) and left == right
