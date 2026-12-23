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

import hashlib
import json
import os
import platform
import re
import shutil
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
CONFIG_FILE = Path(
    os.environ.get("SWEB_CONFIG", str(HOME / ".config" / "sweb" / "config.json"))
).expanduser()


def load_saved_config():
    """Load UI-saved settings from CONFIG_FILE; missing/corrupt file -> {}."""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config_file(data):
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(CONFIG_FILE.suffix + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(str(tmp), str(CONFIG_FILE))
    try:
        os.chmod(str(CONFIG_FILE), 0o600)
    except OSError:
        pass


def normalize_base_url(url):
    url = str(url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")].rstrip("/")
    return url


def mask_key(key):
    if not key:
        return ""
    if len(key) <= 8:
        return key[:2] + "****"
    return key[:4] + "****" + key[-4:]


def resolve_config():
    saved = load_saved_config()
    deepseek_key = os.environ.get("DEEPSEEK_API_KEY")
    env_key = (
        os.environ.get("AGENT_API_KEY")
        or deepseek_key
        or os.environ.get("OPENAI_API_KEY")
    )
    if "api_key" in saved:
        api_key = str(saved.get("api_key") or "").strip()
    else:
        api_key = (env_key or "").strip()

    base_url = normalize_base_url(saved.get("base_url") or os.environ.get("AGENT_BASE_URL"))
    if not base_url:
        base_url = (
            "https://api.deepseek.com/v1"
            if (deepseek_key or "deepseek" in api_key.lower())
            else "https://api.openai.com/v1"
        )
    model = saved.get("model") or os.environ.get("AGENT_MODEL")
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


def public_config(cfg):
    """Config safe to send to the browser: never includes the raw API key."""
    return {
        "mode": cfg["mode"],
        "model": cfg["model"],
        "base_url": cfg["base_url"],
        "has_api_key": bool(cfg["api_key"]),
        "api_key_masked": mask_key(cfg["api_key"]),
        "allow_commands": cfg["allow_commands"],
        "allow_any_path": cfg["allow_any_path"],
        "config_file": str(CONFIG_FILE),
    }


def extract_model_ids(payload):
    items = []
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            items = payload["data"]
        elif isinstance(payload.get("models"), list):
            items = payload["models"]
    elif isinstance(payload, list):
        items = payload
    ids = []
    for item in items:
        if isinstance(item, str):
            mid = item
        elif isinstance(item, dict):
            mid = item.get("id") or item.get("name") or item.get("model")
        else:
            mid = None
        if mid and str(mid) not in ids:
            ids.append(str(mid))
    return sorted(ids, key=str.lower)


def fetch_models(base_url, api_key):
    """Query an OpenAI-compatible /models endpoint and return (used_base, ids)."""
    base = normalize_base_url(base_url)
    if not re.match(r"^https?://", base, re.I):
        raise ValueError("Base URL must start with http:// or https://")
    candidates = [base]
    if not base.endswith("/v1"):
        candidates.append(base + "/v1")
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    errors = []
    for cand in candidates:
        req = urllib.request.Request(cand + "/models", headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            errors.append(f"{cand}/models -> HTTP {exc.code}: {body}")
            if exc.code in (401, 403):
                break
            continue
        except Exception as exc:
            errors.append(f"{cand}/models -> {exc}")
            continue
        models = extract_model_ids(payload)
        if models:
            return cand, models
        errors.append(
            f"{cand}/models -> unexpected response: "
            + json.dumps(payload, ensure_ascii=False)[:200]
        )
    raise RuntimeError("; ".join(errors) or "No models found")


# ---- Agent Skills management ----
TOOLKIT_DIR = Path(__file__).resolve().parent.parent
MANAGED_SKILLS_DIR = CONFIG_FILE.parent / "skills"
SKILL_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_SKILL_BYTES = 200_000


def skill_roots():
    """Return [(root_dir, source_label, editable)] scanned for */SKILL.md."""
    roots = [
        (MANAGED_SKILLS_DIR, "managed", True),
        (HOME / ".claude" / "skills", "claude", False),
        (HOME / ".agents" / "skills", "agents", False),
        (HOME / ".codex" / "skills", "codex", False),
        (HOME / "skills", "user", False),
        (TOOLKIT_DIR, "toolkit", False),
    ]
    extra = os.environ.get("SWEB_SKILL_DIRS", "")
    for item in extra.split(":"):
        if item.strip():
            roots.append((Path(item.strip()).expanduser(), "extra", False))
    seen = set()
    result = []
    for root, source, editable in roots:
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        result.append((root, source, editable))
    return result


def parse_skill_text(raw, fallback_name=""):
    meta = {}
    body = raw
    if raw.startswith("---"):
        lines = raw.splitlines()
        end = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end = idx
                break
        if end is not None:
            for line in lines[1:end]:
                if ":" in line and not line.lstrip().startswith("#"):
                    key, value = line.split(":", 1)
                    meta[key.strip().lower()] = value.strip().strip('"').strip("'")
            body = "\n".join(lines[end + 1:]).lstrip("\n")
    name = (meta.get("name") or fallback_name or "unnamed").strip()
    description = (meta.get("description") or "").strip()
    return name, description, body, meta


def skill_id_for(path):
    return hashlib.sha1(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:12]


def discover_skills(include_body=False):
    saved = load_saved_config()
    disabled = set(saved.get("disabled_skills") or [])
    skills = []
    seen = set()
    for root, source, editable in skill_roots():
        if not root.is_dir():
            continue
        candidates = []
        direct = root / "SKILL.md"
        if direct.is_file():
            candidates.append((root.name, direct))
        try:
            children = sorted(root.iterdir())
        except OSError:
            children = []
        for child in children:
            if child.is_dir() and (child / "SKILL.md").is_file():
                candidates.append((child.name, child / "SKILL.md"))
        for slug, skill_path in candidates:
            try:
                resolved = skill_path.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                raw = resolved.read_text(encoding="utf-8", errors="replace")
                stat = resolved.stat()
            except OSError:
                continue
            name, description, body, meta = parse_skill_text(raw, slug)
            sid = skill_id_for(resolved)
            item = {
                "id": sid,
                "name": name,
                "slug": slug,
                "description": description,
                "path": str(resolved),
                "dir": str(resolved.parent),
                "source": source,
                "editable": bool(editable),
                "enabled": sid not in disabled,
                "size": stat.st_size,
                "updated_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
            if include_body:
                item["content"] = raw
                item["body"] = body
            skills.append(item)
    skills.sort(key=lambda s: (s["name"].lower(), s["path"]))
    return skills


def find_skill(sid, include_body=False):
    for skill in discover_skills(include_body=include_body):
        if skill["id"] == sid:
            return skill
    return None


def clean_meta_line(value, limit=500):
    return " ".join(str(value or "").split())[:limit]


def write_skill_file(path, name, description, content):
    content = str(content or "").replace("\r\n", "\n").strip()
    if len(content.encode("utf-8")) > MAX_SKILL_BYTES:
        raise ValueError("Skill instructions are too large (max 200 KB)")
    front = (
        "---\n"
        f"name: {json.dumps(clean_meta_line(name, 120), ensure_ascii=False)}\n"
        f"description: {json.dumps(clean_meta_line(description), ensure_ascii=False)}\n"
        "---\n\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(front + content + "\n", encoding="utf-8")


def set_skill_enabled(sid, enabled):
    saved = load_saved_config()
    disabled = set(saved.get("disabled_skills") or [])
    if enabled:
        disabled.discard(sid)
    else:
        disabled.add(sid)
    saved["disabled_skills"] = sorted(disabled)
    save_config_file(saved)


def skill_slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    slug = slug[:48].strip("-")
    return slug or "skill-" + datetime.now().strftime("%Y%m%d%H%M%S")


def public_skill_summary(skill):
    return {k: skill[k] for k in ("id", "name", "slug", "description", "path", "source", "editable", "enabled", "size", "updated_at")}


def amd_gpu_info():
    """Return AMD GPU summary from /sys/class/drm (works without ROCm)."""
    known_names = {
        "0x66a1": "AMD MI50 / Radeon Pro VII (gfx906)",
        "0x66af": "AMD Radeon VII (gfx906)",
        "0x738c": "AMD Instinct MI100 (gfx908)",
        "0x740f": "AMD Instinct MI210 (gfx90a)",
    }
    gpus = []
    index = 0
    try:
        cards = sorted(Path("/sys/class/drm").glob("card[0-9]*"))
    except OSError:
        cards = []
    for card in cards:
        if "-" in card.name:
            continue
        dev = card / "device"
        try:
            vendor = (dev / "vendor").read_text().strip().lower()
        except OSError:
            continue
        if vendor != "0x1002":
            continue

        def read_int(name):
            try:
                return int((dev / name).read_text().strip())
            except (OSError, ValueError):
                return None

        total = read_int("mem_info_vram_total") or 0
        used = read_int("mem_info_vram_used") or 0
        busy = read_int("gpu_busy_percent")
        try:
            device_id = (dev / "device").read_text().strip()
        except OSError:
            device_id = ""
        name = known_names.get(device_id.lower(), f"AMD GPU ({device_id or 'unknown'})")
        gpus.append(
            {
                "index": str(index),
                "name": name,
                "memory_used": str(used // (1024 * 1024)),
                "memory_total": str(total // (1024 * 1024)),
                "utilization": str(busy) if busy is not None else "0",
                "vendor": "amd",
            }
        )
        index += 1
    return gpus


def gpu_info():
    """Return GPU summary from nvidia-smi, falling back to AMD sysfs."""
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
        return amd_gpu_info()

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
    return gpus or amd_gpu_info()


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
    gpu_text = "no GPU detected (NVIDIA or AMD)"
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
            "To enable the LLM agent, open Settings in the top-right corner and\n"
            "enter the API key, base URL and model. Changes apply immediately.",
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
    if any(key in t for key in ("skills", "skill", "技能")):
        skills = discover_skills()
        if not skills:
            return "No Agent Skills installed yet. Open the Skills tab to create one.", ["list_skills"]
        lines = []
        for skill in skills:
            state = "enabled" if skill["enabled"] else "disabled"
            lines.append(f"- {skill['name']} [{state}, {skill['source']}] {skill['description']}")
        return "Agent Skills:\n" + "\n".join(lines), ["list_skills"]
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


def tool_read_skill(args):
    name = str(args.get("name") or args.get("id") or args.get("slug") or "").strip()
    if not name:
        return {"error": "skill name is required"}
    for skill in discover_skills(include_body=True):
        if name in (skill["name"], skill["slug"], skill["id"]) or name.lower() == skill["name"].lower():
            if not skill["enabled"]:
                return {"error": f"Skill is disabled: {skill['name']}"}
            return {
                "name": skill["name"],
                "description": skill["description"],
                "path": skill["path"],
                "content": skill["content"][:16000],
            }
    return {"error": f"Skill not found: {name}"}


TOOL_HANDLERS = {
    "get_system_status": tool_get_system_status,
    "list_directory": tool_list_directory,
    "read_file": tool_read_file,
    "read_skill": tool_read_skill,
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
        {
            "type": "function",
            "function": {
                "name": "read_skill",
                "description": "Load the full SKILL.md instructions of an enabled Agent Skill by its name.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Skill name (or slug)."}
                    },
                    "required": ["name"],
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


def enabled_skills_prompt():
    skills = [s for s in discover_skills() if s["enabled"]]
    if not skills:
        return ""
    lines = [
        "",
        "",
        "Enabled Agent Skills (call read_skill with the skill name to load its full SKILL.md instructions before using it):",
    ]
    for skill in skills:
        lines.append(f"- {skill['name']}: {skill['description'][:400]}")
    return "\n".join(lines)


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
            ) + enabled_skills_prompt(),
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
                "Manage Agent Skills (SKILL.md) from the Skills tab",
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
                "reply": f"API call failed: {exc}\n\nFallback to local result:\n{fallback}",
                "tools_used": [],
                "error": str(exc),
            }
        )


@app.get("/api/config")
def api_get_config():
    return jsonify(public_config(resolve_config()))


@app.post("/api/config")
def api_set_config():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "invalid JSON body"}), 400
    saved = load_saved_config()
    if body.get("clear_api_key"):
        saved["api_key"] = ""
    elif "api_key" in body and str(body.get("api_key") or "").strip():
        # Blank api_key means "keep the existing saved key".
        saved["api_key"] = str(body["api_key"]).strip()
    if "base_url" in body:
        base_url = normalize_base_url(body.get("base_url"))
        if base_url and not re.match(r"^https?://", base_url, re.I):
            return jsonify({"error": "Base URL must start with http:// or https://"}), 400
        saved["base_url"] = base_url
    if "model" in body:
        saved["model"] = str(body.get("model") or "").strip()
    try:
        save_config_file(saved)
    except OSError as exc:
        return jsonify({"error": f"Failed to save config: {exc}"}), 500
    result = public_config(resolve_config())
    result["ok"] = True
    return jsonify(result)


@app.post("/api/models")
def api_models():
    body = request.get_json(silent=True) or {}
    cfg = resolve_config()
    base_url = normalize_base_url(body.get("base_url") or cfg["base_url"])
    api_key = str(body.get("api_key") or "").strip() or cfg["api_key"]
    if not base_url:
        return jsonify({"error": "Base URL is required"}), 400
    try:
        used_base, models = fetch_models(base_url, api_key)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"ok": True, "base_url": used_base, "models": models})


@app.get("/api/skills")
def api_list_skills():
    return jsonify(
        {
            "skills": [public_skill_summary(s) for s in discover_skills()],
            "managed_dir": str(MANAGED_SKILLS_DIR),
            "roots": [str(root) for root, _, _ in skill_roots()],
        }
    )


@app.get("/api/skills/<sid>")
def api_get_skill(sid):
    skill = find_skill(sid, include_body=True)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    return jsonify(skill)


@app.post("/api/skills")
def api_create_skill():
    body = request.get_json(silent=True) or {}
    name = clean_meta_line(body.get("name"), 120)
    if not name:
        return jsonify({"error": "Skill name is required"}), 400
    slug = str(body.get("slug") or "").strip().lower() or skill_slugify(name)
    if not SKILL_SLUG_RE.match(slug):
        return jsonify({"error": "Slug must match [a-z0-9][a-z0-9_-]{0,63}"}), 400
    target = MANAGED_SKILLS_DIR / slug / "SKILL.md"
    if target.exists():
        return jsonify({"error": f"Skill slug already exists: {slug}"}), 409
    try:
        write_skill_file(target, name, body.get("description", ""), body.get("content", ""))
    except (OSError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    skill = find_skill(skill_id_for(target))
    return jsonify({"ok": True, "skill": skill}), 201


@app.put("/api/skills/<sid>")
def api_update_skill(sid):
    skill = find_skill(sid, include_body=True)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    if not skill["editable"]:
        return jsonify({"error": "This skill is read-only (only skills in the managed directory are editable)"}), 403
    body = request.get_json(silent=True) or {}
    name = clean_meta_line(body.get("name", skill["name"]), 120)
    if not name:
        return jsonify({"error": "Skill name is required"}), 400
    description = body.get("description", skill["description"])
    content = body.get("content", skill["body"])
    try:
        write_skill_file(Path(skill["path"]), name, description, content)
    except (OSError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "skill": find_skill(sid, include_body=True)})


@app.delete("/api/skills/<sid>")
def api_delete_skill(sid):
    skill = find_skill(sid)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    if not skill["editable"]:
        return jsonify({"error": "This skill is read-only and cannot be deleted here"}), 403
    skill_dir = Path(skill["dir"]).resolve()
    managed_root = MANAGED_SKILLS_DIR.resolve()
    try:
        skill_dir.relative_to(managed_root)
    except ValueError:
        return jsonify({"error": "Refusing to delete outside the managed skills directory"}), 403
    if skill_dir == managed_root:
        return jsonify({"error": "Refusing to delete the managed skills root"}), 403
    try:
        shutil.rmtree(skill_dir)
    except OSError as exc:
        return jsonify({"error": str(exc)}), 500
    saved = load_saved_config()
    disabled = set(saved.get("disabled_skills") or [])
    if sid in disabled:
        disabled.discard(sid)
        saved["disabled_skills"] = sorted(disabled)
        save_config_file(saved)
    return jsonify({"ok": True})


@app.post("/api/skills/<sid>/toggle")
def api_toggle_skill(sid):
    skill = find_skill(sid)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    body = request.get_json(silent=True) or {}
    enabled = bool(body.get("enabled")) if "enabled" in body else not skill["enabled"]
    set_skill_enabled(sid, enabled)
    updated = find_skill(sid)
    return jsonify({"ok": True, "skill": public_skill_summary(updated)})


@app.get("/health")
def health():
    return jsonify({"ok": True, "mode": resolve_config()["mode"]})


if __name__ == "__main__":
    host = os.environ.get("AGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("AGENT_PORT", "5000"))
    app.run(host=host, port=port, debug=False)
