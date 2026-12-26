# Gemini Search grounding on the bench (design, T310)

**Status: stamped design note — nothing built yet.** gemini-fullstack-35 is labelled, run not
recorded. gemini-fullstack-90 was scored once by T307 (26 Dec 2026), with Ahmed's OK, from three
live runs (base twice, head once; run files not committed), without building either option;
grounding not checked, so its score includes ungrounded live drift, the case §6 decision 1 meant
to keep out ([benchmark.md](../benchmark.md)).
This page says why the existing search and page pins can't hold those rows still,
gives two options, and records Ahmed's answers (2026-12-12).

**Panel synthesis (10 lenses):**
[`/cursor/stores/bc-73c280f7-70fa-4d90-bb11-6b4a3ec1c916/internal/t310-10-lens-synthesis.md`](/cursor/stores/bc-73c280f7-70fa-4d90-bb11-6b4a3ec1c916/internal/t310-10-lens-synthesis.md)
— tallies only; see §7 for the vote appendix and the PR body for paste-ready tallies.

**How it was checked.** Written on 11 December 2026 from lgcov at `7e0240b` and from memory of
the Gemini API and the quickstart. No clone of the quickstart is on this machine
(`docs/benchmark/repos/` is gitignored), and nothing was run against a model. *(from memory,
not verified)* marks a claim about Gemini or the quickstart that rests on that memory.

## 1. What a grounded Gemini response carries

A `generate_content` call with the `google_search` tool returns the answer and, per candidate,
the search it ran *(from memory, not verified)*:

- **`candidates[].grounding_metadata`**
  - `web_search_queries`: the queries the model issued.
  - `grounding_chunks[].web.{uri, title}`: one entry per source. The `uri` is a
    `vertexaisearch.cloud.google.com/grounding-api-redirect/…` link, a new token on each call,
    not the page's own URL. `title` is usually the site's domain.
  - `grounding_supports[]`: `segment.{start_index, end_index, text}` of the answer, each with
    `grounding_chunk_indices` (and confidence scores) into `grounding_chunks`.
  - `search_entry_point.rendered_content`: an HTML and CSS search chip the terms ask apps to show.
- **`candidates[].citation_metadata`**: citation sources for recited text, a separate list from
  grounding.

The search and the page reads happen on Google's side, inside that one call.

## 2. How the quickstart reads it

`web_research` in `backend/src/agent/graph.py` *(from memory, not verified)*:

1. Calls `genai_client.models.generate_content(model=…, contents=prompt,
   config={"tools": [{"google_search": {}}], "temperature": 0})` on the `google.genai` client
   directly, not through a LangChain chat model.
2. `resolve_urls(response.candidates[0].grounding_metadata.grounding_chunks, state["id"])` maps
   each redirect URI to a short stable URL built from the research id and the chunk index.
3. `get_citations(response, resolved_urls)` walks `grounding_supports`, turning each segment's end
   index and chunk indices into citation links.
4. `insert_citation_markers(response.text, citations)` writes those links into the text, which
   becomes the node's `web_research_result` and `sources_gathered`.

So the answer, its sources and its citation positions all come from one response object.

## 3. Why the existing pins can't hold it

- **The search pin** ([`search_stub.py`](../../src/lgcov/search_stub.py)) wraps `DDGS` and keys on
  the query string the agent passes. Gemini has no client-side search call to wrap: the model
  picks `web_search_queries` itself.
- **The page pin** ([`page_stub.py`](../../src/lgcov/page_stub.py)) wraps `httpx.Client.get` for
  the pages an agent fetches. Gemini fetches nothing on the client; the pages are read on
  Google's side.
- **Node serving** serves `web_research` only on an unchanged fingerprint and input. A live side
  (A/A `--live`, a changed node, the live probe) calls Gemini again, and a new call can search
  differently, cite differently and return new redirect tokens.

Neither stub sees anything to pin, so these rows would score live variation as drift.

## 4. Option A: pin each grounded call

- **Record.** Wrap the `google.genai` client's `generate_content` before `_load_graph`, as the
  DDGS and httpx wraps are. In record mode, store each response keyed by the SHA-256 of the
  request: model, contents, tools and generation config, canonical JSON. The API key and other
  headers are never part of the key or the file.
- **Replay.** Serve the recorded response on a key hit, with zero live Gemini calls. A miss, or
  a recorded response that fails to parse, makes the row INVALID with a **named miss code**
  (see §6; not G7), kept out of the G1–G6 pin table.
- **Normalise.** Redirect URIs change on every call, so normalise volatile URIs before any hash
  or comparison. **Do not** collapse sources to chunk indices alone: include chunk order in the
  hash so a source swap still shows up (lens 8). Queries, titles, segment indices and text stay
  as recorded for the local cache; only hashes are committed.
- **Commit.** Hashes only in git (G6 / `by_url` precedent); full grounded response bodies live in
  a local / gitignored cache for replay. Never commit response text that quotes web content.
- **Cost.** One recording run of both sides is about $0.80–$2.00 per row
  ([benchmark.md](../benchmark.md), "Recording plan (90 / 35 / 81)"), on `GEMINI_API_KEY`. It needs Ahmed's
  explicit paid OK, and is not run from agents.

## 5. Option B: refuse it, as Unsupported

- Return `Unsupported("provider-side search grounding can't be replayed", "provider_grounding")`
  when a node calls a model with a server-side search tool. The pattern name follows the
  existing lowercase ones (`checkpointer`, `store`, `invalid_update`, `graph_shape`,
  `interrupt`, `rename`, `reducer`, `occurrence`).
- **Detect now:** Gemini `google_search` and legacy `google_search_retrieval`. Key remains the
  generic `provider_grounding`; Gemini is the only implemented provider in v1.
- Cheap and honest, but #90 and #35 stay unrecorded, and so does any user agent built the same
  way.

## 6. Stamped decisions (Ahmed, 2026-12-12)

Answers to the open questions in the original §6. Panel tallies in §7 / synthesis.

1. **Path — B now, A later.** Ship `Unsupported(..., "provider_grounding")` first at $0 so
   #90/#35 are not scored as live drift. Defer the `generate_content` cassette, normalize work,
   and paid record until Ahmed's explicit OK.
2. **Miss code — named, not G7.** When A lands, use a short named miss code (PAGE_ERROR-style,
   e.g. `GROUNDED_CALL_MISS` / `GEMINI_GROUNDING_MISS`). Keep the **G-table (G1–G6) for pins
   only**; a grounded-call fixture miss is not the next LDR rung. Under B alone there is no
   miss ledger yet.
3. **Commit under A — hashes only + local cache.** Commit hashes only; keep full grounded
   responses in a local / gitignored cache (G6 pattern). Normalise volatile URIs before
   hashing. **Do not mask chunk indices:** include chunk order in the hash so a source swap
   surfaces (lens 8 adversarial concern).
4. **Detection under B — Gemini tools now, generic key.** Detect `google_search` **and**
   `google_search_retrieval` now, under the generic `provider_grounding` Unsupported key.
   Gemini is the only implemented provider for v1. Panel split was **6/10 broad class** vs
   **4/10 Gemini-first**; v1 is Gemini-first so we refuse the labelled rows without inventing
   other-provider detectors from Gemini docs alone.

**Not in this stamp:** code, API calls, paid recording, or merge.

## 7. Panel votes (appendix)

From
[`internal/t310-10-lens-synthesis.md`](/cursor/stores/bc-73c280f7-70fa-4d90-bb11-6b4a3ec1c916/internal/t310-10-lens-synthesis.md)
(10 lenses; tally only):

| Q | Majority | Split |
| --- | --- | --- |
| 1 Path | **10/10** B now, A later | unanimous |
| 2 Miss code | **7/10** named (not G7); 2/10 G7; 1 soft | named leads |
| 3 Commit | **10/10** hashes only + local cache | unanimous; L8: don’t hide source swaps behind chunk-index URI mask |
| 4 Detection | **6/10** broad `provider_grounding` class; **4/10** Gemini-scoped first | near-consensus add-on: also refuse `google_search_retrieval` |

Recommended stamp in the synthesis matches §6 (Ahmed resolved the Q2/Q4 splits as named + Gemini-first under the generic key).
