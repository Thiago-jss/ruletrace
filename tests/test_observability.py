import json
import threading
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from langsmith.utils import tracing_is_enabled

from ruletrace import api
from ruletrace import observability as obs
from ruletrace.answering import Answering
from ruletrace.schema import Draft, RetrievalHit
from ruletrace.storage import IndexUnavailable

QUERY = {"question": "private-question EVT-042", "as_of": "2026-06-03"}
HIT = RetrievalHit(
    chunk_id="private-chunk",
    rule_id="public",
    version="2.0",
    source="private-file.md",
    locator="private-locator",
    content="private-chunk-content",
)


def service(*, status="answered", storage_error=False, failure=False):
    def search(*args):
        if storage_error:
            raise IndexUnavailable("private-unsafe-exception")
        return "7" * 64, [HIT]

    def invoke(messages):
        assert not tracing_is_enabled()
        assert "private-chunk-content" in messages[1].content
        if failure:
            raise httpx.ReadTimeout("private-unsafe-exception")
        return Draft(status=status, answer="private-answer", citations=["E1"])

    model = SimpleNamespace(with_structured_output=lambda *a, **k: SimpleNamespace(invoke=invoke))
    instance = Answering(None, SimpleNamespace(search=search), model)
    return instance


def test_http_outcomes_and_actual_serialized_payload_are_sanitized(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "inherited-key")
    submitted = []

    def receive(request):
        assert request.headers["x-api-key"] == "test-only"
        assert request.url.path == "/runs"
        submitted.append(request.content)
        return httpx.Response(202)

    def factory():
        setup = obs.LangSmithExport("test-only", transport=httpx.MockTransport(receive))
        return obs.Telemetry(setup)

    monkeypatch.setattr(api, "configured_telemetry", factory, raising=False)
    with TestClient(api.app) as client:
        for subject, expected_http, reason in [
            (service(), 200, None),
            (service(status="insufficient_evidence"), 200, "model_abstained"),
            (service(storage_error=True), 503, None),
            (service(failure=True), 503, None),
        ]:
            monkeypatch.setattr(api, "service", lambda subject=subject: subject)
            reply = client.post("/ask", json=QUERY | {"question": "private-question general"})
            assert reply.status_code == expected_http
            if expected_http == 200:
                assert reply.json()["reason"] == reason

    assert submitted
    assert not any(b"private-" in body or b"test-only" in body for body in submitted)
    runs = [json.loads(item) for item in submitted]
    roots = [run for run in runs if run["parent_run_id"] is None]
    assert len(roots) == 4
    for root, expected_names in zip(
        roots,
        [
            ["retrieval", "generation", "citation_validation"],
            ["retrieval", "generation", "citation_validation"],
            ["retrieval"],
            ["retrieval", "generation"],
        ],
        strict=True,
    ):
        child_runs = [run for run in runs if run["parent_run_id"] == root["id"]]
        assert [run["name"] for run in child_runs] == expected_names
        assert all(run["trace_id"] == root["id"] for run in child_runs)
        assert all(run["dotted_order"].startswith(root["dotted_order"] + ".") for run in child_runs)
    metadata = [run["extra"]["metadata"] for run in roots]
    assert [item["outcome"] for item in metadata] == [
        "answered",
        "insufficient_evidence",
        "error",
        "error",
    ]
    assert metadata[1]["reason"] == "model_abstained"


def test_disabled_configuration_suppresses_inherited_trace_settings(monkeypatch):
    monkeypatch.delenv("RULETRACE_LANGSMITH_ENABLED", raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "global-test-key")
    monkeypatch.setenv("RULETRACE_LANGSMITH_API_KEY", "explicit-test-key")
    monkeypatch.setattr(api, "service", service)

    def unexpected_exporter(*args, **kwargs):
        raise AssertionError("Disabled telemetry must not construct an exporter")

    monkeypatch.setattr(obs, "LangSmithExport", unexpected_exporter)
    with TestClient(api.app) as client:
        assert client.post("/ask", json=QUERY | {"question": "private-no-trace"}).status_code == 200


def test_queue_does_not_block_requests_and_drops_when_full(caplog):
    started = threading.Event()
    release = threading.Event()
    observed = []

    def slow_failure(item):
        observed.append(item)
        started.set()
        assert release.wait(3)
        raise httpx.ReadTimeout("private-network-error")

    recorder = obs.Telemetry(slow_failure, capacity=1)
    try:
        with recorder.trace("http", "ask"):
            pass
        assert started.wait(2)
        with recorder.trace("http", "ask"):
            pass
        with recorder.trace("http", "ask"):
            pass
        assert "trace_dropped" in caplog.text
        assert len(observed) == 1
    finally:
        release.set()
        recorder.close()
    assert len(observed) == 2
    assert "trace_export_failed" in caplog.text
    assert "private-network-error" not in caplog.text
