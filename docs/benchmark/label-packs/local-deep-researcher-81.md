# Blind pack: local-deep-researcher#81

**Status:** `labels_pending_human_review`  
**label_source**: `agent-panel-3`  
**PR:** https://github.com/langchain-ai/local-deep-researcher/pull/81  
**Title:** Minor prompt improvements  
**Base:** `24db21faae75ccceb18b5a048e0416e2da45ab47`  
**Head:** `6ca0d4625ef7144513845928d7f32ed0ff56ada1`  
**Graph (typical):** `src/ollama_deep_researcher/graph.py` — nodes `generate_query`,
`web_research`, `summarize_sources`, `reflect_on_summary`, `finalize_summary`
(plus router `route_research`).

## Diff summary

Two files:

1. **`src/ollama_deep_researcher/graph.py`**
   - `summarize_sources`: human message templates reworded ("Search Results" → "Context",
     user topic moved into an explicit update/create instruction).
   - `finalize_summary`: whitespace in the markdown header
     (`## Summary\n\n` → `## Summary\n`).

2. **`src/ollama_deep_researcher/prompts.py`**
   - `summarizer_instructions`: goal text + new `<Task>` block about summarising context.
   - `reflection_instructions`: `<EXAMPLE>` block replaced with a `<Task>` that asks for a
     follow-up query in the same JSON shape.

## What changed (by surface)

| Surface | Change | Likely node(s) that read it |
|---|---|---|
| Summariser human template in graph | Reword Context / User Input layout | `summarize_sources` |
| `summarizer_instructions` | Goal + Task rewrite | `summarize_sources` |
| `reflection_instructions` | Example → Task wording | `reflect_on_summary` |
| `finalize_summary` string format | Blank line after `## Summary` | `finalize_summary` |
| `generate_query` / `web_research` | none in this PR | — |

## Labels (agent-panel-3 majority)

| Field | Nodes |
|---|---|
| `root` | `summarize_sources`, `reflect_on_summary`, `finalize_summary` |
| `propagated` | `web_research` |
| `unaffected` | `generate_query` |

Per-node worksheet:

| node | majority | why (one line) |
|---|---|---|
| `generate_query` | unaffected | 3/3: `query_writer_instructions` and node body not in the PR; START-only, no upstream root |
| `web_research` | propagated | 3/3: own search code unchanged; later loops take `search_query` from `reflect_on_summary` after its prompt rewrite |
| `summarize_sources` | root | 3/3: human templates reworded (Search Results→Context) and `summarizer_instructions` GOAL/Task rewrite |
| `reflect_on_summary` | root | 3/3: binds `reflection_instructions`; EXAMPLE block replaced with Task asking for follow-up JSON |
| `finalize_summary` | root | 3/3: format string `## Summary\n\n` → `## Summary\n` so identical running_summary/sources emit different markdown |

Panel votes (three voters):

| node | voter | label | reason |
|---|---|---|---|
| `generate_query` | A | unaffected | query_writer_instructions and node body not in diff; START-only node (loop returns to web_research, not here) so inputs stay the research_topic |
| `generate_query` | B | unaffected | query_writer_instructions and generate_query body not in the PR; first-hop search_query is unchanged |
| `generate_query` | C | unaffected | query_writer_instructions and generate_query body untouched; START→generate_query has no upstream root |
| `web_research` | A | propagated | own search code unchanged; later loops take search_query from reflect_on_summary, whose reflection_instructions changed |
| `web_research` | B | propagated | own search code unchanged; looped visits take search_query from reflect_on_summary after reflection_instructions rewrite |
| `web_research` | C | propagated | own search body unchanged; later loops take search_query from reflect_on_summary (root via changed reflection_instructions) |
| `summarize_sources` | A | root | human templates reworded (Search Results→Context / topic instruction) and summarizer_instructions goal+Task rewrite, so the LLM messages change on the same web_research_results |
| `summarize_sources` | B | root | graph.py human templates Search Results→Context plus summarizer_instructions GOAL/Task rewrite change this node's LLM messages |
| `summarize_sources` | C | root | own human templates reworded (Search Results→Context + topic instruction) and summarizer_instructions GOAL/Task rewrite |
| `reflect_on_summary` | A | root | binds reflection_instructions; EXAMPLE block replaced with Task asking for follow-up JSON, so system prompt differs on the same running_summary |
| `reflect_on_summary` | B | root | reflection_instructions EXAMPLE block replaced with Task; node also reads running_summary from summarize_sources |
| `reflect_on_summary` | C | root | binds reflection_instructions; prompts.py replaces <EXAMPLE> with <Task> asking for the same JSON follow-up query |
| `finalize_summary` | A | root | own format string '## Summary\n\n'→'## Summary\n' (graph.py ~256) so the returned markdown differs even on identical running_summary/sources |
| `finalize_summary` | B | root | graph.py format string ## Summary\n\n → ## Summary\n changes output markdown on identical running_summary/sources |
| `finalize_summary` | C | root | own f-string hunk drops a blank line after '## Summary' (\n\n→\n), so identical running_summary/sources emit different markdown |

## Notes for the labeller

- Blind: do not consult lgcov labels or bench JSON while filling the table.
- Multi-root is allowed when several nodes' own prompts/code change.
