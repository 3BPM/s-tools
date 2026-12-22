#!/usr/bin/env python3
"""Parse OpenSSH authentication logs into a compact JSON event file.

Works with classic syslog timestamps (``Dec 23 03:40:01 host sshd[123]: ...``)
and ISO-8601 systemd timestamps. Rotated ``.gz`` files are supported.

Examples:
    python3 scripts/ssh_log_parser.py
    python3 scripts/ssh_log_parser.py /var/log/auth.log /var/log/auth.log.1
    python3 scripts/ssh_log_parser.py --output auth_events.json.gz

The output is consumed by ssh_login_report.py.
"""

import argparse
import glob
import gzip
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

SYSLOG_RE = re.compile(
    r"^(?P<ts>[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+\S+\s+"
    r"sshd\[(?P<pid>\d+)\]:\s+(?P<message>.*)$"
)
ISO_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T\S+)\s+\S+\s+"
    r"sshd\[(?P<pid>\d+)\]:\s+(?P<message>.*)$"
)

EVENT_PATTERNS = [
    (
        "Accepted",
        re.compile(r"^Accepted\s+\S+\s+for\s+(?P<user>\S+)\s+from\s+(?P<ip>\S+)"),
    ),
    (
        "Failed",
        re.compile(
            r"^Failed\s+\S+\s+for\s+(?:invalid user\s+)?(?P<user>\S+)\s+from\s+(?P<ip>\S+)"
        ),
    ),
    (
        "Disconnected",
        re.compile(
            r"^Disconnected from (?:authenticating user|user)\s+(?P<user>\S+)"
            r"(?:\s+(?P<ip>\S+))?"
        ),
    ),
    (
        "session opened",
        re.compile(r"^session opened for user\s+(?P<user>\S+)"),
    ),
    (
        "session closed",
        re.compile(r"^session closed for user\s+(?P<user>\S+)"),
    ),
]

DEFAULT_GLOBS = [
    "/var/log/auth.log*",
    "/var/log/secure*",
]


def default_log_files():
    files = []
    for pattern in DEFAULT_GLOBS:
        files.extend(sorted(glob.glob(pattern)))
    return files


def read_lines(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    try:
        with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                yield line.rstrip("\n")
    except (OSError, EOFError) as exc:
        print(f"Warning: cannot read {path}: {exc}", file=sys.stderr)


def parse_timestamp(raw, default_year):
    text = raw.strip()
    if "T" in text:
        value = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            return datetime.fromisoformat(value).isoformat(timespec="seconds")
        except ValueError:
            return None
    try:
        parsed = datetime.strptime(f"{default_year} {text}", "%Y %b %d %H:%M:%S")
    except ValueError:
        return None
    # Syslog has no year. If the date is in the future, it belongs to last year.
    if parsed > datetime.now() + timedelta(days=2):
        parsed = parsed.replace(year=default_year - 1)
    return parsed.isoformat(timespec="seconds")


def parse_line(line, default_year):
    match = SYSLOG_RE.match(line) or ISO_RE.match(line)
    if not match:
        return None
    message = match.group("message")
    timestamp = parse_timestamp(match.group("ts"), default_year)
    if timestamp is None:
        return None

    for event_name, pattern in EVENT_PATTERNS:
        event_match = pattern.match(message)
        if not event_match:
            continue
        fields = event_match.groupdict()
        return {
            "timestamp": timestamp,
            "event": event_name,
            "user": fields.get("user") or "unknown",
            "ip": fields.get("ip") or "none",
            "pid": match.group("pid"),
        }
    return None


def write_events(events, output_path):
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.suffix == ".gz":
        with gzip.open(output_path, "wt", encoding="utf-8") as handle:
            json.dump(events, handle, ensure_ascii=False)
    else:
        output_path.write_text(
            json.dumps(events, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def main():
    parser = argparse.ArgumentParser(
        description="Parse OpenSSH auth logs into a JSON event file."
    )
    parser.add_argument(
        "log_files",
        nargs="*",
        help="Log files to parse; defaults to /var/log/auth.log* and /var/log/secure*.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="auth_events.json.gz",
        help="Output file; .gz is written compressed (default: auth_events.json.gz).",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=datetime.now().year,
        help="Year to assume for syslog timestamps without a year (default: current year).",
    )
    args = parser.parse_args()

    log_files = args.log_files or default_log_files()
    if not log_files:
        print(
            "Error: no auth log files found. Pass file paths explicitly, for example: "
            "/var/log/auth.log",
            file=sys.stderr,
        )
        return 1

    events = []
    missing = 0
    for path in log_files:
        if not Path(path).is_file():
            print(f"Warning: file not found: {path}", file=sys.stderr)
            missing += 1
            continue
        for line in read_lines(path):
            event = parse_line(line, args.year)
            if event:
                events.append(event)

    events.sort(key=lambda item: item["timestamp"])
    write_events(events, args.output)

    counts = Counter(item["event"] for item in events)
    print(f"Parsed {len(events)} events from {len(log_files) - missing} file(s).")
    if counts:
        summary = ", ".join(f"{name}: {count}" for name, count in counts.most_common())
        print(f"Events: {summary}")
    else:
        print("No SSH login events matched. Check that the files contain sshd entries.")
    print(f"Written to: {args.output}")
    print(
        "Next: python3 scripts/ssh_login_report.py "
        f"{args.output} --output-dir ssh_login_report"
    )
    return 0 if events else 2


if __name__ == "__main__":
    sys.exit(main())
