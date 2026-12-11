import logging
from contextlib import asynccontextmanager
from functools import lru_cache

import httpx
import ollama
import psycopg
from fastapi import FastAPI, HTTPException, Response
from langchain_core.exceptions import OutputParserException

from .answering import build_service
from .config import Settings
from .observability import Telemetry, configured_telemetry
from .schema import Answer, Query
from .storage import IndexUnavailable

logger = logging.getLogger("ruletrace")
disabled_telemetry = Telemetry()


@asynccontextmanager
async def lifespan(app: FastAPI):
    telemetry = configured_telemetry()
    app.state.telemetry = telemetry
    try:
        yield
    finally:
        telemetry.close()


app = FastAPI(
    title="RuleTrace",
    version="0.1.0",
    description="Demo local com dados fictícios.",
    lifespan=lifespan,
)


@lru_cache
def service():
    return build_service(Settings.local())


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=Answer)
def ask(query: Query, response: Response):
    try:
        with getattr(app.state, "telemetry", disabled_telemetry).trace("http", "ask") as trace:
            result = service().answer(query)
            if trace is not None:
                trace.record_answer(result)
                response.headers["X-RuleTrace-Trace-Id"] = str(trace.root.id)
            return result
    except (
        IndexUnavailable,
        psycopg.Error,
        httpx.HTTPError,
        ollama.ResponseError,
        ConnectionError,
        OutputParserException,
    ) as error:
        logger.warning("request_dependency_error type=%s", type(error).__name__)
        raise HTTPException(
            status_code=503, detail="Uma dependência local está indisponível."
        ) from error
