Traces as input: can a trace become a cassette? (design, T325)

Status: ruled on 19 December 2026. Nothing is built. The build waits for T340 and the decision week (section 6).

Answer: yes for LangSmith, with one missing piece. A LangSmith run tree holds every node's input and output. It does not hold the node's code fingerprint, and without one lgcov can't serve a node or name a root. If the trace says which commit it ran on, lgcov can compute the fingerprints from that commit. An OpenInference trace loses data we need, so it comes later or not at all.

How it was checked. Run on 19 December 2026 at 3560220, offline, with fake models: langgraph 1.3.3, langsmith 0.18.0, openinference-instrumentation-langchain 0.1.94. Five graphs: the demo agent, a tool loop, a Send fan-out, a Command goto and a subgraph. LangSmith runs were captured from the SDK's own requests, not from the hosted API. Not run: a real LangSmith project, a real model, a checkpointer, a Phoenix server.

1. What exists

Command	Takes from a trace	Leaves out
lgcov import langsmith --traces (T198)	The root run's inputs	Every node. You re-record to get a baseline
lgcov import langsmith --dataset (T103)	Example inputs, reference outputs in a sidecar	The same
T320 (planned)	Failed production traces, as cases	The same

This page is about the nodes: using what production already ran, with no re-record.

2. The mapping

Cassette	LangSmith run tree	OpenInference span
Which runs are steps	Direct children of the root tagged graph:step:N	No such tag. metadata.langgraph_node equals the span name; routers share it
inputs	Root run inputs	Root input.value, lossy (section 4)
node	extra.metadata.langgraph_node	metadata.langgraph_node
input	inputs; messages rebuilt from dicts	input.value, lossy
output	outputs; for a Command, outputs.output.update	output.value, lossy
goto	outputs.output.goto	goto inside output.value
routed	The router's own run, a child tagged seq:step. A Send is only its printed text	The same
Order	dotted_order. Parallel siblings can swap	start_time. The same
units	Children under the node's run	Child spans
code, router, parts	Not in the trace	Not in the trace
samples	Not in the trace	Not in the trace

3. What the test showed

Converted LangSmith runs against lgcov's own recording of the same graph:

Graph	Steps found	Inputs and outputs equal
Demo agent	3 of 3	Yes
Tool loop	3 of 3	Yes
Command goto	2 of 2	Yes, goto too
Subgraph	2 of 2	Yes
Send fan-out	4 of 4	Yes as a set. Two workers came in a different order, so pair them by payload

For the tool node and the subgraph, lgcov's schema-1 recording keeps no input, so only their outputs were compared. The trace does hold those inputs.

Then the demo PR (the one-line SYSTEM_PROMPT change) was replayed on three baselines:

Baseline	Nodes served	Drifted	Label for respond
lgcov's recording	classify, lookup_order	respond	root
Trace as it is	None	respond	inconclusive: no fingerprint
Trace + fingerprints from its commit	classify, lookup_order	respond	root

So the fingerprint is the whole gap. With it, a trace did the same job as a recording here.

4. Why OpenInference waits

When a node's input or output is a dict with one key and a text value, the instrumentor writes only the text. {"question": "Where is my order?"} became Where is my order?. The key is gone, and guessing it from the state schema would be wrong whenever two text channels exist. Three of the demo's steps and its root lost a key this way. LangSmith kept them all.

5. The design

1. Fetch one trace's runs, read-only, with the existing client.
2. Convert with a pure function: run tree in, Cassette out. An unknown shape is an error that names the run, never a guess.
3. Find the commit. The langsmith SDK writes extra.metadata.revision_id by itself when it runs in a git checkout (here v0.7.0-133-g3560220). A container with no .git needs LANGSMITH_REVISION_ID set.
4. Stamp each step's code from the graph at that commit. No commit, or one marked dirty: leave code empty. Never stamp from the current checkout: a wrong fingerprint serves an old output as if it were base, and the report looks clean.
5. Write to a gitignored folder. Production inputs are user data, and lgcov redacts only secret-named keys.

Blocked by T340. Loading a graph from another commit has the bug found on 19 December: the graph's imports still resolve to the current checkout. Stamping on top of that would be wrong in the same silent way.

Limits to state in the docs. One trace is one sample, so model noise can't be told from a real change without live repeats. A trace can be truncated, sampled or have hidden inputs; refuse it.

6. Rulings (19 December 2026)

1. LangSmith only in v0. OpenInference is looked at again if a user asks for it.
2. A trace with no commit, or a dirty one, is imported without fingerprints. Drift is shown and no root is named.
3. An imported trace never gates a PR. It is report only until it has been compared with real recordings.
4. Not built now. It starts after T340 is merged, and only if the decision week ends in continue or narrow.

PR 1, when it starts, is the converter alone: one pure function, a fixture of the demo agent's run tree, and tests for the five graphs above. No network, no new flag, under 200 lines.
