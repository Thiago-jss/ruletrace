"""Local stdio adapter for the public, rules-only capability."""

import asyncio
import logging
from collections.abc import Callable
from functools import lru_cache
from typing import Literal, cast

import httpx
import ollama
import psycopg
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from pydantic import BaseModel, ValidationError

from .answering import RuleQueries, build_rule_queries
from .config import Settings
from .observability import Telemetry, configured_telemetry
from .schema import PublicRuleQuery, RetrievalHit
from .storage import IndexUnavailable, Store

logger = logging.getLogger(__name__)


class Citation(BaseModel):
    rule_id: str
    version: str
    source: str
    locator: str
    excerpt: str

    @classmethod
    def from_hit(cls, hit: RetrievalHit) -> "Citation":
        return cls(
            rule_id=hit.rule_id,
            version=hit.version,
            source=hit.source,
            locator=hit.locator,
            excerpt=hit.content[:800],
        )


class SearchResult(BaseModel):
    status: Literal["found", "no_evidence"]
    generation_id: str
    sources: list[Citation]


class AnswerResult(BaseModel):
    status: Literal["answered", "insufficient_evidence"]
    generation_id: str | None
    reason: str | None
    answer: str
    citations: list[Citation]


def failure(code: str, message: str) -> CallToolResult:
    return CallToolResult(
        isError=True, content=[TextContent(type="text", text=f"{code}: {message}")]
    )


McpTool = Literal["search_rules", "ask_rule"]


def run_query(
    service: Callable[[], RuleQueries], name: McpTool, query: PublicRuleQuery, telemetry: Telemetry
):
    try:
        with telemetry.trace("mcp", name) as trace:
            if name == "search_rules":
                generation, hits = service().search(query)
                result = SearchResult(
                    status="found" if hits else "no_evidence",
                    generation_id=generation,
                    sources=[Citation.from_hit(hit) for hit in hits],
                )
                if trace is not None:
                    trace.outcome = result.status
            else:
                answer = service().ask(query)
                if trace is not None:
                    trace.record_answer(answer)
                result = AnswerResult(
                    status=answer.status,
                    generation_id=answer.generation_id,
                    reason=answer.reason,
                    answer=answer.answer,
                    citations=[Citation.from_hit(hit) for hit in answer.citations],
                )
            if len(result.model_dump_json().encode()) > 24_000:
                return failure("result_too_large", "O resultado excede o limite da ferramenta.")
            return result.model_dump(mode="json")
    except (
        IndexUnavailable,
        psycopg.Error,
        httpx.HTTPError,
        ollama.ResponseError,
        ConnectionError,
    ):
        return failure("dependency_unavailable", "Uma dependência local está indisponível.")
    except Exception:
        # Do not let the protocol or SDK serialize exceptions containing request or backend data.
        logger.error("mcp_query_failed")
        return failure("internal_error", "A consulta não pôde ser concluída.")


def build_server(
    service: Callable[[], RuleQueries],
    *,
    timeout: float = 150,
    telemetry: Telemetry | None = None,
) -> Server:
    server = Server("ruletrace")
    recorder = telemetry if telemetry is not None else Telemetry()
    active: asyncio.Task | None = None
    tools = {
        "search_rules": (
            "Busca fontes vigentes do regulamento fictício sem gerar resposta.",
            SearchResult,
        ),
        "ask_rule": (
            "Responde sobre a regra vigente com citações ou declara falta de evidência.",
            AnswerResult,
        ),
    }

    @server.list_tools()
    async def list_tools():
        return [
            Tool(
                name=name,
                description=description,
                inputSchema=PublicRuleQuery.model_json_schema(),
                outputSchema=output.model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
            )
            for name, (description, output) in tools.items()
        ]

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict):
        nonlocal active
        if name not in tools:
            return failure("unknown_tool", "Ferramenta indisponível.")
        try:
            query = PublicRuleQuery.model_validate(arguments)
        except ValidationError:
            return failure(
                "invalid_input",
                "Informe uma pergunta sem ID de inscrição, data AAAA-MM-DD e categoria válida.",
            )
        if active is not None and not active.done():
            return failure("busy", "Já existe uma consulta em andamento.")
        active = asyncio.create_task(
            asyncio.to_thread(run_query, service, cast(McpTool, name), query, recorder)
        )
        try:
            return await asyncio.wait_for(asyncio.shield(active), timeout)
        except TimeoutError:
            # Keep the slot busy until the bounded dependency calls actually finish.
            return failure("timeout", "A consulta excedeu o tempo disponível.")

    return server


async def serve(server: Server) -> None:
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


@lru_cache(maxsize=1)
def public_service() -> RuleQueries:
    settings = Settings.local()
    return build_rule_queries(settings, Store(settings.database))


if __name__ == "__main__":
    telemetry = configured_telemetry()
    try:
        asyncio.run(serve(build_server(public_service, telemetry=telemetry)))
    finally:
        telemetry.close()
