import importlib
import urllib.request
from io import BytesIO
from types import SimpleNamespace

import pytest


@pytest.fixture
def demo(monkeypatch):
    urlopen = urllib.request.urlopen

    def unexpected_network(*args, **kwargs):
        pytest.fail("importing the demo must not call the network")

    with monkeypatch.context() as patch:
        patch.setattr(urllib.request, "urlopen", unexpected_network)
        module = importlib.import_module("scripts.demo")
    monkeypatch.setattr(module, "urlopen", urlopen)
    return module


def test_demo_retries_readiness_without_replaying_the_post(demo, monkeypatch):
    calls = []

    def request(req, *, timeout):
        calls.append((req.get_method(), req.full_url))
        if len(calls) == 1:
            raise ConnectionResetError("not yet ready")
        return BytesIO(b'{"status":"ok"}')

    monkeypatch.setattr(demo, "urlopen", request)
    monkeypatch.setattr(demo, "sleep", lambda _: None)
    demo.wait_for_api("http://127.0.0.1:8120")
    assert calls == [("GET", "http://127.0.0.1:8120/health")] * 2


def test_langsmith_smoke_requires_trace_correlation(demo, monkeypatch):
    monkeypatch.setattr(demo, "wait_for_api", lambda _: None)
    monkeypatch.setattr(demo, "ask", lambda *a, **kw: ({"status": "answered"}, None))
    with pytest.raises(SystemExit, match="X-RuleTrace-Trace-Id"):
        demo.main(["--langsmith"])


def test_langsmith_smoke_prints_trace_id_not_answer(demo, monkeypatch, capsys):
    monkeypatch.setattr(demo, "wait_for_api", lambda _: None)
    monkeypatch.setattr(
        demo,
        "ask",
        lambda *a, **kw: (
            {"status": "answered", "answer": "private-marker", "citations": [SimpleNamespace()]},
            "019badc2-3116-7d3b-ada1-903dc2488342",
        ),
    )
    demo.main(["--langsmith"])
    out = capsys.readouterr().out
    assert "019badc2-3116-7d3b-ada1-903dc2488342" in out
    assert "private-marker" not in out
