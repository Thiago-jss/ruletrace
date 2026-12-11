import json
from time import perf_counter

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langchain_ollama import ChatOllama, OllamaEmbeddings
from pydantic import BaseModel, ConfigDict

from .config import Settings
from .model_revisions import model_digest
from .observability import current_trace, stage
from .prompts import GROUNDED_ANSWER, TOOL_ROUTE
from .retrieval import Retriever
from .schema import (
    REGISTRATION_REFERENCE,
    Answer,
    Category,
    Draft,
    PublicRuleQuery,
    Query,
    Registration,
    RegistrationID,
    RetrievalHit,
)
from .storage import Store


class ModelOutputError(Exception):
    pass


class LookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    registration_id: RegistrationID


def registration_id_for(query: Query) -> str | None:
    discovered = set(REGISTRATION_REFERENCE.findall(query.question.upper()))
    if query.registration_id:
        discovered.add(query.registration_id)
    if len(discovered) > 1:
        raise ValueError("Multiple registrations are outside the supported scope")
    return next(iter(discovered), None)


def safe_draft(draft: Draft, hits: list[RetrievalHit]) -> tuple[str, list[RetrievalHit]] | None:
    if draft.status != "answered" or not draft.answer.strip() or not draft.citations:
        return None
    allowed = {f"E{index}": hit for index, hit in enumerate(hits, 1)}
    if not set(draft.citations).issubset(allowed):
        return None
    return draft.answer, [allowed[key] for key in dict.fromkeys(draft.citations)]


class Answering:
    def __init__(self, store: Store, retriever: Retriever, model: ChatOllama):
        self.store, self.retriever, self.model = store, retriever, model
        self.rules = RuleQueries(retriever, model)

    def lookup(self, expected_id: str) -> Registration | None:
        def lookup_registration(registration_id: str) -> dict | None:
            if registration_id != expected_id:
                raise ModelOutputError("Mismatched lookup ID")
            row = self.store.registration(registration_id)
            return row.model_dump() if row else None

        tool = StructuredTool.from_function(
            lookup_registration,
            args_schema=LookupArgs,
            description="Read the fictional festival registration category and status for a single ID.",
        )
        response = self.model.bind_tools([tool]).invoke(
            [
                SystemMessage(content=TOOL_ROUTE),
                HumanMessage(content=json.dumps({"registration_id": expected_id})),
            ]
        )
        calls = response.tool_calls
        if len(calls) != 1 or response.invalid_tool_calls or calls[0]["name"] != tool.name:
            raise ModelOutputError("Expected one supported tool call")
        try:
            arguments = LookupArgs.model_validate(calls[0]["args"])
        except ValueError as exc:
            raise ModelOutputError("Invalid tool arguments") from exc
        result = tool.invoke(arguments.model_dump())
        return Registration.model_validate(result) if result is not None else None

    def answer(self, query: Query) -> Answer:
        timings: dict[str, float] = {}
        registration = None

        try:
            registration_id = registration_id_for(query)
        except ValueError:
            return abstain("ambiguous_registration", timings)
        if registration_id:
            started = perf_counter()
            try:
                with stage("registration_lookup"):
                    registration = self.lookup(registration_id)
            except ModelOutputError:
                return abstain("tool_contract_rejected", timings)
            finally:
                timings["tool"] = round((perf_counter() - started) * 1000, 2)
            if registration is None:
                return abstain("registration_not_found", timings)
            if query.category is not None and query.category != registration.category:
                return abstain("category_mismatch", timings, registration)
        category = registration.category if registration else query.category or "geral"
        return self.rules.answer_with_context(query, category, timings, registration)


def abstain(
    reason: str,
    timings: dict[str, float],
    registration: Registration | None = None,
    generation: str | None = None,
) -> Answer:
    return Answer(
        status="insufficient_evidence",
        reason=reason,
        answer="Não há evidência suficiente para responder a esta pergunta.",
        citations=[],
        registration=registration,
        generation_id=generation,
        timings_ms=timings,
    )


class RuleQueries:
    def __init__(self, retriever: Retriever, model: ChatOllama):
        self.retriever, self.model = retriever, model

    def search(self, query: PublicRuleQuery) -> tuple[str, list[RetrievalHit]]:
        return self.retrieve(query.to_query(), query.category)

    def retrieve(self, query: Query, category: Category) -> tuple[str, list[RetrievalHit]]:
        with stage("retrieval"):
            generation, hits = self.retriever.search(query, category)
        trace = current_trace.get()
        if trace is not None:
            trace.record_retrieval(query, generation, len(hits))
        return generation, hits

    def ask(self, query: PublicRuleQuery) -> Answer:
        return self.answer_with_context(query.to_query(), query.category, {}, None)

    def answer_with_context(
        self,
        query: Query,
        category: Category,
        timings: dict[str, float],
        registration: Registration | None,
    ) -> Answer:
        started = perf_counter()
        generation, hits = self.retrieve(query, category)
        timings["retrieval"] = round((perf_counter() - started) * 1000, 2)
        if not hits:
            return abstain("no_retrieved_evidence", timings, registration, generation)
        payload = {
            "question": query.question,
            "as_of": query.as_of.isoformat(),
            "category": category,
            "registration": registration.model_dump() if registration else None,
            "evidence": [
                {"id": f"E{index}", "section": hit.locator, "text": hit.content}
                for index, hit in enumerate(hits, 1)
            ],
        }
        started = perf_counter()
        try:
            with stage("generation"):
                draft = self.model.with_structured_output(Draft, method="json_schema").invoke(
                    [
                        SystemMessage(content=GROUNDED_ANSWER),
                        HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
                    ]
                )
        except (ValueError, TypeError, OutputParserException):
            return abstain("invalid_model_output", timings, registration, generation)
        finally:
            timings["generation"] = round((perf_counter() - started) * 1000, 2)
        with stage("citation_validation"):
            if isinstance(draft, Draft) and draft.status == "insufficient_evidence":
                return abstain("model_abstained", timings, registration, generation)
            supported = safe_draft(draft, hits) if isinstance(draft, Draft) else None
        if supported is None:
            return abstain("no_valid_citations", timings, registration, generation)
        answer, citations = supported
        return Answer(
            status="answered",
            answer=answer,
            citations=citations,
            registration=registration,
            generation_id=generation,
            timings_ms=timings,
        )


def build_rule_queries(settings: Settings, store: Store) -> RuleQueries:
    embeddings = OllamaEmbeddings(
        model=settings.embed_model, base_url=settings.ollama_url, client_kwargs={"timeout": 30.0}
    )
    model = ChatOllama(
        model=settings.chat_model,
        base_url=settings.ollama_url,
        temperature=0,
        num_ctx=4096,
        num_thread=6,
        num_predict=160,
        client_kwargs={"timeout": 100.0},
    )
    return RuleQueries(
        Retriever(
            store,
            embeddings,
            settings.embed_model + "@" + model_digest(settings.ollama_url, settings.embed_model),
        ),
        model,
    )


def build_service(settings: Settings) -> Answering:
    store = Store(settings.database)
    rules = build_rule_queries(settings, store)
    return Answering(store, rules.retriever, rules.model)
