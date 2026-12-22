# GPU Ops Toolkit

[English](README.md) | 简体中文

面向共享 GPU 服务器和 AI 训练场景的 Linux 运维工具箱。
提供空闲显卡选择、进程与显存排查、CUDA/PyTorch 环境检查、HuggingFace 加速下载、SSH 端口转发、Docker/Dify 管理，以及轻量本地监控面板等能力。
仓库同时包含 Agent Skill 定义，可让 AI Agent 根据自然语言任务自动发现并调用这些命令。

## 功能特性

- **空闲显卡选择与等待**：自动选择空闲显存最大的 GPU；等待显存达到阈值后自动运行训练命令。
- **进程、显存与容器排查**：按 GPU 查看进程、用户、工作目录和命令行；支持进程树、端口、占用目录和 Docker 容器列表。
- **Python/CUDA/PyTorch 环境检查**：Python、驱动、GPU、CUDA、PyTorch/TensorFlow、常用科学计算库版本以及 cgroup CPU 限额。
- **TensorBoard 与 SSH 端口转发**：自动选择空闲端口在后台启动 TensorBoard，或建立本地端口转发隧道。
- **HuggingFace 镜像加速下载**：基于 aria2c 多线程下载模型/数据集（wget 回退），支持包含/排除模式、私有仓库 Token 和 `--dry-run`。
- **文件同步与目录浏览**：可选安装 rsync 拉取、移动合并、目录树、最近修改文件等 shell 辅助命令。
- **Docker / Dify 快捷操作**：容器列表以及基于 `DIFY_DIR` 的 Dify Compose 启停、更新函数。
- **SSH 登录日志分析**：零第三方依赖的 auth.log 解析器和 HTML/Markdown 登录报表。
- **可选的 SWeb 监控面板**：本地系统状态面板，可选接入 OpenAI 兼容接口的模型，默认禁用 shell 命令工具。
- **Agent Skill 集成**：根目录提供 `SKILL.md`，告诉 AI Agent 何时以及如何调用这些脚本。

## 快速开始

### 1. 克隆仓库

```bash
git clone https://github.com/3BPM/s-tools.git gpu-ops-toolkit
cd gpu-ops-toolkit
```

### 2. 安装

脚本可以直接在仓库目录运行。`install.sh` 只会在 `~/.bashrc` 中写入一个
受管代码块（可选 shell 函数与别名），写入前会备份原文件到
`~/.bashrc.gpu-ops-toolkit.bak`：

```bash
bash install.sh
source ~/.bashrc
```

脚本不会自动安装 Python 包。大部分脚本只依赖 Python 标准库；可选依赖如下：

| 功能 | 依赖 | 安装方式 |
|---|---|---|
| `lswhousegpu.py` | `nvitop`、`psutil` | `pip install nvitop psutil` |
| `lsps.py` | `psutil` | `pip install psutil` |
| SWeb 面板 | `flask`、`psutil` | `pip install -r sweb/requirements.txt` |
| `hf-fast.sh` | `curl`、`jq`、`aria2c`（或 `wget`） | `sudo apt-get install -y curl jq aria2` |
| `torchgputest.py`、`torchGPU.sh` | 带 CUDA 的 PyTorch | 使用项目已有的 CUDA 环境 |

### 3. 验证

```bash
python3 scripts/envok.py
source scripts/select_best_gpu.sh
echo "$CUDA_VISIBLE_DEVICES"
bash scripts/hf-fast.sh --help
```

卸载 shell 集成：

```bash
bash install.sh --uninstall
source ~/.bashrc
```

## 命令速查

| 命令 | 说明 |
|---|---|
| `source scripts/select_best_gpu.sh [IDS]` | 选择空闲显存最大的 GPU 并导出 `CUDA_VISIBLE_DEVICES`；也可指定 `0,1`。 |
| `python3 scripts/runscript.py --memory 50 bash train.sh` | 等待某张卡空闲显存达到阈值，然后在该卡上运行命令。支持 `--interval`、`--max-wait`、`--dry-run`。 |
| `python3 scripts/lswhousegpu.py` | 基于 nvitop 列出每张卡上的进程、用户、工作目录、命令行和显存占用。 |
| `python3 scripts/gpu.py [-p PID] [-w] [-e]` | 查看 GPU 进程、单个 PID、最近输出或跟踪 stderr。 |
| `python3 scripts/lsps.py [options]` | 按命令（`-c`）、工作目录（`-d`）、占用目录（`-du`）、PID 树（`-id`）或监听端口（`-p`）查进程。 |
| `python3 scripts/envok.py` | 打印 Python、系统、CUDA、PyTorch/TensorFlow 与常用库版本。 |
| `python3 scripts/torchgputest.py [--size N]` | PyTorch 矩阵乘基准测试，输出 TFLOP/s。 |
| `bash scripts/torchGPU.sh` | 快速输出 PyTorch 版本与 `torch.cuda.is_available()`。 |
| `source scripts/cudaenv.sh [CUDA_DIR]` | 设置 `CUDA_HOME`、`PATH`、`LD_LIBRARY_PATH` 并显示 nvcc 版本。 |
| `bash scripts/checkcpulimit.sh` | 查看 `nproc`、`ulimit -u`、`limits.conf` 与 cgroup v1/v2 CPU 配额。 |
| `bash scripts/hf-fast.sh [options] REPO_ID` | 加速下载 HF 模型或数据集（`-d`），支持包含/排除通配符、revision、token、并发数、输出目录和 `--dry-run`。 |
| `python3 scripts/run.py SCRIPT [SUBDIR]` | 循环运行 Python 脚本，退出 5 秒后重启，日志写入 `logs/`。 |
| `bash scripts/tensorboard.sh [LOGDIR] [PORT]` | 后台启动 TensorBoard，自动选择空闲端口，默认只监听 `127.0.0.1`。 |
| `bash scripts/forward_port.sh -r 6006 --batch user@host` | 自动选择本地空闲端口并建立后台 `ssh -f -N -L` 隧道；`--dry-run` 只打印命令。 |
| `bash scripts/showdockers.sh` | 列出 Docker 容器 ID、名称、配置用户和状态。 |
| `python3 scripts/ssh_log_parser.py [FILES...]` | 解析 `/var/log/auth.log*`（或指定文件）生成 `auth_events.json.gz`。 |
| `python3 scripts/ssh_login_report.py EVENTS [-o DIR]` | 生成 HTML、Markdown 和 JSON 登录报表；`--tensorboard DIR` 可选导出标量日志。 |
| `bash start-sweb.sh [PORT]` | 后台启动 SWeb 面板（默认 `127.0.0.1:5000`）。 |
| `bash install.sh [--uninstall]` | 在 `~/.bashrc` 中添加或移除可选 shell 辅助命令。 |

## Agent Skill

仓库根目录的 `SKILL.md` 是 Agent Skill 定义：YAML 元数据（`name`、`description`）
用于让 Agent 发现该技能，正文给出脚本清单和可直接执行的示例。

- **发现方式**：把仓库克隆或复制到 Agent 的 skills 目录，或直接让 Agent 读取仓库根目录。
- **脚本位置**：所有可执行脚本都在 `scripts/` 下，`SKILL.md` 用 `$TOOLKIT_DIR` 表示仓库根目录。
- **为什么 Agent 应优先使用脚本**：脚本非交互、输出清晰、退出码明确、不会弹出密码提示；
  `shellrc.sh` 里的别名只是给人用的，Agent 的 shell 不一定加载了它们。

## SWeb 面板

```bash
python3 -m pip install -r sweb/requirements.txt
bash start-sweb.sh 5055
curl -s http://127.0.0.1:5055/health
```

- **本地演示模式（默认，无需 API Key）**：展示 CPU、内存、磁盘、GPU、主机和工作目录；
  内置 `状态`、`文件`、`时间`、`帮助` 指令（英文 `status`/`files`/`time`/`help` 同样可用）。
- **API 模式**：配置 `AGENT_API_KEY`（或 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`），可选
  `AGENT_BASE_URL`、`AGENT_MODEL`，重启后支持 OpenAI 兼容接口和工具调用。
- **依赖**：`flask`、`psutil`，见 `sweb/requirements.txt`。
- **安全警告**：SWeb 没有登录认证，默认只绑定 `127.0.0.1`，不要直接暴露到公网。
  `run_command` 工具默认关闭，只有显式设置 `AGENT_ALLOW_COMMANDS=1` 才会开启。
  详情见 [`sweb/README.md`](sweb/README.md)。

## 配置

所有机器相关设置都通过环境变量或命令行参数传入，仓库中不包含硬编码的主机名和路径。

| 环境变量 | 使用方 | 默认值 | 作用 |
|---|---|---|---|
| `HF_ENDPOINT` | `hf-fast.sh` | `https://hf-mirror.com` | HuggingFace 镜像或 Hub 地址。 |
| `HF_TOKEN` | `hf-fast.sh` | 无 | 私有/受限仓库的访问令牌。 |
| `CUDA_HOME` | `cudaenv.sh`、`envok.py` | `/usr/local/cuda` | CUDA 安装目录。 |
| `DIFY_DIR` | Dify shell 函数 | `$HOME/dify/docker` | 包含 Dify compose 文件的目录。 |
| `TENSORBOARD_PORT` / `TENSORBOARD_HOST` | `tensorboard.sh` | `7777` / `127.0.0.1` | 起始端口和监听地址。 |
| `AGENT_HOST` / `AGENT_PORT` | SWeb | `127.0.0.1` / `5000` | 面板监听地址和端口。 |
| `AGENT_WORKDIR` | SWeb | 当前目录 | 文件工具可访问的工作目录。 |
| `AGENT_API_KEY`、`AGENT_BASE_URL`、`AGENT_MODEL` | SWeb | 无 | 开启 API 模式并指定端点/模型。 |
| `AGENT_ALLOW_COMMANDS` | SWeb | 未设置 | 设为 `1` 才开启 `run_command`。 |
| `AGENT_ALLOW_ANY_PATH` | SWeb | 未设置 | 设为 `1` 才允许访问工作目录和 `$HOME` 之外的路径。 |

SSH 主机由用户在每次调用 `forward_port.sh` 时传入（如 `user@gpu-host`），
建议把主机别名和密钥放在 `~/.ssh/config`，不要提交到仓库。

## 安全

- 不要提交凭据、Token、私有 IP、SSH 配置或硬编码主机名。
- SWeb API 模式不要在未认证的情况下暴露到公网。
- 执行 shell 命令的工具默认关闭，除非显式启用（`AGENT_ALLOW_COMMANDS=1`）。
- TensorBoard 同样没有认证；保持默认 `127.0.0.1` 绑定，远程访问请使用 `forward_port.sh`。
- 优先通过 `HF_TOKEN` 环境变量传递令牌，避免出现在 shell 历史中；分享日志前先检查敏感信息。

## 仓库结构

```text
gpu-ops-toolkit/
+-- SKILL.md                 Agent Skill 定义
+-- install.sh               shell 辅助命令安装脚本（写入受管 ~/.bashrc 块）
+-- shellrc.sh               install.sh 写入的函数和别名
+-- start-sweb.sh            SWeb 启动入口
+-- scripts/                 独立的 GPU 运维脚本
+-- sweb/                    Flask 面板后端、静态资源和说明文档
+-- tests/smoke.sh           离线冒烟测试（语法、函数、SWeb 路由）
```

## 许可证

MIT，详见 [LICENSE](LICENSE)。
