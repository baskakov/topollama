"""Read-only Linux and Ollama samplers."""

import json
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


def read(path):
    try:
        return int(path.read_text().strip(), 0)
    except (OSError, ValueError):
        return None


def gpu_name(device):
    chip, rev = read(device / "device"), read(device / "revision")
    try:
        for line in Path("/usr/share/libdrm/amdgpu.ids").read_text().splitlines():
            if (
                chip is not None
                and rev is not None
                and line.upper().startswith(f"{chip:04X},")
            ):
                _, revision, name = line.split(",", 2)
                if int(revision, 16) == rev:
                    return name.strip()
    except (OSError, ValueError):
        pass
    if read(device / "vendor") == 0x1002:
        return f"AMD Radeon ({device.parent.name})"
    return device.parent.name + " " + device.resolve().name


def devices():
    cards = []
    for path in sorted(Path("/sys/class/drm").glob("card[0-9]*/device")):
        if (
            not path.parent.name[4:].isdigit()
            or not (path / "gpu_busy_percent").exists()
        ):
            continue
        hw = next((path / "hwmon").glob("hwmon*"), path)
        cards.append((gpu_name(path), path, hw))
    return sorted(
        cards, key=lambda x: read(x[1] / "mem_info_vram_total") or 0, reverse=True
    )


def counters():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    rx = tx = 0
    for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
        name, values = line.split(":")
        if name.strip() != "lo":
            fields = values.split()
            rx += int(fields[0])
            tx += int(fields[8])
    return time.monotonic(), sum(cpu), sum(cpu[3:5]), rx, tx


class Machine:
    def __init__(self):
        self.cards = devices()
        self.previous = counters()

    def sample(self):
        current = counters()
        dt, total, idle, rx, tx = (a - b for a, b in zip(current, self.previous))
        self.previous = current
        memory = {
            k.rstrip(":"): int(v) * 1024
            for k, v, *_ in map(
                str.split, Path("/proc/meminfo").read_text().splitlines()
            )
        }
        ram = memory["MemTotal"]
        rows = []
        for name, device, hw in self.cards:
            power = read(hw / "power1_average")
            if power is None:
                power = read(hw / "power1_input")
            rows.append(
                (
                    name,
                    read(device / "gpu_busy_percent"),
                    read(device / "mem_info_vram_used"),
                    read(device / "mem_info_vram_total"),
                    read(hw / "temp1_input"),
                    power,
                )
            )
        rows.append(
            (
                "System",
                100 * (1 - idle / total) if total else None,
                ram - memory["MemAvailable"],
                ram,
                max(rx, 0) / dt,
                max(tx, 0) / dt,
            )
        )
        return rows


def server(host):
    if "://" not in host:
        host = "http://" + host
    url = urlsplit(host)
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("Expected HTTP(S) host")
    if url.port is None and url.scheme == "http":
        host = url._replace(netloc=url.netloc + ":11434").geturl()
    return host.rstrip("/")


def fetch(host, endpoint):
    with urlopen(f"{host}/api/{endpoint}", timeout=1.5) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise TypeError("Invalid response")
    if endpoint == "version":
        return str(payload["version"])
    models = payload["models"]
    if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
        raise ValueError("Invalid models")
    return models


def command(*args):
    try:
        return subprocess.check_output(
            args, timeout=2, stderr=subprocess.DEVNULL, text=True
        )
    except (OSError, subprocess.SubprocessError):
        return None


def uptime():
    start = command(
        "systemctl", "show", "ollama", "-p", "ActiveEnterTimestampMonotonic", "--value"
    )
    if start and start.strip().isdigit() and int(start):
        minutes = int((time.monotonic() - int(start) / 1e6) / 60)
        return f"{minutes // 60}h {minutes % 60:02}m"
    return "—"


ROUTES = r"/(api/(chat|generate|embed|embeddings)|v1/(chat/completions|completions|embeddings|responses))"
REQUEST = re.compile(
    r'(\d\d:\d\d:\d\d)\s*\|\s*(\d{3})\s*\|\s*((?:\d+(?:\.\d+)?(?:ns|µs|us|ms|s|m|h))+)\s*\|[^|]*\|\s*POST\s+"('
    + ROUTES
    + r')(?:\?[^"]*)?"'
)
SCALE = {
    "ns": 1e-6,
    "µs": 0.001,
    "us": 0.001,
    "ms": 1,
    "s": 1000,
    "m": 60000,
    "h": 3600000,
}


def requests():
    raw = command(
        "journalctl",
        "-u",
        "ollama",
        "-o",
        "cat",
        "--no-pager",
        "-r",
        "-n",
        "100",
        "-g",
        'POST +"' + ROUTES + '[?"]',
    )
    if raw is None:
        return None
    rows = []
    for line in raw.splitlines():
        if match := REQUEST.search(line):
            stamp, status, duration, route = match.groups()[:4]
            ms = sum(
                float(n) * SCALE[u]
                for n, u in re.findall(r"([\d.]+)([a-zµ]+)", duration)
            )
            rows.append((stamp, route, int(status), ms))
    return rows
