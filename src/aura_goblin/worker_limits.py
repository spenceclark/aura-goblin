"""Apply hard per-import resource limits before reading the export from stdin."""

import os
import sys
from collections.abc import Generator
from contextlib import contextmanager
from importlib import import_module
from typing import Protocol, TypedDict, cast
from uuid import uuid4

CPU_SECONDS = 3
MEMORY_BYTES = 256 * 1024 * 1024
WALL_SECONDS = 8


# Narrow adapter for pywin32's native handles and nested job records.
class _Handle(Protocol):
    def Close(self) -> None: ...


class _Basic(TypedDict):
    LimitFlags: int
    PerProcessUserTimeLimit: int


class _Limits(TypedDict):
    BasicLimitInformation: _Basic
    ProcessMemoryLimit: int


class _Jobs(Protocol):
    JobObjectExtendedLimitInformation: int
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: int
    JOB_OBJECT_LIMIT_PROCESS_MEMORY: int
    JOB_OBJECT_LIMIT_PROCESS_TIME: int
    JOB_OBJECT_ASSIGN_PROCESS: int

    def CreateJobObject(self, attributes: None, name: str, /) -> _Handle: ...
    def OpenJobObject(self, access: int, inherit: bool, name: str, /) -> _Handle: ...
    def QueryInformationJobObject(self, job: _Handle, kind: int, /) -> _Limits: ...
    def SetInformationJobObject(self, job: _Handle, kind: int, limits: _Limits, /) -> None: ...
    def AssignProcessToJobObject(self, job: _Handle, process: int, /) -> None: ...


def _jobs() -> _Jobs:
    return cast(_Jobs, import_module("win32job"))


@contextmanager
def lifetime() -> Generator[str]:
    """The parent owns the final job handle, including when a venv launcher exits."""
    if sys.platform != "win32":
        yield "-"
        return
    jobs = _jobs()
    name = "AuraGoblin-" + uuid4().hex
    handle = jobs.CreateJobObject(None, name)
    try:
        kind = jobs.JobObjectExtendedLimitInformation
        limits = jobs.QueryInformationJobObject(handle, kind)
        basic = limits["BasicLimitInformation"]
        basic["LimitFlags"] = (
            jobs.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            | jobs.JOB_OBJECT_LIMIT_PROCESS_MEMORY
            | jobs.JOB_OBJECT_LIMIT_PROCESS_TIME
        )
        basic["PerProcessUserTimeLimit"] = CPU_SECONDS * 10_000_000
        limits["ProcessMemoryLimit"] = MEMORY_BYTES
        jobs.SetInformationJobObject(handle, kind, limits)
        yield name
    finally:
        handle.Close()


def restrict(name: str) -> None:
    if sys.platform == "win32":
        jobs = _jobs()
        handle = jobs.OpenJobObject(jobs.JOB_OBJECT_ASSIGN_PROCESS, False, name)
        try:
            # GetCurrentProcess pseudo-handle
            jobs.AssignProcessToJobObject(handle, -1)
        finally:
            handle.Close()
    else:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.environ.get("OPENROUTER_API_KEY"):
        raise RuntimeError("Worker environment was not isolated.")
