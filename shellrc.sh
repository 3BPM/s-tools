# >>> gpu-ops-toolkit managed block >>>
# This block is written by gpu-ops-toolkit install.sh. Re-running install.sh
# replaces the whole block; remove it with `bash install.sh --uninstall`.

GPU_OPS_HOME="${GPU_OPS_HOME:-@TOOLKIT_DIR@}"

# 优先使用仓库内 .venv 的 Python（若存在），否则回退到系统 python3
if [ -x "${GPU_OPS_HOME}/.venv/bin/python" ]; then
    GPU_OPS_PYTHON="${GPU_OPS_PYTHON:-${GPU_OPS_HOME}/.venv/bin/python}"
else
    GPU_OPS_PYTHON="${GPU_OPS_PYTHON:-python3}"
fi

# lt3: list the most recently modified item inside each subdirectory (depth 3)
lt3() {
    local item latest_info timestamp humantime
    echo "Scanning subdirectories (depth: 3)..."
    for item in *; do
        [ -e "$item" ] || continue
        latest_info=$(find "$item" -maxdepth 3 -printf "%T@ %TY-%Tm-%Td_%TH:%TM:%S\n" 2>/dev/null | sort -rn | head -n 1)
        if [ -n "$latest_info" ]; then
            timestamp=${latest_info%% *}
            humantime=${latest_info#* }
            printf '%s %s %s\n' "$timestamp" "$humantime" "$item"
        fi
    done | sort -rn | awk '{printf "\033[32m%s\033[0m  \033[1m%s\033[0m\n", $2, $3}'
}

# td: tree view with file and directory counts
td() {
    local path="${1:-.}"
    local indent="${2:-0}"
    local prefix="${3:-}"
    [[ -d "$path" ]] || return 0

    local file_count dir_count indent_str item
    file_count=$(find "$path" -maxdepth 1 -type f ! -name ".*" 2>/dev/null | wc -l)
    dir_count=$(find "$path" -maxdepth 1 -type d ! -path "$path" 2>/dev/null | wc -l)
    indent_str=""
    for ((i = 0; i < indent; i++)); do indent_str+="    "; done
    printf '%s%s%s/ [files: %s, dirs: %s]\n' "$indent_str" "$prefix" "$(basename "$path")" "$file_count" "$dir_count"

    local items=()
    while IFS= read -r -d '' item; do items+=("$item"); done \
        < <(find "$path" -maxdepth 1 -type d ! -path "$path" -print0 2>/dev/null | sort -z)
    local count=0 total=${#items[@]} new_prefix
    for item in "${items[@]}"; do
        count=$((count + 1))
        new_prefix="├── "
        [[ "$count" -eq "$total" ]] && new_prefix="└── "
        td "$item" $((indent + 1)) "$new_prefix"
    done
}

# l: detailed listing plus entry counts
# Ubuntu 默认 alias l= ls -CF 会在解析函数定义时报语法错误，这里先取消该 alias
unalias l 2>/dev/null || true
l() {
    ls -lta | tail -n +2
    local entries dirs
    entries=$(ls -A | wc -l | tr -d ' ')
    dirs=$(find . -maxdepth 1 -type d ! -name "." | wc -l | tr -d ' ')
    echo "=== summary ==="
    echo "entries: $entries | dirs: $dirs | files: $((entries - dirs))"
}

# d: show current directory entries sorted by disk usage
d() {
    local item
    for item in *; do
        [ -e "$item" ] || continue
        printf '%s\t%s\n' "$(du -sh -- "$item" 2>/dev/null | awk '{print $1}')" "$item"
    done | sort -k1,1hr
}

# MV: move-and-merge (like Windows Explorer), preserving destination-only files
MV() {
    local src="" dest="" dry_run=false
    while [[ $# -gt 0 ]]; do
        case "$1" in
            -h|--help)
                cat <<'EOF'
Usage: MV [OPTIONS] <source> <destination>

Moves files from source into destination. Files with the same name are
overwritten; files that exist only in destination are kept. Empty source
directories are removed afterwards.

Options:
  -n, --dry-run   Show what would happen without changing anything
  -h, --help      Show this help
EOF
                return 0 ;;
            -n|--dry-run) dry_run=true; shift ;;
            -*)
                echo "Unknown option: $1" >&2; return 1 ;;
            *)
                if [[ -z "$src" ]]; then src="$1"
                elif [[ -z "$dest" ]]; then dest="$1"
                else echo "Error: too many arguments" >&2; return 1
                fi
                shift ;;
        esac
    done
    if [[ -z "$src" || -z "$dest" ]]; then
        echo "Error: both source and destination are required" >&2
        return 1
    fi
    if [[ ! -d "$src" ]]; then
        echo "Error: source directory does not exist: $src" >&2
        return 1
    fi
    if ! command -v rsync >/dev/null 2>&1; then
        echo "Error: rsync is required" >&2
        return 1
    fi
    src="${src%/}/"
    dest="${dest%/}/"
    local cmd=(rsync -avh --partial --info=progress2 --remove-source-files
        --exclude='*.tmp' --exclude='__pycache__' --exclude='*.log' --exclude='*.backup')
    [[ "$dry_run" == true ]] && cmd+=(--dry-run)
    if [[ ! -d "$dest" ]]; then
        if [[ "$dry_run" == true ]]; then
            echo "(dry-run) would create destination: $dest"
            cmd+=("$src" "$dest")
            "${cmd[@]}"
            return $?
        fi
        mkdir -p "$dest" || return 1
    fi
    cmd+=("$src" "$dest")
    echo "Move and merge: $src -> $dest"
    [[ "$dry_run" == true ]] && echo "(dry-run) no files will be moved"
    "${cmd[@]}" || return $?
    if [[ "$dry_run" == false ]]; then
        find "$src" -depth -type d -empty -delete 2>/dev/null
    fi
}

# tb: start TensorBoard in the background on a free port
tb() {
    bash "${GPU_OPS_HOME}/scripts/tensorboard.sh" "$@"
}

# forwardport: create a background SSH tunnel to a remote port
forwardport() {
    bash "${GPU_OPS_HOME}/scripts/forward_port.sh" "$@"
}

# showdockers: list containers with configured user and status
showdockers() {
    bash "${GPU_OPS_HOME}/scripts/showdockers.sh" "$@"
}

# Docker shortcuts
dr() {
    if [[ $# -lt 1 ]]; then
        echo "Usage: dr <container> [command...]" >&2
        return 1
    fi
    local container="$1"
    shift
    if [[ $# -eq 0 ]]; then
        docker exec -it "$container" bash
    else
        docker exec -it "$container" "$@"
    fi
}

_dify_compose() {
    local action="$1"
    local dir="${DIFY_DIR:-$HOME/dify/docker}"
    if [[ ! -d "$dir" ]]; then
        echo "Error: Dify docker directory not found: $dir (set DIFY_DIR)" >&2
        return 1
    fi
    if [[ ! -f "$dir/docker-compose.yaml" && ! -f "$dir/docker-compose.yml" && ! -f "$dir/compose.yaml" && ! -f "$dir/compose.yml" ]]; then
        echo "Error: no docker compose file found in $dir" >&2
        return 1
    fi
    (
        cd "$dir" || exit 1
        case "$action" in
            up) docker compose up -d ;;
            down) docker compose down ;;
            update)
                docker compose down &&
                    git pull &&
                    docker compose pull &&
                    docker compose up -d ;;
            status) docker compose ps ;;
        esac
    )
}

start_dify() { _dify_compose up; }
update_dify() { _dify_compose update; }
down_dify() { _dify_compose down; }
dify_status() { _dify_compose status; }

# Script shortcuts (alternative to calling "$GPU_OPS_HOME/scripts/<name>" directly)
alias selectgpu='source "${GPU_OPS_HOME}/scripts/select_best_gpu.sh"'
alias rs='"${GPU_OPS_PYTHON}" "${GPU_OPS_HOME}/scripts/runscript.py"'
alias gput='"${GPU_OPS_PYTHON}" "${GPU_OPS_HOME}/scripts/torchgputest.py"'
alias lsgpu='"${GPU_OPS_PYTHON}" "${GPU_OPS_HOME}/scripts/lswhousegpu.py"'
alias lsps='"${GPU_OPS_PYTHON}" "${GPU_OPS_HOME}/scripts/lsps.py"'
alias envok='"${GPU_OPS_PYTHON}" "${GPU_OPS_HOME}/scripts/envok.py"'
alias hfdownload='bash "${GPU_OPS_HOME}/scripts/hf-fast.sh"'
alias sweb='PYTHON_BIN="${GPU_OPS_PYTHON}" bash "${GPU_OPS_HOME}/start-sweb.sh"'

# Small file/navigation aliases
alias fn='find . -name'
alias findinfiles='ack -l'
alias cdp='cd -P .'
alias lsp='pwd -P'
alias rsync_pull='rsync -avz --progress -e ssh'
alias pull='rsync -az --info=progress2 --no-inc-recursive -e ssh'
# <<< gpu-ops-toolkit managed block <<<
