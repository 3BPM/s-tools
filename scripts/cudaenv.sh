#!/usr/bin/env bash
# Configure CUDA_HOME, PATH and LD_LIBRARY_PATH for a CUDA installation.
#
# Usage:
#   source scripts/cudaenv.sh                  # use $CUDA_HOME or /usr/local/cuda
#   source scripts/cudaenv.sh /usr/local/cuda-12.4
#
# Source this file to affect the current shell; executing it only affects a
# short-lived subshell.

_cudaenv_main() {
    local requested="${1:-${CUDA_HOME:-/usr/local/cuda}}"

    if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
        cat <<'EOF'
Usage: source scripts/cudaenv.sh [CUDA_HOME]

Sets CUDA_HOME, prepends $CUDA_HOME/bin to PATH and $CUDA_HOME/lib64 to
LD_LIBRARY_PATH, then prints the nvcc version if available.
EOF
        return 0
    fi

    if [[ ! -d "$requested" ]]; then
        echo "Error: CUDA directory not found: $requested" >&2
        return 1
    fi

    export CUDA_HOME="$requested"
    case ":${PATH:-}:" in
        *":${CUDA_HOME}/bin:"*) ;;
        *) export PATH="${CUDA_HOME}/bin:${PATH:-}" ;;
    esac
    case ":${LD_LIBRARY_PATH:-}:" in
        *":${CUDA_HOME}/lib64:"*) ;;
        *) export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}" ;;
    esac

    echo "CUDA_HOME=$CUDA_HOME"
    if command -v nvcc >/dev/null 2>&1; then
        nvcc --version | grep -E 'release|Cuda compilation tools' || nvcc --version
    else
        echo "Warning: nvcc not found under $CUDA_HOME/bin" >&2
    fi
    return 0
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    _cudaenv_main "$@"
    _cudaenv_rc=$?
    if [[ $_cudaenv_rc -eq 0 ]]; then
        echo "Note: executed as a script, so the environment only applies to this subshell." >&2
        echo "      Run 'source scripts/cudaenv.sh <path>' to configure the current shell." >&2
    fi
    exit "$_cudaenv_rc"
else
    _cudaenv_main "$@"
fi
