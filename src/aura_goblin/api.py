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

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from pydantic_ai.exceptions import OutputRetriesExceeded
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    agent_tracing,
    borders,
    budget,
    catalogue,
    gamedata,
    icon_style,
    inference,
    monitoring,
    repair,
    resources,
    traces,
)
from .compatibility import PACK, Pack
from .conversion import ConvertRequest
from .design import Aura, Create, Edit, Extend, Resource, compile_design
from .diagnostics import MAX_FINDINGS, Report, client_checks
from .imports import ImportRunner, WorkerBusy, WorkerUnavailable
from .serialization import AuraError
from .spells import catalog, effect_names
from .spells import resolve as resolve_spell
from .throttle import Admission
from .validation import Digest, NodeId
from .workspace import Allowance, Decision, Input, Navigate, Revision, Start, Turn, View, Workspace

TTL = 86400
TURN_TIMEOUT = 45
COOKIE = "ag_owner"
log = logging.getLogger("uvicorn.error")


class SpellOption(BaseModel):
    key: str
    label: str
    player_class: str
    ranks: int
    effects: tuple[str, ...]


class Inspection(Input):
    paste: str = Field(min_length=1, max_length=262144)


class Rebuild(Inspection):
    review_id: Digest
    approved_paths: list[str] = Field(min_length=1, max_length=MAX_FINDINGS)


class Customize(Revision):
    catalogue_id: str
    selected_node: NodeId | None = None
    design: Edit | Extend | Create = Field(discriminator="type")


class Export(BaseModel):
    paste: str
    revision: int
    mode: Literal["new", "update"]
    warning: str
    instructions: str


class Store:
    def __init__(
        self, path: Path, assistant: inference.Assistant | None, *, local_development: bool = False
    ):
        self.assistant = assistant
        self.local_development = local_development
        self.limits = budget.Budget.from_env(path)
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
            db.executescript(traces.SCHEMA)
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
        view.langsmith = monitoring.destination() is not None
        view.langsmith_auto = view.langsmith and self.local_development
        view.feedback_turn = traces.latest(db, sid)
        view.flagged = traces.flagged(db, sid, view.feedback_turn)
        if self.assistant:
            return view.model_copy(update=self.limits.allowance(db, owner).model_dump())
        return view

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
            if state.choice(turn, text):
                # A one-click answer runs locally, without spending tokens.
                state.turn(turn)
                return self.view(db, owner, state, sid)
            snapshot = state.model_dump_json()
            # Drop old choices by assignment before deep-copying the trial. Their
            # immutable native-property maps cannot be pickled by deepcopy.
            draft = state.model_copy()
            draft.clear_choices()
            draft.select(turn.selected_node)
            if self.assistant is None:
                raise HTTPException(503, "DeepSeek is offline. Use local commands.")
            prompt = inference.context(draft, text)
            charge = self.limits.reserve(db, owner, sid)
            if charge is None:
                raise HTTPException(
                    429,
                    "Out of credits for another DeepSeek request. Daily limits reset at 00:00 UTC. Local commands still work.",
                )
            _, can_extend = self.limits.balance(db, owner, budget.day(), inference.FOLLOWUP)

        def current(db: sqlite3.Connection) -> bool:
            now = time.time()
            return (
                db.execute(
                    """SELECT 1 FROM flights JOIN sessions ON sessions.id=flights.session
                   WHERE session=? AND charge=? AND flights.expires>? AND sessions.expires>?
                   AND owner=? AND state=?""",
                    (sid, charge, now, now, owner, snapshot),
                ).fetchone()
                is not None
            )

        def reserve_followup() -> bool:
            with self.transaction() as db:
                return current(db) and self.limits.extend(db, owner, sid, charge)

        async def connected() -> bool:
            return not await request.is_disconnected()

        started = time.monotonic()
        attempt = repair.Attempt()
        completed = None
        view = None
        outcome = "unavailable"
        failure: Exception | None = None
        trace = traces.capture(turn, local=self.local_development)
        collector = agent_tracing.current.set(trace)
        token = inference.lookup_reservation.set(reserve_followup if can_extend else False)
        try:
            async with asyncio.timeout(TURN_TIMEOUT):
                candidate = await attempt.run(self.assistant, draft, prompt, connected)
                if not await connected():
                    raise repair.Outdated("This turn expired. Reload to continue.")
                completed = candidate
        except Exception as exc:
            # SDK errors can contain the full prompt, response or request headers.
            failure = exc
            if isinstance(exc, TimeoutError):
                outcome = "timeout"
            elif isinstance(exc, (AuraError, ValidationError, OutputRetriesExceeded)):
                outcome = "invalid"
        finally:
            agent_tracing.current.reset(collector)
            inference.lookup_reservation.reset(token)
            result = attempt.usage
            # Verify ownership, revision and flight, settle both requests and publish
            # the reviewed draft atomically. No write lock spans a provider call.
            with self.transaction() as db:
                active = current(db)
                self.limits.finish(db, charge, result)
                if not active:
                    outcome = "expired"
                elif completed is not None and isinstance(result, inference.Result):
                    outcome = result.reply.kind
                    db.execute(
                        "UPDATE sessions SET state=?,expires=? WHERE id=?",
                        (completed.model_dump_json(), time.time() + TTL, sid),
                    )
                traces.record(
                    db,
                    sid,
                    turn,
                    result=result,
                    outcome=outcome,
                    seconds=time.monotonic() - started,
                    repair=attempt.repaired,
                    trace=trace,
                )
                if active and completed is not None:
                    view = self.view(db, owner, completed, sid)
            log.info(
                "model=%s outcome=%s error=%s repair=%s seconds=%.2f tokens=%s usd=%s",
                inference.MODEL,
                outcome,
                type(failure).__name__ if failure else None,
                attempt.repaired,
                time.monotonic() - started,
                result.tokens if result else None,
                result.cost if result else None,
            )
        if not active or isinstance(failure, repair.Outdated):
            raise HTTPException(409, "This turn expired. Reload to continue.")
        if isinstance(failure, (AuraError, ValidationError)):
            raise failure
        if view is None:
            raise HTTPException(
                503,
                "DeepSeek could not answer. Retry or use local commands. Your icon is unchanged.",
            )
        return view


def create_app(path: Path | None = None, *, local_development: bool = False) -> FastAPI:
    store = Store(
        path or Path(os.getenv("AURAGOBLIN_DB", ".local/sessions.db")),
        inference.configured(),
        local_development=local_development,
    )

    imports = ImportRunner(int(os.getenv("AURAGOBLIN_IMPORT_WORKERS", "2")))

    async def cleanup() -> None:
        while True:
            await asyncio.sleep(900)
            await asyncio.to_thread(store.cleanup)

    async def deliver() -> None:
        while True:
            await asyncio.sleep(30)
            with suppress(OSError, sqlite3.Error, ValueError):
                await asyncio.to_thread(traces.flush, store.path)
                await asyncio.to_thread(monitoring.flush, store.path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        task = asyncio.create_task(cleanup())
        sender = asyncio.create_task(deliver())
        try:
            yield
        finally:
            for worker in (task, sender):
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker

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
                effects=effect_names(spell.key),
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
        # The only input to the factory is a trusted preset identifier.
        draft = Workspace.start(Start(mode="create", recipe=report.rebuild), separate=True)
        return save(draft, request, response)

    @app.post("/convert", status_code=201)
    def conversion(data: ConvertRequest, request: Request, response: Response) -> View:
        # The worker re-inspects this exact paste and checks the review id and every choice.
        result = imports.convert(data)
        checked = imports.check(result.paste)
        if not checked.normalized:
            raise AuraError("The converted copy failed inspection. Nothing was created.")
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

    @app.get("/sessions/{sid}/allowance")
    def allowance(sid: str, request: Request) -> Allowance:
        # Rechecking credit must not refresh session expiry or overwrite a draft.
        owner = request.cookies.get(COOKIE)
        with closing(sqlite3.connect(store.path, timeout=10)) as db:
            if (
                not owner
                or not db.execute(
                    "SELECT 1 FROM sessions WHERE id=? AND owner=? AND expires>?",
                    (sid, owner, time.time()),
                ).fetchone()
            ):
                raise HTTPException(404, "Session not found or expired.")
            return store.limits.allowance(db, owner) if store.assistant else Allowance()

    @app.post("/sessions/{sid}/turns")
    async def turns(sid: str, data: Turn, request: Request) -> View:
        if data.assisted:
            return await store.assisted(sid, request, data)
        return store.change(sid, request, data)

    @app.get("/catalogue/icon")
    def icon_schema() -> dict[str, object]:
        return {
            "id": catalogue.ID,
            "schema": catalogue.schema(),
            "glow_types": icon_style.TYPES,
            "glow_fields": icon_style.GlowStyle.model_json_schema()["properties"],
            "border": borders.read(borders.DEFAULT).model_dump(exclude_none=True),
            "load": catalogue.load_schema(),
            "displays": catalogue.displays(),
            "resource": resources.controls(),
            "slots": {i: catalogue.slot_label(i) for i in catalogue.equipment_slots()},
            "game_build": gamedata.current().build,
            "item_release": gamedata.current().release,
        }

    @app.get("/catalogue/game")
    def game_search(
        kind: gamedata.SearchKind, q: str = Query(min_length=1, max_length=80)
    ) -> dict[str, object]:
        db = gamedata.current()
        return {
            "build": db.build,
            "matches": [hit.record() for hit in db.search(kind, [q], limit=24)],
        }

    @app.post("/sessions/{sid}/customize")
    def customize(sid: str, data: Customize, request: Request) -> View:
        with store.session(sid, request) as (db, state):
            store.check_idle(db, sid)
            if (
                state.pending
                or data.base_revision != state.revision
                or data.catalogue_id != catalogue.ID
            ):
                raise HTTPException(409, "Reload the current draft before editing.")
            if isinstance(data.design, Create) != state.empty:
                raise HTTPException(409, "Choose an existing display or start a new draft.")
            if isinstance(data.design, Edit):
                state.select(data.design.target)
            elif isinstance(data.design, Extend) and data.selected_node:
                state.select(data.selected_node)
            state.clear_choices()
            spells: set[str] = set()
            members = [data.design] if isinstance(data.design, Edit) else data.design.icons
            for member in members:
                if not isinstance(member, Resource) and member.spell:
                    resolve_spell(member.spell)
                    spells.add(member.spell)
                if isinstance(member, Aura | Edit) and member.spells:
                    for key in member.spells:
                        resolve_spell(key)
                        spells.add(key)
            state.propose(compile_design(data.design, state.revision, spells, state.layout))
            return store.view(db, request.cookies[COOKIE], state, sid)

    @app.post("/sessions/{sid}/feedback")
    def feedback(sid: str, data: traces.Feedback, request: Request) -> View:
        with store.session(sid, request) as (db, state):
            if not traces.flag(db, sid, data):
                raise HTTPException(409, "This response is unavailable or already reported.")
            return store.view(db, request.cookies[COOKIE], state, sid)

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
                instructions=" ".join(
                    (
                        "Out of combat, open /fa, choose Import, paste and review the displays.",
                        *client_checks(state.document()),
                    )
                ),
            )

    @app.delete("/sessions/{sid}", status_code=204)
    def delete(sid: str, request: Request) -> Response:
        with store.session(sid, request, delete=True):
            return Response(status_code=204)

    app.mount("/", StaticFiles(directory=Path(__file__).with_name("static"), html=True))
    return app
