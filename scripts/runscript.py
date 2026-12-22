#!/usr/bin/env python3
"""Wait until a GPU has enough free memory, then run a command on that GPU.

The selected GPU is exposed to the child process through CUDA_VISIBLE_DEVICES.

Examples:
    python3 scripts/runscript.py --memory 50 bash train.sh
    python3 scripts/runscript.py --memory 60 --interval 10 --max-wait 3600 python train.py
"""

import argparse
import os
import shutil
import subprocess
import sys
import time


def get_gpu_memory():
    """Return a list of GPU memory records, or None if nvidia-smi failed."""
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.total,memory.free,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
    except FileNotFoundError:
        print("Error: nvidia-smi not found. Is the NVIDIA driver installed?", flush=True)
        return None
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"Error: failed to query GPUs: {exc}", flush=True)
        return None

    gpu_info = []
    for line in result.stdout.strip().splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            index = int(parts[0])
            total_mb = int(parts[1])
            free_mb = int(parts[2])
            util = int(parts[3])
        except ValueError:
            continue
        gpu_info.append(
            {
                "gpu_id": index,
                "total_mb": total_mb,
                "free_mb": free_mb,
                "free_gb": free_mb / 1024.0,
                "total_gb": total_mb / 1024.0,
                "usage_percent": util,
            }
        )
    return gpu_info


def print_gpu_status(gpu_info, required_free_gb):
    print("-" * 64, flush=True)
    print(f"GPU status at {time.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
    for gpu in gpu_info:
        ok = "ready" if gpu["free_gb"] >= required_free_gb else "waiting"
        print(
            f"  GPU {gpu['gpu_id']}: free {gpu['free_gb']:.1f}GB / "
            f"{gpu['total_gb']:.1f}GB, util {gpu['usage_percent']}% [{ok}]",
            flush=True,
        )
    print("-" * 64, flush=True)


def wait_for_gpu_memory(required_free_gb, check_interval, max_wait_time, report_interval=300):
    """Block until a GPU has at least required_free_gb free memory."""
    start_time = time.time()
    last_report_time = 0.0

    print(f"Waiting for a GPU with at least {required_free_gb:g}GB free memory...", flush=True)
    print(f"Check interval: {check_interval}s", flush=True)
    if max_wait_time:
        print(f"Maximum wait: {max_wait_time}s", flush=True)

    while True:
        now = time.time()
        if max_wait_time and (now - start_time) > max_wait_time:
            print(f"Timed out after {max_wait_time}s without finding a suitable GPU.", flush=True)
            return None

        gpu_info = get_gpu_memory()
        if not gpu_info:
            print("Could not read GPU status; retrying in 10s...", flush=True)
            time.sleep(min(10, check_interval))
            continue

        if now - last_report_time >= report_interval or last_report_time == 0.0:
            print_gpu_status(gpu_info, required_free_gb)
            last_report_time = now

        suitable = [gpu for gpu in gpu_info if gpu["free_gb"] >= required_free_gb]
        if suitable:
            best_gpu = max(
                suitable,
                key=lambda g: (g["free_gb"], -g["usage_percent"], -g["gpu_id"]),
            )
            waited = time.time() - start_time
            print(
                f"Selected GPU {best_gpu['gpu_id']}: {best_gpu['free_gb']:.1f}GB free "
                f"(required {required_free_gb:g}GB), waited {waited:.1f}s",
                flush=True,
            )
            return best_gpu

        max_free = max(gpu["free_gb"] for gpu in gpu_info)
        wait_time = time.time() - start_time
        hours, remainder = divmod(int(wait_time), 3600)
        minutes, seconds = divmod(remainder, 60)
        print(
            f"[{hours:02d}:{minutes:02d}:{seconds:02d}] best GPU has {max_free:.1f}GB free; "
            f"need {required_free_gb:g}GB. Waiting...",
            flush=True,
        )
        time.sleep(check_interval)


def run_command(command, gpu_id):
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = str(gpu_id)
    print(f"Running on GPU {gpu_id}: {' '.join(command)}", flush=True)
    try:
        result = subprocess.run(command, env=env)
        return result.returncode
    except FileNotFoundError:
        print(f"Error: command not found: {command[0]}", flush=True)
        return 127
    except KeyboardInterrupt:
        print("\nInterrupted.", flush=True)
        return 130


def main():
    parser = argparse.ArgumentParser(
        description="Wait for a GPU with enough free memory, then run a command on it."
    )
    parser.add_argument(
        "--memory",
        type=float,
        default=50,
        help="Required free GPU memory in GB (default: 50).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=30,
        help="Seconds between checks (default: 30).",
    )
    parser.add_argument(
        "--max-wait",
        type=float,
        default=24 * 3600,
        help="Maximum wait in seconds; 0 means no limit (default: 86400).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Select a GPU and print the command, but do not run it.",
    )
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command to run; place it after all options.",
    )
    args = parser.parse_args()

    if not args.command:
        parser.error("a command is required (for example: --memory 50 bash train.sh)")
    if args.memory < 0:
        parser.error("--memory must be >= 0")
    if args.interval <= 0:
        parser.error("--interval must be > 0")
    if args.max_wait < 0:
        parser.error("--max-wait must be >= 0")
    if shutil.which("nvidia-smi") is None:
        print("Error: nvidia-smi not found. Is the NVIDIA driver installed?", flush=True)
        return 1

    gpu_info = get_gpu_memory()
    if gpu_info:
        print_gpu_status(gpu_info, args.memory)

    best_gpu = wait_for_gpu_memory(
        args.memory,
        args.interval,
        args.max_wait,
    )
    if best_gpu is None:
        return 1

    if args.dry_run:
        print(
            f"Dry run: would set CUDA_VISIBLE_DEVICES={best_gpu['gpu_id']} and run: "
            f"{' '.join(args.command)}",
            flush=True,
        )
        return 0

    return run_command(args.command, best_gpu["gpu_id"])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", flush=True)
        sys.exit(130)
