# ruff: noqa: E501
"""Offline dogfood stand-in for LDR-81 reflect_on_summary (case a8f6c7e79f462515).

Uses the exact base ``reflection_instructions`` string from
langchain-ai/local-deep-researcher@24db21faae75ccceb18b5a048e0416e2da45ab47.
Declared prompt binding added for dogfood only — does not change the real agent.
$0 deterministic nodes; no network and no Ollama.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

# Exact LDR #81 base reflection_instructions (prompts.py @24db21f…).
# Binding added for dogfood: declare the exact prompt string the node already uses.
REFLECTION_INSTRUCTIONS = """You are an expert research assistant analyzing a summary about {research_topic}.

<GOAL>
1. Identify knowledge gaps or areas that need deeper exploration
2. Generate a follow-up question that would help expand your understanding
3. Focus on technical details, implementation specifics, or emerging trends that weren't fully covered
</GOAL>

<REQUIREMENTS>
Ensure the follow-up question is self-contained and includes necessary context for web search.
</REQUIREMENTS>

<FORMAT>
Format your response as a JSON object with these exact keys:
- knowledge_gap: Describe what information is missing or needs clarification
- follow_up_query: Write a specific question to address this gap
</FORMAT>

<EXAMPLE>
Example output:
{{
    "knowledge_gap": "The summary lacks information about performance metrics and benchmarks",
    "follow_up_query": "What are typical performance benchmarks and metrics used to evaluate [specific technology]?"
}}
</EXAMPLE>

Provide your analysis in JSON format:"""


class State(TypedDict, total=False):
    research_topic: str
    running_summary: str
    reflection: str


def summarize_sources(state: State) -> State:
    topic = state["research_topic"]
    return {"running_summary": f"Summary of {topic}: Paris is the capital of France."}


def reflect_on_summary(state: State) -> State:
    prompt = REFLECTION_INSTRUCTIONS.format(research_topic=state["research_topic"])
    # Deterministic stand-in for the chat model ($0, offline).
    return {"reflection": f"[{len(prompt)}] follow-up for {state['research_topic']}"}


# Binding added for dogfood: exact LDR base prompt string (no behaviour change).
reflect_on_summary.system_prompt = REFLECTION_INSTRUCTIONS  # type: ignore[attr-defined]


def finalize_summary(state: State) -> State:
    body = state.get("running_summary", "")
    return {"running_summary": f"## Summary\n\n{body}"}


builder = StateGraph(State)
builder.add_node("summarize_sources", summarize_sources)
builder.add_node("reflect_on_summary", reflect_on_summary)
builder.add_node("finalize_summary", finalize_summary)
builder.add_edge(START, "summarize_sources")
builder.add_edge("summarize_sources", "reflect_on_summary")
builder.add_edge("reflect_on_summary", "finalize_summary")
builder.add_edge("finalize_summary", END)
graph = builder.compile()
