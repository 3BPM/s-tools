#!/usr/bin/env bash
# Start the bundled SWeb dashboard in the background (default: 127.0.0.1:5000).
#
# Usage:
#   bash start-sweb.sh              # default port 5000
#   bash start-sweb.sh 5055         # custom port
#
# Logs are written to sweb/sweb.log.
set -euo pipefail
TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${1:-${PORT:-${AGENT_PORT:-5000}}}"
exec env PORT="${PORT}" bash "${TOOLKIT_DIR}/sweb/start.sh"
