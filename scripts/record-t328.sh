#!/usr/bin/env bash
# Record 90 local-deep-researcher reflection cases on a Mac with Ollama llama3.2,
# keep the first 74 whose web_research returned results, then propose four prompts.
#
# Usage (from the langgraph-regression-guard checkout):
#   bash scripts/record-t328.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ -z "${LGCOV_T328_CAFFEINATED:-}" ] && command -v caffeinate >/dev/null 2>&1; then
  export LGCOV_T328_CAFFEINATED=1
  exec caffeinate -i "$0" "$@"
fi

PAID_KEYS="OPENAI_API_KEY GEMINI_API_KEY TAVILY_API_KEY ANTHROPIC_API_KEY PERPLEXITY_API_KEY GOOGLE_API_KEY"
HARNESS="$ROOT/docs/benchmark/ldr81-reflect"
PROMPTS="$ROOT/docs/benchmark/proposals"
RESULTS="$HARNESS/results"
PIN="24db21faae75ccceb18b5a048e0416e2da45ab47"

die() { printf '%s\n' "$1" >&2; exit 1; }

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

command -v uv >/dev/null 2>&1 || die "stop: uv is not on PATH."
uv sync

CLONE="$ROOT/docs/benchmark/repos/local-deep-researcher"
if [ ! -d "$CLONE/.git" ]; then
  mkdir -p "$ROOT/docs/benchmark/repos"
  git clone https://github.com/langchain-ai/local-deep-researcher.git "$CLONE"
fi
git -C "$CLONE" fetch origin --quiet
git -C "$CLONE" cat-file -t "$PIN" >/dev/null
git -C "$CLONE" checkout --quiet "$PIN"
[ "$(git -C "$CLONE" rev-parse HEAD)" = "$PIN" ] || die "stop: clone is not at $PIN."

echo "Install local-deep-researcher into the uv env..." >&2
uv pip install -e "$CLONE" || die "stop: could not install $CLONE."
uv run --no-sync python -c 'import langchain_ollama; from ollama_deep_researcher.graph import graph' \
  || die "stop: cannot import ollama_deep_researcher after clone install."

export MAX_WEB_RESEARCH_LOOPS=0
export SEARCH_API=duckduckgo
export FETCH_FULL_PAGE=false
export LLM_PROVIDER=ollama
export LOCAL_LLM=llama3.2
export LGCOV_OLLAMA_SEED=0
export PYTHONPATH="$CLONE/src${PYTHONPATH:+:$PYTHONPATH}"

STAMP="$(date +%Y%m%d-%H%M%S)"
LOGDIR="$ROOT/lgcov-bench/ldr81-reflect"
mkdir -p "$LOGDIR" "$RESULTS"
LOG="$LOGDIR/record-$STAMP.log"
exec > >(tee -a "$LOG") 2>&1
echo "log: $LOG"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ldr81-reflect.XXXXXX")"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

cp "$HARNESS/graph.py" "$HARNESS/lgcov.yaml" "$HARNESS/taxonomy.yaml" "$HARNESS/topics.json" "$WORK/"
mkdir -p "$WORK/cassettes" "$WORK/prompts"
cp "$PROMPTS/ldr81-reflect-on-summary.prompt.txt" "$WORK/prompts/A.prompt.txt"
cp "$PROMPTS/ldr81-reflect-on-summary-control.prompt.txt" "$WORK/prompts/B.prompt.txt"
cp "$PROMPTS/ldr81-reflect-on-summary-no-format.prompt.txt" "$WORK/prompts/C.prompt.txt"
cp "$PROMPTS/ldr81-reflect-on-summary-concrete.prompt.txt" "$WORK/prompts/D.prompt.txt"

git -C "$WORK" init -q
git -C "$WORK" config user.email "record@example.invalid"
git -C "$WORK" config user.name "ldr81-reflect record"
git -C "$WORK" add -A
git -C "$WORK" commit -q -m "harness start"

lgcov() { (cd "$WORK" && uv run --project "$ROOT" --no-sync lgcov "$@"); }

python3 - "$WORK/topics.json" "$WORK/topics-5.json" "$WORK/topics-rest.json" <<'PY'
import json, sys
from pathlib import Path
topics = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
Path(sys.argv[2]).write_text(json.dumps(topics[:5]), encoding="utf-8")
Path(sys.argv[3]).write_text(json.dumps(topics[5:]), encoding="utf-8")
PY

echo "Timing 5 baseline cases..."
T0="$(python3 -c 'import time; print(time.time())')"
lgcov record --inputs "$WORK/topics-5.json"
T1="$(python3 -c 'import time; print(time.time())')"
cp "$WORK/cassettes/baseline.json" "$WORK/cassettes/timer.json"
FIVE="$(python3 -c "print(float('$T1')-float('$T0'))")"
# Remaining: 85 more baseline runs + 4 overlays of 74.
EST="$(python3 -c "print(($FIVE/5.0)*(85+4*74))")"
echo "five_cases_s=$FIVE estimate_remaining_s=$EST"
python3 -c "import sys; sys.exit(0 if float('$EST') <= 7200 else 1)" \
  || die "stop: estimated remaining time ${EST}s is over 2 hours."

echo "Recording the other 85 topics (no second search of the first 5)..."
lgcov record --inputs "$WORK/topics-rest.json"
python3 - "$WORK/cassettes/timer.json" "$WORK/cassettes/baseline.json" <<'PY'
import json, sys
from pathlib import Path
first, second = Path(sys.argv[1]), Path(sys.argv[2])
a = json.loads(first.read_text(encoding="utf-8"))
b = json.loads(second.read_text(encoding="utf-8"))
a["runs"] = list(a["runs"]) + list(b["runs"])
assert len(a["runs"]) == 90, len(a["runs"])
second.write_text(json.dumps(a, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY

echo "Keeping the first 74 runs whose web_research returned results..."
python3 - "$WORK/cassettes/baseline.json" <<'PY' || die "stop: fewer than 74 of 90 runs had search results."
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
doc = json.loads(path.read_text(encoding="utf-8"))

def hit(run):
    for step in run.get("steps") or []:
        if step.get("node") == "web_research":
            sources = (step.get("output") or {}).get("sources_gathered") or []
            return any(str(item).strip() for item in sources)
    return False

kept = [run for run in doc["runs"] if hit(run)]
if len(kept) < 74:
    raise SystemExit(f"need 74 runs with search results, found {len(kept)}")
doc["runs"] = kept[:74]
path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
cp "$WORK/cassettes/baseline.json" "$LOGDIR/baseline-$STAMP.json"  # local only, gitignored

HEAD="$(git -C "$WORK" rev-parse HEAD)"
cat > "$WORK/lgcov-round.yaml" <<EOF
version: 1
gate_cases:
  path: cassettes/baseline.json
kpis:
  - name: reflect_not_fallback
    tags: [requirement]
  - name: reflect_not_example_copy
    tags: [format]
delta_1: 0.0
prior_rho: 0.6
candidates:
  - $HEAD
stop_rules:
  max_cases: 800
EOF
lgcov round new

TIMINGS="$RESULTS/timings.json"
python3 - "$TIMINGS" "$FIVE" "$EST" <<'PY'
import json, sys, time
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps({
    "five_cases_s": float(sys.argv[2]),
    "estimate_remaining_s": float(sys.argv[3]),
    "started_unix": time.time(),
}, indent=2) + "\n", encoding="utf-8")
PY

for name in A B C D; do
  echo "Propose $name (one run, no retry)..."
  set +e
  lgcov propose --node reflect_on_summary --prompt "$WORK/prompts/${name}.prompt.txt" \
    --optimiser-proposal --budget-seconds 7200 > "$RESULTS/${name}.json" 2> "$RESULTS/${name}.gate.md"
  code=$?
  set -e
  echo "candidate $name exit $code"
done

ollama list | awk 'NR==1 || /^llama3\.2/' > "$RESULTS/ollama-list.txt"
python3 - "$RESULTS" "$WORK/cassettes/baseline.json" "$WORK/cassettes/timer.json" <<'PY'
import hashlib, json, sys
from pathlib import Path
results, baseline, timer = map(Path, sys.argv[1:])
def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
model = ""
for line in (results / "ollama-list.txt").read_text(encoding="utf-8").splitlines()[1:]:
    parts = line.split()
    if parts and parts[0].startswith("llama3.2"):
        model = parts[1] if len(parts) > 1 else ""
        break
counts = {}
for name in "ABCD":
    gate = results / f"{name}.gate.md"
    if gate.is_file():
        # filled below via helper-equivalent parse in this process
        pass
(results / "recording-hashes.json").write_text(json.dumps({
    "baseline_sha256": digest(baseline),
    "timer_five_sha256": digest(timer),
    "llama3.2_digest": model,
    "note": "Hashes only. Page text and search snippets stay in the temp recording.",
}, indent=2) + "\n", encoding="utf-8")
PY

python3 - "$RESULTS" <<'PY'
import json, re, sys
from pathlib import Path
results = Path(sys.argv[1])
row = re.compile(r"^\| (?P<name>[^|]+?) \| (?P<n>\d+) \| (?P<base>\d+)% \| (?P<pr>\d+)% ")
for name in "ABCD":
    gate = results / f"{name}.gate.md"
    if not gate.is_file():
        continue
    counts = {}
    for line in gate.read_text(encoding="utf-8").splitlines():
        match = row.match(line)
        if match is None:
            continue
        kpi = match.group("name").replace(" (advisory)", "").strip()
        n = int(match.group("n"))
        counts[kpi] = [
            round(n * (1 - int(match.group("base")) / 100)),
            round(n * (1 - int(match.group("pr")) / 100)),
        ]
    (results / f"{name}.counts.json").write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
PY

echo "RESULTS=$RESULTS"
for name in A B C D; do
  grep -q '^| reflect_not_fallback | 74 |' "$RESULTS/${name}.gate.md" \
    || die "INVALID: candidate $name did not judge all 74 cases. Do not use these results."
done
echo "Done. Table numbers are in $RESULTS; this script does not commit or push."
