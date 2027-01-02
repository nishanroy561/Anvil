
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import tool

from anvil_sdk.langchain import AnvilCallbackHandler
from anvil_sdk.testing import InMemorySpanCollector


def test_agent_follows_expected_trajectory():
    model = FakeListChatModel(
        responses=[
            "I should look up the capital of France.",
            "The capital of France is Paris.",
        ]
    )

    @tool
    def lookup_country(term: str) -> str:
        """Look up a country's capital."""
        return "France: Paris"

    def agent(question: str, config=None) -> str:
        reasoning = model.invoke(question, config=config).content
        lookup_result = lookup_country.invoke(
            {"term": question},
            config=config,
        )
        final_input = f"{reasoning}\n{lookup_result}"
        return model.invoke(final_input, config=config).content

    pipeline = RunnableLambda(agent)

    with InMemorySpanCollector() as collector:
        handler = AnvilCallbackHandler(trace_name="qa-agent")

        result = pipeline.invoke(
            "What is the capital of France?",
            config={"callbacks": [handler]},
        )

    assert result == "The capital of France is Paris."

    assert len(collector.traces) == 1

    trace = collector.traces[0]
    assert trace.name == "qa-agent"
    assert trace.status == "ok"

    spans = collector.spans

    root = next(span for span in spans if span.type == "chain")
    llm_spans = collector.spans_of_type("llm")
    tool_spans = collector.spans_of_type("tool")

    assert len(llm_spans) == 2
    assert len(tool_spans) == 1

    assert all(
        span.parent_span_id == root.id
        for span in spans
        if span.id != root.id
    )

    assert "France: Paris" in str(tool_spans[0].output)
    assert "Paris" in str(llm_spans[-1].output)
