# langgraph-regression-guard

lgcov is a regression guard for LangGraph agent PRs that says which node caused a drift
(root) vs which only inherited it (propagated). A GitHub Action; first report in about
2 minutes. Full tables: [docs/benchmark.md](docs/benchmark.md). How it compares:
[docs/why-us.md](docs/why-us.md).

[![PyPI](https://img.shields.io/pypi/v/lgcov)](https://pypi.org/project/lgcov/)
[![Python](https://img.shields.io/pypi/pyversions/lgcov)](https://pypi.org/project/lgcov/)
[![License: MIT](https://img.shields.io/pypi/l/lgcov)](LICENSE)
[![CI](https://github.com/AMOHYZ/langgraph-regression-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/AMOHYZ/langgraph-regression-guard/actions/workflows/ci.yml)

```bash
pip install lgcov
```

<!-- GIF: docs/demo.gif -->
PR comment on the [demo PR (closed)](https://github.com/AMOHYZ/langgraph-regression-guard/pull/7).

### Real-PR evidence

Numbers from [docs/benchmark.md](docs/benchmark.md). Do not treat small n as a precision
guarantee.

| PR | root precision | root recall | n / labels |
|---|---|---|---|
| [local-deep-researcher#81](https://github.com/langchain-ai/local-deep-researcher/pull/81) | 1.00 (3 of 3; 0.44–1.00) | 1.00 (3 of 3; 0.44–1.00) | scored n=1; labels: 3-agent panel, not human-reviewed |
| [open_deep_research#163](https://github.com/langchain-ai/open_deep_research/pull/163) | abstained (precision undefined) | recall 0/6 | offline multi-root fill today |

Footnotes: #81 earlier version: root recall 1/3. #163 earlier version (first-drift pilot):
root precision 1.00 on 1/1, root recall 0.17 on 1/6. Full cost and miss tables stay in
[docs/benchmark.md](docs/benchmark.md).

### Cost per accepted outcome

| PR | $ per PR checked | $ per correct root label |
|---|---|---|
| local-deep-researcher#81 | $0 (local model; compute not priced) | $0 (local model; compute not priced) |
| open_deep_research#163 | ~$0.16 (estimate) | n/a (0 correct roots) |

Source: cost per accepted outcome under [Cost per run](docs/benchmark.md#cost-per-run)
in docs/benchmark.md (gemini row omitted here; still in that file).

### Verdict

Not yet proven at scale: n=2 real PRs, agent labels. Changes with 5+ real PRs labelled by
humans and one outside team running it.

Offline demo (same idea): change one prompt, and `lgcov replay` names the node whose
output changed and the ones it left alone — [quickstart](#quickstart) below (~2 minutes).
In CI the table lands in a PR comment: [use in your repo](#use-in-your-repo).

## The problem

In a multi-node LangGraph agent, one PR that changes a single prompt can
degrade every node downstream of it — silently.
[open_deep_research#163](https://github.com/langchain-ai/open_deep_research/pull/163)
rewrote a supervisor system prompt; CI stayed green because nothing exercised
the changed nodes' behaviour. Node-level tests can't catch prompt drift: the
graph still compiles, the edges still fire, the output just gets worse.

## The solution

Three layers, one per level of confidence:

- **L1 — Cassettes.** Record each node's input and output once. On every PR,
  nodes the change left alone are served from the recording and the rest re-run
  and are compared with it. The diff shows which node's output changed first and
  which changed after it; on nodes that call a live model, that can be noise, not
  the PR. [Known limits](#known-replay-limits).
- **L2 — Judge gate.** Typed LLM judges and deterministic code checks score
  KPIs, each verdict with a confidence, and a paired test per KPI decides SHIP,
  BLOCK or INCONCLUSIVE: an unclear or low-confidence result goes to a human
  instead of guessing.
- **L3 — Review loop.** An accept / reject / override decision per verdict;
  accepting re-baselines the cassette, and an override is saved as a labelled
  example for calibrating the judge.

How this compares with Reenact, graphtrace, EvalView, AgentAssay, statgate, Kitaru and
LangSmith, and what is built today: [docs/why-us.md](docs/why-us.md). What has been measured
so far: [docs/benchmark.md](docs/benchmark.md).

## Install

```bash
pip install lgcov
```

Python 3.12 or newer. Tested on LangGraph 1.2.25 and 1.3.3. The package is
[`lgcov` on PyPI](https://pypi.org/project/lgcov/), like its command. With uv:
`uv add --dev lgcov`. For the newest commit instead of the latest release:
`pip install "git+https://github.com/AMOHYZ/langgraph-regression-guard"`.

What changed in each release: [CHANGELOG.md](CHANGELOG.md). How a release is cut:
[docs/releasing.md](docs/releasing.md).

## Quickstart

Needs Python 3.12+. Runs offline: the demo agent uses a fake, deterministic LLM.

Minutes to first report: 2 (clean venv, steps below pasted as-is; measured 2026-10-27 with
the install from GitHub, 41–70 s of which is `pip install`).

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install lgcov
lgcov --version

# 1. A graph to guard: the demo agent (or point graph_entrypoint at your own).
curl -fsSLO https://raw.githubusercontent.com/AMOHYZ/langgraph-regression-guard/main/examples/demo_agent/graph.py
printf 'graph_entrypoint: graph.py:graph\ncassette_dir: cassettes\n' > lgcov.yaml

# 2. Record a baseline: one cassette run per input.
echo '[{"question": "Where is my order?"}, {"question": "What are your hours?"}]' > inputs.json
lgcov record --inputs inputs.json

# 3. Replay it: the first report.
lgcov replay                 # "No cassette drift (2 runs)."

# 4. Make a change and replay again.
sed -i.bak 's/a concise support/a friendly, detailed support/' graph.py
lgcov replay                 # `respond` | root | 2/2, exit code 1

# 5. The change is intended: re-baseline only that node.
lgcov cassette accept --nodes respond
lgcov replay                 # "No cassette drift (2 runs)."
```

Example `lgcov.yaml`:

```yaml
graph_entrypoint: graph.py:graph   # required, "<file.py>:<attr>"
cassette_dir: cassettes
taxonomy_path: taxonomy.yaml       # optional; `taxonomy:` is an alias
thresholds:
  min_node_coverage: 80            # percent; under it `lgcov ci` exits 1 (default 0: off)
ignore_paths: [/meta/nonce]        # JSON pointers into node I/O
mask_volatile_in_key: false        # true: replay also masks ids, UUIDs and date-times; see below
gate:                              # the L2 KPI gate; see "The gate" below
  margin: 0.05                     # δ; a KPI's own `margin:` in taxonomy.yaml wins
```

Precedence: CLI flag > file > default.

### Which nodes replay re-runs

`lgcov replay` and `lgcov ci` (the Action) treat a node as unchanged, and serve
its recorded output without running it, when two things match the recording:

- **Its input**, with volatile fields and `ignore_paths` masked. By default the mask hides
  the values of `message_id`, `request_id`, `run_id`, `span_id`, `tool_call_id` and `trace_id`
  at any depth, and a tool call's `id`. In a message, what counts is its type, content, name,
  status, tool call names and args, `artifact`, `additional_kwargs`, and `finish_reason` or
  `stop_reason`. A node downstream of a change re-runs if the change reaches what the mask
  leaves in, including an `id` in plain state or a UUID or date-time in text. A change only to
  a masked value still matches, so that node can be served from the cassette. If your state
  gets a new id or time on every run, `mask_volatile_in_key: true` masks `id` values, UUIDs and
  date-times too, and `ignore_paths` drops a single field. The same goes for a provider's id
  inside text (`rs_`, `fc_`, `resp_`, `call_`, `chatcmpl-`, `msg_`, `toolu_`, `tooluse_` or
  `req_`, then 20 or more letters and digits): the comparison masks it, but the key leaves it
  by default, so a node whose input text carries one misses the cassette and runs live unless
  `mask_volatile_in_key` is on. An id with any other prefix goes through `ignore_paths`.
  A provider's per-call blob is handled the same way: the value of `encrypted_content`,
  `signature`, `thought_signature` or `thoughtSignature`, when it is 40 or more base64
  characters with no space. In a structured block, a plain `signature` is masked only when the
  same dict has `type: thinking`. In text turned into a string there is no sibling to check, so
  the 40-character rule is the only guard there. A `redacted_thinking` block's `data`, and a
  blob under any other key, go through `ignore_paths`.
- **Its code fingerprint**: the node function's code, defaults and closure
  values, plus the values of the module-level names it uses, following the
  functions, classes and modules of your project the same way. Library code
  counts by name, and other objects (a LangChain chat model, say) by their repr.
  Code counts as its syntax tree, so a comment, whitespace, line wrapping or quote
  style doesn't change it.
- **What an object of your own class holds counts too,** though its repr hides it: a model name
  kept in your own client class changes the fingerprint. Its attributes and slots are followed up
  to 4 objects deep and 64 KiB of text per object; past either limit the node gets no fingerprint
  and runs live. An object whose class inherits from a library class with state of its own (a
  pydantic model, an Enum, an exception) counts by its repr, as a library object does.
- **An attribute named for a secret doesn't count:** one where a whole word of the name, split on
  `_` and camelCase, is `key`, `apikey`, `token`, `secret`, `password`, `passwd`, `credential`,
  `credentials` or `auth`. So `api_key`, `apiKey` and `access_token` are skipped, and a dev key
  and a CI key give the same fingerprint, while `max_tokens` counts.
- **A node function's own docstring doesn't count,** unless something could read it: the
  function has a decorator, a `ToolNode` in the graph exposes it as a tool, its code or project
  code it reaches names `__doc__` or `getdoc`, or the docstring shares a line with code. The
  docstrings of helpers, nested functions, classes and routers always count. **Limit:** lgcov
  doesn't see a node function that is also passed to `bind_tools`, where the docstring is the
  tool's description. After editing one, pass `--live`.

Everything else runs live: changed nodes, and every node of an older cassette with
no recorded inputs. Schema 2 (the default) records a subgraph's inner nodes and
each tool call as units and serves a match; the subgraph container and the
tools-node container still run live. A schema-1 cassette has no units, so those
innards run live. So does a node whose fingerprint takes in a value that differs
from one lgcov run to the next, such as a timestamp or a random id, in a
module-level name or in an object of your class. A counter a case increments doesn't count: each
lgcov run takes a node's fingerprint once per run, before the first case. What a
node reads at run time (files, environment variables, network) and dependency
upgrades are not part of the fingerprint: pass `--live` to either command to
re-run every node.

#### Known replay limits

From the [replay audit](docs/validation/replay-audit.md#matrix). With `--live` nothing is
served, which rules out the first two.

- **Masked changes can be served stale.** After a change only to a message's id, usage or other
  metadata, or a key like `run_id`, the nodes below it are served and show no drift. That's
  accepted, since these change on every model call. `mask_volatile_in_key` adds `id` values,
  UUIDs and date-times to the list. [Row 5a](docs/validation/replay-audit.md#matrix).
- **Reads from a LangGraph `Store`, `config` or `runtime` aren't in the key.** When the compiled
  graph has a `store`, serve returns `unsupported` instead of silent stale. Replay still
  passes no `config` or runtime context of its own. [Row 7d](docs/validation/replay-audit.md#matrix)
  and [how a step is matched](docs/validation/replay-audit.md#how-a-step-is-matched).
- **A change only to an `id`, UUID or date-time is named one node late.** The comparison still
  masks these, so the node that changed shows no drift, and the first node whose output changes
  because of it is called the root. [Rows 1a and 3a](docs/validation/replay-audit.md#matrix).
- **A parent graph with a checkpointer, a run that hits an `interrupt`, or a parallel
  `InvalidUpdateError` returns `unsupported`** (`needs_human`, exit 0) with a reason — not a
  harness crash. Rows [4a, 6a and 6b](docs/validation/replay-audit.md#matrix) and
  [supported-pattern matrix](docs/validation/supported-pattern-matrix.md).
- **A subgraph container and a tools-node container still run live.** Schema 2 serves
  matching inner nodes and tool calls as units. A schema-1 cassette has no units, so those
  innards run live on every PR.
- Cassettes recorded on LangGraph 1.2.25 replay with 0 drift on 1.3.2 and 1.3.3
  (tests/test_t311_lg13_message_ids.py). CI tests the locked 1.3.3 stack and, in parallel,
  the prior 1.2.25 + checkpoint 4.3.0 + langchain-core 1.9.0 stack.

Served vs `--live` on the demo, measured: [docs/benchmark-speed.md](docs/benchmark-speed.md) (`make bench-speed`).

Root vs propagated attribution, measured: `lgcov bench DIR` records each benchmark's cases
on base, replays head, and scores lgcov's labels against hand-written ones, precision /
recall / F1, micro and macro ([docs/benchmark.md](docs/benchmark.md)). Each side runs in its
own process with its own imports, and a bench file can add `pythonpath: [src]` for a src
layout. `--keep-runs DIR` saves each side's runs as they finish, so a crash can't lose a paid
recording. `--from-runs DIR` scores those saved runs and runs nothing. A bench file's
`ignore_paths:` masks fields in both, as lgcov.yaml's does for `lgcov ci`: in head's replay,
its probes and `--noise-repeats`, and in the saved runs. `--live` runs every head node instead of serving the unchanged ones, so a row
with base as head measures a live model's own variation. `--noise-repeats K` runs a changed
model node K more times on each side and names it root only above base's own spread; below
it the node reads `no drift detected above noise (K=n)`, which doesn't clear it. `--live-probe`
(off by default) re-runs only inconclusive nodes on recorded inputs, N=5, temperature 0 +
fixed seed: root if probe output differs from base beyond the A/A noise floor on the same
inputs; propagated if probe on head-inputs matches base behaviour; still inconclusive if
probe noise ≥ the drift. For now its rows are
three demo fixtures in `tests/fixtures/bench/`; real-PR rows have their own section
in [docs/benchmark.md](docs/benchmark.md#real-prs). A miss on a
hard case (Send fan-out, loop) is listed as a known gap, never hidden. The demo
bench's subgraph row can miss inner nodes because that harness records without units;
`lgcov record` (schema 2 default) does not. The mutation operators for injecting
known regressions into open_deep_research, each with the
KPI that should catch it and its root and propagated labels, are in
[docs/mutations.yaml](docs/mutations.yaml); nothing applies them yet.

### Cases from a LangSmith dataset

`lgcov import langsmith` turns a LangSmith dataset's examples into the cases `lgcov record
--inputs` takes. It's read-only: dataset import uses GET; `--traces` lists runs with
POST `/api/v2/runs/query` (root runs from the last 14 days).

- **The key:** it comes from `LANGSMITH_API_KEY`.
- **Region or self-hosting:** set `LANGSMITH_ENDPOINT` for an EU or self-hosted LangSmith.
- **An org-scoped key** (one that works across workspaces) also needs
  `LANGSMITH_WORKSPACE_ID`, the workspace's id. Without it LangSmith answers 403. The PR
  report's experiment link reads the same three variables.

With the key set:

```bash
lgcov import langsmith --dataset support-qa --out cases.json
lgcov record --inputs cases.json
```

- **`cases.json`** holds each example's inputs, oldest first.
- **`cases.langsmith.json`**, written beside it, holds each example's id and reference
  outputs, in the same order.
- **`--limit N`** imports at most N examples, and **`--split NAME`** imports only that
  split.
- **Without the key**, it imports nothing and exits 2.
- **`--traces`** imports recent root runs instead of a dataset. `--project NAME` or
  `LANGSMITH_PROJECT` is required:  
  `lgcov import langsmith --traces --project support-prod --limit 3 --out .lgcov-langsmith-traces/cases.json`  
  (that folder is gitignored).

### Cases from a LangSmith replay

`lgcov import langsmith --replay` reads a `langsmith replay --format json` report and keeps
a trace only when every copy of it replayed as `fixed` or `passes`. It is read-only. Failing
cases are left out because `lgcov record` stops when a node raises. The inputs are
production data.

```bash
langsmith replay --project support-prod --format json -- python replay.py > replay.json
lgcov import langsmith --replay replay.json
lgcov record --inputs .lgcov-langsmith-traces/replay-cases.json
```

The default output folder is gitignored. Record those inputs on the **fixed** commit.

The PR report links the LangSmith experiment that ran on the commit it checked:

```yaml
langsmith:          # lgcov.yaml
  dataset: support-qa
  link: true        # false: no link, and no LangSmith call at all
```

- **Which experiment.** It's the newest one on that dataset whose `metadata.git.commit` is
  the commit lgcov tested or the PR's head commit. LangSmith's `evaluate()` records that
  field. If no experiment ran on either commit, the report says nothing.
- **The key.** Put `LANGSMITH_API_KEY` in the job's `env:` from a secret.
  - ⚠️ With one job, that job runs the PR's code, which can read the key. Only do this if PR
    authors are trusted: no fork PRs, no outside contributors. With
    [two jobs](#two-jobs-so-the-prs-code-cant-touch-the-verdict), it goes in the job that decides.
  - Without it, the report says so in one line. Fork PRs get no secrets, so they always
    hit this case.
  - A LangSmith outage is a ⚠️ line.
  - Neither changes the exit code.
- **In a public repo,** the link in the PR comment reveals your LangSmith workspace id.
  Opening it needs a LangSmith login.

## Use in your repo

Record a baseline first (see Quickstart), commit `lgcov.yaml` and your cassettes,
then add this workflow:

```yaml
name: lgcov
on:
  # Not pull_request_target: the Action runs your PR's own graph code.
  pull_request:
  push:
    branches: [main]  # main's runs record the coverage baseline PRs compare against
concurrency:
  group: lgcov-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: true
permissions:
  contents: read
  pull-requests: write
  actions: read  # to download main's coverage baseline
jobs:
  lgcov:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: AMOHYZ/langgraph-regression-guard@v0.7.0
        with:
          fail-on: root-drift  # root-drift (default) | any-drift | never | harmed-root
```

- Each PR gets one report comment, updated in place on every push. PRs from forks get
  a read-only token, so there the report goes to the job summary instead.
- On a PR, `lgcov.yaml`, the taxonomy and the bands are read from the base commit, so a PR
  can't change what grades it. Its edits apply after it merges. The first PR that adds
  `lgcov.yaml` is advisory: it uses its own policy, exits 0 and claims no SHIP. Before the
  comment is posted, `lgcov verify-result` checks the result against the commits and that
  policy. On a mismatch no verdict is posted and the run exits 2. What this does and doesn't
  stop: [docs/trust-boundary.md](docs/trust-boundary.md).
- **`fail-on` default is `root-drift`:** any behaviour change that names a root fails the check.
  That is intentional: the default gates on drift, not on measured harm. `any-drift` also fails
  on propagated nodes. `never` never fails on drift. **`harmed-root`** fails only when a
  root is *harmed* by lgcov's own KPIs or code checks that **observe** that root's output or
  something downstream (a blocking KPI BLOCKs, or an observing code check newly fails). Roots
  no observing check covers are *unmeasured*: `needs_human`, never a pass — including when only
  a same-node `node_visited` / `node_not_visited` (or an upstream-only check) is present; the
  comment names the reason. Roots whose observing checks ran and none failed are *no harm
  seen*: under `harmed-root` they do **not** fail (pass / exit 0 when every root is
  no-harm-seen). Harm status never reads a synthetic truth label; `classify` still only names
  drift roots. Which check kinds measure a root: [docs/gate.md](docs/gate.md).
- A node is root when its own code changed and it still drifts when run again, offline, on the
  input the cassette recorded for it. `root-drift` also fails on the nodes lgcov can't clear: a
  changed node that reaches for the network (a model call can't be told from noise yet) and drift
  no changed node explains. So `root-drift` and `any-drift` still fail nearly the same PRs.
- A node whose conditional edge's router changed is root as well, when a node drifts after it:
  its row reads `root (routing change at classify)`. A baseline recorded before this holds no
  router fingerprint, so re-record it to get this label. Until then the first drifted node is
  inconclusive, as before. lgcov doesn't check that the route itself changed.
- The report includes coverage of the replayed runs, e.g. `Coverage: Nodes 75% (−25% vs
  main) · Edges 60% (±0)`, and lists nodes main reached that this PR doesn't. Pushes to
  `main` upload it as the `lgcov-coverage` artifact; until one exists, PRs show "no
  baseline yet". A missing or unreadable baseline is a warning, never a failure. Node
  coverage under `thresholds.min_node_coverage` fails the run (exit 1), and the report
  lists the nodes no run reached.
- Unchanged nodes are served from the cassette; `live: true` runs every node live.
- A node whose code is unchanged but whose input no longer matches the recording has
  diverged. `on-divergence: flag` (the default) runs it live and marks what ran after
  it, `live` runs the rest of that run live, and `fail` leaves the node and the rest of
  the run not checked. `budget-seconds` stops starting live node calls once the run is
  projected to take longer, and the nodes it stops before are not checked either. A node
  not checked is INCONCLUSIVE: never a fail, never a harness error.
- A node only one side ran is root when the other side's graph doesn't have it: the PR added or
  removed it. A node in both graphs that a run stopped reaching is propagated when a root or a
  changed router before it explains the run. **Limit:** `lgcov ci` doesn't know base's graph
  yet, so a node only the PR reached, which no baseline run ever reached, reads inconclusive
  whether the PR added it or newly reached it. It blocks under `fail-on: root-drift` either
  way. The label becomes precise once the baseline recording holds the graph's node names; a
  fix is in progress.
- A node's retry policy and error handler work as they do outside lgcov. Each attempt that
  raised counts as a live call and the report names the node, because what the attempt did
  before raising, like a write, still happened.
- Under its heading, the report sums up the run in one line, e.g.
  "1 of 2 runs touched · 1 worse (`order_lookup_runs` 1) · root node: `classify`": the runs where
  a node drifted, the runs a KPI's judge scored lower than on the base (each KPI's count in
  brackets, or "no KPI judged"), and the first touched run's root node, with "+N more" when other
  runs have another.
- The report ends with where the time went, e.g. `⏱ 42 s · agent 31 s (3 live / 1 served)
  · judges 9 s (12 calls, 1.4k tokens) · budget 90 s`.
- Two tiers. `pr` (the default) serves unchanged nodes, judges each case once, skips
  `judge: llm` KPIs (shown as "nightly only") and has a 90 s budget. `nightly` runs every
  node live with every judge, k from `samples_per_case` (3 if unset), no budget, and
  uploads its report as the `lgcov-nightly` artifact, which PRs link. Run it on a schedule:

  ```yaml
  on:
    schedule:
      - cron: "0 3 * * *"  # the nightly tier, on main
  # ...the same job as above, with:
        - uses: AMOHYZ/langgraph-regression-guard@v0.7.0
          with:
            tier: ${{ github.event_name == 'schedule' && 'nightly' || 'pr' }}
  ```
- With `taxonomy:`, the run also gates the taxonomy's KPIs on the replayed outputs (see
  [The gate](#the-gate-ship-block-or-inconclusive)) and adds the table to the report, at
  most 200 model judge calls per run. `judge: jev` KPIs read `JEV_API_URL` and
  `JEV_API_KEY`: set them in the job's `env:` from secrets. ⚠️ With one job, that job runs
  the PR's code, which can read them. Only do this if PR authors are trusted: no fork PRs, no
  outside contributors. With [two jobs](#two-jobs-so-the-prs-code-cant-touch-the-verdict), they
  go in the job that decides.
- Outcomes and exit codes are in the table below.
- The run locks the commits it compares. It records the base checkout's HEAD and the PR's
  at the start, and the report prints both:
  "🔒 Locked for this run: base `88a0be8`, candidate `fec0c00`."
  - If either moves before the run ends, the run gives no verdict: INFRA_ERROR.
  - The lock sees commits only. Uncommitted changes at the start add "⚠️ uncommitted
    changes, not covered by the lock", a warning that never fails the run.
  - A move and a move back between the two reads goes unseen.
  - Outside a git checkout the run isn't locked, and the report says so.
  - `lgcov judge` locks the candidate the same way. Its base is the cassette in that
    checkout.
- Inputs, all optional and falling back to `lgcov.yaml`: `graph-entrypoint`,
  `cassette-dir`, `taxonomy` (turns on the KPI gate; `taxonomy_path` isn't read here),
  `fail-on`, `fail-on-inconclusive`, `on-divergence`, `budget-seconds`, `tier`,
  `python-version`, `github-token`, `live`, `mode`, `approved-by`, `ci-status`, `phase`. Outputs:
  `report-path`, `root-drift-count` (inconclusive nodes included), `propagated-drift-count`,
  `inconclusive-count`, `first-drift` (each run's first node to drift), `verdict` (`pass`, `fail`,
  `needs_human`, `error` or `advisory`).
- Runs on Linux and macOS runners.

### Two jobs, so the PR's code can't touch the verdict

The workflow above runs the PR's code in the job that posts the verdict, so that code can read any
key in the job and interfere with the result. The `phase` input splits it in two:

```yaml
name: lgcov
on:
  pull_request:
  push:
    branches: [main]
concurrency:
  group: lgcov-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: true
jobs:
  lgcov-candidate:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: AMOHYZ/langgraph-regression-guard@v0.7.0
        with:
          phase: candidate  # runs the PR's code and decides nothing
  lgcov:
    needs: lgcov-candidate
    if: ${{ !cancelled() }}
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
      actions: read
    env:
      JEV_API_URL: ${{ secrets.JEV_API_URL }}
      JEV_API_KEY: ${{ secrets.JEV_API_KEY }}
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.base.sha }}  # empty on a push: that commit
      - uses: AMOHYZ/langgraph-regression-guard@v0.7.0
        with:
          phase: evaluate  # decides from what the other job uploaded; installs no project
```

- **Require the `lgcov` check.** The candidate job passes whatever it finds.
- **Keep `if: ${{ !cancelled() }}`.** GitHub counts a skipped required check as passing, so without
  it, a PR whose code kills the candidate job would pass.
- **Give both jobs the same inputs.** A different `tier` gives no verdict, and so does a
  candidate job checked out at another commit: use a plain `actions/checkout` there.
- **Keys.** The judge keys and `LANGSMITH_API_KEY` go in the job that decides. A changed node that
  calls a model needs its key in the candidate job, where the PR's code can read it. That is your
  call, for trusted authors only. With no key the node raises, which reads as an agent failure and
  exits 1, as on a fork PR.
- **Other setup.** Steps your project needs before it runs, like a database, go in the candidate job.
- **The Action's version.** It has to be one with `phase`. An older one warns about the unknown input
  and runs the whole gate in each job, so the job on the base would pass without looking at the PR.
- **The artifact.** `lgcov-candidate` holds each run's live outputs for a day, and anyone who can
  read the repo's Actions can download it. Treat those outputs as you do a committed cassette.
- **What this can't stop.** The candidate job's upload is the PR's code's word for what it did, so
  code written to attack the gate can still report a clean run. A same-repo author can also edit the
  workflow itself. [docs/trust-boundary.md](docs/trust-boundary.md) has the full list.

### Review from the PR

A maintainer can answer the report with a comment, and a workflow turns it into one commit on the
PR's branch. [docs/review.md](docs/review.md) has the workflow, who can run it and every refusal.

1. **Require the check of the job that decides first.** No workflow runs on the bot's commit, so it
   has no lgcov result until someone pushes. Without the required check, it can be merged ungated.
2. `/lgcov accept respond` makes the node's outputs on this PR the baseline, from the candidate
   job's file for the head, so you accept what the report showed. `/lgcov accept all` takes every
   drifted node.
3. `/lgcov reject` puts the PR's cassettes back to the base's, undoing an accept.
4. `/lgcov override --kpi tone --case run-0/respond --label pass` saves a label where the judge
   was wrong, as `lgcov review override` does. The report lists the cases a model judge scored
   lower, and the judge's label comes from the report itself.

It needs the two-job layout above, and lgcov 0.5.0 or later, which ships `review/action.yml`. A
fork PR, or one that touches `.github/` or an action file, gets the commands to run locally instead.

### Outcomes

[docs/verdict-actions.md](docs/verdict-actions.md) gives every outcome's PR comment headline,
the reviewer's next step and the exit code, including what `mode`, `approved-by` and
`ci-status` change.

| Outcome | Exit | When |
|---|---|---|
| PASS / SHIP | 0 | No drift that `fail-on` cares about, and every blocking KPI, if there is one, is SHIP. |
| AGENT_FAIL / BLOCK | 1 | Drift that `fail-on` cares about, a blocking KPI is BLOCK, a blocking code check newly fails (even if a re-baseline in the PR hides it), node coverage under `thresholds.min_node_coverage`, or a node in the PR's graph raised; the report names the node (a router by its function name, a node inside subgraph `sub` as `sub.inner`). A node that raises is AGENT_FAIL even with `fail-on: never`: `fail-on` governs drift only. |
| INCONCLUSIVE | 0, or 1 with the switch | A blocking KPI is neither SHIP nor BLOCK (the KPI table shows the cases it still needs), its judge abstained, or replay left nodes not checked: a divergence with `on-divergence: fail`, or a budget hit. Shown as "⚠️ No decision: needs_human". GitHub's green tick on exit 0 is not a pass, so the comment says that and the Action adds a warning. `fail-on-inconclusive: true` (or `gate.inconclusive_blocks: true`) makes it exit 1. |
| INFRA_ERROR | 2 | Install, graph import, a missing or broken cassette, network trouble (`TimeoutError`, `ConnectionError`, `httpx.TransportError`) in a judge or a node, a blocking KPI left with no valid judgment on a side, or the base or candidate commit moved during the run (then no verdict at all, even a BLOCK), or a candidate job that left no result the job deciding can use. Reported as "⚠️ Harness error, not a regression", naming the node when it came from one. |

A regression found in the same run wins over a judge's infra error: exit 1. An infra error
wins over INCONCLUSIVE: exit 2. With `mode: advisory`, every exit 1 becomes 0, and an infra
error still exits 2.

`lgcov selfcheck` checks this classification. It runs the harness on fixtures whose
outcome is known (`tests/fixtures/selfcheck/`: a real refactor that must PASS; a prompt
change, a crashing node, a crashing router and a crashing node inside a subgraph that
must be AGENT_FAIL with the right root; and a missing cassette that must be
INFRA_ERROR), prints expected vs actual, and exits 1 on any mismatch. CI runs it as its
own job on every push.

### Lint the graph

`lgcov lint` reads the graph's shape before anything runs and prints one line per
finding (severity, node, a one-line fix), then `🧹 Lint: N warnings`:

- warn: a node unreachable from START; a router or an edge naming a node that doesn't
  exist; a node no run in `<cassette_dir>/baseline.json` reached.
- info: a node no KPI in the taxonomy names.

```bash
lgcov lint examples/demo_agent  # a folder: its graph.py, cassettes/ and taxonomy.yaml
```

Warnings never block: it exits 0, or 1 with `--strict`. `lgcov ci` runs it before replay
and puts the 🧹 line in the PR comment, with the findings under it. LangGraph's
`compile()` already refuses a router or an edge naming a node that doesn't exist, so on
a compiled graph those two checks only catch a snapshot that skipped it.

## Judge KPIs locally (L2)

`lgcov judge` runs a taxonomy's judges k times per case, on the recorded outputs and on a
fresh replay, and gates each KPI with a paired test (below):

```bash
lgcov judge --taxonomy examples/demo_agent/taxonomy.yaml --samples 3
```

- `--from-runs DIR` judges the `base.json` and `head.json` that `lgcov bench --keep-runs`
  saved in DIR. Nothing is replayed and no graph is loaded, so the agent makes no call; a
  model judge still makes its own. The pair is compared with lgcov.yaml's `ignore_paths`.
- A `code` judge can assert the order of a run's steps. The names must appear in this order;
  other nodes or tools may come between:

  ```yaml
  - name: looks_up_before_answering
    failure_mode: skips_the_lookup
    node: respond
    judge: code
    description: An order question is classified, looked up, then answered.
    rubric: Did the run visit classify, lookup_order and respond in that order?
    check: {type: node_sequence, nodes: [classify, lookup_order, respond]}
    # or: check: {type: tool_sequence, tools: [search, fetch]}
  ```

  Both checks read the whole run today, whatever `node:` says. A name that neither the
  base's recorded runs nor the PR's graph has (a typo, or a node that wasn't in the base
  runs) is reported as not checked and never fails a PR; a name the base had
  and the PR removed fails the check.
- pass@k: at least one of a case's k samples passes; pass^k: all of them do. A case is
  flaky when it's pass@k but not pass^k. Flakiness is shown as ⚠️ and never changes a
  verdict; an infra error doesn't count toward k and is never a fail.
- It prints the planned number of judge calls (2·n·k per KPI) first, and refuses to
  make more than `--max-calls` (default 200) calls to model judges.
- Cost per KPI: ms and tokens per judgment, and totals. Tokens come from the judge's
  `usage` (`input_tokens`/`output_tokens` or `prompt_tokens`/`completion_tokens`);
  code judges cost 0, and "—" means the judge reported none.
- `samples_per_case` in `lgcov.yaml` sets k; `--samples` overrides it. The demo's
  `fake` judge has a seeded flaky mode, so its table shows a real ⚠️ row.

### Draft a taxonomy from traces

Draft, don't trust: every proposed failure mode needs a human approval before it can gate.

```bash
lgcov taxonomy draft --description team.md --traces traces/*.json \
  --out docs/taxonomy.draft.yaml --client my_llm.py:Drafter
lgcov taxonomy approve skips_order_lookup --reviewer ahmed  # one entry at a time
lgcov taxonomy check docs/taxonomy.draft.yaml               # exit 1 while one is pending
```

- A trace is `{"id", "nodes", "tools", "failure": {"node", "kind", "note"}}`; one with no
  `failure` passed. Failing traces are grouped by exact signature (`failure.node` and
  `failure.kind`), one failure mode per group.
- The client writes each mode's and KPI's text. lgcov ships none: `--client` names a
  class or function, in your file, that makes one with a `propose` method.
- lgcov picks the judge: `code` when a tool or node check tells the group from the
  passing traces (a tool every passing trace calls and none of the group does, say),
  `jev` otherwise.
- Every entry is `review: pending`, with `evidence` (the trace ids) and a one-line `why`.
  Approving a failure mode approves its KPIs too, and records the reviewer.
- Run again, it adds only new signatures and keeps every entry already in the file.
- A pending entry makes `lgcov taxonomy check`, `lgcov judge` and `lgcov ci` refuse the
  file.

### The gate: SHIP, BLOCK or INCONCLUSIVE

Each case is judged on base and on the PR, so its two scores pair up: d = PR − base, with
a case's k samples averaged first. Per KPI, against a non-inferiority margin δ:

- **BLOCK** (exit 1): the whole 95% CI of Δ is below 0, Δ ≤ −δ, and the adjusted p is
  under α. A BLOCK the judge isn't confident of (mean confidence under 0.7) is
  INCONCLUSIVE instead.
- **SHIP** (exit 0): the CI's low end is above −δ, so any drop is smaller than δ. With no
  discordant pair (every case scored the same on both sides, as replay makes an unchanged
  KPI), the drop is at most 3.69/n (−ln(α/2)/n, times the score range for graded KPIs), so
  identical sides SHIP from 74 cases at δ = 0.05.
- **INCONCLUSIVE** (exit 0, or 1 with the switch): neither; or a NaN; or a graded KPI's
  zero-width CI with Δ ≠ 0 (every case moved the same way, so there's no spread to judge by). A ⚠️ row
  says how many more cases it needs: N* is the number needed to detect Δ at α and the set
  power (Kotawala 2026, Eq. 6, for paired binary outcomes), or the 74 identical cases.

What SHIP and BLOCK guarantee, in one paragraph: [docs/gate.md](docs/gate.md). The PR
comment prints it under the gate table.

How it's computed:

- A binary KPI with k = 1 gets an exact McNemar test; graded scores or k > 1 get a paired
  sign-flip test (exact up to 20 cases). The CI is Tango's score interval for a binary KPI
  and a seeded BCa bootstrap for a graded one; MDE is the smallest drop this many cases detects, two-sided like the CI.
- Finding a drop and ruling one out take different numbers of cases. At p = 0.80, ρ = 0.3,
  α = 0.05 and power 0.8, detecting a true 0.05 drop takes 765 (`required_n`, which sizes
  N*); showing the PR is at most 0.05 worse, when it isn't worse at all, takes 704
  (`ni_required_n`). 765 is a detection number, not a non-inferiority or harm one.
- A blocking KPI's N* is sized at α/K_gate, the strictest level Holm tests at, so with 3
  blocking KPIs the 765 becomes 1021. An advisory KPI's N* and every MDE stay at α.
- ρ, the correlation of base and PR outcomes per case, comes from their 2×2 table of
  pass/fail (`rho_from_2x2`), never from two baseline runs. It is undefined when a side
  never varies, and then it drops out of σ_d.
- p is adjusted with Holm across the blocking KPIs and Benjamini–Hochberg across the
  advisory ones, so adding KPIs doesn't add false alarms. Advisory KPIs never fail a PR.
  Holm's family is K_gate: every KPI the run judges that `gate` and the bands leave
  blocking, counted before any judging, so one with no paired case still counts, as p = 1.
  The table's footnote prints it.
- The old outcome names stay as aliases: `pass` = SHIP, `fail` = BLOCK, `needs_human` =
  INCONCLUSIVE; `infra_error` stays its own path.

```yaml
gate:                          # lgcov.yaml; these are the defaults
  alpha: 0.05
  power: 0.8
  margin: 0.05                 # δ; a KPI's own `margin:` in taxonomy.yaml wins
  advisory_kpis: []            # or blocking_kpis: [...]; by default every KPI blocks
  inconclusive_blocks: false   # true: INCONCLUSIVE exits 1, like --fail-on-inconclusive
  uncalibrated: advisory       # a model judge with no labels; or flag
```

Per node and slice. The report never gives only a mean: after the KPI table it has one table
per node, a row per slice (the KPIs' failure mode) and the node's total when it has more than
one, each pooling its blocking judges' paired cases into one test. The overall verdict is the
worst group's. A group is thin, "⚠️ thin (n=6, need 93)", when it has fewer cases than it needs
to detect a drop of its margin at power 0.8 (with no discordant pair, the identical cases that
rule one out), and a thin group can't block on its own: its BLOCK is INCONCLUSIVE. Nor does a
group go further than its KPIs: its BLOCK stands only when one of them blocks on its own,
Holm-corrected ("⚠️ pooled drop, no KPI blocks on its own" otherwise), and its SHIP only when
every one of them SHIPs. A KPI's own BLOCK still blocks. `report.group_by: [node, slice]` in
`lgcov.yaml` chooses the grouping; `[]` turns it off. Graph-structural coverage criteria are
future work.

Planned: sequential stopping (mSPRT), to stop judging once a KPI's verdict is clear.

To fix the **gate** plan across several runs, lock a **gate round**. `lgcov round new` writes
`lgcov-round.yaml` at the repo root: the cases, the judge, each KPI's margin, α, power, K_gate and
the candidate commits. `lgcov guard` exits 2 if any of it moved or the commit isn't a locked
candidate. `exposure.json` records which judge versions and candidates saw each case, across gate
rounds. The Action doesn't run this yet: [docs/round.md](docs/round.md).

**"Round" also means a [benchmark round](docs/benchmark-rounds.md)** (`lgcov round init` / `lock` /
`check`, with its own path and `exposure.jsonl`). Same verb prefix, different files and purpose —
neither command family reads the other. Prefer "gate round" or "benchmark round" when you mean one.

### Calibrate judges against human labels

`lgcov calibrate` compares each judge with human labels: every CSV under
`calibration/labels/` (columns `case_id, judge_id, judge_label, human_label`, plus optional
`judge_confidence`, `question_form`, `labeller`, `labeller_id`) and the overrides in
`calibration/overrides.jsonl`. Stats use `labeller=human` only by default;
`--include-agent-labels` also counts `agent` and `blind-pack` (never `unknown`). Name CSVs
to read those instead; `--taxonomy` gives each KPI's labels (default `pass` / `fail`).

```bash
lgcov calibrate   # the demo: 40 synthetic labels in calibration/labels/demo.csv
```

- A failure is the positive class. TPR: the share of human-failed cases the judge catches;
  TNR: the share of human-passed cases it clears. Both with Wilson 95% intervals.
- Cohen's κ with a seeded bootstrap interval, and the labels needed for κ ±0.10.
- With confidences: the Brier score, accuracy at each confidence the judge actually gives
  (the pile-up at 1.00 on its own), one temperature per question form (never pooled), and
  from 50 labels on, the P(fail) cutoff with the best cross-validated balanced accuracy.
- An override counts as a label only when it names its KPI and the judge's label; older
  overrides are skipped and counted.

It also writes each judge's band to `calibration/bands.json`, kept in the repo so a band
moves in a reviewed diff. `lgcov judge` and `lgcov ci` read it (`--bands` to point
elsewhere):

| band | when | what the judge can do to a PR |
|---|---|---|
| blocking | the lower bounds of the TPR and TNR intervals both reach 0.80 | BLOCK it |
| flag | both point rates reach 0.80, a lower bound doesn't | stop it as INCONCLUSIVE at most |
| advisory | anything less, or no labels | show ⚠️ rows, never fail it |

- Code judges always block: they are deterministic, so a check that passed on the base and fails
  on the PR exits 1 on one case, whatever the paired test says. [docs/gate.md](docs/gate.md) has
  the false-alarm risk and how to opt a check out.
- A model judge with no labels is advisory (`gate.uncalibrated: flag` makes it a flag), and
  the report says so at the top: "⚠️ 1 of 2 judges uncalibrated: no model judge can block
  this PR. Run `lgcov calibrate`."
- Each model judge that can't block gets one line under it saying what it still needs, the
  band rule first: "`tone` (advisory): needs 5 more agreed failures (11 of 16); κ ±0.10: 61
  more labels (46 of 107)." The counts are bands.json's `agreed_failures` and
  `agreed_passes`; a file written before they existed says to run `lgcov calibrate`. A
  judge that has both counts is held by its TPR and TNR bounds, and its line says that
  instead of asking for labels.
- Blocking takes at least 16 human-failed and 16 human-passed cases with no disagreement:
  at 16/16 the Wilson lower bound is 0.806. In practice, start as Hamel Husain recommends,
  with about 100 diverse traces ([AI Evals FAQ](https://hamel.dev/blog/posts/evals-faq/)).
- `jev_timeout_s:` in `lgcov.yaml` is how many seconds a Jev judge waits for each of its two
  attempts (default 10). Raise it when a case is long, such as a whole report with its notes:
  an attempt that times out is retried once, and the service may charge for both.
- `jev_model:` in `lgcov.yaml` pins the model Jev judges call (default `jev-latest`), and
  bands.json records the one the labels came from. When they differ, the Jev judges' bands
  drop to flag, with a warning, until `lgcov calibrate` runs again.
- The demo's 40 synthetic labels land on flag on purpose: 18 of 20 failures caught, 19 of 20
  passes cleared, an overconfident question form, and 107 labels needed for κ ±0.10.

#### Overrides move bands, through git

1. A PR's report shows a verdict you disagree with, say `answer_states_order_status` passing
   `run-0/respond`.
2. Override it:

   ```bash
   lgcov review override --kpi answer_states_order_status --case-id run-0/respond \
     --judge-label pass --human-label fail --reviewer you --note "drops the order status"
   ```

   The override is saved to `calibration/overrides.jsonl` as a label; when you disagree with
   the judge, the case goes to `calibration/cases/<kpi>.jsonl` too; and the bands are
   recalculated, printing any move: "Judge `answer_states_order_status`: flag → advisory
   (n 42 → 43, lower TPR 0.61 → 0.58)."
3. Commit `calibration/` with the PR. Its report lists the band changes against main under
   "Judge calibration". Nothing is committed for you.
4. The next PR gates with the new bands, and every PR re-judges the saved cases: "the judge
   agrees with the human on 1 of 3 saved cases", with ⚠️ "judge drifting from human labels"
   when that falls under half of at least 4. Saved cases check the judge; they never change
   the gate.

- A band moves up only once the judge has 16 agreed failures and 16 agreed passes; it moves
  down at once.
- One label per case and reviewer: overriding the same case again replaces your earlier
  override, while a second reviewer's counts on its own.

### One record per PR run

On a PR, `lgcov ci` appends one JSON line per run to `.lgcov/metrics.jsonl`, in the directory
it runs in (`--metrics-out` to put it elsewhere): the PR, the verdict, wall time, cases,
samples per case and judge calls. The PR is named from `GITHUB_REPOSITORY` and `GITHUB_REF`,
or `--pr owner/repo#12`; a local run, a push or a nightly names none, so nothing is written.
Overrides, spend, labels added and time to node are not known to the run and are yours to fill in.

```bash
lgcov metrics summary .lgcov/metrics.jsonl
```

- A PR that ran several times counts once, as its last run.
- A run that never got as far as timing records 0 seconds, and the wall-time percentiles
  leave those out ("known on 3 of 4 checked PRs").
- A hosted runner discards the file when the job ends, so on a PR the Action uploads it as
  the `lgcov-metrics` artifact: one line, that run's. It isn't a history: download the
  artifacts of the runs you want and concatenate them before `lgcov metrics summary`. A
  project whose own lgcov is older than the record writes none, and nothing is uploaded.

## Development

```bash
cp .env.example .env   # fill in JEV_API_URL / JEV_API_KEY for L2/L3
uv sync
uv run pytest          # offline: fake judge, no network calls
uv run graph-diff old.json new.json   # node/edge diff of two graph snapshots
uv run python -m lgcov.docs_lint      # docs/banned-phrases.txt and the tagline; CI and pre-commit run it
```

## Roadmap

- Sequential stopping (mSPRT) for the KPI gate.
- Case pools: optimiser and gate folders with `lgcov pools check` and `lineage.json`
  ([docs/pools.md](docs/pools.md)). Audit sampler:
  [docs/audit-sample.md](docs/audit-sample.md).
- Eval pools as an input alongside the baseline cassettes.
- An adoption path for each change: eligible → human approval → baseline update → merge →
  deploy.

More planned work is in [the one-pager](docs/guard-one-pager.md#planned-not-on-main-yet)
and [Why lgcov](docs/why-us.md).

## License

MIT — see [LICENSE](LICENSE).
