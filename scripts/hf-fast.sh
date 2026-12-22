#!/usr/bin/env bash
# Parallel Hugging Face model/dataset downloader.
#
# Uses aria2c when available, otherwise falls back to wget. Dependencies:
# curl, jq and one of aria2c/wget. No packages are installed automatically.
set -uo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

DEBUG=0
REPO_ID=""
INCLUDE_PATTERNS=()
EXCLUDE_PATTERNS=()
HF_TOKEN="${HF_TOKEN:-}"
REVISION="main"
IS_DATASET=0
JOBS=4
OUTPUT_DIR="."
ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
DRY_RUN=0

usage() {
    cat <<'EOF'
Usage: hf-fast.sh [OPTIONS] REPO_ID

Download a Hugging Face model or dataset through a Hugging Face compatible endpoint.

Options:
  -i, --include PATTERN   Include only files matching this shell glob (repeatable)
  -e, --exclude PATTERN   Exclude files matching this shell glob (repeatable)
  -t, --token TOKEN       Access token for private/gated repos (default: $HF_TOKEN)
  -r, --revision REV      Branch, tag or commit (default: main)
  -d, --dataset           Download a dataset instead of a model
  -j, --jobs N            Concurrent files (default: 4)
  -o, --output DIR        Output directory (default: REPO_ID name in current dir)
      --endpoint URL      Hub endpoint (default: $HF_ENDPOINT or https://hf-mirror.com)
      --dry-run           List matching files and sizes without downloading
      --debug             Print debugging information (token is redacted)
  -h, --help              Show this help

Examples:
  ./hf-fast.sh gpt2
  ./hf-fast.sh -d squad
  ./hf-fast.sh -i "*.safetensors" -e "*.md" -o models/my-model gpt2
  ./hf-fast.sh -j 8 --revision main hf-internal-testing/tiny-random-gpt2
EOF
}

error() {
    printf '%bError: %s%b\n' "$RED" "$*" "$NC" >&2
}

debug_log() {
    [[ "$DEBUG" -eq 1 ]] && printf '%b[debug] %s%b\n' "$YELLOW" "$*" "$NC"
}

need_value() {
    if [[ $# -lt 2 ]]; then
        error "option $1 requires a value"
        exit 2
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -i|--include)
            need_value "$@"; INCLUDE_PATTERNS+=("$2"); shift 2 ;;
        -e|--exclude)
            need_value "$@"; EXCLUDE_PATTERNS+=("$2"); shift 2 ;;
        -t|--token)
            need_value "$@"; HF_TOKEN="$2"; shift 2 ;;
        -r|--revision)
            need_value "$@"; REVISION="$2"; shift 2 ;;
        -d|--dataset)
            IS_DATASET=1; shift ;;
        -j|--jobs)
            need_value "$@"; JOBS="$2"; shift 2 ;;
        -o|--output)
            need_value "$@"; OUTPUT_DIR="$2"; shift 2 ;;
        --endpoint)
            need_value "$@"; ENDPOINT="$2"; shift 2 ;;
        --dry-run)
            DRY_RUN=1; shift ;;
        --debug)
            DEBUG=1; shift ;;
        -h|--help)
            usage; exit 0 ;;
        -*)
            error "unknown option: $1"
            usage >&2
            exit 2 ;;
        *)
            if [[ -z "$REPO_ID" ]]; then
                REPO_ID="$1"; shift
            else
                error "unexpected argument: $1"
                exit 2
            fi ;;
    esac
done

if [[ -z "$REPO_ID" ]]; then
    error "REPO_ID is required"
    usage >&2
    exit 2
fi
if [[ ! "$JOBS" =~ ^[1-9][0-9]*$ ]]; then
    error "--jobs must be a positive integer, got: $JOBS"
    exit 2
fi

ENDPOINT="${ENDPOINT%/}"

for cmd in curl jq; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        error "required command not found: $cmd"
        printf 'Install it first, for example: sudo apt-get install -y curl jq aria2\n' >&2
        exit 1
    fi
done

human_size() {
    local bytes="$1"
    if command -v numfmt >/dev/null 2>&1; then
        numfmt --to=iec-i --suffix=B "$bytes" 2>/dev/null || printf '%sB' "$bytes"
    else
        awk -v n="$bytes" 'BEGIN {
            split("B KB MB GB TB PB", units, " ");
            i = 1;
            while (n >= 1024 && i < 6) { n /= 1024; i++ }
            printf "%.1f%s", n, units[i]
        }'
    fi
}

if [[ "$OUTPUT_DIR" == "." ]]; then
    OUTPUT_DIR="${REPO_ID##*/}"
fi

if [[ "$IS_DATASET" -eq 1 ]]; then
    API_PATH="datasets/$REPO_ID"
    WEB_PATH="datasets/$REPO_ID"
else
    API_PATH="models/$REPO_ID"
    WEB_PATH="$REPO_ID"
fi
if [[ "$REVISION" != "main" ]]; then
    API_PATH="$API_PATH/revision/$REVISION"
fi
API_URL="${ENDPOINT}/api/${API_PATH}?blobs=true"

CURL_ARGS=(-fsSL --retry 3 --connect-timeout 20)
if [[ -n "$HF_TOKEN" ]]; then
    CURL_ARGS+=(-H "Authorization: Bearer ${HF_TOKEN}")
fi

debug_log "Fetching metadata: ${API_URL}"
if ! METADATA="$(curl "${CURL_ARGS[@]}" "$API_URL")"; then
    error "failed to fetch repository metadata (check REPO_ID, revision and network)"
    exit 1
fi
if ! jq -e 'type == "object"' >/dev/null 2>&1 <<< "$METADATA"; then
    error "endpoint returned an unexpected response"
    printf '%s\n' "${METADATA:0:400}" >&2
    exit 1
fi
if [[ "$(jq -r '.gated // false' <<< "$METADATA")" != "false" && -z "$HF_TOKEN" ]]; then
    error "this repository is gated; provide a token with --token or HF_TOKEN"
    exit 1
fi

TEMP_DIR="$(mktemp -d)"
chmod 700 "$TEMP_DIR"
cleanup() {
    [[ -n "${TEMP_DIR:-}" && -d "$TEMP_DIR" ]] && rm -rf -- "$TEMP_DIR"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

ALL_FILES="$TEMP_DIR/all_files.txt"
FILES_FILE="$TEMP_DIR/files.txt"
SIZES_FILE="$TEMP_DIR/sizes.tsv"

jq -r '.siblings[]? | select(.rfilename != null) | .rfilename' <<< "$METADATA" > "$ALL_FILES"
jq -r '.siblings[]? | select(.rfilename != null) | [.rfilename, (.size // 0)] | @tsv' <<< "$METADATA" > "$SIZES_FILE"

filter_files() {
    local mode="$1" input="$2" output="$3"
    local file pattern keep
    : > "$output"
    while IFS= read -r file; do
        [[ -z "$file" ]] && continue
        if [[ "$mode" == "include" ]]; then
            keep=0
            for pattern in "${INCLUDE_PATTERNS[@]}"; do
                # shellcheck disable=SC2053
                if [[ "$file" == $pattern ]]; then keep=1; break; fi
            done
        else
            keep=1
            for pattern in "${EXCLUDE_PATTERNS[@]}"; do
                # shellcheck disable=SC2053
                if [[ "$file" == $pattern ]]; then keep=0; break; fi
            done
        fi
        [[ "$keep" -eq 1 ]] && printf '%s\n' "$file" >> "$output"
    done < "$input"
}

cp "$ALL_FILES" "$FILES_FILE"
if [[ ${#INCLUDE_PATTERNS[@]} -gt 0 ]]; then
    filter_files include "$FILES_FILE" "$TEMP_DIR/included.txt"
    mv "$TEMP_DIR/included.txt" "$FILES_FILE"
fi
if [[ ${#EXCLUDE_PATTERNS[@]} -gt 0 ]]; then
    filter_files exclude "$FILES_FILE" "$TEMP_DIR/excluded.txt"
    mv "$TEMP_DIR/excluded.txt" "$FILES_FILE"
fi

FILE_COUNT="$(wc -l < "$FILES_FILE" | tr -d ' ')"
if [[ "$FILE_COUNT" -eq 0 ]]; then
    printf '%bNo files matched the requested patterns.%b\n' "$YELLOW" "$NC"
    exit 0
fi

declare -A SIZE_BY_NAME=()
while IFS=$'\t' read -r name size; do
    [[ "$size" =~ ^[0-9]+$ ]] || size=0
    SIZE_BY_NAME["$name"]="$size"
done < "$SIZES_FILE"

TOTAL_SIZE=0
while IFS= read -r file; do
    TOTAL_SIZE=$((TOTAL_SIZE + ${SIZE_BY_NAME["$file"]:-0}))
done < "$FILES_FILE"

printf '%bFound %s file(s), total size: %s%b\n' "$GREEN" "$FILE_COUNT" "$(human_size "$TOTAL_SIZE")" "$NC"

if [[ "$DRY_RUN" -eq 1 ]]; then
    while IFS= read -r file; do
        printf '%10s  %s\n' "$(human_size "${SIZE_BY_NAME[$file]:-0}")" "$file"
    done < "$FILES_FILE"
    exit 0
fi

if command -v aria2c >/dev/null 2>&1; then
    DOWNLOADER="aria2c"
elif command -v wget >/dev/null 2>&1; then
    DOWNLOADER="wget"
else
    error "neither aria2c nor wget is available"
    printf 'Install one of them, for example: sudo apt-get install -y aria2\n' >&2
    exit 1
fi

mkdir -p "$OUTPUT_DIR" || { error "cannot create output directory: $OUTPUT_DIR"; exit 1; }

file_url() {
    printf '%s/%s/resolve/%s/%s' "$ENDPOINT" "$WEB_PATH" "$REVISION" "$1"
}

if [[ "$DOWNLOADER" == "aria2c" ]]; then
    DOWNLOAD_LIST="$TEMP_DIR/aria2_input.txt"
    : > "$DOWNLOAD_LIST"
    while IFS= read -r file; do
        file_url "$file" >> "$DOWNLOAD_LIST"
        printf '\n' >> "$DOWNLOAD_LIST"
        printf '  dir=%s\n' "$OUTPUT_DIR" >> "$DOWNLOAD_LIST"
        printf '  out=%s\n' "$file" >> "$DOWNLOAD_LIST"
        if [[ -n "$HF_TOKEN" ]]; then
            printf '  header=Authorization: Bearer %s\n' "$HF_TOKEN" >> "$DOWNLOAD_LIST"
        fi
        printf '  header=User-Agent: gpu-ops-toolkit/hf-fast\n\n' >> "$DOWNLOAD_LIST"
    done < "$FILES_FILE"

    if [[ "$DEBUG" -eq 1 ]]; then
        debug_log "aria2c input (token redacted):"
        sed -E 's/^( *header=Authorization: Bearer ).*/\1***/' "$DOWNLOAD_LIST" >&2
    fi

    LOG_LEVEL="warn"
    [[ "$DEBUG" -eq 1 ]] && LOG_LEVEL="info"
    printf '%bDownloading %s file(s) with aria2c (jobs=%s)...%b\n' "$GREEN" "$FILE_COUNT" "$JOBS" "$NC"
    aria2c --console-log-level="$LOG_LEVEL" \
        --file-allocation=none \
        -x 4 -s 4 -j "$JOBS" -k 1M -c \
        --auto-file-renaming=false \
        --allow-overwrite=true \
        --always-resume=true \
        --check-integrity=false \
        --summary-interval=0 \
        -i "$DOWNLOAD_LIST"
    DOWNLOAD_STATUS=$?
else
    printf '%bDownloading %s file(s) with wget (sequential)...%b\n' "$GREEN" "$FILE_COUNT" "$NC"
    DOWNLOAD_STATUS=0
    while IFS= read -r file; do
        url="$(file_url "$file")"
        mkdir -p "$OUTPUT_DIR/$(dirname "$file")"
        wget_args=(--no-verbose --continue --output-document="$OUTPUT_DIR/$file")
        if [[ -n "$HF_TOKEN" ]]; then
            wget_args+=(--header="Authorization: Bearer $HF_TOKEN")
        fi
        if ! wget "${wget_args[@]}" "$url"; then
            DOWNLOAD_STATUS=1
            break
        fi
    done < "$FILES_FILE"
fi

if [[ "$DOWNLOAD_STATUS" -eq 0 ]]; then
    printf '\n%bDownload completed: %s%b\n' "$GREEN" "$OUTPUT_DIR" "$NC"
    while IFS= read -r file; do
        [[ -f "$OUTPUT_DIR/$file" ]] && printf '  %s\n' "$OUTPUT_DIR/$file"
    done < "$FILES_FILE"
    exit 0
fi

printf '\n%bDownload failed (exit code %s).%b\n' "$RED" "$DOWNLOAD_STATUS" "$NC" >&2
exit 1
