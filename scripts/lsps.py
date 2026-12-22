#!/usr/bin/env python3
"""Inspect processes by command, working directory, PID, tree or TCP port.

Examples:
    python3 scripts/lsps.py                        # list python processes
    python3 scripts/lsps.py -c train.py            # filter by command line fragment
    python3 scripts/lsps.py -d /data/project       # processes whose cwd is under a directory
    python3 scripts/lsps.py -du /data/project      # processes with open files under a directory
    python3 scripts/lsps.py -p                     # list listening TCP ports
    python3 scripts/lsps.py -p 6006                # show the process listening on port 6006
    python3 scripts/lsps.py -id 12345              # show process and parent chain
"""

import argparse
import os
import sys

import psutil


def is_under(path, directory):
    """Return True if path is equal to or inside directory."""
    try:
        return os.path.commonpath([os.path.abspath(path), directory]) == directory
    except (ValueError, OSError):
        return False


def get_process_info(pid=None, cmd_name=None, proc_directory=None):
    """Find processes matched by PID, command line fragment or cwd."""
    matched = []
    for proc in psutil.process_iter(["pid", "name", "username", "cmdline", "cwd"]):
        try:
            info = proc.info
            if pid is not None:
                if info["pid"] == pid:
                    matched.append(info)
            elif cmd_name is not None:
                cmdline = " ".join(info.get("cmdline") or [])
                if cmd_name in cmdline:
                    matched.append(info)
            elif proc_directory is not None:
                cwd = info.get("cwd")
                if cwd and is_under(cwd, proc_directory):
                    matched.append(info)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return matched


def print_process_info(processes):
    if not processes:
        print("No matching processes found.")
        return
    for proc in processes:
        cmdline = " ".join(proc.get("cmdline") or []) or "no command line information"
        print(f"PID: {proc['pid']}")
        print(f"User: {proc.get('username') or 'unknown'}")
        print(f"CWD: {proc.get('cwd') or 'permission denied or unavailable'}")
        print(f"Command: {cmdline}")
        print("-" * 60)


def get_parent_process_chain(pid):
    """Return the process chain from the root ancestor down to pid."""
    chain = []
    current_pid = pid
    try:
        while current_pid not in (0, None):
            proc = psutil.Process(current_pid)
            chain.append(
                {
                    "pid": proc.pid,
                    "name": proc.name(),
                    "cmdline": " ".join(proc.cmdline()) if proc.cmdline() else proc.name(),
                    "status": proc.status(),
                }
            )
            parent = proc.ppid()
            if parent in [item["pid"] for item in chain]:
                break
            current_pid = parent
    except psutil.NoSuchProcess:
        if current_pid:
            chain.append({"pid": current_pid, "name": "[exited]", "cmdline": "[exited]", "status": "unknown"})
    except psutil.AccessDenied:
        chain.append({"pid": current_pid, "name": "[permission denied]", "cmdline": "[permission denied]", "status": "unknown"})
    chain.reverse()
    return chain


def find_processes_using_directory(directory):
    """Find processes that have open files under directory."""
    results = []
    for proc in psutil.process_iter(["pid", "name", "username"]):
        try:
            files = [item.path for item in proc.open_files() if is_under(item.path, directory)]
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        if files:
            results.append(
                {
                    "pid": proc.info["pid"],
                    "name": proc.info["name"],
                    "username": proc.info["username"],
                    "open_files": files,
                }
            )
    return results


def get_listening_ports(max_port=65535):
    """Return listening TCP ports with their PIDs."""
    ports = []
    try:
        connections = psutil.net_connections(kind="inet")
    except psutil.AccessDenied:
        print("Permission denied while reading network connections (try sudo).", file=sys.stderr)
        return []
    for conn in connections:
        if conn.status == "LISTEN" and conn.laddr and conn.laddr.port <= max_port:
            ports.append(
                {
                    "pid": conn.pid,
                    "port": conn.laddr.port,
                    "ip": conn.laddr.ip,
                    "status": conn.status,
                }
            )
    return sorted(ports, key=lambda item: item["port"], reverse=True)


def print_listening_ports(ports):
    if not ports:
        print("No listening ports found.")
        return
    print("PID\tPort\tIP\t\tStatus\t\tCommand")
    print("-" * 80)
    for info in ports:
        pid_display = info["pid"] if info["pid"] is not None else "-"
        try:
            if info["pid"] is None:
                raise psutil.NoSuchProcess(0)
            proc = psutil.Process(info["pid"])
            cmdline = " ".join(proc.cmdline()) if proc.cmdline() else "no command line"
        except (TypeError, psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            cmdline = "unavailable"
        print(f"{pid_display}\t{info['port']}\t{info['ip']}\t{info['status']}\t{cmdline}")


def main():
    parser = argparse.ArgumentParser(description="Inspect processes and listening ports.")
    parser.add_argument("-id", "--tree-pid", type=int, help="Show process details and its parent chain.")
    parser.add_argument("-c", "--cmd", type=str, help="Match a command line fragment.")
    parser.add_argument("-du", "--directory-use", type=str, help="Find processes with open files under this directory.")
    parser.add_argument("-d", "--directory", type=str, help="Find processes whose cwd is under this directory.")
    parser.add_argument(
        "-p",
        "--listening",
        nargs="?",
        const=-1,
        type=int,
        help="List listening TCP ports; pass a port number to inspect its process.",
    )
    parser.add_argument("--max-port", type=int, default=65535, help="Maximum port shown with -p (default: 65535).")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show full command lines in the process chain.")
    args = parser.parse_args()

    if args.directory:
        args.directory = os.path.abspath(args.directory)
    if args.directory_use:
        args.directory_use = os.path.abspath(args.directory_use)

    if args.listening is not None:
        ports = get_listening_ports(args.max_port)
        if args.listening == -1:
            print_listening_ports(ports)
        else:
            matches = [item for item in ports if item["port"] == args.listening]
            if not matches:
                print(f"No process is listening on port {args.listening}.")
                return 1
            for item in matches:
                print(f"\nProcess listening on port {args.listening}:")
                print_process_info(get_process_info(pid=item["pid"]))
        return 0

    if args.directory_use:
        results = find_processes_using_directory(args.directory_use)
        if not results:
            print(f"No process has open files under {args.directory_use}.")
            return 0
        print(f"Processes using files under {args.directory_use}:")
        for item in results:
            print(f"PID: {item['pid']}, Name: {item['name']}, User: {item['username']}")
            for path in item["open_files"]:
                print(f"  - {path}")
            print("-" * 60)
        return 0

    if args.tree_pid is not None:
        print_process_info(get_process_info(pid=args.tree_pid))
        print("\nProcess chain:")
        chain = get_parent_process_chain(args.tree_pid)
        for index, proc in enumerate(chain):
            indent = "  " * index
            arrow = "└─ " if index == len(chain) - 1 else "├─ "
            text = proc["cmdline"] if args.verbose else proc["name"]
            status = f" [{proc['status']}]" if proc["status"] not in ("running", "unknown") else ""
            print(f"{indent}{arrow}{proc['pid']}: {text}{status}")
        return 0

    cmd_name = args.cmd
    if cmd_name is None and args.directory is None:
        cmd_name = "python"
    print_process_info(get_process_info(cmd_name=cmd_name, proc_directory=args.directory))
    return 0


if __name__ == "__main__":
    sys.exit(main())
