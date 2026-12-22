#!/usr/bin/env bash
# Install gpu-ops-toolkit shell helpers into a bash rc file as one managed block.
# Re-running replaces the previous block; --uninstall removes it.
#
# Usage:
#   bash install.sh                      # install/update in ~/.bashrc
#   bash install.sh --uninstall          # remove the managed block
#   bash install.sh --rc /path/to/file   # use another rc file
set -euo pipefail

TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RC="${HOME}/.bashrc"
ACTION="install"

usage() {
    cat <<'EOF'
Usage: bash install.sh [OPTIONS]

Options:
  --rc PATH       Target shell rc file (default: ~/.bashrc)
  --uninstall     Remove the gpu-ops-toolkit managed block
  -h, --help      Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --rc)
            [[ $# -ge 2 ]] || { echo "Error: --rc needs a path" >&2; exit 1; }
            RC="$2"; shift 2 ;;
        --uninstall)
            ACTION="uninstall"; shift ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 1 ;;
    esac
done

START_MARK="# >>> gpu-ops-toolkit managed block >>>"
END_MARK="# <<< gpu-ops-toolkit managed block <<<"

if [[ "$ACTION" == "install" && ! -f "$TOOLKIT_DIR/shellrc.sh" ]]; then
    echo "Error: shellrc.sh not found in $TOOLKIT_DIR" >&2
    exit 1
fi

mkdir -p "$(dirname "$RC")"
touch "$RC"

BACKUP="${RC}.gpu-ops-toolkit.bak"
if [[ ! -e "$BACKUP" ]]; then
    cp "$RC" "$BACKUP"
fi

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

# Remove the old managed block (if any) so repeated installs are idempotent.
awk -v s="$START_MARK" -v e="$END_MARK" '
    $0 == s { skip = 1; next }
    $0 == e { skip = 0; next }
    !skip { print }
' "$RC" > "$TMP"

if [[ "$ACTION" == "install" ]]; then
    if [[ -s "$TMP" ]]; then
        printf '\n' >> "$TMP"
    fi
    ESCAPED_DIR="$(printf '%s' "$TOOLKIT_DIR" | sed -e 's/[\\&|]/\\&/g')"
    sed "s|@TOOLKIT_DIR@|${ESCAPED_DIR}|g" "$TOOLKIT_DIR/shellrc.sh" >> "$TMP"
    cat "$TMP" > "$RC"
    echo "Installed gpu-ops-toolkit commands into: $RC"
    echo "Toolkit directory: $TOOLKIT_DIR"
    echo "Backup of original rc file: $BACKUP"
    echo
    echo "Commands: lt3 td l d MV tb forwardport showdockers dr"
    echo "          start_dify update_dify down_dify dify_status"
    echo "          selectgpu rs gput lsgpu lsps envok hfdownload sweb"
    echo "          fn findinfiles cdp lsp rsync_pull pull"
    echo
    echo "Apply now with: source $RC"
else
    cat "$TMP" > "$RC"
    echo "Removed the gpu-ops-toolkit block from: $RC"
    echo "Backup of original rc file: $BACKUP"
    echo "Apply now with: source $RC"
fi
