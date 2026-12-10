# Blind pack: gemini-fullstack-langgraph-quickstart#90

**Status:** `labels_pending_human_review`  
**labels_source:** `agent-majority-8`  
**labels_reviewed:** `pending-human`  
**label_source**: `agent-panel-3` (prior panel votes below); **review_source**: `unanimous-8-agent-majority-2026-12-10`  
**PR:** https://github.com/google-gemini/gemini-fullstack-langgraph-quickstart/pull/90  
**Title:** Fix a typo in query_writer_instructions response format  
**Base:** `cf240a2c8599eed5244d39c7343736885ddc727f`  
**Head:** `8e6f3f576febcec6a15dd6b7449fb27bf38a2c53`  
**Graph (typical):** `backend/src/agent/graph.py` — nodes `generate_query`, `web_research`,
`reflection`, `finalize_answer` (plus Send fan-out helper `continue_to_web_research`).

agent-majority labels (8 agents, unanimous), not human-reviewed.

## Diff summary

One file, one line in `backend/src/agent/prompts.py` (`query_writer_instructions`):

- Was: "Format your response as a JSON object with ALL **three** of these exact keys"
- Now: "… ALL **two** of these exact keys"
- The listed keys were already only `rationale` and `query` (two). No other files changed.

## What changed (by surface)

| Surface | Change | Likely node(s) that read it |
|---|---|---|
| `query_writer_instructions` | Typo fix: "three" → "two" in the format sentence | `generate_query` (formats this prompt) |
| Graph wiring / other prompts | none | — |

## Labels (`labels_source: agent-majority-8`, `labels_reviewed: pending-human`)

Rule of thumb (same as other real rows): a node is **root** when, on the same input, the PR
changes what *it* does (code, prompt it binds, tool, or config it reads). It is
**propagated** when the PR doesn't change it and it drifts only because its input changed.
**Unaffected** = no drift expected / not in the causal path.

| Field | Nodes |
|---|---|
| `root` | `generate_query` |
| `propagated` | `web_research`, `reflection`, `finalize_answer` |
| `unaffected` | |

Per-node worksheet (helpers stay off this table):

| node | majority | why (one line) |
|---|---|---|
| `generate_query` | root | 8/8 (+ prior 3/3 panel): formats `query_writer_instructions`; PR changes ALL three → ALL two so the bound LLM prompt differs on the same messages |
| `web_research` | propagated | 8/8 (+ prior 3/3 panel): own prompt/body unchanged; `search_query` arrives via `continue_to_web_research` Send from `generate_query.query_list` |
| `reflection` | propagated | 8/8 (+ prior 3/3 panel): own `reflection_instructions` unchanged; summaries=join(`web_research_result`) so upstream root can shift inputs |
| `finalize_answer` | propagated | 8/8 (+ prior 3/3 panel): own `answer_instructions` unchanged; summaries/sources follow the drifted research chain |

Panel votes (three voters, prior agent-panel-3; 8-agent blind majority AGREE on every node):

| node | voter | label | reason |
|---|---|---|---|
| `generate_query` | A | root | formats query_writer_instructions; PR changes that prompt 'ALL three'→'ALL two' (prompts.py hunk) so the LLM prompt differs on the same messages |
| `generate_query` | B | root | formats query_writer_instructions; prompts.py Format line ALL three → ALL two changes the bound LLM prompt on the same inputs |
| `generate_query` | C | root | formats query_writer_instructions; PR hunk changes 'ALL three'→'ALL two' in that prompt body, so identical inputs yield a different LLM prompt |
| `web_research` | A | propagated | own web_searcher_instructions/body unchanged; search_query comes from generate_query via continue_to_web_research Send(query_list) |
| `web_research` | B | propagated | own web_searcher_instructions unchanged; search_query arrives via continue_to_web_research Send from generate_query.query_list |
| `web_research` | C | propagated | own web_searcher_instructions/body unchanged; search_query arrives via continue_to_web_research Send from generate_query.query_list, which can shift |
| `reflection` | A | propagated | own reflection_instructions unchanged; summaries=join(web_research_result) so drifted search results from upstream root change its prompt |
| `reflection` | B | propagated | own reflection_instructions unchanged; summaries=join(web_research_result) so inputs follow generate_query→web_research |
| `reflection` | C | propagated | own reflection_instructions/body unchanged; summaries=join(web_research_result) so a shifted query/search path changes its inputs |
| `finalize_answer` | A | propagated | own answer_instructions unchanged; formats summaries from web_research_result / sources_gathered which track the drifted research chain |
| `finalize_answer` | B | propagated | own answer_instructions unchanged; summaries/sources come from web_research_result/sources_gathered downstream of generate_query |
| `finalize_answer` | C | propagated | own answer_instructions/body unchanged; formats join(web_research_result)+sources_gathered from the same upstream chain |

## Notes for the labeller

- Stamped `labels_source: agent-majority-8` and `labels_reviewed: pending-human` (`source: unanimous-8-agent-majority-2026-12-10`). agent-majority labels (8 agents, unanimous), not human-reviewed. Expected labels AGREE with prior agent-panel-3 on all four nodes.
- Docstring-only vs prompt-body edits matter for fingerprint rules; this edit is in the
  prompt string the node formats, not a function docstring.
