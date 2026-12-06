#!/bin/bash
# The 9 problems benchmarked with one model after the other, unattended: start it in screen and log out.
#
#   screen -dmS bench_models ./bench_models.sh
#
# Each model: its label, its env (model, reasoning, sampling). Output in results/bench/<time>-<label>/, log in
# results/bench/last_<label>.out (ends with BENCH_DONE). A model starts when the one before has ended, also if it failed.
cd "$(dirname "$0")" || exit 1
set -a; . ../agentic-asp-solver/.env; set +a  # LAIA_API_KEY

PROBLEMS=ball_sort,buttons_and_scissors,centered_door,crazy_frog,slant,strawberry_vanilla,hot_pots,minizinc_derby,water_sort
COMMON="PROVIDER=ollama PROVIDER_BASE_URL=https://laia-1.alviano.net:11444/gpu-0 PROVIDER_API_KEY=$LAIA_API_KEY NUM_CTX=0 LLM_CACHE=cache/v2.sqlite LLM_TIMEOUT=1800"

MODELS=(
  # gpt-oss: reasoning on, its advised sampling
  "v2-gptoss20|MODEL_NAME=gpt-oss:20b THINK=true TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0"
  # qwen3.5 without reasoning, the sampling Qwen advises without reasoning
  "v2-qwen35-nothink|MODEL_NAME=qwen3.5:35b THINK=false TEMPERATURE=0.7 TOP_P=0.8 TOP_K=20"
)

for entry in "${MODELS[@]}"; do
  label=${entry%%|*}
  out=results/bench/last_${label}.out
  echo "$(date '+%F %T') start $label" >> results/bench/bench_models.log
  env $COMMON ${entry#*|} ../agentic-asp-solver/.venv/bin/python bench.py -p "$PROBLEMS" -c agent --label "$label" 2>&1 | tee "$out"
  echo BENCH_DONE >> "$out"
  echo "$(date '+%F %T') end $label" >> results/bench/bench_models.log
done
