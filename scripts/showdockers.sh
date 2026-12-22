#!/usr/bin/env bash
# List all Docker containers with ID, name, configured user and status.
# Uses sudo -n automatically when the current user cannot access the daemon.
set -uo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    cat <<'EOF'
Usage: showdockers.sh

Lists all Docker containers with container ID, name, configured user and status.
Accesses the Docker daemon directly if permitted, otherwise tries `sudo -n docker`.
EOF
    exit 0
fi

if command -v docker >/dev/null 2>&1 && docker ps -a >/dev/null 2>&1; then
    DOCKER=(docker)
elif command -v docker >/dev/null 2>&1 && sudo -n docker ps -a >/dev/null 2>&1; then
    DOCKER=(sudo -n docker)
else
    echo "Error: cannot access the Docker daemon (permission denied or Docker not running)." >&2
    echo "Try running with a user in the docker group or with sudo." >&2
    exit 1
fi

printf '%-14s %-24s %-16s %s\n' "CONTAINER ID" "NAME" "USER" "STATUS"
printf '%-14s %-24s %-16s %s\n' "--------------" "------------------------" "----------------" "----------------------"

"${DOCKER[@]}" ps -a --format '{{.ID}}|{{.Names}}|{{.Status}}' | while IFS='|' read -r cid name status; do
    [[ -z "$cid" ]] && continue
    user="$("${DOCKER[@]}" inspect -f '{{.Config.User}}' "$cid" 2>/dev/null || true)"
    [[ -z "$user" ]] && user="(default/root)"
    printf '%-14s %-24s %-16s %s\n' "$cid" "$name" "$user" "$status"
done
