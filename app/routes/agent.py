"""Agent endpoints — generic /run plus the SignalDesk two-phase flow."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent.loop import TraceStep, run_agent
from app.bridge import pipeline
from app.bridge.pipeline import CommitResult, Draft, PipelineRun
from app.config import settings
from app.llm.client import build_llm_client
from app.llm.schemas import Usage
from app.tools import default_registry

logger = logging.getLogger("routes.agent")

router = APIRouter(prefix="/api/agent")


class RunRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    conversation_id: str | None = None


class RunResponse(BaseModel):
    response: str
    trace: list[TraceStep]
    usage: Usage
    iterations: int
    stopped_on: str


@router.post("/run", response_model=RunResponse)
def run(req: RunRequest) -> RunResponse:
    try:
        llm = build_llm_client()
    except Exception as e:
        logger.exception("failed to build LLM client")
        raise HTTPException(status_code=500, detail=f"LLM client init failed: {e}") from e

    registry = default_registry()
    try:
        result = run_agent(
            user_message=req.message,
            registry=registry,
            llm=llm,
            max_iters=settings.agent_max_iters,
            system_prompt=settings.agent_system_prompt,
        )
    except Exception as e:
        logger.exception("agent run failed")
        raise HTTPException(status_code=500, detail=f"agent run failed: {e}") from e

    return RunResponse(
        response=result.final_message,
        trace=result.trace,
        usage=result.usage,
        iterations=result.iterations,
        stopped_on=result.stopped_on,
    )


# --- SignalDesk two-phase endpoints ---------------------------------------

class ProcessMessagesRequest(BaseModel):
    top: int = Field(20, ge=1, le=50)


@router.post("/process-messages", response_model=PipelineRun)
def process_messages(req: ProcessMessagesRequest) -> PipelineRun:
    """Phase 1: draft (no writes). Returns drafts + observability metrics."""
    try:
        return pipeline.process_messages(top=req.top)
    except Exception as e:
        logger.exception("process_messages failed")
        raise HTTPException(status_code=500, detail=f"pipeline failed: {e}") from e


class CommitRequest(BaseModel):
    draft: Draft


@router.post("/commit", response_model=CommitResult)
def commit(req: CommitRequest) -> CommitResult:
    """Phase 2: execute one approved draft (Jira write + Teams reply)."""
    try:
        return pipeline.commit_draft(req.draft)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("commit failed")
        raise HTTPException(status_code=500, detail=f"commit failed: {e}") from e
