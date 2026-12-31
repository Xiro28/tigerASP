#!/bin/bash
# Once, on the login node (it needs the internet): bash benchmarks/tools/slurm/setup.sh
# A conda environment "tiger" with tigerASP, Ollama in ~/ollama (no root), and the two models (23 GB).
set -euo pipefail
cd "$(dirname "$0")/../../.."
OLLAMA_VERSION=0.40.25  # the one of the runs on laia-3
OLLAMA_HOME="${OLLAMA_HOME:-$HOME/ollama}"
export OLLAMA_MODELS="$OLLAMA_HOME/models" OLLAMA_HOST="127.0.0.1:$((20000 + UID % 20000))"

source "$(conda info --base)/etc/profile.d/conda.sh"
conda env list | grep -qE '^tiger\s' || conda create -y -n tiger -c conda-forge python=3.13 zstd poetry
conda activate tiger
POETRY_VIRTUALENVS_CREATE=false poetry install --with bench

mkdir -p "$OLLAMA_MODELS" results
if [ ! -x "$OLLAMA_HOME/bin/ollama" ]; then
    curl -fL "https://github.com/ollama/ollama/releases/download/v$OLLAMA_VERSION/ollama-linux-amd64.tar.zst" | zstd -d | tar -x -C "$OLLAMA_HOME"
fi
"$OLLAMA_HOME/bin/ollama" serve > "$OLLAMA_HOME/setup.log" 2>&1 &
trap 'kill %1' EXIT
for _ in $(seq 30); do curl -fs "http://$OLLAMA_HOST/api/version" > /dev/null && break; sleep 1; done
"$OLLAMA_HOME/bin/ollama" pull qwen3.8:27b
"$OLLAMA_HOME/bin/ollama" pull qwen3-embedding:8b
"$OLLAMA_HOME/bin/ollama" list  # on laia-3 qwen3.8:27b is aaee06c39dcf, qwen3-embedding:8b 64b933495768
python cli.py --help > /dev/null && echo "ready: python benchmarks/tools/ablation.py watch --workers 4"
