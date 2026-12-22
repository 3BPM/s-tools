#!/usr/bin/env bash
# Pick the least-used GPU and set CUDA_VISIBLE_DEVICES.
#
# Usage:
#   source scripts/select_best_gpu.sh            # auto-select the GPU with most free memory
#   source scripts/select_best_gpu.sh 0,1        # use an explicit GPU list
#
# This script must be sourced so that CUDA_VISIBLE_DEVICES is exported into the
# current shell. Executing it only affects a subshell.

_gpu_select_main() {
    local manual_ids=""
    local gpu_info=""
    local selected=""

    if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
        cat <<'EOF'
Usage: source scripts/select_best_gpu.sh [GPU_IDS]

  (no arguments)  Select the GPU with the largest free memory. Ties are broken
                  by lower utilization, then by lower GPU index.
  GPU_IDS         Comma-separated GPU indices, for example: 0 or 0,1

The selected value is exported as CUDA_VISIBLE_DEVICES in the current shell.
EOF
        return 0
    fi

    if ! command -v nvidia-smi >/dev/null 2>&1; then
        echo "Error: nvidia-smi not found. Is the NVIDIA driver installed?" >&2
        return 1
    fi

    if [[ $# -ge 1 ]]; then
        manual_ids="$1"
        if [[ ! "$manual_ids" =~ ^[0-9]+(,[0-9]+)*$ ]]; then
            echo "Error: GPU_IDS must look like '0' or '0,1', got: $manual_ids" >&2
            return 1
        fi
        if ! nvidia-smi --query-gpu=index --format=csv,noheader,nounits >/dev/null 2>&1; then
            echo "Error: failed to query GPUs with nvidia-smi." >&2
            return 1
        fi
        export CUDA_VISIBLE_DEVICES="$manual_ids"
        echo "Using manually selected GPU(s): $manual_ids"
        return 0
    fi

    gpu_info="$(nvidia-smi --query-gpu=index,memory.free,memory.total,utilization.gpu \
        --format=csv,noheader,nounits 2>/dev/null)" || {
        echo "Error: failed to query GPUs with nvidia-smi." >&2
        return 1
    }

    if [[ -z "$gpu_info" ]]; then
        echo "Error: nvidia-smi returned no GPUs." >&2
        return 1
    fi

    # Format: index, free_mb, total_mb, util_percent
    selected="$(printf '%s\n' "$gpu_info" | awk -F',' '
        {
            gsub(/[[:space:]]/, "", $1)
            gsub(/[[:space:]]/, "", $2)
            gsub(/[[:space:]]/, "", $3)
            gsub(/[[:space:]]/, "", $4)
            if ($2 == "" || $4 == "") next
            if (!found || $2 > best_free || ($2 == best_free && $4 < best_util) ||
                ($2 == best_free && $4 == best_util && $1 + 0 < best_index + 0)) {
                found = 1
                best_index = $1
                best_free = $2
                best_total = $3
                best_util = $4
            }
        }
        END {
            if (found) {
                printf "%s %s %s %s\n", best_index, best_free, best_total, best_util
            }
        }
    ')"

    if [[ -z "$selected" ]]; then
        echo "Error: could not parse nvidia-smi output." >&2
        return 1
    fi

    local selected_index selected_free selected_total selected_util
    read -r selected_index selected_free selected_total selected_util <<< "$selected"

    export CUDA_VISIBLE_DEVICES="$selected_index"
    echo "Selected GPU $selected_index (free ${selected_free}MB / ${selected_total}MB, util ${selected_util}%)"
    echo "CUDA_VISIBLE_DEVICES=$CUDA_VISIBLE_DEVICES"
    return 0
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    _gpu_select_main "$@"
    _gpu_select_rc=$?
    if [[ $_gpu_select_rc -eq 0 ]]; then
        echo "Note: executed as a script, so CUDA_VISIBLE_DEVICES only applies to this subshell." >&2
        echo "      Run 'source scripts/select_best_gpu.sh' to configure the current shell." >&2
    fi
    exit "$_gpu_select_rc"
else
    _gpu_select_main "$@"
fi
