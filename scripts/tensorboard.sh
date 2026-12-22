#!/usr/bin/env bash
# Start TensorBoard in the background on the first free port.
#
# Binds to 127.0.0.1 by default. TensorBoard has no built-in authentication;
# use SSH port forwarding (scripts/forward_port.sh) to access it remotely.
set -uo pipefail

LOG_DIR="./logs"
START_PORT="${TENSORBOARD_PORT:-7777}"
HOST="${TENSORBOARD_HOST:-127.0.0.1}"
LOG_FILE=""

usage() {
    cat <<'EOF'
Usage: tensorboard.sh [LOGDIR [START_PORT]] [OPTIONS]

Starts TensorBoard in the background and prints its URL.

Options:
  --logdir DIR    Directory containing event files (default: ./logs)
  --port PORT     First port to try; increments until a free port is found (default: 7777)
  --host ADDR     Bind address (default: 127.0.0.1)
  --log FILE      Write TensorBoard output to FILE (default: /tmp/gpu-ops-tensorboard-<port>.log)
  -h, --help      Show this help

Environment:
  TENSORBOARD_PORT, TENSORBOARD_HOST
EOF
}

error() {
    echo "Error: $*" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --logdir)
            [[ $# -ge 2 ]] || { error "--logdir requires a value"; exit 2; }
            LOG_DIR="$2"; shift 2 ;;
        --port)
            [[ $# -ge 2 ]] || { error "--port requires a value"; exit 2; }
            START_PORT="$2"; shift 2 ;;
        --host)
            [[ $# -ge 2 ]] || { error "--host requires a value"; exit 2; }
            HOST="$2"; shift 2 ;;
        --log)
            [[ $# -ge 2 ]] || { error "--log requires a value"; exit 2; }
            LOG_FILE="$2"; shift 2 ;;
        -h|--help)
            usage; exit 0 ;;
        -*)
            error "unknown option: $1"
            exit 2 ;;
        *)
            if [[ -z "${POSITIONAL_0:-}" ]]; then
                POSITIONAL_0="$1"
            elif [[ -z "${POSITIONAL_1:-}" ]]; then
                POSITIONAL_1="$1"
            else
                error "unexpected argument: $1"; exit 2
            fi
            shift ;;
    esac
done

[[ -n "${POSITIONAL_0:-}" ]] && LOG_DIR="$POSITIONAL_0"
[[ -n "${POSITIONAL_1:-}" ]] && START_PORT="$POSITIONAL_1"

if ! [[ "$START_PORT" =~ ^[0-9]+$ ]] || [[ "$START_PORT" -lt 1 || "$START_PORT" -gt 65535 ]]; then
    error "invalid port: $START_PORT"
    exit 2
fi
if ! command -v tensorboard >/dev/null 2>&1; then
    error "tensorboard not found. Install it with: pip install tensorboard"
    exit 1
fi
if [[ ! -d "$LOG_DIR" ]]; then
    mkdir -p "$LOG_DIR" || { error "cannot create log directory: $LOG_DIR"; exit 1; }
else
    if [[ -z "$(find "$LOG_DIR" -maxdepth 2 -type f 2>/dev/null | head -n 1)" ]]; then
        echo "Warning: no files found under $LOG_DIR; TensorBoard will start but may show no runs." >&2
    fi
fi

port_in_use() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        [[ -n "$(ss -Hltn "sport = :$port" 2>/dev/null)" ]]
    elif command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$port" -sTCP:LISTEN -t >/dev/null 2>&1
    else
        if python3 -c 'import socket,sys; s=socket.socket(); s.bind(("127.0.0.1", int(sys.argv[1]))); s.close()' "$port" >/dev/null 2>&1; then
            return 1
        fi
        return 0
    fi
}

PORT="$START_PORT"
ATTEMPTS=0
while port_in_use "$PORT"; do
    PORT=$((PORT + 1))
    ATTEMPTS=$((ATTEMPTS + 1))
    if [[ "$ATTEMPTS" -ge 100 || "$PORT" -gt 65535 ]]; then
        error "could not find a free port starting from $START_PORT"
        exit 1
    fi
done

[[ -z "$LOG_FILE" ]] && LOG_FILE="${TMPDIR:-/tmp}/gpu-ops-tensorboard-${PORT}.log"

nohup tensorboard --logdir "$LOG_DIR" --port "$PORT" --host "$HOST" > "$LOG_FILE" 2>&1 &
TB_PID=$!
sleep 1

if ! kill -0 "$TB_PID" 2>/dev/null; then
    error "TensorBoard exited immediately. Last log lines:"
    tail -n 20 "$LOG_FILE" >&2 2>/dev/null || true
    exit 1
fi

DISPLAY_HOST="$HOST"
[[ "$HOST" == "0.0.0.0" ]] && DISPLAY_HOST="127.0.0.1"
[[ "$HOST" == "::" ]] && DISPLAY_HOST="[::1]"

echo "TensorBoard started (PID $TB_PID)"
echo "URL: http://${DISPLAY_HOST}:${PORT}/"
echo "Log directory: $LOG_DIR"
echo "Log file: $LOG_FILE"
