"""Local single-host service. Start with uv run uvicorn aura_goblin.api:create_app --factory."""

import asyncio
import logging
import os
import secrets
import sqlite3
import time
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, closing, contextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import budget, inference
from .compatibility import PACK, Pack
from .conversion import ConvertRequest
from .diagnostics import MAX_FINDINGS, Report
from .editing import Proposal
from .imports import ImportRunner, WorkerBusy, WorkerUnavailable
from .serialization import AuraError
from .spells import catalog
from .throttle import Admission
from .workspace import Decision, Input, Message, Navigate, Revision, Start, Turn, View, Workspace

TTL = 86400
TURN_TIMEOUT = 45
COOKIE = "ag_owner"
log = logging.getLogger("uvicorn.error")


class SpellOption(BaseModel):
    key: str
    label: str
    player_class: str
    ranks: int


class Inspection(Input):
    paste: str = Field(min_length=1, max_length=262144)


class Rebuild(Inspection):
    review_id: str = Field(pattern="^[a-f0-9]{64}$")
    approved_paths: list[str] = Field(min_length=1, max_length=MAX_FINDINGS)


class Export(BaseModel):
    paste: str
    revision: int
    mode: Literal["new", "update"]
    warning: str
    instructions: str


class Store:
    def __init__(self, path: Path, assistant: inference.Assistant | None):
        self.assistant = assistant
        self.limits = budget.Budget.from_env()
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL,
                    state TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS expiry ON sessions(expires);
                CREATE TABLE IF NOT EXISTS turns (
                    session TEXT REFERENCES sessions(id) ON DELETE CASCADE,
                    turn_id TEXT, PRIMARY KEY(session,turn_id)
                );
            """)
            db.executescript(budget.SCHEMA)
        self.cleanup()

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def cleanup(self) -> None:
        with self.transaction() as db:
            db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
            db.execute("DELETE FROM charges WHERE day<?", (budget.day() - 1,))

    def view(self, db: sqlite3.Connection, owner: str, state: Workspace, sid: str) -> View:
        view = state.view(sid)
        return self.limits.annotate(db, owner, view) if self.assistant else view

    def create(self, owner: str, state: Workspace) -> View:
        sid = secrets.token_urlsafe(24)
        with self.transaction() as db:
            db.execute(
                "INSERT INTO sessions VALUES (?,?,?,?)",
                (sid, owner, time.time() + TTL, state.model_dump_json()),
            )
            return self.view(db, owner, state, sid)

    @contextmanager
    def session(
        self, sid: str, request: Request, *, delete: bool = False
    ) -> Generator[tuple[sqlite3.Connection, Workspace]]:
        with self.transaction() as db:
            row = db.execute(
                "SELECT state FROM sessions WHERE id=? AND owner=? AND expires>?",
                (sid, request.cookies.get(COOKIE), time.time()),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Session not found or expired.")
            state = Workspace.model_validate_json(row[0])
            yield db, state
            if delete:
                db.execute("DELETE FROM sessions WHERE id=?", (sid,))
            else:
                db.execute(
                    "UPDATE sessions SET state=?,expires=? WHERE id=?",
                    (state.model_dump_json(), time.time() + TTL, sid),
                )

    def check_idle(self, db: sqlite3.Connection, sid: str) -> None:
        if db.execute(
            "SELECT 1 FROM flights WHERE session=? AND expires>?", (sid, time.time())
        ).fetchone():
            raise HTTPException(409, "DeepSeek is still working. Wait and reload.")

    def change(self, sid: str, request: Request, action: Turn | Decision | Navigate) -> View:
        with self.session(sid, request) as (db, state):
            self.check_idle(db, sid)
            if isinstance(action, Turn):
                inserted = db.execute(
                    "INSERT OR IGNORE INTO turns VALUES (?,?)", (sid, action.turn_id)
                )
                if not inserted.rowcount:
                    return self.view(db, request.cookies[COOKIE], state, sid)
            if action.base_revision != state.revision:
                raise HTTPException(409, "This icon changed in another tab. Reload to see it.")
            if isinstance(action, Turn):
                state.turn(action)
            elif isinstance(action, Decision):
                state.decide(action)
            else:
                state.navigate(action)
            return self.view(db, request.cookies[COOKIE], state, sid)

    async def assisted(self, sid: str, request: Request, turn: Turn) -> View:
        with self.session(sid, request) as (db, state):
            owner = request.cookies[COOKIE]
            self.check_idle(db, sid)
            if not db.execute(
                "INSERT OR IGNORE INTO turns VALUES (?,?)", (sid, turn.turn_id)
            ).rowcount:
                return self.view(db, owner, state, sid)
            if turn.base_revision != state.revision:
                raise HTTPException(409, "Reload to see the current revision.")
            text = state.validate_turn(turn)
            if any(answer.label == text for answer in state.answers):
                # A one-click answer runs locally, without spending tokens.
                state.turn(turn)
                return self.view(db, owner, state, sid)
            state.answers = []
            state.select(turn.selected_node)
            if self.assistant is None:
                raise HTTPException(503, "DeepSeek is offline. Use local commands.")
            prompt = inference.context(state, text)
            charge = self.limits.reserve(db, owner, sid)
            if charge is None:
                raise HTTPException(
                    429, "Insufficient allowance. Resets at 00:00 UTC. Use local commands."
                )

        # No SQLite transaction is held while waiting for the provider.
        started = time.monotonic()
        result = None
        disconnected = False
        outcome = "unavailable"
        try:
            async with asyncio.timeout(TURN_TIMEOUT):
                result = await self.assistant.respond(prompt)
                outcome = result.reply.kind
            disconnected = await request.is_disconnected()
        except Exception as exc:
            # SDK errors can contain the full prompt, response or request headers.
            outcome = type(exc).__name__
        finally:
            with self.transaction() as db:
                active = db.execute(
                    "SELECT 1 FROM flights WHERE session=? AND charge=?", (sid, charge)
                ).fetchone()
                self.limits.finish(db, charge, result)
            log.info(
                "model=%s outcome=%s seconds=%.2f tokens=%s usd=%s",
                inference.MODEL,
                outcome,
                time.monotonic() - started,
                result.tokens if result else None,
                result.cost if result else None,
            )
        if not active or disconnected:
            raise HTTPException(409, "This turn expired. Reload to continue.")
        if result is None:
            raise HTTPException(
                503,
                "DeepSeek could not answer. Retry or use local commands. Your icon is unchanged.",
            )
        with self.session(sid, request) as (db, state):
            self.check_idle(db, sid)
            if state.revision != turn.base_revision or state.pending:
                raise HTTPException(409, "The draft changed. Reload to continue.")
            reply = inference.clarify(state, text, result.reply)
            state.messages.append(Message(role="user", text=text))
            if isinstance(reply, inference.Propose):
                if reply.base_revision != state.revision:
                    raise HTTPException(409, "DeepSeek returned an outdated proposal. Retry.")
                state.propose(
                    Proposal(base_revision=reply.base_revision, operations=tuple(reply.operations))
                )
            elif isinstance(reply, inference.Ask):
                state.say(reply.question)
            else:
                state.say(reply.answer)
            state.ai_history = (state.ai_history + state.messages[-2:])[-4:]
            return self.view(db, owner, state, sid)


def create_app(path: Path | None = None) -> FastAPI:
    store = Store(
        path or Path(os.getenv("AURAGOBLIN_DB", ".local/sessions.db")), inference.configured()
    )

    imports = ImportRunner(int(os.getenv("AURAGOBLIN_IMPORT_WORKERS", "2")))

    async def cleanup() -> None:
        while True:
            await asyncio.sleep(900)
            await asyncio.to_thread(store.cleanup)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        task = asyncio.create_task(cleanup())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="AuraGoblin", lifespan=lifespan)
    app.add_middleware(Admission)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )

    @app.exception_handler(WorkerBusy)
    async def busy(_: Request, error: WorkerBusy) -> JSONResponse:
        return JSONResponse(
            {"detail": "Import workers are busy. Retry in 2 seconds."},
            503,
            headers={"Retry-After": "2"},
        )

    @app.exception_handler(WorkerUnavailable)
    async def unavailable(_: Request, error: WorkerUnavailable) -> JSONResponse:
        return JSONResponse(
            {
                "detail": "Import check failed or exceeded a resource limit. Your draft is unchanged."
            },
            503,
        )

    @app.exception_handler(AuraError)
    async def invalid(_: Request, error: AuraError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def malformed(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            {"detail": "Check the request fields and limits. Paste one export up to 256 KiB."},
            status_code=422,
        )

    @app.get("/compatibility")
    def compatibility() -> Pack:
        return PACK

    @app.get("/spells")
    def spell_list() -> list[SpellOption]:
        # Pinned catalog data only. The player picks; the model never supplies spell IDs.
        return [
            SpellOption(
                key=spell.key,
                label=spell.label,
                player_class=spell.player_class,
                ranks=len(spell.ids),
            )
            for spell in catalog().spells
        ]

    @app.post("/inspect")
    def inspection(data: Inspection) -> Report:
        return imports.check(data.paste).report

    @app.post("/rebuild", status_code=201)
    def rebuild(data: Rebuild, request: Request, response: Response) -> View:
        report = imports.check(data.paste).report
        if (
            not report.rebuild
            or report.review_id != data.review_id
            or sorted(data.approved_paths) != sorted(f.path for f in report.findings)
        ):
            raise HTTPException(
                409, "Review this exact import and approve each omission before creating a copy."
            )
        # The only input to the factory is a trusted recipe identifier.
        draft = Workspace.start(Start(mode="create", recipe=report.rebuild), separate=True)
        return save(draft, request, response)

    @app.post("/convert", status_code=201)
    def conversion(data: ConvertRequest, request: Request, response: Response) -> View:
        # The worker re-inspects this exact paste and checks the review id and every choice.
        result = imports.convert(data)
        checked = imports.check(result.paste)
        if not checked.normalized:
            raise AuraError("The converted group failed inspection. Nothing was created.")
        draft = Workspace.start(Start(mode="edit", paste=checked.normalized))
        draft.converted = True
        draft.omitted, draft.rebuilt = list(result.omitted), list(result.rebuilt)
        draft.say(
            f"Converted copy: {len(result.rebuilt)} rebuilt and {len(result.omitted)} omitted"
            " display(s). Your original stays unchanged."
        )
        return save(draft, request, response)

    @app.post("/sessions", status_code=201, response_model=View)
    def start(data: Start, request: Request, response: Response) -> View | JSONResponse:
        if data.mode == "edit":
            if not data.paste or data.recipe is not None:
                raise AuraError("Paste one icon or group to edit.")
            checked = imports.check(data.paste)
            if not checked.normalized:
                return JSONResponse(
                    {"detail": checked.report.summary, "inspection": checked.report.model_dump()},
                    422,
                )
            draft = Workspace.start(Start(mode="edit", paste=checked.normalized))
            draft.original_paste = data.paste
            return save(draft, request, response)
        return save(Workspace.start(data), request, response)

    def save(draft: Workspace, request: Request, response: Response) -> View:
        owner = request.cookies.get(COOKIE) or secrets.token_urlsafe(32)
        view = store.create(owner, draft)
        response.set_cookie(
            COOKIE, owner, httponly=True, samesite="strict", secure=request.url.scheme == "https"
        )
        return view

    @app.get("/sessions/{sid}")
    def get(sid: str, request: Request) -> View:
        with store.session(sid, request) as (db, state):
            return store.view(db, request.cookies[COOKIE], state, sid)

    @app.post("/sessions/{sid}/turns")
    async def turns(sid: str, data: Turn, request: Request) -> View:
        if data.assisted:
            return await store.assisted(sid, request, data)
        return store.change(sid, request, data)

    @app.post("/sessions/{sid}/decisions")
    def decisions(sid: str, data: Decision, request: Request) -> View:
        return store.change(sid, request, data)

    @app.post("/sessions/{sid}/history")
    def history(sid: str, data: Navigate, request: Request) -> View:
        return store.change(sid, request, data)

    @app.post("/sessions/{sid}/export")
    def export(sid: str, data: Revision, request: Request) -> Export:
        with store.session(sid, request) as (_, state):
            if data.base_revision != state.revision:
                raise HTTPException(409, "Reload before exporting this revision.")
            update = state.mode == "edit" and not state.converted and not state.separate()
            return Export(
                paste=state.export_paste(),
                revision=state.revision,
                mode="update" if update else "new",
                warning="Back up your original before updating."
                if update
                else "This is a separate copy. Your original stays unchanged."
                if state.mode == "edit"
                else "Review the new icon before importing.",
                instructions="Out of combat, open /fa, choose Import, paste and review the icon.",
            )

    @app.delete("/sessions/{sid}", status_code=204)
    def delete(sid: str, request: Request) -> Response:
        with store.session(sid, request, delete=True):
            return Response(status_code=204)

    app.mount("/", StaticFiles(directory=Path(__file__).with_name("static"), html=True))
    return app
