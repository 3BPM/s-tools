#!/usr/bin/env python3
"""Inspect GPU processes and, optionally, their recent stdout/stderr.

Examples:
    python3 scripts/gpu.py                  # list GPU processes
    python3 scripts/gpu.py -p 12345         # show details for one PID
    python3 scripts/gpu.py -w -p 12345      # refresh process info every second
    python3 scripts/gpu.py -e -p 12345      # follow stderr from /proc/<pid>/fd/2
"""

import argparse
import os
import shutil
import subprocess
import sys
import time

COLORS = {
    "HEADER": "\033[1;34m",
    "USER": "\033[1;35m",
    "CMD": "\033[1;36m",
    "ERROR": "\033[1;31m",
    "RESET": "\033[0m",
}


class GPUMonitor:
    def _command_output(self, args):
        try:
            result = subprocess.run(args, capture_output=True, text=True, check=True)
            return result.stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError) as exc:
            stderr = getattr(exc, "stderr", "") or ""
            print(f"{COLORS['ERROR']}Command failed: {' '.join(args)}: {stderr.strip()}{COLORS['RESET']}")
            return None

    def parse_nvidia_smi(self):
        output = self._command_output(["nvidia-smi", "-q", "-d", "PIDS"])
        if not output:
            print(f"{COLORS['ERROR']}No GPU process information available.{COLORS['RESET']}")
            return None

        processes = []
        pid = None
        for line in output.splitlines():
            stripped = line.strip()
            if stripped.startswith("Process ID"):
                value = stripped.split(":", 1)[1].strip()
                pid = value if value.isdigit() else None
            elif stripped.startswith("Name") and pid is not None:
                name = stripped.split(":", 1)[1].strip().strip('"')
                if name and name != "N/A":
                    processes.append({"pid": pid, "name": name})
                pid = None
        return processes

    def get_process_info(self, pid):
        return {
            "pid": pid,
            "user": self._command_output(["ps", "-o", "user=", "-p", str(pid)]) or "unknown",
            "cwd": self.get_cwd(pid),
            "cmd": self._command_output(["ps", "-o", "cmd=", "-p", str(pid)]) or "unknown",
        }

    @staticmethod
    def get_cwd(pid):
        try:
            return os.readlink(f"/proc/{pid}/cwd")
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            return "unavailable"

    @staticmethod
    def read_output(pid, stream=1, lines=50):
        """Read the last lines of stdout (stream=1) or stderr (stream=2)."""
        path = f"/proc/{pid}/fd/{stream}"
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            return [f"Stream {stream} is not readable (missing or permission denied)"]
        text = data.decode("utf-8", errors="replace")
        return text.splitlines()[-lines:]

    def list_processes(self):
        processes = self.parse_nvidia_smi()
        if processes is None:
            return False
        print(f"{COLORS['HEADER']}=== GPU processes ==={COLORS['RESET']}")
        if not processes:
            print("No GPU processes found.")
            return True
        for proc in processes:
            info = self.get_process_info(proc["pid"])
            output = self.read_output(proc["pid"], stream=1, lines=20)
            print(
                f"PID {proc['pid']} | user {info['user']} | cwd {info['cwd']}\n"
                f"  cmd: {info['cmd']}"
            )
            if output:
                print("  stdout (last lines):")
                for line in output:
                    print(f"    {line}")
            print()
        return True

    def watch_process(self, pid, interval=1.0):
        print(f"{COLORS['HEADER']}=== Watching GPU processes (target PID {pid}) ==={COLORS['RESET']}")
        try:
            while True:
                print(time.strftime("--- %Y-%m-%d %H:%M:%S ---"))
                if not self.list_processes():
                    return False
                time.sleep(interval)
        except KeyboardInterrupt:
            print("\nStopped.")
            return True

    def show_errors(self, pid):
        print(f"{COLORS['HEADER']}=== Following stderr for PID {pid} ==={COLORS['RESET']}")
        path = f"/proc/{pid}/fd/2"
        try:
            handle = open(path, "rb")
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            print(f"{COLORS['ERROR']}Cannot open {path} (missing or permission denied){COLORS['RESET']}")
            return False
        try:
            while True:
                line = handle.readline()
                if not line:
                    time.sleep(0.2)
                    continue
                print(f"{COLORS['ERROR']}{line.decode('utf-8', errors='replace').rstrip()}{COLORS['RESET']}")
        except KeyboardInterrupt:
            print("\nStopped.")
            return True
        finally:
            handle.close()


def main():
    parser = argparse.ArgumentParser(description="Inspect processes running on NVIDIA GPUs.")
    parser.add_argument("-p", "--pid", type=int, help="Target process ID.")
    parser.add_argument("-w", "--watch", action="store_true", help="Refresh every second (requires --pid).")
    parser.add_argument("-e", "--errors", action="store_true", help="Follow stderr of --pid.")
    args = parser.parse_args()

    if (args.watch or args.errors) and args.pid is None:
        parser.error("--watch and --errors require --pid")
    if shutil.which("nvidia-smi") is None:
        print("Error: nvidia-smi not found. Is the NVIDIA driver installed?", file=sys.stderr)
        return 1

    monitor = GPUMonitor()
    if args.pid is not None:
        if args.watch:
            return 0 if monitor.watch_process(args.pid) else 1
        if args.errors:
            return 0 if monitor.show_errors(args.pid) else 1
        info = monitor.get_process_info(args.pid)
        print(f"{COLORS['HEADER']}=== Process details ==={COLORS['RESET']}")
        print(f"PID: {info['pid']}")
        print(f"User: {info['user']}")
        print(f"Command: {info['cmd']}")
        print(f"Working dir: {info['cwd']}")
        print("stdout (last lines):")
        for line in monitor.read_output(args.pid):
            print(line)
        return 0

    return 0 if monitor.list_processes() else 1


if __name__ == "__main__":
    sys.exit(main())
