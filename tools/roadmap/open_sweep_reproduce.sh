#!/usr/bin/env bash
# Rebuild every derived file of the open-model sweep report from the codings on disk (no model is called).
#
# Run from the repository root, with private/ present:
#   bash tools/roadmap/open_sweep_reproduce.sh            # prefix s1, every s1-* tag found
#   bash tools/roadmap/open_sweep_reproduce.sh s1 qwen3.5-27b gemma4-31b   # only these models
#
# Steps
#   1. g33 verify --open-tag, once per tag: the run's system prompt and every paper's input text are the frozen ones
#      (the source-drift part needs the sources; on a machine without them it reports "no longer buildable")
#   2. g40: per-tag audit (protocol, coverage, outcome kinds, cost)      -> derived/open_sweep/<prefix>_audit.json
#   3. g38: agreement with Claude, calc1 and r2 papers, strict and tolerant validation, with the noise floor
#      (Claude calc1 run vs Claude gold-r2 run)                          -> derived/model_agreement/<prefix>-<set>-<mode>.json
#   4. g41: report tables with 95% intervals                            -> derived/open_sweep/<prefix>_tables.{md,json}
set -euo pipefail
PREFIX=${1:-s1}; shift || true
OPEN=private/analysis/codings/open
API=private/analysis/codings/api
if [ $# -gt 0 ]; then MODELS=("$@"); else
  MODELS=(); for d in "$OPEN/$PREFIX"-*; do [ -f "$d/run.json" ] && MODELS+=("${d#"$OPEN/$PREFIX"-}"); done
fi
echo "models: ${MODELS[*]}"

for m in "${MODELS[@]}"; do
  python tools/roadmap/g33_handoff.py verify --task inquiry --open-tag "$PREFIX-$m"
done

python tools/roadmap/g40_open_sweep_audit.py --prefix "$PREFIX"

CODERS=(); for m in "${MODELS[@]}"; do CODERS+=("$m=$OPEN/$PREFIX-$m"); done
for SET in calc1 r2; do
  for MODE in strict tolerant; do
    FLAG=(); [ "$MODE" = tolerant ] && FLAG=(--tolerate-long-quotes)
    python tools/roadmap/g38_model_agreement.py --name "$PREFIX-$SET-$MODE" "${FLAG[@]}" \
      claude="$API/$SET" "${CODERS[@]}" --floor claude-a="$API/calc1" claude-b="$API/gold-r2"
  done
done

python tools/roadmap/g41_open_sweep_tables.py --prefix "$PREFIX"
