#!/usr/bin/env python3
"""Build a dependency-free SSH login report from parsed auth events.

Input is a JSON (.json or .json.gz) produced by ssh_log_parser.py: a list of
objects with at least ``timestamp`` and ``event`` fields, plus optional
``user``, ``ip`` and ``pid`` fields.

Outputs (written to --output-dir):
  - ssh_login_report.html   self-contained report with inline SVG charts
  - ssh_login_report.md     Markdown summary with tables
  - ssh_login_summary.json  machine-readable statistics

TensorBoard export is optional via --tensorboard DIR and requires PyTorch;
the report itself only uses the Python standard library.

Examples:
    python3 scripts/ssh_login_report.py auth_log_compressed.json.gz
    python3 scripts/ssh_login_report.py auth_events.json.gz --output-dir report
"""

import argparse
import gzip
import html
import json
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def load_events(path):
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        data = data["events"]
    if not isinstance(data, list):
        raise ValueError("input must be a JSON list of event objects")
    return [item for item in data if isinstance(item, dict)]


def parse_timestamp(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def shorten(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "..."


def escape(text):
    return html.escape(str(text), quote=True)


def svg_horizontal_bars(title, items, color="#4c78a8"):
    """Render a horizontal bar chart as inline SVG."""
    if not items:
        return '<p class="muted">No data.</p>'
    width = 760
    left, right, top, row_h, bottom = 190, 64, 42, 26, 12
    height = top + row_h * len(items) + bottom
    plot_w = width - left - right
    max_value = max(value for _, value in items) or 1
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="{escape(title)}" xmlns="http://www.w3.org/2000/svg">',
        f'<text x="0" y="24" class="svg-title">{escape(title)}</text>',
    ]
    for i, (label, value) in enumerate(items):
        y = top + i * row_h
        bar_w = max(2.0, value / max_value * plot_w) if value else 0.0
        parts.append(
            f'<text x="{left - 10}" y="{y + 16}" text-anchor="end" class="svg-label">'
            f"{escape(shorten(label, 26))}</text>"
        )
        parts.append(
            f'<rect x="{left}" y="{y + 4}" width="{bar_w:.1f}" height="{row_h - 8}" '
            f'rx="3" fill="{color}"></rect>'
        )
        parts.append(
            f'<text x="{left + bar_w + 6:.1f}" y="{y + 16}" class="svg-value">{value}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def svg_columns(title, items, color="#4c78a8"):
    """Render a compact vertical column chart as inline SVG."""
    if not items:
        return '<p class="muted">No data.</p>'
    width, height = 760, 250
    left, right, top, bottom = 36, 16, 42, 58
    plot_w = width - left - right
    plot_h = height - top - bottom
    max_value = max(value for _, value in items) or 1
    slot = plot_w / len(items)
    bar_w = max(4.0, slot * 0.68)
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="{escape(title)}" xmlns="http://www.w3.org/2000/svg">',
        f'<text x="0" y="24" class="svg-title">{escape(title)}</text>',
        f'<text x="0" y="{top - 8}" class="svg-axis">{max_value}</text>',
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_h}" class="svg-axis-line"></line>',
        f'<line x1="{left}" y1="{top + plot_h}" x2="{width - right}" y2="{top + plot_h}" class="svg-axis-line"></line>',
    ]
    for i, (label, value) in enumerate(items):
        bar_h = value / max_value * plot_h if value else 0.0
        x = left + i * slot + (slot - bar_w) / 2
        y = top + plot_h - bar_h
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" '
            f'rx="2" fill="{color}"></rect>'
        )
        if value:
            parts.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{y - 5:.1f}" text-anchor="middle" '
                f'class="svg-value small">{value}</text>'
            )
        parts.append(
            f'<text x="{x + bar_w / 2:.1f}" y="{top + plot_h + 16}" text-anchor="middle" '
            f'class="svg-label small">{escape(shorten(label, 8))}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def render_heatmap(matrix):
    """Render a weekday x hour login heatmap as an HTML table."""
    max_value = max((max(row) for row in matrix), default=0)
    if max_value == 0:
        return '<p class="muted">No data.</p>'
    head = "".join(f"<th>{hour:02d}</th>" for hour in range(24))
    rows = []
    for day_index, row in enumerate(matrix):
        cells = []
        for value in row:
            alpha = value / max_value
            style = (
                f"background: rgba(76, 120, 168, {alpha:.3f});"
                if value
                else ""
            )
            if alpha >= 0.62:
                style += " color: #fff;"
            cells.append(f'<td style="{style}">{value or ""}</td>')
        rows.append(f"<tr><th>{WEEKDAYS[day_index]}</th>{''.join(cells)}</tr>")
    return (
        '<div class="table-scroll"><table class="heatmap">'
        f"<thead><tr><th></th>{head}</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def markdown_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def build_stats(events, top_n):
    total_events = len(events)
    invalid_timestamps = 0
    accepted = []
    for event in events:
        if str(event.get("event", "")).strip() != "Accepted":
            continue
        timestamp = parse_timestamp(event.get("timestamp"))
        if timestamp is None:
            invalid_timestamps += 1
            continue
        accepted.append(
            {
                "timestamp": timestamp,
                "user": str(event.get("user") or "unknown"),
                "ip": str(event.get("ip") or "unknown"),
                "pid": event.get("pid"),
            }
        )

    by_user = Counter(item["user"] for item in accepted)
    by_ip = Counter(item["ip"] for item in accepted)
    by_hour = [0] * 24
    by_weekday = [0] * 7
    matrix = [[0] * 24 for _ in range(7)]
    by_day = Counter()
    by_am_pm = Counter()

    for item in accepted:
        ts = item["timestamp"]
        by_hour[ts.hour] += 1
        by_weekday[ts.weekday()] += 1
        matrix[ts.weekday()][ts.hour] += 1
        by_day[ts.date().isoformat()] += 1
        by_am_pm["AM" if ts.hour < 12 else "PM"] += 1

    timestamps = [item["timestamp"] for item in accepted]
    return {
        "total_events": total_events,
        "total_accepted": len(accepted),
        "invalid_timestamps": invalid_timestamps,
        "unique_users": len(by_user),
        "unique_ips": len(by_ip),
        "first_login": min(timestamps).isoformat(sep=" ", timespec="seconds") if timestamps else None,
        "last_login": max(timestamps).isoformat(sep=" ", timespec="seconds") if timestamps else None,
        "by_user": dict(by_user.most_common()),
        "by_ip": dict(by_ip.most_common()),
        "by_hour": {str(hour): count for hour, count in enumerate(by_hour)},
        "by_weekday": {WEEKDAYS[index]: count for index, count in enumerate(by_weekday)},
        "by_day": dict(sorted(by_day.items())),
        "am_pm": {"AM": by_am_pm.get("AM", 0), "PM": by_am_pm.get("PM", 0)},
        "_by_hour_list": by_hour,
        "_by_weekday_list": by_weekday,
        "_matrix": matrix,
        "_top_n": top_n,
    }


def build_markdown(stats, source_name, generated_at):
    total = stats["total_accepted"]
    lines = [
        "# SSH Login Report",
        "",
        f"- Source: `{source_name}`",
        f"- Generated: {generated_at}",
        f"- Events parsed: {stats['total_events']}",
        f"- Accepted logins: {total}",
        "",
    ]
    if total == 0:
        lines.append("No accepted login events were found in the input.")
        if stats["invalid_timestamps"]:
            lines.append("")
            lines.append(
                f"Skipped {stats['invalid_timestamps']} Accepted events with invalid timestamps."
            )
        lines.append("")
        return "\n".join(lines)

    lines += [
        "## Summary",
        "",
        f"- Unique users: {stats['unique_users']}",
        f"- Unique source IPs: {stats['unique_ips']}",
        f"- First accepted login: {stats['first_login']}",
        f"- Last accepted login: {stats['last_login']}",
        f"- AM / PM split: {stats['am_pm']['AM']} / {stats['am_pm']['PM']}",
        "",
        "## Top users",
        "",
        markdown_table(
            ["Rank", "User", "Accepted logins"],
            [
                [index, f"`{user}`", count]
                for index, (user, count) in enumerate(stats["by_user"].items(), 1)
            ][: stats["_top_n"]],
        ),
        "",
        "## Top source IPs",
        "",
        markdown_table(
            ["Rank", "IP", "Accepted logins"],
            [
                [index, f"`{ip}`", count]
                for index, (ip, count) in enumerate(stats["by_ip"].items(), 1)
            ][: stats["_top_n"]],
        ),
        "",
        "## Logins by hour",
        "",
        markdown_table(
            ["Hour", "Accepted logins"],
            [
                [f"{hour:02d}:00", count]
                for hour, count in enumerate(stats["_by_hour_list"])
            ],
        ),
        "",
        "## Logins by weekday",
        "",
        markdown_table(
            ["Weekday", "Accepted logins"],
            [
                [WEEKDAYS[index], count]
                for index, count in enumerate(stats["_by_weekday_list"])
            ],
        ),
    ]
    if stats["by_day"]:
        lines += [
            "",
            "## Logins by day",
            "",
            markdown_table(
                ["Date", "Accepted logins"],
                [[day, count] for day, count in stats["by_day"].items()],
            ),
        ]
    if stats["invalid_timestamps"]:
        lines += [
            "",
            f"Skipped {stats['invalid_timestamps']} Accepted events with invalid timestamps.",
        ]
    lines.append("")
    return "\n".join(lines)


def build_html(stats, source_name, generated_at):
    top_n = stats["_top_n"]
    user_items = list(stats["by_user"].items())[:top_n]
    ip_items = list(stats["by_ip"].items())[:top_n]
    hour_items = [(f"{hour:02d}", count) for hour, count in enumerate(stats["_by_hour_list"])]
    weekday_items = list(zip(WEEKDAYS, stats["_by_weekday_list"]))
    day_items = list(stats["by_day"].items())[-14:]

    if stats["total_accepted"] == 0:
        body = (
            '<section class="card"><p>No accepted login events were found in '
            f"<code>{escape(source_name)}</code>.</p></section>"
        )
    else:
        body = "\n".join(
            [
                '<section class="cards">',
                f'<div class="stat"><span>Accepted logins</span><strong>{stats["total_accepted"]}</strong></div>',
                f'<div class="stat"><span>Unique users</span><strong>{stats["unique_users"]}</strong></div>',
                f'<div class="stat"><span>Unique source IPs</span><strong>{stats["unique_ips"]}</strong></div>',
                f'<div class="stat"><span>AM / PM</span><strong>{stats["am_pm"]["AM"]} / {stats["am_pm"]["PM"]}</strong></div>',
                "</section>",
                '<section class="card">',
                f'<p class="meta">First accepted login: <strong>{escape(stats["first_login"])}</strong>'
                f' &nbsp;|&nbsp; Last accepted login: <strong>{escape(stats["last_login"])}</strong></p>',
                "</section>",
                '<section class="card">',
                svg_horizontal_bars(f"Top {top_n} users by accepted logins", user_items, "#4c78a8"),
                "</section>",
                '<section class="card">',
                svg_horizontal_bars(f"Top {top_n} source IPs by accepted logins", ip_items, "#f58518"),
                "</section>",
                '<section class="card">',
                svg_columns("Accepted logins by hour of day", hour_items, "#54a24b"),
                "</section>",
                '<section class="card">',
                svg_columns("Accepted logins by weekday", weekday_items, "#b279a2"),
                "</section>",
                '<section class="card">',
                "<h2>Weekday vs hour heatmap</h2>",
                render_heatmap(stats["_matrix"]),
                "</section>",
                '<section class="card">',
                svg_horizontal_bars("Accepted logins by day (last 14 days)", day_items, "#e45756"),
                "</section>",
            ]
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SSH Login Report</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin: 0; padding: 28px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         background: #f6f7fb; color: #1c2430; }}
  main {{ max-width: 940px; margin: 0 auto; }}
  h1 {{ margin: 0 0 6px; font-size: 28px; }}
  h2 {{ margin: 0 0 12px; font-size: 18px; }}
  .meta, .muted {{ color: #667085; font-size: 14px; }}
  .card {{ background: #fff; border: 1px solid #e4e7ec; border-radius: 12px; padding: 18px 20px; margin: 16px 0; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 16px 0; }}
  .stat {{ background: #fff; border: 1px solid #e4e7ec; border-radius: 12px; padding: 14px 16px; }}
  .stat span {{ display: block; color: #667085; font-size: 13px; }}
  .stat strong {{ display: block; font-size: 26px; margin-top: 4px; }}
  .svg-title {{ font-size: 15px; font-weight: 600; fill: #1c2430; }}
  .svg-label {{ font-size: 12px; fill: #344054; }}
  .svg-label.small {{ font-size: 10px; }}
  .svg-value {{ font-size: 12px; fill: #344054; }}
  .svg-value.small {{ font-size: 10px; }}
  .svg-axis {{ font-size: 10px; fill: #667085; }}
  .svg-axis-line {{ stroke: #d0d5dd; stroke-width: 1; }}
  .table-scroll {{ overflow-x: auto; }}
  .heatmap {{ border-collapse: collapse; font-size: 12px; min-width: 720px; }}
  .heatmap th, .heatmap td {{ border: 1px solid #e4e7ec; padding: 4px 5px; text-align: center; min-width: 24px; }}
  .heatmap thead th {{ background: #f2f4f7; }}
  .heatmap tbody th {{ background: #f2f4f7; padding-right: 8px; }}
  code {{ background: #f2f4f7; padding: 1px 5px; border-radius: 4px; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #101418; color: #e6e9f2; }}
    .card, .stat {{ background: #171c22; border-color: #2a323d; }}
    .meta, .muted, .stat span {{ color: #98a2b3; }}
    .svg-title {{ fill: #e6e9f2; }}
    .svg-label, .svg-value {{ fill: #cbd5e1; }}
    .svg-axis {{ fill: #98a2b3; }}
    .svg-axis-line {{ stroke: #3a4452; }}
    .heatmap th, .heatmap td {{ border-color: #2a323d; }}
    .heatmap thead th, .heatmap tbody th {{ background: #202831; color: #e6e9f2; }}
    code {{ background: #202831; }}
  }}
</style>
</head>
<body>
<main>
  <h1>SSH Login Report</h1>
  <p class="meta">Source: <code>{escape(source_name)}</code> &nbsp;|&nbsp; Generated: {escape(generated_at)}</p>
  {body}
</main>
</body>
</html>
"""


def export_tensorboard(directory, stats):
    """Optionally export scalar summaries to TensorBoard (requires PyTorch)."""
    try:
        from torch.utils.tensorboard import SummaryWriter
    except Exception as exc:
        print(
            f"Warning: skipping TensorBoard export (PyTorch not available: {exc}).",
            file=sys.stderr,
        )
        return False

    writer = SummaryWriter(log_dir=str(directory))
    try:
        writer.add_scalar("SSH/TotalAccepted", stats["total_accepted"], 0)
        for hour, count in enumerate(stats["_by_hour_list"]):
            writer.add_scalar("SSH/ByHour", count, hour)
        for index, count in enumerate(stats["_by_weekday_list"]):
            writer.add_scalar("SSH/ByWeekday", count, index)
        for user, count in stats["by_user"].items():
            safe_user = str(user).replace("/", "_")
            writer.add_scalar(f"SSH/User/{safe_user}", count, 0)
        if stats["by_day"]:
            first_day = date.fromisoformat(next(iter(stats["by_day"])))
            for day, count in stats["by_day"].items():
                step = (date.fromisoformat(day) - first_day).days
                writer.add_scalar("SSH/ByDay", count, step)
    finally:
        writer.close()
    print(f"TensorBoard summaries written to: {directory}")
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Build a dependency-free SSH login report (HTML, Markdown, JSON)."
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="auth_log_compressed.json.gz",
        help="Parsed events file (.json or .json.gz), default: auth_log_compressed.json.gz",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default="ssh_login_report",
        help="Directory for generated files (default: ssh_login_report).",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=20,
        help="Number of users and IPs shown in charts (default: 20).",
    )
    parser.add_argument(
        "--tensorboard",
        metavar="DIR",
        help="Also export scalar summaries to this TensorBoard log directory (requires PyTorch).",
    )
    args = parser.parse_args()
    if args.top < 1:
        parser.error("--top must be >= 1")

    try:
        events = load_events(args.input)
    except FileNotFoundError:
        print(f"Error: input file not found: {args.input}", file=sys.stderr)
        return 1
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: cannot read {args.input}: {exc}", file=sys.stderr)
        return 1

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stats = build_stats(events, args.top)

    public_stats = {key: value for key, value in stats.items() if not key.startswith("_")}
    public_stats["source"] = str(args.input)
    public_stats["generated_at"] = generated_at
    (output_dir / "ssh_login_summary.json").write_text(
        json.dumps(public_stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "ssh_login_report.md").write_text(
        build_markdown(stats, args.input, generated_at), encoding="utf-8"
    )
    (output_dir / "ssh_login_report.html").write_text(
        build_html(stats, args.input, generated_at), encoding="utf-8"
    )

    if stats["total_accepted"] == 0:
        print("No accepted login events found. Empty report generated.")
    else:
        print(
            f"Accepted logins: {stats['total_accepted']} | users: {stats['unique_users']} | "
            f"IPs: {stats['unique_ips']}"
        )
    print(f"Report written to: {output_dir}")

    if args.tensorboard:
        export_tensorboard(args.tensorboard, stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
