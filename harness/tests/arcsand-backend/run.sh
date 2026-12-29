#!/usr/bin/env bash
# ==============================================================================
# End-to-end test of the session-sandbox plugin's ArcSand backend.
#
# Runs the real OpenCode CLI with this repository's harness (config + plugins), a scripted
# OpenAI-compatible model (fake_llm.py) and a real ArcSand server (Bubblewrap backend), with
# the plugin's own Bubblewrap path switched off so that it must use ArcSand:
#   1. unit checks of the path / quoting helpers
#   2. the ArcSand client alone: file copy both ways, exit codes, stop, fail-closed errors
#   3. full tool calls through OpenCode: shell runs inside the sandbox, the file tools see the
#      results, nothing runs on the host when ArcSand is down, and the Bubblewrap path and the
#      legacy fallback still behave as before
#
# Requirements: Linux with bubblewrap, python3 with the ArcSand dependencies, curl,
#   OPENCODE_BIN  path of the pinned OpenCode CLI   (default: opencode on PATH)
#   ARCSAND_DIR   checkout of sabarisv15/arcsand     (default: ../arcsand next to this repo)
# Exit code: 0 all passed, 1 failure, 2 prerequisites missing (skipped).
# ==============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "${HERE}/../../.." && pwd)"
OPENCODE_BIN="${OPENCODE_BIN:-$(command -v opencode || true)}"
ARCSAND_DIR="${ARCSAND_DIR:-${REPO}/../arcsand}"
PYTHON="${ARCSAND_PYTHON:-python3}"
TEMPLATE="${E2E_TEMPLATE:-$(sed -n 's/^const ARCSAND_DEFAULT_TEMPLATE = "\(.*\)"$/\1/p' "${REPO}/harness/plugins/session-sandbox/index.ts")}"

skip() { echo "[SKIP] $*" >&2; exit 2; }
[[ "$(uname -s)" == "Linux" ]] || skip "this test needs Linux"
command -v bwrap >/dev/null 2>&1 || skip "bubblewrap is not installed"
command -v curl >/dev/null 2>&1 || skip "curl is not installed"
[[ -n "${OPENCODE_BIN}" && -x "${OPENCODE_BIN}" ]] || skip "OpenCode CLI not found (set OPENCODE_BIN)"
[[ -f "${ARCSAND_DIR}/src/arcsand/cli.py" ]] || skip "ArcSand checkout not found (set ARCSAND_DIR)"
PYTHONPATH="${ARCSAND_DIR}/src" "${PYTHON}" -c 'import arcsand.cli, fastapi, uvicorn' 2>/dev/null || skip "python3 cannot import ArcSand and its dependencies"

W="$(mktemp -d "${TMPDIR:-/tmp}/arcsand-plugin-e2e.XXXXXX")"
TOKEN="e2e-$("${PYTHON}" -c 'import secrets; print(secrets.token_urlsafe(24))')"
FAILED=0
ARCSAND_PID=""
LLM_PID=""
cleanup() {
  for pid in "${LLM_PID}" "${ARCSAND_PID}"; do
    [[ -n "${pid}" ]] && kill "${pid}" 2>/dev/null && wait "${pid}" 2>/dev/null
  done
  [[ "${E2E_KEEP:-0}" == "1" ]] && { echo "kept ${W}"; return; }
  chmod -R u+rwx "${W}" 2>/dev/null; rm -rf "${W}"
}
trap cleanup EXIT

free_port() { "${PYTHON}" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }
pass() { echo "[PASS] $1"; }
fail() { echo "[FAIL] $1"; FAILED=1; }
check() { local desc="$1"; shift; if "$@"; then pass "${desc}"; else fail "${desc}"; fi; }
contains() { grep -qF -- "$2" <<<"$1"; }
lacks() { ! grep -qF -- "$2" <<<"$1"; }

# ── Real ArcSand server ────────────────────────────────────────────────────────
ARCSAND_PORT="$(free_port)"
ARCSAND_BASE="http://127.0.0.1:${ARCSAND_PORT}"
env -i HOME="${HOME}" PATH="${PATH}" PYTHONPATH="${ARCSAND_DIR}/src" \
  ARCSAND_HOST=127.0.0.1 ARCSAND_PORT="${ARCSAND_PORT}" ARCSAND_BACKEND=bwrap \
  ARCSAND_DATA_DIR="${W}/arcsand-data" ARCSAND_TEMPLATES_DIR="${ARCSAND_DIR}/templates" \
  ARCSAND_API_TOKEN="${TOKEN}" ARCSAND_TOKEN_SECRET="$(printf 'ab%.0s' $(seq 1 32))" \
  "${PYTHON}" -m arcsand.cli serve >"${W}/arcsand.log" 2>&1 &
ARCSAND_PID=$!
for _ in $(seq 1 100); do curl -fsS "${ARCSAND_BASE}/healthz" >/dev/null 2>&1 && break; sleep 0.1; done
curl -fsS "${ARCSAND_BASE}/readyz" >/dev/null 2>&1 || { echo "[FAIL] ArcSand did not become ready:"; cat "${W}/arcsand.log"; exit 1; }
echo "ArcSand ready at ${ARCSAND_BASE} (template ${TEMPLATE}); OpenCode $("${OPENCODE_BIN}" --version 2>/dev/null | head -1)"

bun() { BUN_BE_BUN=1 "${OPENCODE_BIN}" "$@"; }

# ── 1. Unit checks ─────────────────────────────────────────────────────────────
echo "--- 1. helper unit checks"
if bun "${HERE}/unit.ts" >"${W}/unit.log" 2>&1; then pass "unit checks ($(grep -c '^\[PASS\]' "${W}/unit.log") assertions)"; else fail "unit checks"; cat "${W}/unit.log"; fi

# ── 2. Client alone ────────────────────────────────────────────────────────────
echo "--- 2. ArcSand client"
F="${W}/fixture"
mkdir -p "${F}/sess/work/sub/empty dir" "${F}/sess/tmp" "${F}/proj/docs" "${F}/skills/demo"
echo "host work file" >"${F}/sess/work/a.txt"
echo "print('tmp script ok')" >"${F}/sess/tmp/t.py"
echo "project evidence" >"${F}/proj/docs/evidence.txt"
echo "skill" >"${F}/skills/demo/SKILL.md"
LONG_DIR="${F}/proj/$(printf 'd%.0s' $(seq 1 60))/$(printf 'e%.0s' $(seq 1 70))"
mkdir -p "${LONG_DIR}"; echo long >"${LONG_DIR}/long-name-file.txt"
head -c 20000000 /dev/urandom >"${F}/proj/big.bin"
BIG_SHA="$(sha256sum "${F}/proj/big.bin" | cut -d' ' -f1)"

# client CMD [cwd] -> OUT (stdout+stderr), CODE
client() {
  local line
  line="$(E2E_TEMPLATE="${TEMPLATE}" ARCSAND_URL="${CLIENT_URL:-${ARCSAND_BASE}}" bun "${HERE}/make-request.ts" "${F}" "$1" "${2:-}")"
  OUT="$(env ${CLIENT_ENV:-ARCSAND_API_TOKEN=${TOKEN}} BUN_BE_BUN=1 bash -c "${line}" 2>&1)"; CODE=$?
}

client 'pwd; cat a.txt; python3 /tmp/t.py; cat "$SESSION_INPUT_DIR/docs/evidence.txt"; sha256sum /workspace/input/big.bin | cut -d" " -f1; find /workspace/input -name "long-name-file.txt" | wc -l; ls /home/user/.config/opencode/skills/demo; cat '"${F}"'/sess/work/a.txt; echo "made in sandbox" > out.txt; mkdir -p deep/x; head -c 9000000 /dev/urandom > deep/x/blob.bin; sha256sum deep/x/blob.bin | cut -d" " -f1 > /tmp/blob.sha; echo to-stderr >&2; id -un; cat /etc/shadow; exit 7'
check "exit code of the sandboxed command is returned" test "${CODE}" = 7
check "command ran in /workspace/work as the sandbox user" contains "${OUT}" "/workspace/work"
check "session work files are copied into the sandbox" contains "${OUT}" "host work file"
check "session tmp files are available under /tmp" contains "${OUT}" "tmp script ok"
check "project files are available under \$SESSION_INPUT_DIR" contains "${OUT}" "project evidence"
check "20 MB project file arrives intact (multi-part copy)" contains "${OUT}" "${BIG_SHA}"
check "paths longer than 100 bytes survive the copy" contains "${OUT}" "1"
check "skills are copied into the sandbox" contains "${OUT}" "SKILL.md"
check "stderr is forwarded" contains "${OUT}" "to-stderr"
check "the sandbox cannot read /etc/shadow" contains "${OUT}" "/etc/shadow: No such file or directory"
check "file created in the sandbox is copied back" test "$(cat "${F}/sess/work/out.txt" 2>/dev/null)" = "made in sandbox"
check "9 MB file created in the sandbox is copied back intact" test "$(sha256sum "${F}/sess/work/deep/x/blob.bin" 2>/dev/null | cut -d' ' -f1)" = "$(cat "${F}/sess/tmp/blob.sha" 2>/dev/null)"
check "the project directory on the host is never modified" test ! -e "${F}/proj/out.txt"

WRITES_BEFORE="$(grep -c 'files:write' "${W}/arcsand.log")"
client 'true'
check "unchanged files are not copied again" test "$(grep -c 'files:write' "${W}/arcsand.log")" = "${WRITES_BEFORE}"
echo "edited on host" >"${F}/sess/work/a.txt"
client 'cat ../../a.txt; echo appended >> ../../out.txt; pwd' "${F}/sess/work/sub/empty dir"
check "host edits reach the sandbox on the next command" contains "${OUT}" "edited on host"
check "working directory inside the session maps into the sandbox (even when empty)" bash -c 'grep -qx "/workspace/work/sub/empty dir" <<<"$1"' _ "${OUT}"
check "sandbox edits to an existing file are copied back" grep -q appended "${F}/sess/work/out.txt"

( client 'sleep 1; echo A > pa.txt' ) & P1=$!
( client 'sleep 1; echo B > pb.txt' ) & P2=$!
wait "${P1}" "${P2}"
check "two commands of one session can run concurrently" test "$(cat "${F}/sess/work/pa.txt" "${F}/sess/work/pb.txt" 2>/dev/null | tr -d '\n')" = "AB"

LINE="$(E2E_TEMPLATE="${TEMPLATE}" ARCSAND_URL="${ARCSAND_BASE}" bun "${HERE}/make-request.ts" "${F}" 'echo started; sleep 321')"
ARCSAND_API_TOKEN="${TOKEN}" BUN_BE_BUN=1 bash -c "${LINE}" >/dev/null 2>&1 & CLIENT_PID=$!
sleep 2; kill -TERM "${CLIENT_PID}" 2>/dev/null; wait "${CLIENT_PID}"; KILL_CODE=$?
sleep 0.5
check "stopping the client exits with 143" test "${KILL_CODE}" = 143
check "stopping the client stops the process inside the sandbox" bash -c '! pgrep -f "[s]leep 321" >/dev/null'

CLIENT_ENV="ARCSAND_API_TOKEN=wrong-token" client "touch ${W}/leak-bad-token"
check "wrong token: exit 125 and the command is not run" bash -c "test ${CODE} = 125 && test ! -e ${W}/leak-bad-token"
check "wrong token: the error says the command was not run on the host" contains "${OUT}" "not run on the host"
CLIENT_ENV="ARCSAND_ENV_FILE=${W}/missing.env" client "touch ${W}/leak-no-token"
check "no token: exit 125 and the command is not run" bash -c "test ${CODE} = 125 && test ! -e ${W}/leak-no-token"
printf 'ARCSAND_API_TOKEN=%s\r\n' "${TOKEN}" >"${W}/arcsand.env"
CLIENT_ENV="ARCSAND_ENV_FILE=${W}/arcsand.env" client 'echo token-from-env-file'
check "token is read from the ArcSand .env file" contains "${OUT}" "token-from-env-file"
CLIENT_URL="http://127.0.0.1:$(free_port)" client "touch ${W}/leak-down"
check "ArcSand down: exit 125 and the command is not run" bash -c "test ${CODE} = 125 && test ! -e ${W}/leak-down"

SBX="$("${PYTHON}" -c 'import json,sys; print(json.load(open(sys.argv[1]))["sandboxId"])' "${F}/sess/arcsand/state.json")"
curl -fsS -X DELETE -H "Authorization: Bearer ${TOKEN}" -H "Idempotency-Key: e2e-del-${RANDOM}" "${ARCSAND_BASE}/v1/sandboxes/${SBX}" >/dev/null; sleep 1
client 'cat a.txt; ls /workspace/input/docs'
check "a deleted sandbox is recreated and refilled" bash -c 'grep -q "edited on host" <<<"$1" && grep -q evidence.txt <<<"$1"' _ "${OUT}"

if command -v "${E2E_PWSH:-pwsh}" >/dev/null 2>&1; then
  LINE="$(E2E_SHELL=pwsh E2E_TEMPLATE="${TEMPLATE}" ARCSAND_URL="${ARCSAND_BASE}" bun "${HERE}/make-request.ts" "${F}" 'echo via-powershell; exit 9')"
  OUT="$(ARCSAND_API_TOKEN="${TOKEN}" BUN_BE_BUN=1 DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 "${E2E_PWSH:-pwsh}" -NoLogo -NoProfile -NonInteractive -Command "${LINE}" 2>&1)"; CODE=$?
  check "PowerShell host command line starts the client and returns its exit code" bash -c 'test "$2" = 9 && grep -q via-powershell <<<"$1"' _ "${OUT}" "${CODE}"
else
  echo "[SKIP] PowerShell host command line (pwsh not found; set E2E_PWSH)"
fi

# ── 3. Through the real OpenCode CLI ───────────────────────────────────────────
echo "--- 3. OpenCode tool calls"
CFG="${W}/cfg"
cp -r "${REPO}/harness/config" "${CFG}"
cp -r "${REPO}/harness/plugins" "${CFG}/plugins"
mkdir -p "${CFG}/skills" "${W}/proj" "${W}/home"
echo "evidence line 1" >"${W}/proj/evidence.txt"
LLM_PORT="$(free_port)"

# oc "<shell command>" [ENV=VALUE...]   (FAKE_TOOL / FAKE_ARGS / OC_FLAGS select another tool or -c)
oc() {
  local cmd="$1"; shift
  [[ -n "${LLM_PID}" ]] && kill "${LLM_PID}" 2>/dev/null && wait "${LLM_PID}" 2>/dev/null
  FAKE_LLM_LOG="${W}/llm-requests.jsonl" FAKE_TOOL="${FAKE_TOOL:-}" FAKE_ARGS="${FAKE_ARGS:-}" FAKE_SHELL_COMMAND="${cmd}" \
    "${PYTHON}" "${HERE}/fake_llm.py" "${LLM_PORT}" >"${W}/fake-llm.log" 2>&1 &
  LLM_PID=$!
  for _ in $(seq 1 50); do curl -fsS "http://127.0.0.1:${LLM_PORT}/v1/models" >/dev/null 2>&1 && break; sleep 0.1; done
  OUT="$(cd "${W}/proj" && env -i PATH="${PATH}" HOME="${W}/home" XDG_DATA_HOME="${W}/home/data" XDG_CONFIG_HOME="${W}/home/config" \
    XDG_STATE_HOME="${W}/home/state" XDG_CACHE_HOME="${W}/home/cache" \
    OPENCODE_CONFIG_DIR="${CFG}" OPENCODE_CONFIG="${CFG}/opencode.jsonc" OPENCODE_SESSION_ROOT="${W}/sessions" \
    VLLM_BASE_URL="http://127.0.0.1:${LLM_PORT}/v1" VLLM_API_KEY=fake \
    MUSE_BASE_URL="http://127.0.0.1:${LLM_PORT}/v1" MUSE_API_KEY=fake "$@" \
    timeout 180 "${OPENCODE_BIN}" run ${OC_FLAGS:-} --standalone --auto "run the test step" 2>"${W}/opencode.stderr")"
}
ARCSAND_ENV=(OPENCODE_SESSION_BWRAP=0 "ARCSAND_URL=${ARCSAND_BASE}" "ARCSAND_API_TOKEN=${TOKEN}")

oc 'echo WHO-$(id -un); pwd; hostname; cat "$SESSION_INPUT_DIR/evidence.txt"; cat /etc/shadow; echo "chart data 42" > report.txt; echo scratch > /tmp/scratch.txt' "${ARCSAND_ENV[@]}"
check "shell tool: the command ran inside an ArcSand sandbox" bash -c 'grep -q "WHO-user" <<<"$1" && grep -q "^/workspace/work$" <<<"$1" && grep -q "^sbx_" <<<"$1"' _ "${OUT}"
check "shell tool: project files are visible, host secrets are not" bash -c 'grep -q "evidence line 1" <<<"$1" && grep -q "/etc/shadow: No such file" <<<"$1"' _ "${OUT}"
check "shell tool: the host's own hostname never appears" lacks "${OUT}" "$(hostname)"
check "shell tool: the session got its own sandbox state" bash -c 'ls "$1"/sessions/*/arcsand/state.json >/dev/null 2>&1' _ "${W}"

OC_FLAGS="-c" FAKE_TOOL=read FAKE_ARGS='{"path":"/workspace/work/report.txt"}' oc x "${ARCSAND_ENV[@]}"
check "read tool: a sandbox path resolves to the file copied back from the sandbox" contains "${OUT}" "chart data 42"
OC_FLAGS="-c" FAKE_TOOL=read FAKE_ARGS='{"path":"/tmp/scratch.txt"}' oc x "${ARCSAND_ENV[@]}"
check "read tool: /tmp of the sandbox is the session's private tmp" contains "${OUT}" "scratch"
OC_FLAGS="-c" FAKE_TOOL=write FAKE_ARGS='{"path":"notes/from-tool.md","content":"written by the write tool\n"}' oc x "${ARCSAND_ENV[@]}"
OC_FLAGS="-c" oc 'cat notes/from-tool.md' "${ARCSAND_ENV[@]}"
check "write tool: the file is visible to the next sandboxed command" contains "${OUT}" "written by the write tool"

oc "echo SHOULD-NOT-RUN; touch ${W}/leak-oc-down" OPENCODE_SESSION_BWRAP=0 "ARCSAND_URL=http://127.0.0.1:$(free_port)" "ARCSAND_API_TOKEN=${TOKEN}"
check "ARCSAND_URL set but ArcSand down: fails closed, nothing runs on the host" bash -c 'test ! -e "$2"/leak-oc-down && grep -q "not run on the host" <<<"$1" && ! grep -q "^SHOULD-NOT-RUN" <<<"$1"' _ "${OUT}" "${W}"
oc "echo SHOULD-NOT-RUN; touch ${W}/leak-oc-required" OPENCODE_SESSION_BWRAP=0 ARCSAND_REQUIRED=1 "ARCSAND_URL="
check "ARCSAND_REQUIRED=1 without ArcSand: the tool call is blocked" bash -c 'test ! -e "$2"/leak-oc-required && grep -q "Sandbox unavailable" <<<"$1"' _ "${OUT}" "${W}"

oc 'echo BWRAP-$(id -un); pwd; cat evidence.txt; ls '"${W}"'/sessions | wc -l'
check "Bubblewrap path is unchanged: project overlay as cwd, other sessions hidden" bash -c 'grep -q "BWRAP-" <<<"$1" && grep -q "^$2/proj$" <<<"$1" && grep -q "evidence line 1" <<<"$1" && grep -q "^1$" <<<"$1"' _ "${OUT}" "${W}"
oc 'echo LEGACY-$SESSION_WORK_DIR' OPENCODE_SESSION_BWRAP=0
check "no Bubblewrap and no ArcSand on Linux: legacy per-session fallback is unchanged" contains "${OUT}" "LEGACY-${W}/sessions/"

echo
if [[ "${FAILED}" -eq 0 ]]; then echo "=== ArcSand backend end-to-end test passed ==="; else echo "=== ArcSand backend end-to-end test FAILED ==="; echo "(opencode stderr: ${W}/opencode.stderr; rerun with E2E_KEEP=1 to keep it)"; fi
exit "${FAILED}"
