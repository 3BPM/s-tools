#!/usr/bin/env bash
# Print CPU limits visible to this process: nproc, ulimit, limits.conf and
# cgroup CPU quota (cgroup v1 and v2).

echo "=== CPU limits ==="
echo "1. Available logical CPUs (nproc): $(nproc 2>/dev/null || echo unknown)"
echo "2. Max user processes (ulimit -u): $(ulimit -u 2>/dev/null || echo unlimited)"

echo "3. /etc/security/limits.conf entries mentioning cpu or nproc:"
if [[ -r /etc/security/limits.conf ]]; then
    grep -E '(^|[[:space:]])(cpu|nproc)([[:space:]]|$)' /etc/security/limits.conf || echo "   none"
else
    echo "   not readable"
fi

echo "4. cgroup CPU quota:"
CPU_MAX_FILE=""
CGROUP_REL="$(awk -F: '$1 == "0" { print $3; exit }' /proc/self/cgroup 2>/dev/null || true)"
CGROUP_DIR="${CGROUP_REL%/}"
while [[ -n "$CGROUP_DIR" ]]; do
    CANDIDATE="/sys/fs/cgroup${CGROUP_DIR}/cpu.max"
    if [[ -r "$CANDIDATE" ]]; then
        CPU_MAX_FILE="$CANDIDATE"
        break
    fi
    [[ "$CGROUP_DIR" == "/" ]] && break
    CGROUP_DIR="$(dirname "$CGROUP_DIR")"
done
if [[ -z "$CPU_MAX_FILE" && -r /sys/fs/cgroup/cpu.max ]]; then
    CPU_MAX_FILE="/sys/fs/cgroup/cpu.max"
fi

if [[ -n "$CPU_MAX_FILE" ]]; then
    # cgroup v2: "<quota|max> <period>"
    read -r quota period < "$CPU_MAX_FILE"
    if [[ "$quota" == "max" ]]; then
        echo "   cgroup v2 ($CPU_MAX_FILE): no quota"
    else
        echo "   cgroup v2 ($CPU_MAX_FILE): quota=${quota}us period=${period}us"
        echo "   CPU quota: $(awk -v q="$quota" -v p="$period" 'BEGIN { printf "%.2f", q / p }') cores"
    fi
elif [[ -r /sys/fs/cgroup/cpu/cpu.cfs_quota_us ]]; then
    quota=$(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us)
    period=$(cat /sys/fs/cgroup/cpu/cpu.cfs_period_us)
    echo "   cgroup v1: cpu.cfs_quota_us=${quota} cpu.cfs_period_us=${period}"
    if [[ "$quota" != "-1" ]]; then
        echo "   CPU quota: $(awk -v q="$quota" -v p="$period" 'BEGIN { printf "%.2f", q / p }') cores"
    else
        echo "   no CPU quota"
    fi
else
    echo "   cgroup CPU controller not found or not readable"
fi

if [[ -r /sys/fs/cgroup/cpuset.cpus.effective ]]; then
    echo "5. cpuset.cpus.effective: $(cat /sys/fs/cgroup/cpuset.cpus.effective)"
fi
