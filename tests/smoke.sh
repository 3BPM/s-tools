#!/usr/bin/env bash
# Offline smoke tests for gpu-ops-toolkit. Safe to run without a GPU.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

TMP="$(mktemp -d)"
cleanup() {
    rm -rf -- "$TMP"
}
trap cleanup EXIT

pass() { printf '  ok   %s\n' "$1"; }
fail() { printf '  FAIL %s\n' "$1" >&2; exit 1; }
section() { printf '\n== %s ==\n' "$1"; }

section "Shell syntax"
for file in install.sh shellrc.sh start-sweb.sh sweb/start.sh scripts/*.sh; do
    bash -n "$file" || fail "bash -n $file"
done
pass "bash -n"

section "Python compilation"
python3 - <<'PY'
import pathlib
import sys

files = list(pathlib.Path("scripts").glob("*.py")) + [pathlib.Path("sweb/app.py")]
for path in files:
    source = path.read_text(encoding="utf-8")
    compile(source, str(path), "exec")
print(f"compiled {len(files)} python files")
PY
pass "py_compile equivalent"

section "Command-line help"
bash scripts/select_best_gpu.sh --help >/dev/null || fail "select_best_gpu.sh --help"
bash scripts/tensorboard.sh --help >/dev/null || fail "tensorboard.sh --help"
bash scripts/forward_port.sh --help >/dev/null || fail "forward_port.sh --help"
bash scripts/showdockers.sh --help >/dev/null || fail "showdockers.sh --help"
bash scripts/hf-fast.sh --help >/dev/null || fail "hf-fast.sh --help"
bash scripts/cudaenv.sh --help >/dev/null || fail "cudaenv.sh --help"
bash scripts/checkcpulimit.sh >/dev/null || fail "checkcpulimit.sh"
if [[ -f scripts/torchgputest.py ]]; then
    python3 scripts/torchgputest.py --help >/dev/null || fail "torchgputest.py --help"
    python3 scripts/gpu.py --help >/dev/null || fail "gpu.py --help"
    python3 scripts/runscript.py --help >/dev/null || fail "runscript.py --help"
fi
if bash scripts/hf-fast.sh >/dev/null 2>&1; then
    fail "hf-fast.sh without REPO_ID should fail"
fi
pass "help and argument validation"

section "GPU selection and waiting (fake nvidia-smi)"
mkdir -p "$TMP/bin"
cat > "$TMP/bin/nvidia-smi" <<'FAKE'
#!/usr/bin/env bash
case "$*" in
    *"index,memory.free,memory.total,utilization.gpu"*)
        printf '0, 20000, 24576, 10\n1, 24000, 24576, 0\n2, 24000, 24576, 30\n' ;;
    *"index,memory.total,memory.free,utilization.gpu"*)
        printf '0, 24576, 20000, 10\n1, 24576, 24000, 0\n2, 24576, 24000, 30\n' ;;
    *"index,free_memory"*) printf '0, 1, 2\n' ;;
    *"--query-gpu=index"*) printf '0\n1\n2\n' ;;
    *) exit 1 ;;
esac
FAKE
chmod +x "$TMP/bin/nvidia-smi"

PATH="$TMP/bin:$PATH" bash -c '
    set -e
    source scripts/select_best_gpu.sh >/dev/null
    [[ "$CUDA_VISIBLE_DEVICES" == "1" ]]
' || fail "select_best_gpu.sh auto-select should pick GPU 1"
PATH="$TMP/bin:$PATH" bash -c '
    set -e
    source scripts/select_best_gpu.sh 0,2 >/dev/null
    [[ "$CUDA_VISIBLE_DEVICES" == "0,2" ]]
' || fail "select_best_gpu.sh manual list"
PATH="$TMP/bin:$PATH" python3 scripts/runscript.py --memory 20 --dry-run --max-wait 5 echo hi \
    | grep -q 'CUDA_VISIBLE_DEVICES=1' || fail "runscript.py dry-run selection"
pass "select_best_gpu.sh and runscript.py"

section "SSH port forwarding (dry run)"
bash scripts/forward_port.sh --dry-run -r 6006 -l 16000 --batch user@example.invalid \
    | grep -q -- '-L 127.0.0.1:16000:127.0.0.1:6006' || fail "forward_port.sh dry-run"

section "SSH login parser and report"
cat > "$TMP/auth.log" <<'LOG'
Dec 22 09:15:01 gpu-node sshd[101]: Accepted publickey for alice from 10.0.0.5 port 51000 ssh2: RSA SHA256:abc
Dec 22 09:16:02 gpu-node sshd[102]: Failed password for invalid user admin from 203.0.113.9 port 44000 ssh2
Dec 22 10:20:03 gpu-node sshd[103]: Accepted password for bob from 10.0.0.6 port 51001 ssh2
Dec 22 16:40:06 gpu-node sshd[105]: Accepted publickey for alice from 10.0.0.5 port 51002 ssh2
2026-12-23T08:06:00+08:00 gpu-node sshd[107]: Disconnected from user carol 198.51.100.7 port 51003
LOG
python3 scripts/ssh_log_parser.py "$TMP/auth.log" -o "$TMP/events.json.gz" >/dev/null || fail "ssh_log_parser.py"
python3 scripts/ssh_login_report.py "$TMP/events.json.gz" -o "$TMP/report" >/dev/null 2>&1 || fail "ssh_login_report.py"
grep -q 'alice' "$TMP/report/ssh_login_report.html" || fail "SSH report HTML missing user data"
grep -q 'Accepted logins: 3' "$TMP/report/ssh_login_report.md" || fail "SSH report Markdown count"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["total_accepted"] == 3, d' "$TMP/report/ssh_login_summary.json" || fail "SSH summary JSON"
printf '[]' > "$TMP/empty.json"
python3 scripts/ssh_login_report.py "$TMP/empty.json" -o "$TMP/empty-report" >/dev/null 2>&1 || fail "SSH report with empty input"
grep -q 'No accepted login events' "$TMP/empty-report/ssh_login_report.md" || fail "empty SSH report message"
pass "parser, HTML/Markdown/JSON report and empty input"

section "Shell installer"
RC_FILE="$TMP/bashrc"
printf '# existing line\n' > "$RC_FILE"
bash install.sh --rc "$RC_FILE" >/dev/null
grep -q '# >>> gpu-ops-toolkit managed block >>>' "$RC_FILE" || fail "install.sh marker"
bash install.sh --rc "$RC_FILE" >/dev/null
[[ "$(grep -c '# >>> gpu-ops-toolkit managed block >>>' "$RC_FILE")" -eq 1 ]] || fail "install.sh idempotency"
bash -c '
    set -e
    source "$1"
    type td >/dev/null
    type start_dify >/dev/null
    alias selectgpu >/dev/null
    alias hfdownload >/dev/null
' _ "$RC_FILE" || fail "sourced shell helpers"
bash install.sh --rc "$RC_FILE" --uninstall >/dev/null
if grep -q 'gpu-ops-toolkit managed block' "$RC_FILE"; then
    fail "install.sh --uninstall"
fi
pass "install, idempotent reinstall, source and uninstall"

section "SWeb dashboard"
if python3 -c 'import flask, psutil' >/dev/null 2>&1; then
    python3 - <<'PY'
import json
import sys

sys.path.insert(0, "sweb")
import app as web

client = web.app.test_client()
assert client.get("/").status_code == 200
assert client.get("/health").get_json()["ok"] is True
assert client.get("/api/info").get_json()["mode"] == "local"

response = client.post("/api/chat", json={"messages": [{"role": "user", "content": "status"}]})
assert response.status_code == 200
data = response.get_json()
assert "CPU" in data["reply"], data
assert "get_system_status" in data["tools_used"], data

response = client.post("/api/chat", json={"messages": [{"role": "user", "content": "help"}]})
assert "Local demo mode" in response.get_json()["reply"]

seen = []

def fake_call_llm(config, messages, tools):
    for message in messages:
        if message.get("role") == "tool":
            seen.append(message.get("content", ""))
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "run_command", "arguments": json.dumps({"command": "echo should-not-run"})},
                        }
                    ],
                }
            }
        ]
    }

original = web.call_llm
web.call_llm = fake_call_llm
try:
    cfg = {
        "api_key": "test",
        "base_url": "http://localhost",
        "model": "test",
        "mode": "api",
        "allow_commands": False,
        "allow_any_path": False,
    }
    reply, used = web.api_reply(cfg, [{"role": "user", "content": "please run a command"}])
finally:
    web.call_llm = original
assert used == [], used
assert seen and all("Tool not available" in item for item in seen), seen
assert "too many tool call rounds" in reply, reply
print("SWeb local mode, health and disabled run_command tool verified")
PY
    pass "SWeb routes and disabled command tool"
else
    printf '  skip SWeb tests (flask or psutil not installed)\n'
fi

printf '\nAll smoke tests passed.\n'
