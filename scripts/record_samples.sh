#!/usr/bin/env bash
# Record all three sample runs back to back, at the product defaults.
#
# Usage:   bash scripts/record_samples.sh
# Needs:   GROQ_API_KEY, and optionally ADZUNA_APP_ID / ADZUNA_APP_KEY.
#          Put them in .env (cp .env.example .env) and this script loads them.
# Log:     logs/record_samples.log  (the whole run), plus one log per sample in logs/.
# State:   the three runs share .data/store.json, so run_count climbs 1, 2, 3 across
#          the set. Delete it first if each brief should start from a fresh profile.
#
# Cost:    roughly 15,000 to 20,000 Groq tokens per run, so about 45,000 to 60,000
#          for the set. A model's free tier allows 200,000 tokens a day, and the
#          batch pool spreads work across three models, so one clean set fits
#          comfortably inside a fresh day.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

# requirements.txt does not install the package, so src/ has to be on the path for
# `python -m talent_scout.cli` to import.
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"

if [ -f .env ]; then set -a; . ./.env; set +a; fi
if [ -z "${GROQ_API_KEY:-}" ]; then
  echo "GROQ_API_KEY is not set. Put it in .env or export it first." >&2
  exit 1
fi

PY=python
[ -x .venv/bin/python ] && PY=.venv/bin/python
if ! "$PY" -c "import talent_scout" 2>/dev/null; then
  echo "Cannot import talent_scout with $PY. Run this from the repository root." >&2
  exit 1
fi

mkdir -p logs
LOG="logs/record_samples.log"
: > "$LOG"

run() {
  local name=$1; shift
  echo "=== $(date +%T) ${name} ===" | tee -a "$LOG"
  "$@" > "logs/${name}.log" 2>&1
  local code=$?
  echo "=== $(date +%T) ${name} exit=${code} ===" | tee -a "$LOG"
  return $code
}

run clear "$PY" -m talent_scout.cli run \
  --request "Data Analyst, Bangalore" --user sample \
  --out samples/clear_request_data_analyst_bangalore
run ambiguous "$PY" -m talent_scout.cli run \
  --request "Engineer, Texas" --user sample \
  --answers samples/answers_ambiguous.json \
  --out samples/ambiguous_request_engineer_texas
run plan_review "$PY" -m talent_scout.cli run \
  --request "Data Analyst, Bangalore" --user sample --review-plan \
  --answers samples/answers_plan_review.json \
  --out samples/plan_review_edited_plan

echo | tee -a "$LOG"
echo "Done. Figures per run:" | tee -a "$LOG"
"$PY" - <<'PY' | tee -a "$LOG"
import glob, json
for path in sorted(glob.glob("samples/*/brief.json")):
    d = json.load(open(path)); rn = d["run_notes"]
    print(f"{path}: {d['postings_analysed']} postings, {rn['duration_seconds']}s, "
          f"{rn['batches']} batches, routing {rn.get('batch_routing')}, "
          f"retries {len(rn['model_retries'])}, band {d['recommendations']['salary_band']['display']}")
PY
echo "Logs: $LOG and logs/<sample>.log" | tee -a "$LOG"
