"""Printable v2 transport. This layer checks fidelity, not in-game eligibility."""

import zlib

from .serialization import MAX_BYTES, AuraError, Table, deserialize, equal, serialize

MAX_PASTE = 256 * 1024
ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789()"
_DIGITS = {symbol: i for i, symbol in enumerate(ALPHABET)}


def _printable(data: bytes) -> str:
    # LibDeflate writes six-bit digits least significant first, without padding.
    digits: list[str] = []
    bits = pending = 0
    for byte in data:
        pending |= byte << bits
        bits += 8
        while bits >= 6:
            digits.append(ALPHABET[pending & 63])
            pending >>= 6
            bits -= 6
    if bits:
        digits.append(ALPHABET[pending])
    return "".join(digits)


def _compressed(payload: str) -> bytes:
    if not payload or len(payload) % 4 == 1:
        raise AuraError("Invalid length. Paste the complete export.")
    data = bytearray()
    bits = pending = 0
    for symbol in payload:
        digit = _DIGITS.get(symbol)
        if digit is None:
            raise AuraError("Invalid character inside the export.")
        pending |= digit << bits
        bits += 6
        if bits >= 8:
            data.append(pending & 255)
            pending >>= 8
            bits -= 8
    if pending:
        raise AuraError("Invalid trailing bits in the export.")
    return bytes(data)


def decode(paste: str) -> Table:
    if len(paste) > MAX_PASTE or len(paste.encode(errors="replace")) > MAX_PASTE:
        raise AuraError("Pasted export exceeds 256 KiB.")
    source = paste.strip()
    if not source.startswith(("!WA:2!", "!FA:2!")):
        raise AuraError(
            "Paste a !WA:2! or !FA:2! string. Re-export older auras in a compatible addon."
        )
    stream = zlib.decompressobj(wbits=-15)
    try:
        data = stream.decompress(_compressed(source[6:]), MAX_BYTES + 1)
    except zlib.error:
        raise AuraError("Damaged compressed data. Paste a fresh export.") from None
    if len(data) > MAX_BYTES:
        raise AuraError("Inflated export exceeds 2 MiB.")
    if not stream.eof or stream.unused_data:
        raise AuraError("Expected one complete compressed stream.")
    return deserialize(data)


def encode(table: Table) -> str:
    compressed = zlib.compress(serialize(table), level=9, wbits=-15)
    result = "!WA:2!" + _printable(compressed)
    if not equal(table, decode(result)):
        raise AuraError("The export changed during round-trip verification.")
    return result
