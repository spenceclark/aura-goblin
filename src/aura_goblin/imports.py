"""Bounded single-use process runner for untrusted imports."""

import os
import subprocess
import sys
from threading import BoundedSemaphore

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .codec import MAX_PASTE
from .compatibility import PACK
from .conversion import ConvertRequest, Result
from .diagnostics import Report
from .serialization import AuraError
from .worker_limits import WALL_SECONDS, lifetime


class WorkerUnavailable(Exception):
    """A timeout, resource limit, startup failure or invalid child response."""


class WorkerBusy(Exception):
    """All import slots are occupied."""


class Checked(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    report: Report
    normalized: str | None = Field(max_length=65536)


class Rejected(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    error: str = Field(min_length=1, max_length=512)


RESPONSE = TypeAdapter(Checked | Rejected)
CONVERTED = TypeAdapter(Result | Rejected)


def _run(raw: bytes, *mode: str) -> bytes:
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    # On Windows, closing the job must precede draining pipes after a timeout.
    with lifetime() as job:
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-m", "aura_goblin.import_worker", job, *mode],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        try:
            output, _ = process.communicate(raw, timeout=WALL_SECONDS)
        except BaseException:
            process.kill()
            process.wait()
            raise
        if process.returncode or not output or len(output) > 512 * 1024:
            raise WorkerUnavailable
        return output


class ImportRunner:
    def __init__(self, workers: int = 2):
        if not 1 <= workers <= 16:
            raise ValueError("Import workers must be between 1 and 16.")
        self.slots = BoundedSemaphore(workers)

    def check(self, paste: str) -> Checked:
        try:
            raw = paste.encode()
        except UnicodeError:
            raise AuraError("Paste a UTF-8 export.") from None
        if len(raw) > MAX_PASTE:
            raise AuraError("Pasted export exceeds 256 KiB.")
        if not self.slots.acquire(blocking=False):
            raise WorkerBusy
        try:
            try:
                result = RESPONSE.validate_json(_run(raw))
            except Exception:
                # Includes OS-specific job failures, timeouts and malformed worker replies.
                raise WorkerUnavailable from None
            if isinstance(result, Rejected):
                raise AuraError(result.error)
            if result.report.pack_id != PACK.id or result.report.editable != bool(
                result.normalized
            ):
                raise WorkerUnavailable
            return result
        finally:
            self.slots.release()

    def convert(self, request: ConvertRequest) -> Result:
        """Run an approved conversion in a fresh limited child, like an inspection."""
        if not self.slots.acquire(blocking=False):
            raise WorkerBusy
        try:
            try:
                result = CONVERTED.validate_json(
                    _run(request.model_dump_json().encode(), "convert")
                )
            except Exception:
                raise WorkerUnavailable from None
            if isinstance(result, Rejected):
                raise AuraError(result.error)
            return result
        finally:
            self.slots.release()
