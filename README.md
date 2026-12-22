# GPU Ops Toolkit

English | [简体中文](README.zh-CN.md)

A portable Linux toolkit for shared GPU servers and AI training workflows.
It provides command-line utilities for selecting the least-used GPU, inspecting
processes and memory usage, checking CUDA/PyTorch environments, accelerating
HuggingFace downloads, managing SSH tunnels and Docker services, and starting a
lightweight local monitoring dashboard.

The repository also includes an Agent Skill definition so AI agents can discover
and use the tools through natural-language requests.

## Features

- **GPU selection and waiting** - pick the GPU with the most free memory, or
  wait until a GPU has enough free memory and run a training command on it.
- **Process, memory and container inspection** - per-GPU process owners and
  working directories, process trees, ports, open files and Docker containers.
- **Python/CUDA/PyTorch environment checks** - versions, driver, CUDA devices,
  framework availability and cgroup CPU limits.
- **TensorBoard and SSH port forwarding** - start TensorBoard on a free port
  and forward remote ports through SSH with automatic local port selection.
- **HuggingFace mirror download** - parallel model/dataset download via aria2c
  (wget fallback), include/exclude patterns and dry-run mode.
- **File synchronization and directory browsing** - optional shell helpers for
  rsync pulls, move-and-merge, tree views and recent-file scans.
- **Docker and Dify shortcuts** - container listing and optional Dify compose
  helpers driven by `DIFY_DIR`.
- **SSH login analytics** - dependency-free parser and HTML/Markdown report
  generator for OpenSSH auth logs.
- **Optional SWeb dashboard** - local status dashboard with an optional
  OpenAI-compatible LLM agent (tool calling disabled for shell commands by default).
- **Agent Skill integration** - a `SKILL.md` that tells AI agents when and how
  to use the scripts.

## Quick Start

### 1. Clone

```bash
git clone https://github.com/3BPM/s-tools.git gpu-ops-toolkit
cd gpu-ops-toolkit
```

### 2. Install

The scripts run directly from the checkout. The installer only adds optional
shell functions and aliases to `~/.bashrc` as one managed block (it creates a
backup at `~/.bashrc.gpu-ops-toolkit.bak` first):

```bash
bash install.sh
source ~/.bashrc
```

No Python packages are installed automatically. Most scripts use only the
standard library; optional extras are:

| Feature | Dependency | Install |
|---|---|---|
| `lswhousegpu.py` | `nvitop`, `psutil` | `pip install nvitop psutil` |
| `lsps.py` | `psutil` | `pip install psutil` |
| SWeb dashboard | `flask`, `psutil` | `pip install -r sweb/requirements.txt` |
| `hf-fast.sh` | `curl`, `jq`, `aria2c` (or `wget`) | `sudo apt-get install -y curl jq aria2` |
| `torchgputest.py`, `torchGPU.sh` | PyTorch with CUDA | use your CUDA environment |

### 3. Verify

```bash
python3 scripts/envok.py
source scripts/select_best_gpu.sh
echo "$CUDA_VISIBLE_DEVICES"
bash scripts/hf-fast.sh --help
```

To remove the shell integration later:

```bash
bash install.sh --uninstall
source ~/.bashrc
```

## Commands

| Command | Description |
|---|---|
| `source scripts/select_best_gpu.sh [IDS]` | Export `CUDA_VISIBLE_DEVICES` for the GPU with the most free memory, or for explicit indices such as `0,1`. |
| `python3 scripts/runscript.py --memory 50 bash train.sh` | Wait for a GPU with enough free memory, then run the command on it. Options: `--interval`, `--max-wait`, `--dry-run`. |
| `python3 scripts/lswhousegpu.py` | List processes on each GPU with owner, working directory, command line and GPU memory. Requires `nvitop`. |
| `python3 scripts/gpu.py [-p PID] [-w] [-e]` | Inspect GPU processes, a single PID, recent stdout, or follow stderr. |
| `python3 scripts/lsps.py [options]` | Find processes by command (`-c`), cwd (`-d`), open files (`-du`), PID tree (`-id`) or listening port (`-p`). |
| `python3 scripts/envok.py` | Show Python, system, CUDA, PyTorch, TensorFlow and scientific library versions. |
| `python3 scripts/torchgputest.py [--size N]` | Run a PyTorch matrix multiplication benchmark and print TFLOP/s. |
| `bash scripts/torchGPU.sh` | Print the PyTorch version and `torch.cuda.is_available()`. |
| `source scripts/cudaenv.sh [CUDA_DIR]` | Set `CUDA_HOME`, `PATH` and `LD_LIBRARY_PATH`, then show the `nvcc` version. |
| `bash scripts/checkcpulimit.sh` | Show `nproc`, `ulimit -u`, `limits.conf` entries and cgroup v1/v2 CPU quota. |
| `bash scripts/hf-fast.sh [options] REPO_ID` | Download a model or dataset (`-d`) with include/exclude globs, revision, token, jobs, output dir and `--dry-run`. |
| `python3 scripts/run.py SCRIPT [SUBDIR]` | Restart a Python script five seconds after each exit and log output under `logs/`. |
| `bash scripts/tensorboard.sh [LOGDIR] [PORT]` | Start TensorBoard in the background on the first free port, bound to `127.0.0.1` by default. |
| `bash scripts/forward_port.sh -r 6006 --batch user@host` | Find a free local port and create a background `ssh -f -N -L` tunnel. `--dry-run` prints the command. |
| `bash scripts/showdockers.sh` | List Docker containers with ID, name, configured user and status. |
| `python3 scripts/ssh_log_parser.py [FILES...]` | Parse `/var/log/auth.log*` (or given files) into `auth_events.json.gz`. |
| `python3 scripts/ssh_login_report.py EVENTS [-o DIR]` | Generate HTML, Markdown and JSON SSH login reports. `--tensorboard DIR` adds optional scalar logs. |
| `bash start-sweb.sh [PORT]` | Start the local SWeb dashboard in the background (default `127.0.0.1:5000`). |
| `bash install.sh [--uninstall]` | Add or remove the optional shell helper block in `~/.bashrc`. |

## Agent Skill

`SKILL.md` at the repository root is an Agent Skill definition: it gives an AI
agent the YAML metadata (`name`, `description`) needed for discovery and a
script map with concrete invocation examples.

- **Discovery**: copy or clone this repository into your agent's skills
  directory, or point the agent at the repository root. The `description`
  covers GPU selection, process inspection, environment checks, TensorBoard,
  SSH forwarding, HuggingFace downloads, Docker/Dify and SWeb.
- **Location**: all executable scripts live in `scripts/` relative to the skill
  base directory; `SKILL.md` refers to the checkout as `$TOOLKIT_DIR`.
- **Why agents prefer scripts**: the scripts are non-interactive, print machine-
  readable status lines, return meaningful exit codes and never prompt for a
  password. Shell aliases in `shellrc.sh` are only for human convenience and
  may not be loaded in an agent's shell.

## SWeb Dashboard

SWeb is an optional lightweight Flask dashboard bundled in `sweb/`.

```bash
python3 -m pip install -r sweb/requirements.txt
bash start-sweb.sh 5055
curl -s http://127.0.0.1:5055/health
```

- **Local demo mode (default)**: requires no API key. Shows CPU, memory, disk,
  GPU, host and working directory. Built-in commands: `status`, `files`, `time`
  and `help` (Chinese keywords also work).
- **API mode**: set `AGENT_API_KEY` (or `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`)
  and optionally `AGENT_BASE_URL` / `AGENT_MODEL`, then restart. Supports
  OpenAI-compatible `/chat/completions` endpoints and tool calls for system
  status, directory listing and reading files.
- **Dependencies**: `flask` and `psutil` (see `sweb/requirements.txt`).
- **Security warnings**: SWeb has no authentication. It binds to `127.0.0.1` by
  default. Do not expose it to a public or untrusted network. The
  `run_command` tool is off unless `AGENT_ALLOW_COMMANDS=1` is set explicitly.
  See [`sweb/README.md`](sweb/README.md) for details.

## Configuration

Most settings are environment variables or explicit command-line options; no
machine-specific paths or hosts are hardcoded.

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `HF_ENDPOINT` | `hf-fast.sh` | `https://hf-mirror.com` | Mirror or Hub endpoint for metadata and files. |
| `HF_TOKEN` | `hf-fast.sh` | unset | Token for private/gated repositories. |
| `CUDA_HOME` | `cudaenv.sh`, `envok.py` | `/usr/local/cuda` | CUDA toolkit directory. |
| `DIFY_DIR` | Dify shell helpers | `$HOME/dify/docker` | Directory containing the Dify compose file. |
| `TENSORBOARD_PORT` / `TENSORBOARD_HOST` | `tensorboard.sh` | `7777` / `127.0.0.1` | First port to try and bind address. |
| `AGENT_HOST` / `AGENT_PORT` | SWeb | `127.0.0.1` / `5000` | Dashboard bind address and port. |
| `AGENT_WORKDIR` | SWeb | current directory | Directory exposed to file tools. |
| `AGENT_API_KEY`, `AGENT_BASE_URL`, `AGENT_MODEL` | SWeb | unset | Enable API mode and select the endpoint/model. |
| `AGENT_ALLOW_COMMANDS` | SWeb | unset | Set to `1` to enable the `run_command` tool. |
| `AGENT_ALLOW_ANY_PATH` | SWeb | unset | Set to `1` to allow file tools outside workdir and `$HOME`. |

SSH hosts are supplied by the user on each `forward_port.sh` invocation (for
example `user@gpu-host`). Put host aliases and keys in `~/.ssh/config`, never in
this repository. Mirror endpoints and machine-specific settings belong in the
environment, not in committed files.

## Security

- Do not commit credentials, tokens, private IPs, SSH configs or hardcoded hostnames.
- SWeb API mode should not be exposed to the public network without authentication.
- Commands that execute shell commands should be disabled unless explicitly enabled (`AGENT_ALLOW_COMMANDS=1`).
- TensorBoard also has no authentication; keep its default `127.0.0.1` binding
  and use `forward_port.sh` for remote access.
- Prefer `HF_TOKEN` over `--token` so tokens do not end up in shell history, and
  review temporary log files before sharing them.

## Repository layout

```text
gpu-ops-toolkit/
+-- SKILL.md                 Agent Skill definition
+-- install.sh               Shell helper installer (managed ~/.bashrc block)
+-- shellrc.sh               Functions and aliases written by install.sh
+-- start-sweb.sh            SWeb launcher
+-- scripts/                 Standalone GPU ops scripts
+-- sweb/                    Flask dashboard backend, static assets and README
+-- tests/smoke.sh           Offline smoke tests (syntax, helpers, SWeb routes)
```

## License

MIT. See [LICENSE](LICENSE).
