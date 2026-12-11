import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

FIXTURE = """
import anyio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from ruletrace.answering import RuleQueries
from ruletrace.mcp_server import build_server, serve
from ruletrace.observability import Telemetry
from ruletrace.schema import Draft, RetrievalHit
from ruletrace.storage import IndexUnavailable

hit = RetrievalHit(chunk_id='internal', rule_id='rule', version='2.0',
                   source='public.md', locator='Art. 4', content='a' * 1300)
def search(query, category):
    if 'FAULT-SENTINEL' in query.question:
        raise IndexUnavailable('secret-backend-detail')
    return 'revision', [] if 'ausência' in query.question else [hit]

model = SimpleNamespace(with_structured_output=lambda *a, **k: SimpleNamespace(
    invoke=lambda messages: Draft(status='answered', answer='Resposta pública', citations=['E1'])))
output = Path(sys.argv[1])
def record(trace):
    with output.open('a') as stream:
        print(json.dumps({'op': trace.root.name, 'origin': trace.origin, 'metadata': trace.metadata(),
                          'stages': [stage.name for stage in trace.stages]}), file=stream)
telemetry = Telemetry(record)
try:
    anyio.run(serve, build_server(lambda: RuleQueries(SimpleNamespace(search=search), model),
                                 telemetry=telemetry))
finally:
    telemetry.close()
"""


def test_stdio_discovers_and_calls_public_tools(tmp_path):
    trace_file = tmp_path / "traces.jsonl"

    async def exercise():
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-c", FIXTURE, str(trace_file)],
            cwd=Path(__file__).resolve().parents[1],
        )
        async with asyncio.timeout(12):
            async with stdio_client(parameters) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    tools = (await client.list_tools()).tools
                    assert {tool.name for tool in tools} == {"search_rules", "ask_rule"}
                    assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)
                    assert all(tool.annotations.readOnlyHint for tool in tools)

                    async def call(name, **updates):
                        return await client.call_tool(
                            name,
                            {"question": "Como corrigir?", "as_of": "2026-06-01", **updates},
                        )

                    found = await call("search_rules")
                    assert not found.isError and found.structuredContent["status"] == "found"
                    source = found.structuredContent["sources"][0]
                    assert source["locator"] == "Art. 4" and len(source["excerpt"]) <= 800
                    assert "chunk_id" not in source
                    result = await call("ask_rule")
                    assert not result.isError and result.structuredContent["status"] == "answered"
                    assert result.structuredContent["citations"] == [source]
                    assert "registration" not in result.structuredContent
                    empty = await call("search_rules", question="Teste de ausência")
                    assert not empty.isError and empty.structuredContent["status"] == "no_evidence"
                    abstained = await call("ask_rule", question="Teste de ausência")
                    assert not abstained.isError
                    assert abstained.structuredContent["status"] == "insufficient_evidence"
                    for updates in (
                        {"top_k": 8},
                        {"as_of": "2026-06-01T00:00:00"},
                        {"question": "Posso corrigir a EVT-042?"},
                    ):
                        invalid = await call("ask_rule", **updates)
                        assert invalid.isError and invalid.content[0].text.startswith(
                            "invalid_input:"
                        )
                        assert "EVT-042" not in invalid.content[0].text
                    failure = await call("search_rules", question="FAULT-SENTINEL")
                    assert failure.isError
                    assert failure.content[0].text.startswith("dependency_unavailable:")
                    assert "secret-backend-detail" not in failure.content[0].text

    asyncio.run(exercise())
    traces = [json.loads(line) for line in trace_file.read_text().splitlines()]
    assert [(trace["op"], trace["metadata"]["outcome"], trace["stages"]) for trace in traces] == [
        ("search_rules", "found", ["retrieval"]),
        ("ask_rule", "answered", ["retrieval", "generation", "citation_validation"]),
        ("search_rules", "no_evidence", ["retrieval"]),
        ("ask_rule", "insufficient_evidence", ["retrieval"]),
        ("search_rules", "error", ["retrieval"]),
    ]
    assert all(trace["origin"] == "mcp" for trace in traces)
