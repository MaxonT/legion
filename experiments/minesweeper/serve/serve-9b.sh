#!/usr/bin/env bash
# Base Qwen3.5-9B and the Qwen3.5-9B-SwarmMath SFT (v01.08, step-285) on one GPU of one HF Job,
# behind auth_shim.py (README.md, "9B arms"). Run in vllm/vllm-openai:v0.33.0 with the SFT
# weights mounted at /model and this folder at /serve; SHIM_SECRET comes from --secrets.
#   base: 127.0.0.1:8001, served as Qwen/Qwen3.5-9B (public weights, pinned revision)
#   sft:  127.0.0.1:8002, served as HuggingFaceSwarms/Qwen3.5-9B-SwarmMath-SFT-v01.08
#   shim: 0.0.0.0:8000 -> /<secret>/base/v1/... and /<secret>/sft/v1/...
# Both: thinking off by default, Qwen's non-thinking sampling (temperature 0.7, top-p 0.8,
# top-k 20, presence penalty 1.5) as the server's defaults (legion sends no sampling), text only.
set -euo pipefail
export HF_HUB_DISABLE_PROGRESS_BARS=1
GEN='{"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5}'
common=(--host 127.0.0.1 --max-model-len "${MAX_MODEL_LEN:-131072}" --max-num-seqs "${MAX_SEQS:-32}"
  --gpu-memory-utilization "${GPU_SHARE:-0.44}" --limit-mm-per-prompt '{"image": 0, "video": 0}'
  --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3
  --default-chat-template-kwargs '{"enable_thinking": false}' --override-generation-config "$GEN")

wait_up() {  # port, pid
  for _ in $(seq 1 180); do
    python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$1/health', timeout=3)" 2>/dev/null && return 0
    kill -0 "$2" 2>/dev/null || { echo "serve-9b: server on :$1 exited" >&2; exit 1; }
    sleep 5
  done
  echo "serve-9b: server on :$1 not up after 15 min" >&2; exit 1
}

# one at a time: each vLLM sizes its cache from the GPU memory free when it starts
env -u SHIM_SECRET vllm serve Qwen/Qwen3.5-9B --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a \
  --served-model-name Qwen/Qwen3.5-9B --port 8001 "${common[@]}" &
BASE=$!
wait_up 8001 $BASE
echo "serve-9b: base up"
env -u SHIM_SECRET vllm serve /model --served-model-name HuggingFaceSwarms/Qwen3.5-9B-SwarmMath-SFT-v01.08 \
  --port 8002 "${common[@]}" &
SFT=$!
wait_up 8002 $SFT
echo "serve-9b: sft up"
SHIM_ROUTES=base=8001,sft=8002 python3 /serve/auth_shim.py &
SHIM=$!
echo "serve-9b: ready"
wait -n $BASE $SFT $SHIM
echo "serve-9b: a process exited; stopping" >&2
kill $BASE $SFT $SHIM 2>/dev/null || true
exit 1
