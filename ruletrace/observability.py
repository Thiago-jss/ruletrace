"""Bounded, metadata-only telemetry. Application data never reaches the exporter."""

import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter
from typing import Literal
from uuid import UUID

import httpx
from langsmith import tracing_context, uuid7

from .schema import Answer, Query

logger = logging.getLogger(__name__)
Origin = Literal["http", "mcp"]
Operation = Literal["ask", "ask_rule", "search_rules"]
Stage = Literal["registration_lookup", "retrieval", "generation", "citation_validation"]
Outcome = Literal["answered", "insufficient_evidence", "found", "no_evidence", "error"]
SAFE_REASONS = frozenset(
    {
        "ambiguous_registration",
        "tool_contract_rejected",
        "registration_not_found",
        "category_mismatch",
        "no_retrieved_evidence",
        "invalid_model_output",
        "model_abstained",
        "no_valid_citations",
    }
)


@dataclass
class Span:
    name: Operation | Stage
    id: UUID = field(default_factory=uuid7)
    start: datetime = field(default_factory=lambda: datetime.now(UTC))
    duration_ms: float = 0.0
    failed: bool = False

    @contextmanager
    def measure(self) -> Iterator[None]:
        started = perf_counter()
        try:
            yield
        except Exception:
            self.failed = True
            raise
        finally:
            self.duration_ms = round((perf_counter() - started) * 1000, 2)


@dataclass
class Trace:
    origin: Origin
    root: Span
    stages: list[Span] = field(default_factory=list)
    outcome: Outcome | None = None
    reason: str | None = None
    search: str | None = None
    chunking: str | None = None
    generation_id: str | None = None
    source_count: int | None = None
    citation_count: int | None = None

    def record_retrieval(self, query: Query, generation: str, count: int) -> None:
        self.search = query.search if query.search in ("hybrid", "lexical", "semantic") else None
        self.chunking = query.chunking if query.chunking in ("section", "window") else None
        self.generation_id = generation if re.fullmatch(r"[0-9a-f]{64}", generation) else None
        self.source_count = min(8, max(0, count))

    def record_answer(self, result: Answer) -> None:
        self.outcome = result.status
        self.reason = result.reason if result.reason in SAFE_REASONS else None
        self.citation_count = min(8, len(result.citations))

    def metadata(self) -> dict:
        return {
            key: value
            for key, value in {
                "origin": self.origin,
                "outcome": "error" if self.root.failed else self.outcome,
                "reason": self.reason,
                "search_mode": self.search,
                "chunking": self.chunking,
                "generation_id": self.generation_id,
                "source_count": self.source_count,
                "citation_count": self.citation_count,
            }.items()
            if value is not None
        }


current_trace: ContextVar[Trace | None] = ContextVar("ruletrace_trace", default=None)


@contextmanager
def stage(name: Stage) -> Iterator[None]:
    trace = current_trace.get()
    if trace is None:
        yield
        return
    span = Span(name)
    trace.stages.append(span)
    with span.measure():
        yield


class Telemetry:
    def __init__(self, send: Callable[[Trace], None] | None = None, *, capacity: int = 32):
        self._queue: Queue[Trace] = Queue(maxsize=capacity)
        self._closing = Event()
        self._stop = Event()
        self._worker: Thread | None = None
        if send is not None:
            self._worker = Thread(
                target=self._work, args=(send,), name="ruletrace-telemetry", daemon=True
            )
            self._worker.start()

    @contextmanager
    def trace(self, origin: Origin, operation: Operation) -> Iterator[Trace | None]:
        # Never let SDK environment flags enable automatic capture of LangChain inputs/outputs.
        with tracing_context(enabled=False, parent=False):
            trace = (
                Trace(origin, Span(operation))
                if self._worker and not self._closing.is_set()
                else None
            )
            token = current_trace.set(trace)
            try:
                if trace is None:
                    yield None
                else:
                    with trace.root.measure():
                        yield trace
            finally:
                current_trace.reset(token)
                if trace is not None and not self._closing.is_set():
                    try:
                        self._queue.put_nowait(trace)
                    except Full:
                        logger.warning("trace_dropped reason=queue_full trace_id=%s", trace.root.id)

    def _work(self, send: Callable[[Trace], None]) -> None:
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.05)
            except Empty:
                if self._closing.is_set():
                    return
                continue
            try:
                send(item)
            except httpx.HTTPStatusError as error:
                logger.warning(
                    "trace_export_failed status=%s trace_id=%s",
                    error.response.status_code,
                    item.root.id,
                )
            except httpx.TimeoutException:
                logger.warning("trace_export_failed reason=timeout trace_id=%s", item.root.id)
            except httpx.RequestError:
                logger.warning("trace_export_failed reason=transport trace_id=%s", item.root.id)
            except Exception:
                logger.warning("trace_export_failed reason=unexpected trace_id=%s", item.root.id)

    def close(self) -> None:
        self._closing.set()
        if self._worker is not None:
            self._worker.join(timeout=0.5)
            if self._worker.is_alive():
                self._stop.set()
                logger.warning("trace_dropped reason=shutdown_budget")


def _order(span: Span) -> str:
    return f"{span.start:%Y%m%dT%H%M%S%fZ}{span.id}"


class LangSmithExport:
    """Explicit REST payload; no SDK batching, inherited metadata, retries or redirects."""

    def __init__(
        self,
        key: str,
        *,
        workspace: UUID | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self._headers = {"x-api-key": key}
        if workspace is not None:
            self._headers["X-Tenant-Id"] = str(workspace)
        self._transport = transport

    def __call__(self, trace: Trace) -> None:
        root = trace.root
        root_order = _order(root)
        with httpx.Client(
            base_url="https://api.smith.langchain.com",
            headers=self._headers,
            timeout=httpx.Timeout(2.0),
            transport=self._transport,
            trust_env=False,
        ) as client:
            for span in (root, *trace.stages):
                parent = None if span is root else str(root.id)
                metadata = trace.metadata() if parent is None else {}
                with client.stream(
                    "POST",
                    "/api/v1/runs",
                    json={
                        "id": str(span.id),
                        "trace_id": str(root.id),
                        "parent_run_id": parent,
                        "dotted_order": root_order
                        if parent is None
                        else f"{root_order}.{_order(span)}",
                        "name": span.name,
                        "run_type": "chain",
                        "session_name": "ruletrace-lab",
                        "start_time": span.start.isoformat(),
                        "end_time": (
                            span.start + timedelta(milliseconds=span.duration_ms)
                        ).isoformat(),
                        "error": "operation_failed" if span.failed else None,
                        "inputs": {},
                        "outputs": {},
                        "extra": {"metadata": metadata | {"duration_ms": span.duration_ms}},
                    },
                ) as response:
                    response.raise_for_status()


def configured_telemetry() -> Telemetry:
    if os.getenv("RULETRACE_LANGSMITH_ENABLED") != "1":
        return Telemetry()
    key = os.getenv("RULETRACE_LANGSMITH_API_KEY", "").strip()
    if not key:
        logger.warning("trace_disabled reason=missing_key")
        return Telemetry()
    workspace_id = os.getenv("RULETRACE_LANGSMITH_WORKSPACE_ID", "").strip()
    try:
        workspace = UUID(workspace_id) if workspace_id else None
    except ValueError:
        logger.warning("trace_disabled reason=invalid_workspace_id")
        return Telemetry()
    return Telemetry(LangSmithExport(key=key, workspace=workspace))
