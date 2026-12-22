# SWeb Dashboard

A lightweight local dashboard for a GPU server. It works without any API key
and can optionally call an OpenAI-compatible LLM with local tools.

## Features

- **Local demo mode (default, no API key)**
  - Shows CPU, memory, disk, GPU, host and working directory status.
  - Built-in commands: `status`, `files`, `time`, `help` (Chinese keywords such as `状态` and `文件` also work).
  - No external CDN resources; works offline.
- **API mode (enabled by an API key)**
  - Talks to any OpenAI-compatible `/chat/completions` endpoint (DeepSeek, OpenAI, etc.).
  - Tools: `get_system_status`, `list_directory`, `read_file`.
  - Optional `run_command` tool, disabled unless `AGENT_ALLOW_COMMANDS=1`.
  - Falls back to a local demo reply when the API call fails.
- **Local-network safe defaults**
  - Binds to `127.0.0.1` by default.
  - File tools are restricted to the working directory and `$HOME` by default.

## Start

```bash
python3 -m pip install -r requirements.txt
bash start.sh              # background, http://127.0.0.1:5000/
# or run in the foreground:
python3 app.py
```

From the repository root you can also run `bash start-sweb.sh [PORT]`.

## Enable API mode (optional)

```bash
export AGENT_API_KEY=...            # or DEEPSEEK_API_KEY / OPENAI_API_KEY
export AGENT_BASE_URL=https://api.deepseek.com/v1   # optional
export AGENT_MODEL=deepseek-chat                    # optional
python3 app.py
```

## Environment variables

| Variable | Description |
|---|---|
| `AGENT_API_KEY` | API key (alternatives: `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`). |
| `AGENT_BASE_URL` | OpenAI-compatible base URL; inferred from the key if omitted. |
| `AGENT_MODEL` | Model name; inferred from the base URL if omitted. |
| `AGENT_WORKDIR` | Working directory exposed to file tools; defaults to the current directory. |
| `AGENT_HOST` / `AGENT_PORT` | Bind address and port; defaults `127.0.0.1` / `5000`. |
| `AGENT_ALLOW_COMMANDS=1` | Allow the model to call `run_command` (disabled by default). |
| `AGENT_ALLOW_ANY_PATH=1` | Allow file tools outside the working directory and `$HOME`. |

## HTTP endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/` | Dashboard page. |
| GET | `/api/info` | Mode, model, system status and capabilities. |
| POST | `/api/chat` | `{"messages":[{"role":"user","content":"..."}]}` -> `{mode, reply, tools_used}`. |
| GET | `/health` | Health check. |

## Security notes

- Do not expose API mode or `run_command` to an untrusted network. There is no authentication layer.
- Keep `AGENT_ALLOW_COMMANDS` unset unless you trust both the model provider and every prompt sent through the dashboard.
- The Flask development server is intended for local or SSH-tunnelled use only.

## Files

```
sweb/
+-- app.py              Flask backend: local mode, API mode and tools
+-- templates/index.html
+-- static/style.css
+-- static/app.js
+-- requirements.txt
+-- start.sh
```
