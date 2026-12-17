# -*- coding: utf-8 -*-
"""Loopback-only development preview; not a production ASGI entry point."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import logging
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .guided.accounts import account_claims, guided_accounts
from .guided.composition import GuidedState
from .guided.routes import create_guided_router
from .guided.worker import GuidedWorker
from .preview_agent import USER_TASK, run_preview_agent
from .session import Session, establish_session

ACCOUNTS = {"north-demo": "north", "south-demo": "south"}
GUIDED_ACCOUNTS = guided_accounts()
DEMO_PASSWORD = "demo-only"
COOKIE = "agenticx_preview_session"
MAX_AGE = 3600
MAX_SESSIONS = 128
RUN_LIMIT = 20
ASSETS = Path(__file__).with_name("preview_assets")
LOG = logging.getLogger(__name__)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


@dataclass
class PreviewRun:
    run_id: str
    owner: Session
    status: str = "QUEUED"
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
    )
    events: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None

    def visible_to(self, caller: Session) -> bool:
        return (
            self.owner.scope == caller.scope
            and self.owner.actor == caller.actor
        )

    def summary(self) -> dict:
        return {
            "id": self.run_id,
            "status": self.status,
            "created_at": self.created_at,
        }

    def view(self) -> dict:
        return {
            **self.summary(),
            "events": self.events,
            "result": self.result,
            "error": self.error,
            "tenant_id": self.owner.scope["tenant_id"],
        }


class PreviewState:
    def __init__(self) -> None:
        self.sessions: dict[str, tuple[float, Session]] = {}
        self.runs: dict[str, PreviewRun] = {}
        self.queue: asyncio.Queue[PreviewRun] = asyncio.Queue(maxsize=8)

    def login(self, token: str, credentials: Login) -> Session:
        account = GUIDED_ACCOUNTS.get(credentials.username)
        tenant = ACCOUNTS.get(credentials.username)
        valid_password = hmac.compare_digest(
            credentials.password.encode(),
            DEMO_PASSWORD.encode(),
        )
        if (account is None and tenant is None) or not valid_password:
            raise HTTPException(401, "invalid_credentials")
        now = time.monotonic()
        self.sessions = {k: v for k, v in self.sessions.items() if now < v[0]}
        if len(self.sessions) >= MAX_SESSIONS:
            self.sessions.pop(next(iter(self.sessions)))
        if account is not None:
            claims = account_claims(account)
        else:
            claims = {
                "deployment_id": "preview",
                "tenant_id": tenant,
                "workspace_id": f"{tenant}-ops",
                "actor_type": "human",
                "sub": credentials.username,
                "roles": ["MEMBER"],
            }
        session = establish_session(
            claims,
            verified=True,
            source="gateway",  # Claims are constructed here after demo login.
            session_id=uuid4().hex,
            expires_at=(
                datetime.now(timezone.utc) + timedelta(seconds=MAX_AGE)
            ).isoformat(),
        )
        self.sessions[token] = (now + MAX_AGE, session)
        return session

    def submit(self, owner: Session) -> PreviewRun:
        if self.queue.full():
            raise HTTPException(429, "preview_queue_full")
        owned = [run for run in self.runs.values() if run.visible_to(owner)]
        if len(owned) >= RUN_LIMIT:
            oldest = next(
                run for run in owned if run.status in {"SUCCEEDED", "FAILED"}
            )
            del self.runs[oldest.run_id]
        run = PreviewRun(run_id=uuid4().hex, owner=owner)
        self.runs[run.run_id] = run
        self.queue.put_nowait(run)
        return run

    async def worker(self) -> None:
        while True:
            run = await self.queue.get()
            try:
                run.status = "RUNNING"
                tenant_id = run.owner.scope["tenant_id"]
                with TemporaryDirectory(
                    prefix=f"agenticx-preview-{tenant_id}-",
                ) as root:
                    run.result = await asyncio.wait_for(
                        run_preview_agent(
                            tenant_id,
                            Path(root),
                            run.events.append,
                        ),
                        timeout=30,
                    )
                run.status = "SUCCEEDED"
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("Preview run %s failed", run.run_id)
                run.status, run.error = "FAILED", "preview_execution_failed"
            finally:
                self.queue.task_done()


def create_preview_app() -> FastAPI:
    state = PreviewState()
    guided = GuidedState()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await guided.pin_catalog()
        worker = asyncio.create_task(state.worker())
        guided_worker = GuidedWorker(guided)
        guided_loop = asyncio.create_task(guided_worker.run())
        try:
            yield
        finally:
            guided_worker.stop()
            worker.cancel()
            await asyncio.gather(
                worker,
                guided_loop,
                return_exceptions=True,
            )

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost"],
    )
    app.state.guided = guided

    @app.exception_handler(RequestValidationError)
    async def invalid_request(
        _request: Request,
        _error: RequestValidationError,
    ):
        return JSONResponse({"detail": "invalid_request"}, status_code=422)

    @app.middleware("http")
    async def browser_boundary(request: Request, call_next):
        # Same-site cookies and a custom header (no CORS) prevent HTML forms
        # and cross-origin scripts from mutating the local preview state.
        if (
            request.method not in {"GET", "HEAD"}
            and request.headers.get(
                "X-AgenticX-Preview",
            )
            != "1"
        ):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        return response

    def authenticate(request: Request) -> Session:
        token = request.cookies.get(COOKIE, "")
        entry = state.sessions.get(token)
        if entry is None or time.monotonic() >= entry[0]:
            state.sessions.pop(token, None)
            raise HTTPException(401, "login_required")
        return entry[1]

    app.include_router(create_guided_router(guided, authenticate))

    @app.get("/")
    async def index():
        return FileResponse(ASSETS / "index.html")

    @app.get("/guided")
    async def guided_page():
        return FileResponse(ASSETS / "guided.html")

    @app.get("/assets/{name}")
    async def asset(name: str):
        if name not in {
            "preview.css",
            "preview.js",
            "guided.css",
            "guided.js",
            "logo.svg",
        }:
            raise HTTPException(404, "not_found")
        return FileResponse(ASSETS / name)

    @app.get("/healthz")
    async def health():
        return {"status": "ok", "mode": "local-preview"}

    @app.post("/api/login")
    async def login(request: Request, response: Response, credentials: Login):
        token = secrets.token_urlsafe(32)
        session = state.login(token, credentials)
        state.sessions.pop(request.cookies.get(COOKIE, ""), None)
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="strict",
            max_age=MAX_AGE,
        )
        return session.browser_view()

    @app.post("/api/logout", status_code=204)
    async def logout(request: Request):
        state.sessions.pop(request.cookies.get(COOKIE, ""), None)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    @app.get("/api/me")
    async def me(request: Request):
        return authenticate(request).browser_view()

    @app.get("/api/runs")
    async def runs(request: Request):
        caller = authenticate(request)
        return {
            "scenario": USER_TASK,
            "runs": [
                run.summary()
                for run in reversed(state.runs.values())
                if run.visible_to(caller)
            ],
        }

    @app.post("/api/runs", status_code=202)
    async def submit(request: Request):
        caller = authenticate(request)
        if await request.body():
            raise HTTPException(400, "preview_takes_no_input")
        return state.submit(caller).summary()

    @app.get("/api/runs/{run_id}")
    async def detail(request: Request, run_id: str):
        caller = authenticate(request)
        run = state.runs.get(run_id)
        if run is None or not run.visible_to(caller):
            raise HTTPException(404, "run_not_found")
        return run.view()

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    uvicorn.run(create_preview_app(), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
