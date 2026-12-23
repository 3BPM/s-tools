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

import base64
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

import psutil
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

HOME = Path.home().resolve()
WORKDIR = Path(os.environ.get("AGENT_WORKDIR") or str(HOME)).expanduser().resolve()
CONFIG_FILE = Path(
    os.environ.get("SWEB_CONFIG", str(HOME / ".config" / "sweb" / "config.json"))
).expanduser()
SECRETS_FILE = CONFIG_FILE.parent / "secrets.json"
MASTER_KEY_FILE = CONFIG_FILE.parent / ".master.key"
TRACE_FILE = CONFIG_FILE.parent / "traces.json"
HISTORY_FILE = CONFIG_FILE.parent / "history.jsonl"
MAX_HISTORY = 1500

# ---- Privileged access / sudo-gated permissions ----
AUTH_LOCK = threading.Lock()
AUTH_STATE = {"unlocked_until": 0.0, "password": None, "sudo_user": "root", "permanent": False}
PERMANENT_SECONDS = 10 * 365 * 24 * 3600
PERMISSION_KEYS = ("ssh_logs", "run_command", "any_path")
DEFAULT_PERMISSIONS = {"ssh_logs": False, "run_command": False, "any_path": False}
SSH_LOG_PATHS = (
    "/var/log/auth.log",
    "/var/log/auth.log.1",
    "/var/log/secure",
    "/var/log/secure.1",
)
SUDO_USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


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


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text):
    return base64.urlsafe_b64decode(str(text) + "=" * (-len(str(text)) % 4))


def _master_key_bytes():
    """Load (or create) a random 32-byte local key stored with 0600 permissions."""
    try:
        raw = MASTER_KEY_FILE.read_bytes()
        if len(raw) >= 32:
            return raw[:32]
    except OSError:
        pass
    MASTER_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    try:
        fd = os.open(str(MASTER_KEY_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
    except FileExistsError:
        raw = MASTER_KEY_FILE.read_bytes()
        return raw[:32]
    try:
        os.chmod(str(MASTER_KEY_FILE), 0o600)
    except OSError:
        pass
    return key


def _auth_subkeys(master, salt):
    enc_key = hmac.new(master, b"sweb-enc-v1" + salt, hashlib.sha256).digest()
    mac_key = hmac.new(master, b"sweb-mac-v1" + salt, hashlib.sha256).digest()
    return enc_key, mac_key


def _xor_keystream(key, nonce, length):
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(key, nonce + struct.pack(">I", counter), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext):
    """Encrypt a secret at rest using HMAC-SHA256 stream + encrypt-then-MAC."""
    data = str(plaintext).encode("utf-8")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _auth_subkeys(_master_key_bytes(), salt)
    stream = _xor_keystream(enc_key, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, b"sweb-secret-v1" + salt + nonce + cipher, hashlib.sha256).digest()
    return {
        "v": 1,
        "salt": _b64e(salt),
        "nonce": _b64e(nonce),
        "ciphertext": _b64e(cipher),
        "tag": _b64e(tag),
    }


def decrypt_secret(blob):
    if not isinstance(blob, dict) or blob.get("v") != 1:
        raise ValueError("Unsupported secret format")
    salt = _b64d(blob.get("salt", ""))
    nonce = _b64d(blob.get("nonce", ""))
    cipher = _b64d(blob.get("ciphertext", ""))
    tag = _b64d(blob.get("tag", ""))
    enc_key, mac_key = _auth_subkeys(_master_key_bytes(), salt)
    expected = hmac.new(mac_key, b"sweb-secret-v1" + salt + nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, tag):
        raise ValueError("Secret authentication failed (wrong master key or corrupted file)")
    stream = _xor_keystream(enc_key, nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8", errors="strict")


def load_secrets_file():
    try:
        with open(SECRETS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_secrets_file(data):
    SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRETS_FILE.with_suffix(SECRETS_FILE.suffix + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(str(tmp), str(SECRETS_FILE))
    try:
        os.chmod(str(SECRETS_FILE), 0o600)
    except OSError:
        pass


def normalize_permissions(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {key: bool(raw.get(key)) for key in PERMISSION_KEYS}


def saved_unlock_minutes(saved):
    try:
        minutes = int(saved.get("unlock_minutes") or 30)
    except (TypeError, ValueError):
        minutes = 30
    return max(1, min(minutes, 1440))


def saved_unlock_permanent(saved):
    return bool(saved.get("unlock_permanent"))


def auth_remaining_seconds():
    now = time.time()
    with AUTH_LOCK:
        until = float(AUTH_STATE.get("unlocked_until") or 0)
        password = AUTH_STATE.get("password")
        permanent = bool(AUTH_STATE.get("permanent"))
    if not password:
        return 0
    if permanent:
        return PERMANENT_SECONDS
    if until <= now:
        return 0
    return max(1, int(until - now))


def auth_is_unlocked():
    return auth_remaining_seconds() > 0


def verify_sudo_credentials(sudo_user, password):
    sudo_user = str(sudo_user or "root").strip() or "root"
    if not SUDO_USER_RE.match(sudo_user):
        return False, "Invalid sudo user name"
    if not password:
        return False, "Password is required"
    sudo_bin = shutil.which("sudo")
    if not sudo_bin:
        return False, "sudo is not installed on this host"
    try:
        proc = subprocess.run(
            [sudo_bin, "-S", "-p", "", "-k", "-u", sudo_user, "/bin/true"],
            input=str(password) + "\n",
            text=True,
            capture_output=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return False, "sudo verification timed out"
    except OSError as exc:
        return False, str(exc)
    if proc.returncode == 0:
        return True, ""
    lines = [
        ln.strip()
        for ln in (proc.stderr or proc.stdout or "").splitlines()
        if ln.strip() and "Authentication required but not attempted" not in ln
    ]
    text = " ".join(lines)
    low = text.lower()
    if "authentication failed" in low or "incorrect password" in low or "sorry, try again" in low:
        return False, "Incorrect sudo password"
    if "not in the sudoers" in low or "not allowed" in low:
        return False, "This user is not allowed to run sudo"
    msg = lines[-1] if lines else f"sudo exited with status {proc.returncode}"
    return False, msg[:300]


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
    permissions = normalize_permissions(saved.get("permissions"))
    unlocked = auth_is_unlocked()
    env_allow_commands = os.environ.get("AGENT_ALLOW_COMMANDS") == "1"
    env_allow_any_path = os.environ.get("AGENT_ALLOW_ANY_PATH") == "1"
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "mode": "api" if api_key else "local",
        "allow_commands": env_allow_commands or (permissions["run_command"] and unlocked),
        "allow_any_path": env_allow_any_path or (permissions["any_path"] and unlocked),
        "ssh_logs": permissions["ssh_logs"] and unlocked,
        "permissions": permissions,
        "env_allow_commands": env_allow_commands,
        "env_allow_any_path": env_allow_any_path,
        "unlocked": unlocked,
        "unlock_remaining_sec": auth_remaining_seconds(),
        "unlock_minutes": saved_unlock_minutes(saved),
        "unlock_permanent": saved_unlock_permanent(saved),
    }


def public_config(cfg):
    """Config safe to send to the browser: never includes the raw API key or sudo password."""
    secrets_data = load_secrets_file()
    sudo_saved = secrets_data.get("sudo") if isinstance(secrets_data.get("sudo"), dict) else {}
    return {
        "mode": cfg["mode"],
        "model": cfg["model"],
        "base_url": cfg["base_url"],
        "has_api_key": bool(cfg["api_key"]),
        "api_key_masked": mask_key(cfg["api_key"]),
        "allow_commands": cfg["allow_commands"],
        "allow_any_path": cfg["allow_any_path"],
        "ssh_logs": cfg["ssh_logs"],
        "permissions": cfg["permissions"],
        "unlocked": cfg["unlocked"],
        "unlock_remaining_sec": cfg["unlock_remaining_sec"],
        "unlock_minutes": cfg["unlock_minutes"],
        "unlock_permanent": cfg["unlock_permanent"],
        "env_allow_commands": cfg["env_allow_commands"],
        "env_allow_any_path": cfg["env_allow_any_path"],
        "has_sudo_password": bool(sudo_saved.get("blob")),
        "sudo_user": sudo_saved.get("user") or "root",
        "os_user": HOME.name,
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


def skill_files_for(skill_path):
    """List the SKILL.md plus bundled scripts/references (bounded)."""
    skill_path = Path(skill_path)
    base = skill_path.parent
    files = []
    try:
        files.append(
            {
                "relative": skill_path.name,
                "path": str(skill_path),
                "size": skill_path.stat().st_size,
                "kind": "skill",
            }
        )
    except OSError:
        pass
    for sub in ("scripts", "references", "templates", "assets"):
        folder = base / sub
        if not folder.is_dir():
            continue
        try:
            candidates = sorted(folder.rglob("*"))
        except OSError:
            continue
        for p in candidates:
            if not p.is_file() or len(files) >= 45:
                continue
            if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
                continue
            try:
                rel = str(p.relative_to(base))
                size = p.stat().st_size
            except (OSError, ValueError):
                continue
            files.append({"relative": rel, "path": str(p), "size": size, "kind": sub})
    return files


def skill_tools_for(raw_text, slug=""):
    """Detect which SWeb agent tools a skill relates to."""
    text = str(raw_text or "")
    low = text.lower()
    found = []
    for name in sorted(TOOL_HANDLERS.keys()):
        if name.lower() in low and name not in found:
            found.append(name)
    hint_rules = [
        (("ssh_login_report.py", "ssh_log_parser.py", "auth.log", "ssh login"), ["get_ssh_login_info", "generate_ssh_login_report"]),
        (("lswhousegpu.py", "gpu.py", "nvidia-smi", "rocm-smi", "gpu process"), ["get_system_status", "get_gpu_processes"]),
        (("amdgpu", "gfx906"), ["get_system_status", "get_gpu_processes"]),
        (("lt3", "recently modified"), ["lt3"]),
    ]
    for needles, names in hint_rules:
        if any(n in low for n in needles):
            for name in names:
                if name in TOOL_HANDLERS and name not in found:
                    found.append(name)
    return sorted(found)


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
                "meta": meta,
                "files": skill_files_for(resolved),
                "tools": skill_tools_for(raw, slug),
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


def tool_catalog():
    """Describe every agent tool, its permission gate and current availability."""
    cfg = resolve_config()
    descriptions = {}
    for item in build_tools(True):
        fn = item.get("function") or {}
        descriptions[fn.get("name")] = fn.get("description") or ""
    meta = {
        "get_system_status": ("system", None, "CPU / memory / disk / GPU status"),
        "get_gpu_processes": ("gpu", None, "GPU processes, VRAM, temperature"),
        "get_ssh_login_info": ("ssh", "ssh_logs", "SSH login summary from auth.log"),
        "generate_ssh_login_report": ("ssh", "ssh_logs", "HTML/Markdown SSH login report"),
        "lt3": ("files", None, "Recently modified files (depth 3)"),
        "list_directory": ("files", None, "Directory listing"),
        "read_file": ("files", "any_path", "Read text files (auth.log needs SSH login info)"),
        "read_skill": ("skills", None, "Load SKILL.md instructions for an enabled skill"),
        "run_command": ("commands", "run_command", "Run shell commands"),
    }
    permissions = cfg["permissions"]
    unlocked = cfg["unlocked"]
    catalog = []
    for name in sorted(TOOL_HANDLERS.keys(), key=lambda n: (meta.get(n, ("zz",))[0], n)):
        group, gate, label = meta.get(name, ("other", None, ""))
        available = True
        reason = ""
        if gate == "ssh_logs":
            available = bool(cfg["ssh_logs"])
            if not permissions["ssh_logs"]:
                reason = "Enable 'SSH login info' in Settings → Permissions and unlock with sudo"
            elif not unlocked:
                reason = "Locked — unlock permissions in Settings with your sudo password"
        elif gate == "run_command":
            available = bool(cfg["allow_commands"])
            if not available:
                if permissions["run_command"] and not unlocked:
                    reason = "Locked — unlock permissions in Settings with your sudo password"
                else:
                    reason = "Enable 'Shell commands' in Settings → Permissions (or set AGENT_ALLOW_COMMANDS=1)"
        elif gate == "any_path":
            available = True
            if not cfg["allow_any_path"]:
                reason = "Paths restricted to HOME/workdir; unlock 'Any file path' to lift the restriction"
        catalog.append(
            {
                "name": name,
                "group": group,
                "label": label,
                "description": descriptions.get(name, ""),
                "required_permission": gate,
                "available": available,
                "status": "active" if available else ("locked" if gate in ("ssh_logs", "run_command") else "restricted"),
                "reason": reason,
                "handler": name in TOOL_HANDLERS,
            }
        )
    return catalog


def public_skill_summary(skill):
    keys = (
        "id", "name", "slug", "description", "path", "dir", "source", "editable",
        "enabled", "size", "updated_at", "files", "tools", "meta",
    )
    return {k: skill[k] for k in keys}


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

        def read_num(path):
            try:
                return int(Path(path).read_text().strip())
            except (OSError, ValueError):
                return None

        total = read_num(dev / "mem_info_vram_total") or 0
        used = read_num(dev / "mem_info_vram_used") or 0
        gtt_total = read_num(dev / "mem_info_gtt_total") or 0
        gtt_used = read_num(dev / "mem_info_gtt_used") or 0
        busy = read_num(dev / "gpu_busy_percent")
        temp_c = None
        power_w = None
        try:
            for hw in sorted(dev.glob("hwmon/hwmon*")):
                raw_t = read_num(hw / "temp1_input")
                if raw_t is not None and temp_c is None:
                    temp_c = round(raw_t / 1000.0, 1)
                raw_p = read_num(hw / "power1_average")
                if raw_p is not None and power_w is None:
                    power_w = round(raw_p / 1_000_000.0, 1)
                if temp_c is not None and power_w is not None:
                    break
        except OSError:
            pass
        clock_mhz = None
        try:
            sclk = (dev / "pp_dpm_sclk").read_text()
            m = re.search(r"\d+:\s*(\d+)\s*Mhz\s*\*", sclk) or re.search(r"\d+:\s*(\d+)\s*Mhz", sclk)
            if m:
                clock_mhz = int(m.group(1))
        except OSError:
            pass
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
                "vram_percent": round(used * 100.0 / total, 1) if total else None,
                "gtt_used_mb": gtt_used // (1024 * 1024),
                "gtt_total_mb": gtt_total // (1024 * 1024),
                "utilization": str(busy) if busy is not None else "0",
                "temperature_c": temp_c,
                "power_w": power_w,
                "clock_mhz": clock_mhz,
                "vendor": "amd",
            }
        )
        index += 1
    return gpus


def _username(uid):
    try:
        import pwd

        return pwd.getpwuid(uid).pw_name
    except Exception:
        return str(uid)


def amd_gpu_processes():
    """List processes holding amdgpu DRM clients by parsing /proc/*/fdinfo and /proc/*/fd."""
    valid_bdfs = set()
    for card in Path("/sys/class/drm").glob("card[0-9]*"):
        if "-" in card.name:
            continue
        try:
            if (card / "device" / "vendor").read_text().strip().lower() == "0x1002":
                valid_bdfs.add((card / "device").resolve().name)
        except OSError:
            continue

    def to_mib(value, unit):
        factor = {"b": 1 / 1024 / 1024, "kib": 1 / 1024, "kb": 1 / 1024, "mib": 1.0, "mb": 1.0, "gib": 1024.0, "gb": 1024.0}
        try:
            return float(value) * factor.get((unit or "").lower(), 1.0)
        except ValueError:
            return 0.0

    results = []
    proc = Path("/proc")
    try:
        pids = [p for p in proc.iterdir() if p.name.isdigit()]
    except OSError:
        return []
    for pid_dir in pids:
        try:
            cmdline = (pid_dir / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            comm = (pid_dir / "comm").read_text(errors="replace").strip()
            uid = pid_dir.stat().st_uid
        except OSError:
            continue
        clients = {}
        try:
            fdinfos = list((pid_dir / "fdinfo").iterdir())
        except OSError:
            fdinfos = []
        for fi in fdinfos:
            try:
                text = fi.read_text(errors="replace")
            except OSError:
                continue
            if "drm-driver" not in text or not re.search(r"^drm-driver:\s*amdgpu\b", text, re.M):
                continue
            m_pdev = re.search(r"^drm-pdev:\s*(\S+)", text, re.M)
            bdf = m_pdev.group(1) if m_pdev else ""
            if valid_bdfs and bdf and bdf not in valid_bdfs:
                continue
            m_client = re.search(r"^drm-client-id:\s*(\S+)", text, re.M)
            client_id = m_client.group(1) if m_client else fi.name
            mib = 0.0
            for m in re.finditer(r"^drm-(?:total-vram|memory-vram):\s*(\d+)\s*(\w+)", text, re.M):
                mib = max(mib, to_mib(m.group(1), m.group(2)))
            key = (bdf, client_id)
            clients[key] = max(clients.get(key, 0.0), mib)
        uses_kfd = False
        try:
            for fd in (pid_dir / "fd").iterdir():
                try:
                    if os.readlink(fd) == "/dev/kfd":
                        uses_kfd = True
                        break
                except OSError:
                    continue
        except OSError:
            pass
        if not clients and not uses_kfd:
            continue
        bdfs = sorted({bdf for (bdf, _) in clients if bdf})
        results.append(
            {
                "pid": pid_dir.name,
                "user": _username(uid),
                "vram_mb": round(sum(clients.values()), 1),
                "pci_bdf": bdfs[0] if len(bdfs) == 1 else ",".join(bdfs),
                "uses_kfd": uses_kfd,
                "command": cmdline[:300] or f"[{comm}]",
            }
        )
    results.sort(key=lambda p: (-p["vram_mb"], int(p["pid"])))
    return results


def nvidia_gpu_processes():
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout
    except Exception:
        return []
    results = []
    for line in output.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        pid = parts[0]
        try:
            user = _username(int(Path(f"/proc/{pid}").stat().st_uid))
        except Exception:
            user = ""
        try:
            mib = float(parts[2])
        except ValueError:
            mib = 0.0
        results.append({"pid": pid, "user": user, "vram_mb": mib, "pci_bdf": "", "command": ", ".join(parts[1:2])})
    return results


def gpu_processes():
    """Processes using GPU memory: AMD via /proc fdinfo, otherwise NVIDIA via nvidia-smi."""
    if any(g.get("vendor") == "amd" for g in amd_gpu_info()):
        return amd_gpu_processes()
    return nvidia_gpu_processes()


def _to_float(value):
    try:
        return round(float(str(value).strip()), 1)
    except (TypeError, ValueError):
        return None


def gpu_info():
    """Return GPU summary from nvidia-smi, falling back to AMD sysfs."""
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,clocks.current.sm",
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
            item = {
                "index": parts[0],
                "name": parts[1],
                "memory_used": parts[2],
                "memory_total": parts[3],
                "utilization": parts[4],
                "temperature_c": _to_float(parts[5]) if len(parts) > 5 else None,
                "power_w": _to_float(parts[6]) if len(parts) > 6 else None,
                "clock_mhz": _to_float(parts[7]) if len(parts) > 7 else None,
                "vendor": "nvidia",
            }
            try:
                used_mb, total_mb = float(parts[2]), float(parts[3])
                item["vram_percent"] = round(used_mb * 100.0 / total_mb, 1) if total_mb else None
            except ValueError:
                item["vram_percent"] = None
            gpus.append(item)
    return gpus or amd_gpu_info()


PSEUDO_FS = {
    "autofs", "binfmt_misc", "bpf", "cgroup", "cgroup2", "configfs", "debugfs",
    "devpts", "devtmpfs", "efivarfs", "fuse.gvfsd-fuse", "fuse.portal",
    "fusectl", "hugetlbfs", "mqueue", "nsfs", "overlay", "proc", "pstore",
    "ramfs", "securityfs", "squashfs", "sysfs", "tmpfs", "tracefs",
}


def disk_info():
    """Every mounted local filesystem (root, data disks, USB) with usage per mountpoint.

    Snap/loop images and pseudo filesystems are skipped; reading this needs no privileges.
    """
    disks = []
    seen_devices = set()
    for part in psutil.disk_partitions(all=False):
        if part.fstype in PSEUDO_FS or part.device.startswith("/dev/loop"):
            continue
        if part.device in seen_devices:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        seen_devices.add(part.device)
        disks.append(
            {
                "device": part.device,
                "mountpoint": part.mountpoint,
                "fstype": part.fstype,
                "percent": usage.percent,
                "used_gb": round(usage.used / 1024**3, 1),
                "total_gb": round(usage.total / 1024**3, 1),
                "readonly": "ro" in (part.opts or "").split(","),
            }
        )
    disks.sort(key=lambda d: (d["mountpoint"] != "/", d["mountpoint"]))
    return disks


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
        "disks": disk_info(),
        "load": [round(value, 2) for value in load],
        "hostname": socket.gethostname(),
        "platform": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "cwd": str(WORKDIR),
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "gpu": gpu_info(),
        "gpu_processes": gpu_processes(),
    }


def format_gpu_line(g):
    try:
        used, total = int(g.get("memory_used")), int(g.get("memory_total"))
        vram_pct = f" ({used * 100.0 / total:.0f}%)" if total else ""
    except (TypeError, ValueError):
        used, total, vram_pct = g.get("memory_used"), g.get("memory_total"), ""
    parts = [
        f"GPU{g.get('index')} {g.get('name')}",
        f"VRAM {used}/{total} MB{vram_pct}",
        f"util {g.get('utilization', '?')}%",
    ]
    if g.get("temperature_c") is not None:
        parts.append(f"temp {g['temperature_c']}°C")
    if g.get("power_w") is not None:
        parts.append(f"power {g['power_w']} W")
    if g.get("clock_mhz") is not None:
        parts.append(f"clock {g['clock_mhz']} MHz")
    return " | ".join(parts)


def format_status(status):
    if "error" in status:
        return f"Cannot read system status: {status['error']}"
    gpu_text = "no GPU detected (NVIDIA or AMD)"
    if status["gpu"]:
        gpu_text = "\n" + "\n".join("  " + format_gpu_line(g) for g in status["gpu"])
    lines = [
        f"Host: {status['hostname']} ({status['platform']}, Python {status['python']})",
        f"CPU: {status['cpu_percent']}%  load: {status['load']}",
        f"Memory: {status['memory_percent']}% ({status['memory_used_gb']}/{status['memory_total_gb']} GB)",
        f"Disk (workdir {status['cwd']}): {status['disk_percent']}% "
        f"({status['disk_used_gb']}/{status['disk_total_gb']} GB)",
    ]
    disks = status.get("disks") or []
    if disks:
        lines.append("Disks (all mounted local filesystems):")
        for d in disks:
            lines.append(
                f"  {d['mountpoint']:<14} {d['device']} ({d['fstype']}) "
                f"{d['percent']}% ({d['used_gb']}/{d['total_gb']} GB)"
                + (" [read-only]" if d.get("readonly") else "")
            )
    lines += [
        f"GPU: {gpu_text}",
        f"Workdir: {status['cwd']}",
        f"Time: {status['time']}",
    ]
    procs = status.get("gpu_processes") or []
    if procs:
        lines.append("GPU processes:")
        for p in procs[:20]:
            lines.append(
                f"  PID {p['pid']} user={p['user']} vram={p['vram_mb']}MB "
                f"gpu={p.get('pci_bdf') or '-'} cmd={p['command']}"
            )
    else:
        lines.append("GPU processes: none detected (or not readable for other users)")
    return "\n".join(lines)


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
    if any(key in t for key in ("ssh登录", "ssh 登录", "ssh log", "auth.log", "登录记录", "登录日志", "ssh")):
        res = tool_get_ssh_login_info({})
        if res.get("error"):
            return res["error"], ["get_ssh_login_info"]
        lines = ["Recent SSH logins (newest first):"]
        for ev in res.get("accepted", [])[:10]:
            lines.append(f"- {ev['time']}  {ev['user']}@{ev['ip']}  ({ev['method']})")
        if not res.get("accepted"):
            lines.append("- no accepted logins found")
        if res.get("failed_total"):
            lines.append(
                f"Failed attempts: {res['failed_total']} (top IPs: "
                + ", ".join(f"{x['ip']}×{x['count']}" for x in res.get("top_failed_ips", [])[:5])
                + ")"
            )
        return "\n".join(lines), ["get_ssh_login_info"]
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
    if any(key in t for key in ("recent", "recently", "最近", "更改", "修改", "改动", "lt3")):
        res = tool_lt3({})
        items = res.get("items", [])
        if not items:
            return f"No recently modified files found under {res.get('root', WORKDIR)}.", ["lt3"]
        lines = [f"Recently modified files under {res['root']} (latest per top-level item, depth {res.get('depth', 3)}):"]
        for it in items[:15]:
            lines.append(f"- {it['modified']}  {it['latest_file']}")
        return "\n".join(lines), ["lt3"]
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
    cfg = resolve_config()
    if not cfg["allow_any_path"]:
        allowed = list(dict.fromkeys([WORKDIR, HOME]))
        if not any(path == base or str(path).startswith(str(base) + os.sep) for base in allowed):
            raise ValueError(_path_locked_error(cfg, path, allowed))
    return path


def _path_locked_error(cfg, path, allowed):
    roots = ", ".join(str(base) for base in allowed)
    if not cfg["permissions"]["any_path"]:
        return (
            f"Path is outside the allowed directories ({roots}): {path}. "
            "Open Settings -> Permissions, enable 'Any path' and unlock it with "
            "the sudo password to allow other locations such as mounted data disks."
        )
    return (
        f"Path is outside the allowed directories and 'Any path' is locked: {path}. "
        "Open Settings -> Permissions and unlock with the sudo password "
        "(or extend the unlock timer)."
    )


def _ssh_log_locked_error(cfg):
    if not cfg["permissions"]["ssh_logs"]:
        return (
            "SSH log access is disabled. Open Settings → Permissions, enable "
            "'SSH login info' and unlock it with your sudo password."
        )
    return (
        "SSH log access is locked. Open Settings → Permissions and unlock it "
        "with your sudo password (or extend the unlock timer)."
    )


def _read_system_bytes(path):
    """Read a root-owned file directly, falling back to sudo when unlocked."""
    p = Path(path)
    try:
        with open(p, "rb") as fh:
            return fh.read()
    except PermissionError:
        if not auth_is_unlocked():
            raise PermissionError(
                f"Permission denied: {p}. This file is root-owned; open Settings -> "
                "Permissions and unlock with the sudo password to read it."
            )
        with AUTH_LOCK:
            password = AUTH_STATE.get("password")
            sudo_user = AUTH_STATE.get("sudo_user") or "root"
        if not password:
            raise PermissionError(f"Permission denied: {p} (no sudo password in session)")
        proc = subprocess.run(
            [shutil.which("sudo") or "sudo", "-S", "-p", "", "-u", sudo_user, "cat", str(p)],
            input=(password + "\n").encode("utf-8"),
            capture_output=True,
            timeout=15,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise PermissionError(err[:300] or f"sudo cat failed (status {proc.returncode})")
        return proc.stdout


def _tail_bytes(data, limit=1_500_000):
    if len(data) <= limit:
        return data
    cut = data[-limit:]
    nl = cut.find(b"\n")
    return cut[nl + 1:] if nl >= 0 else cut


SSH_TS_RE = re.compile(r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})")
SSH_TS_ISO_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})")
SSH_ACCEPT_RE = re.compile(r"Accepted\s+(\S+)\s+for\s+(\S+)\s+from\s+([0-9A-Fa-f:.]+)")
SSH_FAIL_RE = re.compile(
    r"Failed\s+(\S+)\s+for\s+(?:invalid user\s+)?(\S+)\s+from\s+([0-9A-Fa-f:.]+)"
)
SSH_INVALID_RE = re.compile(r"Invalid user\s+(\S+)\s+from\s+([0-9A-Fa-f:.]+)")


def _ssh_authorized_keys_info():
    ssh_dir = HOME / ".ssh"
    ak = ssh_dir / "authorized_keys"
    info = {"ssh_dir": str(ssh_dir), "authorized_keys": str(ak), "exists": ak.is_file()}
    try:
        st = ak.stat()
        info["modified"] = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        info["size_bytes"] = st.st_size
        count = 0
        with open(ak, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if s and not s.startswith("#"):
                    count += 1
        info["key_count"] = count
    except OSError:
        pass
    try:
        info["ssh_dir_modified"] = datetime.fromtimestamp(ssh_dir.stat().st_mtime).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except OSError:
        pass
    return info


def tool_get_ssh_login_info(args):
    cfg = resolve_config()
    if not cfg["ssh_logs"]:
        return {"error": _ssh_log_locked_error(cfg)}
    try:
        limit = max(1, min(int(args.get("limit") or 30), 200))
    except (TypeError, ValueError):
        limit = 30
    include_failed = args.get("include_failed", True) is not False
    accepted, failed = [], []
    sources = []
    top_failed = {}
    for path in SSH_LOG_PATHS:
        p = Path(path)
        if not p.is_file():
            continue
        try:
            raw = _read_system_bytes(p)
        except Exception as exc:
            sources.append({"path": path, "error": str(exc)})
            continue
        text = _tail_bytes(raw).decode("utf-8", errors="replace")
        lines = text.splitlines()
        src = {
            "path": path,
            "bytes": p.stat().st_size,
            "lines_scanned": len(lines),
            "accepted": 0,
            "failed": 0,
        }
        for line in lines:
            iso_match = SSH_TS_ISO_RE.match(line)
            if iso_match:
                ts = iso_match.group(1) + " " + iso_match.group(2)
            else:
                ts_match = SSH_TS_RE.match(line)
                ts = ts_match.group(1) if ts_match else ""
            m = SSH_ACCEPT_RE.search(line)
            if m:
                method, user, ip = m.group(1), m.group(2), m.group(3)
                accepted.append({"time": ts, "user": user, "ip": ip, "method": method})
                src["accepted"] += 1
                continue
            m = SSH_FAIL_RE.search(line)
            if m:
                method, user, ip = m.group(1), m.group(2), m.group(3)
                failed.append({"time": ts, "user": user, "ip": ip, "method": method})
                top_failed[ip] = top_failed.get(ip, 0) + 1
                src["failed"] += 1
                continue
            m = SSH_INVALID_RE.search(line)
            if m:
                user, ip = m.group(1), m.group(2)
                failed.append({"time": ts, "user": user, "ip": ip, "method": "invalid-user"})
                top_failed[ip] = top_failed.get(ip, 0) + 1
                src["failed"] += 1
        sources.append(src)
    sessions = []
    try:
        who = subprocess.run(["who"], capture_output=True, text=True, timeout=5)
        if who.returncode == 0:
            sessions = [ln for ln in (who.stdout or "").splitlines() if ln.strip()]
    except Exception:
        pass
    result = {
        "status": "ok",
        "sources": sources,
        "accepted_total": len(accepted),
        "failed_total": len(failed),
        "accepted": accepted[-limit:][::-1],
        "failed": failed[-limit:][::-1] if include_failed else [],
        "top_failed_ips": [
            {"ip": ip, "count": count}
            for ip, count in sorted(top_failed.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        ],
        "current_sessions": sessions,
        "authorized_keys": _ssh_authorized_keys_info(),
        "note": "Counts are from the scanned tail of available auth logs, newest first.",
    }
    if not sources:
        result["note"] = "No readable auth log files found (looked for /var/log/auth.log and /var/log/secure)."
    return result


SSH_PID_RE = re.compile(r"sshd(?:-session)?\[(\d+)\]")


def _normalize_ssh_timestamp(line):
    """Return an ISO-ish 'YYYY-MM-DD HH:MM:SS' timestamp for a log line."""
    iso_match = SSH_TS_ISO_RE.match(line)
    if iso_match:
        return iso_match.group(1) + " " + iso_match.group(2)
    ts_match = SSH_TS_RE.match(line)
    if not ts_match:
        return ""
    raw = ts_match.group(1)
    now = datetime.now()
    try:
        parsed = datetime.strptime(f"{now.year} {raw}", "%Y %b %d %H:%M:%S")
        if parsed.timestamp() > now.timestamp() + 86400:
            parsed = parsed.replace(year=now.year - 1)
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return raw


def _collect_ssh_events():
    """Extract normalized SSH auth events from all readable auth logs."""
    events = []
    sources = []
    for path in SSH_LOG_PATHS:
        p = Path(path)
        if not p.is_file():
            continue
        try:
            raw = _read_system_bytes(p)
        except Exception as exc:
            sources.append({"path": path, "error": str(exc)})
            continue
        text = _tail_bytes(raw).decode("utf-8", errors="replace")
        count = 0
        for line in text.splitlines():
            m = SSH_ACCEPT_RE.search(line)
            event_type = None
            user = ip = None
            if m:
                event_type, user, ip = "Accepted", m.group(2), m.group(3)
            else:
                m = SSH_FAIL_RE.search(line)
                if m:
                    event_type, user, ip = "Failed", m.group(2), m.group(3)
            if not event_type:
                continue
            pid_match = SSH_PID_RE.search(line)
            events.append(
                {
                    "timestamp": _normalize_ssh_timestamp(line),
                    "event": event_type,
                    "user": user,
                    "ip": ip,
                    "pid": int(pid_match.group(1)) if pid_match else None,
                    "source": path,
                }
            )
            count += 1
        sources.append({"path": path, "lines": len(text.splitlines()), "events": count})
    return events, sources


def tool_generate_ssh_login_report(args):
    cfg = resolve_config()
    if not cfg["ssh_logs"]:
        return {"error": _ssh_log_locked_error(cfg)}
    events, sources = _collect_ssh_events()
    if not events:
        return {
            "error": "No SSH login events found in the auth logs.",
            "sources": sources,
        }
    try:
        output_dir = safe_path(args.get("output_dir") or "sweb-reports/ssh-login-report")
    except ValueError as exc:
        return {"error": str(exc)}
    try:
        top = max(1, min(int(args.get("top") or 10), 50))
    except (TypeError, ValueError):
        top = 10
    script = TOOLKIT_DIR / "scripts" / "ssh_login_report.py"
    if not script.is_file():
        return {"error": f"Report script not found: {script}"}
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix=".json", prefix="sweb_ssh_events_", delete=False
        ) as fh:
            json.dump(events, fh, ensure_ascii=False)
            tmp_path = fh.name
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                tmp_path,
                "--output-dir",
                str(output_dir),
                "--top",
                str(top),
            ],
            capture_output=True,
            text=True,
            timeout=45,
            cwd=str(TOOLKIT_DIR),
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:500]
            return {"error": f"ssh_login_report.py failed (exit {proc.returncode}): {err}"}
    except subprocess.TimeoutExpired:
        return {"error": "ssh_login_report.py timed out after 45s"}
    except Exception as exc:
        return {"error": str(exc)}
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    files = {}
    for fname in ("ssh_login_report.html", "ssh_login_report.md", "ssh_login_summary.json"):
        fp = output_dir / fname
        if fp.is_file():
            files[fname] = {"path": str(fp), "size": fp.stat().st_size}
    summary = {}
    try:
        summary = json.loads((output_dir / "ssh_login_summary.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    return {
        "status": "ok",
        "events": len(events),
        "sources": sources,
        "output_dir": str(output_dir),
        "files": files,
        "summary": summary,
        "stdout": (proc.stdout or "").strip()[:1000],
    }


def tool_get_system_status(args):
    return system_status()


def _latest_in(path, max_depth):
    """Return (mtime, size, file_path) of the newest regular file under path."""
    latest = None
    stack = [(Path(path), 0)]
    visited = 0
    while stack and visited < 200_000:
        cur, depth = stack.pop()
        visited += 1
        try:
            st = cur.stat()
        except OSError:
            continue
        if cur.is_file():
            if latest is None or st.st_mtime > latest[0]:
                latest = (st.st_mtime, st.st_size, str(cur))
        elif cur.is_dir() and depth < max_depth:
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        stack.append((Path(entry.path), depth + 1))
            except OSError:
                continue
    return latest


def tool_lt3(args):
    root = safe_path(args.get("path") or ".")
    if not root.is_dir():
        return {"error": f"Not a directory: {root}"}
    try:
        depth = max(0, min(int(args.get("depth", 3)), 8))
    except (TypeError, ValueError):
        depth = 3
    try:
        limit = max(1, min(int(args.get("limit", 30)), 200))
    except (TypeError, ValueError):
        limit = 30
    include_hidden = bool(args.get("include_hidden"))
    items = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return {"error": str(exc)}
    for entry in entries:
        if entry.name.startswith(".") and not include_hidden:
            continue
        latest = _latest_in(entry, depth)
        if not latest:
            continue
        mtime, size, file_path = latest
        items.append(
            {
                "item": entry.name,
                "is_dir": entry.is_dir(),
                "latest_file": file_path,
                "mtime": round(mtime, 3),
                "modified": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "size_bytes": size,
            }
        )
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"root": str(root), "depth": depth, "count": len(items), "items": items[:limit]}


def tool_get_gpu_processes(args):
    return {"gpus": gpu_info(), "processes": gpu_processes()}


def tool_list_directory(args):
    path = safe_path(args.get("path", "."))
    if not path.is_dir():
        return {"error": f"Not a directory: {path}"}
    entries = []
    try:
        children = sorted(path.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return {"error": f"Cannot list {path}: {exc}"}
    for entry in children:
        full = path / entry
        try:
            st = full.stat()
            entries.append(
                {
                    "name": entry.name,
                    "type": "dir" if full.is_dir() else "file",
                    "size": st.st_size,
                    "mtime": round(st.st_mtime, 3),
                    "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        except OSError:
            entries.append({"name": entry.name, "type": "unknown", "size": None, "modified": None})
    entries.sort(key=lambda e: e.get("mtime") or 0, reverse=True)
    for e in entries:
        e.pop("mtime", None)
    return {"path": str(path), "count": len(entries), "entries": entries[:200]}


def tool_read_file(args):
    raw = str(args.get("path", ""))
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        path = WORKDIR / path
    path = path.resolve()
    in_ssh_log = str(path) in SSH_LOG_PATHS
    if in_ssh_log:
        cfg = resolve_config()
        if not cfg["ssh_logs"]:
            return {"error": _ssh_log_locked_error(cfg)}
    else:
        path = safe_path(raw)
    try:
        max_bytes = int(args.get("max_bytes") or 4000)
    except (TypeError, ValueError):
        max_bytes = 4000
    max_bytes = max(100, min(max_bytes, 20000))
    if not path.is_file():
        return {"error": f"Not a file: {path}"}
    try:
        if in_ssh_log:
            data = _read_system_bytes(path)[-max_bytes:]
        else:
            try:
                data = path.read_bytes()[:max_bytes]
            except PermissionError:
                # Root-owned file: only reachable through sudo while unlocked.
                data = _read_system_bytes(path)[:max_bytes]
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
    "get_gpu_processes": tool_get_gpu_processes,
    "get_ssh_login_info": tool_get_ssh_login_info,
    "generate_ssh_login_report": tool_generate_ssh_login_report,
    "lt3": tool_lt3,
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
                "description": "Get CPU, memory, per-filesystem disk usage (every mounted local disk/partition under \"disks\": device, mountpoint, fstype, used/total GB, percent), GPU (NVIDIA or AMD: VRAM, utilization, temperature_c, power_w, clock_mhz), GPU processes (PID, user, VRAM, command) and time information. Needs no privileges. Use this to answer questions about disks, free space, GPU status, temperature, or who is using the GPU.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_gpu_processes",
                "description": "List processes and users currently using GPU memory (AMD amdgpu via /proc fdinfo, NVIDIA via nvidia-smi), plus per-GPU VRAM, utilization, temperature_c, power_w and clock_mhz. No shell access required; use this to answer who occupies the GPU or how hot it is.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_ssh_login_info",
                "description": "Summarize SSH login activity on this host: recent accepted/failed logins (time, user, IP, method), top failing IPs, current sessions and authorized_keys metadata. Reads /var/log/auth.log (or /var/log/secure), using sudo if needed. Requires the 'SSH login info' permission to be enabled and unlocked in Settings -> Permissions. If it returns a locked/disabled error, tell the user to unlock it in Settings -> Permissions with their sudo password; do not ask them to copy logs into their home directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "description": "Max recent accepted and failed events to return (default 30, max 200)."},
                        "include_failed": {"type": "boolean", "description": "Include failed login attempts (default true)."},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "generate_ssh_login_report",
                "description": "Generate a full SSH login report (HTML + Markdown + JSON summary with SVG charts) from /var/log/auth.log using the toolkit's scripts/ssh_login_report.py. Requires the 'SSH login info' permission to be enabled and unlocked in Settings -> Permissions. Use this when the user asks for an SSH login report/export/analysis file rather than a quick summary.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "output_dir": {"type": "string", "description": "Output directory (default ~/sweb-reports/ssh-login-report; must be under HOME/workdir unless Any file path is unlocked)."},
                        "top": {"type": "integer", "description": "How many top users/IPs to chart (default 10, max 50)."},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lt3",
                "description": "List the most recently modified file inside each top-level entry of a directory (same idea as the lt3 shell helper). Use this to answer questions about recently changed files. Defaults to the user's home directory, scans depth 3, skips hidden top-level entries, sorted newest first; returns item, latest_file, modified time and size.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Root directory; defaults to the user's home directory."},
                        "depth": {"type": "integer", "description": "Maximum recursion depth per item (default 3)."},
                        "limit": {"type": "integer", "description": "Maximum number of items to return (default 30)."},
                        "include_hidden": {"type": "boolean", "description": "Include hidden top-level entries such as .git or .cache (default false)."},
                    },
                    "required": [],
                },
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
For disk questions (how many disks, free space, what is mounted) call get_system_status:
its "disks" list covers every mounted local filesystem, so report all of them, not just
the root/workdir filesystem. File tools can browse only the working directory and the
user's home directory unless the "Any path" permission is enabled and unlocked with sudo;
if a path is refused, tell the user to open Settings -> Permissions, enable "Any path" and
unlock it with their sudo password. Never claim disk or mount information is unavailable.
The default working directory is the user's home directory. For questions about recently
modified or changed files, call the lt3 tool (it scans the user's home directory by default)
instead of saying modification times are unavailable.
GPU tools return VRAM, utilization, temperature_c, power_w and clock_mhz per GPU plus
gpu_processes (pid, user, vram_mb, pci_bdf, command). When reporting GPU status, present
a compact table (or bullet list) with VRAM usage, utilization, temperature, power and
clock, then a Markdown table of processes with columns PID | User | VRAM | Command.
For SSH login questions (who logged in, failed attempts, auth.log), call get_ssh_login_info
or read_file on /var/log/auth.log when SSH log access is unlocked. When the user asks for a
full SSH login report/export/HTML/Markdown, call generate_ssh_login_report (which runs
scripts/ssh_login_report.py) instead of running scripts manually. Never ask the user to
copy auth.log to their home directory. If SSH log access is disabled or locked, tell the
user to open Settings -> Permissions, enable "SSH login info", and unlock with their sudo
password. The same applies to the run_command tool if it is not offered.
The chat UI renders Markdown, so format answers with headings, bullet/numbered lists,
tables and fenced code blocks where they help; keep tables narrow enough to read.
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


# ---- Tool-use trajectory store (persisted to ~/.config/sweb/traces.json) ----
TRACE_STORE = []
TRACE_LOCK = threading.Lock()
MAX_TRACES = 100


def _atomic_write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(str(tmp), str(path))
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass


def _persist_traces_locked():
    try:
        _atomic_write_text(TRACE_FILE, json.dumps(TRACE_STORE, ensure_ascii=False))
    except OSError:
        pass


def store_trace(trace):
    with TRACE_LOCK:
        TRACE_STORE.append(trace)
        if len(TRACE_STORE) > MAX_TRACES:
            del TRACE_STORE[: len(TRACE_STORE) - MAX_TRACES]
        _persist_traces_locked()


# ---- Persistent activity history (all chat / tools / auth / skills / settings) ----
ACTIVITY_LOG = []
ACTIVITY_LOCK = threading.Lock()


def _persist_history_locked():
    text = "\n".join(json.dumps(e, ensure_ascii=False) for e in ACTIVITY_LOG)
    if text:
        text += "\n"
    try:
        _atomic_write_text(HISTORY_FILE, text)
    except OSError:
        pass


def record_activity(category, title, detail="", meta=None, severity="ok", actor="system", ts=None):
    entry = {
        "id": uuid.uuid4().hex[:10],
        "ts": ts or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "category": category,
        "severity": severity,
        "actor": actor,
        "title": str(title or "")[:300],
        "detail": str(detail or "")[:1200],
        "meta": meta if isinstance(meta, dict) else {},
    }
    with ACTIVITY_LOCK:
        ACTIVITY_LOG.append(entry)
        if len(ACTIVITY_LOG) > MAX_HISTORY:
            del ACTIVITY_LOG[: len(ACTIVITY_LOG) - MAX_HISTORY]
        _persist_history_locked()
    return entry


def list_activity(limit=300, category=None, query=None):
    try:
        limit = max(1, min(int(limit or 300), 1500))
    except (TypeError, ValueError):
        limit = 300
    q = str(query or "").strip().lower()
    with ACTIVITY_LOCK:
        items = list(ACTIVITY_LOG)
    items.reverse()
    out = []
    for entry in items:
        if category and category != "all" and entry.get("category") != category:
            continue
        if q:
            hay = " ".join(
                [
                    str(entry.get("title", "")),
                    str(entry.get("detail", "")),
                    str(entry.get("category", "")),
                    json.dumps(entry.get("meta") or {}, ensure_ascii=False),
                ]
            ).lower()
            if q not in hay:
                continue
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def clear_activity():
    with ACTIVITY_LOCK:
        ACTIVITY_LOG.clear()
        try:
            if HISTORY_FILE.exists():
                HISTORY_FILE.unlink()
        except OSError:
            pass


def _init_persistent_stores():
    try:
        if TRACE_FILE.is_file():
            data = json.loads(TRACE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for item in data[-MAX_TRACES:]:
                    if isinstance(item, dict):
                        TRACE_STORE.append(item)
    except Exception:
        pass
    try:
        if HISTORY_FILE.is_file():
            for line in HISTORY_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if isinstance(item, dict):
                    ACTIVITY_LOG.append(item)
            if len(ACTIVITY_LOG) > MAX_HISTORY:
                del ACTIVITY_LOG[: len(ACTIVITY_LOG) - MAX_HISTORY]
    except Exception:
        pass


_init_persistent_stores()


def trace_summary(trace):
    steps = trace.get("steps") or []
    return {
        "id": trace.get("id"),
        "started_at": trace.get("started_at"),
        "duration_ms": trace.get("duration_ms"),
        "mode": trace.get("mode"),
        "model": trace.get("model"),
        "user_message": trace.get("user_message", "")[:300],
        "reply": (trace.get("reply") or "")[:300],
        "tools_used": trace.get("tools_used") or [],
        "llm_rounds": sum(1 for s in steps if s.get("type") == "llm"),
        "tool_call_count": sum(1 for s in steps if s.get("type") == "tool"),
        "error": trace.get("error"),
    }


def _trace_text_preview(value, limit=6000):
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, indent=2)
        except Exception:
            text = str(value)
    return {"preview": text[:limit], "truncated": len(text) > limit, "chars": len(text)}


def short_preview(value, limit=160):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def api_reply(config, history, trace=None):
    steps = trace.setdefault("steps", []) if trace is not None else []
    status = system_status()
    system_content = SYSTEM_PROMPT.format(
        cwd=WORKDIR,
        hostname=status.get("hostname", socket.gethostname()),
        platform=status.get("platform", platform.platform()),
        extra=" and run shell commands" if config["allow_commands"] else "",
    )
    gpus = status.get("gpu") or []
    if any(g.get("vendor") == "amd" for g in gpus):
        system_content += (
            "\n\nThis host uses AMD GPU(s) (amdgpu / ROCm, not NVIDIA). Never suggest nvidia-smi, "
            "nvitop, lswhousegpu.py, gpu.py or other NVIDIA-only scripts. To inspect GPU usage or "
            "find which process/user occupies GPU memory, call get_system_status or get_gpu_processes; "
            "these tools read /proc server-side and work even when shell commands are disabled."
        )
    system_prompt = system_content + enabled_skills_prompt()
    if trace is not None:
        trace["system_prompt"] = system_prompt
        trace["history_count"] = len(history)
    messages = [
        {
            "role": "system",
            "content": system_prompt,
        }
    ]
    messages.extend(history)
    tools = build_tools(config["allow_commands"])
    allowed_names = {tool["function"]["name"] for tool in tools}
    used = []

    for round_no in range(1, 6):
        step_req = {
            "type": "llm",
            "round": round_no,
            "messages_count": len(messages),
            "tools_offered": sorted(allowed_names),
        }
        t0 = time.time()
        try:
            response = call_llm(config, messages, tools)
        except urllib.error.HTTPError as exc:
            if tools and exc.code == 400:
                # Some OpenAI-compatible servers reject the tools parameter.
                step_req["duration_ms"] = round((time.time() - t0) * 1000, 1)
                step_req["note"] = "HTTP 400 with tools; retried without tools"
                steps.append(step_req)
                tools = None
                allowed_names = set()
                t0 = time.time()
                try:
                    response = call_llm(config, messages, None)
                except Exception as exc2:
                    step_req2 = {"type": "llm", "round": round_no, "messages_count": len(messages), "tools_offered": [], "ok": False}
                    step_req2["duration_ms"] = round((time.time() - t0) * 1000, 1)
                    steps.append(step_req2)
                    raise exc2
            else:
                step_req["duration_ms"] = round((time.time() - t0) * 1000, 1)
                step_req["ok"] = False
                steps.append(step_req)
                body = exc.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
        else:
            step_req["duration_ms"] = round((time.time() - t0) * 1000, 1)
            step_req["ok"] = True
            steps.append(step_req)

        choices = response.get("choices") or []
        if not choices:
            raise RuntimeError(f"Unexpected API response: {json.dumps(response, ensure_ascii=False)[:500]}")
        message = choices[0].get("message") or {}
        tool_calls = message.get("tool_calls")
        if not tool_calls:
            reply = (message.get("content") or "").strip()
            steps.append({"type": "final", "round": round_no, "content": reply})
            return reply, used

        assistant_step = {
            "type": "assistant",
            "round": round_no,
            "content": (message.get("content") or "").strip(),
            "tool_calls": [
                {
                    "id": call.get("id"),
                    "name": (call.get("function") or {}).get("name"),
                    "arguments": (call.get("function") or {}).get("arguments") or "{}",
                }
                for call in tool_calls
            ],
        }
        if message.get("reasoning_content"):
            assistant_step["reasoning"] = str(message.get("reasoning_content"))[:4000]
        steps.append(assistant_step)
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
            t_tool = time.time()
            if handler is None:
                result = {"error": f"Tool not available: {name}"}
                status_label = "error"
            else:
                try:
                    result = handler(args)
                    status_label = "error" if (isinstance(result, dict) and result.get("error")) else "ok"
                except Exception as exc:
                    result = {"error": str(exc)}
                    status_label = "error"
                used.append(name)
            result_json = json.dumps(result, ensure_ascii=False)
            tool_dur = round((time.time() - t_tool) * 1000, 1)
            steps.append(
                {
                    "type": "tool",
                    "round": round_no,
                    "name": name,
                    "arguments": args,
                    "raw_arguments": raw_args,
                    "duration_ms": tool_dur,
                    "status": status_label,
                    "result": _trace_text_preview(result_json, 6000),
                }
            )
            is_error = status_label == "error"
            detail_text = (
                str(result.get("error")) if isinstance(result, dict) and result.get("error") else result_json[:400]
            )
            record_activity(
                "tool",
                f"{name} · {'error' if is_error else 'ok'} ({tool_dur} ms)",
                detail=detail_text,
                meta={
                    "trace_id": trace.get("id") if trace is not None else None,
                    "tool": name,
                    "status": status_label,
                    "duration_ms": tool_dur,
                    "arguments": json.dumps(args, ensure_ascii=False)[:500],
                },
                severity="error" if is_error else "ok",
                actor="agent",
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": result_json[:8000],
                }
            )
    reply = "(stopped: too many tool call rounds)"
    steps.append({"type": "limit", "content": reply})
    return reply, used


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/info")
def api_info():
    cfg = resolve_config()
    sudo_saved = load_secrets_file().get("sudo")
    has_sudo_password = bool(isinstance(sudo_saved, dict) and sudo_saved.get("blob"))
    return jsonify(
        {
            "mode": cfg["mode"],
            "model": cfg["model"] if cfg["mode"] == "api" else None,
            "allow_commands": cfg["allow_commands"],
            "allow_any_path": cfg["allow_any_path"],
            "ssh_logs": cfg["ssh_logs"],
            "unlocked": cfg["unlocked"],
            "unlock_remaining_sec": cfg["unlock_remaining_sec"],
            "unlock_permanent": cfg["unlock_permanent"],
            "has_sudo_password": has_sudo_password,
            "system": system_status(),
            "capabilities": [
                "View CPU / memory / disk / GPU status",
                "List the working directory and read text files",
                "Chat with an LLM in API mode (optional shell command tool)",
                "Manage Agent Skills (SKILL.md) from the Skills tab",
                "Inspect LLM calls and tool-use trajectories in the Trajectory tab",
            ],
        }
    )


@app.post("/api/chat")
def api_chat():
    t_start = time.time()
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
    trace = {
        "id": uuid.uuid4().hex[:8],
        "started_at": datetime.fromtimestamp(t_start).strftime("%Y-%m-%d %H:%M:%S"),
        "mode": cfg["mode"],
        "model": cfg["model"] if cfg["mode"] == "api" else None,
        "user_message": user_text,
        "reply": "",
        "tools_used": [],
        "error": None,
        "steps": [],
        "duration_ms": None,
    }

    def finish(payload):
        trace["duration_ms"] = round((time.time() - t_start) * 1000, 1)
        store_trace(trace)
        payload["trace_id"] = trace["id"]
        is_error = bool(trace.get("error"))
        record_activity(
            "chat",
            short_preview(user_text, 180),
            detail=short_preview(payload.get("reply") or trace.get("reply") or "", 600),
            meta={
                "trace_id": trace["id"],
                "mode": trace["mode"],
                "model": trace["model"],
                "tools_used": payload.get("tools_used") or trace.get("tools_used") or [],
                "duration_ms": trace["duration_ms"],
                "error": trace.get("error"),
            },
            severity="error" if is_error else "ok",
            actor="user",
            ts=trace["started_at"],
        )
        return jsonify(payload)

    if cfg["mode"] == "local":
        reply, used = local_reply(user_text)
        trace["steps"].append({"type": "local", "content": reply, "tools_used": used})
        trace["reply"] = reply
        trace["tools_used"] = used
        return finish({"mode": "local", "reply": reply, "tools_used": used})

    try:
        reply, used = api_reply(cfg, history, trace)
        trace["reply"] = reply
        trace["tools_used"] = used
        return finish({"mode": "api", "reply": reply, "tools_used": used, "steps": trace["steps"]})
    except Exception as exc:
        fallback, _ = local_reply(user_text)
        reply = f"API call failed: {exc}\n\nFallback to local result:\n{fallback}"
        trace["error"] = str(exc)
        trace["reply"] = reply
        trace["steps"].append({"type": "error", "message": str(exc)})
        return finish(
            {
                "mode": "api",
                "reply": reply,
                "tools_used": [],
                "error": str(exc),
                "steps": trace["steps"],
            }
        )


@app.get("/api/traces")
def api_list_traces():
    with TRACE_LOCK:
        items = list(TRACE_STORE)
    return jsonify({"traces": [trace_summary(t) for t in reversed(items)]})


@app.get("/api/traces/<tid>")
def api_get_trace(tid):
    with TRACE_LOCK:
        found = next((t for t in reversed(TRACE_STORE) if t.get("id") == tid), None)
    if not found:
        return jsonify({"error": "Trace not found"}), 404
    return jsonify(found)


@app.delete("/api/traces")
def api_clear_traces():
    with TRACE_LOCK:
        TRACE_STORE.clear()
        try:
            if TRACE_FILE.exists():
                TRACE_FILE.unlink()
        except OSError:
            pass
    return jsonify({"ok": True})


@app.get("/api/history")
def api_list_history():
    limit = request.args.get("limit", "300")
    category = request.args.get("category") or "all"
    query = request.args.get("q") or ""
    items = list_activity(limit=limit, category=category, query=query)
    return jsonify(
        {
            "entries": items,
            "count": len(items),
            "categories": ["all", "chat", "tool", "auth", "skill", "settings", "config"],
            "history_file": str(HISTORY_FILE),
        }
    )


@app.delete("/api/history")
def api_clear_history():
    clear_activity()
    return jsonify({"ok": True})


@app.get("/api/config")
def api_get_config():
    return jsonify(public_config(resolve_config()))


@app.post("/api/config")
def api_set_config():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "invalid JSON body"}), 400
    before = load_saved_config()
    saved = load_saved_config()
    changes = []
    permanent_hint = ""
    if body.get("clear_api_key"):
        saved["api_key"] = ""
        changes.append("api_key cleared")
    elif "api_key" in body and str(body.get("api_key") or "").strip():
        # Blank api_key means "keep the existing saved key".
        saved["api_key"] = str(body["api_key"]).strip()
        changes.append("api_key updated")
    if "base_url" in body:
        base_url = normalize_base_url(body.get("base_url"))
        if base_url and not re.match(r"^https?://", base_url, re.I):
            return jsonify({"error": "Base URL must start with http:// or https://"}), 400
        if before.get("base_url") != base_url:
            changes.append(f"base_url → {base_url or '(empty)'}")
        saved["base_url"] = base_url
    if "model" in body:
        model_value = str(body.get("model") or "").strip()
        if before.get("model") != model_value:
            changes.append(f"model → {model_value or '(empty)'}")
        saved["model"] = model_value
    if "permissions" in body:
        new_perms = normalize_permissions(body.get("permissions"))
        old_perms = normalize_permissions(before.get("permissions"))
        if new_perms != old_perms:
            changed = [k for k in PERMISSION_KEYS if new_perms.get(k) != old_perms.get(k)]
            changes.append("permissions: " + ", ".join(f"{k}={'on' if new_perms[k] else 'off'}" for k in changed))
        saved["permissions"] = new_perms
    if "unlock_minutes" in body:
        try:
            minutes = int(body.get("unlock_minutes") or 30)
        except (TypeError, ValueError):
            minutes = 30
        minutes = max(1, min(minutes, 1440))
        if saved_unlock_minutes(before) != minutes:
            changes.append(f"unlock_minutes → {minutes}")
        saved["unlock_minutes"] = minutes
    if "unlock_permanent" in body:
        permanent = bool(body.get("unlock_permanent"))
        if saved_unlock_permanent(before) != permanent:
            changes.append(f"unlock_permanent → {permanent}")
        saved["unlock_permanent"] = permanent
    try:
        save_config_file(saved)
    except OSError as exc:
        return jsonify({"error": f"Failed to save config: {exc}"}), 500
    if "unlock_permanent" in body:
        if saved_unlock_permanent(saved):
            if not restore_permanent_unlock():
                permanent_hint = (
                    "Permanent unlock is saved but needs a stored sudo password: "
                    "unlock once with your password and keep 'Save password encrypted' checked."
                )
        else:
            with AUTH_LOCK:
                AUTH_STATE["password"] = None
                AUTH_STATE["unlocked_until"] = 0.0
                AUTH_STATE["permanent"] = False
    if changes:
        record_activity(
            "settings",
            "Settings updated",
            detail="; ".join(changes),
            meta={"changes": changes},
            actor="user",
        )
    result = public_config(resolve_config())
    result["ok"] = True
    if permanent_hint:
        result["message"] = permanent_hint
    return jsonify(result)


@app.post("/api/auth/unlock")
def api_auth_unlock():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "invalid JSON body"}), 400
    saved = load_saved_config()
    saved_secrets = load_secrets_file()
    saved_sudo = saved_secrets.get("sudo") if isinstance(saved_secrets.get("sudo"), dict) else {}
    password = str(body.get("password") or "")
    sudo_user = str(body.get("sudo_user") or saved_sudo.get("user") or "root").strip() or "root"
    try:
        minutes = int(body.get("minutes") or saved_unlock_minutes(saved))
    except (TypeError, ValueError):
        minutes = saved_unlock_minutes(saved)
    minutes = max(1, min(minutes, 1440))
    if "permanent" in body:
        permanent = bool(body.get("permanent"))
        saved["unlock_permanent"] = permanent
    else:
        permanent = saved_unlock_permanent(saved)
    if "permissions" in body or "minutes" in body or "permanent" in body:
        if "permissions" in body:
            saved["permissions"] = normalize_permissions(body.get("permissions"))
        saved["unlock_minutes"] = minutes
        try:
            save_config_file(saved)
        except OSError as exc:
            return jsonify({"error": f"Failed to save permissions: {exc}"}), 500

    if password:
        ok, err = verify_sudo_credentials(sudo_user, password)
        if not ok:
            record_activity(
                "auth",
                "Sudo unlock failed",
                detail=f"{sudo_user}: {err}",
                meta={"sudo_user": sudo_user},
                severity="error",
                actor="user",
            )
            return jsonify({"error": f"Sudo authentication failed: {err}"}), 401
        if body.get("remember", True):
            try:
                saved_secrets["sudo"] = {
                    "user": sudo_user,
                    "blob": encrypt_secret(password),
                    "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
                save_secrets_file(saved_secrets)
            except OSError as exc:
                return jsonify({"error": f"Verified, but failed to save encrypted password: {exc}"}), 500
    else:
        if not saved_sudo.get("blob"):
            return jsonify({"error": "Password is required (no saved sudo password found)."}), 400
        if str(body.get("sudo_user") or "").strip() and str(body.get("sudo_user")).strip() != saved_sudo.get("user"):
            return jsonify({"error": "Enter the password again to change the sudo user."}), 400
        sudo_user = saved_sudo.get("user") or "root"
        try:
            password = decrypt_secret(saved_sudo.get("blob"))
        except Exception as exc:
            return jsonify({"error": f"Cannot decrypt saved sudo password: {exc}. Enter it again."}), 400
        ok, err = verify_sudo_credentials(sudo_user, password)
        if not ok:
            return jsonify({"error": f"Saved sudo password was rejected: {err}. Enter it again."}), 401

    with AUTH_LOCK:
        AUTH_STATE["password"] = password
        AUTH_STATE["sudo_user"] = sudo_user
        AUTH_STATE["permanent"] = permanent
        AUTH_STATE["unlocked_until"] = time.time() + (PERMANENT_SECONDS if permanent else minutes * 60)
    cfg = public_config(resolve_config())
    record_activity(
        "auth",
        "Sudo permissions unlocked",
        detail=(
            f"sudo_user={sudo_user}, mode={'permanent' if permanent else f'{minutes} minutes'}, "
            f"saved={bool(body.get('remember', True)) and bool(body.get('password'))}"
        ),
        meta={
            "sudo_user": sudo_user,
            "minutes": minutes,
            "permanent": permanent,
            "permissions": cfg.get("permissions") or {},
            "remembered": bool(body.get("remember", True)) and bool(body.get("password")),
        },
        actor="user",
    )
    cfg["ok"] = True
    cfg["message"] = (
        "Permanent unlock enabled (survives restarts, uses the saved encrypted sudo password)"
        if permanent
        else f"Unlocked for {minutes} minutes"
    )
    return jsonify(cfg)


@app.post("/api/auth/lock")
def api_auth_lock():
    with AUTH_LOCK:
        AUTH_STATE["password"] = None
        AUTH_STATE["unlocked_until"] = 0.0
        AUTH_STATE["permanent"] = False
    saved = load_saved_config()
    saved["unlock_permanent"] = False
    try:
        save_config_file(saved)
    except OSError:
        pass
    cfg = public_config(resolve_config())
    record_activity("auth", "Permissions locked", meta={"sudo_user": cfg.get("sudo_user")}, actor="user")
    cfg["ok"] = True
    cfg["message"] = "Locked. Permanent unlock disabled."
    return jsonify(cfg)


@app.post("/api/auth/forget")
def api_auth_forget():
    data = load_secrets_file()
    data.pop("sudo", None)
    try:
        if data:
            save_secrets_file(data)
        elif SECRETS_FILE.exists():
            SECRETS_FILE.unlink()
    except OSError as exc:
        return jsonify({"error": f"Failed to remove saved sudo password: {exc}"}), 500
    with AUTH_LOCK:
        AUTH_STATE["password"] = None
        AUTH_STATE["unlocked_until"] = 0.0
        AUTH_STATE["permanent"] = False
    saved = load_saved_config()
    saved["unlock_permanent"] = False
    try:
        save_config_file(saved)
    except OSError:
        pass
    cfg = public_config(resolve_config())
    record_activity("auth", "Saved sudo password removed", actor="user")
    cfg["ok"] = True
    cfg["message"] = "Saved sudo password removed"
    return jsonify(cfg)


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
            "tools_catalog": tool_catalog(),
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
    record_activity(
        "skill",
        f"Skill created: {name}",
        detail=str(target),
        meta={"skill_id": skill["id"], "name": name, "slug": slug, "action": "create"},
        actor="user",
    )
    return jsonify({"ok": True, "skill": public_skill_summary(skill)}), 201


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
    record_activity(
        "skill",
        f"Skill updated: {name}",
        detail=skill["path"],
        meta={"skill_id": sid, "name": name, "slug": skill["slug"], "action": "update"},
        actor="user",
    )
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
    record_activity(
        "skill",
        f"Skill deleted: {skill['name']}",
        detail=skill["path"],
        meta={"skill_id": sid, "name": skill["name"], "slug": skill["slug"], "action": "delete"},
        actor="user",
    )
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
    record_activity(
        "skill",
        f"Skill {'enabled' if enabled else 'disabled'}: {skill['name']}",
        detail=skill["path"],
        meta={"skill_id": sid, "name": skill["name"], "slug": skill["slug"], "action": "toggle", "enabled": enabled},
        actor="user",
    )
    return jsonify({"ok": True, "skill": public_skill_summary(updated)})


@app.get("/health")
def health():
    return jsonify({"ok": True, "mode": resolve_config()["mode"]})


def restore_permanent_unlock():
    """Re-apply a saved permanent unlock after a restart (uses the encrypted sudo password)."""
    saved = load_saved_config()
    if not saved_unlock_permanent(saved):
        return False
    sudo_saved = load_secrets_file().get("sudo")
    if not isinstance(sudo_saved, dict) or not sudo_saved.get("blob"):
        return False
    try:
        password = decrypt_secret(sudo_saved.get("blob"))
    except Exception:
        return False
    with AUTH_LOCK:
        AUTH_STATE["password"] = password
        AUTH_STATE["sudo_user"] = sudo_saved.get("user") or "root"
        AUTH_STATE["permanent"] = True
        AUTH_STATE["unlocked_until"] = time.time() + PERMANENT_SECONDS
    record_activity(
        "auth",
        "Permanent unlock restored",
        detail="Restored from saved encrypted sudo password on startup",
        meta={"sudo_user": AUTH_STATE["sudo_user"]},
        actor="system",
    )
    return True


if __name__ == "__main__":
    host = os.environ.get("AGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("AGENT_PORT", "5000"))
    restore_permanent_unlock()
    app.run(host=host, port=port, debug=False)
