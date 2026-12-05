#!/usr/bin/env bash
# Record local-deep-researcher-81 on a personal Mac with local Ollama (llama3.2) at $0.
#
# Estimated wall time: 15–40 minutes. The agent loops web research (default max 3),
# this script runs a live A/A (base vs base, two full sides) then base+head recording
# (head serves unchanged nodes). Slow Ollama or extra loops sit at the high end.
#
# DuckDuckGo is pinned by lgcov's bench-only search stub for this row. Default is
# fail closed: a query missing from tests/fixtures/search/local-deep-researcher-81.json
# does not call live DDGS(); the side raises INVALID with the query text in the reason
# (lgcov bench stores that in the row's error). To live-on-miss and store into the
# fixture, export LGCOV_SEARCH_RECORD=1 before this script (off unless you set it).
#
# Ollama temperature + seed:
#   The agent already constructs ChatOllama(temperature=0) in graph.py. This script
#   exports LGCOV_OLLAMA_SEED=0; lgcov.bench_side wraps ChatOllama to pass seed=0.
#   SEARCH_API stays duckduckgo. Do not set Tavily/Perplexity/OpenAI/Gemini keys.
#
# After clone: uv sync once (lgcov lockfile), then `uv pip install -e` the clone
# into that env so head-side Ollama client imports succeed. Every later `uv run`
# uses `--no-sync` so lockfile sync cannot uninstall langchain-ollama. First
# install is a few extra minutes; later runs reuse the clone and the env.
#
# T211: the keep-runs record uses --live-probe (off unless this script passes it): re-run
# only inconclusive nodes on recorded inputs, N=5, temperature 0 + LGCOV_OLLAMA_SEED=0.
# After metrics need this Mac RUN_DIR; do not invent them. One-liner:
#   bash scripts/record-ldr-81.sh
#
# Usage (from the langgraph-regression-guard checkout):
#   bash scripts/record-ldr-81.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PAID_KEYS="OPENAI_API_KEY GEMINI_API_KEY TAVILY_API_KEY ANTHROPIC_API_KEY PERPLEXITY_API_KEY GOOGLE_API_KEY"

die() {
  printf '%s\n' "$1" >&2
  exit 1
}

for key in $PAID_KEYS; do
  eval "val=\${$key-}"
  if [ -n "${val}" ]; then
    die "stop: $key is set (paid). Unset it and use local Ollama + DuckDuckGo only."
  fi
done

provider="$(printf '%s' "${LLM_PROVIDER:-ollama}" | tr '[:upper:]' '[:lower:]')"
[ "$provider" = "ollama" ] || die "stop: LLM is ${LLM_PROVIDER:-}, not Ollama."

search="$(printf '%s' "${SEARCH_API:-duckduckgo}" | tr '[:upper:]' '[:lower:]')"
[ "$search" = "duckduckgo" ] || die "stop: SEARCH_API is ${SEARCH_API:-}, not duckduckgo."

command -v ollama >/dev/null 2>&1 || die "stop: ollama is not on PATH."
if ! curl -sf --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null; then
  die "stop: Ollama is not running at 127.0.0.1:11434."
fi
if ! ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -Eq '^llama3.2(:|$)'; then
  echo "llama3.2 not pulled; pulling..." >&2
  ollama pull llama3.2
fi
ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -Eq '^llama3.2(:|$)' \
  || die "stop: llama3.2 is not available after pull."

command -v uv >/dev/null 2>&1 || die "stop: uv is not on PATH (needed for the scratch env)."
uv sync

CLONE="$ROOT/docs/benchmark/repos/local-deep-researcher"
if [ ! -d "$CLONE/.git" ]; then
  mkdir -p "$ROOT/docs/benchmark/repos"
  git clone https://github.com/langchain-ai/local-deep-researcher.git "$CLONE"
fi
git -C "$CLONE" fetch origin --quiet
git -C "$CLONE" cat-file -t 24db21faae75ccceb18b5a048e0416e2da45ab47 >/dev/null
git -C "$CLONE" cat-file -t 6ca0d4625ef7144513845928d7f32ed0ff56ada1 >/dev/null

echo "Install local-deep-researcher into the uv env used by lgcov bench..." >&2
uv pip install -e "$CLONE" \
  || die "stop: could not install $CLONE into the uv env (need langchain-ollama)."
uv run --no-sync python -c 'import langchain_ollama; from ollama_deep_researcher.graph import graph' \
  || die "stop: cannot import langchain_ollama / ollama_deep_researcher.graph in the uv env used by lgcov bench (after uv sync + editable clone install). Retry with bash scripts/record-ldr-81.sh; do not pip-install before the script."

export LLM_PROVIDER=ollama
export LOCAL_LLM=llama3.2
export SEARCH_API=duckduckgo
export LGCOV_OLLAMA_SEED=0
export LGCOV_SEARCH_STUB=local-deep-researcher-81
export LGCOV_SEARCH_FIXTURE="$ROOT/tests/fixtures/search/local-deep-researcher-81.json"
# T292 Rung 1e: raw page bodies live under .lgcov/ (gitignored); committed fixture stays hashes-only.
export LGCOV_PAGE_CACHE_DIR="$ROOT/.lgcov/page-cache/local-deep-researcher-81"
mkdir -p "$LGCOV_PAGE_CACHE_DIR"

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/ldr-81-yaml.XXXXXX")"
cleanup() { rm -rf "$WORKDIR"; }
trap cleanup EXIT

python3 - "$ROOT/docs/benchmark/local-deep-researcher-81.yaml" "$CLONE" "$WORKDIR" <<'PY'
import sys
from pathlib import Path

src, clone, dest = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
text = src.read_text(encoding="utf-8")
lines = []
for line in text.splitlines(True):
    if line.startswith("status:"):
        continue
    if line.startswith("repo:"):
        lines.append(f"repo: {clone}\n")
        continue
    lines.append(line)
(dest / "local-deep-researcher-81.yaml").write_text("".join(lines), encoding="utf-8")
PY

aa_yaml="$WORKDIR/aa"
mkdir -p "$aa_yaml"
python3 - "$WORKDIR/local-deep-researcher-81.yaml" "$aa_yaml" <<'PY'
from pathlib import Path
import sys

src, dest = Path(sys.argv[1]), Path(sys.argv[2])
text = src.read_text(encoding="utf-8")
base = ""
for line in text.splitlines():
    if line.startswith("base_ref:"):
        base = line.split(":", 1)[1].strip()
out = []
for line in text.splitlines(True):
    if line.startswith("head_ref:") and base:
        out.append(f"head_ref: {base}\n")
    else:
        out.append(line)
(dest / "local-deep-researcher-81.yaml").write_text("".join(out), encoding="utf-8")
PY

STAMP="$(date +%Y%m%d-%H%M%S)"
AA_KEEP="$ROOT/lgcov-bench/ldr-81/aa-runs-$STAMP"
RUN_KEEP="$ROOT/lgcov-bench/ldr-81/runs-$STAMP"
AA_JSON="$WORKDIR/aa.json"
AA_MD="$WORKDIR/aa.md"

echo "A/A: base vs base --live (pass = no named root; INCONCLUSIVE OK)" >&2
uv run --no-sync lgcov bench "$aa_yaml" --only local-deep-researcher-81 --live \
  --keep-runs "$AA_KEEP" --json "$AA_JSON" --out "$AA_MD"

python3 - "$AA_JSON" <<'PY'
import json, sys
from pathlib import Path

doc = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
rows = doc.get("benchmarks") or []
if not rows:
    print("A/A: no benchmark row in results JSON", file=sys.stderr)
    sys.exit(1)
row = rows[0]
roots = list(row.get("found_root") or [])
if roots:
    print("A/A named a root (fail): " + ", ".join(roots), file=sys.stderr)
    sys.exit(1)
inc = dict(row.get("inconclusive") or {})
if "web_research" in inc:
    print(
        "REPORT: web_research live-search drift did not vanish with the DDGS stub (#280): "
        + str(inc["web_research"]),
        file=sys.stderr,
    )
else:
    print("A/A: web_research not inconclusive (stub held or node did not drift)", file=sys.stderr)
print("A/A pass: lgcov named no root", file=sys.stderr)
PY

echo "Record base+head with --keep-runs --live-probe (status cleared; expected.root/propagated kept)" >&2
# Page record writes hashes to the fixture and raw HTML into LGCOV_PAGE_CACHE_DIR (first fetch only).
LGCOV_PAGE_RECORD=1 uv run --no-sync lgcov bench "$WORKDIR" --only local-deep-researcher-81 \
  --live-probe \
  --keep-runs "$RUN_KEEP" \
  --out "$WORKDIR/record.md" --json "$WORKDIR/record.json"

echo "RUN_DIR=$RUN_KEEP/local-deep-researcher-81"
