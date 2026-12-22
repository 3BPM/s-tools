#!/usr/bin/env bash
# Start SWeb in the background (default: 127.0.0.1:5000).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-${AGENT_PORT:-5000}}"
HOST="${AGENT_HOST:-127.0.0.1}"
LOG="${SCRIPT_DIR}/sweb.log"
CALLER_PWD="${AGENT_WORKDIR:-$(pwd)}"

if command -v lsof >/dev/null 2>&1 && lsof -Pi ":${PORT}" -sTCP:LISTEN -t >/dev/null 2>&1; then
    echo "Port ${PORT} is already in use. SWeb may already be running (PID: $(lsof -Pi ":${PORT}" -sTCP:LISTEN -t | tr '\n' ' '))."
    exit 0
fi

cd "${SCRIPT_DIR}"
if [[ -z "${PYTHON_BIN:-}" && -x "${SCRIPT_DIR}/../.venv/bin/python" ]]; then
    PYTHON_BIN="${SCRIPT_DIR}/../.venv/bin/python"
fi
PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    PYTHON_BIN=python
fi

if ! "${PYTHON_BIN}" -c 'import flask, psutil' >/dev/null 2>&1; then
    echo "Error: SWeb requires Flask and psutil."
    echo "Install them with: ${PYTHON_BIN} -m pip install -r ${SCRIPT_DIR}/requirements.txt"
    exit 1
fi

AGENT_WORKDIR="${CALLER_PWD}" AGENT_HOST="${HOST}" AGENT_PORT="${PORT}" nohup "${PYTHON_BIN}" "${SCRIPT_DIR}/app.py" >>"${LOG}" 2>&1 &
PID=$!
sleep 1

if ! kill -0 "${PID}" 2>/dev/null; then
    echo "Error: SWeb exited immediately. Last log lines:"
    tail -n 20 "${LOG}" || true
    exit 1
fi

echo "SWeb started, PID=${PID}, log: ${LOG}"
echo "Open: http://127.0.0.1:${PORT}/"
if [[ "${HOST}" != "127.0.0.1" && "${HOST}" != "localhost" ]]; then
    echo "Warning: listening on ${HOST} without authentication. Do not expose this port publicly."
fi
