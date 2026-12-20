"""Single-process HTTP admission control, before JSON validation or model billing."""

import asyncio
import math
import os
import time
from collections import OrderedDict
from ipaddress import IPv6Address, ip_address, ip_network
from threading import Lock

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

IMPORT_PATHS = {"/inspect", "/sessions", "/rebuild"}
IMPORT_BODY = 320 * 1024
SMALL_BODY = 8 * 1024
MAX_KEYS = 4096


def network(host: str) -> str:
    try:
        address = ip_address(host)
    except ValueError:
        return "unknown"
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(ip_network((address, 24 if address.version == 4 else 64), strict=False))


class Buckets:
    """Bounded token buckets with continuous refill and no persistent address logs."""

    def __init__(self, burst: int, per_minute: int):
        if burst < 1 or per_minute < 1:
            raise ValueError("Request limits must be positive.")
        self.capacity = burst
        self.rate = per_minute / 60
        self.entries: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self.lock = Lock()

    def retry(self, key: str) -> int:
        with self.lock:
            now = time.monotonic()
            tokens, last = self.entries.pop(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            wait = math.ceil((1 - tokens) / self.rate) if tokens < 1 else 0
            self.entries[key] = (tokens if wait else tokens - 1, now)
            if len(self.entries) > MAX_KEYS:
                self.entries.popitem(last=False)
            return wait


def bucket(name: str, burst: int, rate: int) -> Buckets:
    return Buckets(
        int(os.getenv(f"AURAGOBLIN_{name}_BURST", str(burst))),
        int(os.getenv(f"AURAGOBLIN_{name}_PER_MINUTE", str(rate))),
    )


class Admission:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.networks = bucket("NETWORK", 80, 240)
        self.clients = bucket("CLIENT", 40, 120)
        self.imports = bucket("IMPORT", 12, 30)
        self.turns = bucket("TURN", 12, 30)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"].rstrip("/")
        if (
            path not in IMPORT_PATHS
            and not path.startswith("/sessions/")
            and path not in ("/compatibility", "/catalogue/icon")
        ):
            await self.app(scope, receive, send)
            return
        peer = scope.get("client")
        host = peer[0] if peer else "unknown"
        prefix = network(host)
        post = scope["method"] == "POST"
        large = post and path in IMPORT_PATHS
        wait = self.networks.retry(prefix) or self.clients.retry(host)
        if not wait and large:
            wait = self.imports.retry(prefix)
        if not wait and post and path.endswith("/turns"):
            wait = self.turns.retry(prefix)
        if wait:
            await JSONResponse(
                {"detail": f"Too many requests. Retry in {wait} seconds."},
                429,
                headers={"Retry-After": str(wait)},
            )(scope, receive, send)
            return
        if not post:
            await self.app(scope, receive, send)
            return
        limit = IMPORT_BODY if large else SMALL_BODY
        too_large = JSONResponse({"detail": f"Request exceeds {limit // 1024} KiB."}, 413)
        for name, value in scope["headers"]:
            if name == b"content-length" and (
                not value.isdigit() or len(value) > 9 or int(value) > limit
            ):
                await too_large(scope, receive, send)
                return
        # Count the actual stream even when Content-Length is absent or inaccurate.
        body = bytearray()
        try:
            async with asyncio.timeout(10):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > limit:
                        await too_large(scope, receive, send)
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await JSONResponse({"detail": "Request body timed out."}, 408)(scope, receive, send)
            return

        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
