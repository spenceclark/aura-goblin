"""Shared scalar types for stored data and untrusted requests."""

from typing import Annotated

from pydantic import AfterValidator, Field


def digits(value: str, length: int) -> bool:
    return len(value) <= length and value.isascii() and value.isdecimal()


def _node(value: str) -> str:
    number = value.removeprefix("node_")
    if value != "root" and (number == value or not digits(number, 3) or number.startswith("0")):
        raise ValueError("Expected root or a display ID.")
    return value


def _key(value: str) -> str:
    parts = value.split("/")
    prefix = parts[0]
    if not (
        2 <= len(parts) <= 3
        and all(parts)
        and prefix.isascii()
        and prefix.isalpha()
        and prefix.islower()
    ):
        raise ValueError("Expected a catalog key or exact spell ID.")
    return value


def _digest(value: str) -> str:
    if any(c not in "0123456789abcdef" for c in value):
        raise ValueError("Expected a lowercase SHA-256 digest.")
    return value


def _turn(value: str) -> str:
    if not value.isascii() or not all(c.isalnum() or c in "_-" for c in value):
        raise ValueError("Invalid turn ID.")
    return value


NodeId = Annotated[str, AfterValidator(_node)]
SpellKey = Annotated[str, Field(min_length=3, max_length=120), AfterValidator(_key)]
Digest = Annotated[str, Field(min_length=64, max_length=64), AfterValidator(_digest)]
TurnId = Annotated[str, Field(min_length=1, max_length=80), AfterValidator(_turn)]
