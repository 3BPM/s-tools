#!/usr/bin/env python3
"""Show which processes are using each GPU, with owner, cwd and command line.

Requires: pip install nvitop psutil
"""

import sys

try:
    import psutil
    from nvitop import Device
except ImportError as exc:
    print(f"Missing dependency: {exc}")
    print("Install with: pip install nvitop psutil")
    sys.exit(1)


def main():
    devices = sorted(Device.all(), key=lambda dev: dev.index)
    if not devices:
        print("No NVIDIA GPU detected.")
        return 0

    for dev in devices:
        gpu_id = dev.index
        gpu_procs = dev.processes()
        if not gpu_procs:
            print(f"GPU{gpu_id}: no processes\n")
            continue

        print(f"===== GPU {gpu_id} processes =====")
        for pid, proc in sorted(gpu_procs.items()):
            print(f"PID: {pid}")

            try:
                user = proc.username()
            except Exception:
                user = "unknown (permission denied)"
            print(f"User: {user}")

            try:
                work_dir = proc.cwd()
            except psutil.AccessDenied:
                work_dir = "permission denied"
            except Exception as exc:
                work_dir = f"failed to read: {exc}"
            print(f"Working dir: {work_dir}")

            try:
                cmd_list = proc.cmdline()
                full_cmd = proc.command()
            except Exception:
                cmd_list = []
                full_cmd = "failed to read command line"

            print(f"Command: {full_cmd}")
            print(f"Command argv: {cmd_list}")
            print(f"GPU memory: {proc.gpu_memory_human()}")
            print("-" * 80)
    return 0


if __name__ == "__main__":
    sys.exit(main())
