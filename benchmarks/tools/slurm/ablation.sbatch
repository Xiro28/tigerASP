#!/bin/bash
# A worker of the ablations (benchmarks/tools/ablation.py) on one GPU of the cluster, with an Ollama of its own. After setup.sh, from the
# folder of tigerASP, in a tmux of the login node: this gives the jobs, and gives them again when they are killed:
#   python benchmarks/tools/ablation.py watch --workers 4
# By hand: sbatch benchmarks/tools/slurm/ablation.sbatch [options of ablation.py run], as many times as the GPUs to use.
# The same --gres for a whole campaign: another slice of the GPU has another speed, and the minutes of a run are fixed.
# Eight hours at a time: a short job finds a place sooner; then it goes back to the queue by itself.
# Ten cores: 4 for the clingo of the agent, 4 for that of the run being scored (CORES in ablation.py; watch --cores 5: one at a time), 2 for Ollama and Python. With fewer the
# two would slow each other down, and their time limits would mean something else.
#SBATCH --job-name=tiger-ablation
#SBATCH --partition=aiq
#SBATCH --gres=gpu:4g.71gb:1
#SBATCH --cpus-per-task=10
#SBATCH --mem=64G
#SBATCH --time=08:00:00
#SBATCH --requeue
#SBATCH --open-mode=append
#SBATCH --output=results/slurm-%x-%j.log
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
[ -f cli.py ] || { echo "sbatch must be given from the folder of tigerASP"; exit 1; }
OLLAMA_HOME="${OLLAMA_HOME:-$HOME/ollama}"
export OLLAMA_MODELS="$OLLAMA_HOME/models" OLLAMA_HOST="127.0.0.1:$((20000 + SLURM_JOB_ID % 20000))"  # its own port: more jobs on a node
export OLLAMA_KEEP_ALIVE=-1 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=2 no_proxy=127.0.0.1,localhost NO_PROXY=127.0.0.1,localhost
source "$(conda info --base 2> /dev/null || echo "$HOME/miniconda3")/etc/profile.d/conda.sh"
conda activate tiger

echo "$(date '+%d %H:%M:%S') job $SLURM_JOB_ID on $(hostname), $SLURM_CPUS_PER_TASK cores"
nvidia-smi -L
"$OLLAMA_HOME/bin/ollama" serve > "$OLLAMA_HOME/serve-$SLURM_JOB_ID.log" 2>&1 &
server=$!
trap 'kill $server 2> /dev/null' EXIT
for _ in $(seq 60); do curl -fs "http://$OLLAMA_HOST/api/version" > /dev/null && break; sleep 1; done

# What is loaded must be whole in the GPU, or nothing starts: on the CPU the runs would be slow, and not comparable
# (a model that does not load in 15 minutes ends the job: it would hold the GPU for nothing)
curl -fs --max-time 900 "http://$OLLAMA_HOST/api/embed" -d '{"model": "qwen3-embedding:8b", "input": "x"}' > /dev/null
curl -fs --max-time 900 "http://$OLLAMA_HOST/api/generate" -d '{"model": "qwen3.8:27b", "prompt": "Hi", "stream": false, "think": false, "options": {"num_ctx": 131072, "num_predict": 8}}' > /dev/null
curl -fs "http://$OLLAMA_HOST/api/ps" | python -c '
import json, sys
found = json.load(sys.stdin)["models"]
for m in found:
    print(m["name"], f"{m['"'"'size_vram'"'"'] / 1e9:.1f} of {m['"'"'size'"'"'] / 1e9:.1f} GB in the GPU")
sys.exit(not found or any(m["size_vram"] < m["size"] for m in found))' || { echo "a model is not whole in the GPU: see $OLLAMA_HOME/serve-$SLURM_JOB_ID.log"; exit 1; }

ABLATION_GPU="$(nvidia-smi -L | grep MIG | head -1 | cut -d: -f1 || true)"
export ABLATION_GPU
python benchmarks/tools/ablation.py run --server "http://$OLLAMA_HOST" --hours 7.8 "$@" &
worker=$!
trap 'kill $worker 2> /dev/null; wait $worker; kill $server 2> /dev/null; exit 143' TERM  # what it was at goes back to the queue
code=0
wait $worker || code=$?
if [ "$code" = 75 ]; then  # its hours are over, and there is more to do
    scontrol requeue "$SLURM_JOB_ID"
fi
exit "$code"
