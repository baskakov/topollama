# topollama

Watch Ollama models and Linux hardware in one terminal. This nvtop-inspired dashboard shows GPU load, VRAM, CPU, RAM, network traffic and recent inference requests. It refreshes every second by default.

![topollama showing two AMD GPUs, CPU history, a loaded model and recent requests](docs/topollama.svg)

## Install

On Linux with Python 3.10+ and [pipx](https://pipx.pypa.io/), run these commands from the repository root.

```sh
pipx install .
topollama
```

The default server is `http://127.0.0.1:11434`. Start Ollama separately. The hardware dashboard keeps updating while Ollama is offline. Use a terminal at least 80 columns wide and 24 rows tall to see the request panel.

## Usage

```sh
topollama --once                       # Print a snapshot and exit
topollama --installed                  # Start with the installed catalog
topollama -i 2                         # Refresh every two seconds
topollama --host http://my-host:11434  # Override OLLAMA_HOST
```

In snapshot mode, an Ollama API error returns exit code 1.

| Key | Action |
| --- | --- |
| M | Switch between loaded and installed models |
| Arrow keys | Navigate the model table |
| Space | Pause or resume updates |
| R | Resume and refresh |
| L | Toggle recent requests for the local service |
| Q | Quit |

## Reading the dashboard

- **ONLINE** means the selected model endpoint responded. **Up** shows the local systemd service uptime when available.
- **GPU** readings come from Linux DRM drivers exposing `gpu_busy_percent`, primarily AMD GPUs. Temperature and power depend on available hwmon sensors. The card with the most VRAM appears first.
- **CPU, RAM and network** come from `/proc`. Network totals include all interfaces except loopback. The arrows show download and upload in MB/s. The charts track GPU 0 and CPU utilization from 0 to 100%, with the latest sample on the right.
- **Loaded models** come from `/api/ps`. The processor column shows the share of model memory in VRAM. A model marked 100% GPU can be idle. CTX is the context length. **Installed models** come from `/api/tags` and show disk size.
- **Requests** shows completed inference calls from the local `ollama.service` journal. Avg and Errors cover up to 100 recent matching POST requests, including calls before startup. Errors count HTTP responses with status 400 or higher. This panel requires journal access and refreshes about every three seconds. Standard request logs do not provide tokens per second or active request counts.

When monitoring a remote server, the model table follows that server. Hardware readings always describe the machine running topollama. The journal and uptime are enabled only for local addresses on port 11434.

## Development

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m unittest -v
./topollama
```

Tests use simulated API responses and run without an Ollama server.

[Release notes](CHANGELOG.md) · [MIT license](LICENSE)
