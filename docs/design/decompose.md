# `lgcov decompose`: what each node decides, and what to check (design, T324)

**Status: ruled on 18 December 2026** (section 7). Nothing is built yet.

**How it was checked.** Read and run on 18 December 2026 at `21709db` (langgraph 1.3.3): the demo
agent, three synthetic agents, the recordings under `tests/fixtures/`, and one throwaway graph with
a `ToolNode`, a `Command`, and two fake chat models. No real model was called.

## 1. The gap

| Question | Answered today by | Missing |
|---|---|---|
| Is the graph's shape sound? | `lgcov lint` (T104) | |
| Which nodes have no KPI? | `lint`, as one info line per node | What kind of check the node needs |
| What went wrong in these failing traces? | `taxonomy draft` (T106) | It needs failures first. A new user has none |
| Can code decide it? | Nine code checks (T072, T264) | Nobody says which one fits which node |

`decompose` fills the last column: from the graph and its recording, before anything has failed.

## 2. Input and output

**In:** the compiled graph and, if there is one, `baseline.json`. No failing traces, model or network.

**Out:** one row per node. On the demo agent:

```
node          facts                                                   decides                  check today
classify      router `route`; model: not seen; writes needs_tool      lookup_order | respond   –
lookup_order  model: not seen; writes tool_result                     –                        –
respond       model: not seen; writes answer                          –                        respond_runs (code), answer_states_order_status (fake)
```

A KPI whose `node` is on no row (`final`, or a typo) is listed on one line under the table.

`--draft <file>` also adds proposed checks to a T106 taxonomy file, all `review: pending`.

## 3. Facts, not one role

The Evaluating AI Agents course splits an agent into router, skills and memory. A LangGraph node
can be several at once: in the throwaway graph one node calls the model *and* routes. So a row
lists facts, and each fact suggests a check.

| Fact | Read from | Reliable? | Suggested check |
|---|---|---|---|
| Routes by a conditional edge | `routers_of()`; `routed` if it has no targets | Yes | `node_visited` on the target, with `when: {input_contains: …}` |
| Routes by `Command(goto=…)` | The recording's `goto` | Yes, for targets a run took | The same |
| Runs tools | `node_tools()`; `tool` units | Yes | `tool_called`, `tool_sequence` |
| Holds a subgraph | `graph_shape()` | Yes | None on the container; its inner nodes get rows, `sub.inner` |
| Writes state keys | The keys of the step's `output` | Only keys a run wrote | `output_contains`, `output_matches` |
| Holds a chat model | `chat_parts()` | **No, see below** | `jev`, with human labels |

**A model can be invisible.** `chat_parts()` finds a chat model held in a global or a closure, if it
has one of the fields in `_CHAT_FIELDS` set. One built inside the node is not found. So `seen` means
the node is a key of `chat_parts(graph)[1]`; any other plain node reads `model: not seen`, never "no
model". A tool node and a subgraph container get no model fact.

**What a node decides** is the union of two sources, sorted:

- the router's `targets`. Use the recording's `routed` only when `targets` is None. `routed` holds
  the path map's *labels*, not node names: on `support.nested_graph` it says `lookup` where the node
  is `lookup_order`.
- the recorded `goto`, always. A Send entry (`{"send": node, "arg": …}`) counts as its node.

**A subgraph gets a row and so does each node in it.** The container's row says `subgraph` and
leaves out the state keys, because a subgraph returns its whole state, not just what it wrote.
`routers_of()` reads one graph level, so call it again on each inner graph.

**Memory gets no label.** Nothing in the graph marks a node as memory; the state keys it writes
are shown instead.

## 4. What it can't propose yet

- **The right tool arguments.** The course's second router question is "did it extract the right
  parameters?" Schema 2 records them (`tool` unit, `input: {"q": "x"}`), but `RunTrace.tools` holds
  names only and no code check reads arguments. A `tool_args` check is its own task.
- **The right route for an input.** The recording says where a run went, not where it should have
  gone. The draft fills in the observed route; a human confirms it or fixes it.

## 5. Rules

1. **It drafts and never approves.** `parse_taxonomy` already refuses a file with a pending entry,
   so nothing here can gate a PR.
2. **A draft from a passing run has no failure behind it.** `evidence` stays empty and `why` names
   the fact: "`classify` routed to `lookup_order` in run 1".
3. **No model in v0.** The same graph and recording give the same bytes.
4. **At most one drafted check per decision.** A node with no decision, no tool and no seen model
  gets a row and no draft. `lint` already says it has no KPI.

## 6. Build order

| PR | What | Size |
|---|---|---|
| 1 | `src/lgcov/decompose.py`, pure: snapshot, routers, tools and recording in, rows out. CLI prints the table | Module + CLI under 180 lines, tests extra |
| 2 | `--draft`: rows to pending entries through T106's `Doc` and `to_yaml` | Under 150 lines |
| Later | `tool_args` check; a model that names roles; the table in the PR comment | Not planned |

**Stop after PR 1 unless it earns PR 2:** run it on local-deep-researcher and open_deep_research.
Go on only if it names at least one check on each that their hand-written taxonomy lacks and you
would approve.

**Neighbours.** [bt-langgraph](https://github.com/ekon15/bt-langgraph) reads a LangGraph file's
nodes, prompts and models from source and writes a Braintrust eval *(from its README, not run)*.
Arize documents the per-component questions
([evaluating agents](https://arize.com/docs/ax/concepts/evaluators/evaluating-agents)). Listing
nodes is not new. Reading the decisions a run took, then drafting checks a PR gate runs, is the
part to test.

## 7. Rulings (18 December 2026)

1. **Name:** a new `lgcov decompose`, not `lgcov lint --explain`. Lint answers "what is wrong";
   this answers "what is there".
2. **Facts, not a single role per node.**
3. **No recording yet:** run on the graph alone and say what is missing.
4. `--draft`** writes into the T106 file,** so there is one approval path.
5. **PR 1 waits for T328's before/after table.** No user has asked for this; it came from a course.
