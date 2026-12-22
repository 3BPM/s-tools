#!/usr/bin/env bash
# Create a local SSH port-forward to a remote service and find a free local port.
#
# Example:
#   forward_port.sh -r 6006 -b 127.0.0.1 -l 16006 --batch user@gpu-host
#
# This starts `ssh -f -N -L ...` in the background. Stop it with:
#   pkill -f 'ssh .*-L 16006:127.0.0.1:6006 .*gpu-host'
set -uo pipefail

REMOTE_PORT=80
LOCAL_START=""
BIND_ADDR="127.0.0.1"
IDENTITY=""
SSH_PORT=""
BATCH=0
DRY_RUN=0

usage() {
    cat <<'EOF'
Usage: forward_port.sh [OPTIONS] user@host

Forward remote 127.0.0.1:REMOTE_PORT to a free local port via SSH.

Options:
  -r, --remote-port PORT   Remote port to reach (default: 80)
  -l, --local-port PORT    First local port to try (default: same as remote port)
  -b, --bind ADDR          Local bind address (default: 127.0.0.1)
  -i, --identity FILE      SSH private key file
  -p, --ssh-port PORT      SSH server port
      --batch              Add -o BatchMode=yes (never prompt for passwords)
      --dry-run            Print the ssh command without running it
  -h, --help               Show this help

The script picks the first free local port at or above the requested port.
EOF
}

error() {
    echo "Error: $*" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -r|--remote-port)
            [[ $# -ge 2 ]] || { error "$1 requires a value"; exit 2; }
            REMOTE_PORT="$2"; shift 2 ;;
        -l|--local-port)
            [[ $# -ge 2 ]] || { error "$1 requires a value"; exit 2; }
            LOCAL_START="$2"; shift 2 ;;
        -b|--bind)
            [[ $# -ge 2 ]] || { error "$1 requires a value"; exit 2; }
            BIND_ADDR="$2"; shift 2 ;;
        -i|--identity)
            [[ $# -ge 2 ]] || { error "$1 requires a value"; exit 2; }
            IDENTITY="$2"; shift 2 ;;
        -p|--ssh-port)
            [[ $# -ge 2 ]] || { error "$1 requires a value"; exit 2; }
            SSH_PORT="$2"; shift 2 ;;
        --batch)
            BATCH=1; shift ;;
        --dry-run)
            DRY_RUN=1; shift ;;
        -h|--help)
            usage; exit 0 ;;
        -*)
            error "unknown option: $1"; exit 2 ;;
        *)
            if [[ -z "${REMOTE_HOST:-}" ]]; then
                REMOTE_HOST="$1"; shift
            else
                error "unexpected argument: $1"; exit 2
            fi ;;
    esac
done

if [[ -z "${REMOTE_HOST:-}" ]]; then
    error "remote host is required (for example: user@gpu-host)"
    usage >&2
    exit 2
fi
if ! [[ "$REMOTE_PORT" =~ ^[0-9]+$ ]] || [[ "$REMOTE_PORT" -lt 1 || "$REMOTE_PORT" -gt 65535 ]]; then
    error "invalid remote port: $REMOTE_PORT"
    exit 2
fi
[[ -z "$LOCAL_START" ]] && LOCAL_START="$REMOTE_PORT"
if ! [[ "$LOCAL_START" =~ ^[0-9]+$ ]] || [[ "$LOCAL_START" -lt 1 || "$LOCAL_START" -gt 65535 ]]; then
    error "invalid local port: $LOCAL_START"
    exit 2
fi
if [[ -n "$SSH_PORT" ]] && { ! [[ "$SSH_PORT" =~ ^[0-9]+$ ]] || [[ "$SSH_PORT" -lt 1 || "$SSH_PORT" -gt 65535 ]]; }; then
    error "invalid SSH port: $SSH_PORT"
    exit 2
fi
if ! command -v ssh >/dev/null 2>&1; then
    error "ssh command not found"
    exit 1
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

LOCAL_PORT="$LOCAL_START"
ATTEMPTS=0
while port_in_use "$LOCAL_PORT"; do
    LOCAL_PORT=$((LOCAL_PORT + 1))
    ATTEMPTS=$((ATTEMPTS + 1))
    if [[ "$ATTEMPTS" -ge 100 || "$LOCAL_PORT" -gt 65535 ]]; then
        error "could not find a free local port starting from $LOCAL_START"
        exit 1
    fi
done

SSH_CMD=(ssh -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3)
[[ "$BATCH" -eq 1 ]] && SSH_CMD+=(-o BatchMode=yes)
[[ -n "$IDENTITY" ]] && SSH_CMD+=(-i "$IDENTITY")
[[ -n "$SSH_PORT" ]] && SSH_CMD+=(-p "$SSH_PORT")
SSH_CMD+=(-L "${BIND_ADDR}:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}" "$REMOTE_HOST")

if [[ "$DRY_RUN" -eq 1 ]]; then
    printf 'Dry run, would execute:\n  '
    printf '%q ' "${SSH_CMD[@]}"
    printf '\n'
    echo "Local URL: http://${BIND_ADDR}:${LOCAL_PORT}/"
    exit 0
fi

echo "Forwarding ${REMOTE_HOST}:${REMOTE_PORT} to ${BIND_ADDR}:${LOCAL_PORT} ..."
if ! "${SSH_CMD[@]}"; then
    error "failed to establish the SSH tunnel"
    exit 1
fi

echo "Tunnel established in the background: ${REMOTE_HOST}:${REMOTE_PORT} -> ${BIND_ADDR}:${LOCAL_PORT}"
echo "Open: http://${BIND_ADDR}:${LOCAL_PORT}/"
echo "Stop it with: pkill -f 'ssh .*-L ${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}'"
