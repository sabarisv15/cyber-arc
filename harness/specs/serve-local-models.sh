#!/usr/bin/env bash
# Offline Local Model & OCR Stack Launcher for Cyber-Arc (ArcNave Production)
#
# Starts 100% loopback-only services (127.0.0.1):
#   1. Muse Glimmer 1.5 30B (Q8_0 GGUF + mmproj + dflash) on http://127.0.0.1:8080/v1
#   2. PaddleOCR-VL-1.8 0.9B (GGUF + mmproj)              on http://127.0.0.1:8118/v1
#   3. Official PaddleOCR-VL-1.8 Layout+VLM HTTP Service  on http://127.0.0.1:8119
#
# Environment overrides:
#   MODEL_DIR=/models
#   LLAMA_SERVER_BIN=llama-server
#   PADDLE_PYTHON=python3
#   PADDLE_SERVICE_SCRIPT=~/.config/opencode/skills/pdf/scripts/paddleocr_vl_service.py
#   MUSE_API_KEY=arcnave-local
#   PADDLE_PARALLEL=8
set -euo pipefail

MODEL_DIR="${MODEL_DIR:-/models}"
LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-llama-server}"
PADDLE_PYTHON="${PADDLE_PYTHON:-python3}"
PADDLE_SERVICE_SCRIPT="${PADDLE_SERVICE_SCRIPT:-$HOME/.config/opencode/skills/pdf/scripts/paddleocr_vl_service.py}"
MUSE_API_KEY="${MUSE_API_KEY:-arcnave-local}"
PADDLE_PARALLEL="${PADDLE_PARALLEL:-8}"
LOG_DIR="${LOG_DIR:-$HOME/.local/share/cyberarc/logs}"
mkdir -p "$LOG_DIR"

echo "[cyberarc-serve] Starting Muse Glimmer 1.5 30B (Q8_0) on 127.0.0.1:8080..."
"$LLAMA_SERVER_BIN" \
  -m "$MODEL_DIR/Muse-Glimmer-1.5-30B-Q8_0.gguf" \
  --mmproj "$MODEL_DIR/mmproj-Muse-Glimmer-1.5-30B-Q8_0.gguf" \
  --image-max-tokens 4096 \
  -md "$MODEL_DIR/dflash-Muse-Glimmer-1.5-30B-Q8_0.gguf" \
  --spec-type draft-dflash2 --spec-draft-n-max 15 \
  -ngld 999 -ngl 999 -fa on --jinja \
  --chat-template-kwargs '{"reasoning_effort":"medium"}' \
  -c 262144 -np 1 -ctk q8_0 -ctv q8_0 \
  --temp 1.0 --top-p 0.95 --top-k 64 \
  -a muse-glimmer-1.5 \
  --host 127.0.0.1 --port 8080 --api-key "$MUSE_API_KEY" --metrics \
  > "$LOG_DIR/muse15-llama.log" 2>&1 &

echo "[cyberarc-serve] Starting PaddleOCR-VL-1.8 0.9B backend on 127.0.0.1:8118 (parallel=$PADDLE_PARALLEL)..."
"$LLAMA_SERVER_BIN" \
  --model "$MODEL_DIR/PaddleOCR-VL-1.8-GGUF.gguf" \
  --mmproj "$MODEL_DIR/PaddleOCR-VL-1.8-GGUF-mmproj.gguf" \
  --alias PaddleOCR-VL-1.8-0.9B \
  -ngl 99 -fa on --ctx-size 32768 --parallel "$PADDLE_PARALLEL" --temp 0 \
  --host 127.0.0.1 --port 8118 \
  > "$LOG_DIR/paddleocr-vl18-llama.log" 2>&1 &

echo "[cyberarc-serve] Starting PaddleOCR-VL-1.8 HTTP service on 127.0.0.1:8119..."
"$PADDLE_PYTHON" "$PADDLE_SERVICE_SCRIPT" \
  --host 127.0.0.1 --port 8119 --device gpu:0 \
  --backend llama-cpp-server \
  --server-url http://127.0.0.1:8118/v1 \
  --model-name PaddleOCR-VL-1.8-0.9B \
  --concurrency "$PADDLE_PARALLEL" \
  > "$LOG_DIR/paddleocr-vl18-service.log" 2>&1 &

echo "[cyberarc-serve] All local loopback services launched. Logs in $LOG_DIR"
wait
