---
name: gpu-ops-toolkit
description: Linux GPU server operations toolkit for shared GPU machines and AI training workflows. Use when a task involves selecting or waiting for a free GPU, inspecting GPU processes or memory usage, checking Python/CUDA/PyTorch environments, starting TensorBoard, forwarding SSH ports, downloading HuggingFace models or datasets, syncing or browsing files, managing Docker/Dify services, analyzing SSH login logs, or launching the local SWeb dashboard.
---

# GPU Ops Toolkit (Agent Skill)

A portable toolkit for Linux GPU servers. The skill base directory is the root
of this repository; all runnable scripts live in `scripts/`. Shell aliases in
`shellrc.sh` are optional human conveniences added by `install.sh`.

## How an agent should use this skill

- **Prefer the scripts directly** over shell aliases. Do not assume the user
  has run `install.sh` or sourced `~/.bashrc`.
- Use the absolute path to this repository as `$TOOLKIT_DIR`, for example
  `TOOLKIT_DIR=/path/to/gpu-ops-toolkit`.
- **Be non-interactive**: scripts never prompt for input. Commands that need
  `sudo` either use `sudo -n` or fail with a clear message.
- Run `python3 "$TOOLKIT_DIR/scripts/envok.py"` when diagnosing a machine or
  environment issue.
- Do not invent GPU indices or assume CUDA is present. Read command output.
- `select_best_gpu.sh` and `cudaenv.sh` must be **sourced** to change the
  current shell. Example:
  `source "$TOOLKIT_DIR/scripts/select_best_gpu.sh" && python train.py`.
- To wait for free GPU memory and then run a command, prefer `runscript.py`.

## Script map

| Task | Command |
|---|---|
| Choose the GPU with most free memory | `source "$TOOLKIT_DIR/scripts/select_best_gpu.sh"` |
| Use explicit GPUs | `source "$TOOLKIT_DIR/scripts/select_best_gpu.sh" 0,1` |
| Wait for free GPU memory, then run | `python3 "$TOOLKIT_DIR/scripts/runscript.py" --memory 50 bash train.sh` |
| List processes on each GPU | `python3 "$TOOLKIT_DIR/scripts/lswhousegpu.py"` |
| Inspect one GPU process | `python3 "$TOOLKIT_DIR/scripts/gpu.py" -p PID` |
| Find processes by command, dir, PID or port | `python3 "$TOOLKIT_DIR/scripts/lsps.py" [options]` |
| Check Python/CUDA/PyTorch environment | `python3 "$TOOLKIT_DIR/scripts/envok.py"` |
| PyTorch GEMM benchmark | `python3 "$TOOLKIT_DIR/scripts/torchgputest.py"` |
| Quick PyTorch CUDA check | `bash "$TOOLKIT_DIR/scripts/torchGPU.sh"` |
| Configure CUDA environment | `source "$TOOLKIT_DIR/scripts/cudaenv.sh" [CUDA_DIR]` |
| Check CPU limits and cgroup quota | `bash "$TOOLKIT_DIR/scripts/checkcpulimit.sh"` |
| Download a HuggingFace model | `bash "$TOOLKIT_DIR/scripts/hf-fast.sh" -o models/foo org/foo` |
| Restart a Python script in a loop | `python3 "$TOOLKIT_DIR/scripts/run.py" train.py run1` |
| Start TensorBoard on a free port | `bash "$TOOLKIT_DIR/scripts/tensorboard.sh" ./logs 7777` |
| Forward a remote port over SSH | `bash "$TOOLKIT_DIR/scripts/forward_port.sh" -r 6006 --batch user@host` |
| List Docker containers | `bash "$TOOLKIT_DIR/scripts/showdockers.sh"` |
| Parse SSH auth logs | `python3 "$TOOLKIT_DIR/scripts/ssh_log_parser.py" /var/log/auth.log*` |
| Build an SSH login report | `python3 "$TOOLKIT_DIR/scripts/ssh_login_report.py" auth_events.json.gz` |
| Start the SWeb dashboard | `bash "$TOOLKIT_DIR/start-sweb.sh" [port]` |
| Install optional shell helpers | `bash "$TOOLKIT_DIR/install.sh"` |

## Common workflows

### Run on the least-used GPU now
```bash
source "$TOOLKIT_DIR/scripts/select_best_gpu.sh"
echo "$CUDA_VISIBLE_DEVICES"
python train.py
```

### Wait for enough free memory, then run
Put `runscript.py` options before the command. The child process receives
`CUDA_VISIBLE_DEVICES=<selected index>`.
```bash
python3 "$TOOLKIT_DIR/scripts/runscript.py" --memory 50 --interval 30 --max-wait 3600 bash train.sh
python3 "$TOOLKIT_DIR/scripts/runscript.py" --memory 20 --dry-run python train.py
```
`--max-wait 0` means no limit. `--memory 0` selects the GPU with most free
memory immediately.

### Inspect GPU and CPU processes
```bash
python3 "$TOOLKIT_DIR/scripts/lswhousegpu.py"
python3 "$TOOLKIT_DIR/scripts/gpu.py"
python3 "$TOOLKIT_DIR/scripts/gpu.py" -p 12345
python3 "$TOOLKIT_DIR/scripts/lsps.py" -c train.py
python3 "$TOOLKIT_DIR/scripts/lsps.py" -d /data/project
python3 "$TOOLKIT_DIR/scripts/lsps.py" -du /data/project
python3 "$TOOLKIT_DIR/scripts/lsps.py" -p 6006
python3 "$TOOLKIT_DIR/scripts/lsps.py" -id 12345
```
`lswhousegpu.py` needs `nvitop`; `lsps.py` needs `psutil`. If a dependency is
missing the script prints an install hint and exits non-zero.

### Environment diagnostics
```bash
python3 "$TOOLKIT_DIR/scripts/envok.py"
bash "$TOOLKIT_DIR/scripts/checkcpulimit.sh"
source "$TOOLKIT_DIR/scripts/cudaenv.sh" /usr/local/cuda-12.4
python3 "$TOOLKIT_DIR/scripts/torchgputest.py" --size 4096 --iters 10
```

### HuggingFace download
Prefer the `HF_TOKEN` environment variable over `--token` so the token is not
stored in shell history.
```bash
bash "$TOOLKIT_DIR/scripts/hf-fast.sh" --dry-run org/model
bash "$TOOLKIT_DIR/scripts/hf-fast.sh" -o models/model -i "*.safetensors" -i "*.json" org/model
HF_TOKEN=... bash "$TOOLKIT_DIR/scripts/hf-fast.sh" -d -o data/set org/dataset
```
Default endpoint is `https://hf-mirror.com`; override with `--endpoint` or
`HF_ENDPOINT`. Requires `curl`, `jq` and either `aria2c` or `wget`.

### TensorBoard and SSH forwarding
```bash
bash "$TOOLKIT_DIR/scripts/tensorboard.sh" --logdir ./logs --port 7777
bash "$TOOLKIT_DIR/scripts/forward_port.sh" -r 7777 -l 17777 --batch user@gpu-host
```
TensorBoard binds `127.0.0.1` by default and has no authentication. Use the SSH
tunnel for remote access; do not set `--host 0.0.0.0` on a shared or public
network. `forward_port.sh` prints the local URL and starts `ssh -f -N` in the
background; add `--batch` for non-interactive agent use (requires key auth).

### SSH login analytics
```bash
python3 "$TOOLKIT_DIR/scripts/ssh_log_parser.py" /var/log/auth.log /var/log/auth.log.1
python3 "$TOOLKIT_DIR/scripts/ssh_login_report.py" auth_events.json.gz --output-dir ssh_login_report
```
Both scripts use only the Python standard library. The report writes
`ssh_login_report.html`, `ssh_login_report.md` and `ssh_login_summary.json`.
`ssh_log_parser.py` exits `2` when no SSH events matched; that usually means
the log files contain no `sshd` lines or need higher permissions.

### Docker, Dify and SWeb
```bash
bash "$TOOLKIT_DIR/scripts/showdockers.sh"
bash "$TOOLKIT_DIR/start-sweb.sh" 5055
curl -s http://127.0.0.1:5055/health
```
After `install.sh` and `source ~/.bashrc`, interactive shells also get:
`lt3`, `td`, `l`, `d`, `MV`, `tb`, `forwardport`, `showdockers`, `dr`,
`start_dify`, `update_dify`, `down_dify`, `dify_status`, `selectgpu`, `rs`,
`gput`, `lsgpu`, `lsps`, `envok`, `hfdownload`, `sweb`, plus small file
aliases (`fn`, `findinfiles`, `cdp`, `lsp`, `rsync_pull`, `pull`).

Dify helpers use `DIFY_DIR` (default `$HOME/dify/docker`) and run `docker compose`
from that directory. Set `DIFY_DIR` in the environment if the compose file lives
elsewhere. `start_dify`, `update_dify` and `down_dify` change service state;
confirm with the user before calling them.

## Safety and pitfalls

- Never run `select_best_gpu.sh` or `cudaenv.sh` with `bash` when the caller
  expects the environment to persist; use `source` in the same shell.
- `lsps.py -p` may need elevated privileges to see all sockets; use `sudo -n`
  only when available and never block on a password prompt.
- `showdockers.sh` falls back to `sudo -n docker`; interactive `sudo` prompts
  are intentionally avoided.
- Do not commit real tokens, private hostnames, SSH configs or machine-specific
  IP addresses to this repository.
- SWeb is unauthenticated. Keep `AGENT_HOST=127.0.0.1`, and leave
  `AGENT_ALLOW_COMMANDS` unset unless the user explicitly opts in.
