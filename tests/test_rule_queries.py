from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from ruletrace import answering, schema


@pytest.mark.parametrize("extra", [{"registration_id": "EVT-042"}, {"top_k": 8}])
def test_public_query_rejects_internal_fields(extra):
    query_type = getattr(schema, "PublicRuleQuery", None)
    assert query_type is not None
    with pytest.raises(ValidationError):
        query_type(question="Como corrigir a inscrição?", as_of="2026-06-03", **extra)


def test_public_query_rejects_registration_reference_in_text():
    query_type = getattr(schema, "PublicRuleQuery", None)
    assert query_type is not None
    with pytest.raises(ValidationError):
        query_type(question="Posso corrigir evt-042?", as_of="2026-06-03")


@pytest.mark.parametrize("as_of", [1780444800, "2026-06-03T00:00:00", "2026-6-3"])
def test_public_query_accepts_only_calendar_dates(as_of):
    query_type = getattr(schema, "PublicRuleQuery", None)
    assert query_type is not None
    with pytest.raises(ValidationError):
        query_type(question="Como corrigir a inscrição?", as_of=as_of)


def test_public_search_uses_fixed_defaults_without_generation():
    class Retriever:
        def search(self, query, category):
            assert (category, query.search, query.chunking, query.top_k) == (
                "geral",
                "hybrid",
                "section",
                4,
            )
            return "revision", []

    query_type = getattr(schema, "PublicRuleQuery", None)
    assert query_type is not None
    service = answering.RuleQueries(Retriever(), None)
    assert service.search(query_type(question="Como corrigir?", as_of="2026-06-03")) == (
        "revision",
        [],
    )


def test_public_answer_uses_evidence_without_registration_or_tool_binding():
    hit = schema.RetrievalHit(
        chunk_id="test",
        rule_id="rules",
        version="2.0",
        source="rules.md",
        locator="Art. 4",
        content="Uma regra pública.",
    )
    retriever = SimpleNamespace(search=lambda query, category: ("revision", [hit]))
    draft = schema.Draft(status="answered", answer="Uma regra pública.", citations=["E1"])

    def invoke(messages):
        assert '"registration": null' in messages[1].content
        return draft

    model = SimpleNamespace(
        with_structured_output=lambda *args, **kwargs: SimpleNamespace(invoke=invoke)
    )
    query_type = getattr(schema, "PublicRuleQuery", None)
    assert query_type is not None
    service = answering.RuleQueries(retriever, model)
    result = service.ask(query_type(question="Qual é a regra?", as_of="2026-06-03"))
    assert result.status == "answered"
    assert result.registration is None
    assert result.citations == [hit]
