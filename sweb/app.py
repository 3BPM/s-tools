#!/usr/bin/env python3
"""SWeb - a lightweight local dashboard with an optional LLM agent.

Modes:
  - local (default): no API key needed; shows CPU/RAM/disk/GPU status and
    answers built-in commands such as "status", "files" and "time".
  - api: enabled by an OpenAI-compatible API key; adds tool calling for
    system status, directory listing, reading files and optionally running
    shell commands.

Environment variables:
  AGENT_API_KEY / DEEPSEEK_API_KEY / OPENAI_API_KEY   enable API mode
  AGENT_BASE_URL     API base URL (default: inferred from key/provider)
  AGENT_MODEL        model name (default: inferred from base URL)
  AGENT_WORKDIR      directory exposed to file tools (default: current dir)
  AGENT_HOST         bind address (default: 127.0.0.1)
  AGENT_PORT         listen port (default: 5000)
  AGENT_ALLOW_COMMANDS=1   allow the run_command tool (default: disabled)
  AGENT_ALLOW_ANY_PATH=1   allow file tools outside workdir and HOME
"""

import json
import os
import platform
import re
import socket
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import psutil
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

HOME = Path.home()
WORKDIR = Path(os.environ.get("AGENT_WORKDIR", os.getcwd())).resolve()


def resolve_config():
    deepseek_key = os.environ.get("DEEPSEEK_API_KEY")
    api_key = (
        os.environ.get("AGENT_API_KEY")
        or deepseek_key
        or os.environ.get("OPENAI_API_KEY")
    )
    base_url = os.environ.get("AGENT_BASE_URL")
    if not base_url:
        base_url = "https://api.deepseek.com/v1" if deepseek_key else "https://api.openai.com/v1"
    base_url = base_url.rstrip("/")
    model = os.environ.get("AGENT_MODEL")
    if not model:
        model = "deepseek-chat" if "deepseek" in base_url else "gpt-4o-mini"
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "mode": "api" if api_key else "local",
        "allow_commands": os.environ.get("AGENT_ALLOW_COMMANDS") == "1",
        "allow_any_path": os.environ.get("AGENT_ALLOW_ANY_PATH") == "1",
    }


def gpu_info():
    """Return GPU summary from nvidia-smi, or an empty list if unavailable."""
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        ).stdout
    except Exception:
        return []

    gpus = []
    for line in output.strip().splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 5:
            gpus.append(
                {
                    "index": parts[0],
                    "name": parts[1],
                    "memory_used": parts[2],
                    "memory_total": parts[3],
                    "utilization": parts[4],
                }
            )
    return gpus


def system_status():
    try:
        cpu = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage(str(WORKDIR))
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
    except Exception as exc:
        return {"error": str(exc)}
    return {
        "cpu_percent": round(cpu, 1),
        "memory_percent": memory.percent,
        "memory_used_gb": round(memory.used / 1024**3, 1),
        "memory_total_gb": round(memory.total / 1024**3, 1),
        "disk_percent": disk.percent,
        "disk_used_gb": round(disk.used / 1024**3, 1),
        "disk_total_gb": round(disk.total / 1024**3, 1),
        "load": [round(value, 2) for value in load],
        "hostname": socket.gethostname(),
        "platform": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "cwd": str(WORKDIR),
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "gpu": gpu_info(),
    }


def format_status(status):
    if "error" in status:
        return f"Cannot read system status: {status['error']}"
    gpu_text = "no NVIDIA GPU detected"
    if status["gpu"]:
        gpu_text = "; ".join(
            f"GPU{g['index']} {g['name']} {g['memory_used']}/{g['memory_total']}MB "
            f"util {g['utilization']}%"
            for g in status["gpu"]
        )
    return "\n".join(
        [
            f"Host: {status['hostname']} ({status['platform']}, Python {status['python']})",
            f"CPU: {status['cpu_percent']}%  load: {status['load']}",
            f"Memory: {status['memory_percent']}% ({status['memory_used_gb']}/{status['memory_total_gb']} GB)",
            f"Disk: {status['disk_percent']}% ({status['disk_used_gb']}/{status['disk_total_gb']} GB)",
            f"GPU: {gpu_text}",
            f"Workdir: {status['cwd']}",
            f"Time: {status['time']}",
        ]
    )


def local_reply(text):
    """Reply used when no API key is configured. Returns (reply, tools_used)."""
    t = text.strip().lower()
    if not t:
        return "Say something first.", []
    if any(key in t for key in ("help", "帮助", "what can", "能做什么", "功能")):
        return (
            "Local demo mode is active (no API key configured). Available commands:\n"
            "- status  -> CPU, memory, disk and GPU usage\n"
            "- files   -> list files in the working directory\n"
            "- time    -> show current time\n"
            "- hello   -> greeting\n"
            "Any other text is echoed back to demonstrate the chat flow.\n\n"
            "To enable the LLM agent, set AGENT_API_KEY (or DEEPSEEK_API_KEY /\n"
            "OPENAI_API_KEY), optionally AGENT_BASE_URL and AGENT_MODEL, then restart.",
            [],
        )
    if any(key in t for key in ("status", "状态", "cpu", "memory", "内存", "disk", "磁盘", "gpu", "负载", "load")):
        return format_status(system_status()), ["get_system_status"]
    if any(key in t for key in ("files", "file", "directory", "folder", "文件", "目录")) or re.search(r"\bls\b", t):
        try:
            entries = sorted(os.listdir(WORKDIR))
        except Exception as exc:
            return f"Failed to list directory: {exc}", ["list_directory"]
        if not entries:
            return f"{WORKDIR} is empty.", ["list_directory"]
        shown = entries[:50]
        suffix = f"\n... {len(entries)} entries total; showing first 50" if len(entries) > 50 else ""
        return f"Working directory {WORKDIR}:\n" + "\n".join(shown) + suffix, ["list_directory"]
    if any(key in t for key in ("time", "date", "时间", "日期")):
        return f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", []
    if t in ("你好", "hi", "hello", "hey") or t.startswith("hello "):
        return "Hello! This is SWeb in local demo mode. Type 'help' to see commands.", []
    return (
        f"(local demo mode) Received: {text}\n"
        "No API key is configured, so only built-in commands are available. "
        "Type 'help' for the list.",
        [],
    )


def safe_path(path_str):
    raw = str(path_str or ".")
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        path = WORKDIR / path
    path = path.resolve()
    if not resolve_config()["allow_any_path"]:
        allowed = [WORKDIR, HOME]
        if not any(path == base or str(path).startswith(str(base) + os.sep) for base in allowed):
            raise ValueError(f"Path is outside the allowed directories: {path}")
    return path


def tool_get_system_status(args):
    return system_status()


def tool_list_directory(args):
    path = safe_path(args.get("path", "."))
    if not path.is_dir():
        return {"error": f"Not a directory: {path}"}
    entries = []
    for name in sorted(os.listdir(path)):
        full = path / name
        try:
            entries.append(
                {"name": name, "type": "dir" if full.is_dir() else "file", "size": full.stat().st_size}
            )
        except OSError:
            entries.append({"name": name, "type": "unknown", "size": None})
    return {"path": str(path), "count": len(entries), "entries": entries[:200]}


def tool_read_file(args):
    path = safe_path(args.get("path", ""))
    try:
        max_bytes = int(args.get("max_bytes") or 4000)
    except (TypeError, ValueError):
        max_bytes = 4000
    max_bytes = max(100, min(max_bytes, 20000))
    if not path.is_file():
        return {"error": f"Not a file: {path}"}
    try:
        data = path.read_bytes()[:max_bytes]
        return {"path": str(path), "content": data.decode("utf-8", errors="replace")}
    except Exception as exc:
        return {"error": str(exc)}


def tool_run_command(args):
    command = str(args.get("command") or "").strip()
    if not command:
        return {"error": "command is empty"}
    try:
        timeout = max(1, min(int(args.get("timeout") or 15), 60))
    except (TypeError, ValueError):
        timeout = 15
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=str(WORKDIR),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = (result.stdout or "") + (result.stderr or "")
        return {"exit_code": result.returncode, "output": output[:8000]}
    except subprocess.TimeoutExpired:
        return {"error": f"command timed out after {timeout}s"}
    except Exception as exc:
        return {"error": str(exc)}


TOOL_HANDLERS = {
    "get_system_status": tool_get_system_status,
    "list_directory": tool_list_directory,
    "read_file": tool_read_file,
    "run_command": tool_run_command,
}


def build_tools(allow_commands):
    tools = [
        {
            "type": "function",
            "function": {
                "name": "get_system_status",
                "description": "Get CPU, memory, disk, GPU, host and time information.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_directory",
                "description": "List files and subdirectories in a directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Directory path; defaults to the working directory."}
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a text file, truncated to max_bytes.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path."},
                        "max_bytes": {"type": "integer", "description": "Maximum bytes to read."},
                    },
                    "required": ["path"],
                },
            },
        },
    ]
    if allow_commands:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": "Run a shell command in the working directory and return its output.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string", "description": "Shell command to run."},
                            "timeout": {"type": "integer", "description": "Timeout in seconds (1-60)."},
                        },
                        "required": ["command"],
                    },
                },
            }
        )
    return tools


SYSTEM_PROMPT = """You are SWeb, an operations assistant running on the user's machine.
Working directory: {cwd}
Host: {hostname} ({platform})
You can inspect system status, list directories and read text files{extra}.
Use tools when real data is needed; do not invent system information.
Be concise and answer in the user's language."""


def call_llm(config, messages, tools):
    payload = {"model": config["model"], "messages": messages}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        config["base_url"] + "/chat/completions",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))


def api_reply(config, history):
    status = system_status()
    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT.format(
                cwd=WORKDIR,
                hostname=status.get("hostname", socket.gethostname()),
                platform=status.get("platform", platform.platform()),
                extra=" and run shell commands" if config["allow_commands"] else "",
            ),
        }
    ]
    messages.extend(history)
    tools = build_tools(config["allow_commands"])
    allowed_names = {tool["function"]["name"] for tool in tools}
    used = []

    for _ in range(5):
        try:
            response = call_llm(config, messages, tools)
        except urllib.error.HTTPError as exc:
            if tools and exc.code == 400:
                # Some OpenAI-compatible servers reject the tools parameter.
                tools = None
                allowed_names = set()
                response = call_llm(config, messages, None)
            else:
                body = exc.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError(f"HTTP {exc.code}: {body}") from exc

        choices = response.get("choices") or []
        if not choices:
            raise RuntimeError(f"Unexpected API response: {json.dumps(response, ensure_ascii=False)[:500]}")
        message = choices[0].get("message") or {}
        tool_calls = message.get("tool_calls")
        if not tool_calls:
            return (message.get("content") or "").strip(), used

        messages.append(message)
        for call in tool_calls:
            function = call.get("function") or {}
            name = function.get("name")
            raw_args = function.get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
                if not isinstance(args, dict):
                    args = {}
            except Exception:
                args = {}
            handler = TOOL_HANDLERS.get(name) if name in allowed_names else None
            if handler is None:
                result = {"error": f"Tool not available: {name}"}
            else:
                try:
                    result = handler(args)
                except Exception as exc:
                    result = {"error": str(exc)}
                used.append(name)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": json.dumps(result, ensure_ascii=False)[:8000],
                }
            )
    return "(stopped: too many tool call rounds)", used


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/info")
def api_info():
    cfg = resolve_config()
    return jsonify(
        {
            "mode": cfg["mode"],
            "model": cfg["model"] if cfg["mode"] == "api" else None,
            "allow_commands": cfg["allow_commands"],
            "system": system_status(),
            "capabilities": [
                "View CPU / memory / disk / GPU status",
                "List the working directory and read text files",
                "Chat with an LLM in API mode (optional shell command tool)",
            ],
        }
    )


@app.post("/api/chat")
def api_chat():
    body = request.get_json(silent=True) or {}
    raw = body.get("messages")
    history = []
    if isinstance(raw, list):
        for item in raw[-20:]:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str):
                history.append({"role": role, "content": content[:8000]})
    user_text = next(
        (m["content"] for m in reversed(history) if m["role"] == "user"), ""
    ).strip()
    if not user_text:
        return jsonify({"error": "missing user message"}), 400

    cfg = resolve_config()
    if cfg["mode"] == "local":
        reply, used = local_reply(user_text)
        return jsonify({"mode": "local", "reply": reply, "tools_used": used})

    try:
        reply, used = api_reply(cfg, history)
        return jsonify({"mode": "api", "reply": reply, "tools_used": used})
    except Exception as exc:
        fallback, _ = local_reply(user_text)
        return jsonify(
            {
                "mode": "api",
                "reply": f"API call failed: {exc}\n\nFallback to local result:/n{fallback}",
                "tools_used": [],
                "error": str(exc),
            }
        )


@app.get("/health")
def health():
    return jsonify({"ok": True, "mode": resolve_config()["mode"]})


if __name__ == "__main__":
    host = os.environ.get("AGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("AGENT_PORT", "5000"))
    app.run(host=host, port=port, debug=False)
