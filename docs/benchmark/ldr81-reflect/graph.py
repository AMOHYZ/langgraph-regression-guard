# ruff: noqa: E501
"""Dogfood graph for T328: local-deep-researcher @24db21f, real nodes. Only the reflection prompt is declared here."""

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from ollama_deep_researcher import graph as real
from ollama_deep_researcher.state import SummaryState, SummaryStateInput, SummaryStateOutput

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


def reflect_on_summary(state: SummaryState, config: RunnableConfig):
    real.reflection_instructions = REFLECTION_INSTRUCTIONS
    return real.reflect_on_summary(state, config)


reflect_on_summary.system_prompt = REFLECTION_INSTRUCTIONS

b = StateGraph(SummaryState, input_schema=SummaryStateInput, output_schema=SummaryStateOutput)
b.add_node("generate_query", real.generate_query)
b.add_node("web_research", real.web_research)
b.add_node("summarize_sources", real.summarize_sources)
b.add_node("reflect_on_summary", reflect_on_summary)
b.add_node("finalize_summary", real.finalize_summary)
b.add_edge(START, "generate_query")
b.add_edge("generate_query", "web_research")
b.add_edge("web_research", "summarize_sources")
b.add_edge("summarize_sources", "reflect_on_summary")
b.add_conditional_edges("reflect_on_summary", real.route_research)
b.add_edge("finalize_summary", END)
graph = b.compile()
