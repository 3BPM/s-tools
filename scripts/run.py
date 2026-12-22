#!/usr/bin/env python3
"""Repeatedly run a Python script, logging output to logs/<subdir>/.

The script is restarted five seconds after it exits or fails. Press Ctrl+C to
stop the supervisor.

Usage:
    python3 scripts/run.py train.py                 # logs to logs/
    python3 scripts/run.py train.py experiment-a    # logs to logs/experiment-a/
"""

import datetime
import os
import subprocess
import sys
import time

LOGS_DIR = "logs"
RESTART_DELAY = 5


def run_python_script(script_path, subdir="", restart_count=0):
    log_dir = os.path.join(LOGS_DIR, subdir) if subdir else LOGS_DIR
    while True:
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            os.makedirs(log_dir, exist_ok=True)
            filename = os.path.join(log_dir, f"{timestamp}_restart{restart_count + 1:04d}.log")
            print(f"Starting attempt {restart_count + 1}; logging to {filename}", flush=True)

            with open(filename, "w", encoding="utf-8") as handle:
                started = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                handle.write(f"Start time: {started}\n")
                handle.write(f"Restart count: {restart_count + 1}\n")
                handle.write("=" * 50 + "\n")
                handle.flush()

                process = subprocess.Popen(
                    [sys.executable, script_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                for line in process.stdout:
                    stamped = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {line}"
                    print(stamped, end="", flush=True)
                    handle.write(stamped)
                    handle.flush()

                return_code = process.wait()
                ended = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                handle.write("\n" + "=" * 50 + "\n")
                handle.write(f"End time: {ended}\n")
                handle.write(f"Exit code: {return_code}\n")
            print(f"Process exited with code {return_code}.", flush=True)
        except FileNotFoundError:
            print(f"Error: file not found: {script_path}", flush=True)
            sys.exit(1)
        except Exception as exc:
            print(f"Supervisor error: {exc}", flush=True)
            try:
                error_time = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                os.makedirs(log_dir, exist_ok=True)
                with open(os.path.join(log_dir, f"error_{error_time}.log"), "w", encoding="utf-8") as handle:
                    handle.write(f"Time: {datetime.datetime.now()}\nError: {exc}\n")
            except OSError:
                pass

        print(f"Restarting in {RESTART_DELAY}s...", flush=True)
        time.sleep(RESTART_DELAY)
        restart_count += 1


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 scripts/run.py <python-script> [log-subdir]")
        return 2
    target = sys.argv[1]
    subdir = sys.argv[2] if len(sys.argv) >= 3 else ""
    if not os.path.isfile(target):
        print(f"Error: file not found: {target}", file=sys.stderr)
        return 1
    print(f"Supervising {target}. Press Ctrl+C to stop.", flush=True)
    try:
        run_python_script(target, subdir)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
