# Changelog

## Unreleased

- **`lgcov bench --from-runs` reads a bench file's `ignore_paths`.** The saved-runs scorer
  compared every field, whatever lgcov.yaml masked for `lgcov ci`. A benchmark's yaml can
  now list JSON pointers (`ignore_paths: [/messages/*/content/*/extras/signature]`) that
  `--from-runs` masks.
- **A live `lgcov bench` and `lgcov judge --from-runs` mask `ignore_paths` too.** A live bench
  masks the bench file's paths in head's replay, the probes of changed nodes and
  `--noise-repeats`. `lgcov judge --from-runs` compares the saved pair with lgcov.yaml's paths,
  as `lgcov judge` compares a replay.
- **Input-aware reflection checks (T343).** `python -m lgcov.input_aware CASSETTE.json`
  scores recorded `reflect_on_summary` steps from local-deep-researcher at `24db21f`
  using `input.research_topic`, `input.search_query`, and `output.search_query`.
  Missing keys fail loudly. Fallback queries (`Tell me more about …`) are out of
  scope. A check is a candidate only if its miss rate on in-scope steps is in
  [0.10, 0.60] inclusive; outside that band it is DROP. Thresholds stay 1 shared
  word and similarity 0.8 and are not tuned. A candidate is KEPT only after Ahmed
  agrees on the 10 hand-read cases; the code cannot mark it kept. `--write-md PATH`
  writes one section per check with a seeded (343) stratified sample of up to 5
  fail and 5 pass in-scope steps. Gate step-input wiring is T358, not this change.
- **`lgcov cassette record-stale`.** Re-records the baseline in memory, lists per-run
  node field adds, removes and changes paired by occurrence, and writes only with
  `--write`. Dry-run prints cassette directory hashes. Timing, token and cost fields
  are masked through the same `key_view` path replay uses (`ignore_paths` and
  `mask_volatile_in_key`). Use it instead of `cassette accept` when step counts differ
  or you want to review the diff before writing.
- **`lgcov import langsmith --traces` lists runs with POST `/api/v2/runs/query` (T357).**
  Moves the traces query from v1 POST `/runs/query` to v2. The body sends
  `project_ids`, `is_root`, `page_size`, uppercase `selects`, and an explicit
  `min_start_time` of now minus 14 days (LangSmith default retention; v2
  otherwise keeps only the last 24 hours). A 410 is reported as endpoint retired.
- **`lgcov import langsmith --traces` lists runs with POST `/runs/query` (T357).**
  GET `/runs` now answers 405. `--project` is a project name, resolved with
  GET `/sessions?name=`; without it, `LANGSMITH_PROJECT` is used. `--limit N`
  is the N most recent root runs, then sorted oldest first.
- **Audit sampler (T138).** `lgcov audit sample` draws a diagnostic set
  (controls, disagreements, abstentions) or a seeded representative set from
  calibration labels. Rates below a Wilson lower bound of 0.80 are `not
  eligible`. Empty classes print as empty. Representative draws may stamp
  `audit_draw` on `lineage.json`. Budget interval widths in
  [docs/audit-sample.md](docs/audit-sample.md) are computed with `stats.wilson`.
  No auto-labelling, LLM judges, or UI.
- **`lgcov path-cost`.** Paired HEAD vs BASE step count, convergence, pass rate,
  and recorded wall time per taxonomy slice (`failure_mode`). Latency uses
  durations saved at record time; existing recordings have no durations, so
  latency prints n/a with the source label rather than estimating. Pass is
  judged from code checks when `--taxonomy` is given; otherwise it is unknown
  and the run is excluded as incomplete. Duration and tokens are left out of
  cassette hashes and edit detection. Informational only: `lgcov ci` and
  `lgcov propose` defaults and exit codes are unchanged.
- **Behaviour change: `lgcov propose` defaults to `--fail-on harmed-root`.** Propose
  no longer blocks a root that no check sees getting worse. A harmed root is
  `blocked`; drift with no harm seen, unmeasured drift, and too-few-case
  inconclusive observing checks are `needs_human` (exit 0 unless
  `--fail-on-inconclusive`). `--fail-on root-drift` still blocks any root.
  `lgcov ci` and `lgcov replay` defaults are unchanged.
- **`lgcov propose --ref` runs the candidate in its own folder.** Candidate load and
  node runs use the unpacked `--ref` tree as the current folder, so a relative open
  such as `prompt.txt` reads the candidate file. lgcov's config, cassettes, policy,
  and reports still come from the checkout.
- **`lgcov propose --ref` imports the candidate commit.** Modules that live in the repo
  are loaded from the unpacked `--ref` tree, including when that SHA is current HEAD.
  A leaked import from the current checkout exits 2. The candidate still uses the current
  Python environment (dependency changes are not installed).
- **`lgcov import langsmith --replay`.** Turns passing cases (`fixed` or `passes`) of a
  `langsmith replay --format json` report into `lgcov record --inputs` files, fetching each
  root run read-only. Duplicate traces are kept only when every copy passed; mixed results
  are left out. The request never sends `start_time`.
- **`lgcov propose --budget-seconds`.** `propose` used the pr tier's 90 s budget with no way to raise it, and its JSON didn't say when the budget stopped it. `reasons[]` now names the nodes left unchecked (T341).
- **`lgcov decompose`.** One row per node: facts, decides (routers / recorded `goto`), and today's KPIs. Folder form matches `lint`. No baseline: exit 0 with graph facts plus a missing-baseline line.
- **Lock bump.** `uv.lock` resolves langgraph **1.3.3**, langgraph-checkpoint **4.4.0**,
  langgraph-sdk **0.4.17**, and new sdk dep **meteorjson 3.13.0** (was langgraph 1.2.25 /
  checkpoint 4.3.0 / sdk 0.4.8). langchain-core stays **1.9.0**. `pyproject.toml` lower
  bounds unchanged (`langgraph>=1.2.16`). CI `checks` runs the locked 1.3.3 stack;
  parallel job `langgraph-1-2-25` re-runs the full suite after pinning 1.2.25 + checkpoint
  4.3.0 into the synced venv (core 1.9.0). Versions 1.2.16–1.2.24 remain allowed by the floor
  but are not tested in CI.
- **Human accept is gray, not green.** `lgcov review approve`, `lgcov cassette accept`, and
  `/lgcov accept` stamp one shared change-record Approval with `accepted_at` (UTC ISO),
  `expires_at` (default 30 days, max 90; `--expires-days` / `acceptance.expires_days`),
  approver, and covered nodes/KPIs. While active, the PR comment is
  `⬜ accepted, not proven` (`needs_human`, exit 0) with who and expires `YYYY-MM-DD`;
  covered KPI cells show the same gray text instead of 🟢 SHIP. Expired or legacy records
  without `expires_at` → `needs_human` reason `acceptance expired` (exit 0 by default;
  `fail-on-inconclusive` can make it exit 1). Plain `approved-by` still never turns a run
  green. Overrides still append one calibration label; the statistical verdict is unchanged.
- **TranscriptChannel (langgraph 1.3).** A three-node `TranscriptChannel` graph without a
  checkpointer records and replays content-keyed: unchanged code serves every node with zero
  drift; changing only B's prompt makes B root and C propagated, and C is never served stale
  (nodes and cassettes see the full message list — a checkpoint `_TranscriptRef` never reaches
  the cassette). The same graph with `MemorySaver` is `unsupported` (`checkpointer`), same as
  other checkpointer graphs. Tests run on the locked 1.3.3 stack; they skip when
  `langgraph.channels.transcript` is missing (CI job `langgraph-1-2-25`). Matrix row in
  `docs/validation/replay-audit.md`.
- **Calibration labeller provenance.** Each label records who produced it
  (`labeller`: `human` | `agent` | `blind-pack`; optional `labeller_id`). `lgcov calibrate`
  and bands default to human labels only; `--include-agent-labels` includes agent/blind-pack
  and sets `labels_used` on `bands.json` (schema version 2). Old files without the field load
  as `unknown` (excluded; one-line migration hint). Overrides always stamp `labeller=human`.
- **A/A gate footer source.** The KPI gate footer reads aggregated `(alarms, runs, date)` from
  `aa_false_alarms` in `lgcov.yaml` (default `docs/benchmark/aa-false-alarms.json`) and prints
  `A/A: x/n false alarms (95% CI …, source: …, date)`. Missing or invalid files print
  `A/A: not measured` (never a guessed rate). Gate decisions are unchanged.
- **T317 key_view message dicts.** Default serve matching now coerces allowlisted plain/role
  message dicts (`content` plus `role` or `type` in human, user, ai, assistant, system, tool)
  through the same `key_fields` path as `BaseMessage`, so LangGraph 1.3 run-derived message ids
  no longer miss the cache on that shape. Compare/normalize is unchanged; unknown roles and
  dicts without `content` still expose bare `id` in the key (T177).
- **T323 `add_messages` single-swap.** Send siblings on an `add_messages` channel fold with
  langgraph's reducer (same id replaces, new id appends) in base fan-out order. The worker is
  root only when swapping one sibling's head write back to its base write restores that fold,
  compared by message id, type, content, and tool_calls. Otherwise the worker is changed, not
  root. Before the fold, refuse with `unsupported`: `add_messages_id_collision` (two siblings
  write the same message id), `add_messages_remove` (`RemoveMessage` / `REMOVE_ALL_MESSAGES`),
  `add_messages_missing_id` (a message still has no id; lgcov does not invent one).
  `add_messages_swap` is retired. Custom reducers stay unsupported. Pairing is unchanged.
- **T318 Send-sibling attribution.** Same-name Send fan-out workers on an `operator.add`
  reducer pair base↔head by normalised payload hash (fan-out position only as a tie-break);
  unmatched siblings are added/removed, never root; the worker is root only when a single-swap
  fold restores the base channel. Custom reducers refuse with `unsupported`. Occurrence
  visit-count mismatches still clear labels except for those Send workers. Builds on #279
  Rule A. Credit: capitaharlock (forum 5392/9), BlameGraph (5392/10).
- **Floating tag `@v0`.** Now points at **0.7.0** (was 0.6.0). Consumers on `uses: AMOHYZ/langgraph-regression-guard@v0` move from 0.6.0 → 0.7.0.
- **Lock bump.** `uv.lock` resolves langgraph **1.2.25** and langchain-core **1.9.0**
  (was 1.2.16 / 1.6.13). `pyproject.toml` lower bounds unchanged. Demo #7 serve counts
  unchanged (2 live / 3 served; `--live` 5 / 0).
- **T308 product brief.** `docs/briefs/lgcov-product-brief-2026-12.md` — Dec 2026 facts
  from README / CHANGELOG / benchmark docs on main (0.7.0 PyPI, schema 2, T229, T284,
  ReplayGate row, G1–G6, real-PR n=1); unverified items marked.
- **T301 why-us.** Credit Holdout in Related tools; lead with root vs propagated and the
  in-repo override loop; demote calibrated judges to standard technique (per node / per KPI);
  fill the ReplayGate miss-rate cell from `benchmark-speed.md` (demo #7 + LDR-81 #81 only).
- **T300 message id upgrade.** A cassette recorded on langgraph 1.2.24 / langchain-core 1.8.x
  replays under 1.2.25 / 1.9.0 with zero drift and every node still served: default
  `BaseMessage.id` / encode-form `data.id` are ignored by compare and by `key_view`. A real
  content change still drifts and is labelled root. Covered by CI job `langgraph-1-2-25`
  (full suite on pinned 1.2.25 / checkpoint 4.3.0 / core 1.9.0).
- **T295 fixture pages not fetched.** Pinned keep-runs report which fixture `by_url` pages this run never requested (`grounding.json` `pages_not_fetched` with fixture-form URLs; markdown `fixture pages not fetched: N (base) / M (head)`). Informational only — not INVALID. Status 0 / 403 still count as requested. Record mode omits the line. `--from-runs` with a missing key prints `not re-checked (saved runs)` and does not recompute.
- Pinned benchmarks persist search failures as G2 and page failures as PAGE_ERROR, even when the agent catches them. A follow-on G1 remains visible after the page error, and saved runs retain the same grounding verdict.

- **T292 G6 page body cache (Rung 1e).** Record mode stores raw `response.text` under `.lgcov/page-cache/local-deep-researcher-81/` (or `LGCOV_PAGE_CACHE_DIR`) as `sha256(url).html` plus a `.meta.json` sidecar (status, content-type/encoding, exception type for status 0). The committed fixture stays hashes-only — bodies are never committed. Replay with the page stub on serves from the cache (**zero** live page GETs); G6 still hashes `markdownify(served_text)`. Status 0 re-raises the recorded exception type. Missing cache for a hashed pin or an unknown URL is INVALID. Others re-record locally to refresh the cache.
- **T292 G6 unstable pins (Rung 1c).** Record mode (`LGCOV_PAGE_RECORD=1`) fetches each 2xx URL twice; if the markdownify hashes differ, the fixture stores `{status: 200, reason: unstable}` with no sha256 (never either hash). Replay of that pin checks status only; a status mismatch still fails closed. 403 is unchanged (status-only, not counted as unstable). Grounding reports `unstable pages: N` and the row stays VALID as `partially grounded`. Replay serves cached bodies (Rung 1e); the fixture does not embed HTML.
- **T292 G6 page hashes.** 2xx `sha256` is utf-8 of `markdownify(response.text)` — the text `ollama_deep_researcher.utils.fetch_raw_content` feeds the agent — not raw HTML bytes. Extra script/cookie markup that markdownify drops does not drift the hash; different visible text does. 403 stays status-only; no HTML bodies are stored. Empty page fixture and hashed keep-runs are unchanged (Mac re-record after merge).
- **T291 G6 gaps.** A page only one side fetched is no longer INVALID by itself: a changed head searches differently (5 such pages on #81's 3 Dec replay), so base vs head compares only pages both fetched, and the fixture still checks every page on replay. A fetch that raises (timeout, DNS) is recorded as status 0 instead of not at all. A URL whose result changes within one side's own fetches (record, replay, live-probe repeats) is INVALID; the ledger used to keep only the last result. Drift between or within the sides now counts under `LGCOV_PAGE_RECORD=1` too; only the fixture check is skipped while recording. The bench clears `LGCOV_PAGE_HASHES`, which would have merged the per-side ledgers and skipped G6, and empties the per-side page ledgers and the search-miss and live-construction ledgers when a row starts, so a reused `--keep-runs` folder from a run that failed early can't mark a page changed or a clean row INVALID. The grounding section and `grounding.json` report how many pinned pages have status 0 (`pages_status_0` of `pages_total`), next to the recorded-empty count; reporting only, validity is unchanged.
- **T291 G6 page hashes (PR 2, pick B).** Pinned rows (`local-deep-researcher-81`) INVALID when live full-page fetches disagree: same URL different status/sha256 on base vs head, or unknown/mismatch vs `tests/fixtures/pages/local-deep-researcher-81.json` (`by_url` hashes only; committed seed is empty `{}`). 2xx store sha256 of raw `response.content` before the agent swallows 403; 403 is status-only and matches `{status: 403}`. `LGCOV_PAGE_RECORD=1` appends hash metadata, not HTML. Still needs the network; live pages drifting an old fixture to INVALID is intended. (A) HTML replay is later if CI must be offline. `--from-runs` INVALIDs when saved `grounding.json` `page_hashes` show a problem; no file still scores as `grounding: not re-checked (saved runs)`. Unpinned rows stay `grounding: not checked`.
- **T291 INVALID pinned bench rows (PR 1).** Search-pin rows (`local-deep-researcher-81` today) are left out of scores when replay is ungrounded: **G1** a fixture miss (ledger survives a subprocess even if the agent `except Exception`s and continues), **G3** any live `DDGS()` construction with `LGCOV_SEARCH_RECORD` unset. Unpinned rows are not checked (`grounding: not checked`) and keep today's scores. `--keep-runs` writes `grounding.json` (misses, live constructions, page hashes). `--from-runs` INVALIDs when that file shows a problem, and scores committed hashed runs that have no file with `grounding: not re-checked (saved runs)`. Exit 2 after every row finishes if any row is INVALID. Recorded empty `[]` in `by_query` is grounded (G4 dropped).
- **T290 LDR-81 search fixture pin.** Test pins committed `tests/fixtures/search/local-deep-researcher-81.json` (`by_query` n=7, sha256 `4b40ba2b…`, fail-closed on miss). Fixture `misses` is last-writer record-mode metadata (3 live-fetched queries), not unresolved-at-replay.
- **ReplayGate comparison (T283).** `docs/why-us.md` adds a table against ReplayGate 0.1.0 (declared `change.json`, DAG-only, declared deps, published miss rates).
- **Experimental (T195).** A judge FAIL counts toward the KPI only when the fail reason is lexically grounded in the report and notes; otherwise the sample is `needs_human`, never a pass. Jev choice payload unchanged.
- **T211 live probe.** `lgcov bench --live-probe` (off by default) re-runs only inconclusive nodes on recorded inputs, N=5, temperature 0 + fixed seed (Ollama $0). Decision: **root** if probe output differs from base beyond the A/A noise floor on the same inputs; **propagated** if probe on head-inputs matches base behaviour; **still inconclusive** if probe noise ≥ the drift. Prints N, noise floor, and drift per node. #81 **Before** (30 Nov live table, no live probe): root P 1.00 (1/1), R 0.33 (1/3), found root `finalize_summary` only. **#285 After was the no-search / empty-fixture path (do not treat as with-search):** same 1/1 and 1/3. **After (T289 with-search stub, 7 queries, pass 2 VALID, RECORD unset):** root P/R/F1 1.00/1.00/1.00, propagated 1.00; found roots `finalize_summary`, `reflect_on_summary`, `summarize_sources`. Live-probe N=5: `reflect_on_summary` floor 0.000 drift 0.722; `summarize_sources` 0.000 / 0.913; `web_research` 0.000 / 0.000 (both LLM nodes settled). A/A: no root; `web_research` not inconclusive. DDG queries stubbed; full-page fetches still live but byte-identical to seed (Ahmed G6b) — not cassette-replay of HTML.
- **Hashed #81 keep-runs (T289).** `tests/fixtures/bench_runs/local-deep-researcher-81/` is the Mac hashed pair (`base.json` / `head.json` / `*-nodes.json`); input/output/goto/router_state hashed as T162. `--from-runs` scores with no model text and no live call (`--from-runs` cannot `--live-probe`). Filled search fixture: `tests/fixtures/search/local-deep-researcher-81.json` (`by_query` n=7). **#285 After was the no-search / empty-fixture path (do not treat as with-search).** With-search After (pass 2, `runs-20261203-073719`): root P/R/F1 1.00/1.00/1.00; 30 Nov Before remains P 1.00 R 0.33 (`finalize_summary` only).
- **#81 search stub wraps `DDGS()`.** Fail closed unless `LGCOV_SEARCH_RECORD=1`; a fixture miss raises INVALID with the query (no live DuckDuckGo). The stub is installed on `duckduckgo_search.DDGS` / `ddgs.DDGS` before the graph loads.
- **Parallel sibling reducers.** Two nodes in one superstep that append to the same reducer key: root is fingerprint change plus own-output drift (T162 Rule A), never stream/`_run_root` order; a node that only reads the merged key is propagated. LangGraph `updates` already separates per-node outputs, so an inseparable merged-value `unsupported` path was not added.
- **T101-B #81 live record.** Mac keep-runs filled #81 Real PRs (root 1.00/0.33/0.50, propagated 0.00/0.00/0.00; Wilson on the counts); #163 abstained (precision undefined, recall 0/6). Search stub missed (live `DDGS()` on base and head). Hashed copies: T289.
- **T101-B real-PR precision.** `--fill-real-prs` scores `labels_reviewed` rows that have `expected.root`; empty-expected stays pending labels. #81 filled from the live keep-runs table; #163 abstained (precision undefined, recall 0/6); gemini #90/#35 remain labelled, run not recorded.
- **T171 packs.** Three real-PR label packs now carry `label_source: agent-panel-3` with three votes and a 2-of-3 majority per worksheet node.
- **Action pin.** Workflow examples use `@v0.7.0` (README one-job / nightly / two-job, `docs/verdict-actions.md`, `examples/demo_agent/.github/workflows/lgcov.yml`).

## 0.7.0 (2026-11-25)

Everything since 0.6.0 that landed on `main` (and T234 on this release branch). Behaviour / exit-contract changes first.

### Changed

- **Serving docs.** README.md:167-168 listed subgraphs and tool nodes among calls that always
  re-run. Schema 2 (the default) serves inner subgraph nodes and matching tool calls as units;
  the container still runs live. README.md:211 listed subgraph as a known bench gap; the demo
  harness records without units, the product default does not.
- **Node-scoped tool checks (T210).** `tool_called` / `tool_not_called` only look at the KPI's
  `node:` tool calls (via recorded AI messages / unit paths). A tool another node called no
  longer false-passes the check (e.g. supervisor `think_tool` does not satisfy
  `researcher_uses_think_tool`). If the named node was not recorded (e.g. subgraph-only), the
  check is unmeasured for that case — never a silent pass. `tool_sequence` remains whole-run
  and still warns.
- **Approve bind (T155-B).** `lgcov review approve` binds approval to base/candidate SHAs
  and content hashes. `--override` records risk acceptance only (statistical verdict
  unchanged). Stale approvals are refused. `lgcov cassette accept --require-approval`
  needs a fresh approval; advancing writes the change record.
- **Guard into `lgcov ci` (T235).** Evaluate / single-job checks the base gate round (never `--record`). Digest / material → exit 1; unlocked-on-base / missing ledger → exit 2; no round → skip. Standalone `lgcov guard` lock/setup stays 0/2; cumulative-loss breach is exit 1 (T234).
- **Cumulative loss / kept reference path (T234, option 2).** `reference.path` names a kept
  copy of the reference round that `lgcov guard` re-hashes. Person-written `reference_path` on
  a draft is locked under `reference.path`. **No summing** across intermediate rounds: each
  candidate is paired-tested directly against the kept reference (`loss_vs_reference`); budget
  is the KPI's non-inferiority margin `m`. **Breach** (loss beyond `m`) → BLOCK / **exit 1**;
  **inconclusive** → needs_human (existing exit); **missing path or hash mismatch** → **exit 2**.
  Extends the prior guard contract (standalone guard was 0/2 only). Digests omit `path` when
  absent so pre-path rounds stay stable. [docs/round.md](docs/round.md).
- **Gate behaviour change (T262).** Each drift root gets a harm status from lgcov's own KPIs/code checks only (`harmed` / `no harm seen` / `unmeasured`); `classify` is unchanged and never reads a synthetic truth label. New `fail-on: harmed-root` fails only on harmed roots; unmeasured roots are `needs_human` (never a pass); no-harm-seen alone does not fail (pass / exit 0). Default remains `root-drift` (any root fails). A covering check **measures** a root only when it can observe that root's output or something downstream: same-node `node_visited` / `node_not_visited`, and checks scoped only to upstream nodes, leave the root unmeasured (the PR comment names why, e.g. "only a presence check covers this node").
- **Gate behaviour change.** Labels read chat-model `parts` (T239): a unit whose part fingerprints differ from the recording counts as fingerprint-changed for root/propagated, and the comment names those parts with the root. The candidate job writes head's part fingerprints (schema 3). Replay already serves a step only when every named part still matches.
- **Gate behaviour change.** Labels name a changed router only when the route differed (T221): the candidate's router probe on base's `router_state`, or paired `routed` when there was no state. A router edit that still returns base's targets is no longer root of drift a later node caused.
- **Gate behaviour change.** A tool unit whose `status` is `timeout`, `rate_limited` or `server_error` is never compared, never served and never labelled (T248). That unit and the rest of its run are not checked, so the verdict is INCONCLUSIVE (needs_human), never a pass. `success` and `error` compare as before.
- **Gate behaviour change.** `lgcov ci` reads base's graph node names from a schema-2 baseline when the recording isn't stale (T243). A node only the PR ran is root when base's graph doesn't have it, and propagated when it does (a route that newly reached it). A recording whose part `source` hashes no longer match the base checkout's files is a harness error that names `lgcov record`; a PR that only edits the cassette folder is exempt so a re-record can land. Chat-model parts now also store `file` and `source` (a hash of that file's syntax tree). A baseline with no `parts` still trusts `graph`.
- **Gate behaviour change.** The deciding job reads base's recorded `samples` for the noise rule (T229): an unchanged node under its spread gets no label, and a changed node only above it is root (otherwise inconclusive with the noise verdict). `lgcov record --samples K` still stores the re-runs; 0, the default, stores none.
- **`report_claims_supported` tolerates minor gaps.** The PR #163 taxonomy's report check
  (`docs/taxonomy.yaml`) still fails a report that contradicts its research notes or makes a
  substantive claim (a fact, number, amount, deadline, obligation, name or conclusion) the notes
  don't support. It no longer fails a report only for the number of an article, section or title,
  a citation, an "as of" date, or a paraphrase that keeps what the notes say, how certain they are
  and how far they apply. Labels and bands made under the old every-claim rubric don't carry over:
  relabel before calibrating.

### Added

- **Fail-reason on judge fail.** The Jev verdict question is unchanged (same choice payload,
  same pinned model). On **fail** only, a second LLM call records `{verdict, failing_claim,
  evidence_from_notes, type}` plus `reason_source: llm` (Jev is choice-only). Pass keeps the
  last three fields null and makes no reason call. A malformed reason is infra for that step
  and never invents a pass or flips the verdict. Unknown choice labels are `JudgeInfraError`.
  The PR comment adds one ≤160-character line per failing case. **Experimental:** fail reasons
  are not yet checked against the notes; a grounding check is planned. (#271)
- **Pitch (T249).** README / why-us tagline and PyPI description: a CI gate a pull request can't grade itself; Early *which change did it*; claims stay inside docs/benchmark.md.
- **Blind labelling packs (T171).** Blank root/propagated/unaffected worksheets for gemini-fullstack #90/#35 and local-deep-researcher #81 under `docs/benchmark/label-packs/` (no lgcov labels).
- **Criteria-drift loop (T196).** Spec one-pager: detect taxonomy/label criteria drift → recalibrate → band refresh → gate impact (`docs/criteria-drift.md`).
- **#163 speed runbook (T194).** `docs/benchmark-speed.md`: served vs `--live` estimate row + maintainer commands; not measured in this ladder.
- **Real-PR metrics fill (T101-B).** `lgcov bench --fill-real-prs` offline-fills `### Metrics from results (offline)` from results JSON + yaml statuses (pending/reviewed → pending labels); hand narrative kept.
- **Commit-first judge fakes (T157).** Taxonomy `mode: commit_first` + `reference`; `CommitFirstFakeJudge` + agreement records + A/A FP plumbing (offline). Paid A/A command documented in `docs/judge-commit-first.md` — **not run**.
- **Round naming (T236).** Docs and CLI help keep both names and spell out the split: a *gate
  round* (`lgcov round new` / `lgcov guard`, root `lgcov-round.yaml` + `exposure.json`) vs a
  *benchmark round* (`lgcov round init|lock|check`, path of your choice + `exposure.jsonl`). No
  rename.
- **Action concurrency (T183).** README one-job and two-job snippets, plus `examples/demo_agent/.github/workflows/lgcov.yml`, use `concurrency.group: lgcov-${{ github.event.pull_request.number || github.ref }}` with `cancel-in-progress: true`.
- **`lgcov import langsmith --traces` (T198).** Import recent LangSmith root runs as
  lgcov cases (read-only; `LANGSMITH_API_KEY` from env only, never printed). Optional
  `--project` / `--limit`. Live smoke writes under `.lgcov-langsmith-traces/` (gitignored).
- **LLM judge client v0 (T188).** `judge: llm` KPIs use an OpenAI-compatible
  `/chat/completions` client (`LlmJudge`) that returns the same typed `Verdict` as Jev.
  Set `llm_model` and `llm_base_url` together in `lgcov.yaml`; key from `OPENAI_API_KEY`
  only (never logged). Nightly tier only (T089). Tests use fakes — no network.
- **Pre-judge input contract (T200).** Before each judge call, lgcov builds a packet with
  node I/O, `messages`, and `tool_calls` slots and checks bytes-at-use. A missing slot or
  mutated packet stops the call as infra (never a silent pass). Empty messages/tool_calls
  are allowed so demos without LangChain messages stay measured (requiring non-empty would
  flip green fixtures to infra).
- **Judge-family warn only (T127).** Optional `gate_judge.family` and `optimised_model.family`
  in `lgcov.yaml`. When both are set and differ, the PR comment warns; the gate never fails
  on the mismatch alone.

- **Adoption state machine (T155-A).** `AdoptionState`: eligible → approved →
  baseline_updated → merged → deployed (distinct from `ProposeState`). Change-record stub
  tracks history; approve-bind is T155-B.
- **Change record export (T129).** `lgcov change-record export` writes JSON + markdown
  (diff → nodes → KPIs → verdict → approver → state). Docs map to EU AI Act Art. 17(1)
  and ISO/IEC 42001 8.1 as **evidence only**, never a compliance claim.
  [docs/change-record.md](docs/change-record.md).
- **Divergence monitor (T122).** Same-property branch scores
  (`checks_same_property: true`) that diverge beyond MDE become
  `needs_human` with a reason; divergence alone never exits 1. Structural
  (non-same-property) divergence adds an investigate note to the PR comment
  only. New verdict-actions row `same_property_divergence`.
- **Format/length drift (T126).** Response length ≥ +60% vs baseline **and**
  judge-only gains → `needs_human` (never exit 1 alone). Tokens ≈ chars/4 of the
  existing prompt; also tracks response length and markdown density. Length drift
  or judge-only gains alone do not flag. New verdict-actions row
  `format_length_drift`.
- **Immutable negative controls (T123 v0).** Pool cases may set `control: true` with a
  required `immutability_rationale`. `pools check` rejects a control with no rationale or
  with a recorded human-labelled pass. A control that passes is `needs_human`
  (`control_passed` + audit flag), not BLOCK yet. Controls are excluded from pass-rate
  denominators. Fixing a hard non-control case is unaffected.
- **`lgcov propose` (T120 v0).** Gate a proposal without a GitHub PR: `--ref <sha>` XOR
  `--node <id> --prompt <file>`. JSON on stdout ([docs/guard-schema.json](docs/guard-schema.json)):
  per-KPI SHIP/BLOCK/INCONCLUSIVE with `delta_hat`, `ci`, `mde`, `n_star`, `ni_n_star`,
  diagnostic `q = N/N*` (not Holm p), and Holm `p_adj`; per-node `root`/`propagated`;
  `state` eligible | blocked | needs_human | infra | unsupported; `reasons[]` naming the
  rule; `exposure_recorded` always `false` (stderr tells you to run `lgcov guard --record`).
  Exit 0 eligible / default needs_human, 1 blocked, 2 round/pool harness or unlocked `--ref`.
  `--fail-on-inconclusive` makes needs_human exit 1. Overlay is never eligible (reason
  **candidate not locked**); a node with no declared prompt is `unsupported` (no body scrape:
  recording/live parts named `*.prompt` / `*.system_prompt`, else a `system_prompt`/`prompt`
  attribute on the node). INCONCLUSIVE is needs_human, never eligible. `--optimiser-proposal`
  sets K_gate=1 and prints every KPI row; optimiser-pool cases are never judged. FakeJudge
  and uncalibrated judges never BLOCK. `lgcov guard` is unchanged. [docs/propose.md](docs/propose.md).
- **Score by taxonomy tag (T264).** Synthetic content KPIs carry a first-class `tag:`
  (`requirement` or `format`; comments kept). `harm_for_roots(..., only_tag=)` and the
  synthetic / held-out bench report enforced-root false flags, measured recall, and
  unmeasured rates overall **and** per tag. Definition: a root is harmed under a tag iff
  a covering check with that tag newly fails (observe-root rule unchanged); KPIs of the
  other tag are ignored for that slice. `judge: fake` still never measures.
- **Held-out synthetic cases (T264).** `examples/synthetic_agents/held_out.py` lists ~30
  labeled edits (demo/fanout/subgraph) with user-consequence truth and `harm_on` scope.
  Opt-in only: `every_held_out_case()` / `lgcov bench --synthetic --held-out` (separate
  `## Held-out` section and `docs/benchmark-held-out.json`); not in AGENTS / `every_case`.
- **Content code checks (T264).** `output_contains` / `output_matches` read a named node's
  output so a root can be measured without a model. Optional `when: {input_contains: ...}`
  skips out-of-scope inputs (unmeasured for that case — never a silent "no harm seen").
  Trajectory checks accept unit paths (`sub.inner`). `judge: fake` never measures a root.
  `output_matches` patterns come from the base-ref taxonomy. Measuring table updated in
  [docs/gate.md](docs/gate.md) and [docs/taxonomy.md](docs/taxonomy.md).
- **Synthetic harm plumbing (T264).** `code_check_new_failures` / `harm_for_roots` evaluate
  content checks on the named node's output (via `with_units`), honor `when:` skips as
  unjudged, and treat `judge: fake` as never measuring.
- **Synthetic content taxonomies (T264).** Demo, fanout and subgraph taxonomies now use
  `output_contains` / `output_matches` checks tagged requirement/format. Synthetic harm
  rates and `docs/benchmark.md` reflect the measured cases (not presence-only unmeasured).

- **Case pools (T124).** `lgcov pools check` keeps optimiser and gate cases apart:
  refuses the same case id in two pools, a gate case the locked round's judge was fitted on,
  and near-exact duplicate input text (`v1:` hash after NFKC / casefold / whitespace collapse —
  exact and near-exact only, not paraphrases). `lineage.json` holds pool membership and
  `judges_fitted` only; `candidates_seen` stays in `exposure.json`. Calibration labels stay in
  `calibration/labels/`. With no locked gate round the check cannot decide (not a pass). Elapsed
  rounds do not clear a fit. On a PR, lineage and pools are read from the base; editing them
  yields `needs_human` (`pools_edited`). [docs/pools.md](docs/pools.md).
- **Synthetic bench (T262).** Demo, fanout and subgraph code-check taxonomies (committed before measure) drive harm status on synthetic cases. Content checks (T264) measure covered roots; uncovered nodes stay unmeasured under the observe-root rule. `lgcov bench --synthetic` reports enforced-root false flags and measured recall beside the drift-root score. Does not call or copy the suite's outcome helper.
- `lgcov record` redacts a secret-named key before it writes the value, in the run inputs and in every step's input and output, including a unit inside a subgraph. The name rule is the fingerprint's: a whole word of the key, split on `_` and camelCase, is `key`, `apikey`, `token`, `secret`, `password`, `passwd`, `credential`, `credentials` or `auth`. The stored value is `<redacted>`, and matching redacts the live value the same way, so a redacted input still matches. `max_tokens` and `author` stay. A node that needs the secret from state sees the marker and drifts: a secret does not belong in state. **Re-record** to take secrets out of a baseline. A file recorded before this still loads, and its saved secret is what a served output returns until you re-record.
- `lgcov record` writes each tool call as a unit of its tool node: the tool's name, its arguments, its message, its code fingerprint, the call id and `success` or `error`. Replay serves that call whole when the code and the arguments match, and does not run the tool. The call id is fitted to the id this run made. A tool whose code changed runs live. **Re-record** to serve tool calls; a baseline without these units runs the tool, as before.
- `lgcov record` writes a graph started inside a node or a tool as an `agent` unit of that caller, with the visits inside it. Replay serves it only whole: through the node or the tool call that started it. The visits are not served on their own. When the only tool call in a tool node started the graph, the agent unit keeps that call's id. **Re-record** to get these units; a baseline without them records the caller as before.
- `lgcov record` writes `routed` and `router_state` on a node with a conditional edge: the targets its router returned, and the state it saw. The candidate job probes a changed router on base's recorded state and writes the targets in the candidate file (schema 3). Labels name a changed router only when the route differed (T221). **Re-record** to get the fields.
- `lgcov record` writes a chat model's `model_name`, `model`, `temperature`, `max_tokens` and `top_p` as `parts` of the node that holds the model, in the recording's `parts` table and on that step. Serving and labels read them. A graph with no chat model writes no `parts`.

## 0.6.0 (2026-11-18)

Release R2. Docs-only and simulator PRs since 0.5.0 have no line: #204, #205, #206.

### Changed

`lgcov record` writes schema 2 by default (#208).

- A new baseline holds `schema`, `scheme` (`ast`), `graph`, and the nodes inside a subgraph, as units. `--schema 1` still writes the runs only, and a schema-1 file still loads.
- **Re-record** once to get the units and the graph's node names. Every job, and the lgcov you record with, must be 0.4.0 or later. An older deciding job exits 2 on a schema-2 file.
- The nodes inside a subgraph are written with their inputs and outputs unredacted until the redaction change lands ([docs/design/cassette-schema.md](docs/design/cassette-schema.md), section 6, PR 5). A graph started inside a node or a tool still gets no units, and tool calls stay out. On a schema-1 baseline a subgraph still runs live and is labelled as before.

## 0.5.0 (2026-11-18)

Everything merged from 16 to 18 November 2026 (#161 to #202), one line per change, with its PR. Docs-only, test-only and simulator PRs have no line: #163, #164, #166, #167, #170, #176, #177, #178, #179, #180, #181, #184, #185, #187, #197, #201. The review parser, GitHub client and refusal rules (#169, #182, #183) are the review commands below. #193 was merged by mistake and reverted in #195, so it leaves no change. #196 was closed unmerged.

### Changed

Gate verdicts may change versus 0.4.0.

- Binary KPIs now use Tango's interval instead of BCa (#199): fewer SHIPs at small N (an unchanged PR at N=50 passes ~8–12% of the time instead of 14–33%), with false SHIP held at or below 2.5%. From 200 cases up the two agree within 2.4 points. BLOCK still needs the exact McNemar test and barely moves. A binary KPI on which every case moved the same way now gets a verdict instead of INCONCLUSIVE. Graded KPIs keep BCa, and below 200 cases they aren't simulation-checked ([docs/validation/gate-simulations.md](docs/validation/gate-simulations.md), [docs/design/gate-false-ship.md](docs/design/gate-false-ship.md)).
- New interim rule (#200): needs_human when the PR side lost more results than base by more than max(2, 0.025·N); per-side loss counts now appear in the PR comment. That bound is half the margin at the default δ = 0.05 (at least 2; 5 of 200). At another margin it is half that margin's worth of the cases both sides ran, still at least 2. The comment counts them under the KPI's row: `⚠️ lost results: grounded, 3 on the PR side and 0 on the base side, left out of Δ`. The paired test leaves those cases out, so a KPI that loses its failing results can't SHIP: its row says INCONCLUSIVE, which the report shows as needs_human ([docs/design/gate-false-ship.md](docs/design/gate-false-ship.md)).

### Added and fixed

- **Gate behaviour change.** An object of a class defined in your project now counts by what it holds, though its repr hides it: its attributes and slots, followed up to 4 objects deep and 64 KiB of text per object. So a model name kept in your own client class changes the fingerprint of every node that reaches the object, and those nodes run live instead of being served stale. Past either limit, or when such an object holds a compiled graph, the node gets no fingerprint and runs live, as one naming a compiled graph does. An attribute named for a secret is skipped: one where a whole word of the name, split on `_` and camelCase, is `key`, `apikey`, `token`, `secret`, `password`, `passwd`, `credential`, `credentials` or `auth`. Library objects count as before, and so do objects whose class inherits from a library class with state of its own: pydantic models, Enums, exceptions, LangChain callback handlers. **Re-record** the nodes that reach such an object: until then they run live and read as changed. A value on such an object that differs from one lgcov run to the next, such as a timestamp, makes its node run live. `lgcov bench --synthetic` now sees T182's model swap inside a client object: lgcov misses 6 of 32 drift roots there, all inside a subgraph (was 11), and each of the 26 nodes it names is a drift root, 13 of them regression roots. (#161)
- Each lgcov run takes a node's and a router's fingerprint once per run, before the first case: `lgcov record`, `replay`, `cassette accept`, `ci` and each of its two jobs, each `lgcov bench` side and each synthetic bench case. So a counter or cache a case fills, in a module-level name or in an object of your class, no longer reaches a later case's fingerprint: `lgcov record` with several inputs writes one fingerprint per unchanged node, and `replay` and `ci` serve every case instead of reading the later ones as changed. The next run takes them again, so a change between runs is still seen. (#162)
- `lgcov bench` on real rows now gives its labels both graphs, as `--synthetic` does: each side saves the node names of the graph it ran. So a node only one side ran is root when the other side's graph doesn't have it, and gets the label `lgcov ci` gives it when both graphs do; before, it always read inconclusive. `--keep-runs` keeps the names beside the runs, in `base-nodes.json` and `head-nodes.json`, and `--from-runs` reads them; runs kept before this have none and score as before. Base's names come only from base's own process, so the PR's code can't change them. `lgcov ci` is unchanged: it still doesn't know base's graph. (#165)
- `lgcov record --schema 2` writes a schema-2 baseline (T193, [docs/design/cassette-schema.md](docs/design/cassette-schema.md)): the runs it writes today, plus `schema`, `scheme` and `graph`, the graph's nodes with a subgraph's own nodes nested and a tool node's tools. It's a preview: every lgcov that reads the file, the Action's in both jobs included, must be 0.4.0 or later. Without the flag `lgcov record` writes schema 1, as before. (#168)
- `lgcov cassette accept --candidate-in FILE` re-baselines from the file the candidate job wrote (`lgcov ci --candidate-out`, uploaded as the `lgcov-candidate` artifact) instead of running the graph, so it imports nothing and needs no model key. It writes the outputs the PR report was worked out from. It refuses a file whose job hit a harness error or crashed, a run that stopped early, and a file holding another number of runs than the baseline. The review commands in [docs/review.md](docs/review.md) will use it. (#171)
- With `--schema 2`, `lgcov record` also records the nodes inside each subgraph, as units of the subgraph's step, each with its input, output and fingerprint, and `cassette accept` re-records them with each step it accepts from a run of the graph (a run read with `--candidate-in` holds no units yet). Their inputs and outputs are written unredacted, as a step's are, until the redaction PR lands ([docs/design/cassette-schema.md](docs/design/cassette-schema.md), section 6, PR 5). A graph started inside a node or a tool gets no units yet. Replay doesn't read units yet, so nothing it serves or labels changes. (#172, #174)
- `lgcov bench` reads base's recorded runs as base's own process wrote them, not as they stand once head's code has run beside them: for the labels, for base's `--noise-repeats` runs, and in the `base.json` that `--keep-runs` keeps for `--from-runs`. Before, head's code could rewrite that file and so change base's side of the labels, as it could base's node names before #165. (#173)
- `lgcov review reject --base-dir DIR` puts this checkout's `cassette_dir` back to the base's, which undoes an accept made in the PR: files the PR changed are restored, files it added are removed and files it removed are put back. It prints each node whose recorded output goes back. The base's `lgcov.yaml` names the folder, as the gate reads it there. It exits 1 when there is nothing to undo, and 2 when the base has no recording or the folder holds a symlink, a submodule or an action file on either side. It won't write outside the repo or in a `.github` folder. (#175)
- **Gate behaviour change**, for a baseline recorded with `--schema 2` only. Replay now serves the nodes inside a subgraph from their units, as it serves a top-level node: one whose code and masked input match its unit returns the recorded output and doesn't run, and one that changed runs live. `on-divergence` and the time budget count them too. The subgraph's own step is compared as before, and no label changes yet. A baseline without units runs a subgraph live, as before. (#188)
- `lgcov review fetch --event FILE --out DIR` is the first step of a review command posted as a PR comment ([docs/review.md](docs/review.md)). It's the step that holds the token, and it only reads. It parses the comment and makes the doc's checks through GitHub's API: the commenter may write to the repo, the comment is unedited, the PR is open and from this repo, its diff touches no `.github/` folder or action file, and for accept, the report run is for the current head. Then it reads the PR's and the base's `cassette_dir`, and the report's `candidate.json`, as data, without checking out the PR, into DIR for the next step. On a refusal it writes only the reply. It needs `GH_TOKEN`. No workflow runs it yet. (#186)
- On a baseline with units (`lgcov record --schema 2`), the candidate job of `lgcov ci` now records the units of each run it replays and probes each unit whose code changed, offline on base's input for it, as it probes a node. It writes them in candidate file schema 3, which lgcov 0.4.0 and later read. The job that decides doesn't label units yet. Without units, the file is schema 2 as before. (#190)
- `lgcov review apply --dir DIR` and `lgcov review commit --dir DIR` are the other two steps of a review command ([docs/review.md](docs/review.md)). `apply` holds no token: it runs `accept` or `reject` on the files `fetch` read, and writes what changed, or a reply when there is nothing to commit. `commit` holds the token: it checks each changed path against the command's row of the doc's table and refuses the whole command if one is outside it. Then it makes one commit through GitHub's API, with the PR's head as the parent, and moves the branch without force, so a push in the meantime makes it fail. Then it replies. The reply's first line says the commit has no lgcov gate result. No workflow runs them yet. (#189)
- Review from the PR: a maintainer's `/lgcov accept <nodes|all>` or `/lgcov reject` comment on a PR becomes one commit on its branch ([docs/review.md](docs/review.md)). `review/action.yml` runs `lgcov review fetch`, `apply` and `commit`, with the token only in the two steps that read and write GitHub, lgcov installed from the Action's own lock with no cache, and no checkout of the PR. The commit has no lgcov gate result until someone pushes, so require the check of the job that decides. It needs the two-job layout. This repo runs it from `.github/workflows/lgcov-review.yml`. (#191)
- The PR report names the cases a model judge scored lower than on the base, with what it said on each side: "Cases this PR scored lower than the base, `tone`: `run-0/respond` (judge: fail; base: pass)", 10 at most per KPI, then "+N more". A code check has no such line; its new failures are listed as before. On a PR, the report's last line is now a hidden copy of every case each model judge scored on the PR, with its labels, bound to the PR's head: `<!-- lgcov-cases {"head": …, "kpis": …} -->`. It holds only the cases' count above 500 cases. `/lgcov override` reads the judge's label from it ([docs/review.md](docs/review.md)). (#198)
- `/lgcov override --kpi <kpi> --case run-<N>/<node> --label <label>` works from a PR comment ([docs/review.md](docs/review.md)). The judge's label comes from the hidden list of judged cases on the last line of the bot's report comment, and only for the PR's current head; mixed labels are refused as a flaky judge. The reviewer is the commenter's GitHub login and the note is the comment's link. The bot commits `calibration/overrides.jsonl`, `calibration/cases/<kpi>.jsonl` and `calibration/bands.json`, and nothing else. `lgcov review override --candidate-in FILE` reads the case from the candidate job's file instead of replaying the graph, so it imports nothing. The review action's `taxonomy` input names the base's taxonomy; empty, it is `taxonomy_path` from the base's `lgcov.yaml`. (#202)
- **Gate behaviour change**, for a baseline recorded with `--schema 2` only. Labels now see the nodes inside a subgraph, each named by its path, such as `answer.respond`: replay compares their outputs, and a unit whose code changed and that drifts on base's input for it is root. A subgraph whose drift a root unit inside it explains gets no label, in the replay table either. Since the PR's code writes the units, only a root unit, which blocks too, can take a subgraph's label away: a unit base never recorded is root or inconclusive, never propagated. `lgcov cassette accept --nodes answer.respond` re-records the step that holds the unit. `lgcov bench` labels units in a later PR. A baseline without units is labelled as before. (#192)
- `lgcov bench --synthetic` records its base runs with the units inside a subgraph, as `lgcov record --schema 2` does, and labels them as `lgcov ci` does on such a baseline. On edits the diff can't pin to one node it now finds all 32 drift roots (was 26 of 32, the six misses all inside a subgraph), and leaves no case inconclusive (was 5); on single-node edits the subgraph edits go from inconclusive to root, so recall is 1.00 (20 of 20, was 17 of 20). The numbers in [docs/benchmark.md](docs/benchmark.md) are regenerated. On a baseline recorded without `--schema 2`, `lgcov ci` still calls a subgraph inconclusive. (#194)

## 0.4.0 (2026-11-16)

Everything merged from 14 to 15 November 2026 (#145 to #159), one line per change, with its PR. Docs-only, test-only and refactoring PRs have no line.

### Changed

- **Gate behaviour change.** A node only one side ran is no longer root just for that. It is root only when the other side's graph doesn't have it: the PR added or removed it. A node that is in both graphs, which a run merely stopped or started reaching, is propagated when a root or a changed router before it explains the run, and it gets the same label whether the baseline holds one run or several. **Limit:** `lgcov ci` doesn't know base's graph yet, in one job or two. So a node only the PR reached, which no baseline run ever reached, reads `inconclusive (only the PR ran it, and base's graph wasn't given…)` whether the PR added it or newly reached it. It blocks under `fail-on: root-drift` either way, as it did when it read root. The label becomes precise once the baseline recording holds the graph's node names. `lgcov bench` on real rows and `--from-runs` have neither graph, so there a node only one side ran is always inconclusive. The synthetic bench has both graphs. (#147)
- **Gate behaviour change.** A graph whose state is a pydantic model is now replayed as a `TypedDict` state is: each node is keyed by the state's fields, so an unchanged node is served and a drifted one is labelled by its fingerprint. Before, every node ran live, and a drifted one read `inconclusive (no fingerprint: a subgraph or the like (T193))`, which named the wrong cause. **Re-record your baseline to get this:** one recorded earlier holds no inputs for these nodes, so they keep the old label. **Limit:** a node whose input holds another pydantic object, such as a `Document`, still can't be keyed, so it runs live. (#156)

### Added and fixed

- lgcov now reads recording schema 2, the baseline format of the coming schema change ([design](docs/design/cassette-schema.md)), with every field it adds, so a job on this release can read a baseline a later lgcov records. In a gate run in two jobs, the job that decides also reads schema 3 of the candidate job's file. It acts on none of those fields yet and still writes today's formats, so existing baselines load and save byte for byte. A baseline in a schema it doesn't read is refused by its number (`schema 3; this lgcov reads 1 and 2`); before, such a file was read as today's format, or failed with a TypeError on a field it didn't know. `lgcov cassette accept` keeps a schema-2 baseline's number and fields, and refuses one whose fingerprints are in a scheme other than the one this lgcov records, rather than mix the two. (#158, #159)
- `lgcov bench --synthetic` also scores edits the diff can't pin to one node: 30 cases from 10 edits on a demo-shaped agent, where a helper, the model name or a config default is read by 2 or more nodes. One build runs a node inside a subgraph, and one keeps the model name in a client object. Each case is scored against regression roots (the edit at that node alone fails the outcome check) and drift roots (that node's own output changes). The edited node from the diff is undefined there, so it is scored as all touched nodes. `docs/benchmark-synthetic.json` holds every case under `shared`. Result: each of the 21 nodes lgcov names is a drift root, and 9 of them are regression roots. It misses 11 of 32 drift roots: 6 inside a subgraph, which it calls inconclusive, and 5 where the model name sits in a plain-class client object, which changes no fingerprint. (#155)
- In a graph whose state is a dataclass, a node whose code changed is now probed on base's input rebuilt as the state class, as LangGraph builds it, so it can be root. Before, once the baseline was read from its file, it read `inconclusive (raised AttributeError on base's input)`. A pydantic state is probed the same way, and a `Send`'s payload is passed as it was sent. (#156)
- On a PR, `lgcov ci` appends one JSON line per run to `.lgcov/metrics.jsonl` (`--metrics-out` to put it elsewhere): the PR, the verdict, wall time, cases, samples per case and judge calls. The PR is named from `GITHUB_REPOSITORY` and `GITHUB_REF`, or `--pr owner/repo#12`. A local run, a push or a nightly names no PR, so nothing is written. `lgcov metrics summary` now counts a PR that ran several times once, as its last run, and leaves a run with no timing out of the wall-time percentiles, saying how many are known. (#145)
- On a PR, the Action uploads the run's metrics record as the `lgcov-metrics` artifact: one line, that run's. A project whose own lgcov is older than the record writes none, and nothing is uploaded. (#150)

## 0.3.0 (2026-11-14)

Everything merged from 9 to 14 November 2026 (#95 to #143), one line per change, with its PR. Docs-only, test-only and refactoring PRs have no line.

### Changed

- **Gate behaviour change: more than one root, and a root needs changed code.** `lgcov ci` and `lgcov bench` call a drifted node root when its own fingerprint changed and it still drifts when run with the PR's code on the input the baseline recorded for it; that run is offline, with the network blocked. A node that drifts only because its input did is propagated. Before, the first node to drift in a run was the root, whatever changed. A changed node that needs a model call can't be checked offline, so it is inconclusive, and under `fail-on: root-drift` inconclusive nodes count with the roots. A node with no fingerprint, such as a subgraph, is inconclusive too. New Action outputs: `first-drift` and `inconclusive-count` (#111, #113, #114).
- **Gate behaviour change.** A node is called propagated only when its input differed between the recording and the PR's run. An unchanged node that drifts on the same input is now inconclusive, wherever it ran, and so is a run's first drifted node when the only root or inconclusive node in the run comes after it, or the only changed router ran after it. Before, both read as propagated. Under `fail-on: root-drift` an inconclusive node blocks, so a run that passed with such a node now fails. In a recording with no step inputs, only the first-drifted-node part applies. The reason text now ends "an edited recording, or a live call's variation". (#138)
- A PR that edits a conditional edge's router now gets the routing node as root: `root (routing change at classify)` in the comment's replay table, beside any root from a changed node. Before, the first drifted node was inconclusive. **Re-record your baseline to get this:** a cassette recorded earlier holds no router fingerprint and keeps the old label. Existing cassettes load and replay unchanged. `lgcov bench` and the synthetic benchmark score router edits the same way. (#116, #118, #120)
- **Limit:** lgcov doesn't check that the route changed, so a router edit that routes as before is named root of drift a node edit caused. A router inside a subgraph isn't fingerprinted. (#116)
- A node's fingerprint now comes from its functions' syntax trees, not their raw lines, so a comment, whitespace, line wrapping, quote style or a redundant bracket no longer makes a node run live or read as changed. The value is the same on every supported Python. A function that calls `inspect.getsource` or `getsourcelines` is still hashed from its raw lines. **Old baselines keep working:** a node whose recorded fingerprint matches the old scheme is byte-identical, so it is still served. Re-record to get the benefit, not to keep working. (#135)
- A node function's own docstring no longer counts in its fingerprint, so editing, writing or deleting one leaves the node served and unchanged. It still counts when something could read it: the function has a decorator, a `ToolNode` in the graph exposes it as a tool, its code or project code it reaches names `__doc__` or `getdoc`, or the docstring shares a line with code. The docstrings of helpers, nested functions, classes and routers count as before. **Limit:** a node function also passed to `bind_tools` isn't seen: after editing its docstring, run with `--live`. Offline, on four labelled real PRs, this changed one node: `generate_query` in google-gemini/gemini-fullstack-langgraph-quickstart#35, whose only edit is its docstring, now reads unchanged. (#135)
- The comparison now masks a provider's response, item, call and request ids written into text, such as `rs_…`, `fc_…`, `resp_…`, `call_…`, `chatcmpl-…`, `msg_…`, `toolu_…`, `tooluse_…` and `req_…`, so a node that turns a message list into a string no longer drifts on ids alone. The replay key still leaves them unless `mask_volatile_in_key` is on. (#131)
- The comparison now masks a blob a provider makes anew on every call: the value of `encrypted_content`, `signature`, `thought_signature` or `thoughtSignature`, when it is 40 or more base64 characters with no space. In text the quoted key and value are enough. In a structured block a plain `signature` is masked only beside `type: thinking`, so a webhook's or a commit's signature stays. The replay key leaves them unless `mask_volatile_in_key` is on. **Limit:** a `redacted_thinking` block's `data`, and a blob under any other key, go through `ignore_paths`. (#132)

### Added and fixed

- `lgcov bench --noise-repeats K` (default 0: nothing extra runs) uses the noise rule below. A changed node that needs a live call, and under `--live` each run's first drifted node, runs K more times on each side, 2K calls per recorded input. A changed node is root only when it drifts above base's own spread, and otherwise inconclusive with `no drift detected above noise (K=n)`. An unchanged node under its spread gets no label. Each check's `k`, `spread`, `min_head_to_base` and verdict are in the results JSON under `noise` and in the report under "Noise checks". `lgcov ci` is unchanged: the gate still treats a changed model node as inconclusive until base samples are in the cassette. (#129)
- A noise rule for root labels: drift counts only when head's nearest sample of a node is further from base's samples than those are from each other. `lgcov bench --synthetic` reports it on the seeded-noise demo agent at K=3 over 200 runs: 1 false alarm with no change, and a small and a large prompt edit caught 68 and 112 times. It hasn't been run on a real agent. (#127)
- **Limit:** the rule misses a shift smaller than the node's own spread (132 and 88 of 200 above), and its default distance is over word sets, so one changed passage in a long output registers only for a node that repeats exactly. A node under the threshold reads `no drift detected above noise (K=n)`, which doesn't clear it. (#127)
- `lgcov bench --live` runs every node on head instead of serving the ones that didn't change. A row with the same commit on both sides then measures how much a live model varies on its own. (#104)
- `lgcov bench --from-runs DIR` scores the runs `--keep-runs` saved, without running the agent. It can't run the offline check above, so a changed node that drifted reads "not probed" (#109, #111).
- `lgcov judge --from-runs DIR` judges the `base.json` and `head.json` that `lgcov bench --keep-runs` saved, with no replay, so the agent makes no call. Model judges still cost their own calls. (#115)
- When a judge call doesn't run, `lgcov judge` and `lgcov ci` now say why under "Infra errors", such as `jev: HTTP 401`, with a count per reason. A transport error is named by its type only, so `JEV_API_URL` never appears. (#123)
- `jev_timeout_s` in `lgcov.yaml` sets how long a Jev judge waits for each attempt (default 10 seconds, as before), so a long case such as a whole report doesn't time out. (#121)
- `tool_called` and `tool_not_called` now see the tools a run called, read from the AI messages in its recorded and replayed steps, in `lgcov ci` and `lgcov judge`. Before, they got node names only, so `tool_called` always failed and `tool_not_called` always passed. (#97)
- **Limit:** a tool check reads the whole run, not only its KPI's `node:`, so a tool called by another node passes it. `lgcov ci` and `lgcov judge` say so for each tool check: "node scope not applied to tool checks yet (whole-run)". (#97)
- Under the KPI gate heading, a model judge that can only flag or advise now gets a line saying what it still needs to block: the agreed failures and passes its band is short of, then the labels to pin κ within ±0.10. `bands.json` gains `agreed_failures` and `agreed_passes` per judge; an older lgcov still reads the file (#139).
- The gate table's N* for a blocking KPI is now sized at α/K_gate, Holm's strictest step, so it no longer understates the cases a BLOCK needs when more than one KPI blocks. With one blocking KPI, and for advisory KPIs, it is unchanged. MDE stays at α. (#117)
- `lgcov.calibration.case_folds` and `cross_fit`: seeded folds split by case, so a case with several label rows is never on both sides of a fold. Nothing uses them for the bands yet; `tune_threshold` still splits by row. (#119)
- `lgcov round new` locks a round's plan in `lgcov-round.yaml`, and `lgcov guard` exits 2 if the plan moved or the commit isn't a locked candidate. `exposure.json` records which judge versions and candidates saw each case, across rounds. The Action doesn't run this yet. [Rounds](docs/round.md). (#136)
- A gate round after the first now carries `reference`, the first round's number and digest, inside its own digest. `lgcov guard` exits 2 if it is edited or missing. Nothing counts cumulative loss from it yet, and nothing re-checks the reference round itself. [The reference round](docs/round.md#the-reference-round). (#140)
- `lgcov replay` no longer fails with "Object of type … is not JSON serializable" when a node's output holds a dataclass: the fresh run is compared as the cassette saved it, and a step whose input holds one gets a replay key instead of always running live. The cassette format doesn't change (#105).
- `lgcov import langsmith` and the PR report's experiment link work with an org-scoped LangSmith key: set `LANGSMITH_WORKSPACE_ID` and every request names the workspace. Before, such a key got HTTP 403 (#100).
- `lgcov bench --synthetic` scores the labels `lgcov ci` ships: its "lgcov root" row now comes from the same function as the PR comment, with the rule it scored before beside it as "first drift + router rule". A new "Per node" table counts each node named root on its own, with exact match, the inconclusive cases and the roots named only because one side ran the node; `docs/benchmark-synthetic.json` holds them under `per_node`. An inconclusive case names no root: a miss for recall, not counted in precision. Result: by case, precision 0.57 (28 of 49) and recall 0.90 (28 of 31) on all edits; per node, precision 0.47 (28 of 60), because every router or fan-out case gets a second root. (#143)
- Two code checks for a taxonomy KPI, `node_sequence` and `tool_sequence`: the `nodes` or `tools` listed must appear in that order, and other steps may come between. Both read the whole run. A name that neither the base's recorded runs nor the PR's graph has, such as a typo or a node inside a subgraph, leaves the check not checked, with a note, and never fails a PR (#142).
- `release.yml` has a `publish-pypi` job: after TestPyPI takes a tagged release, the same files go to PyPI by trusted publishing, once a reviewer approves the `pypi` environment. 0.3.0 is the first release cut with it. (#137)

## 0.2.0 (2026-11-08)

Everything merged from 2 to 8 November 2026 (#52 to #93), one line per change, with its PR.

### Changed

- **`uses: AMOHYZ/langgraph-regression-guard@v0` moves from PR 19 (31 October) to this release.** A workflow on `@v0` picks up everything below at once, including the three changes in this section, the `mode`, `approved-by`, `ci-status` and `phase` inputs, and the base-commit gate. The defaults keep a single job (`phase: all`), enforcing.
- **A node now re-runs when its input changes only in an `id`, a UUID or date-time in text, or a message's `artifact`, `additional_kwargs`, `finish_reason` or `stop_reason`** (#78). These were served stale with no drift. Existing cassettes keep working with no re-record, but more nodes can run live on a PR. To get the old matching back for ids, UUIDs and date-times, set `mask_volatile_in_key: true` in `lgcov.yaml`. To drop one field, use `ignore_paths`. [How a step is matched](docs/validation/replay-audit.md#how-a-step-is-matched).
- **Re-record after upgrading: these nodes get a new fingerprint** (#88, #90), so each runs live on every replay until it's re-recorded, which costs model calls and can read as drift:
  - on any Python, a node that reaches a pydantic model or pydantic dataclass defined in your project, decorated or not, including one built at first use (a forward reference, `defer_build`);
  - in a recording made under `uv run --with`, or with another environment's site-packages on `PYTHONPATH`, a node that reaches installed library code, which now counts by name;
  - on Python 3.14+, a node that reaches any project class, including plain classes, Enums, TypedDicts and NamedTuples, and under `UV_LINK_MODE=symlink` or `pip install --target` one that reaches an installed class.

  A node that reaches a class with validators, serializers, computed fields or generics, sets an attribute on a pydantic instance, or reaches a LangChain message under `uv run --with` or symlinks was never served before: re-recorded, it is. Plain functions, project helpers and constants, library code in an ordinary environment and, before Python 3.14, plain classes, Enums, TypedDicts and NamedTuples keep their fingerprints. A cassette recorded by `@v0` holds no fingerprints, so its nodes run live until re-recorded, as before.
- **Re-record after upgrading, too: a node that uses a stdlib `@dataclass` from the graph file, or a class in a graph file named like a real module (`json.py`)**, has a new fingerprint (#89), so it runs live until re-recorded. With `from __future__ import annotations`, a node typed with a narrower input `TypedDict` now gets only those keys, as it does outside lgcov. A graph file named like a package that only its own code adds to `sys.path` no longer loads: put that package on `PYTHONPATH` instead.

### Added and fixed

- Under its heading, the PR comment sums up the run in one line, e.g. "1 of 2 runs touched · 1 worse (`order_lookup_runs` 1) · root node: `classify`": the runs where a node drifted, the runs a KPI's judge scored lower than on the base, and the first touched run's root node (#91).
- On a PR the gate reads `lgcov.yaml`, the taxonomy and the bands from the base commit, so a PR can't change what grades it; the first adoption PR is advisory (#69). [What this doesn't stop yet](docs/trust-boundary.md).
- `lgcov ci --result-out` binds the result to the commits and the policy, and `lgcov verify-result` checks it before the PR comment; a mismatch posts no verdict and exits 2 (#71).
- Every `lgcov ci` outcome gives one headline, next step and exit code, in `docs/verdict-actions.md`: INCONCLUSIVE shows as "No decision: needs_human", a PR that edits its own cassettes can't SHIP, `verdict` gains `needs_human`, and the Action gains `mode`, `approved-by` and `ci-status` (#72).
- A code check that passed on the base and fails on the PR blocks, whatever the paired test says, and a run replay stopped early no longer counts as a failed check (#72).
- A re-baseline in a PR can't hide a code check's new failure: when a PR edits its cassettes, blocking code checks also run against the base's (#74). A run it removes from them is named in the comment (#75).
- A gate run can be split in two jobs with the Action's `phase` input: `candidate` runs the PR's code with no keys and no write token, `evaluate` decides from its upload and posts the comment ([trust boundary](docs/trust-boundary.md)). This repo's own PR report runs that way (#83, #84, #85).
- A node's retry policy and error handler see the node's own error, as they do outside lgcov: a `ValueError` no longer repeats a write, and `on-divergence: fail` now stops a node with a retry policy. Each failed attempt is a live call, and the report names the node (#73).
- Graphs with `async def` nodes or routers record and replay; served nodes make no real call (#54).
- State holding LangChain messages records, replays and compares; new ids and metadata aren't drift (#55).
- A served step's ids are fitted to the run's own; if they can't be, it runs live and reports `rebind_skipped` (#56).
- A node that returns `Command` is served, and a change to where it sends the run is drift (#59).
- A node that reaches a pydantic class keeps its fingerprint across processes, so it's served when unchanged (#65).
- That now holds for a class with a validator, serializer, computed field or generic, and setting an attribute or copying an instance no longer changes a fingerprint. Such a node ran live on every replay, and a model's new answer read as drift (#88).
- Packages in any `site-packages` folder count as library code, as under `uv run --with` (#88).
- An edit behind a pydantic class that builds at first use (a forward reference, `defer_build`), or on Python 3.14+ to a TypedDict's or NamedTuple's field types, now changes the fingerprint, and that first use doesn't. Such a node was served stale, so the change passed unseen (#88).
- A graph file or `--client` file stays in `sys.modules` while it runs, as an import leaves it, so `from __future__ import annotations` with a dataclass, a `TypedDict` state or a pydantic model, and a parametrized pydantic generic, no longer crash lgcov. A file named like a real module doesn't hide it, and an edit to a class in that file now counts (#89).
- `lgcov bench --synthetic` scores 72 base-vs-PR cases from 24 edits on the demo agent, by case and by edit, with A/A re-runs for flip-rate baselines (#68, #81, #82).
- Per-PR records and `lgcov metrics summary` (#80).
- `lgcov round init | lock | check` lock a benchmark round's commits and cases, and an exposure ledger catches a moved SHA or a case a candidate has already seen (#86, [docs](docs/benchmark-rounds.md)).
- `lgcov bench` runs each side in its own process, with its own imports; a bad import exits 2 and names the side (#57).
- `lgcov bench --keep-runs DIR` saves each side's runs as they finish, so a crash can't lose a paid recording (#58).
- `lgcov bench` shows what each side prints, named by side, like the reason a researcher failed (#60).
- The first real PR through `lgcov bench`, open_deep_research #163, scored as a pilot: one PR, one question (#61, #62, #63, #64).
- `lgcov --help` lists lgcov's commands instead of graph-diff's usage, and an unknown command is rejected instead of running graph-diff (#53).

## 0.1.0 (2026-11-02)

The first release: what was built from 25 to 31 October 2026, by layer, one line per
feature, with its PR.

### L1 — Cassettes

- `lgcov --version`, `lgcov record`, and a quickstart that starts with the install (#10).
- `lgcov replay`: drifted nodes against the recorded cassettes, root vs propagated (#6).
- Volatile fields (UUIDs, timestamps, ids, `ignore_paths`) masked before comparing (#12).
- Unchanged nodes served from the cassette: replay runs only what a change touched (#18).
- Drift gate (`--fail-on root-drift|any-drift|never`) and `lgcov snapshot` (#16).
- Node and edge coverage, with the trend against main, in the PR comment (#20, #21).
- Outcomes PASS / AGENT_FAIL / INFRA_ERROR: a node that raises is the agent's, network
  trouble isn't (#24); `lgcov selfcheck` proves the classification on fixtures (#25).
- Divergence policy, a time budget and a timing line; `pr` and `nightly` tiers (#28).
- `thresholds.min_node_coverage` gates `lgcov ci` (#30).
- A router, or a node inside a subgraph, that raises is named like a node (#35), and so
  is a router that returns a key its mapping doesn't have (#39).
- `lgcov lint`: unreachable nodes, routers and edges naming missing nodes, nodes no
  cassette reached, nodes no KPI names; warnings only (#36).

### L2 — Judge gate

- Deterministic code judges: node visited, tool called, tool not called (#2).
- A failure-mode taxonomy for open_deep_research's PR #163, one binary KPI per mode (#14),
  its names checked against the PR's merge commit (#38).
- `lgcov taxonomy draft` proposes failure modes and KPIs from traces; `lgcov taxonomy
  approve` is a human's yes, and a pending entry can't gate (#38).
- pass@k, pass^k, flakiness and cost per KPI (#22); `lgcov judge`, with a call guard (#23).
- Paired significance statistics (#26) and the gate: SHIP, BLOCK or INCONCLUSIVE per KPI,
  in `lgcov judge` and the Action (#27).
- `lgcov calibrate`: TPR/TNR with Wilson intervals and Cohen's κ against human labels;
  calibration bands decide which judges can block (#32).
- KPI results per node and per slice; the overall verdict is the worst group (#34).

### L3 — Review loop

- `lgcov cassette accept <node>...` re-baselines only the nodes a reviewer accepts (#11).
- `lgcov review override`: an override becomes a label, and bands move on the next PR,
  through git (#33).

### The Action and the PR comment

- A Markdown PR report with a golden test (#1); a graph-diff comment on PRs (#3), updated
  in place rather than added again (#4).
- `lgcov.yaml`, a typed config that replay and the Action read (#9).
- A reusable composite Action, dogfooded on this repo (#17); its exit-code steps survive
  Actions' `bash -e` (#19).

### Benchmarks and docs

- The demo agent: 3 nodes, 1 tool, 1 conditional edge, a fake LLM (#5).
- `docs/why-us.md`: what lgcov does that others don't, with an honest status each (#15,
  #29, #34).
- Speed benchmark: served vs `--live` on the demo PR (#31).
- `lgcov bench`: the attribution benchmark, on synthetic fixtures (#34).
- The first real benchmark row, open_deep_research PR #163, labels pending human review
  (#38).
- The README roadmap lists only what isn't built (#37).

### Packaging and release

- This changelog, an Install section, and `release.yml` by hand as a dry run that builds
  the wheel and checks it runs (#40).
- The package is named `lgcov`, like its command; the repo keeps its name (#41).
