"""FastAPI entrypoint. Wires routes, CORS, JSON logging, and HTTP lifespan."""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.http.clients import close_clients, open_clients
from app.routes import agent, health


def _configure_logging() -> None:
    # Keep it simple — one stream handler, structured messages happen in-module.
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)s %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    )
    root.addHandler(handler)
    root.setLevel(settings.log_level)


_configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Open shared httpx clients on startup; close them on shutdown.

    Keeping connection pools warm across requests is the production
    default. Opening them here (rather than at import time) means a test
    harness or a CLI script can build the FastAPI app without spinning
    up real network sockets.
    """
    open_clients()
    try:
        yield
    finally:
        close_clients()


app = FastAPI(
    title="SignalDesk",
    version="0.1.0",
    description="SignalDesk \u2014 chat-channel-to-ticket triage workspace with human-in-the-loop review.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(agent.router)
